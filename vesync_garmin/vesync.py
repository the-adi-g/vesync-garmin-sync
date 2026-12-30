"""Read weigh-ins from VeSync's cloud.

pyvesync handles login, 2FA, regions and expired tokens, but has no scale
support, so the scale requests are made here. The API is undocumented and
differs between scale models, so several sources are tried in turn.
"""

import base64
import json
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from pyvesync import VeSync
from pyvesync.utils.errors import (
    VeSyncError,
    VeSyncLoginError,
    VeSyncRateLimitError,
    VeSyncTokenError,
)

from .readings import Reading

log = logging.getLogger(__name__)

APP_VERSION = "VeSync 6.0.10"
DEVICES = "/cloud/v1/deviceManaged/devices"
HISTORY = "/cloud/v2/deviceManaged/getWeighingDataV2"
WIFI_HISTORY = "/cloud/v1/deviceManaged/fatScale/getWeighData"
HOME = "/cloud/v3/user/getHealthyHomeData"
PAGE_SIZE = 100
MAX_PAGES = 100


class ScaleError(Exception):
    """The account has no scale, or VeSync would not give us its weigh-ins."""


@asynccontextmanager
async def session(
    email: str, password: str, token_file: Path, time_zone: str
) -> AsyncIterator[VeSync]:
    """A logged-in VeSync session, reusing the saved token when there is one."""
    async with VeSync(email, password, time_zone=time_zone) as api:
        if not await api.load_credentials_from_file(token_file):
            await api.login()
            await api.save_credentials(token_file)
        yield api


async def fetch(api: VeSync) -> list[Reading]:
    """Every weigh-in VeSync will give us, oldest first."""
    # This goes first: its top-level token lets pyvesync renew an expired login.
    devices = await _call(api, DEVICES, {"pageNo": 1, "pageSize": 100}, nested=False)
    scales = [d for d in devices.get("list") or [] if is_scale(d)]
    if not scales:
        names = [d.get("deviceName") for d in devices.get("list") or []]
        raise ScaleError(f"No scale on this VeSync account. Devices found: {names}")

    found: dict[tuple[int, str], Reading] = {}
    errors: list[str] = []
    for scale in scales:
        rows, failed = await _scale_rows(api, scale)
        errors += failed
        for reading in parse(rows, scale):
            found[reading.timestamp, reading.member] = reading
    if not found and errors:
        raise ScaleError("VeSync returned no weigh-ins: " + "; ".join(errors))
    return sorted(found.values(), key=lambda r: r.timestamp)


def is_scale(device: dict[str, Any]) -> bool:
    model = str(device.get("deviceType") or "").upper()
    module = str(device.get("configModule") or "").upper()
    kind = str(device.get("type") or "").upper()
    if "NUTRITION" in model + module + kind or model.startswith("ESN"):
        return False  # kitchen scale
    return (
        model.startswith(("ESF", "EFS", "FIT"))
        or "_SCL_" in module
        or "SCALE" in module + kind
    )


async def _scale_rows(api: VeSync, scale: dict) -> tuple[list[dict], list[str]]:
    module = scale.get("configModule")
    history = {"configModule": module, "allData": True, "pageSize": PAGE_SIZE}
    wifi = {
        "configModule": module,
        "cid": scale.get("cid") or scale.get("uuid") or scale.get("macID"),
        "startTime": 0,
        "endTime": int(time.time()),
        "pageSize": PAGE_SIZE,
        "order": "desc",
        "index": 0,
        "flag": 1,
    }
    region = {"deviceRegion": scale.get("deviceRegion"), "debugMode": False}
    sources = [
        ("history", lambda: _pages(api, history, nested=True)),
        ("history (flat)", lambda: _pages(api, history | region, nested=False)),
        ("Wi-Fi history", lambda: _call(api, WIFI_HISTORY, wifi, nested=False)),
        # Recent days only, and only the account owner's.
        ("recent", lambda: _call(api, HOME, {"startTimestamp": None}, nested=True)),
    ]
    errors = []
    for name, get in sources:
        try:
            rows = _rows(await get())
        except (VeSyncLoginError, VeSyncTokenError, VeSyncRateLimitError):
            raise  # another source would fail the same way
        except VeSyncError as e:
            log.debug("%s: %s", name, e)
            errors.append(f"{name}: {e}")
            continue
        log.debug("%s: %d rows", name, len(rows))
        if rows:
            return rows, []
    return [], errors


async def _pages(api: VeSync, data: dict, *, nested: bool) -> dict:
    rows: list[dict] = []
    for page in range(1, MAX_PAGES + 1):
        batch = _rows(await _call(api, HISTORY, data | {"page": page}, nested=nested))
        rows += batch
        if len(batch) < PAGE_SIZE:
            break
    return {"weightDatas": rows}


def _rows(result: dict) -> list[dict]:
    keys = ("weightDatas", "data", "weekWeightList", "lastWeightList")
    return [
        row
        for key in keys
        if isinstance(result.get(key), list)
        for row in result[key]
        if isinstance(row, dict)
    ]


def parse(rows: list[dict], scale: dict) -> list[Reading]:
    # This model pairs with different formulas, so the ones here would be wrong.
    other_formulas = "C651" in str(scale.get("configModule")) + str(
        scale.get("deviceType")
    )
    readings = []
    for row in rows:
        timestamp = _number(row.get("timestamp"))
        weight = _number(row.get("weightG")) / 1000 or _number(row.get("weigh_kg"))
        if timestamp <= 0 or weight <= 0:
            log.warning("Skipping a weigh-in with no usable time or weight")
            continue
        if timestamp > 1e11:
            timestamp /= 1000  # milliseconds
        impedance = _number(row.get("impedance") or row.get("impedence"))
        readings.append(
            Reading(
                timestamp=int(timestamp),
                weight_kg=round(weight, 2),
                member=str(row.get("subUserID") or "main"),
                impedance=0 if other_formulas else impedance,
                height_cm=_number(row.get("heightCm")),
                age=int(_number(row.get("age"))),
                gender=str(row.get("gender") or ""),
            )
        )
    return readings


def _number(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


async def _call(api: VeSync, path: str, data: dict, *, nested: bool) -> dict:
    """POST to VeSync. Newer app versions nest the request; older ones don't."""
    method = path.rsplit("/", 1)[-1]
    context = {
        "acceptLanguage": "en",
        "accountID": api.account_id,
        "appVersion": APP_VERSION,
        "clientInfo": "Android",
        "clientType": "vesyncApp",
        "clientVersion": APP_VERSION,
        "debugMode": False,
        "method": method,
        "osInfo": "Android 11",
        "phoneBrand": "Android",
        "phoneOS": "Android 11",
        "terminalId": _terminal_id(api.token),
        "timeZone": api.time_zone,
        "token": api.token,
        "traceId": str(int(time.time() * 1000)),
        "userCountryCode": api.country_code,
    }
    headers = {
        "Content-Type": "application/json; charset=UTF-8",
        "User-Agent": "okhttp/4.9.1",
        "accountId": api.account_id,
        "tk": api.token,
        "tz": api.time_zone,
    }
    body = {"context": context, "data": data} if nested else context | data
    response, _ = await api.async_call_api(path, "post", body, headers)
    if response is None:
        raise VeSyncError("reply was not JSON")
    if response.get("code") != 0:
        raise VeSyncError(f"code {response.get('code')}: {response.get('msg')}")
    result = response.get("result")
    return result if isinstance(result, dict) else {}


def _terminal_id(token: str) -> str:
    """The device ID the token was issued to; VeSync checks that they match."""
    try:
        payload = token[token.index("eyJ") :].split(".")[1]
        decoded = base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
        return str(json.loads(decoded).get("terminalId") or "")
    except (ValueError, IndexError, AttributeError):
        return ""

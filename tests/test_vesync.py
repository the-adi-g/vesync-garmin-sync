"""The VeSync client, talking through pyvesync to a fake VeSync server."""

import asyncio
import base64
import json

import pytest
from aiohttp import web
from pyvesync import VeSync
from pyvesync.utils.errors import VeSyncInvalidCredentialsError

from vesync_garmin import vesync

SCALE = {
    "deviceName": "Scale", "deviceType": "EFS-A591S-KUS", "type": "WB-Scale",
    "configModule": "VS_WB_SCL_EFS-A591S-KUS_US", "cid": "abc", "deviceRegion": "US",
}
PLUG = {"deviceName": "Lamp", "deviceType": "ESW15-USA", "configModule": "WiFi_Outlet"}
ROW = {
    "timestamp": 1_798_000_000, "weightG": 75300, "impedance": 520,
    "heightCm": 180, "age": 30, "gender": "2",
}
ILLEGAL = {"code": -11000079, "msg": "illegal argument"}


def token(name: str) -> str:
    claims = json.dumps({"terminalId": "term-1", "n": name}).encode()
    return "eyJhbGciOiJub25lIn0." + base64.urlsafe_b64encode(claims).decode().rstrip("=") + ".x"


def ok(**result):
    return {"code": 0, "msg": "ok", "result": result}


def fetch(monkeypatch, routes, *, devices=(PLUG, SCALE), saved=token("good")):
    """Run a fetch against fake routes. Returns the readings and the requests."""
    calls = []

    async def handle(request):
        body = await request.json()
        calls.append((request.path, body))
        if request.path == vesync.DEVICES:
            if body["token"] != token("good"):
                return web.json_response({"code": -11001000, "msg": "token expired"})
            return web.json_response(ok(list=list(devices)))
        reply = routes.get(request.path, ILLEGAL)
        return web.json_response(reply(body) if callable(reply) else reply)

    async def run():
        app = web.Application()
        app.router.add_post("/{path:.*}", handle)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        monkeypatch.setitem(
            __import__("pyvesync.vesync", fromlist=["x"]).REGION_API_MAP,
            "US", f"http://127.0.0.1:{port}",
        )
        try:
            async with VeSync("me@example.com", "pw") as api:
                api.set_credentials(saved, "acct", "US", "US")
                return await vesync.fetch(api)
        finally:
            await runner.cleanup()

    return asyncio.run(run()), calls


def test_reads_weigh_ins(monkeypatch):
    readings, calls = fetch(monkeypatch, {vesync.HISTORY: ok(weightDatas=[ROW])})
    assert [(r.timestamp, r.weight_kg, r.member) for r in readings] == [
        (1_798_000_000, 75.3, "main")
    ]
    path, body = calls[-1]
    assert body["context"]["terminalId"] == "term-1"
    assert body["data"]["configModule"] == SCALE["configModule"]


def test_reads_every_page_oldest_first(monkeypatch):
    rows = [ROW | {"timestamp": 1_798_000_000 - i} for i in range(150)]

    def reply(body):
        page = body["data"]["page"]
        return ok(weightDatas=rows[(page - 1) * 100 : page * 100])

    readings, _ = fetch(monkeypatch, {vesync.HISTORY: reply})
    assert len(readings) == 150
    assert readings[0].timestamp < readings[-1].timestamp


def test_tries_the_flat_request_when_the_nested_one_fails(monkeypatch):
    def reply(body):
        return ILLEGAL if "context" in body else ok(weightDatas=[ROW])

    readings, _ = fetch(monkeypatch, {vesync.HISTORY: reply})
    assert len(readings) == 1


def test_falls_back_to_wifi_then_recent(monkeypatch):
    wifi = {"timestamp": 1_798_000_000_000, "weigh_kg": 80.1, "impedence": 500}
    readings, _ = fetch(monkeypatch, {vesync.WIFI_HISTORY: ok(data=[wifi])})
    assert (readings[0].timestamp, readings[0].weight_kg, readings[0].impedance) == (
        1_798_000_000, 80.1, 500,
    )
    readings, _ = fetch(
        monkeypatch,
        {vesync.HOME: ok(weekWeightList=[ROW], lastWeightList=[ROW])},
    )
    assert len(readings) == 1


def test_reports_every_failure(monkeypatch):
    with pytest.raises(vesync.ScaleError, match="history.*Wi-Fi.*recent"):
        fetch(monkeypatch, {})


def test_no_weigh_ins_is_not_an_error(monkeypatch):
    empty = ok(weightDatas=[])
    paths = (vesync.HISTORY, vesync.WIFI_HISTORY, vesync.HOME)
    assert fetch(monkeypatch, dict.fromkeys(paths, empty))[0] == []


def test_no_scale(monkeypatch):
    with pytest.raises(vesync.ScaleError, match="Lamp"):
        fetch(monkeypatch, {}, devices=[PLUG])


def test_expired_token_is_renewed(monkeypatch):
    async def relogin(self):
        self.set_credentials(token("good"), "acct", "US", "US")
        return True

    monkeypatch.setattr("pyvesync.auth.VeSyncAuth._login_with_credentials", relogin)
    readings, calls = fetch(
        monkeypatch, {vesync.HISTORY: ok(weightDatas=[ROW])}, saved=token("old")
    )
    assert len(readings) == 1
    assert calls[-1][1]["context"]["token"] == token("good")


def test_rejected_password_stops_the_search(monkeypatch):
    async def relogin(self):
        raise VeSyncInvalidCredentialsError("wrong password")

    monkeypatch.setattr("pyvesync.auth.VeSyncAuth._login_with_credentials", relogin)
    with pytest.raises(VeSyncInvalidCredentialsError):
        fetch(monkeypatch, {}, saved=token("old"))


@pytest.mark.parametrize(
    ("device", "expected"),
    [
        (SCALE, True),
        ({"deviceType": "ESF-93 V2", "type": "BT-Scale"}, True),
        ({"deviceType": "ESF00+", "configModule": "WiFiScale_ESF00"}, True),
        (PLUG, False),
        ({"deviceType": "ESN00", "type": "BT-Scale", "configModule": "BT_Nutrition_Scale"}, False),
    ],
)
def test_is_scale(device, expected):
    assert vesync.is_scale(device) is expected


def test_skips_unusable_rows_and_unknown_formulas():
    rows = [ROW, ROW | {"weightG": 0}, ROW | {"timestamp": None}]
    assert len(vesync.parse(rows, SCALE)) == 1
    assert vesync.parse([ROW], {"deviceType": "EFS-C651-US"})[0].impedance == 0

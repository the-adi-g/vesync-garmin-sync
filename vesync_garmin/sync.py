"""Decide which weigh-ins to send, send them, and check that they arrived."""

import json
import logging
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .garmin import GarminAccount
from .readings import Composition, Reading

log = logging.getLogger(__name__)


class MemberError(Exception):
    """It is unclear whose weigh-ins to send."""


class Delivered:
    """Weigh-ins confirmed on Garmin.

    Remembering them means one you delete from Garmin stays deleted.
    """

    def __init__(self, path: Path) -> None:
        self._path = path
        self._seen: set[int] = set(json.loads(path.read_text())) if path.exists() else set()

    def __contains__(self, reading: Reading) -> bool:
        return reading.timestamp in self._seen

    def add(self, readings: list[Reading]) -> None:
        self._seen.update(r.timestamp for r in readings)
        temp = self._path.with_suffix(".tmp")
        temp.write_text(json.dumps(sorted(self._seen)))
        os.replace(temp, self._path)


@dataclass
class Result:
    already_there: list[Reading] = field(default_factory=list)
    uploaded: list[Reading] = field(default_factory=list)
    unconfirmed: list[Reading] = field(default_factory=list)
    would_upload: list[Reading] = field(default_factory=list)  # dry runs only


def select(readings: list[Reading], member: str | None, since: float) -> list[Reading]:
    """One person's weigh-ins since a time. Never guesses between people."""
    members = sorted({r.member for r in readings})
    if member is None:
        if len(members) > 1:
            raise MemberError(
                f"This scale has weigh-ins from several people: {', '.join(members)}. "
                "Run `uv run vesync-garmin login` to pick yours."
            )
    elif readings and member not in members:
        log.warning("No weigh-ins from member %s; VeSync has %s", member, members)
    return [
        r for r in readings if r.timestamp >= since and member in (None, r.member)
    ]


def sync(
    readings: list[Reading],
    garmin: GarminAccount,
    delivered: Delivered,
    body_of: Callable[[Reading], Composition | None],
    *,
    dry_run: bool = False,
    checks: int = 6,
    wait: Callable[[float], None] = time.sleep,
) -> Result:
    pending = [r for r in readings if r not in delivered]
    to_send = garmin.missing(pending)
    result = Result(already_there=[r for r in pending if r not in to_send])
    if dry_run:
        result.would_upload = to_send
        return result
    if result.already_there:
        delivered.add(result.already_there)

    sent: list[Reading] = []
    try:
        for reading in to_send:
            garmin.upload(reading, body_of(reading))
            sent.append(reading)
    finally:
        # Garmin processes uploads in the background, so look until they show up.
        # Any that don't are checked again, and re-sent if missing, next time.
        result.unconfirmed = sent
        for attempt in range(checks if sent else 0):
            if attempt:
                wait(5)
            result.unconfirmed = garmin.missing(sent)
            if not result.unconfirmed:
                break
        result.uploaded = [r for r in sent if r not in result.unconfirmed]
        if result.uploaded:
            delivered.add(result.uploaded)
    return result

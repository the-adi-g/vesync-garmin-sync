"""Read and write weigh-ins on Garmin Connect."""

import logging
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path

from garminconnect import Garmin, GarminConnectAuthenticationError

from .readings import Composition, Reading

log = logging.getLogger(__name__)

# A weigh-in this close to one already on Garmin is the same weigh-in.
SAME_WEIGH_IN_SECONDS = 120


class UploadError(Exception):
    """Garmin received the weigh-in but refused it."""


class GarminAccount:
    def __init__(self, api: Garmin) -> None:
        self._api = api

    @classmethod
    def resume(cls, token_dir: Path) -> "GarminAccount":
        """Log in with the saved session. Never prompts."""
        if not (token_dir / "garmin_tokens.json").exists():
            raise GarminConnectAuthenticationError("Not logged in to Garmin")
        api = Garmin()
        api.login(str(token_dir))
        return cls(api)

    @classmethod
    def log_in(
        cls, email: str, password: str, token_dir: Path, ask_code: Callable[[], str]
    ) -> "GarminAccount":
        api = Garmin(email, password, prompt_mfa=ask_code)
        api.login()
        api.client.dump(str(token_dir))
        return cls(api)

    def timestamps(self, readings: list[Reading]) -> list[int]:
        """Times (epoch seconds) of Garmin's weigh-ins on the readings' dates."""
        if not readings:
            return []
        dates = [r.taken_at.date() for r in readings]
        # A day either side, in case Garmin's time zone differs from this Mac's.
        start = min(dates) - timedelta(days=1)
        end = max(max(dates), min(max(dates) + timedelta(days=1), date.today()))
        reply = self._api.get_weigh_ins(start.isoformat(), end.isoformat()) or {}
        return [
            int(entry["timestampGMT"] / 1000)
            for day in reply.get("dailyWeightSummaries") or []
            for entry in day.get("allWeightMetrics") or []
            if entry.get("timestampGMT")
        ]

    def missing(self, readings: list[Reading]) -> list[Reading]:
        """The readings Garmin does not have yet."""
        existing = self.timestamps(readings)
        return [
            r
            for r in readings
            if not any(abs(r.timestamp - t) <= SAME_WEIGH_IN_SECONDS for t in existing)
        ]

    def upload(self, reading: Reading, body: Composition | None) -> None:
        when = reading.taken_at.isoformat()
        if body is None:
            self._api.add_weigh_in(reading.weight_kg, "kg", when)
            return
        response = self._api.add_body_composition(
            when,
            weight=reading.weight_kg,
            percent_fat=body.body_fat_pct,
            percent_hydration=body.water_pct,
            bone_mass=body.bone_kg,
            muscle_mass=body.muscle_kg,
            basal_met=body.bmr_kcal,
            visceral_fat_rating=body.visceral_fat,
            bmi=body.bmi,
        )
        try:
            result = response.json().get("detailedImportResult") or {}
        except (ValueError, AttributeError):
            result = {}
        if result.get("failures"):
            raise UploadError(f"Garmin rejected the upload: {result['failures']}")

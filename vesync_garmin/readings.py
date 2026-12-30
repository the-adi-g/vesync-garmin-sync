"""Weigh-ins, and the body composition the VeSync app derives from them."""

from dataclasses import dataclass
from datetime import datetime
from math import floor

# VeSync's gender codes -> index into the (male, female) constants below.
_SEX = {"2": 0, "1": 1}


@dataclass(frozen=True)
class Reading:
    timestamp: int  # epoch seconds
    weight_kg: float
    member: str = "main"  # household member; "main" is the account owner
    impedance: float = 0
    height_cm: float = 0
    age: int = 0
    gender: str = ""

    @property
    def taken_at(self) -> datetime:
        """Local time, with its UTC offset."""
        return datetime.fromtimestamp(self.timestamp).astimezone()


@dataclass(frozen=True)
class Composition:
    bmi: float
    body_fat_pct: float
    water_pct: float
    muscle_kg: float
    bone_kg: float
    visceral_fat: int
    bmr_kcal: int


def composition(r: Reading, *, athlete: bool = False) -> Composition | None:
    """Derive body composition, or None if the weigh-in lacks what that needs.

    VeSync's cloud stores only weight and impedance; the app works out the rest
    on the phone. These are the app's formulas for most Etekcity scales, as
    reverse-engineered in github.com/ronnnnnnnnnnnnn/etekcity_esf551_ble (MIT).
    """
    sex = _SEX.get(r.gender)
    if sex is None or r.impedance <= 0 or r.height_cm <= 0 or r.age <= 0:
        return None

    bmi = floor(r.weight_kg / (r.height_cm / 100) ** 2 * 100) / 100
    fat = (
        (0.103, 0.097)[sex] * r.age
        + (1.524, 1.545)[sex] * bmi
        - 500 / r.impedance
        - (22.0, 12.7)[sex]
    )
    if athlete:
        fat = fat / (3.5, 3.0)[sex] + bmi / (3.0, 2.4)[sex]
    fat = max(5.0, min(75.0, floor(fat * 10) / 10))

    lean = round(r.weight_kg * (1 - fat / 100), 2)
    bone = max(1.0, (0.05, 0.06)[sex] * lean)
    muscle = lean - bone
    water = (0.76, 0.73)[sex] * muscle / r.weight_kg * 100
    visceral = int(
        (0.8666, 0.8895)[sex] * bmi
        + (0.0082, 0.0943)[sex] * fat
        + (0.026, -0.0534)[sex] * (r.weight_kg - lean)
        - (14.2692, 16.215)[sex]
    )
    return Composition(
        bmi=bmi,
        body_fat_pct=fat,
        water_pct=max(10.0, min(80.0, round(water, 1))),
        muscle_kg=round(muscle, 2),
        bone_kg=round(bone, 2),
        visceral_fat=max(1, min(30, visceral)),
        bmr_kcal=max(900, min(2500, int(lean * 21.6 + 370))),
    )

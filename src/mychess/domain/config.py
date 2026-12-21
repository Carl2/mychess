from __future__ import annotations

import random
from dataclasses import dataclass

from pymonad.maybe import Just, Maybe

PRESETS_SECONDS: dict[str, int | None] = {
    "3m": 180, "10m": 600, "1h": 3600, "unlimited": None,
}
SIDES = ("white", "black", "random")


@dataclass(frozen=True)
class GameConfig:
    preset: str = "10m"
    increment: int = 0  # seconds
    side: str = "white"  # creator's side: white/black/random

    @property
    def base_seconds(self) -> int | None:
        return PRESETS_SECONDS[self.preset]

    @property
    def unlimited(self) -> bool:
        return self.base_seconds is None


def make_config(preset="10m", increment=0, side="white") -> Maybe:
    if preset not in PRESETS_SECONDS:
        return Maybe(f"unknown time preset: {preset}", False)
    if side not in SIDES:
        return Maybe(f"unknown side: {side}", False)
    if not isinstance(increment, int) or increment < 0:
        return Maybe("increment must be a non-negative integer", False)
    return Just(GameConfig(preset, increment, side))


def resolve_side(side: str, rng: random.Random | None = None) -> str:
    if side == "random":
        return (rng or random).choice(["white", "black"])
    return side

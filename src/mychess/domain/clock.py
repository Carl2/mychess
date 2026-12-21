from __future__ import annotations

from dataclasses import dataclass, replace

from .config import GameConfig


@dataclass(frozen=True)
class Clock:
    white_ms: int | None
    black_ms: int | None
    increment_ms: int
    turn: str = "white"
    since_ms: int = 0  # timestamp when current side's clock started
    running: bool = True  # False once the game is over


def make_clock(cfg: GameConfig, now_ms: int) -> Clock:
    base = None if cfg.unlimited else cfg.base_seconds * 1000
    return Clock(base, base, cfg.increment * 1000, "white", now_ms)


def _remaining(c: Clock, side: str) -> int | None:
    return c.white_ms if side == "white" else c.black_ms


def remaining_ms(c: Clock, now_ms: int) -> int | None:
    base = _remaining(c, c.turn)
    if base is None or not c.running:
        return base
    return base - (now_ms - c.since_ms)


def expired(c: Clock, now_ms: int) -> bool:
    r = remaining_ms(c, now_ms)
    return c.running and r is not None and r <= 0


def deadline_ms(c: Clock) -> int | None:
    base = _remaining(c, c.turn)
    return None if base is None or not c.running else c.since_ms + base


def switch(c: Clock, now_ms: int) -> Clock:
    """Deduct elapsed from mover, add increment, hand the clock over."""
    other = "black" if c.turn == "white" else "white"
    r = remaining_ms(c, now_ms)
    if r is None:
        return replace(c, turn=other, since_ms=now_ms)
    r += c.increment_ms
    field = "white_ms" if c.turn == "white" else "black_ms"
    return replace(c, **{field: r}, turn=other, since_ms=now_ms)


def stop(c: Clock, now_ms: int) -> Clock:
    """Freeze the clock at the finish time (deducts the mover's elapsed time, floor 0)."""
    r = remaining_ms(c, now_ms)
    if r is None:
        return replace(c, running=False)
    field = "white_ms" if c.turn == "white" else "black_ms"
    return replace(c, **{field: max(r, 0)}, running=False, since_ms=now_ms)

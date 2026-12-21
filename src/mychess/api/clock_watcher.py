"""Background task: flag expired clocks and abort games with no first move.
Every step returns Just(game id) when it ended the game, else a failed Maybe
carrying the reason; failures are logged by `run`, never swallowed."""
from __future__ import annotations

import asyncio
import logging

from pymonad.maybe import Just, Maybe

from mychess.domain import Game, GameStatus, deadline_ms
from mychess.service import GameService
from mychess.store import abind

log = logging.getLogger(__name__)

NOT_DUE = "not due"


def _fail(msg: str) -> Maybe:
    return Maybe(msg, False)


def _active(g: Game) -> Maybe:
    ok = g.status is GameStatus.ACTIVE and g.clock is not None
    return Just(g) if ok else _fail(NOT_DUE)


def _abort_step(svc: GameService, timeout_s: int):
    async def step(g: Game) -> Maybe:
        if g.ply > 0:
            return Just(g)
        return (await svc.abort_no_first_move(g.id, timeout_s)).map(lambda _: g.id) \
            if _first_move_overdue(svc, g, timeout_s) else Just(g)
    return step


def _first_move_overdue(svc: GameService, g: Game, timeout_s: int) -> bool:
    return svc.now() >= g.clock.since_ms + timeout_s * 1000


def _flag_step(svc: GameService):
    async def step(g: Game) -> Maybe:
        d = deadline_ms(g.clock)  # None for unlimited: never flagged
        if d is None or svc.now() < d:
            return _fail(NOT_DUE)
        return (await svc.flag_timeout(g.id)).map(lambda _: g.id)
    return step


async def check_game(svc: GameService, first_move_timeout: int, g: Game) -> Maybe:
    """Just(game id) if the game was ended now, failed Maybe otherwise."""
    async def first_move(g: Game) -> Maybe:
        r = await _abort_step(svc, first_move_timeout)(g)
        if r.is_just() and isinstance(r.value, str):
            return Just(("ended", r.value))
        return Just(("open", g)) if r.is_just() else r

    async def timeout(state) -> Maybe:
        kind, v = state
        if kind == "ended":
            return Just(v)
        return await _flag_step(svc)(v)

    return await abind(await abind(_active(g), first_move), timeout)


async def sweep(svc: GameService, first_move_timeout: int) -> list[Maybe]:
    """One pass: the results of all games that were ended or hit a real error."""
    results = [await check_game(svc, first_move_timeout, g)
               for g in await svc.store.list_games()]
    return [r for r in results if r.is_just() or r.value != NOT_DUE]


async def run(svc: GameService, first_move_timeout: int, interval: float = 0.5) -> None:
    """Loop until cancelled (cancellation is the only way out)."""
    while True:
        for r in await sweep(svc, first_move_timeout):
            if r.is_just():
                log.info("clock watcher ended game %s", r.value)
            else:
                log.warning("clock watcher: %s", r.value)
        await asyncio.sleep(interval)

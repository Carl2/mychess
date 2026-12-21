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


def _first_move_deadline(g: Game, timeout_s: int) -> int | None:
    return g.clock.since_ms + timeout_s * 1000 if g.ply == 0 else None


def _due(svc: GameService, g: Game, timeout_s: int) -> Maybe:
    """Just(("abort"|"flag")) for the earlier passed deadline (tie: flag)."""
    now = svc.now()
    cands = [(d, k) for d, k in ((deadline_ms(g.clock), "flag"),
                                 (_first_move_deadline(g, timeout_s), "abort"))
             if d is not None and now >= d]
    return Just(min(cands)[1]) if cands else _fail(NOT_DUE)


async def check_game(svc: GameService, first_move_timeout: int, g: Game) -> Maybe:
    """Just(game id) if the game was ended now, failed Maybe otherwise.
    If both deadlines have passed, the earlier one decides the outcome."""
    async def end(kind: str) -> Maybe:
        r = await (svc.abort_no_first_move(g.id, first_move_timeout)
                   if kind == "abort" else svc.flag_timeout(g.id))
        return r.map(lambda _: g.id)

    return await abind(_due(svc, g, first_move_timeout) if _active(g).is_just()
                       else _fail(NOT_DUE), end)


async def _safe_check(svc: GameService, timeout: int, g: Game) -> Maybe:
    try:
        return await check_game(svc, timeout, g)
    except Exception as e:  # isolate one bad game from the rest
        log.exception("clock watcher: game %s", g.id)
        return _fail(f"check failed for {g.id}: {e}")


async def sweep(svc: GameService, first_move_timeout: int) -> list[Maybe]:
    """One pass: the results of all games that were ended or hit a real error."""
    results = [await _safe_check(svc, first_move_timeout, g)
               for g in await svc.store.list_games()]
    return [r for r in results if r.is_just() or r.value != NOT_DUE]


async def run(svc: GameService, first_move_timeout: int, interval: float = 0.5) -> None:
    """Loop until cancelled. A failing sweep is logged and retried."""
    while True:
        try:
            for r in await sweep(svc, first_move_timeout):
                if r.is_just():
                    log.info("clock watcher ended game %s", r.value)
                else:
                    log.warning("clock watcher: %s", r.value)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("clock watcher sweep failed; retrying")
        await asyncio.sleep(interval)

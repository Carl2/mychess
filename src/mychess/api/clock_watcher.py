"""Background task: flag expired clocks and abort games with no first move."""
from __future__ import annotations

import asyncio
import logging

from mychess.domain import GameStatus, deadline_ms
from mychess.service import GameService

log = logging.getLogger(__name__)


async def sweep(svc: GameService, first_move_timeout: int) -> list[str]:
    """One pass; returns ids of games ended."""
    ended = []
    for g in await svc.store.list_games():
        if g.status is not GameStatus.ACTIVE or g.clock is None:
            continue
        now = svc.now()
        if g.ply == 0:
            r = await svc.abort_no_first_move(g.id, first_move_timeout)
            if r.is_just():
                ended.append(g.id)
                continue
        d = deadline_ms(g.clock)  # None for unlimited: never flagged
        if d is not None and now >= d:
            if (await svc.flag_timeout(g.id)).is_just():
                ended.append(g.id)
    return ended


async def run(svc: GameService, first_move_timeout: int, interval: float = 0.5) -> None:
    while True:
        try:
            await sweep(svc, first_move_timeout)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("clock watcher sweep failed")
        await asyncio.sleep(interval)

"""Commentator: watches a game, posts per-ply comments (latest wins) and a final summary."""
from __future__ import annotations

import asyncio
from typing import AsyncIterator, Callable

from pymonad.maybe import Just, Maybe

from .client import Api

SYSTEM = "You are a lively chess commentator. Reply with one or two short sentences."


def ply_prompt(ev: dict) -> str:
    return (f"Ply {ev['ply']}: {ev['san']} was just played. Position FEN: {ev['fen']}. "
            "Comment on the move.")


def summary_prompt(replay: dict) -> str:
    g = replay["game"]
    moves = " ".join(g.get("moves", []))
    return (f"The game is over. Result {g.get('result')} ({g.get('reason')}). "
            f"Moves: {moves}. Write a short summary of the whole game.")


async def comment_ply(api: Api, llm: Callable, gid: str, ev: dict) -> Maybe:
    r = await llm([{"role": "system", "content": SYSTEM},
                   {"role": "user", "content": ply_prompt(ev)}])
    if r.is_nothing():
        return r
    return await api.comment(gid, ev["ply"], r.value)


async def final_summary(api: Api, llm: Callable, gid: str) -> Maybe:
    rp = await api.replay(gid)
    if rp.is_nothing():
        return rp
    r = await llm([{"role": "system", "content": SYSTEM},
                   {"role": "user", "content": summary_prompt(rp.value)}])
    if r.is_nothing():
        return r
    return await api.comment(gid, len(rp.value["game"].get("moves", [])), r.value, final=True)


def wanted(ev: dict, every_nth: int) -> bool:
    return ev["type"] == "move" and ev["ply"] % every_nth == 0


async def run(api: Api, llm: Callable, events: AsyncIterator[dict], gid: str,
              every_nth: int = 1) -> Maybe:
    """Never blocks the event loop on the LLM: a new move cancels the stale comment."""
    pending: asyncio.Task | None = None
    async for ev in events:
        if ev["type"] == "move" and wanted(ev, every_nth):
            if pending is not None and not pending.done():
                pending.cancel()
            pending = asyncio.create_task(comment_ply(api, llm, gid, ev))
        elif ev["type"] == "move" and pending is not None and not pending.done():
            pending.cancel()  # stale even though this ply is skipped
        elif ev["type"] == "status" and ev["status"] in ("finished", "aborted"):
            if pending is not None and not pending.done():
                pending.cancel()
            return await final_summary(api, llm, gid)
    if pending is not None:
        await asyncio.gather(pending, return_exceptions=True)
    return Just(None)

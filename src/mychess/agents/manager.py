"""Runs LLM players and commentators inside the app process, one asyncio task each.

The agents are ordinary API clients: they talk to the app over its own HTTP/WS URL,
exactly like `python -m mychess.agents`. At most one player and one commentator per
game. A task ends by itself when the game is over (the commentator first posts the
final summary); it is cancelled when the game is deleted or the app shuts down.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from functools import partial
from typing import Awaitable, Callable

import httpx
from pymonad.maybe import Just, Maybe

from mychess.config import LlmProfile
from . import commentator, llm_player
from .client import Api, ws_events
from .llm import complete

ROLES = ("player", "commentator")
log = logging.getLogger(__name__)

# runner(role, game_id, profile, name, report) -> Maybe; report(str | None) sets/clears the last error
Runner = Callable[[str, str, LlmProfile, str, Callable[[str | None], None]], Awaitable[Maybe]]


def http_runner(base_url: str, every_nth: int = 1) -> Runner:
    async def run(role, gid, profile, name, report) -> Maybe:
        async with httpx.AsyncClient() as client:
            api, llm = Api(client, base_url), partial(complete, client, profile)
            events = ws_events(base_url, gid)
            if role == "player":
                return await llm_player.run(api, llm, events, gid, name, report)
            return await commentator.run(api, llm, events, gid, every_nth)
    return run


@dataclass
class Agent:
    game_id: str
    role: str
    profile: str          # profile name, "" = default [llm]
    name: str
    state: str = "running"   # running | stopped | failed
    error: str | None = None
    task: asyncio.Task | None = field(default=None, repr=False)

    def public(self) -> dict:
        return {"game_id": self.game_id, "role": self.role, "profile": self.profile,
                "name": self.name, "state": self.state, "error": self.error}


class AgentManager:
    def __init__(self, runner: Runner):
        self.runner = runner
        self.agents: dict[tuple[str, str], Agent] = {}

    def list(self, gid: str) -> list[dict]:
        return [a.public() for (g, _), a in self.agents.items() if g == gid]

    def running(self) -> set[str]:
        return {g for (g, _), a in self.agents.items() if a.state == "running"}

    def start(self, gid: str, role: str, profile_name: str, profile: LlmProfile, name: str) -> Maybe:
        """Just(public agent dict) or a failed Maybe ('conflict: ...' if one is already running)."""
        if role not in ROLES:
            return Maybe(f"unknown role: {role}", False)
        cur = self.agents.get((gid, role))
        if cur is not None and cur.state == "running":
            return Maybe(f"conflict: a {role} is already running for game {gid}", False)
        ag = Agent(gid, role, profile_name, name)
        self.agents[(gid, role)] = ag
        ag.task = asyncio.create_task(self._run(ag, profile))
        return Just(ag.public())

    async def _run(self, ag: Agent, profile: LlmProfile) -> None:
        def report(msg: str | None) -> None:
            ag.error = msg
        try:
            r = await self.runner(ag.role, ag.game_id, profile, ag.name, report)
            if r.is_nothing():
                ag.state, ag.error = "failed", str(r.value)
                log.warning("%s for game %s failed: %s", ag.role, ag.game_id, r.value)
            else:
                ag.state, ag.error = "stopped", None
        except asyncio.CancelledError:
            ag.state = "stopped"
            raise
        except Exception as e:  # noqa: BLE001 - an agent must never take the app down
            ag.state, ag.error = "failed", f"{type(e).__name__}: {e}"
            log.exception("%s for game %s crashed", ag.role, ag.game_id)

    async def _cancel(self, ag: Agent) -> None:
        if ag.task is not None and not ag.task.done():
            ag.task.cancel()
            await asyncio.gather(ag.task, return_exceptions=True)
        if ag.state == "running":
            ag.state = "stopped"

    async def stop(self, gid: str, role: str) -> Maybe:
        ag = self.agents.get((gid, role))
        if ag is None:
            return Maybe(f"unknown agent: {role} of game {gid}", False)
        await self._cancel(ag)
        return Just(ag.public())

    async def stop_game(self, gid: str) -> None:
        """Cancel and forget all agents of a game (the game was deleted)."""
        for key in [k for k in self.agents if k[0] == gid]:
            await self._cancel(self.agents.pop(key))

    async def shutdown(self) -> None:
        await asyncio.gather(*(self._cancel(a) for a in self.agents.values()))

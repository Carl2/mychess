"""FastAPI app factory."""
from __future__ import annotations

import asyncio
import contextlib
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from mychess.agents.manager import AgentManager, http_runner
from mychess.config import Config
from mychess.service import GameService
from mychess.store import connect
from . import agents, clock_watcher, rest_api, tts, ws_gateway

STATIC = Path(__file__).resolve().parent.parent / "static"


def self_url(config: Config) -> str:
    host = config.server.host
    return f"http://{'127.0.0.1' if host in ('', '0.0.0.0', '::') else host}:{config.server.port}"


def create_app(config: Config | None = None, svc: GameService | None = None,
               watcher_interval: float = 0.5, agent_runner=None) -> FastAPI:
    """`agent_runner` replaces the HTTP agent runner (tests)."""
    config = config or Config()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        own = svc is None
        app.state.svc = svc or GameService(await connect(config.nats))
        task = asyncio.create_task(clock_watcher.run(
            app.state.svc, config.game.first_move_timeout, watcher_interval))
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            await app.state.agents.shutdown()
            if own:
                await app.state.svc.store.close()

    app = FastAPI(title="mychess", version="0.1.0", lifespan=lifespan)
    app.state.config = config
    app.state.agents = AgentManager(
        agent_runner or http_runner(self_url(config), config.commentator.every_nth))
    app.include_router(rest_api.router)
    app.include_router(agents.router)
    app.include_router(tts.router)
    app.include_router(ws_gateway.router)
    STATIC.mkdir(exist_ok=True)
    app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
    return app

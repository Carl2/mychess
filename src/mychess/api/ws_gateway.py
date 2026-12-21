"""WS /ws/games/{id}: pushes live move/chat/comment/status events as JSON.
Failures are sent to the client as {"type": "error", "message": ...} and logged."""
from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import asdict

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pymonad.maybe import Just, Maybe

from mychess.store.codec import event_from_bytes

router = APIRouter()
log = logging.getLogger(__name__)


def decode(data: bytes) -> Maybe:
    try:
        return Just(asdict(event_from_bytes(data)))
    except (ValueError, KeyError, TypeError) as e:
        return Maybe(f"undecodable event: {e}", False)


async def send(ws: WebSocket, payload: dict) -> Maybe:
    """Just(payload), or a failed Maybe if the client is gone (real disconnect)."""
    try:
        await ws.send_text(json.dumps(payload))
        return Just(payload)
    except (WebSocketDisconnect, RuntimeError) as e:
        return Maybe(f"client gone: {e}", False)


async def push(ws: WebSocket, data: bytes) -> Maybe:
    d = decode(data)
    if d.is_nothing():
        log.warning("ws: %s", d.value)
        return await send(ws, {"type": "error", "message": d.value})
    return await send(ws, d.value)


@router.websocket("/ws/games/{gid}")
async def game_ws(ws: WebSocket, gid: str):
    svc = ws.app.state.svc
    await ws.accept()
    g = await svc.get_game(gid)
    if g.is_nothing():
        await send(ws, {"type": "error", "message": g.value})
        await ws.close(code=4404)
        return
    q: asyncio.Queue = asyncio.Queue()

    async def on_msg(m):
        q.put_nowait(m.data)

    sub = await svc.store.nc.subscribe(f"game.{gid}.>", cb=on_msg)

    async def drain() -> Maybe:
        """Reads until the client disconnects (the normal end of a session)."""
        try:
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            return Maybe("client disconnected", False)

    watcher = asyncio.create_task(drain())
    try:
        while True:
            getter = asyncio.create_task(q.get())
            done, _ = await asyncio.wait({getter, watcher},
                                         return_when=asyncio.FIRST_COMPLETED)
            if getter not in done:
                getter.cancel()
                break
            if (await push(ws, getter.result())).is_nothing():
                break
    finally:
        watcher.cancel()
        await sub.unsubscribe()

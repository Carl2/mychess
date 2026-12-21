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


QUEUE_MAX = 1000


@router.websocket("/ws/games/{gid}")
async def game_ws(ws: WebSocket, gid: str):
    """Subscribe first, then send a snapshot, so no event can fall in the gap.
    Clients dedupe by ply. A client too slow to keep up is disconnected (4429)
    and must reconnect to resync from a fresh snapshot."""
    from .rest_api import game_json
    svc = ws.app.state.svc
    await ws.accept()
    q: asyncio.Queue = asyncio.Queue(maxsize=QUEUE_MAX)
    overflow = asyncio.Event()

    async def on_msg(m):
        try:
            q.put_nowait(m.data)
        except asyncio.QueueFull:
            overflow.set()

    try:
        sub = await svc.store.nc.subscribe(f"game.{gid}.>", cb=on_msg)
    except Exception as e:
        log.exception("ws subscribe failed")
        await send(ws, {"type": "error", "message": f"subscribe failed: {e}"})
        await _close(ws, 1011)
        return
    tasks: list[asyncio.Task] = []
    try:
        g = await svc.get_game(gid)
        if g.is_nothing():
            await send(ws, {"type": "error", "message": g.value})
            await _close(ws, 4404)
            return
        if (await send(ws, {"type": "snapshot",
                            "game": game_json(g.value, svc.now())})).is_nothing():
            return

        async def drain() -> Maybe:
            """Reads until the client disconnects (the normal end of a session)."""
            try:
                while True:
                    await ws.receive_text()
            except WebSocketDisconnect:
                return Maybe("client disconnected", False)
            except Exception as e:
                log.warning("ws receive failed: %s", e)
                return Maybe(f"receive failed: {e}", False)

        reader = asyncio.create_task(drain())
        tasks.append(reader)
        while True:
            getter = asyncio.create_task(q.get())
            tasks.append(getter)
            full = asyncio.create_task(overflow.wait())
            tasks.append(full)
            done, _ = await asyncio.wait({getter, reader, full},
                                         return_when=asyncio.FIRST_COMPLETED)
            if full in done:
                log.warning("ws: slow client on game %s, disconnecting", gid)
                await _close(ws, 4429)
                break
            if getter not in done:
                break
            full.cancel()
            if (await push(ws, getter.result())).is_nothing():
                break
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await sub.unsubscribe()


async def _close(ws: WebSocket, code: int) -> None:
    try:
        await ws.close(code=code)
    except RuntimeError:
        pass

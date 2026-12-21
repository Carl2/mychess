"""WS /ws/games/{id}: pushes live move/chat/comment/status events as JSON."""
from __future__ import annotations

import asyncio
import json
from dataclasses import asdict

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from mychess.store.codec import event_from_bytes

router = APIRouter()


@router.websocket("/ws/games/{gid}")
async def game_ws(ws: WebSocket, gid: str):
    svc = ws.app.state.svc
    if (await svc.get_game(gid)).is_nothing():
        await ws.close(code=4404)
        return
    await ws.accept()
    q: asyncio.Queue = asyncio.Queue()

    async def on_msg(m):
        q.put_nowait(m.data)

    sub = await svc.store.nc.subscribe(f"game.{gid}.>", cb=on_msg)

    async def drain():  # notice client disconnects
        try:
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            pass

    watcher = asyncio.create_task(drain())
    try:
        while not watcher.done():
            getter = asyncio.create_task(q.get())
            done, _ = await asyncio.wait({getter, watcher},
                                         return_when=asyncio.FIRST_COMPLETED)
            if getter not in done:
                getter.cancel()
                break
            await ws.send_text(json.dumps(asdict(event_from_bytes(getter.result()))))
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        watcher.cancel()
        await sub.unsubscribe()

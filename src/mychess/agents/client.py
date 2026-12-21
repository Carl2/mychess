"""REST + WS client for the mychess API. REST calls return Maybe."""
from __future__ import annotations

import json
from typing import AsyncIterator

import httpx
from pymonad.maybe import Just, Maybe


class Api:
    def __init__(self, client: httpx.AsyncClient, base_url: str):
        self.client, self.base = client, base_url.rstrip("/")

    async def _call(self, method: str, path: str, **kw) -> Maybe:
        try:
            r = await self.client.request(method, f"{self.base}/api{path}", **kw)
        except httpx.HTTPError as e:
            return Maybe(f"api unreachable: {e}", False)
        if r.status_code >= 400:
            try:
                msg = r.json().get("detail", r.text)
            except ValueError:
                msg = r.text
            return Maybe(str(msg), False)
        return Just(r.json())

    def game(self, gid): return self._call("GET", f"/games/{gid}")
    def legal_moves(self, gid): return self._call("GET", f"/games/{gid}/legal-moves")
    def replay(self, gid): return self._call("GET", f"/games/{gid}/replay")
    def join(self, gid, player): return self._call("POST", f"/games/{gid}/join", json={"player": player})
    def move(self, gid, player, mv): return self._call("POST", f"/games/{gid}/moves", json={"player": player, "move": mv})
    def chat(self, gid, player, text): return self._call("POST", f"/games/{gid}/chat", json={"player": player, "text": text})
    def comment(self, gid, ply, text, final=False):
        return self._call("POST", f"/games/{gid}/comments", json={"ply": ply, "text": text, "final": final})


async def ws_events(base_url: str, gid: str, retry_for: float = 120.0,
                    delay: float = 1.0) -> AsyncIterator[dict]:
    """Live events of a game. Reconnects when the socket drops (e.g. the app
    restarts); after a reconnect a synthetic {"type": "status", "status":
    "reconnected"} is yielded so consumers re-read the game state. Ends when the
    server stays unreachable for `retry_for` seconds."""
    import asyncio
    import time
    import websockets
    url = base_url.rstrip("/").replace("http", "ws", 1) + f"/ws/games/{gid}"
    down_since, first = None, True
    while True:
        try:
            async with websockets.connect(url) as ws:
                down_since = None
                if not first:
                    yield {"type": "status", "status": "reconnected"}
                first = False
                async for raw in ws:
                    yield json.loads(raw)
        except websockets.ConnectionClosed as e:
            if e.rcvd is not None and e.rcvd.code == 4404:  # unknown / deleted game
                return
        except (OSError, websockets.WebSocketException):
            pass
        down_since = down_since or time.monotonic()
        if time.monotonic() - down_since > retry_for:
            return
        await asyncio.sleep(delay)

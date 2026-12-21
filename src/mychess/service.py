"""GameService: domain validation + persistence. Methods return Maybe-style results:
Just(value) or a failed Maybe whose value is the message."""
from __future__ import annotations

import time
import uuid
from typing import Callable

from pymonad.maybe import Just, Maybe

from mychess.domain import (ChatEvent, CommentEvent, Game, GameConfig, GameStatus,
                            StatusEvent, flag_timeout, join, new_game, play_move,
                            resign)
from mychess.store import ConflictError, Store



def _now() -> int:
    return int(time.time() * 1000)


def _fail(msg: str) -> Maybe:
    return Maybe(msg, False)


class GameService:
    def __init__(self, store: Store, now: Callable[[], int] = _now):
        self.store = store
        self.now = now

    async def _load(self, gid: str):
        r = await self.store.get_game(gid)
        return Just(r) if r else _fail(f"unknown game: {gid}")

    async def create_game(self, cfg: GameConfig, creator: str) -> Maybe:
        g = new_game(uuid.uuid4().hex[:12], cfg, creator)
        await self.store.create_game(g)
        return Just(g)

    async def get_game(self, gid: str) -> Maybe:
        return (await self._load(gid)).map(lambda r: r[0])

    async def join(self, gid: str, player: str) -> Maybe:
        loaded = await self._load(gid)
        if loaded.is_nothing():
            return loaded
        g, seq, rev = loaded.value
        res = join(g, player, self.now())
        if res.is_nothing():
            return res
        try:
            await self.store.put_game(res.value, seq, rev)
        except ConflictError:
            return _fail("game changed concurrently, retry")
        return res

    async def _finish(self, g: Game, seq: int, rev: int) -> None:
        ev = StatusEvent(g.id, g.status.value, g.result, g.reason, self.now())
        new_seq = await self.store.publish(g.id, "moves", ev, expected_last_seq=seq)
        await self.store.put_game(g, new_seq, rev)

    async def play_move(self, gid: str, player: str, text: str) -> Maybe:
        """Just((game, MoveEvent)). Concurrent writers: exactly one wins."""
        loaded = await self._load(gid)
        if loaded.is_nothing():
            return loaded
        g, seq, rev = loaded.value
        res = play_move(g, player, text, self.now())
        if res.is_nothing():
            return res
        ng, ev = res.value
        try:
            new_seq = await self.store.publish(gid, "moves", ev, expected_last_seq=seq)
            rev = await self.store.put_game(ng, new_seq, rev)
            if ng.status is GameStatus.FINISHED:
                await self._finish(ng, new_seq, rev)
        except ConflictError:
            return _fail("game changed concurrently, retry")
        return res

    async def _end(self, gid: str, step) -> Maybe:
        loaded = await self._load(gid)
        if loaded.is_nothing():
            return loaded
        g, seq, rev = loaded.value
        res = step(g)
        if res.is_nothing():
            return res
        try:
            await self._finish(res.value, seq, rev)
        except ConflictError:
            return _fail("game changed concurrently, retry")
        return res

    async def resign(self, gid: str, player: str) -> Maybe:
        return await self._end(gid, lambda g: resign(g, player, self.now()))

    async def flag_timeout(self, gid: str) -> Maybe:
        return await self._end(gid, lambda g: flag_timeout(g, self.now()))

    async def post_chat(self, gid: str, author: str, text: str) -> Maybe:
        return await self._post(gid, "chat", lambda: ChatEvent(gid, author, text, self.now()))

    async def post_comment(self, gid: str, ply: int, text: str, final: bool = False) -> Maybe:
        return await self._post(gid, "comment",
                                lambda: CommentEvent(gid, ply, text, final, self.now()))

    async def _post(self, gid: str, kind: str, mk) -> Maybe:
        loaded = await self._load(gid)
        if loaded.is_nothing():
            return loaded
        ev = mk()
        await self.store.publish(gid, kind, ev)
        return Just(ev)

    async def get_replay(self, gid: str) -> Maybe:
        loaded = await self._load(gid)
        if loaded.is_nothing():
            return loaded
        return Just(await self.store.replay(gid))

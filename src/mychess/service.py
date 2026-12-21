"""GameService: domain validation + persistence. Methods return Maybe-style results:
Just(value) or a failed Maybe whose value is the message."""
from __future__ import annotations

import time
import uuid
from typing import Callable

from pymonad.maybe import Just, Maybe

from mychess.domain import (abort_no_first_move, ChatEvent, CommentEvent, Game, GameConfig, GameStatus,
                            StatusEvent, flag_timeout, join, new_game, play_move,
                            resign)
from mychess.store import Store, abind



def _now() -> int:
    return int(time.time() * 1000)


def _fail(msg: str) -> Maybe:
    return Maybe(msg, False)


class GameService:
    def __init__(self, store: Store, now: Callable[[], int] = _now):
        self.store = store
        self.now = now

    async def create_game(self, cfg: GameConfig, creator: str) -> Maybe:
        g = new_game(uuid.uuid4().hex[:12], cfg, creator)
        return await self.store.create_game(g)

    async def get_game(self, gid: str) -> Maybe:
        return (await self.store.get_game(gid)).map(lambda r: r[0])

    async def delete_game(self, gid: str) -> Maybe:
        return await self.store.delete_game(gid)

    async def _commit(self, g: Game, seq: int, rev: int, ev) -> Maybe:
        """Publish ev (CAS on seq), then store g (CAS on rev); Just(new seq, rev)."""
        async def put(new_seq):
            return (await self.store.put_game(g, new_seq, rev)).map(lambda r: (new_seq, r))
        return await abind(
            await self.store.publish(g.id, "moves", ev, expected_last_seq=seq), put)

    async def _finish(self, g: Game, seq: int, rev: int) -> Maybe:
        ev = StatusEvent(g.id, g.status.value, g.result, g.reason, self.now())
        return await self._commit(g, seq, rev, ev)

    async def join(self, gid: str, player: str) -> Maybe:
        async def step(r):
            g, seq, rev = r
            async def start(ng):
                ev = StatusEvent(ng.id, ng.status.value, None, None, self.now())
                return (await self._commit(ng, seq, rev, ev)).map(lambda _: ng)
            return await abind(join(g, player, self.now()), start)
        return await abind(await self.store.get_game(gid), step)

    async def play_move(self, gid: str, player: str, text: str) -> Maybe:
        """Just((game, MoveEvent)). Concurrent writers: exactly one wins."""
        async def step(r):
            g, seq, rev = r
            async def commit(res):
                ng, ev = res
                async def after(sr):
                    new_seq, new_rev = sr
                    if ng.status is GameStatus.FINISHED:
                        return (await self._finish(ng, new_seq, new_rev)).map(lambda _: res)
                    return Just(res)
                return await abind(await self._commit(ng, seq, rev, ev), after)
            return await abind(play_move(g, player, text, self.now()), commit)
        return await abind(await self.store.get_game(gid), step)

    async def _end(self, gid: str, action) -> Maybe:
        async def step(r):
            g, seq, rev = r
            async def fin(ng):
                return (await self._finish(ng, seq, rev)).map(lambda _: ng)
            return await abind(action(g), fin)
        return await abind(await self.store.get_game(gid), step)

    async def resign(self, gid: str, player: str) -> Maybe:
        return await self._end(gid, lambda g: resign(g, player, self.now()))

    async def flag_timeout(self, gid: str) -> Maybe:
        return await self._end(gid, lambda g: flag_timeout(g, self.now()))

    async def abort_no_first_move(self, gid: str, timeout_s: int) -> Maybe:
        return await self._end(
            gid, lambda g: abort_no_first_move(g, self.now(), timeout_s))

    async def post_chat(self, gid: str, author: str, text: str) -> Maybe:
        return await self._post(gid, "chat", ChatEvent(gid, author, text, self.now()))

    async def post_comment(self, gid: str, ply: int, text: str, final: bool = False) -> Maybe:
        return await self._post(gid, "comment",
                                CommentEvent(gid, ply, text, final, self.now()))

    async def _post(self, gid: str, kind: str, ev) -> Maybe:
        async def pub(_):
            return (await self.store.publish(gid, kind, ev)).map(lambda _: ev)
        return await abind(await self.store.get_game(gid), pub)

    async def get_replay(self, gid: str) -> Maybe:
        async def rep(_):
            return Just(await self.store.replay(gid))
        return await abind(await self.store.get_game(gid), rep)

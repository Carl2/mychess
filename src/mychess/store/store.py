"""JetStream (events) + KV (game state, clocks) persistence."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from urllib.parse import urlparse

import nats
from pymonad.maybe import Just, Maybe
from nats.js.api import StreamConfig
from nats.js.errors import APIError, KeyWrongLastSequenceError, NoKeysError, NotFoundError

from mychess.config import NatsConfig
from mychess.domain import Game
from .codec import event_from_bytes, event_to_bytes, game_from_bytes, game_to_bytes

EXPECTED_LAST_SUBJ_SEQ = "Nats-Expected-Last-Subject-Sequence"
_KV_WRONG_LAST = 10071  # JetStream err_code: wrong last sequence


CONFLICT = "conflict: game changed concurrently, retry"


async def abind(m: Maybe, f) -> Maybe:
    """Async bind: run f(value) only if m is Just."""
    return await f(m.value) if not m.is_nothing() else m


def moves_subject(gid: str) -> str:
    return f"game.{gid}.moves"


def subject(gid: str, kind: str) -> str:
    return f"game.{gid}.{kind}"


async def nats_available(cfg: NatsConfig, timeout: float = 1.0) -> bool:
    u = urlparse(cfg.url)
    try:
        _, w = await asyncio.wait_for(
            asyncio.open_connection(u.hostname or "localhost", u.port or 4222), timeout)
        w.close()
        return True
    except (OSError, asyncio.TimeoutError):
        return False


@dataclass
class Store:
    nc: object
    js: object
    kv: object
    stream: str

    # -- events (JetStream) --------------------------------------------------
    async def publish(self, gid: str, kind: str, ev,
                      expected_last_seq: int | None = None) -> Maybe:
        """Just(seq); with expected_last_seq the subject's last seq must match,
        otherwise a failed Maybe (conflict)."""
        hdrs = None if expected_last_seq is None else {
            EXPECTED_LAST_SUBJ_SEQ: str(expected_last_seq)}
        try:
            ack = await self.js.publish(subject(gid, kind), event_to_bytes(ev),
                                        stream=self.stream, headers=hdrs)
        except APIError as e:
            if e.err_code == _KV_WRONG_LAST:
                return Maybe(CONFLICT, False)
            return Maybe(f"store error: {e}", False)
        return Just(ack.seq)

    async def replay(self, gid: str) -> list:
        """All events (moves, chat, comments, status) of a game in stream order."""
        sub = await self.js.pull_subscribe(f"game.{gid}.>", stream=self.stream,
                                           config=None)
        out = []
        try:
            while True:
                try:
                    msgs = await sub.fetch(256, timeout=0.5)
                except (asyncio.TimeoutError, nats.errors.TimeoutError):
                    break
                for m in msgs:
                    out.append(event_from_bytes(m.data))
                    await m.ack()
                if (await sub.consumer_info()).num_pending == 0:
                    break
        finally:
            await sub.unsubscribe()
        return out

    # -- KV: game state + clocks --------------------------------------------
    async def get_game(self, gid: str) -> Maybe:
        """Just((game, last moves-subject seq, kv revision)) or failed Maybe."""
        try:
            e = await self.kv.get(gid)
        except (NotFoundError, KeyError):
            return Maybe(f"unknown game: {gid}", False)
        g, seq = game_from_bytes(e.value)
        return Just((g, seq, e.revision))

    async def create_game(self, g: Game) -> Maybe:
        try:
            await self.kv.create(g.id, game_to_bytes(g, 0))
        except APIError:
            return Maybe(f"game exists: {g.id}", False)
        return Just(g)

    async def put_game(self, g: Game, moves_seq: int, revision: int) -> Maybe:
        """Just(new revision), or a conflict if the revision is stale."""
        try:
            return Just(await self.kv.update(g.id, game_to_bytes(g, moves_seq), revision))
        except KeyWrongLastSequenceError:
            return Maybe(CONFLICT, False)

    async def delete_game(self, gid: str) -> Maybe:
        """Remove the game's state and all its events; Just(gid) or unknown game."""
        r = await self.get_game(gid)
        if r.is_nothing():
            return r
        await self.js.purge_stream(self.stream, subject=f"game.{gid}.>")
        await self.kv.purge(gid)
        return Just(gid)

    async def list_games(self) -> list[Game]:
        try:
            keys = await self.kv.keys()
        except (NotFoundError, NoKeysError):
            return []
        out = []
        for k in keys:
            r = await self.get_game(k)
            if not r.is_nothing():
                out.append(r.value[0])
        return out

    async def close(self) -> None:
        await self.nc.close()


async def connect(cfg: NatsConfig) -> Store:
    nc = await nats.connect(cfg.url, connect_timeout=2, max_reconnect_attempts=2)
    js = nc.jetstream()
    await js.add_stream(StreamConfig(name=cfg.stream, subjects=["game.>"]))
    kv = await js.create_key_value(bucket=f"{cfg.stream}_GAMES")
    return Store(nc, js, kv, cfg.stream)

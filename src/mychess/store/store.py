"""JetStream (events) + KV (game state, clocks) persistence."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from urllib.parse import urlparse

import nats
from nats.js.api import StreamConfig
from nats.js.errors import APIError, BucketNotFoundError, KeyWrongLastSequenceError, NotFoundError

from mychess.config import NatsConfig
from mychess.domain import Game
from .codec import event_from_bytes, event_to_bytes, game_from_bytes, game_to_bytes

EXPECTED_LAST_SUBJ_SEQ = "Nats-Expected-Last-Subject-Sequence"
_KV_WRONG_LAST = 10071  # JetStream err_code: wrong last sequence


class ConflictError(Exception):
    """Optimistic concurrency check failed: someone else wrote first."""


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
                      expected_last_seq: int | None = None) -> int:
        """Publish an event; with expected_last_seq the subject's last seq must match."""
        hdrs = None if expected_last_seq is None else {
            EXPECTED_LAST_SUBJ_SEQ: str(expected_last_seq)}
        try:
            ack = await self.js.publish(subject(gid, kind), event_to_bytes(ev),
                                        stream=self.stream, headers=hdrs)
        except APIError as e:
            if e.err_code == _KV_WRONG_LAST:
                raise ConflictError(str(e)) from e
            raise
        return ack.seq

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
    async def get_game(self, gid: str) -> tuple[Game, int, int] | None:
        """(game, last moves-subject seq, kv revision) or None."""
        try:
            e = await self.kv.get(gid)
        except (NotFoundError, KeyError):
            return None
        g, seq = game_from_bytes(e.value)
        return g, seq, e.revision

    async def create_game(self, g: Game) -> None:
        try:
            await self.kv.create(g.id, game_to_bytes(g, 0))
        except APIError as e:
            raise ConflictError(f"game exists: {g.id}") from e

    async def put_game(self, g: Game, moves_seq: int, revision: int) -> int:
        try:
            return await self.kv.update(g.id, game_to_bytes(g, moves_seq), revision)
        except KeyWrongLastSequenceError as e:
            raise ConflictError(str(e)) from e

    async def list_games(self) -> list[Game]:
        try:
            keys = await self.kv.keys()
        except NotFoundError:
            return []
        out = []
        for k in keys:
            r = await self.get_game(k)
            if r:
                out.append(r[0])
        return out

    async def close(self) -> None:
        await self.nc.close()


async def connect(cfg: NatsConfig) -> Store:
    nc = await nats.connect(cfg.url, connect_timeout=2, max_reconnect_attempts=2)
    js = nc.jetstream()
    await js.add_stream(StreamConfig(name=cfg.stream, subjects=["game.>"]))
    kv = await js.create_key_value(bucket=f"{cfg.stream}_GAMES")
    return Store(nc, js, kv, cfg.stream)

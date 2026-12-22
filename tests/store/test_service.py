import os
import asyncio
import uuid

import pytest

from mychess.config import NatsConfig
from mychess.domain import GameStatus, make_config
from mychess.service import GameService
from mychess.store import connect, nats_available

CFG = NatsConfig(url=os.environ.get("MYCHESS_TEST_NATS_URL", NatsConfig.url),
                 stream="MYCHESS_TEST_" + uuid.uuid4().hex[:6])


@pytest.fixture
async def svc():
    if not await nats_available(CFG):
        pytest.skip(f"NATS not reachable at {CFG.url}")
    store = await connect(CFG)
    yield GameService(store)
    await store.js.delete_stream(CFG.stream)
    await store.js.delete_key_value(f"{CFG.stream}_GAMES")
    await store.close()


async def started(svc, preset="10m"):
    g = (await svc.create_game(make_config(preset).value, "alice")).value
    (await svc.join(g.id, "bob")).value
    return g.id


async def test_play_and_replay(svc):
    gid = await started(svc)
    assert (await svc.play_move(gid, "alice", "e2e4")).is_just()
    assert (await svc.play_move(gid, "alice", "e7e5")).is_nothing()
    assert (await svc.post_chat(gid, "bob", "hi")).is_just()
    assert (await svc.play_move(gid, "bob", "e7e5")).is_just()
    assert (await svc.post_comment(gid, 1, "king pawn")).is_just()
    ev = (await svc.get_replay(gid)).value
    assert [e.type for e in ev] == ["status", "move", "chat", "move", "comment"]
    assert [e.uci for e in ev if e.type == "move"] == ["e2e4", "e7e5"]
    g = (await svc.get_game(gid)).value
    assert g.ply == 2 and g.clock.turn == "white"


async def test_join_publishes_active_status(svc):
    gid = await started(svc)
    ev = (await svc.get_replay(gid)).value
    assert ev[0].type == "status" and ev[0].status == "active"


async def test_concurrent_moves_one_wins(svc):
    gid = await started(svc)
    await svc.play_move(gid, "alice", "e2e4")
    r = await asyncio.gather(*[svc.play_move(gid, "bob", m)
                               for m in ("e7e5", "c7c5", "d7d5", "g8f6")])
    assert sum(x.is_just() for x in r) == 1
    ev = (await svc.get_replay(gid)).value
    assert len([e for e in ev if e.type == "move"]) == 2


async def test_resign_and_status(svc):
    gid = await started(svc, "unlimited")
    assert (await svc.resign(gid, "alice")).is_just()
    g = (await svc.get_game(gid)).value
    assert g.status is GameStatus.FINISHED and g.result == "0-1"
    ev = (await svc.get_replay(gid)).value
    assert ev[-1].type == "status" and ev[-1].reason == "resign"
    assert (await svc.play_move(gid, "bob", "e7e5")).is_nothing()


async def test_timeout(svc):
    t = [1000]
    svc.now = lambda: t[0]
    gid = await started(svc, "3m")
    t[0] += 181_000
    assert (await svc.flag_timeout(gid)).is_just()
    assert (await svc.get_game(gid)).value.result == "0-1"


async def test_checkmate_publishes_status(svc):
    gid = await started(svc)
    for p, m in [("alice", "f2f3"), ("bob", "e7e5"), ("alice", "g2g4"), ("bob", "d8h4")]:
        assert (await svc.play_move(gid, p, m)).is_just()
    ev = (await svc.get_replay(gid)).value
    assert ev[-1].type == "status" and ev[-1].result == "0-1"


async def test_unknown_game(svc):
    assert (await svc.get_replay("nope")).is_nothing()


async def test_delete_game(svc):
    gid = await started(svc)
    await svc.play_move(gid, "alice", "e2e4")
    assert (await svc.delete_game(gid)).is_just()
    assert (await svc.get_game(gid)).is_nothing()
    assert gid not in [g.id for g in await svc.store.list_games()]
    assert (await svc.delete_game(gid)).is_nothing()
    assert (await svc.get_replay(gid)).is_nothing()

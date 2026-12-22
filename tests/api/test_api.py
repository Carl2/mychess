import os
import time
import uuid

import pytest
from fastapi.testclient import TestClient

from mychess.api import create_app
from mychess.api.clock_watcher import sweep
from mychess.config import Config, NatsConfig
from mychess.service import GameService
from mychess.store import connect, nats_available

CFG = NatsConfig(url=os.environ.get("MYCHESS_TEST_NATS_URL", NatsConfig.url),
                 stream="MYCHESS_API_" + uuid.uuid4().hex[:6])


@pytest.fixture
def env():
    import asyncio
    if not asyncio.run(nats_available(CFG)):
        pytest.skip("NATS not reachable")
    t = [int(time.time() * 1000)]
    app = create_app(Config(nats=CFG), watcher_interval=3600)
    with TestClient(app) as c:
        app.state.svc.now = lambda: t[0]
        yield c, app, t
        s = app.state.svc.store
        c.portal.call(s.js.delete_stream, CFG.stream)
        c.portal.call(s.js.delete_key_value, f"{CFG.stream}_GAMES")


def start(c, preset="10m"):
    g = c.post("/api/games", json={"player": "alice", "preset": preset}).json()
    r = c.post(f"/api/games/{g['id']}/join", json={"player": "bob"})
    assert r.status_code == 200
    return g["id"]


def test_flow_and_replay(env):
    c, _, _ = env
    gid = start(c)
    assert len(c.get("/api/games").json()) >= 1
    assert c.post(f"/api/games/{gid}/moves", json={"player": "alice", "move": "e4"}).status_code == 200
    c.post(f"/api/games/{gid}/chat", json={"player": "bob", "text": "hi"})
    c.post(f"/api/games/{gid}/comments", json={"ply": 1, "text": "king pawn"})
    lm = c.get(f"/api/games/{gid}/legal-moves").json()
    assert lm["turn"] == "black" and len(lm["moves"]) == 20
    r = c.get(f"/api/games/{gid}/replay").json()
    assert r["plies"][1]["move"]["san"] == "e4"
    assert r["plies"][1]["comments"][0]["text"] == "king pawn"
    assert r["chat"][0]["text"] == "hi"
    assert "/api/games/{gid}/moves" in c.get("/openapi.json").json()["paths"]


def test_delete_game(env):
    c, _, _ = env
    gid = start(c)
    assert c.delete(f"/api/games/{gid}").status_code == 204
    assert c.get(f"/api/games/{gid}").status_code == 404
    assert gid not in [g["id"] for g in c.get("/api/games").json()]
    assert c.delete(f"/api/games/{gid}").status_code == 404


def test_move_validation_errors(env):
    c, _, _ = env
    gid = start(c)
    mv = lambda p, m: c.post(f"/api/games/{gid}/moves", json={"player": p, "move": m})
    assert mv("bob", "e5").status_code == 400          # not your turn
    assert mv("alice", "e5").status_code == 400        # illegal
    assert mv("alice", "zzz").status_code == 400       # garbage
    assert mv("alice", "").status_code == 422          # schema
    assert c.post("/api/games/nope/moves", json={"player": "a", "move": "e4"}).status_code == 404
    assert c.post("/api/games", json={"player": "a", "preset": "9h"}).status_code == 400


def test_timeout_and_unlimited_and_abort(env):
    c, app, t = env
    svc = app.state.svc
    g3 = start(c, "3m")
    gu = start(c, "unlimited")
    c.post(f"/api/games/{g3}/moves", json={"player": "alice", "move": "e4"})
    t[0] += 181_000
    ended = [r.value for r in c.portal.call(sweep, svc, 10_000) if r.is_just()]
    assert g3 in ended and gu not in ended
    assert c.get(f"/api/games/{g3}").json()["reason"] == "timeout"
    assert c.get(f"/api/games/{gu}").json()["status"] == "active"
    ga = start(c, "unlimited")
    t[0] += 1_000_000_000
    c.portal.call(sweep, svc, 60)
    assert c.get(f"/api/games/{ga}").json()["status"] == "aborted"


def test_ws_push(env):
    c, _, _ = env
    gid = start(c)
    with c.websocket_connect(f"/ws/games/{gid}") as ws:
        snap = ws.receive_json()
        assert snap["type"] == "snapshot" and snap["game"]["id"] == gid
        c.post(f"/api/games/{gid}/moves", json={"player": "alice", "move": "e4"})
        c.post(f"/api/games/{gid}/chat", json={"player": "bob", "text": "yo"})
        assert ws.receive_json()["type"] == "move"
        assert ws.receive_json()["text"] == "yo"
        c.post(f"/api/games/{gid}/resign", json={"player": "bob"})
        assert ws.receive_json()["type"] == "status"

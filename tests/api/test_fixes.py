"""Fast tests with a fake store/service: always run, no NATS needed."""
import asyncio
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pymonad.maybe import Just

from mychess.api import create_app, clock_watcher
from mychess.config import Config
from mychess.domain import GameStatus, make_config, new_game, join
from mychess.service import GameService


def active_game(preset="3m", ply=0, since=0):
    cfg = make_config(preset, 0, "white").value
    g = join(new_game("g1", cfg, "a"), "b", 0).value
    clock = g.clock
    from dataclasses import replace
    return replace(g, ply=ply, clock=replace(clock, since_ms=since))


class FakeSvc:
    def __init__(self, g, now=0):
        self.g, self.t, self.calls = g, now, []
        self.store = SimpleNamespace(list_games=self._list)

    async def _list(self):
        if isinstance(self.g, Exception):
            raise self.g
        return [self.g]

    def now(self):
        return self.t

    async def get_game(self, gid):
        return Just(self.g)

    async def abort_no_first_move(self, gid, timeout_s):
        self.calls.append("abort")
        return Just(self.g)

    async def flag_timeout(self, gid):
        self.calls.append("flag")
        return Just(self.g)

    async def play_move(self, *a):
        from mychess.domain import CommentEvent
        self.calls.append("move")
        return Just((self.g, CommentEvent("g1", 0, "x", False, 0)))

    async def post_comment(self, gid, ply, text, final):
        from mychess.domain import CommentEvent
        return Just(CommentEvent(gid, ply, text, final, 0))


def run(coro):
    return asyncio.run(coro)


def test_earlier_deadline_wins():
    g = active_game("3m")
    # 10 min first-move timeout, sweep at minute 11: flag (3 min) came first
    svc = FakeSvc(g, now=11 * 60_000)
    assert run(clock_watcher.check_game(svc, 600, g)).is_just()
    assert svc.calls == ["flag"]
    # 30 s first-move timeout: abort came first
    svc = FakeSvc(g, now=11 * 60_000)
    run(clock_watcher.check_game(svc, 30, g))
    assert svc.calls == ["abort"]


def test_not_due_before_deadline():
    g = active_game("3m")
    svc = FakeSvc(g, now=1000)
    assert run(clock_watcher.check_game(svc, 60, g)).is_nothing()
    assert svc.calls == []


def test_watcher_survives_store_failure():
    svc = FakeSvc(RuntimeError("boom"))

    async def go():
        t = asyncio.create_task(clock_watcher.run(svc, 60, 0.01))
        await asyncio.sleep(0.05)
        alive = not t.done()
        svc.g = active_game("3m")
        svc.t = 10 * 60_000
        await asyncio.sleep(0.05)
        t.cancel()
        await asyncio.gather(t, return_exceptions=True)
        return alive

    assert run(go()) and svc.calls


def test_bad_game_isolated():
    class Bad(FakeSvc):
        async def flag_timeout(self, gid):
            raise RuntimeError("x")
    g = active_game("3m")
    res = run(clock_watcher.sweep(Bad(g, now=10 * 60_000), 600))
    assert len(res) == 1 and res[0].is_nothing()


@pytest.fixture
def client():
    g = active_game("10m")
    svc = FakeSvc(g, now=1000)
    app = create_app(Config(), svc=svc, watcher_interval=3600)
    with TestClient(app) as c:
        yield c, svc


def test_move_after_first_move_deadline_rejected(client):
    c, svc = client
    timeout = c.app.state.config.game.first_move_timeout
    svc.t = timeout * 1000 + 1
    r = c.post("/api/games/g1/moves", json={"player": "a", "move": "e4"})
    assert r.status_code == 409 and "move" not in svc.calls
    assert svc.calls == ["abort"]


def test_move_before_deadline_reaches_service(client):
    c, svc = client
    c.post("/api/games/g1/moves", json={"player": "a", "move": "e4"})
    assert svc.calls == ["move"]


@pytest.mark.parametrize("path,body", [
    ("moves", {"player": "  ", "move": "e4"}),
    ("join", {"player": "   "}),
    ("chat", {"player": " ", "text": "hi"}),
    ("chat", {"player": "a", "text": "  "}),
    ("moves", {"player": "a", "move": "   "}),
])
def test_whitespace_rejected(client, path, body):
    c, _ = client
    assert c.post(f"/api/games/g1/{path}", json=body).status_code == 422


def test_comment_ply_and_final_rules(client):
    c, svc = client
    post = lambda **b: c.post("/api/games/g1/comments", json=b).status_code
    assert post(ply=0, text="x") == 201
    assert post(ply=3, text="x") == 400        # beyond game
    assert post(ply=0, text="x", final=True) == 400   # still active
    from dataclasses import replace
    svc.g = replace(svc.g, status=GameStatus.FINISHED, ply=2)
    assert post(ply=2, text="x") == 201
    assert post(ply=1, text="late") == 201
    assert post(ply=2, text="sum", final=True) == 201


def test_ws_snapshot_and_unknown_game():
    from mychess.api import ws_gateway
    sent = []

    class Sub:
        async def unsubscribe(self):
            sent.append("unsub")

    class WS:
        app = SimpleNamespace(state=SimpleNamespace(svc=SimpleNamespace(
            store=SimpleNamespace(nc=SimpleNamespace(subscribe=None)),
            get_game=None, now=lambda: 0)))

        async def accept(self): pass

        async def send_text(self, t): sent.append(t)

        async def close(self, code=0): sent.append(code)

        async def receive_text(self):
            await asyncio.sleep(0.01)
            from fastapi import WebSocketDisconnect
            raise WebSocketDisconnect()

    ws = WS()
    svc = ws.app.state.svc

    async def subscribe(subj, cb):
        return Sub()
    svc.store.nc.subscribe = subscribe
    svc.get_game = lambda gid: _just_game()

    async def _just_game():
        return Just(active_game())
    run(ws_gateway.game_ws(ws, "g1"))
    assert '"snapshot"' in sent[0] and sent[-1] == "unsub"


def test_ws_subscribe_error_reported():
    from mychess.api import ws_gateway
    sent = []

    class WS:
        app = SimpleNamespace(state=SimpleNamespace(svc=SimpleNamespace(
            store=SimpleNamespace(nc=SimpleNamespace()))))

        async def accept(self): pass

        async def send_text(self, t): sent.append(t)

        async def close(self, code=0): sent.append(code)

    async def boom(*a, **k):
        raise RuntimeError("down")
    ws = WS()
    ws.app.state.svc.store.nc.subscribe = boom
    run(ws_gateway.game_ws(ws, "g1"))
    assert "subscribe failed" in sent[0] and sent[-1] == 1011

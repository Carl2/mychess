import asyncio
import json

import httpx

from mychess.config import LlmConfig, LlmProfile
from mychess.agents import commentator, llm_player
from mychess.agents.client import Api
from mychess.agents.llm import complete, find_move, resolve_profile

LEGAL = {"fen": "f", "turn": "white", "moves": [
    {"uci": "e2e4", "san": "e4"}, {"uci": "g1f3", "san": "Nf3"}]}
GAME = {"white": "w", "black": "b", "status": "active", "moves": []}


def llm_server(replies, seen=None):
    it = iter(replies)

    def handler(req: httpx.Request):
        body = json.loads(req.content)
        if seen is not None:
            seen.append((str(req.url), dict(req.headers), body))
        return httpx.Response(200, json={"choices": [{"message": {"content": next(it)}}]})
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def scripted(replies):
    it = iter(replies)

    async def llm(msgs):
        from pymonad.maybe import Just
        return Just(next(it))
    return llm


async def test_complete_uses_profile_and_key():
    seen = []
    c = llm_server(["hi"], seen)
    p = LlmProfile("http://x/v1", "KEYVAR", "m")
    r = await complete(c, p, [{"role": "user", "content": "q"}], env={"KEYVAR": "sek"})
    assert r.value == "hi"
    url, headers, body = seen[0]
    assert url == "http://x/v1/chat/completions"
    assert headers["authorization"] == "Bearer sek" and body["model"] == "m"


async def test_complete_disable_thinking():
    seen = []
    c = llm_server(["a", "b"], seen)
    msgs = [{"role": "user", "content": "q"}]
    await complete(c, LlmProfile("http://x/v1", "", "m", disable_thinking=True), msgs)
    await complete(c, LlmProfile("http://x/v1", "", "m"), msgs)
    assert seen[0][2]["thinking"] == {"type": "disabled"}
    assert "thinking" not in seen[1][2]


def test_default_profile_disables_thinking():
    assert resolve_profile(LlmConfig(), "").value.disable_thinking is True


def test_profiles():
    cfg = LlmConfig(profiles={"local": LlmProfile("http://l/v1", "", "q")})
    assert resolve_profile(cfg, "local").value.model == "q"
    assert resolve_profile(cfg, "").value.base_url == cfg.base_url
    assert resolve_profile(cfg, "nope").is_nothing()


def test_find_move_san_and_uci():
    assert find_move("I play **Nf3**.", LEGAL["moves"]).value == "g1f3"
    assert find_move("e2e4", LEGAL["moves"]).value == "e2e4"
    assert find_move("Qh5", LEGAL["moves"]).is_nothing()


def test_find_move_ignores_check_marks_and_zero_castling():
    legal = [{"uci": "c4b5", "san": "Bxb5"}, {"uci": "e1g1", "san": "O-O"},
             {"uci": "e1c1", "san": "O-O-O+"}, {"uci": "d1h5", "san": "Qh5+"}]
    assert find_move("Bxb5+", legal).value == "c4b5"      # model added a wrong +
    assert find_move("Bxb5!?", legal).value == "c4b5"
    assert find_move("Qh5", legal).value == "d1h5"        # model left the + out
    assert find_move("0-0", legal).value == "e1g1"
    assert find_move("0-0-0", legal).value == "e1c1"
    assert find_move("O-O-O", legal).value == "e1c1"


async def test_illegal_move_retry_in_llm():
    calls = []

    async def llm(msgs):
        from pymonad.maybe import Just
        calls.append(len(msgs))
        return Just(["Qh5", "d4", "e4"][len(calls) - 1])
    r = await llm_player.choose_move(llm, GAME, LEGAL, "w")
    assert r.value[0] == "e2e4" and calls == [2, 4, 6]


async def test_illegal_move_gives_up():
    r = await llm_player.choose_move(scripted(["x", "y", "z"]), GAME, LEGAL, "w")
    assert r.is_nothing()


def api_stub(routes, log):
    def handler(req: httpx.Request):
        key = (req.method, req.url.path)
        log.append((key, json.loads(req.content) if req.content else None))
        out = routes[key]
        out = out.pop(0) if isinstance(out, list) else out
        return out if isinstance(out, httpx.Response) else httpx.Response(200, json=out)
    return Api(httpx.AsyncClient(transport=httpx.MockTransport(handler)), "http://t")


async def test_player_retries_when_server_rejects_move():
    log = []
    api = api_stub({
        ("GET", "/api/games/g1/legal-moves"): LEGAL,
        ("POST", "/api/games/g1/moves"): [
            httpx.Response(400, json={"detail": "illegal"}),
            {"game": {**GAME, "moves": ["e4"]}}],
        ("POST", "/api/games/g1/chat"): {}}, log)
    r = await llm_player.play_turn(api, scripted(["e4", "Nf3"]), "g1", "w", GAME)
    assert r.is_just()
    posted = [b["move"] for k, b in log if k[1].endswith("/moves")]
    assert posted == ["e2e4", "g1f3"]


async def test_player_skips_when_not_its_turn():
    log = []
    api = api_stub({("GET", "/api/games/g1/legal-moves"): LEGAL}, log)
    r = await llm_player.play_turn(api, scripted([]), "g1", "b", GAME)
    assert r.is_just() and len(log) == 1


async def events_from(queue):
    while True:
        ev = await queue.get()
        if ev is None:
            return
        yield ev


async def test_latest_wins_cancels_stale_comment():
    log = []
    api = api_stub({("POST", "/api/games/g1/comments"): {}}, log)
    started, cancelled = [], []

    async def llm(msgs):
        from pymonad.maybe import Just
        started.append(msgs[-1]["content"])
        if len(started) == 1:
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                cancelled.append(1)
                raise
        return Just("nice")

    q = asyncio.Queue()
    mv = lambda n: {"type": "move", "ply": n, "san": "e4", "fen": "f"}
    task = asyncio.create_task(commentator.run(api, llm, events_from(q), "g1"))
    for ev in (mv(1), mv(2), None):
        q.put_nowait(ev)
        await asyncio.sleep(0.1)
    await task
    await asyncio.sleep(0.05)
    assert cancelled == [1]
    posts = [b for k, b in log if k[1].endswith("/comments")]
    assert [p["ply"] for p in posts] == [2]


async def test_every_nth_throttle():
    log = []
    api = api_stub({("POST", "/api/games/g1/comments"): {}}, log)
    q = asyncio.Queue()
    task = asyncio.create_task(commentator.run(
        api, scripted(["a", "b", "c"]), events_from(q), "g1", every_nth=2))
    for n in (1, 2, 3, 4):
        q.put_nowait({"type": "move", "ply": n, "san": "e4", "fen": "f"})
        await asyncio.sleep(0.2)
    q.put_nowait(None)
    await task
    assert [b["ply"] for k, b in log if k[1].endswith("/comments")] == [2, 4]


async def test_final_summary_at_game_end():
    log = []
    api = api_stub({
        ("GET", "/api/games/g1/replay"): {"game": {"moves": ["e4", "e5"], "result": "1-0",
                                                  "reason": "resign"}},
        ("POST", "/api/games/g1/comments"): {}}, log)
    q = asyncio.Queue()
    for ev in ({"type": "move", "ply": 1, "san": "e4", "fen": "f"},
               {"type": "status", "status": "finished"}):
        q.put_nowait(ev)
    r = await commentator.run(api, scripted(["sum"]), events_from(q), "g1")
    assert r.is_just()
    posts = [b for k, b in log if k[1].endswith("/comments")]
    assert posts == [{"ply": 2, "text": "sum", "final": True}]


async def test_ws_events_reconnects():
    import websockets
    from mychess.agents.client import ws_events
    conns = []

    async def handler(ws):
        conns.append(1)
        await ws.send(json.dumps({"type": "move", "n": len(conns)}))
        if len(conns) == 1:
            await ws.close()  # server drops the first connection
        else:
            await asyncio.sleep(0.2)

    async with websockets.serve(handler, "127.0.0.1", 0) as srv:
        port = srv.sockets[0].getsockname()[1]
        got = []
        async for ev in ws_events(f"http://127.0.0.1:{port}", "g", delay=0.05):
            got.append(ev)
            if len(got) == 3:
                break
    assert [e["type"] for e in got] == ["move", "status", "move"]
    assert got[1]["status"] == "reconnected"


async def test_giving_up_posts_no_chat_and_is_retryable():
    log = []
    api = api_stub({("GET", "/api/games/g1/legal-moves"): LEGAL}, log)
    r = await llm_player.play_turn(api, scripted(["x"] * 3), "g1", "w", GAME)
    assert r.is_nothing() and r.value.startswith(llm_player.NO_MOVE)
    assert not [k for k, _ in log if k[1].endswith("/chat")]


async def test_play_with_retry_keeps_trying_until_a_move_is_found():
    log, reports = [], []
    api = api_stub({
        ("GET", "/api/games/g1/legal-moves"): [LEGAL, LEGAL],
        ("GET", "/api/games/g1"): GAME,
        ("POST", "/api/games/g1/moves"): {"game": {**GAME, "moves": ["e4"]}},
        ("POST", "/api/games/g1/chat"): {}}, log)
    r = await llm_player.play_with_retry(
        api, scripted(["x", "y", "z", "e4"]), "g1", "w", GAME, reports.append, delay=0)
    assert r.is_just()
    assert reports[0].startswith("w:") and reports[-1] is None
    assert [b["move"] for k, b in log if k[1].endswith("/moves")] == ["e2e4"]


async def test_play_with_retry_gives_up_after_tries():
    api = api_stub({("GET", "/api/games/g1/legal-moves"): [LEGAL] * 2,
                    ("GET", "/api/games/g1"): GAME}, [])
    r = await llm_player.play_with_retry(
        api, scripted(["x"] * 6), "g1", "w", GAME, tries=2, delay=0)
    assert r.is_nothing() and r.value.startswith("giving up after 2 tries")


async def test_play_with_retry_stops_when_game_is_over():
    api = api_stub({("GET", "/api/games/g1/legal-moves"): [LEGAL],
                    ("GET", "/api/games/g1"): {**GAME, "status": "finished"}}, [])
    r = await llm_player.play_with_retry(
        api, scripted(["x"] * 3), "g1", "w", GAME, delay=0)
    assert r.is_just() and r.value["status"] == "finished"


async def test_play_with_retry_does_not_retry_api_errors():
    api = api_stub({("GET", "/api/games/g1/legal-moves"):
                    httpx.Response(404, json={"detail": "unknown game: g1"})}, [])
    r = await llm_player.play_with_retry(api, scripted([]), "g1", "w", GAME, delay=0)
    assert r.is_nothing() and "unknown game" in r.value

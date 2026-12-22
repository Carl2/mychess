import asyncio
import os
import time
import uuid

import pytest
from fastapi.testclient import TestClient

from mychess.api import create_app
from mychess.config import Config, LlmConfig, LlmProfile, NatsConfig
from mychess.store import nats_available

CFG = NatsConfig(url=os.environ.get("MYCHESS_TEST_NATS_URL", NatsConfig.url),
                 stream="MYCHESS_AGENTS_" + uuid.uuid4().hex[:6])
LLM = LlmConfig(profiles={"local": LlmProfile("http://l/v1", "", "qwen"),
                          "keyed": LlmProfile("http://k/v1", "MYCHESS_TEST_KEY", "kmodel")})


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    monkeypatch.delenv("MYCHESS_TEST_KEY", raising=False)
    if not asyncio.run(nats_available(CFG)):
        pytest.skip("NATS not reachable")
    calls = []

    async def runner(role, gid, profile, name, report):
        calls.append((role, gid, profile.model, name))
        await asyncio.sleep(3600)

    app = create_app(Config(nats=CFG, llm=LLM), watcher_interval=3600, agent_runner=runner)
    with TestClient(app) as c:
        yield c, app, calls
        s = app.state.svc.store
        c.portal.call(s.js.delete_stream, CFG.stream)
        c.portal.call(s.js.delete_key_value, f"{CFG.stream}_GAMES")


def new_game(c, **kw):
    return c.post("/api/games", json={"player": "alice", **kw}).json()["id"]


def test_llm_profiles(env):
    c, _, _ = env
    ps = {p["name"]: p for p in c.get("/api/llm-profiles").json()}
    assert ps[""] == {"name": "", "model": "deepseek-flash", "ready": True}
    assert ps["local"]["ready"] is True and ps["keyed"]["ready"] is False
    assert "base_url" not in ps["local"] and "api_key_env" not in ps["keyed"]


def test_start_and_stop_player_and_commentator(env):
    c, _, calls = env
    gid = new_game(c)
    r = c.post(f"/api/games/{gid}/agents", json={"role": "player", "profile": "local", "name": "Qwen"})
    assert r.status_code == 201 and r.json()["state"] == "running" and r.json()["name"] == "Qwen"
    assert c.post(f"/api/games/{gid}/agents", json={"role": "commentator"}).status_code == 201
    assert c.post(f"/api/games/{gid}/agents", json={"role": "player"}).status_code == 409
    assert {a["role"] for a in c.get(f"/api/games/{gid}/agents").json()} == {"player", "commentator"}
    time.sleep(0.2)
    assert ("player", gid, "qwen", "Qwen") in calls
    assert [x["agents"] for x in c.get("/api/games").json() if x["id"] == gid][0][0]["game_id"] == gid
    r = c.delete(f"/api/games/{gid}/agents/player")
    assert r.status_code == 200 and r.json()["state"] == "stopped"
    assert c.delete(f"/api/games/{gid}/agents/referee").status_code == 404
    assert c.post(f"/api/games/{gid}/agents", json={"role": "player", "name": "Qwen"}).status_code == 201


def test_player_name_rules(env):
    c, _, _ = env
    gid = new_game(c)
    assert c.post(f"/api/games/{gid}/agents", json={"role": "player", "name": "alice"}).status_code == 400
    c.post(f"/api/games/{gid}/join", json={"player": "bob"})   # now active
    assert c.post(f"/api/games/{gid}/agents", json={"role": "player", "name": "Qwen"}).status_code == 400
    assert c.post(f"/api/games/{gid}/agents", json={"role": "player", "name": "bob"}).status_code == 201


def test_agent_errors(env):
    c, _, _ = env
    gid = new_game(c)
    assert c.post("/api/games/nope/agents", json={"role": "player"}).status_code == 404
    assert c.get("/api/games/nope/agents").status_code == 404
    assert c.post(f"/api/games/{gid}/agents", json={"role": "player", "profile": "zzz"}).status_code == 404
    assert c.post(f"/api/games/{gid}/agents", json={"role": "player", "profile": "keyed"}).status_code == 503
    assert c.post(f"/api/games/{gid}/agents", json={"role": "referee"}).status_code == 422
    c.post(f"/api/games/{gid}/join", json={"player": "bob"})
    c.post(f"/api/games/{gid}/resign", json={"player": "alice"})
    assert c.post(f"/api/games/{gid}/agents", json={"role": "commentator"}).status_code == 409


def test_create_game_with_llm(env):
    c, _, calls = env
    r = c.post("/api/games", json={"player": "alice", "llm": {"profile": "local", "name": "Qwen"}})
    assert r.status_code == 201
    gid = r.json()["id"]
    assert c.get(f"/api/games/{gid}/agents").json()[0]["name"] == "Qwen"
    r = c.post("/api/games", json={"player": "alice", "llm": {"profile": "local"}})
    assert c.get(f"/api/games/{r.json()['id']}/agents").json()[0]["name"] == "local"
    # same name as the creator is refused; nothing is created then
    r = c.post("/api/games", json={"player": "alice", "llm": {"name": "alice"}})
    assert r.status_code == 400
    assert c.post("/api/games", json={"player": "alice", "llm": {"profile": "keyed"}}).status_code == 503
    assert c.post("/api/games", json={"player": "alice", "llm": {"profile": "zzz"}}).status_code == 404
    n = len(c.get("/api/games").json())
    c.post("/api/games", json={"player": "alice", "llm": {"profile": "keyed"}})
    assert len(c.get("/api/games").json()) == n


def test_delete_game_stops_agents(env):
    c, app, _ = env
    gid = new_game(c)
    c.post(f"/api/games/{gid}/agents", json={"role": "commentator"})
    task = app.state.agents.agents[(gid, "commentator")].task
    assert c.delete(f"/api/games/{gid}").status_code == 204
    assert app.state.agents.list(gid) == [] and task.done()

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from mychess.api import tts
from mychess.config import Config, TtsConfig


def make(handler, **cfg):
    app = FastAPI()
    app.state.config = Config(tts=TtsConfig(**cfg))
    app.state.tts_transport = httpx.MockTransport(handler)
    app.include_router(tts.router)
    return TestClient(app)


def test_proxies_to_deepseek(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    seen = {}

    def handler(req: httpx.Request):
        seen["auth"] = req.headers["authorization"]
        seen["body"] = req.read()
        return httpx.Response(200, content=b"RIFFwav")

    r = make(handler, voice_id="tide").post("/api/tts", json={"text": "hello"})
    assert r.status_code == 200 and r.content == b"RIFFwav"
    assert r.headers["content-type"] == "audio/wav"
    assert seen["auth"] == "Bearer k"
    assert b'"voice_id":"tide"' in seen["body"].replace(b" ", b"") and b"hello" in seen["body"]


def test_missing_key(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    r = make(lambda req: httpx.Response(200, content=b"x")).post("/api/tts", json={"text": "hi"})
    assert r.status_code == 503


def test_disabled_and_validation(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    ok = lambda req: httpx.Response(200, content=b"x")  # noqa: E731
    assert make(ok, enabled=False).post("/api/tts", json={"text": "hi"}).status_code == 404
    assert make(ok).post("/api/tts", json={"text": ""}).status_code == 422
    assert make(ok).post("/api/tts", json={"text": "x" * 2001}).status_code == 422


def test_upstream_errors(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    assert make(lambda r: httpx.Response(503)).post("/api/tts", json={"text": "hi"}).status_code == 502
    assert make(lambda r: httpx.Response(400)).post("/api/tts", json={"text": "hi"}).status_code == 400


def test_voice_param(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    seen = []

    def handler(req: httpx.Request):
        seen.append(req.read().replace(b" ", b""))
        return httpx.Response(200, content=b"x")

    c = make(handler, voice_id="stella")
    assert c.post("/api/tts", json={"text": "a", "voice": "tide"}).status_code == 200
    assert c.post("/api/tts", json={"text": "a"}).status_code == 200
    assert c.post("/api/tts", json={"text": "a", "voice": "bogus"}).status_code == 422
    assert b'"voice_id":"tide"' in seen[0] and b'"voice_id":"stella"' in seen[1] and len(seen) == 2

"""Text-to-speech proxy: the browser posts text, the server calls the DeepSeek TTS API."""
from __future__ import annotations

import os
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

router = APIRouter(prefix="/api")

MAX_CHARS = 2000


class TtsReq(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_CHARS)
    voice: Literal["stella", "tide"] | None = None   # default: [tts] voice_id


@router.post("/tts", summary="Synthesize speech (WAV)")
async def tts(body: TtsReq, request: Request):
    cfg = request.app.state.config.tts
    if not cfg.enabled:
        raise HTTPException(404, "tts disabled")
    key = os.environ.get(cfg.api_key_env) if cfg.api_key_env else None
    if not key:
        raise HTTPException(503, f"tts needs the {cfg.api_key_env} environment variable on the server")
    transport = getattr(request.app.state, "tts_transport", None)
    try:
        async with httpx.AsyncClient(transport=transport, timeout=60) as client:
            r = await client.post(cfg.url, headers={"Authorization": f"Bearer {key}"},
                                  json={"text": body.text, "voice_id": body.voice or cfg.voice_id, "format": "wav"})
    except httpx.HTTPError as e:
        raise HTTPException(502, f"tts request failed: {e}")
    if r.status_code != 200 or not r.content:
        raise HTTPException(r.status_code if 400 <= r.status_code < 500 else 502,
                            f"tts upstream status {r.status_code}")
    return Response(r.content, media_type="audio/wav")

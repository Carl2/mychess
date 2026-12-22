"""REST endpoints to list LLM profiles and start/stop the in-process LLM agents of a game."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from mychess.agents.llm import resolve_profile
from mychess.config import LlmProfile
from mychess.domain import Game, GameStatus

router = APIRouter(prefix="/api")


class AgentReq(BaseModel):
    role: Literal["player", "commentator"]
    profile: str = ""   # key of [llm.profiles.*]; "" = the default [llm] section
    name: str = ""      # player only: name shown in the game (default: the profile name)


def profile_ready(p: LlmProfile) -> bool:
    return not p.api_key_env or bool(p.api_key())


def resolve(request: Request, profile_name: str) -> LlmProfile:
    """The profile, or 404 (unknown) / 503 (the server lacks its API key)."""
    r = resolve_profile(request.app.state.config.llm, profile_name)
    if r.is_nothing():
        raise HTTPException(404, str(r.value))
    if not profile_ready(r.value):
        raise HTTPException(503, f"profile '{profile_name or 'default'}' needs the "
                                 f"{r.value.api_key_env} environment variable on the server")
    return r.value


def player_name(profile_name: str, profile: LlmProfile, name: str) -> str:
    """Name shown in the game: the given one, else the profile name, else its model."""
    return name.strip() or profile_name or profile.model


def launch(request: Request, g: Game, role: str, profile_name: str, profile: LlmProfile,
           name: str) -> dict:
    """Start an agent for game g; the public agent dict, or HTTPException."""
    if g.status in (GameStatus.FINISHED, GameStatus.ABORTED):
        raise HTTPException(409, "conflict: the game is over")
    if role == "player":
        if g.status is GameStatus.WAITING and name in (g.white, g.black):
            raise HTTPException(400, f"the name '{name}' is already taken in this game")
        if g.status is GameStatus.ACTIVE and name not in (g.white, g.black):
            raise HTTPException(400, f"'{name}' is not a player of this game")
    r = request.app.state.agents.start(g.id, role, profile_name, profile, name)
    if r.is_nothing():
        raise HTTPException(409 if str(r.value).startswith("conflict") else 400, str(r.value))
    return r.value


async def _game(request: Request, gid: str) -> Game:
    r = await request.app.state.svc.get_game(gid)
    if r.is_nothing():
        raise HTTPException(404, str(r.value))
    return r.value


@router.get("/llm-profiles", summary="LLM profiles the server can use ('' = default)")
async def llm_profiles(request: Request):
    cfg = request.app.state.config.llm
    default = resolve_profile(cfg, "").value
    return [{"name": "", "model": default.model, "ready": profile_ready(default)}] + [
        {"name": n, "model": p.model, "ready": profile_ready(p)} for n, p in cfg.profiles.items()]


@router.get("/games/{gid}/agents", summary="LLM agents of a game")
async def list_agents(gid: str, request: Request):
    await _game(request, gid)
    return request.app.state.agents.list(gid)


@router.post("/games/{gid}/agents", status_code=201, summary="Start an LLM player or commentator")
async def start_agent(gid: str, body: AgentReq, request: Request):
    g = await _game(request, gid)
    profile = resolve(request, body.profile)
    name = player_name(body.profile, profile, body.name) if body.role == "player" else ""
    return launch(request, g, body.role, body.profile, profile, name)


@router.delete("/games/{gid}/agents/{role}", summary="Stop an LLM player or commentator")
async def stop_agent(gid: str, role: str, request: Request):
    await _game(request, gid)
    r = await request.app.state.agents.stop(gid, role)
    if r.is_nothing():
        raise HTTPException(404, str(r.value))
    return r.value

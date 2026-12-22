"""REST endpoints. Service results are Maybe: Just(value) or failed Maybe(message)."""
from __future__ import annotations

from dataclasses import asdict
from typing import Annotated

import chess
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, StringConstraints

from mychess.domain import (Game, GameStatus, make_config, remaining_ms)
from mychess.domain.game import _board
from . import clock_watcher
from .agents import launch, player_name, resolve
from .deps import current_player

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]

router = APIRouter(prefix="/api")


class LlmOpponent(BaseModel):
    profile: str = ""
    name: str = ""


class CreateGame(BaseModel):
    player: Name
    preset: str | None = None
    increment: int | None = None
    side: str = "white"
    llm: LlmOpponent | None = None   # the server starts an LLM player that joins the game


class JoinReq(BaseModel):
    player: Name


class MoveReq(BaseModel):
    player: Name
    move: Name


class ChatReq(BaseModel):
    player: Name
    text: Name


class CommentReq(BaseModel):
    ply: int = Field(ge=0)
    text: str = Field(min_length=1)
    final: bool = False


def game_json(g: Game, now_ms: int) -> dict:
    d = asdict(g)
    d["status"] = g.status.value
    d["moves"] = list(g.moves)
    if g.clock is not None:
        d["clock"]["remaining_ms"] = remaining_ms(g.clock, now_ms)
    return d


def unwrap(m, ok_status: int = 200):
    """Value of a Just, or HTTPException for a failed Maybe."""
    if m.is_nothing():
        msg = str(m.value)
        code = 404 if msg.startswith("unknown game") else \
            409 if msg.startswith("conflict") else 400
        raise HTTPException(code, msg)
    return m.value


def _svc(request: Request):
    return request.app.state.svc


@router.post("/games", status_code=201, summary="Create a game")
async def create_game(body: CreateGame, request: Request):
    d = request.app.state.config.game
    cfg = unwrap(make_config(body.preset or d.time_preset,
                             d.increment if body.increment is None else body.increment,
                             body.side))
    svc = _svc(request)
    creator = current_player(body.player)
    opponent = None
    if body.llm is not None:
        prof = resolve(request, body.llm.profile)
        opponent = (prof, player_name(body.llm.profile, prof, body.llm.name))
        if opponent[1] == creator:
            raise HTTPException(400, f"the LLM needs a name different from yours ('{creator}')")
    g = unwrap(await svc.create_game(cfg, creator))
    if opponent is not None:
        launch(request, g, "player", body.llm.profile, *opponent)
    return game_json(g, svc.now())


@router.get("/games", summary="List games")
async def list_games(request: Request, status: str | None = None):
    svc = _svc(request)
    gs = await svc.store.list_games()
    return [game_json(g, svc.now()) | {"agents": request.app.state.agents.list(g.id)}
            for g in gs if status is None or g.status.value == status]


@router.get("/games/{gid}", summary="Get a game")
async def get_game(gid: str, request: Request):
    svc = _svc(request)
    return game_json(unwrap(await svc.get_game(gid)), svc.now())


@router.post("/games/{gid}/join", summary="Join a waiting game")
async def join_game(gid: str, body: JoinReq, request: Request):
    svc = _svc(request)
    return game_json(unwrap(await svc.join(gid, current_player(body.player))), svc.now())


@router.delete("/games/{gid}", status_code=204, summary="Delete a game and its history")
async def delete_game(gid: str, request: Request):
    unwrap(await _svc(request).delete_game(gid))
    await request.app.state.agents.stop_game(gid)


@router.post("/games/{gid}/moves", summary="Play a move (UCI or SAN)")
async def post_move(gid: str, body: MoveReq, request: Request):
    svc = _svc(request)
    g0 = unwrap(await svc.get_game(gid))
    ended = await clock_watcher.check_game(
        svc, request.app.state.config.game.first_move_timeout, g0)
    if ended.is_just():
        raise HTTPException(409, "conflict: game ended by clock before this move")
    g, ev = unwrap(await svc.play_move(gid, current_player(body.player), body.move))
    return {"move": asdict(ev), "game": game_json(g, svc.now())}


@router.post("/games/{gid}/resign", summary="Resign")
async def resign(gid: str, body: JoinReq, request: Request):
    svc = _svc(request)
    return game_json(unwrap(await svc.resign(gid, current_player(body.player))), svc.now())


@router.post("/games/{gid}/chat", status_code=201, summary="Post a chat message")
async def chat(gid: str, body: ChatReq, request: Request):
    return asdict(unwrap(await _svc(request).post_chat(
        gid, current_player(body.player), body.text)))


@router.post("/games/{gid}/comments", status_code=201,
             summary="Post a commentary text tagged with a ply")
async def comment(gid: str, body: CommentReq, request: Request):
    svc = _svc(request)
    g = unwrap(await svc.get_game(gid))
    if body.final and g.status not in (GameStatus.FINISHED, GameStatus.ABORTED):
        raise HTTPException(400, "final comment only after the game has ended")
    if not body.final and body.ply > g.ply:
        raise HTTPException(400, f"ply {body.ply} is beyond the game (ply {g.ply})")
    return asdict(unwrap(await svc.post_comment(gid, body.ply, body.text, body.final)))


@router.get("/games/{gid}/replay", summary="Moves and comments per ply")
async def replay(gid: str, request: Request):
    svc = _svc(request)
    g = unwrap(await svc.get_game(gid))
    events = unwrap(await svc.get_replay(gid))
    plies: dict[int, dict] = {0: {"ply": 0, "move": None, "comments": []}}
    chat_, status, final = [], None, []
    for e in events:
        if e.type == "move":
            plies.setdefault(e.ply, {"ply": e.ply, "comments": []})["move"] = asdict(e)
        elif e.type == "comment" and e.final:
            final.append(asdict(e))
        elif e.type == "comment":
            plies.setdefault(e.ply, {"ply": e.ply, "move": None, "comments": []}
                             )["comments"].append(asdict(e))
        elif e.type == "chat":
            chat_.append(asdict(e))
        elif e.type == "status":
            status = asdict(e)
    return {"game": game_json(g, svc.now()),
            "plies": [plies[k] for k in sorted(plies)],
            "chat": chat_, "final_comments": final, "status": status}


@router.get("/games/{gid}/legal-moves", summary="Legal moves in the current position")
async def legal_moves(gid: str, request: Request):
    g = unwrap(await _svc(request).get_game(gid))
    b: chess.Board = _board(g)
    return {"fen": g.fen, "turn": "white" if b.turn else "black",
            "moves": [{"uci": m.uci(), "san": b.san(m)} for m in b.legal_moves]}

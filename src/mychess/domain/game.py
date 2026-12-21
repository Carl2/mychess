from __future__ import annotations

import random
from typing import Callable
from dataclasses import dataclass, replace
from enum import Enum

import chess

from pymonad.maybe import Just, Maybe
from .clock import Clock, expired, make_clock, switch
from .config import GameConfig, resolve_side
from .events import MoveEvent


class GameStatus(str, Enum):
    SETUP = "setup"
    WAITING = "waiting"
    ACTIVE = "active"
    FINISHED = "finished"
    ABORTED = "aborted"


@dataclass(frozen=True)
class Game:
    id: str
    config: GameConfig
    status: GameStatus = GameStatus.SETUP
    white: str | None = None
    black: str | None = None
    fen: str = chess.STARTING_FEN
    ply: int = 0
    clock: Clock | None = None
    result: str | None = None
    reason: str | None = None
    creator: str | None = None


def new_game(game_id: str, cfg: GameConfig, creator: str) -> Game:
    """Setup -> Waiting: creator takes their side (random resolved at join)."""
    g = Game(game_id, cfg, GameStatus.WAITING, creator=creator)
    if cfg.side == "white":
        return replace(g, white=creator)
    if cfg.side == "black":
        return replace(g, black=creator)
    return g


def join(g: Game, player: str, now_ms: int = 0,
         rng: random.Random | None = None) -> Maybe:
    """Waiting -> Active when both players are present."""
    if g.status is not GameStatus.WAITING:
        return Maybe("game is not waiting for players", False)
    if player == g.creator:
        return Maybe("creator cannot join own game", False)
    if g.config.side == "random":
        creator_side = resolve_side("random", rng)
        w, b = (g.creator, player) if creator_side == "white" else (player, g.creator)
    elif g.white is None:
        w, b = player, g.black
    else:
        w, b = g.white, player
    return Just(replace(g, white=w, black=b, status=GameStatus.ACTIVE,
                      clock=make_clock(g.config, now_ms)))


def _active(g: Game) -> Maybe:
    return Just(g) if g.status is GameStatus.ACTIVE else Maybe("game is not active", False)


def _parse(text: str) -> Callable[[Game], Maybe]:
    def step(g: Game) -> Maybe:
        board = chess.Board(g.fen)
        for parser in (board.parse_uci, board.parse_san):
            try:
                return Just(parser(text))
            except ValueError:
                continue
        return Maybe(f"illegal or unparsable move: {text}", False)
    return step


def _turn_check(player: str) -> Callable[[Game], Maybe]:
    def step(g: Game) -> Maybe:
        turn_player = g.white if g.fen.split()[1] == "w" else g.black
        return Just(g) if player == turn_player else Maybe("not your turn", False)
    return step


def validate_move(g: Game, player: str, text: str) -> Maybe:
    """Just(chess.Move) if the move is legal for player now."""
    return (_active(g)
            .bind(_turn_check(player))
            .bind(_parse(text)))


def _outcome(b: chess.Board):
    o = b.outcome(claim_draw=False)
    if o is None:
        return None, None
    return o.result(), o.termination.name.lower()


def _clock_ok(g: Game, now_ms: int) -> Callable[[chess.Move], Maybe]:
    def step(move: chess.Move) -> Maybe:
        if g.clock and expired(g.clock, now_ms):
            return Maybe("clock expired", False)
        return Just(move)
    return step


def _apply(g: Game, now_ms: int) -> Callable[[chess.Move], Maybe]:
    def step(move: chess.Move) -> Maybe:
        b = chess.Board(g.fen)
        san = b.san(move)
        b.push(move)
        res, reason = _outcome(b)
        ng = replace(g, fen=b.fen(), ply=g.ply + 1,
                     clock=switch(g.clock, now_ms))
        if res:
            ng = replace(ng, status=GameStatus.FINISHED, result=res, reason=reason)
        return Just((ng, MoveEvent(g.id, ng.ply, move.uci(), san, ng.fen, now_ms)))
    return step


def play_move(g: Game, player: str, text: str, now_ms: int = 0) -> Maybe:
    """Just((new_game, MoveEvent)). Rejects the move if the mover's clock ran out."""
    return (validate_move(g, player, text)
            .bind(_clock_ok(g, now_ms))
            .bind(_apply(g, now_ms)))


def _finish(player: str) -> Callable[[Game], Maybe]:
    def step(g: Game) -> Maybe:
        if player == g.white:
            res = "0-1"
        elif player == g.black:
            res = "1-0"
        else:
            return Maybe("not a player in this game", False)
        return Just(replace(g, status=GameStatus.FINISHED, result=res, reason="resign"))
    return step


def resign(g: Game, player: str) -> Maybe:
    return _active(g).bind(_finish(player))


def _flag(now_ms: int) -> Callable[[Game], Maybe]:
    def step(g: Game) -> Maybe:
        if g.clock is None or not expired(g.clock, now_ms):
            return Maybe("clock not expired", False)
        res = "0-1" if g.clock.turn == "white" else "1-0"
        return Just(replace(g, status=GameStatus.FINISHED, result=res, reason="timeout"))
    return step


def flag_timeout(g: Game, now_ms: int) -> Maybe:
    return _active(g).bind(_flag(now_ms))


def _abort(g: Game) -> Maybe:
    if g.ply > 0:
        return Maybe("first move already played", False)
    return Just(replace(g, status=GameStatus.ABORTED, reason="no_first_move"))


def abort_no_first_move(g: Game) -> Maybe:
    return _active(g).bind(_abort)

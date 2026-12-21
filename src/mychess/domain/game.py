from __future__ import annotations

import random
from typing import Callable
from dataclasses import dataclass, replace
from enum import Enum

import chess

from pymonad.maybe import Just, Maybe
from .clock import Clock, expired, make_clock, stop, switch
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
    start_fen: str = chess.STARTING_FEN
    moves: tuple[str, ...] = ()  # UCI history, needed for repetition rules


def new_game(game_id: str, cfg: GameConfig, creator: str) -> Game:
    """Setup -> Waiting: creator takes their side (random resolved at join)."""
    g = Game(game_id, cfg, GameStatus.WAITING, creator=creator)
    if cfg.side == "white":
        return replace(g, white=creator)
    if cfg.side == "black":
        return replace(g, black=creator)
    return g


def join(g: Game, player: str, now_ms: int,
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


def _board(g: Game) -> chess.Board:
    if not g.moves:
        return chess.Board(g.fen)
    b = chess.Board(g.start_fen)
    for m in g.moves:
        b.push_uci(m)
    return b


def _active(g: Game) -> Maybe:
    return Just(g) if g.status is GameStatus.ACTIVE else Maybe("game is not active", False)


def _parse(text: str) -> Callable[[Game], Maybe]:
    def step(g: Game) -> Maybe:
        board = _board(g)
        for parser in (board.parse_uci, board.parse_san):
            try:
                move = parser(text)
            except ValueError:
                continue
            if move in board.legal_moves:
                return Just(move)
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
        b = _board(g)
        san = b.san(move)
        b.push(move)
        res, reason = _outcome(b)
        ng = replace(g, fen=b.fen(), ply=g.ply + 1,
                     moves=g.moves + (move.uci(),), start_fen=g.start_fen,
                     clock=switch(g.clock, now_ms))
        if res:
            ng = replace(ng, status=GameStatus.FINISHED, result=res, reason=reason,
                         clock=stop(ng.clock, now_ms))
        return Just((ng, MoveEvent(g.id, ng.ply, move.uci(), san, ng.fen, now_ms)))
    return step


def play_move(g: Game, player: str, text: str, now_ms: int) -> Maybe:
    """Just((new_game, MoveEvent)). Rejects the move if the mover's clock ran out."""
    return (validate_move(g, player, text)
            .bind(_clock_ok(g, now_ms))
            .bind(_apply(g, now_ms)))


def _finish(player: str, now_ms: int) -> Callable[[Game], Maybe]:
    def step(g: Game) -> Maybe:
        if player == g.white:
            res = "0-1"
        elif player == g.black:
            res = "1-0"
        else:
            return Maybe("not a player in this game", False)
        return Just(replace(g, status=GameStatus.FINISHED, result=res, reason="resign",
                            clock=stop(g.clock, now_ms)))
    return step


def resign(g: Game, player: str, now_ms: int) -> Maybe:
    return _active(g).bind(_finish(player, now_ms))


def _flag(now_ms: int) -> Callable[[Game], Maybe]:
    def step(g: Game) -> Maybe:
        if g.clock is None or not expired(g.clock, now_ms):
            return Maybe("clock not expired", False)
        winner = chess.BLACK if g.clock.turn == "white" else chess.WHITE
        draw = _board(g).has_insufficient_material(winner)
        res = "1/2-1/2" if draw else ("1-0" if winner == chess.WHITE else "0-1")
        return Just(replace(g, status=GameStatus.FINISHED, result=res, reason="timeout",
                            clock=stop(g.clock, now_ms)))
    return step


def flag_timeout(g: Game, now_ms: int) -> Maybe:
    return _active(g).bind(_flag(now_ms))


def _abort(now_ms: int, first_move_timeout_s: int) -> Callable[[Game], Maybe]:
    def step(g: Game) -> Maybe:
        if g.ply > 0:
            return Maybe("first move already played", False)
        if now_ms < g.clock.since_ms + first_move_timeout_s * 1000:
            return Maybe("first-move deadline not reached", False)
        return Just(replace(g, status=GameStatus.ABORTED, reason="no_first_move",
                            clock=stop(g.clock, now_ms)))
    return step


def abort_no_first_move(g: Game, now_ms: int, first_move_timeout_s: int) -> Maybe:
    return _active(g).bind(_abort(now_ms, first_move_timeout_s))

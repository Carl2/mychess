from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class MoveEvent:
    game_id: str
    ply: int
    uci: str
    san: str
    fen: str
    ts_ms: int = 0
    type: str = "move"


@dataclass(frozen=True)
class ChatEvent:
    game_id: str
    author: str
    text: str
    ts_ms: int = 0
    type: str = "chat"


@dataclass(frozen=True)
class CommentEvent:
    game_id: str
    ply: int  # ply the comment is about
    text: str
    final: bool = False  # whole-game summary
    ts_ms: int = 0
    type: str = "comment"


@dataclass(frozen=True)
class StatusEvent:
    game_id: str
    status: str
    result: str | None = None  # "1-0", "0-1", "1/2-1/2"
    reason: str | None = None
    ts_ms: int = 0
    type: str = "status"

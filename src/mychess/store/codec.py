"""JSON (de)serialisation of domain objects and events."""
from __future__ import annotations

import json
from dataclasses import asdict

from mychess.domain import (ChatEvent, Clock, CommentEvent, Game, GameConfig,
                            GameStatus, MoveEvent, StatusEvent)

_EVENTS = {"move": MoveEvent, "chat": ChatEvent, "comment": CommentEvent,
           "status": StatusEvent}


def event_to_bytes(ev) -> bytes:
    return json.dumps(asdict(ev)).encode()


def event_from_bytes(data: bytes):
    d = json.loads(data)
    return _EVENTS[d["type"]](**d)


def game_to_bytes(g: Game, moves_seq: int) -> bytes:
    d = asdict(g)
    d["status"] = g.status.value
    d["moves"] = list(g.moves)
    d["moves_seq"] = moves_seq
    return json.dumps(d).encode()


def game_from_bytes(data: bytes) -> tuple[Game, int]:
    d = json.loads(data)
    seq = d.pop("moves_seq")
    d["config"] = GameConfig(**d["config"])
    d["clock"] = Clock(**d["clock"]) if d["clock"] else None
    d["status"] = GameStatus(d["status"])
    d["moves"] = tuple(d["moves"])
    return Game(**d), seq

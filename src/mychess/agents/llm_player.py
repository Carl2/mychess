"""LLM chess player: a normal API client. Plays until the game is over."""
from __future__ import annotations

from typing import AsyncIterator, Callable

from pymonad.maybe import Just, Maybe

from mychess.config import LlmProfile
from .client import Api
from .llm import complete, find_move

MAX_ATTEMPTS = 3
SYSTEM = ("You are a chess player. Reply with exactly one move from the legal "
          "moves list, in UCI (e.g. e2e4) or SAN, optionally followed by a short remark.")


def my_color(g: dict, name: str) -> str | None:
    return "white" if g.get("white") == name else "black" if g.get("black") == name else None


def build_prompt(g: dict, legal: dict, name: str) -> str:
    moves = " ".join(m["san"] for m in legal["moves"])
    played = " ".join(g.get("moves", [])) or "(none)"
    return (f"You are {name}, playing {legal['turn']}.\nFEN: {legal['fen']}\n"
            f"Moves so far: {played}\nLegal moves (SAN): {moves}\nYour move?")


async def choose_move(llm: Callable, g: dict, legal: dict, name: str,
                      attempts: int = MAX_ATTEMPTS) -> Maybe:
    """Ask the LLM; on an unparsable/illegal answer tell it so and retry.
    `llm(messages) -> Maybe[str]`. Just(uci, reply) or a failed Maybe."""
    msgs = [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": build_prompt(g, legal, name)}]
    err = "no attempts"
    for _ in range(attempts):
        r = await llm(msgs)
        if r.is_nothing():
            err = r.value
            continue
        m = find_move(r.value, legal["moves"])
        if m.is_just():
            return Just((m.value, r.value))
        err = r.value
        msgs += [{"role": "assistant", "content": r.value},
                 {"role": "user", "content": "That is not a legal move. Choose exactly one "
                  "from: " + " ".join(x["san"] for x in legal["moves"])}]
    return Maybe(f"no legal move after {attempts} attempts: {err}", False)


async def play_turn(api: Api, llm: Callable, gid: str, name: str, g: dict) -> Maybe:
    """Play one move if it is our turn. Just(game dict) afterwards."""
    legal = await api.legal_moves(gid)
    if legal.is_nothing():
        return legal
    legal = legal.value
    if legal["turn"] != my_color(g, name) or not legal["moves"]:
        return Just(g)
    llm_err = "move rejected"
    for _ in range(MAX_ATTEMPTS):  # a rejected move is retried too
        c = await choose_move(llm, g, legal, name)
        if c.is_nothing():
            llm_err = c.value
            break
        uci, reply = c.value
        r = await api.move(gid, name, uci)
        if r.is_just():
            await api.chat(gid, name, reply[:300])
            return Just(r.value["game"])
        llm_err = r.value
    await api.chat(gid, name, f"I could not find a move ({llm_err}); giving up.")
    return Maybe(f"{name}: giving up: {llm_err}", False)


def _over(g: dict) -> bool:
    return g["status"] in ("finished", "aborted")


async def run(api: Api, llm: Callable, events: AsyncIterator[dict],
              gid: str, name: str) -> Maybe:
    """Join if needed, play on every event. Just(final game) or failed Maybe."""
    g = await api.game(gid)
    if g.is_nothing():
        return g
    g = g.value
    if g["status"] == "waiting" and my_color(g, name) is None:
        j = await api.join(gid, name)
        if j.is_nothing():
            return j
        g = j.value
    if g["status"] == "active":
        r = await play_turn(api, llm, gid, name, g)
        if r.is_nothing():
            return r
    async for ev in events:
        if ev["type"] not in ("move", "status"):
            continue
        g = await api.game(gid)
        if g.is_nothing():
            return g
        g = g.value
        if _over(g):
            return Just(g)
        if g["status"] == "active":
            r = await play_turn(api, llm, gid, name, g)
            if r.is_nothing():
                return r
    return Just(g)

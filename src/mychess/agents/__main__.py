"""CLI: python -m mychess.agents {player,commentator} --game ID [--profile P] [--config F]"""
from __future__ import annotations

import argparse
import asyncio
import sys
from functools import partial

import httpx

from mychess.config import load_config
from . import commentator, llm_player
from .client import Api, ws_events
from .llm import complete, resolve_profile


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="mychess.agents")
    p.add_argument("role", choices=["player", "commentator"])
    p.add_argument("--game", required=True)
    p.add_argument("--name", default="llm")
    p.add_argument("--profile", default=None, help="LLM profile (default: [llm], or commentator.profile)")
    p.add_argument("--config", default=None)
    p.add_argument("--api-url", default=None, help="default: http://<server.host>:<server.port>")
    return p


async def main(argv: list[str]) -> int:
    a = parser().parse_args(argv)
    cfg = load_config(a.config and __import__("pathlib").Path(a.config))
    if cfg.is_nothing():
        print(cfg.value, file=sys.stderr)
        return 2
    cfg = cfg.value
    pname = a.profile if a.profile is not None else (
        cfg.commentator.profile if a.role == "commentator" else "")
    prof = resolve_profile(cfg.llm, pname)
    if prof.is_nothing():
        print(prof.value, file=sys.stderr)
        return 2
    url = a.api_url or f"http://{cfg.server.host}:{cfg.server.port}"
    async with httpx.AsyncClient() as client:
        api = Api(client, url)
        llm = partial(complete, client, prof.value)
        events = ws_events(url, a.game)
        if a.role == "player":
            r = await llm_player.run(api, llm, events, a.game, a.name)
        else:
            r = await commentator.run(api, llm, events, a.game, cfg.commentator.every_nth)
    if r.is_nothing():
        print(r.value, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))

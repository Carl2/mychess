"""OpenAI-compatible chat completions client and move parsing."""
from __future__ import annotations

import re
from typing import Mapping

import httpx
from pymonad.maybe import Just, Maybe

from mychess.config import LlmConfig, LlmProfile


def resolve_profile(llm: LlmConfig, name: str = "") -> Maybe:
    """Just(LlmProfile) for a profile name ('' = the default [llm] section)."""
    if not name:
        return Just(LlmProfile(llm.base_url, llm.api_key_env, llm.model, llm.disable_thinking))
    p = llm.profiles.get(name)
    return Just(p) if p is not None else Maybe(f"unknown llm profile: {name}", False)


def _extract(data) -> Maybe:
    try:
        text = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        return Maybe("malformed LLM response", False)
    return Just(text.strip()) if isinstance(text, str) and text.strip() \
        else Maybe("empty LLM response", False)


async def complete(client: httpx.AsyncClient, profile: LlmProfile, messages: list[dict],
                   env: Mapping[str, str] | None = None, **extra) -> Maybe:
    """Just(reply text) or a failed Maybe(message)."""
    headers = {}
    key = profile.api_key(env)
    if key:
        headers["Authorization"] = f"Bearer {key}"
    url = profile.base_url.rstrip("/") + "/chat/completions"
    if profile.disable_thinking:
        extra = {"thinking": {"type": "disabled"}, **extra}
    try:
        r = await client.post(url, headers=headers, timeout=120,
                              json={"model": profile.model, "messages": messages, **extra})
        r.raise_for_status()
        return _extract(r.json())
    except (httpx.HTTPError, ValueError) as e:
        return Maybe(f"LLM request failed: {e}", False)


def find_move(reply: str, legal: list[dict]) -> Maybe:
    """First token of the reply that is a legal move (UCI or SAN) -> Just(uci)."""
    table = {}
    for m in legal:
        table[m["uci"]] = m["uci"]
        table.setdefault(m["san"], m["uci"])
        table.setdefault(m["san"].rstrip("+#"), m["uci"])
    for tok in re.findall(r"[A-Za-z0-9=+#\-]+", reply):
        if tok in table:
            return Just(table[tok])
    return Maybe("no legal move found in reply", False)

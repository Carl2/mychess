"""Single seam for player identity. POC: the claimed name is trusted.
Replace `current_player` with a token lookup later."""
from __future__ import annotations


def current_player(claimed: str) -> str:
    return claimed.strip()

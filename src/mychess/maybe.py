"""Helpers around pymonad's Maybe."""
from pymonad.maybe import Just, Maybe, Nothing

__all__ = ["Just", "Maybe", "Nothing", "get"]


def get(m: Maybe):
    """Value inside a Just (None for Nothing)."""
    return m.maybe(None, lambda x: x)

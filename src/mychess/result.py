"""Tiny Result monad (railway-oriented bind chains)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Generic, TypeVar

T = TypeVar("T")
E = TypeVar("E")
U = TypeVar("U")


@dataclass(frozen=True)
class Ok(Generic[T]):
    value: T

    def bind(self, f: Callable[[T], "Result[U, E]"]) -> "Result[U, E]":
        return f(self.value)

    def map(self, f: Callable[[T], U]) -> "Ok[U]":
        return Ok(f(self.value))

    @property
    def is_ok(self) -> bool:
        return True


@dataclass(frozen=True)
class Err(Generic[E]):
    error: E

    def bind(self, f) -> "Err[E]":
        return self

    def map(self, f) -> "Err[E]":
        return self

    @property
    def is_ok(self) -> bool:
        return False


Result = Ok[T] | Err[E]

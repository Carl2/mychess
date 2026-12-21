"""Typed settings loaded from TOML; env vars (MYCHESS_<SECTION>_<KEY>) override."""
from __future__ import annotations

import os
import sys
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Mapping

from .maybe import Just, Maybe, Nothing, get

PRESETS = ("3m", "10m", "1h", "unlimited")


@dataclass(frozen=True)
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8000


@dataclass(frozen=True)
class NatsConfig:
    url: str = "nats://localhost:4222"
    stream: str = "MYCHESS"


@dataclass(frozen=True)
class LlmProfile:
    base_url: str = "https://api.deepseek.com/v1"
    api_key_env: str = ""  # optional: empty = no key (e.g. local llama-server)
    model: str = "deepseek-flash"

    def api_key(self, env: Mapping[str, str] | None = None) -> str | None:
        if not self.api_key_env:
            return None
        return (env if env is not None else os.environ).get(self.api_key_env)


@dataclass(frozen=True)
class LlmConfig(LlmProfile):
    api_key_env: str = "DEEPSEEK_API_KEY"
    profiles: dict[str, LlmProfile] = field(default_factory=dict)


@dataclass(frozen=True)
class CommentatorConfig:
    enabled: bool = True
    every_nth: int = 1
    profile: str = ""


@dataclass(frozen=True)
class GameDefaults:
    time_preset: str = "10m"
    increment: int = 0
    first_move_timeout: int = 60  # seconds


@dataclass(frozen=True)
class Config:
    server: ServerConfig = field(default_factory=ServerConfig)
    nats: NatsConfig = field(default_factory=NatsConfig)
    llm: LlmConfig = field(default_factory=LlmConfig)
    commentator: CommentatorConfig = field(default_factory=CommentatorConfig)
    game: GameDefaults = field(default_factory=GameDefaults)


_SECTIONS = {"server": ServerConfig, "nats": NatsConfig, "llm": LlmConfig,
             "commentator": CommentatorConfig, "game": GameDefaults}


def _coerce(typ, raw, where: str) -> Maybe:
    try:
        if typ in (bool, "bool"):
            if isinstance(raw, bool):
                return Just(raw)
            s = str(raw).strip().lower()
            if s in ("1", "true", "yes", "on"):
                return Just(True)
            if s in ("0", "false", "no", "off"):
                return Just(False)
            raise ValueError
        if typ in (int, "int"):
            if isinstance(raw, bool):
                raise ValueError
            return Just(int(raw))
        if typ in (str, "str"):
            if not isinstance(raw, str):
                raise ValueError
            return Just(raw)
    except (ValueError, TypeError):
        pass
    return Nothing


def _build(cls, data: Mapping, section: str, env: Mapping[str, str]) -> Maybe:
    kwargs = {}
    known = {f.name: f for f in fields(cls) if f.name != "profiles"}
    for k in data:
        if k not in known and not (k == "profiles" and cls is LlmConfig):
            return Nothing
    for name, f in known.items():
        envkey = f"MYCHESS_{section.upper()}_{name.upper()}"
        raw = env.get(envkey, data.get(name, None))
        if raw is None:
            continue
        r = _coerce(f.type, raw, envkey if envkey in env else f"{section}.{name}")
        if r.is_nothing():
            return r
        kwargs[name] = get(r)
    return Just(kwargs)


def _validate(c: Config) -> Maybe:
    if not 0 < c.server.port < 65536:
        return Nothing
    if c.game.time_preset not in PRESETS:
        return Nothing
    if c.game.increment < 0:
        return Nothing
    if c.game.first_move_timeout <= 0:
        return Nothing
    if c.commentator.every_nth < 1:
        return Nothing
    if c.commentator.profile and c.commentator.profile not in c.llm.profiles:
        return Nothing
    return Just(c)


def parse_config(data: Mapping, env: Mapping[str, str] | None = None) -> Maybe:
    """Just(Config) or Nothing."""
    env = os.environ if env is None else env
    parts = {}
    for section, cls in _SECTIONS.items():
        sdata = data.get(section, {})
        if not isinstance(sdata, dict):
            return Nothing
        r = _build(cls, sdata, section, env)
        if r.is_nothing():
            return r
        kwargs = get(r)
        if cls is LlmConfig:
            profiles = {}
            for pname, pdata in sdata.get("profiles", {}).items():
                pr = _build(LlmProfile, pdata, f"llm.profiles.{pname}", {})
                if pr.is_nothing():
                    return pr
                profiles[pname] = LlmProfile(**get(pr))
            kwargs["profiles"] = profiles
        parts[section] = cls(**kwargs)
    unknown = set(data) - set(_SECTIONS)
    if unknown:
        return Nothing
    return _validate(Config(**parts))


def resolve_path(argv: list[str] | None = None,
                 env: Mapping[str, str] | None = None) -> Path:
    argv = sys.argv[1:] if argv is None else argv
    env = os.environ if env is None else env
    for i, a in enumerate(argv):
        if a == "--config" and i + 1 < len(argv):
            return Path(argv[i + 1])
        if a.startswith("--config="):
            return Path(a.split("=", 1)[1])
    return Path(env.get("MYCHESS_CONFIG", "./mychess.toml"))


def load_config(path: Path | None = None, env: Mapping[str, str] | None = None,
                argv: list[str] | None = None) -> Maybe:
    path = path or resolve_path(argv, env)
    data: dict = {}
    if path.exists():
        try:
            data = tomllib.loads(path.read_text())
        except (tomllib.TOMLDecodeError, OSError) as e:
            return Nothing
    return parse_config(data, env)

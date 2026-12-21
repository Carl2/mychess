"""Typed settings loaded from TOML; env vars (MYCHESS_<SECTION>_<KEY>) override."""
from __future__ import annotations

import os
import sys
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Mapping

from .result import Err, Ok, Result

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
    api_key_env: str = "DEEPSEEK_API_KEY"
    model: str = "deepseek-flash"

    def api_key(self, env: Mapping[str, str] | None = None) -> str | None:
        return (env if env is not None else os.environ).get(self.api_key_env)


@dataclass(frozen=True)
class LlmConfig(LlmProfile):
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


def _coerce(typ, raw, where: str) -> Result:
    try:
        if typ in (bool, "bool"):
            if isinstance(raw, bool):
                return Ok(raw)
            s = str(raw).strip().lower()
            if s in ("1", "true", "yes", "on"):
                return Ok(True)
            if s in ("0", "false", "no", "off"):
                return Ok(False)
            raise ValueError
        if typ in (int, "int"):
            if isinstance(raw, bool):
                raise ValueError
            return Ok(int(raw))
        if typ in (str, "str"):
            if not isinstance(raw, str):
                raise ValueError
            return Ok(raw)
    except (ValueError, TypeError):
        pass
    return Err(f"invalid value for {where}: {raw!r}")


def _build(cls, data: Mapping, section: str, env: Mapping[str, str]) -> Result:
    kwargs = {}
    known = {f.name: f for f in fields(cls) if f.name != "profiles"}
    for k in data:
        if k not in known and not (k == "profiles" and cls is LlmConfig):
            return Err(f"unknown key {section}.{k}")
    for name, f in known.items():
        envkey = f"MYCHESS_{section.upper()}_{name.upper()}"
        raw = env.get(envkey, data.get(name, None))
        if raw is None:
            continue
        r = _coerce(f.type, raw, envkey if envkey in env else f"{section}.{name}")
        if not r.is_ok:
            return r
        kwargs[name] = r.value
    return Ok(kwargs)


def _validate(c: Config) -> Result:
    if not 0 < c.server.port < 65536:
        return Err(f"server.port out of range: {c.server.port}")
    if c.game.time_preset not in PRESETS:
        return Err(f"game.time_preset must be one of {PRESETS}")
    if c.game.increment < 0:
        return Err("game.increment must be >= 0")
    if c.game.first_move_timeout <= 0:
        return Err("game.first_move_timeout must be > 0")
    if c.commentator.every_nth < 1:
        return Err("commentator.every_nth must be >= 1")
    if c.commentator.profile and c.commentator.profile not in c.llm.profiles:
        return Err(f"commentator.profile unknown: {c.commentator.profile}")
    return Ok(c)


def parse_config(data: Mapping, env: Mapping[str, str] | None = None) -> Result:
    """Ok(Config) or Err(message)."""
    env = os.environ if env is None else env
    parts = {}
    for section, cls in _SECTIONS.items():
        sdata = data.get(section, {})
        if not isinstance(sdata, dict):
            return Err(f"[{section}] must be a table")
        r = _build(cls, sdata, section, env)
        if not r.is_ok:
            return r
        kwargs = r.value
        if cls is LlmConfig:
            profiles = {}
            for pname, pdata in sdata.get("profiles", {}).items():
                pr = _build(LlmProfile, pdata, f"llm.profiles.{pname}", {})
                if not pr.is_ok:
                    return pr
                profiles[pname] = LlmProfile(**{**{k: v for k, v in kwargs.items()}, **pr.value})
            kwargs["profiles"] = profiles
        parts[section] = cls(**kwargs)
    unknown = set(data) - set(_SECTIONS)
    if unknown:
        return Err(f"unknown section(s): {sorted(unknown)}")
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
                argv: list[str] | None = None) -> Result:
    path = path or resolve_path(argv, env)
    data: dict = {}
    if path.exists():
        try:
            data = tomllib.loads(path.read_text())
        except (tomllib.TOMLDecodeError, OSError) as e:
            return Err(f"cannot read {path}: {e}")
    return parse_config(data, env)

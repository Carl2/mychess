"""Typed settings loaded from TOML; env vars (MYCHESS_<SECTION>_<KEY>) override."""
from __future__ import annotations

import os
import sys
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Mapping

from pymonad.maybe import Just, Maybe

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
    disable_thinking: bool = False  # send {"thinking": {"type": "disabled"}} (DeepSeek)

    def api_key(self, env: Mapping[str, str] | None = None) -> str | None:
        if not self.api_key_env:
            return None
        return (env if env is not None else os.environ).get(self.api_key_env)


@dataclass(frozen=True)
class LlmConfig(LlmProfile):
    api_key_env: str = "DEEPSEEK_API_KEY"
    disable_thinking: bool = True  # DeepSeek's default thinking mode can take minutes per move
    profiles: dict[str, LlmProfile] = field(default_factory=dict)


@dataclass(frozen=True)
class CommentatorConfig:
    enabled: bool = True
    every_nth: int = 1
    profile: str = ""


@dataclass(frozen=True)
class TtsConfig:
    enabled: bool = True
    url: str = "https://api.deepseek.com/v1/tools/tts"
    api_key_env: str = "DEEPSEEK_API_KEY"
    voice_id: str = "stella"  # stella | tide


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
    tts: TtsConfig = field(default_factory=TtsConfig)
    game: GameDefaults = field(default_factory=GameDefaults)


_SECTIONS = {"server": ServerConfig, "nats": NatsConfig, "llm": LlmConfig,
             "commentator": CommentatorConfig, "tts": TtsConfig, "game": GameDefaults}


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
            if isinstance(raw, float):
                raise ValueError
            return Just(int(raw))
        if typ in (str, "str"):
            if not isinstance(raw, str):
                raise ValueError
            return Just(raw)
    except (ValueError, TypeError):
        pass
    return Maybe(f"invalid value for {where}: {raw!r}", False)


def _build(cls, data: Mapping, section: str, env: Mapping[str, str]) -> Maybe:
    kwargs = {}
    known = {f.name: f for f in fields(cls) if f.name != "profiles"}
    for k in data:
        if k not in known and not (k == "profiles" and cls is LlmConfig):
            return Maybe(f"unknown key {section}.{k}", False)
    for name, f in known.items():
        envkey = "MYCHESS_" + f"{section}_{name}".upper().replace(".", "_").replace("-", "_")
        raw = env.get(envkey, data.get(name, None))
        if raw is None:
            continue
        r = _coerce(f.type, raw, envkey if envkey in env else f"{section}.{name}")
        if r.is_nothing():
            return r
        kwargs[name] = r.value
    return Just(kwargs)


def _validate(c: Config) -> Maybe:
    if not 0 < c.server.port < 65536:
        return Maybe(f"server.port out of range: {c.server.port}", False)
    if c.game.time_preset not in PRESETS:
        return Maybe(f"game.time_preset must be one of {PRESETS}", False)
    if c.game.increment < 0:
        return Maybe("game.increment must be >= 0", False)
    if c.game.first_move_timeout <= 0:
        return Maybe("game.first_move_timeout must be > 0", False)
    if c.commentator.every_nth < 1:
        return Maybe("commentator.every_nth must be >= 1", False)
    if c.commentator.profile and c.commentator.profile not in c.llm.profiles:
        return Maybe(f"commentator.profile unknown: {c.commentator.profile}", False)
    return Just(c)


def parse_config(data: Mapping, env: Mapping[str, str] | None = None) -> Maybe:
    """Just(Config), or a failed Maybe whose value is the message."""
    env = os.environ if env is None else env
    parts = {}
    for section, cls in _SECTIONS.items():
        sdata = data.get(section, {})
        if not isinstance(sdata, dict):
            return Maybe(f"[{section}] must be a table", False)
        r = _build(cls, sdata, section, env)
        if r.is_nothing():
            return r
        kwargs = r.value
        if cls is LlmConfig:
            profiles = {}
            raw_profiles = sdata.get("profiles", {})
            if not isinstance(raw_profiles, dict):
                return Maybe("llm.profiles must be a table", False)
            for pname, pdata in raw_profiles.items():
                if not isinstance(pdata, dict):
                    return Maybe(f"llm.profiles.{pname} must be a table", False)
                pr = _build(LlmProfile, pdata, f"llm.profiles.{pname}", env)
                if pr.is_nothing():
                    return pr
                profiles[pname] = LlmProfile(**pr.value)
            kwargs["profiles"] = profiles
        parts[section] = cls(**kwargs)
    unknown = set(data) - set(_SECTIONS)
    if unknown:
        return Maybe(f"unknown section(s): {sorted(unknown)}", False)
    return _validate(Config(**parts))


def resolve_path(argv: list[str] | None = None,
                 env: Mapping[str, str] | None = None) -> Maybe:
    """Just(Path) from --config / MYCHESS_CONFIG / default; failed Maybe on error."""
    try:
        argv = sys.argv[1:] if argv is None else argv
        env = os.environ if env is None else env
        for i, a in enumerate(argv):
            if a == "--config":
                if i + 1 >= len(argv):
                    return Maybe("--config needs a path", False)
                return Just(Path(argv[i + 1]))
            if a.startswith("--config="):
                return Just(Path(a.split("=", 1)[1]))
        return Just(Path(env.get("MYCHESS_CONFIG", "./mychess.toml")))
    except Exception as e:  # noqa: BLE001
        return Maybe(f"cannot resolve config path: {e}", False)


def _read(path: Path) -> Maybe:
    try:
        return Just(tomllib.loads(path.read_text()) if path.exists() else {})
    except (tomllib.TOMLDecodeError, OSError) as e:
        return Maybe(f"cannot read {path}: {e}", False)


def _parse_with(env: Mapping[str, str] | None):
    def step(data: Mapping) -> Maybe:
        return parse_config(data, env)
    return step


def load_config(path: Path | None = None, env: Mapping[str, str] | None = None,
                argv: list[str] | None = None) -> Maybe:
    p = Just(path) if path is not None else resolve_path(argv, env)
    return p.bind(_read).bind(_parse_with(env))

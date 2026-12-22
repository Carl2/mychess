from pathlib import Path
from mychess.config import load_config, parse_config, resolve_path


def test_defaults_missing_file(tmp_path):
    c = load_config(tmp_path / "none.toml", env={}).value
    assert c.server.host == "127.0.0.1" and c.server.port == 8000
    assert c.nats.url == "nats://localhost:4222"
    assert c.game.time_preset == "10m"


def test_file_and_profiles(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[server]\nport=9000\n[llm]\nmodel="m"\n[llm.profiles.loc]\nbase_url="http://x"\n'
                 '[commentator]\nprofile="loc"\nevery_nth=3\n')
    c = load_config(p, env={}).value
    assert c.server.port == 9000 and c.llm.model == "m"
    assert c.llm.profiles["loc"].base_url == "http://x"
    assert c.llm.profiles["loc"].api_key_env == ""
    assert c.commentator.every_nth == 3


def test_env_override_and_key_by_name():
    c = parse_config({"server": {"port": 1}},
                     {"MYCHESS_SERVER_PORT": "7000", "MYCHESS_COMMENTATOR_ENABLED": "false",
                      "DEEPSEEK_API_KEY": "k"}).value
    assert c.server.port == 7000 and c.commentator.enabled is False
    assert c.llm.api_key({"DEEPSEEK_API_KEY": "k"}) == "k"


def test_invalid_values():
    assert parse_config({"server": {"port": "abc"}}, {}).is_nothing()
    assert parse_config({"server": {"port": 99999}}, {}).is_nothing()
    assert parse_config({"game": {"time_preset": "5m"}}, {}).is_nothing()
    assert parse_config({"bogus": {}}, {}).is_nothing()
    assert parse_config({"server": {"nope": 1}}, {}).is_nothing()
    assert parse_config({"commentator": {"profile": "zz"}}, {}).is_nothing()
    assert parse_config({}, {"MYCHESS_SERVER_PORT": "x"}).is_nothing()


def test_bad_toml(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text("[server\n")
    assert load_config(p, env={}).is_nothing()


def test_path_resolution():
    assert resolve_path(["--config", "a.toml"], {}).value == Path("a.toml")
    assert resolve_path([], {"MYCHESS_CONFIG": "e.toml"}).value == Path("e.toml")
    assert resolve_path([], {}).value == Path("mychess.toml")


def test_example_local_profile():
    c = load_config(Path("mychess.example.toml"), env={}).value
    p = c.llm.profiles["local"]
    assert p.base_url == "http://localhost:8080/v1" and p.model == "Qwen3.8-27B"
    assert p.api_key_env == "" and p.api_key({}) is None   # llama-server needs no key


def test_example_file_loads():
    assert not load_config(Path("mychess.example.toml"), env={}).is_nothing()


def test_failure_carries_message():
    r = parse_config({"server": {"port": 99999}}, {})
    assert r.is_nothing() and "server.port" in r.value
    assert "--config" in resolve_path(["--config"], {}).value
    assert resolve_path(["--config=x.toml"], {}).value == Path("x.toml")


def test_malformed_profiles_and_floats():
    assert parse_config({"llm": {"profiles": 42}}, {}).is_nothing()
    assert parse_config({"llm": {"profiles": {"a": 1}}}, {}).is_nothing()
    assert parse_config({"server": {"port": 8000.9}}, {}).is_nothing()
    assert parse_config({}, {"MYCHESS_SERVER_PORT": "80.5"}).is_nothing()


def test_profile_env_override():
    c = parse_config({"llm": {"profiles": {"local": {"model": "a"}}}},
                     {"MYCHESS_LLM_PROFILES_LOCAL_MODEL": "b",
                      "MYCHESS_LLM_PROFILES_LOCAL_BASE_URL": "http://h/v1"}).value
    assert c.llm.profiles["local"].model == "b"
    assert c.llm.profiles["local"].base_url == "http://h/v1"

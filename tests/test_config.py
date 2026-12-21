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
    assert c.llm.profiles["loc"].model == "m"
    assert c.commentator.every_nth == 3


def test_env_override_and_key_by_name():
    c = parse_config({"server": {"port": 1}},
                     {"MYCHESS_SERVER_PORT": "7000", "MYCHESS_COMMENTATOR_ENABLED": "false",
                      "DEEPSEEK_API_KEY": "k"}).value
    assert c.server.port == 7000 and c.commentator.enabled is False
    assert c.llm.api_key({"DEEPSEEK_API_KEY": "k"}) == "k"


def test_invalid_values():
    assert not parse_config({"server": {"port": "abc"}}, {}).is_ok
    assert not parse_config({"server": {"port": 99999}}, {}).is_ok
    assert not parse_config({"game": {"time_preset": "5m"}}, {}).is_ok
    assert not parse_config({"bogus": {}}, {}).is_ok
    assert not parse_config({"server": {"nope": 1}}, {}).is_ok
    assert not parse_config({"commentator": {"profile": "zz"}}, {}).is_ok
    assert not parse_config({}, {"MYCHESS_SERVER_PORT": "x"}).is_ok


def test_bad_toml(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text("[server\n")
    assert not load_config(p, env={}).is_ok


def test_path_resolution():
    assert resolve_path(["--config", "a.toml"], {}) == Path("a.toml")
    assert resolve_path([], {"MYCHESS_CONFIG": "e.toml"}) == Path("e.toml")
    assert resolve_path([], {}) == Path("mychess.toml")


def test_example_file_loads():
    assert load_config(Path("mychess.example.toml"), env={}).is_ok

import random
import pytest
from mychess.domain import *
from mychess.domain.game import GameStatus as S


def cfg(preset="10m", inc=0, side="white"):
    return make_config(preset, inc, side).value


def active(preset="10m", inc=0):
    g = new_game("g", cfg(preset, inc), "alice")
    return join(g, "bob", 0).value


def test_config_validation():
    assert make_config("5m").is_nothing()
    assert make_config("3m", side="x").is_nothing()
    assert make_config("3m", -1).is_nothing()
    assert cfg("unlimited").unlimited
    assert cfg("1h").base_seconds == 3600


def test_setup_to_waiting():
    g = new_game("g", cfg(side="black"), "a")
    assert g.status is S.WAITING and g.black == "a" and g.white is None


def test_waiting_to_active_sides():
    g = join(new_game("g", cfg(side="black"), "a"), "b").value
    assert g.status is S.ACTIVE and g.white == "b" and g.black == "a"
    g = join(new_game("g", cfg(), "a"), "b").value
    assert g.white == "a" and g.black == "b"


def test_random_side_resolved():
    seen = set()
    for i in range(20):
        g = join(new_game("g", cfg(side="random"), "a"), "b", rng=random.Random(i)).value
        assert {g.white, g.black} == {"a", "b"}
        seen.add(g.white)
    assert seen == {"a", "b"}


def test_join_errors():
    g = new_game("g", cfg(), "a")
    assert join(g, "a").is_nothing()
    assert join(join(g, "b").value, "c").is_nothing()


def test_move_legal_switches_clock_and_increments():
    g = active("3m", 2)
    ng, ev = play_move(g, "alice", "e2e4", 5000).value
    assert ng.status is S.ACTIVE and ng.ply == 1 and ev.san == "e4" and ev.ply == 1
    assert ng.clock.white_ms == 180000 - 5000 + 2000
    assert ng.clock.turn == "black" and ng.clock.since_ms == 5000


def test_san_accepted():
    assert not play_move(active(), "alice", "Nf3").is_nothing()


def test_validation_chain_errors():
    g = active()
    assert play_move(g, "bob", "e7e5").value == "not your turn"
    assert play_move(g, "alice", "e2e5").is_nothing()
    assert play_move(g, "alice", "zzz").is_nothing()
    assert play_move(g, "carol", "e2e4").is_nothing()
    w = new_game("g", cfg(), "a")
    assert play_move(w, "a", "e2e4").value == "game is not active"


def test_checkmate_finishes():
    g = active()
    for p, m in [("alice", "f2f3"), ("bob", "e7e5"), ("alice", "g2g4"), ("bob", "d8h4")]:
        g, _ = play_move(g, p, m).value
    assert g.status is S.FINISHED and g.result == "0-1" and g.reason == "checkmate"
    assert play_move(g, "alice", "a2a3").is_nothing()


def test_stalemate_finishes():
    g = active()
    g = Game(g.id, g.config, S.ACTIVE, "alice", "bob",
             "7k/5Q2/8/6K1/8/8/8/8 w - - 0 1", 0, g.clock)
    g, _ = play_move(g, "alice", "f7f1" if False else "g5g6").value
    assert g.status is S.FINISHED and g.result == "1/2-1/2" and g.reason == "stalemate"


def test_draw_insufficient_material():
    g = active()
    g = Game(g.id, g.config, S.ACTIVE, "alice", "bob",
             "7k/8/8/8/8/8/1b6/K1B5 w - - 0 1", 0, g.clock)
    g = Game(**{**g.__dict__, "fen": "k7/8/8/8/8/8/1r6/K7 w - - 0 1"})
    g, _ = play_move(g, "alice", "a1b2").value
    assert g.status is S.FINISHED and g.result == "1/2-1/2"


def test_resign():
    g = active()
    r = resign(g, "alice").value
    assert r.status is S.FINISHED and r.result == "0-1" and r.reason == "resign"
    assert resign(g, "bob").value.result == "1-0"
    assert resign(g, "x").is_nothing()
    assert resign(r, "alice").is_nothing()


def test_timeout():
    g = active("3m")
    assert flag_timeout(g, 1000).is_nothing()
    f = flag_timeout(g, 180000).value
    assert f.status is S.FINISHED and f.result == "0-1" and f.reason == "timeout"
    assert play_move(g, "alice", "e2e4", 181000).is_nothing()


def test_unlimited_never_flags():
    g = active("unlimited")
    assert deadline_ms(g.clock) is None
    assert flag_timeout(g, 10**12).is_nothing()
    ng, _ = play_move(g, "alice", "e2e4", 10**9).value
    assert ng.clock.white_ms is None and ng.clock.turn == "black"


def test_abort_no_first_move():
    g = active()
    a = abort_no_first_move(g).value
    assert a.status is S.ABORTED
    g2, _ = play_move(g, "alice", "e2e4", 1).value
    assert abort_no_first_move(g2).is_nothing()
    assert abort_no_first_move(a).is_nothing()


def test_clock_math():
    c = make_clock(cfg("3m", 1), 100)
    assert deadline_ms(c) == 100 + 180000
    assert remaining_ms(c, 1100) == 179000
    assert expired(c, 180100) and not expired(c, 180099)


def test_events():
    e = CommentEvent("g", 3, "nice", final=True)
    assert e.type == "comment" and e.final and e.ply == 3
    assert ChatEvent("g", "a", "hi").type == "chat"
    assert StatusEvent("g", "finished").type == "status"

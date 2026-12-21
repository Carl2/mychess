import random
from dataclasses import replace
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
    g = join(new_game("g", cfg(side="black"), "a"), "b", 0).value
    assert g.status is S.ACTIVE and g.white == "b" and g.black == "a"
    g = join(new_game("g", cfg(), "a"), "b", 0).value
    assert g.white == "a" and g.black == "b"


def test_random_side_resolved():
    seen = set()
    for i in range(20):
        g = join(new_game("g", cfg(side="random"), "a"), "b", 0, rng=random.Random(i)).value
        assert {g.white, g.black} == {"a", "b"}
        seen.add(g.white)
    assert seen == {"a", "b"}


def test_join_errors():
    g = new_game("g", cfg(), "a")
    assert join(g, "a", 0).is_nothing()
    assert join(join(g, "b", 0).value, "c", 0).is_nothing()


def test_move_legal_switches_clock_and_increments():
    g = active("3m", 2)
    ng, ev = play_move(g, "alice", "e2e4", 5000).value
    assert ng.status is S.ACTIVE and ng.ply == 1 and ev.san == "e4" and ev.ply == 1
    assert ng.clock.white_ms == 180000 - 5000 + 2000
    assert ng.clock.turn == "black" and ng.clock.since_ms == 5000


def test_san_accepted():
    assert not play_move(active(), "alice", "Nf3", 0).is_nothing()


def test_validation_chain_errors():
    g = active()
    assert play_move(g, "bob", "e7e5", 0).value == "not your turn"
    assert play_move(g, "alice", "e2e5", 0).is_nothing()
    assert play_move(g, "alice", "zzz", 0).is_nothing()
    assert play_move(g, "carol", "e2e4", 0).is_nothing()
    w = new_game("g", cfg(), "a")
    assert play_move(w, "a", "e2e4", 0).value == "game is not active"


def test_checkmate_finishes():
    g = active()
    for p, m in [("alice", "f2f3"), ("bob", "e7e5"), ("alice", "g2g4"), ("bob", "d8h4")]:
        g, _ = play_move(g, p, m, 0).value
    assert g.status is S.FINISHED and g.result == "0-1" and g.reason == "checkmate"
    assert play_move(g, "alice", "a2a3", 0).is_nothing()


def test_stalemate_finishes():
    g = active()
    g = Game(g.id, g.config, S.ACTIVE, "alice", "bob",
             "7k/5Q2/8/6K1/8/8/8/8 w - - 0 1", 0, g.clock)
    g, _ = play_move(g, "alice", "f7f1" if False else "g5g6", 0).value
    assert g.status is S.FINISHED and g.result == "1/2-1/2" and g.reason == "stalemate"


def test_draw_insufficient_material():
    g = active()
    g = Game(g.id, g.config, S.ACTIVE, "alice", "bob",
             "7k/8/8/8/8/8/1b6/K1B5 w - - 0 1", 0, g.clock)
    g = Game(**{**g.__dict__, "fen": "k7/8/8/8/8/8/1r6/K7 w - - 0 1"})
    g, _ = play_move(g, "alice", "a1b2", 0).value
    assert g.status is S.FINISHED and g.result == "1/2-1/2"


def test_resign():
    g = active()
    r = resign(g, "alice", 0).value
    assert r.status is S.FINISHED and r.result == "0-1" and r.reason == "resign"
    assert resign(g, "bob", 0).value.result == "1-0"
    assert resign(g, "x", 0).is_nothing()
    assert resign(r, "alice", 0).is_nothing()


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
    a = abort_no_first_move(g, 60000, 60).value
    assert a.status is S.ABORTED
    g2, _ = play_move(g, "alice", "e2e4", 1).value
    assert abort_no_first_move(g2, 60000, 60).is_nothing()
    assert abort_no_first_move(a, 60000, 60).is_nothing()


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


def test_null_moves_rejected():
    g = active()
    for m in ("0000", "--", "Z0"):
        assert play_move(g, "alice", m, 0).is_nothing()


def test_fivefold_repetition_draws():
    g = active()
    cycle = [("alice", "g1f3"), ("bob", "g8f6"), ("alice", "f3g1"), ("bob", "f6g8")]
    for i in range(4):
        for p, m in cycle:
            g, _ = play_move(g, p, m, 0).value
    assert g.status is S.FINISHED and g.result == "1/2-1/2"
    assert g.reason == "fivefold_repetition"


def test_threefold_not_auto():
    g = active()
    for i in range(2):
        for p, m in [("alice", "g1f3"), ("bob", "g8f6"), ("alice", "f3g1"), ("bob", "f6g8")]:
            g, _ = play_move(g, p, m, 0).value
    assert g.status is S.ACTIVE  # claimable draws are not handled by the domain


def test_abort_deadline():
    g = join(new_game("g", cfg(), "a"), "b", 1000).value
    assert abort_no_first_move(g, 60999, 60).is_nothing()
    assert abort_no_first_move(g, 61000, 60).value.status is S.ABORTED
    assert abort_no_first_move(g, 90000, 60).value.status is S.ABORTED
    g2, _ = play_move(g, "a", "e2e4", 2000).value
    assert abort_no_first_move(g2, 90000, 60).is_nothing()


def test_timeout_insufficient_material_draw():
    g = active("3m")
    g = replace(g, fen="k7/8/8/8/8/8/8/KN5r w - - 0 1".replace("KN5r", "K6N"))  # black has only a king
    f = flag_timeout(g, 180000).value
    assert f.result == "1/2-1/2" and f.reason == "timeout"
    g = replace(g, fen="k6r/8/8/8/8/8/8/K7 w - - 0 1")
    assert flag_timeout(g, 180000).value.result == "0-1"


def test_terminal_clock_frozen():
    g = active("3m", 2)
    r = resign(g, "alice", 5000).value
    assert not r.clock.running and deadline_ms(r.clock) is None
    assert not expired(r.clock, 10**9) and remaining_ms(r.clock, 10**9) == 175000
    f = flag_timeout(g, 200000).value
    assert f.clock.white_ms == 0 and not expired(f.clock, 10**9)
    for p, m in [("alice", "f2f3"), ("bob", "e7e5"), ("alice", "g2g4"), ("bob", "d8h4")]:
        g, _ = play_move(g, p, m, 1000).value
    assert not g.clock.running and deadline_ms(g.clock) is None


def test_now_ms_required():
    with pytest.raises(TypeError):
        play_move(active(), "alice", "e2e4")

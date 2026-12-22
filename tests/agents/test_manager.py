import asyncio

from pymonad.maybe import Just, Maybe

from mychess.agents.manager import AgentManager
from mychess.config import LlmProfile

P = LlmProfile()


def fake(behaviour):
    """Runner that records its calls; behaviour(report) is awaited as the agent body."""
    calls = []

    async def runner(role, gid, profile, name, report):
        calls.append((role, gid, name))
        return await behaviour(report)
    runner.calls = calls
    return runner


async def forever(report):
    await asyncio.sleep(3600)


async def test_start_lists_and_stops():
    m = AgentManager(fake(forever))
    r = m.start("g1", "player", "", P, "Bot")
    assert r.value == {"game_id": "g1", "role": "player", "profile": "", "name": "Bot",
                       "state": "running", "error": None}
    await asyncio.sleep(0)
    assert m.list("g1")[0]["state"] == "running" and m.running() == {"g1"} and m.list("g2") == []
    assert (await m.stop("g1", "player")).value["state"] == "stopped"
    assert m.running() == set()
    assert (await m.stop("g1", "commentator")).is_nothing()


async def test_one_per_role_and_restart_after_stop():
    m = AgentManager(fake(forever))
    assert m.start("g1", "player", "", P, "Bot").is_just()
    dup = m.start("g1", "player", "", P, "Bot2")
    assert dup.is_nothing() and dup.value.startswith("conflict")
    assert m.start("g1", "commentator", "", P, "").is_just()
    assert m.start("g2", "player", "", P, "Bot").is_just()
    await m.stop("g1", "player")
    assert m.start("g1", "player", "", P, "Bot").is_just()
    assert m.start("g1", "referee", "", P, "x").is_nothing()
    await m.shutdown()


async def test_natural_end_and_failure_are_recorded():
    async def done(report):
        return Just(None)

    async def failed(report):
        report("transient")
        return Maybe("api unreachable", False)

    async def crash(report):
        raise RuntimeError("boom")
    m = AgentManager(fake(done))
    m.start("g1", "player", "", P, "Bot")
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert m.list("g1")[0]["state"] == "stopped"
    m.runner = fake(failed)
    m.start("g1", "player", "", P, "Bot")
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    a = m.list("g1")[0]
    assert a["state"] == "failed" and a["error"] == "api unreachable"
    m.runner = fake(crash)
    m.start("g1", "commentator", "", P, "")
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert [x for x in m.list("g1") if x["role"] == "commentator"][0]["error"] == "RuntimeError: boom"


async def test_report_sets_error_while_running():
    gate = asyncio.Event()

    async def body(report):
        report("no legal move")
        await gate.wait()
        return Just(None)
    m = AgentManager(fake(body))
    m.start("g1", "player", "", P, "Bot")
    await asyncio.sleep(0)
    assert m.list("g1")[0]["error"] == "no legal move" and m.list("g1")[0]["state"] == "running"
    gate.set()
    await m.shutdown()


async def test_stop_game_cancels_and_forgets():
    r = fake(forever)
    m = AgentManager(r)
    m.start("g1", "player", "", P, "Bot")
    m.start("g1", "commentator", "", P, "")
    m.start("g2", "player", "", P, "Bot")
    await asyncio.sleep(0)
    tasks = [a.task for a in m.agents.values()]
    await m.stop_game("g1")
    assert m.list("g1") == [] and len(m.list("g2")) == 1
    assert tasks[0].done() and tasks[1].done() and not tasks[2].done()
    await m.shutdown()
    assert tasks[2].done()

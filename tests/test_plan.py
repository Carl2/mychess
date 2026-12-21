"""Smoke tests for the proof-of-concept plan."""

from pathlib import Path


def test_plan_has_approval_gate_and_implementation_tasks():
    plan = (Path(__file__).resolve().parents[1] / "docs" / "plan.org").read_text()

    assert "#+TITLE:" in plan
    assert "** REVIEW T7:" in plan
    for task in range(1, 7):
        assert f"** TODO T{task}:" in plan

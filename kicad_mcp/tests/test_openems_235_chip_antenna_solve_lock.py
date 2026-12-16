"""Issue #235 — ``openems_chip_antenna_check(stage="solve")`` takes the one
solve slot, and ``engine_run`` never adopts another call's record.

Before: the chip-antenna check was the only engine-running openEMS tool
without :func:`one_solve_at_a_time`. With another solve in flight its
``engine_run`` found ``_STATE["active"]`` set, took it for its own record,
started a second engine beside the first and, on the way out, blanked the
first call's ``sim_dir`` / ``log_path`` / ``engine_started_at`` — so
``openems_status`` misreported the solve still running.

No solver is needed: the engine entry point (``evaluate_chip_antenna``) and
the availability probe are monkeypatched.
"""
from __future__ import annotations

import threading

import pytest

from kicad_mcp.openems import chip_antenna_static, solve_lock
from kicad_mcp.openems import server as em_server
from kicad_mcp.openems.server import openems_chip_antenna_check
from kicad_mcp.openems.solve_lock import (
    SolveBusy,
    engine_run,
    one_solve_at_a_time,
    snapshot,
)


@pytest.fixture(autouse=True)
def _idle():
    solve_lock._STATE["active"] = None
    yield
    solve_lock._STATE["active"] = None


class _Available:
    def available(self) -> dict:
        return {"available": True, "reason": None}


@pytest.fixture
def evaluate_calls(monkeypatch) -> list[dict]:
    """Record every call into the engine path; return a stub result."""
    calls: list[dict] = []

    def fake(pcb_path, mpn, antenna_ref, **kw):
        calls.append({"stage": kw.get("stage"), "during": snapshot()})
        return {"ok": True, "stage": kw.get("stage")}

    monkeypatch.setattr(chip_antenna_static, "evaluate_chip_antenna", fake)
    monkeypatch.setattr(em_server, "OpenEMSBackend", _Available)
    return calls


@pytest.fixture
def held_slot(tmp_path):
    """A decorated stub tool parked mid-engine-run in ``tmp_path / 'first'``."""
    started, release = threading.Event(), threading.Event()
    sim = tmp_path / "first"

    @one_solve_at_a_time
    def first_tool():
        with engine_run(sim, log_path=sim / "openems_engine.log"):
            started.set()
            release.wait(5.0)
        return {"ok": True}

    t = threading.Thread(target=first_tool, daemon=True)
    t.start()
    assert started.wait(2.0)
    try:
        yield sim
    finally:
        release.set()
        t.join(5.0)
    assert snapshot() is None


def test_solve_stage_is_told_busy_and_never_reaches_the_engine(held_slot, evaluate_calls):
    res = openems_chip_antenna_check("b.kicad_pcb", "MPN", "AE1", stage="solve")
    assert evaluate_calls == []
    assert res["ok"] is False
    assert res["busy"]["tool"] == "first_tool"
    assert "openEMS is busy" in res["error"]
    # The first call's record is untouched: status still says where it runs.
    rec = snapshot()
    assert rec["tool"] == "first_tool"
    assert rec["sim_dir"] == str(held_slot)
    assert rec["log_path"] == str(held_slot / "openems_engine.log")
    assert rec["engine_started_at"]


def test_rules_stage_stays_lock_free_during_a_solve(held_slot, evaluate_calls):
    res = openems_chip_antenna_check("b.kicad_pcb", "MPN", "AE1", stage="rules")
    assert res == {"ok": True, "stage": "rules"}
    assert [c["stage"] for c in evaluate_calls] == ["rules"]
    assert evaluate_calls[0]["during"]["tool"] == "first_tool"


def test_solve_stage_holds_the_slot_under_its_tool_name(evaluate_calls):
    res = openems_chip_antenna_check("b.kicad_pcb", "MPN", "AE1", stage="solve")
    assert res == {"ok": True, "stage": "solve"}
    assert evaluate_calls[0]["during"]["tool"] == "openems_chip_antenna_check"
    assert snapshot() is None


def test_engine_run_refuses_another_calls_record(held_slot, tmp_path):
    """The hardening: an unserialised caller (no slot of its own) that meets
    another call's record is refused, and that record keeps its fields."""
    with pytest.raises(SolveBusy, match="openEMS is busy: first_tool"), \
            engine_run(tmp_path / "intruder"):
        pytest.fail("a second engine must not start beside the first")
    rec = snapshot()
    assert rec["sim_dir"] == str(held_slot)
    assert rec["engine_started_at"]


def test_solve_busy_is_caught_by_the_tools_runtime_error_handler():
    """Every tool turns ``RuntimeError`` into ``{ok: False, error}``."""
    assert issubclass(SolveBusy, RuntimeError)

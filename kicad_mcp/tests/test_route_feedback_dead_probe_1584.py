"""SR-1584 — a KRT probe that produced NO census must not win the refine loop.

``diagnose_routability`` reports a probe that started and then died — a timeout,
an exit with no ``JSON_SUMMARY``, a missing board — as

    {"ok": False, "available": True, "reason": "KRT timed out after 180.0s"}

with no ``summary`` key and no ``placement_bound`` key. ``_probe_text`` read that
through ``.get(..., 0)`` defaults, so a dead probe became
``_Probe(n_placement_bound=0, unconnected_pads=0, placement_bound=[])`` — and
``_Probe.key`` is ``(n_placement_bound, unconnected_pads)``, **lower is better**.
``(0, 0)`` is the global minimum. The best score the loop can award went to the
one candidate nothing was known about.

Two consequences, one test each:

* a dead **baseline** made ``best.n_placement_bound == 0``, so the
  ``while ... > 0`` hill-climb never ran and the result came back
  ``stopped_because="converged"`` — a board reported as having no
  placement-bound nets that was never measured;
* a dead **trial** beat every real candidate, so ``accepted`` went True and
  ``<stem>.route_refined.kicad_pcb`` was written with a move justified by no
  measurement at all. This module's contract is "the acceptance signal is the
  router itself — there is no proxy to game", and a census-less probe is exactly
  a proxy with a perfect score.

Hermetic: ``diagnose_routability`` is stubbed, so these run without KRT. The
same distinction (``ok`` is what says a census exists; ``available`` only says a
checkout is installed) is SR-1578 in the placement-fidelity grader and has always
been made by ``cooperative._partition_residual``.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project, pcb_writer
from kicad_mcp.authoring.pcb import route_feedback as RF
from kicad_mcp.authoring.pcb.route_feedback import _Probe, refine_pcb_by_routability

DEAD = {"ok": False, "available": True,
        "reason": "KRT timed out after 180.0s", "stdout_tail": ""}


def _live(placement_bound: list, pads_total: int = 4, pads_connected: int = 3):
    """A census-carrying diagnosis, the shape ``ok: True`` returns."""
    return {
        "ok": True, "available": True,
        "summary": {"nets_routed": 2, "nets_failed": len(placement_bound),
                    "pads_connected": pads_connected, "pads_total": pads_total,
                    "placement_bound_nets": len(placement_bound),
                    "congestion_nets": 0},
        "probe_geometry": {"clearance": 0.2, "track_width": 0.2},
        "placement_bound": list(placement_bound),
        "failed": [{"net": n, "placement_bound": True, "failed_pads": [],
                    "blockers": [], "blocker_kind": "placement"}
                   for n in placement_bound],
        "sub_rule_rescued": [],
    }


# --- the key itself ---------------------------------------------------------

def test_an_unmeasured_probe_loses_to_every_measured_one():
    dead = _Probe(n_placement_bound=0, unconnected_pads=0, placement_bound=[],
                  raw=DEAD, measured=False)
    perfect = _Probe(n_placement_bound=0, unconnected_pads=0,
                     placement_bound=[], raw={}, measured=True)
    awful = _Probe(n_placement_bound=99, unconnected_pads=99,
                   placement_bound=["X"] * 99, raw={}, measured=True)
    assert not dead.key < perfect.key
    assert not dead.key < awful.key, \
        "a probe that never ran must not beat the worst measured candidate"
    assert perfect.key < dead.key and awful.key < dead.key


def test_a_census_carrying_diagnosis_is_measured(monkeypatch, tmp_path):
    """The positive half: the ordinary path is unchanged and still ints."""
    monkeypatch.setattr(RF, "diagnose_routability",
                        lambda *a, **k: _live(["SIG"], 4, 3))
    probe, _ = RF._probe_text("(kicad_pcb)", tmp_path, "t", None, object(),
                              RF._ProbeRules())
    assert probe.measured is True
    assert probe.key == (1, 1) and all(isinstance(v, int) for v in probe.key)


def test_a_census_less_diagnosis_is_not_measured(monkeypatch, tmp_path):
    monkeypatch.setattr(RF, "diagnose_routability", lambda *a, **k: dict(DEAD))
    probe, _ = RF._probe_text("(kicad_pcb)", tmp_path, "t", None, object(),
                              RF._ProbeRules())
    assert probe.measured is False
    assert probe.raw["reason"] == DEAD["reason"]


# --- the loop ---------------------------------------------------------------

def _boxed_spec() -> dict:
    """A victim ``R1`` ringed by foreign-net caps — the loop's own fixture shape
    (`test_route_feedback._movable_spec`), pinned so the board is deterministic.
    Here it only has to BUILD; every probe verdict is stubbed."""
    vx, vy, r = 20.0, 15.0, 1.2
    parts = [{"ref": "J1", "value": "CONN", "footprint": "0402",
              "pcb_at_mm": [6.0, 15.0]},
             {"ref": "R1", "value": "1k", "footprint": "0402",
              "pcb_at_mm": [vx, vy]}]
    nets = {"SIG": [["J1", "1"], ["R1", "1"]], "GND": [["J1", "2"], ["R1", "2"]]}
    for i, (bx, by) in enumerate([(vx, vy - r), (vx, vy + r), (vx - r, vy),
                                  (vx + r, vy), (vx - r, vy - r),
                                  (vx + r, vy + r), (vx - r, vy + r),
                                  (vx + r, vy - r)]):
        ref = f"C{i + 1}"
        parts.append({"ref": ref, "value": "1u", "footprint": "0402",
                      "pcb_at_mm": [bx, by]})
        nets[f"B{i + 1}"] = [[ref, "1"], [ref, "2"]]
    return {"board": {"layers": 2, "size_mm": [30, 30]}, "parts": parts,
            "nets": [{"name": k, "nodes": v} for k, v in nets.items()]}


@pytest.fixture
def boxed(tmp_path, monkeypatch):
    # Every probe verdict below is stubbed, so the KRT checkout is not under test —
    # but `refine_pcb_by_routability` asks the backend first and returns
    # ``available=False`` before reaching the stub on a runner without one (SR-1621).
    monkeypatch.setattr(RF.KiCadRoutingToolsBackend, "available",
                        lambda self: (True, ""))
    spec = _boxed_spec()
    res = build_project(spec, tmp_path / "mv", project_name="mv",
                        place_board=False, schematic=False)
    return Path(res["files"]["pcb"]), pcb_writer.parse_spec(spec, strict=True)


def test_a_dead_baseline_is_not_a_converged_board(monkeypatch, boxed):
    """Consequence 1. Every probe dies, starting with ``iter0``. The loop must
    report no verdict — not that the board has zero placement-bound nets."""
    pcb, circuit = boxed
    monkeypatch.setattr(RF, "diagnose_routability", lambda *a, **k: dict(DEAD))
    res = refine_pcb_by_routability(pcb, circuit, max_iters=8)

    assert res.available is False, res.to_dict()
    assert res.accepted is False
    assert res.stopped_because != "converged", \
        "an unmeasured board must never be reported converged"
    assert "180.0s" in (res.reason or ""), res.to_dict()
    assert res.placement_bound_after == [] and res.moves == []
    assert res.out_pcb is None
    assert not pcb.with_suffix(".route_refined.kicad_pcb").exists()


def test_a_dead_trial_probe_is_never_accepted(monkeypatch, boxed):
    """Consequence 2, the one that mutates. The baseline censuses (SIG boxed),
    then every trial probe dies. The loop must find no improving move and write
    nothing — before the fix each dead trial scored ``(0, 0)`` and the first one
    was committed."""
    pcb, circuit = boxed
    calls = {"n": 0}

    def _diag(*a, **k):
        calls["n"] += 1
        return _live(["SIG"], 4, 3) if calls["n"] == 1 else dict(DEAD)

    monkeypatch.setattr(RF, "diagnose_routability", _diag)
    res = refine_pcb_by_routability(pcb, circuit, max_iters=8, drc_guard=False)

    assert res.available is True, res.to_dict()
    assert calls["n"] > 1, "the loop never probed a trial — fixture is inert"
    assert res.accepted is False, res.to_dict()
    assert res.moves == [], res.to_dict()
    assert res.out_pcb is None
    assert not pcb.with_suffix(".route_refined.kicad_pcb").exists()
    # the baseline census still reaches the caller
    assert res.placement_bound_before == ["SIG"]
    assert tuple(res.before) == (1, 1)
    assert json.dumps(res.to_dict())          # serializes: no infinities leaked


def test_a_live_trial_that_improves_is_still_accepted(monkeypatch, boxed):
    """Control: the fix must not make the loop refuse real wins. Baseline has
    SIG boxed; the first trial censuses clean, so it is accepted."""
    pcb, circuit = boxed
    calls = {"n": 0}

    def _diag(*a, **k):
        calls["n"] += 1
        return _live(["SIG"], 4, 3) if calls["n"] == 1 else _live([], 4, 4)

    monkeypatch.setattr(RF, "diagnose_routability", _diag)
    res = refine_pcb_by_routability(pcb, circuit, max_iters=8, drc_guard=False)

    assert res.accepted is True, res.to_dict()
    assert res.moves and tuple(res.after) < tuple(res.before)
    assert res.placement_bound_after == []


# --- #143: the DRC guard ----------------------------------------------------

def _errors(n: int | None) -> list[dict] | None:
    return None if n is None else [{"type": "clearance", "severity": "error",
                                    "description": f"error {i}"} for i in range(n)]


@pytest.mark.parametrize("counts,accepted,rejected,said", [
    ([0, 3], False, True, None),            # the baseline was checked, every move adds errors
    ([None, 0, 3], False, True, None),      # asked again, the baseline was there after all
    ([0, None], False, False, "4 move(s) that improve"),        # not taken, and not blamed
    ([None, None, 3], False, False, "the DRC guard did not run"),    # #953: so no move either
])
def test_a_lost_drc_does_not_quietly_end_the_guard(monkeypatch, boxed, counts, accepted, rejected,
                                                   said):
    pcb, circuit = boxed
    asked = []

    def probe(*_a, **_k):
        asked.append(1)
        return _live(["SIG"] if len(asked) == 1 else [], 4, 3 if len(asked) == 1 else 4)
    monkeypatch.setattr(RF, "diagnose_routability", probe)
    left = list(counts)
    monkeypatch.setattr(RF, "_hard_drc",
                        lambda *_a: _errors(left.pop(0) if len(left) > 1 else left[0]))
    res = refine_pcb_by_routability(pcb, circuit, max_iters=4)
    assert res.accepted is accepted and bool(res.drc_rejected) is rejected
    assert (res.reason or "").startswith(said or "") and bool(res.reason) is bool(said)
    assert res.to_dict()["drc_unchecked"] == (4 if counts == [0, None] else 0)


def test_moves_lost_to_kicad_do_not_read_as_no_better_move(monkeypatch, boxed):
    pcb, circuit = boxed
    asked = []

    def probe(*_a, **_k):
        asked.append(1)
        return _live(["SIG"] if len(asked) == 1 else [], 4, 3 if len(asked) == 1 else 4)
    monkeypatch.setattr(RF, "diagnose_routability", probe)
    monkeypatch.setattr(RF, "_hard_drc",
                        lambda _c, _p, _w, tag, *_a: [] if tag == "iter0" else None)
    res = refine_pcb_by_routability(pcb, circuit, max_iters=5000)
    assert not res.accepted and res.stopped_because == "drc_unchecked"

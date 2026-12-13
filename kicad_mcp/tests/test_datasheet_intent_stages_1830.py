"""SR-1830 — ``datasheet_intent.score_datasheet_intent`` is a driver over named ``_intent_*`` stages.

The byte gate is the SR-1667 identity recorder over the twelve test files that exercise the
module (every call from outside it: sha of arguments and of the result or error). These tests
pin the seam and test the small stages directly on synthetic pads and recipes.
"""
from __future__ import annotations

import ast
import inspect
from types import SimpleNamespace as NS

import pytest

from kicad_mcp.authoring.recipes import datasheet_intent as di
from kicad_mcp.authoring.recipes.datasheet_intent import (
    DatasheetIntentScore,
    IntentThresholds,
    _intent_conditional_check,
    _intent_keepout_check,
    _intent_opposite_side_check,
    score_datasheet_intent,
)

DRIVER = ["_intent_load", "_intent_loop_check", "_intent_proximity_setup",
          "_intent_proximity_checks", "_intent_side_check", "_intent_keepout_check",
          "_intent_opposite_side_check", "_intent_conditional_check",
          "_intent_guard_ring_check"]


def test_the_stage_list_is_the_driver():
    fn = ast.parse(inspect.getsource(score_datasheet_intent)).body[0]
    calls = sorted((c for c in ast.walk(fn) if isinstance(c, ast.Call)
                    and isinstance(c.func, ast.Name) and c.func.id.startswith("_intent_")),
                   key=lambda c: c.lineno)
    assert [c.func.id for c in calls] == DRIVER


def test_score_datasheet_intent_is_a_short_driver():
    assert len(inspect.getsource(score_datasheet_intent).splitlines()) < 400


def test_every_stage_is_within_the_statement_bar():
    for name, fn in vars(di).items():
        if name.startswith("_intent_") and inspect.isfunction(fn):
            tree = ast.parse(inspect.getsource(fn)).body[0]
            n = sum(1 for x in ast.walk(tree) if isinstance(x, ast.stmt)) - 1
            assert n <= 60, (name, n)          # PLR0915 counts a little differently; a guard


# --- synthetic fixtures --------------------------------------------------------------------

def _pad(x, y, layer="F.Cu"):
    return NS(world_at=(float(x), float(y)), layers=[layer])


def _score():
    return DatasheetIntentScore(ic_ref="U1", ic_value="X", part="p", has_copper=False)


def _net(name, *nodes):
    return NS(name=name, nodes=list(nodes))


# --- opposite side -------------------------------------------------------------------------

def test_opposite_side_counts_companions_on_the_far_layer():
    pads = {("U1", "1"): _pad(0, 0, "F.Cu"), ("C1", "1"): _pad(1, 0, "B.Cu"),
            ("C2", "1"): _pad(2, 0, "F.Cu")}
    bound = NS(ic_ref="U1", companions=[NS(ref="C1", net="BST", side="opposite"),
                                        NS(ref="C2", net="BST", side="opposite"),
                                        NS(ref="C3", net="VIN", side="")])
    score = _score()
    _intent_opposite_side_check(pads=pads, bound=bound, score=score, q={})
    (chk,) = score.checks
    assert chk.archetype == "placement_relation"
    assert (chk.measured, chk.threshold, chk.margin, chk.satisfied) == (1, 2, 0.5, False)
    assert "C1:B.Cu✓" in chk.detail and "C2:F.Cu✗" in chk.detail


def test_opposite_side_adds_nothing_without_opposite_companions():
    score = _score()
    _intent_opposite_side_check(pads={}, bound=NS(ic_ref="U1", companions=[]), score=score,
                                q={})
    assert score.checks == []


# --- keep-out ------------------------------------------------------------------------------

def test_keepout_measures_the_minimum_pad_clearance_and_splits_the_weight():
    # FB has two pads: the clearance is the NEARER one (5 mm), not the farther (50 mm)
    circuit = NS(nets=[_net("SW", ("L1", "1")), _net("FB", ("R1", "1"), ("R2", "1")),
                       _net("AGND", ("C9", "1"))])
    pads = {("L1", "1"): _pad(0, 0), ("R1", "1"): _pad(3, 4), ("R2", "1"): _pad(30, 40),
            ("C9", "1"): _pad(0.12, 0.16)}                 # 0.2 mm: inside the bad edge
    score = _score()
    th = IntentThresholds()
    _intent_keepout_check(circuit=circuit, pads=pads,
                          keepout_all=[("SW", ["FB"]), ("SW", ["AGND"])],
                          score=score, th=th, q={})
    a, b = score.checks
    assert (a.archetype, a.measured, a.weight) == ("isolation", 5.0, 0.5)
    assert (b.measured, b.weight) == (0.2, 0.5)
    # satisfied iff the clearance reaches the BAD edge of the isolation band (0.3 mm)
    assert th.isolation_bad_mm == 0.3
    assert a.satisfied is True and b.satisfied is False


def test_keepout_with_no_placed_victim_is_not_applicable():
    score = _score()
    _intent_keepout_check(circuit=NS(nets=[_net("SW", ("L1", "1"))]),
                          pads={("L1", "1"): _pad(0, 0)}, keepout_all=[("SW", ["FB"])],
                          score=score, th=IntentThresholds(), q={})
    (chk,) = score.checks
    assert chk.applicable is False and chk.measured is None and chk.satisfied is False


# --- conditional ---------------------------------------------------------------------------

def _cond_bound(min_mm):
    cond = NS(away_roles=["AGND"], from_roles=["PGND"], min_clearance_mm=min_mm,
              requirement="separate analog ground", text_source="ds p.12")
    return NS(ic_ref="U1", recipe=NS(conditional=cond),
              net_for_role={"AGND": "AGND", "PGND": "PGND"})


@pytest.mark.parametrize(("min_mm", "satisfied"), [(10.0, True), (40.0, True), (50.0, True),
                                                  (60.0, False)])
def test_conditional_is_exempt_when_far_enough_and_required_when_close(min_mm, satisfied):
    circuit = NS(nets=[_net("AGND", ("C1", "1"), ("U1", "5")), _net("PGND", ("C2", "1"))])
    pads = {("C1", "1"): _pad(0, 0), ("C2", "1"): _pad(30, 40), ("U1", "5"): _pad(29, 40)}
    score = _score()
    _intent_conditional_check(bound=_cond_bound(min_mm), circuit=circuit, pads=pads,
                              score=score)
    (chk,) = score.checks
    assert chk.measured == 50.0                    # the IC's own AGND pin is not counted
    assert chk.satisfied is satisfied
    assert ("N/A by exemption" if satisfied else "REQUIRED") in chk.detail


def test_conditional_absent_adds_nothing():
    score = _score()
    _intent_conditional_check(bound=NS(ic_ref="U1", recipe=NS(conditional=None)),
                              circuit=NS(nets=[]), pads={}, score=score)
    assert score.checks == []

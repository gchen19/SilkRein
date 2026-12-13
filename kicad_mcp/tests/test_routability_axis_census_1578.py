"""SR-1578 — a KRT probe that produced NO census must not grade as a clean board.

``grade_placement_fidelity(..., routability=True)`` folds KRT's read-only
``diagnose_routability`` into :class:`RoutabilityAxis`. That call used to branch
on ``diag["available"]`` alone. ``available`` answers "is there a KRT checkout
here", not "did the probe produce an answer" — ``diagnose_routability`` returns

    {"ok": False, "available": True, "reason": "KRT timed out after 180.0s"}

for a probe that started and then died, with **no** ``placement_bound`` key and
**no** ``failed`` key. The axis' ``.get(..., [])`` defaults then rendered that as

    {"available": True, "probe_clearance_mm": 0.2,
     "n_placement_bound": 0, "placement_bound": [], "n_failed": 0, ...}

which is byte-identical to the verdict a perfectly routable placement earns, and
strictly the *best* verdict the axis can give. Every ratchet of the
``n_placement_bound <= N`` / ``n_failed <= N`` shape passes on it — the BQ floor
in ``test_side_fidelity.py`` survived only because it also asserts a *structural*
membership (``{"SW","VBUS"} <= placement_bound``), and that is the assertion that
went red on the runner with ``placement_bound: []``.

Measured on this box while diagnosing that red (2026-09-12), the BQ golden
placement censuses fine on all three KRT cores in play, so ``0`` was never a
version property:

    KRT 0.15.11   6 placement_bound / 8 failed    0.85 s
    KRT 0.18.2    6 placement_bound / 6 failed    1.36 s
    KRT 0.22.0    2 placement_bound / 2 failed    5.43 s

``cooperative._partition_residual`` already guarded on ``ok``; the grader was the
one call site that did not.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.recipes import grader
from kicad_mcp.authoring.recipes.grader import RoutabilityAxis

# Every ``{"ok": False, "available": True}`` shape ``diagnose_routability`` can
# return — each one a probe that started and produced nothing.
NO_CENSUS = [
    pytest.param({"ok": False, "available": True, "elapsed_s": 180.0,
                  "reason": "KRT timed out after 180.0s", "stdout_tail": ""},
                 id="timeout"),
    pytest.param({"ok": False, "available": True, "elapsed_s": 0.4,
                  "reason": "KRT produced no JSON_SUMMARY (rc=1)",
                  "stdout_tail": "Traceback"},
                 id="no-json-summary"),
    pytest.param({"ok": False, "available": True,
                  "reason": "pcb not found: /nope.kicad_pcb"},
                 id="pcb-missing"),
]


@pytest.fixture
def fake_diag(monkeypatch):
    """Stub ``diagnose_routability`` where the grader imports it from."""
    def _install(payload):
        import kicad_mcp.autorouter.routability as rr
        monkeypatch.setattr(rr, "diagnose_routability",
                            lambda *a, **k: dict(payload))
    return _install


@pytest.mark.parametrize("diag", NO_CENSUS)
def test_no_census_is_unavailable_not_a_clean_board(diag, fake_diag):
    """The bug, pinned: no census ⇒ ``available=False`` carrying the reason."""
    fake_diag(diag)
    axis = grader._grade_routability_axis("/board.kicad_pcb")
    assert axis.available is False, axis.summary()
    assert axis.reason == diag["reason"], axis.summary()


@pytest.mark.parametrize("diag", NO_CENSUS)
def test_no_census_does_not_satisfy_a_placement_bound_ratchet(diag, fake_diag):
    """The *consequence*, pinned separately: a dead probe must not be able to
    walk under a ratchet. Reading ``available`` first is what makes the
    ``n_placement_bound <= N`` family safe — so assert the gate shape, not just
    the flag, or a future refactor that keeps ``available`` and re-populates the
    zeros re-opens this."""
    fake_diag(diag)
    axis = grader._grade_routability_axis("/board.kicad_pcb")
    # the exact assertion every routability ratchet makes, in order
    assert not (axis.available and axis.n_placement_bound <= 6
                and axis.n_failed <= 8 and axis.sub_rule_rescued == []), \
        f"a probe that never ran passed a routability ratchet: {axis.summary()}"


def test_a_real_census_carries_krts_own_totals(fake_diag):
    """SR-1578's other half: when the probe DID run, the axis carries KRT's run
    summary, so ``n_placement_bound == 0`` is legible as a measured zero rather
    than an absent measurement."""
    fake_diag({
        "ok": True, "available": True,
        "summary": {"nets_routed": 11, "nets_failed": 2,
                    "pads_connected": 9, "pads_total": 10,
                    "placement_bound_nets": 2, "congestion_nets": 0},
        "probe_geometry": {"clearance": 0.2, "track_width": 0.2},
        "placement_bound": ["VBUS", "SW"],
        "failed": [{"net": "VBUS", "placement_bound": True},
                   {"net": "SW", "placement_bound": True}],
        "sub_rule_rescued": [],
    })
    axis = grader._grade_routability_axis("/board.kicad_pcb")
    assert axis.available is True and axis.reason is None, axis.summary()
    assert axis.n_placement_bound == 2 and axis.placement_bound == ["VBUS", "SW"]
    assert axis.n_failed == 2
    assert (axis.nets_routed, axis.pads_connected, axis.pads_total) == (11, 9, 10)
    assert axis.summary()["nets_routed"] == 11


def test_krt_absent_still_degrades_without_a_reason_loss(fake_diag):
    """The pre-existing contract is unchanged: no KRT ⇒ unavailable + reason."""
    fake_diag({"ok": False, "available": False,
               "reason": "KiCadRoutingTools checkout not found."})
    axis = grader._grade_routability_axis("/board.kicad_pcb")
    assert axis.available is False
    assert "not found" in (axis.reason or "")


def test_summary_of_an_unavailable_axis_never_reads_as_a_score():
    """A defensive twin of the above at the dataclass level: the summary of an
    unavailable axis must carry ``available: False`` and ``None`` totals, so a
    JSON consumer (the MCP surface, a report) cannot read its zeros as a grade."""
    axis = RoutabilityAxis(available=False, probe_clearance_mm=0.2,
                           reason="KRT timed out after 180.0s")
    d = axis.summary()
    assert d["available"] is False
    assert d["nets_routed"] is None and d["pads_total"] is None
    assert d["reason"]

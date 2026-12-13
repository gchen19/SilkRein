"""SR-2723 — a pour net KRT's in-run plane finalize closed counts as ROUTED.

Owner's decision (2026-11-16): a zone net that route.py's main pass left open
and its in-run plane finalize (#562) closed — the KiCad oracle verifying it
complete — is routed in ``diagnose_routability``'s census: not a failure and
not a placement signal. KRT takes such nets out of the reconciliation's retry
list, so before this they stayed in the main pass's failure lists forever
(GND / +3V3 on the UFBGA-81 fixture, SW on the bq25622 golden).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.autorouter import routability as r
from kicad_mcp.autorouter.routability_finalize import (
    credit_finalize_closed,
    finalize_closed_nets,
)
from tests.test_diagnose_census_2572 import _fake_krt, ufbga81_board  # noqa: F401 — fixture

MAIN = {
    "routed_single": ["A", "B"], "failed_single": ["C"], "open_single": ["SW"],
    "failed_multipoint": [
        {"net_name": "GND", "failed_pads": [{"component_ref": "U1", "pad_number": "5"},
                                            {"component_ref": "C1", "pad_number": "2"}]},
        {"net_name": "+3V3", "failed_pads": [{"component_ref": "U1", "pad_number": "9"}]}],
    "multipoint_pads_connected": 7, "multipoint_pads_total": 10,
    "successful": 2, "failed": 4, "scope": "run"}
BANNER = ("Plane finalize (#562): repairing 3 zone net(s) in-run "
          "(rip authority over blockers): +3V3, GND, SW")
RECONCILE = ("Final reconciliation: retrying 1 incomplete/custody net(s) "
             "against the finished board: C")


def _oracle(**kw) -> str:
    v = {"available": True, "reason": "ok", "rounds": 1, "remaining": 0,
         "remaining_links": []}
    v.update(kw)
    return "JSON_ORACLE: " + json.dumps(v)


def _stdout(*lines: str) -> str:
    return "\n".join([f"JSON_SUMMARY: {json.dumps(MAIN)}", *lines])


def test_finalize_closed_nets_are_credited_as_routed():
    stdout = _stdout(BANNER, "  Pad repair: 3/3 reconnected", _oracle(), RECONCILE)
    s = credit_finalize_closed(r._reconciled_summary(stdout), stdout)
    assert s["finalize_closed"] == ["+3V3", "GND", "SW"]
    assert {"+3V3", "GND", "SW"} <= set(s["routed_single"])
    assert s["failed_multipoint"] == [] and s["open_single"] == []
    assert s["failed_single"] == ["C"]               # retried: its own verdict
    assert (s["successful"], s["failed"]) == (5, 1)
    assert s["multipoint_pads_connected"] == 10      # GND's 2 + +3V3's 1 pads


def test_a_net_the_oracle_left_open_stays_failed():
    stdout = _stdout(BANNER, _oracle(remaining=1,
                                     remaining_links=[["GND", [1, 2, 0], [3, 4, 0]]]),
                     RECONCILE)
    assert finalize_closed_nets(stdout, MAIN) == ["+3V3", "SW"]


def test_a_net_the_reconciliation_retried_is_not_credited_here():
    stdout = _stdout(BANNER, _oracle(),
                     "Final reconciliation: retrying 2 incomplete/custody net(s) "
                     "against the finished board: C, GND")
    assert "GND" not in finalize_closed_nets(stdout, MAIN)


@pytest.mark.parametrize("oracle", [
    None,                                            # no oracle line at all
    _oracle(available=False, reason="no_link_source", remaining=-1),
    _oracle(remaining=2, remaining_links=None),      # links remain, unnamed
    "JSON_ORACLE: {torn",
])
def test_no_oracle_verdict_credits_nothing(oracle):
    lines = [BANNER] + ([oracle] if oracle else []) + [RECONCILE]
    s = credit_finalize_closed(MAIN, _stdout(*lines))
    assert s is MAIN and "finalize_closed" not in s


def test_only_nets_the_finalize_repaired_are_credited():
    """A failed net the finalize never named (a signal net) is untouched,
    and so is everything when the finalize repaired nothing."""
    stdout = _stdout("Plane finalize (#562): repairing 1 zone net(s) in-run: GND",
                     _oracle(), RECONCILE)
    assert finalize_closed_nets(stdout, MAIN) == ["GND"]
    assert finalize_closed_nets(_stdout(_oracle(), RECONCILE), MAIN) == []


def test_an_oracle_after_the_reconciliation_marker_is_not_the_finalizes():
    stdout = _stdout(BANNER, RECONCILE, _oracle())
    assert finalize_closed_nets(stdout, MAIN) == []


def test_the_anchors_are_krts_own():
    """Pin the three lines against the resolved KRT checkout, so a reworded
    KRT fails here instead of the credit silently turning off."""
    krt = r._find_krt_dir()
    route_py = r._resolve_script(krt, "route.py")
    if route_py is None or not route_py.exists():
        pytest.skip("no KRT checkout to pin the anchors against")
    src = route_py.read_text(encoding="utf-8", errors="replace")
    if "_zone_complete9" not in src:
        pytest.skip(f"KRT at {krt} predates the finalize's hands-off set")
    assert 'print(f"\\nPlane finalize (#562): repairing "' in src
    assert "print('JSON_ORACLE: '" in src
    assert 'print(f"\\nFinal reconciliation: retrying {len(_rec_names)} "' in src
    # ...and the retry list is the one KRT filters through the hands-off set.
    assert "if n not in _zone_complete9))" in src


# --- the real run ---------------------------------------------------------------

REAL = (Path(__file__).parent / "datasets/diagnose_finalize_closed_2723"
        / "ufbga81_krt_v0.22.1_stdout.txt").read_text()


def test_ufbga81_plus3v3_closed_by_the_finalize_is_routed():
    """The UFBGA-81 fixture (``tests/datasets/bga_2549/ufbga81_stm32u073_hdi``)
    on KRT v0.22.1, stdout trimmed to the lines the readers parse. The main
    pass leaves +3V3 open on one pad; the finalize repairs it ("Pad repair:
    1/1 unconnected pad(s) reconnected"), the oracle reports 0 remaining, and
    the reconciliation does not retry it. Before SR-2723 it read as
    ``failed_multipoint``; now it is routed and the pad tally is whole."""
    before = r._reconciled_summary(REAL)
    assert [m["net_name"] for m in before["failed_multipoint"]] == ["+3V3"]
    after = credit_finalize_closed(before, REAL)
    assert after["finalize_closed"] == ["+3V3"]
    assert "+3V3" in after["routed_single"] and after["failed_multipoint"] == []
    assert after["failed_single"] == before["failed_single"]   # signals untouched
    assert (after["multipoint_pads_connected"], after["multipoint_pads_total"]) == (84, 84)
    assert (after["successful"], after["failed"]) == (before["successful"] + 1,
                                                      before["failed"] - 1)


def test_diagnose_routability_counts_it_routed(ufbga81_board, tmp_path, monkeypatch):  # noqa: F811
    """End to end through ``diagnose_routability`` (KRT faked with the real
    stdout): +3V3 is routed, named under ``finalize_closed``, absent from
    ``failed`` and so from ``placement_bound``, and the census still adds up."""
    _fake_krt(monkeypatch, tmp_path, REAL)
    out = r.diagnose_routability(ufbga81_board)
    assert out["ok"] is True and out["census"]["complete"] is True
    assert out["finalize_closed"] == ["+3V3"]
    assert "+3V3" in out["routed_nets"]
    assert "+3V3" not in {f["net"] for f in out["failed"]}
    assert "+3V3" not in out["placement_bound"]
    assert out["summary"]["nets_routed"] + out["summary"]["nets_failed"] == 32
    assert out["summary"]["pads_connected"] == out["summary"]["pads_total"] == 84

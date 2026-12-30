"""SR-2041 (item 4 of SR-1892) — ``diagnose_routability`` failures are LOCATED and
the ``placement_bound`` label is honest.

SR-1883's agents placed a board against this probe and found every late failure
read ``placement_bound: true`` with ``blockers: []`` — no pad, no blocker, no
coordinates, and a label that was a routing-order effect. Three things had gone
wrong, and each has a test here that is RED on ``main``:

1. the blocker regex wanted ``NET(3)``; KRT 0.22 prints ``NET(1 pad)`` /
   ``NET(2 track, 1 pad)``, so nothing ever matched;
2. KRT's ``JSON_SUMMARY`` ``blockers`` key (the copper a still-open net ran
   into) was dropped — and the reconciliation fold dropped it again;
3. the verdict was read off the phrase "no rippable blockers found" alone,
   which KRT also prints when the thing in the way is the probe's own track.

The hermetic tests drive the real ``diagnose_routability`` with a stubbed KRT
subprocess on the real T8 ``boxed_pad`` toy board, so the coordinates asserted
are that board's. The KRT text is KRT v0.22.1's, verbatim where marked.
"""
from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb import toys
from kicad_mcp.autorouter import routability as r
from kicad_mcp.autorouter import routability_diagnose as rd
from kicad_mcp.autorouter import routability_summary as rs
from kicad_mcp.autorouter.routability_locate import (
    parse_blocker_tokens,
    parse_static_blockers,
    parse_stuck_cells,
)
from tests.conftest import require_krt

# --- KRT v0.22.1 stdout on the T8 boxed_pad toy (verbatim blocks) ------------

_T8_MAIN = """\
Using 2 routing layers: ['F.Cu', 'B.Cu']
[4/4] Routing BOXED (id=1)
  proximity_heuristic_cost=0 zones=[none]
    GridRouter sources: [(173, 155, 0)]
    GridRouter targets: [(344, 240, 0)]
forward stuck (56 < 5000), backward=5000
  forward cell (173, 155, layer=0): ok, 0/8 neighbors blocked
No route found after 5056 iterations (both directions)
  FAILED: Could not find route (0.08s)
  Forward direction failed fastest (56 iterations, 52 blocked cells)
  No previously-routed nets blocking
  Static blockers: pads: unconnected-(U1-Pin_1-Pad1) (U1), unconnected-(U1-Pin_3-Pad3) (U1), \
unconnected-(U1-Pin_17-Pad17) (U1), W (R1)
  ROUTE FAILED - no rippable blockers found
  Hint: search exhausted after only 5056 iterations with no rippable blockers - the \
start/target pads are boxed in by static obstacles (neighboring pads + clearance), \
not by congestion.
"""
_SUMMARY_RUN = {"routed_single": ["Z", "W", "Y"], "failed_single": ["BOXED"],
                "failed_multipoint": [], "multipoint_pads_connected": 0,
                "multipoint_pads_total": 0, "successful": 3, "failed": 1, "scope": "run"}
_SUMMARY_RECONCILE = {
    "routed_single": [], "failed_single": ["BOXED"], "failed_multipoint": [],
    "multipoint_pads_connected": 0, "multipoint_pads_total": 0, "successful": 0, "failed": 1,
    "blockers": [{"net": "BOXED", "stage": "preexisting",
                  "blocked_by": [{"net": "Y", "preexisting": True},
                                 {"net": "W", "preexisting": True}]}],
    "scope": "reconciliation-subset"}
_T8_RECONCILE = """\
Final reconciliation: retrying 1 incomplete/custody net(s) against the finished board: BOXED
[1/1] Routing BOXED (id=1)
    GridRouter sources: [(173, 155, 0)]
forward stuck (56 < 5000), backward=5000
  forward cell (173, 155, layer=0): ok, 0/8 neighbors blocked
No route found after 5056 iterations (both directions)
  FAILED: Could not find route (0.05s)
  ROUTE FAILED - no rippable blockers found
  Hint: the blocking copper belongs to 2 pre-existing net(s) committed by an earlier run/step, \
which this run is not allowed to rip.
"""
_RECONCILE_NOTE = ("Note: the JSON_SUMMARY above covers only the reconciliation subset; "
                   "the run's full tally is the earlier JSON_SUMMARY plus these recoveries.\n")


def _stdout(main: str, *, reconcile: bool = True) -> str:
    out = main + "JSON_SUMMARY: " + json.dumps(_SUMMARY_RUN) + "\n"
    if reconcile:
        out += (_T8_RECONCILE + "JSON_SUMMARY: " + json.dumps(_SUMMARY_RECONCILE) + "\n"
                + _RECONCILE_NOTE)
    return out


# The order-effect shape (format verbatim from the rp2040 boards of SR-1883,
# names and cell moved onto the T8 board): the search dies at U1.2 with the
# probe's OWN W track in the stuck cell's neighbourhood, and KRT still says
# "no rippable blockers found ... boxed in by static obstacles".
_ORDER_EFFECT = """\
Using 2 routing layers: ['F.Cu', 'B.Cu']
[4/4] Routing BOXED (id=1)
    GridRouter sources: [(173, 155, 0)]
forward stuck (15 < 5000), backward=5000
  forward cell (173, 155, layer=0): ok, 6/8 neighbors blocked
    Blocking obstacles: W(2 track), unconnected-(U1-Pin_1-Pad1)(1 pad)
No route found after 5015 iterations (both directions)
  FAILED: Could not find route (0.15s)
  No previously-routed nets blocking (likely blocked by pads/stubs/zones)
  ROUTE FAILED - no rippable blockers found
  Hint: search exhausted after only 5015 iterations with no rippable blockers - the \
start/target pads are boxed in by static obstacles (neighboring pads + clearance), \
not by congestion.
"""

# Nothing named at all — the bare phrase.
_BARE = """\
[4/4] Routing BOXED (id=1)
  ROUTE FAILED - no rippable blockers found
"""

_CLEAN = ("[4/4] Routing BOXED (id=1)\n  SUCCESS: 5 segments\n"
          'JSON_SUMMARY: {"routed_single": ["Z", "W", "Y", "BOXED"], "failed_single": [], '
          '"failed_multipoint": [], "successful": 4, "failed": 0}\n')

# The track the stub "lays": W, out of R1 pad 2 — net 4 on the toy board.
_W_TRACK = '(segment (start 7.3 7.75) (end 8.0 7.2) (width 0.25) (layer "F.Cu") (net 4))'


@pytest.fixture(scope="module")
def t8(tmp_path_factory):
    return toys.build_toy("boxed_pad", tmp_path_factory.mktemp("t8_2041")).pcb


def _probe(monkeypatch, tmp_path, pcb, stdout_for, **kw) -> tuple[dict, list]:
    """Run the real ``diagnose_routability`` against a stubbed KRT that prints
    ``stdout_for(cmd)`` and writes the input board plus one W track."""
    cmds: list = []

    def _fake_run(cmd, **_kw):
        cmds.append(list(cmd))
        board = Path(cmd[2]).read_text().rstrip()
        assert board.endswith(")")
        Path(cmd[3]).write_text(board[:-1] + _W_TRACK + "\n)\n")

        class _Proc:
            returncode = 0
            # the main pass's own first line: another net under another order (#1010)
            stdout = (f"[1/4] Routing {'W' if '--ordering' in cmd else 'Z'} (id=2)\n"
                      + stdout_for(cmd))
            stderr = ""
        return _Proc()

    monkeypatch.setattr(rd.subprocess, "run", _fake_run)
    monkeypatch.setattr(r.KiCadRoutingToolsBackend, "available", lambda self: (True, "ok"))
    monkeypatch.setattr(r.KiCadRoutingToolsBackend, "__init__",
                        lambda self, *a, **k: setattr(self, "dir", tmp_path)
                        or setattr(self, "python", "python3")
                        or setattr(self, "version", "0.22.1"))
    return rd.diagnose_routability(pcb, **kw), cmds


def _assert_never_true_without_a_blocker(out: dict) -> None:
    for f in out["failed"]:
        if f["placement_bound"] is True:
            assert f["blocking_objects"], f"{f['net']}: placement_bound true, nothing named"
            assert f["blockers"], f"{f['net']}: placement_bound true, blockers []"
        if f["placement_bound"] is None:
            assert f["placement_bound_reason"], f"{f['net']}: None without a reason"
    assert out["placement_bound"] == [f["net"] for f in out["failed"]
                                      if f["placement_bound"] is True]
    assert out["undetermined"] == [f["net"] for f in out["failed"]
                                   if f["placement_bound"] is None]


# --- (0) the parsers ---------------------------------------------------------

def test_blocker_tokens_carry_the_copper_kind():
    """KRT 0.22's ``NET(1 pad)`` form — which the old digits-only pattern
    matched NONE of — the legacy bare count, and a net name with its own
    parentheses."""
    assert parse_blocker_tokens("+3V3(1 pad), XIN(1 pad)") == {
        "+3V3": {"pad": 1}, "XIN": {"pad": 1}}
    assert parse_blocker_tokens("GPIO17(2 track, 1 pad), RUN(1 pad)") == {
        "GPIO17": {"track": 2, "pad": 1}, "RUN": {"pad": 1}}
    assert parse_blocker_tokens("SYS(1), VBUS(2)") == {
        "SYS": {"copper": 1}, "VBUS": {"copper": 2}}
    assert parse_blocker_tokens("Net-(U1-PA0)(3 track)") == {"Net-(U1-PA0)": {"track": 3}}


def test_classify_block_names_the_blockers_krt_022_prints():
    """RED on main: ``blockers`` came back ``[]`` for this verbatim block."""
    block = ("forward stuck (15 < 5000), backward=5000\n"
             "  forward cell (631, 356, layer=0): ok, 6/8 neighbors blocked\n"
             "    Blocking obstacles: +3V3(1 pad), XIN(1 pad)\n"
             "  ROUTE FAILED - no rippable blockers found\n")
    assert r._classify_block(block)["blockers"] == ["+3V3", "XIN"]


def test_stuck_cells_and_static_blockers_parse():
    cells = parse_stuck_cells(_ORDER_EFFECT + _ORDER_EFFECT)     # a repeat must not double
    assert len(cells) == 1
    c = cells[0]
    assert (c.side, c.cell, c.iterations, c.neighbors_blocked) == (
        "forward", (173, 155, 0), 15, (6, 8))
    assert c.adjacent["W"] == {"track": 2}
    static = parse_static_blockers(_T8_MAIN)
    assert ("W", ["R1"]) in static["pads"]
    assert ("unconnected-(U1-Pin_1-Pad1)", ["U1"]) in static["pads"]
    line = "  Static blockers: pre-existing tracks: VBUS; BGA zone (12 cells)"
    assert parse_static_blockers(line) == {"pads": [], "tracks": ["VBUS"], "zone_cells": 12}


# --- (1) coordinates ---------------------------------------------------------

def test_a_failed_net_reports_its_pads_and_blockers_with_coordinates(monkeypatch, tmp_path, t8):
    """RED on main (``failed_pads: []``, no ``stuck_at``, no ``blocking_objects``).

    T8 is built so pin U1.2 is hemmed by pins 1 and 3, the exposed pad, and
    R1's pad 2. The probe must say exactly that, in board millimetres."""
    out, _ = _probe(monkeypatch, tmp_path, t8, lambda cmd: _stdout(_T8_MAIN))
    (f,) = out["failed"]
    assert f["net"] == "BOXED"

    assert {(p["component"], p["pad"]) for p in f["failed_pads"]} == {("U1", "2"), ("R9", "1")}
    assert all(isinstance(v, float) for p in f["failed_pads"] for v in p["pos_mm"])
    (stuck,) = f["stuck_at"]
    assert (stuck["side"], stuck["component"], stuck["pad"], stuck["layer"]) == (
        "source", "U1", "2", "F.Cu")
    assert stuck["pos_mm"] == pytest.approx([8.65, 7.75])
    u1_2 = next(p for p in f["failed_pads"] if (p["component"], p["pad"]) == ("U1", "2"))
    assert u1_2["pos_mm"] == pytest.approx(stuck["pos_mm"])

    pads = {(o["ref"], o["pad"]): o for o in f["blocking_objects"] if o["kind"] == "pad"}
    assert set(pads) == {("U1", "1"), ("U1", "3"), ("U1", "17"), ("R1", "2")}
    assert pads[("R1", "2")]["pos_mm"] == pytest.approx([7.3, 7.75])
    assert pads[("R1", "2")]["same_footprint"] is False
    assert pads[("U1", "1")]["same_footprint"] is True
    for o in f["blocking_objects"]:
        assert o["origin"] in ("footprint", "probe_laid", "pre_existing")
        if "unresolved" not in o:
            assert o["pos_mm"] is not None and o["distance_mm"] is not None, o

    # KRT's summary names W and Y as committed copper; W's track is the one
    # the stub laid — in the output, absent from the input.
    (w,) = [o for o in f["blocking_objects"] if o["kind"] == "track" and o["net"] == "W"]
    assert w["origin"] == "probe_laid" and w["evidence"] == "committed_copper"
    assert w["segment_mm"] == [[7.3, 7.75], [8.0, 7.2]]
    # Y is named too, but the stub laid no Y copper: named, not located, and
    # said so — never a made-up coordinate.
    (y,) = [o for o in f["blocking_objects"] if o["net"] == "Y"]
    assert y["pos_mm"] is None and "unresolved" in y and y["origin"] == "probe_laid"
    assert f["blockers"] == sorted({o["net"] for o in f["blocking_objects"]})

    # A candidate list does not overturn named static pads: still placement.
    assert f["placement_bound"] is True and f["blocker_kind"] == "placement"
    assert f["boxed_by"] == "other_parts"                 # R1 — the placer's to move
    assert "check_stability" in f["placement_bound_reason"]
    _assert_never_true_without_a_blocker(out)


# --- (2) never true with nothing named ---------------------------------------

def test_placement_bound_is_not_true_when_nothing_is_named(monkeypatch, tmp_path, t8):
    """RED on main: ``placement_bound: true``, ``blockers: []``."""
    bare = (_BARE + "JSON_SUMMARY: " + json.dumps(_SUMMARY_RUN) + "\n")
    out, _ = _probe(monkeypatch, tmp_path, t8, lambda cmd: bare)
    (f,) = out["failed"]
    assert f["blocking_objects"] == [] and f["blockers"] == []
    assert f["placement_bound"] is None
    assert "named no blocking object" in f["placement_bound_reason"]
    assert f["krt_verdict"] == "boxed_in_static"          # KRT's word is kept
    assert out["placement_bound"] == [] and out["undetermined"] == ["BOXED"]
    assert out["summary"]["placement_bound_nets"] == 0
    # ...and the single-ended net's pads are still located, off the board.
    assert {(p["component"], p["pad"]) for p in f["failed_pads"]} == {("U1", "2"), ("R9", "1")}
    _assert_never_true_without_a_blocker(out)


def test_a_pad_hemmed_by_the_probes_own_track_is_not_placement_bound(monkeypatch, tmp_path, t8):
    """RED on main: ``placement_bound: true``, ``blockers: []`` — the cause.

    KRT says "no rippable blockers ... boxed in by static obstacles" and, in
    the same block, that W's TRACK is next to the stuck cell. The input board
    has no tracks; the probe laid that one."""
    out, _ = _probe(monkeypatch, tmp_path, t8,
                    lambda cmd: _stdout(_ORDER_EFFECT, reconcile=False))
    (f,) = out["failed"]
    assert f["krt_verdict"] == "boxed_in_static"
    assert f["placement_bound"] is False and f["blocker_kind"] == "congestion"
    assert "this probe laid itself (W)" in f["placement_bound_reason"]
    (trk,) = [o for o in f["blocking_objects"] if o["kind"] == "track"]
    assert (trk["net"], trk["origin"], trk["evidence"]) == (
        "W", "probe_laid", "adjacent_to_stuck_cell")
    assert trk["layer"] == "F.Cu" and trk["distance_mm"] < 1.5
    pads = {(o["ref"], o["pad"]) for o in f["blocking_objects"] if o["kind"] == "pad"}
    assert pads == {("U1", "1")}
    assert f["boxed_by"] == "probe_tracks"
    assert out["placement_bound"] == [] and out["summary"]["congestion_nets"] == 1
    _assert_never_true_without_a_blocker(out)


def test_the_verdict_weighs_what_was_named():
    """Evidence strength. Own-footprint pins are a named static blocker (the
    bq25622 U1.18 class — boxed under every net order), but ``boxed_by`` says
    it is not the placer's; a neighbour pin's own escape stub, and KRT's
    candidate list, never make a failure an order effect on their own."""
    own = {"kind": "pad", "net": "XIN", "origin": "footprint", "same_footprint": True,
           "evidence": "adjacent_to_stuck_cell"}
    other = dict(own, net="W", same_footprint=False)
    stub = {"kind": "track", "net": "XIN", "origin": "probe_laid",
            "evidence": "adjacent_to_stuck_cell", "beside_its_own_pad": True}
    lone = {"kind": "track", "net": "GPIO6", "origin": "probe_laid",
            "evidence": "adjacent_to_stuck_cell"}
    cand = {"kind": "track", "net": "GPIO17", "origin": "probe_laid",
            "evidence": "committed_copper"}
    v = rs._verdict
    assert v("placement", [own])[:3] == ("placement", True, "own_footprint_pins")
    kind, bound, by, why = v("placement", [own, stub, cand])
    assert (kind, bound, by) == ("placement", True, "own_footprint_pins")
    assert "pin-pitch" in why and "check_stability" in why
    assert v("placement", [own, other])[:3] == ("placement", True, "other_parts")
    assert v("placement", [own, lone])[:3] == ("congestion", False, "probe_tracks")
    assert v("placement", [cand])[:3] == ("congestion", False, "probe_tracks")
    assert v("placement", [])[:3] == ("unknown", None, None)
    assert v("unknown", [own])[:3] == ("unknown", None, None)
    assert v("congestion", [own]) == ("congestion", False, "probe_tracks", None)


def test_the_last_net_block_stops_at_the_run_level_sections():
    """RED on main: the last net of a pass swallowed every other net's
    terminal-escalation diagnostics (17 stuck cells on one rp2040 net)."""
    stdout = ("[1/2] Routing A (id=1)\n  SUCCESS\n"
              "[2/2] Routing B (id=2)\n  forward cell (1, 2, layer=0): ok, 6/8 neighbors blocked\n"
              "Sync pcb_data: 3 -> 0\n"
              "Terminal geometry escalation (better than shipping opens): 1 candidate net(s)\n"
              "  terminal escalation: A at track 0.2 via 0.6/0.3 (rung 1/2)\n"
              "  forward cell (9, 9, layer=0): ok, 8/8 neighbors blocked\n"
              "  ROUTE FAILED - no rippable blockers found\n")
    block = r._split_net_blocks(stdout)["B"]
    assert [c.cell for c in parse_stuck_cells(block)] == [(1, 2, 0)]
    assert "no rippable blockers" not in block


def test_the_reconciliation_fold_keeps_the_blockers_key():
    """RED on main: ``_apply_reconcile_subset`` returned no ``blockers`` — the
    only place the reconciliation pass names what a still-open net ran into."""
    merged = r._reconciled_summary(_stdout(_T8_MAIN))
    assert merged["routed_single"] == ["Z", "W", "Y"]
    assert merged["blockers"] == _SUMMARY_RECONCILE["blockers"]


# --- (3) stability -----------------------------------------------------------

def test_check_stability_marks_an_order_dependent_failure(monkeypatch, tmp_path, t8):
    """A net that fails under KRT's default order and routes under the
    alternate one is ``stable: False`` — an order effect."""
    def _by_order(cmd):
        order = cmd[cmd.index("--ordering") + 1] if "--ordering" in cmd else None
        return _CLEAN if order == "inside_out" else _stdout(_ORDER_EFFECT, reconcile=False)

    out, cmds = _probe(monkeypatch, tmp_path, t8, _by_order, check_stability=True)
    assert len(cmds) == 2
    assert sorted("--ordering" in c for c in cmds) == [False, True]
    assert out["failed"][0]["stable"] is False
    st = out["stability"]
    assert st["checked"] is True and st["orderings"] == ["mps", "inside_out"]
    assert st["failed_both"] == []
    assert st["failed_only_under"] == {"mps": ["BOXED"], "inside_out": []}
    assert st["nets_failed"] == [1, 0] and len(st["elapsed_s"]) == 2


def test_stability_is_off_by_default_and_true_when_both_orders_fail(monkeypatch, tmp_path, t8):
    out, cmds = _probe(monkeypatch, tmp_path, t8, lambda cmd: _stdout(_T8_MAIN))
    assert len(cmds) == 1 and "stability" not in out
    assert out["failed"][0]["stable"] is None

    out, cmds = _probe(monkeypatch, tmp_path, t8, lambda cmd: _stdout(_T8_MAIN),
                       check_stability=True)
    assert len(cmds) == 2 and out["failed"][0]["stable"] is True
    assert out["stability"]["failed_both"] == ["BOXED"]


def test_a_dead_stability_probe_marks_nothing(monkeypatch, tmp_path, t8):
    """An alternate run with no verdict is not evidence a failure is real."""
    def _by_order(cmd):
        return "crashed\n" if "--ordering" in cmd else _stdout(_T8_MAIN)

    out, _ = _probe(monkeypatch, tmp_path, t8, _by_order, check_stability=True)
    assert out["ok"] and out["failed"][0]["stable"] is None
    assert out["stability"]["checked"] is False and out["stability"]["reason"]


# --- (4) the MCP wrapper -----------------------------------------------------

def test_the_mcp_tool_exposes_and_documents_the_located_fields(monkeypatch):
    from kicad_mcp.tools import routing as tools_routing

    fn = tools_routing.diagnose_routability
    fn = getattr(fn, "fn", fn)
    assert inspect.signature(fn).parameters["check_stability"].default is False
    doc = fn.__doc__
    for word in ("blocking_objects", "stuck_at", "placement_bound_reason", "probe_laid", "boxed_by",
                 "undetermined", "check_stability", "stable"):
        assert word in doc, word

    seen = {}
    monkeypatch.setattr(tools_routing, "_diagnose_routability",
                        lambda pcb, **kw: seen.update(kw) or {"ok": True, "available": True})
    fn("b.kicad_pcb", check_stability=True)
    assert seen["check_stability"] is True


# --- real KRT ----------------------------------------------------------------

@pytest.mark.krt
def test_real_krt_locates_the_boxed_pad_and_it_is_stable(t8):
    """End to end on the pinned KRT: the T8 pin is boxed by named PADS, at
    coordinates, under both net orders — and nothing is ``true`` with ``[]``."""
    require_krt()
    out = rd.diagnose_routability(t8, check_stability=True,
                                  **toys.TOYS["boxed_pad"].diag_kw)
    assert out["ok"], out
    _assert_never_true_without_a_blocker(out)
    (f,) = out["failed"]
    assert f["net"] == "BOXED" and f["placement_bound"] is True and f["stable"] is True
    assert f["boxed_by"] == "other_parts"
    assert f["stuck_at"][0]["component"] == "U1" and f["stuck_at"][0]["pad"] == "2"
    pads = {(o["ref"], o["pad"]): o for o in f["blocking_objects"] if o["kind"] == "pad"}
    assert {("U1", "1"), ("U1", "3"), ("R1", "2")} <= set(pads)
    assert pads[("R1", "2")]["pos_mm"] == pytest.approx([7.3, 7.75])
    assert out["stability"]["failed_both"] == ["BOXED"]

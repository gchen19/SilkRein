"""KRT prints MORE THAN ONE summary per run — read the right one (SR-1109).

Two independent KRT shapes put several ``JSON_SUMMARY`` lines into one stdout,
and a reader that just takes the last line gets each of them wrong in a
different direction:

* ``route.py`` (KRT >= 0.17) finishes a run that still has incomplete nets with
  an end-of-run **reconciliation** pass (its SR-348) that self-invokes and prints
  its own ``JSON_SUMMARY``, scoped to the retried nets only. KRT flags this in
  the log itself ("the run's full tally is the earlier JSON_SUMMARY plus these
  recoveries"). Taking the last line reports the subset as the whole run —
  SR-1074's "3 routed nets read as 0", and until SR-1109 that is what ``route_pcb``
  put in ``stats['routed_single']``.
* ``route_planes.py`` / ``route_disconnected_planes.py`` call ``batch_route``
  **in-process**, so a whole route summary (reconciliation and all) lands in
  their stdout *before* the differently-shaped summary they print at the end.
  There the last line is the authoritative one, and a merge that starts from
  the FIRST summary would report the nested sub-run's tally as the plane
  step's.

The log fixtures below are synthesised from KRT 0.18.2's own emit code — the
``JSON_SUMMARY`` dicts in ``route.py`` / ``route_planes.py`` /
``route_disconnected_planes.py`` / ``stitch_planes.py``, and the marker and
note lines ``route.py`` prints around the reconciliation sub-run. No captured
run was available (the reconciliation only fires on a board KRT fails to
finish), so :func:`test_fixture_markers_match_the_installed_krt_source` pins
the two marker strings against the resolved KRT checkout: if KRT rewords them,
that test fails rather than this file quietly testing a fossil.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp.autorouter import routability as r
from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend

#: SR-1615 — these fake checkouts run under the test interpreter; see the fixture.
pytestmark = pytest.mark.usefixtures("fake_krt_interpreter_deps_ok")

# --- fixtures ---------------------------------------------------------------

# route.py prints this immediately before re-invoking itself on the nets the
# authoritative end-of-run connectivity sweep found incomplete...
_RECONCILE_MARKER = ("\nFinal reconciliation: retrying 2 incomplete net(s) "
                     "against the finished board: /SCL, BAT")
# ...and this immediately after that sub-run returns.
_RECONCILE_NOTE = ("Note: the JSON_SUMMARY above covers only the "
                   "reconciliation subset; the run's full tally is the "
                   "earlier JSON_SUMMARY plus these recoveries.")

# The full-run summary: 5 nets routed, 2 left open (one of them multipoint).
_RUN_SUMMARY = {
    "routed_single": ["VPULL", "BTST", "PMID", "SYS", "GND"],
    "failed_single": ["/SCL"],
    "failed_multipoint": [
        {"net_name": "BAT",
         "failed_pads": [{"component_ref": "U1", "pad_number": "17",
                          "x": 147.3725, "y": 104.5875}]}],
    "multipoint_nets": 4, "multipoint_pads_connected": 14,
    "multipoint_pads_total": 18, "successful": 5, "failed": 2,
    "total_time": 12.4, "total_vias": 9, "min_clearance_used": 0.2,
    "rescue": {"attempted": 1, "recovered": ["GND"], "improved": [],
               "unchanged": [], "pads_reconnected": 2, "time": 0.47},
}
# The reconciliation sub-run's summary — same shape, but its universe is the
# two retried nets. It recovers /SCL and still can't finish BAT.
_SUBSET_SUMMARY = {
    "routed_single": ["/SCL"],
    "failed_single": [],
    "failed_multipoint": [
        {"net_name": "BAT",
         "failed_pads": [{"component_ref": "U1", "pad_number": "17",
                          "x": 147.3725, "y": 104.5875}]}],
    "multipoint_nets": 1, "multipoint_pads_connected": 5,
    "multipoint_pads_total": 6, "successful": 1, "failed": 1,
    "total_time": 0.9, "total_vias": 2,
    "rescue": {"attempted": 1, "recovered": ["/SCL"], "improved": [],
               "unchanged": [], "pads_reconnected": 1, "time": 0.31},
}


def _summary_line(d: dict, prefix: str = "JSON_SUMMARY:") -> str:
    return f"{prefix} {json.dumps(d)}"


_ROUTE_STDOUT = "\n".join([
    "[2/11 (0 failed)] Routing VPULL (id=9)",
    "  SUCCESS: 5 segments, 1 vias, 39 iterations, length=6.20mm (0.00s)",
    "[9/11 (1 failed)] Routing /SCL (id=4)",
    "    Blocking obstacles: SYS(1)",
    "  Re-route FAILED - 1 previously-routed nets blocking: SYS",
    _summary_line(_RUN_SUMMARY),
    _RECONCILE_MARKER,
    ("  Reconciliation rip authority (#103): --rip-existing-nets over "
     "hinted blockers SYS"),
    "[1/2 (0 failed)] Routing /SCL (id=4)",
    "  SUCCESS: 7 segments, 2 vias, 118 iterations, length=9.10mm (0.31s)",
    _summary_line(_SUBSET_SUMMARY),
    _RECONCILE_NOTE,
    "",
])

# route_planes.py's own end-of-run summary (its `_summary` dict) preceded by
# the in-process batch_route run it drives to reconnect plane taps — including
# that sub-run's own reconciliation pair.
_PLANES_SUMMARY = {"min_clearance_used": 0.15,
                   "intentional_edge_band_nets": ["GND"]}
_PLANES_STDOUT = "\n".join([
    "Creating plane zone for GND on In1.Cu",
    "Reconnecting 2 ripped net(s) with a route.py pass",
    _summary_line(_RUN_SUMMARY),
    _RECONCILE_MARKER,
    _summary_line(_SUBSET_SUMMARY),
    _RECONCILE_NOTE,
    "Plane cleanup: closed 1 stub gap(s), trimmed 0 dead-end segment(s)",
    _summary_line(_PLANES_SUMMARY),
    "",
])

# route_disconnected_planes.py, same nesting.
_REPAIR_SUMMARY = {"total_routes": 3, "total_regions": 2,
                   "min_clearance_used": 0.15,
                   "ripped_reconnect": {"ripped": 2, "reconnected": 2}}
_REPAIR_STDOUT = "\n".join([
    "Repairing split pour GND on In1.Cu",
    _summary_line(_RUN_SUMMARY),
    _summary_line(_REPAIR_SUMMARY),
    "",
])

# stitch_planes.py prints STITCH_SUMMARY, never JSON_SUMMARY.
_STITCH_SUMMARY = {"pours": 2, "plane_nets": ["GND", "VCC"], "vias": 5,
                   "traces": 4, "pads_needing_vias": 6, "escaped_pads": 1,
                   "escape_vias": 1, "total_time": 1.2}
_STITCH_STDOUT = "\n".join([
    _summary_line(_RUN_SUMMARY),          # a nested route pass, ignorable here
    _summary_line(_STITCH_SUMMARY, prefix="STITCH_SUMMARY:"),
    "",
])

# route_diff.py runs no reconciliation and prints exactly one summary.
_DIFF_SUMMARY = {"routed_diff_pairs": ["USB_D"], "failed_diff_pairs": [],
                 "single_ended_diff_pairs": [], "polarity_swapped_pairs": [],
                 "target_swaps": [], "single_ended_followup_nets": ["USB_ID"],
                 "total_vias": 4}
_DIFF_STDOUT = f"Routing pair USB_D\n{_summary_line(_DIFF_SUMMARY)}\n"


# --- harness (mirrors tests/test_route_planes.py) ----------------------------

def _fake_krt(tmp_path: Path) -> Path:
    d = tmp_path / "krt"
    (d / "rust_router").mkdir(parents=True)
    (d / "rust_router/grid_router.so").write_text("")
    (d / "route.py").write_text("# stub\n")
    (d / "route_diff.py").write_text("# stub\n")
    (d / "route_planes.py").write_text('# stub print("JSON_SUMMARY: ...")\n')
    (d / "route_disconnected_planes.py").write_text("# stub\n")
    (d / "stitch_planes.py").write_text("# stub\n")
    return d


def _backend(tmp_path: Path) -> KiCadRoutingToolsBackend:
    return KiCadRoutingToolsBackend(krt_dir=_fake_krt(tmp_path),
                                    python=sys.executable)


def _patch_run(monkeypatch, stdout: str, out: Path):
    def fake_run(cmd, **kw):
        out.write_text("(kicad_pcb)")
        return SimpleNamespace(returncode=0, stdout=stdout, stderr="")
    monkeypatch.setattr(r.subprocess, "run", fake_run)


def _src(tmp_path: Path) -> Path:
    src = tmp_path / "in.kicad_pcb"
    src.write_text("(kicad_pcb)")
    return src


# --- the reader itself -------------------------------------------------------

def test_the_naive_reader_reports_the_subset_as_the_run():
    """Pins the defect the rest of this file gates against."""
    naive = r._parse_json_summary(_ROUTE_STDOUT)
    assert naive["routed_single"] == ["/SCL"]      # 5 routed nets read as 1
    assert naive["successful"] == 1                # ...and 5 successes as 1


def test_reconciled_reader_reports_the_run_plus_its_recoveries():
    s = r._reconciled_summary(_ROUTE_STDOUT)
    # The run's five, plus the net the reconciliation pass recovered.
    assert s["routed_single"] == ["VPULL", "BTST", "PMID", "SYS", "GND", "/SCL"]
    assert s["failed_single"] == []                       # /SCL moved over
    assert [m["net_name"] for m in s["failed_multipoint"]] == ["BAT"]
    # Pad coords survive the merge — diagnose_routability reports them.
    assert s["failed_multipoint"][0]["failed_pads"][0]["pad_number"] == "17"
    # The full-run pad counters are NOT replaced by the subset's.
    assert s["multipoint_pads_total"] == 18
    assert s["multipoint_pads_connected"] == 14


def test_reconciled_reader_moves_the_integer_counters():   # SR-1109 nit 2
    """``successful``/``failed`` have to track the lists they summarise.

    route.py does exactly this arithmetic internally after the sub-run
    (``successful += _rok; failed = max(0, failed - _rok)``) but never
    reprints the summary, so the reader is the only place it can happen."""
    s = r._reconciled_summary(_ROUTE_STDOUT)
    assert s["successful"] == 6            # 5 + the 1 the retry recovered
    assert s["failed"] == 1                # 2 - 1, the still-open BAT


def test_reconciled_reader_merges_the_rescue_block():  # SR-1109 nit 1
    """A sub-run's rescue must not erase the main pass's.

    ``_sub_rule_rescued`` folds rescued nets back into the failure set
    (sub-rule copper is not a route), so dropping the earlier block launders
    a failure into a pass."""
    s = r._reconciled_summary(_ROUTE_STDOUT)
    assert s["rescue"]["recovered"] == ["GND", "/SCL"]
    assert s["rescue"]["attempted"] == 2           # 1 + 1
    assert s["rescue"]["pads_reconnected"] == 3    # 2 + 1
    assert r._sub_rule_rescued(s) == ["GND", "/SCL"]


def test_reconciled_reader_keeps_an_unrecovered_net_failed():
    """The retry that recovers nothing must not empty the failure list."""
    stdout = _ROUTE_STDOUT.replace(
        _summary_line(_SUBSET_SUMMARY),
        _summary_line({**_SUBSET_SUMMARY, "routed_single": [],
                       "failed_single": ["/SCL"], "successful": 0,
                       "failed": 2, "rescue": None}))
    s = r._reconciled_summary(stdout)
    assert s["routed_single"] == ["VPULL", "BTST", "PMID", "SYS", "GND"]
    assert s["failed_single"] == ["/SCL"]
    assert s["successful"] == 5 and s["failed"] == 2


def test_a_nested_route_summary_never_replaces_the_scripts_own():
    """The plane scripts' LAST summary is the authoritative one.

    They call ``batch_route`` in-process, so a full route summary (its own
    reconciliation included) precedes theirs. A merge anchored on the first
    summary would report the sub-run's tally as the plane step's."""
    assert r._reconciled_summary(_PLANES_STDOUT) == _PLANES_SUMMARY
    assert r._reconciled_summary(_REPAIR_STDOUT) == _REPAIR_SUMMARY


def test_single_summary_runs_are_unchanged():
    for stdout in (_DIFF_STDOUT, f"{_summary_line(_RUN_SUMMARY)}\n"):
        assert r._reconciled_summary(stdout) == r._parse_json_summary(stdout)
    assert r._reconciled_summary("no summary here\n") is None


def test_prefix_selects_the_stitch_summary():
    s = r._reconciled_summary(_STITCH_STDOUT, prefix="STITCH_SUMMARY:")
    assert s == _STITCH_SUMMARY


def test_a_malformed_summary_line_does_not_sink_the_read():
    stdout = _ROUTE_STDOUT + "JSON_SUMMARY: {not json\n"
    assert r._reconciled_summary(stdout)["routed_single"][-1] == "/SCL"


# --- the call sites ----------------------------------------------------------

def test_route_pcb_stats_are_the_run_not_the_subset(tmp_path, monkeypatch):
    out = tmp_path / "out.kicad_pcb"
    _patch_run(monkeypatch, _ROUTE_STDOUT, out)
    res = _backend(tmp_path).route_pcb(_src(tmp_path), out)
    assert res.ok
    assert res.stats["routed_single"] == [
        "VPULL", "BTST", "PMID", "SYS", "GND", "/SCL"]
    assert res.stats["failed_single"] == []
    assert res.stats["summary"]["successful"] == 6


def test_route_diff_pairs_stats_survive_the_reader_swap(tmp_path, monkeypatch):
    out = tmp_path / "out.kicad_pcb"
    _patch_run(monkeypatch, _DIFF_STDOUT, out)
    res = _backend(tmp_path).route_diff_pairs(_src(tmp_path), out)
    assert res.stats["routed_diff_pairs"] == ["USB_D"]
    assert res.stats["single_ended_followup_nets"] == ["USB_ID"]
    assert res.stats["total_vias"] == 4


def test_route_planes_stats_come_from_the_plane_summary(tmp_path, monkeypatch):
    out = tmp_path / "out.kicad_pcb"
    _patch_run(monkeypatch, _PLANES_STDOUT, out)
    res = _backend(tmp_path).route_planes(_src(tmp_path), out, nets=["GND"],
                                          plane_layers=["In1.Cu"])
    assert res.ok                                   # the summary sniff still sees one
    assert res.stats["min_clearance_used"] == 0.15  # NOT the sub-run's 0.2
    assert res.stats["intentional_edge_band_nets"] == ["GND"]
    assert "routed_single" not in res.stats["summary"]


def test_repair_planes_stats_come_from_the_repair_summary(tmp_path, monkeypatch):
    out = tmp_path / "out.kicad_pcb"
    _patch_run(monkeypatch, _REPAIR_STDOUT, out)
    res = _backend(tmp_path).repair_planes(_src(tmp_path), out)
    assert res.stats["total_routes"] == 3
    assert res.stats["total_regions"] == 2
    assert res.stats["min_clearance_used"] == 0.15


def test_stitch_planes_stats_ignore_a_nested_route_summary(tmp_path, monkeypatch):
    out = tmp_path / "out.kicad_pcb"
    _patch_run(monkeypatch, _STITCH_STDOUT, out)
    res = _backend(tmp_path).stitch_planes(_src(tmp_path), out)
    assert res.stats["vias"] == 5 and res.stats["pours"] == 2
    assert res.stats["plane_nets"] == ["GND", "VCC"]


# --- the fixture is only worth what it still matches -------------------------

def test_fixture_markers_match_the_installed_krt_source():
    """The two reconciliation marker strings must still be KRT's own.

    Skips on a checkout that predates the reconciliation pass (KRT < 0.17) —
    there is nothing to match there — and on no checkout at all."""
    krt = r._find_krt_dir()
    # SR-1567 item 3: layout-aware — at the pinned 0.22.0 route.py is under
    # py_router/, and the flat lookup skipped as "no KRT checkout".
    route_py = r._resolve_script(krt, "route.py")
    if route_py is None or not route_py.exists():
        pytest.skip("no KRT checkout to pin the fixture against")
    src = route_py.read_text(encoding="utf-8", errors="replace")
    if "Final reconciliation" not in src:
        pytest.skip(f"KRT at {krt} predates the reconciliation pass (SR-348)")
    # 0.18.2: "retrying N incomplete net(s) against the finished board";
    # 0.22.0: "retrying N incomplete/custody net(s) against …" (SR-1567 item 3 —
    # this assertion had never run at the pin; the reader's regexes, which key
    # only on "Final reconciliation:" and the note, match both).
    assert "retrying {len(_rec_names)} incomplete" in src or \
           "net(s) against the finished board" in src
    assert 'print(f"\\nFinal reconciliation: retrying' in src
    assert "covers only the " in src and "reconciliation subset" in src
    # And the shape the reader keys on: the marker precedes the sub-run, the
    # note follows its summary.
    assert src.index("Final reconciliation") < src.index("covers only the ")

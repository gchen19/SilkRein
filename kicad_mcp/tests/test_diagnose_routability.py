"""Tests for the KRT routability *diagnostic* backend
(``kicad_mcp/autorouter/routability.py``).

Two layers:

* **Parser tests** (hermetic, always run): feed a captured slice of real KRT
  ``--verbose`` stdout through the parser and pin the structured output —
  routed/failed nets, per-net blockers, and the placement-vs-congestion
  classification. This is the durable guard; KRT's text format is the thing
  most likely to drift across its (daily) releases.
* **Integration test** (``test_diagnose_routability_live``): runs the real
  probe on a built board. Skips where KRT is absent — and FAILS, rather than
  skipping, under ``KICAD_MCP_KRT_REQUIRED=1`` (SR-1112), exactly like
  the IPC/Freerouting suites skip when their externals are absent.

Not to be confused with ``test_board_routability.py`` — that pins the Phase 15
route-free placement *proxy* (``authoring/pcb/routability.py``), a different
subsystem.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp.autorouter import routability as r
from kicad_mcp.autorouter.routability import diagnose_routability
from tests.conftest import require_krt

# A committed, placed, UNROUTED board with real pad-net assignments — KRT has
# genuine work to do on it. (Phase 15 placement example.)
_FIXTURE_PCB = (Path(__file__).resolve().parents[1]
                / "examples/phase15_placement/buck_global.kicad_pcb")


# A faithful slice of real KRT v0.15.11 `--verbose` stdout on the BQ25622
# board: one routed net, one placement-bound failure (BAT — "no rippable
# blockers found" + static pads), and the trailing JSON_SUMMARY (which also
# carries the multipoint PMID failure with pad coords). Kept verbatim so the
# parser test breaks loudly if KRT's format changes.
_KRT_STDOUT = """\
[2/11 (0 failed)] Routing VPULL (id=9)
  SUCCESS: 5 segments, 1 vias, 39 iterations, length=6.20mm (stubs=0.00mm) (0.00s)

[4/11 (1 failed)] Routing BAT (id=7)
----------------------------------------
    GridRouter sources: [(1478, 1065, 0)]
  forward cell (1478, 1065, layer=0): ok, 8/8 neighbors blocked
    Blocking obstacles: SYS(1)
  FAILED: Could not find route (0.01s)
  No previously-routed nets blocking
  Static blockers: pads:  (U1)
  ROUTE FAILED - no rippable blockers found
  Hint: search exhausted after only 5001 iterations with no rippable blockers - the start/target pads are boxed in by static obstacles (neighboring pads + clearance), not by congestion. For fine-pitch parts try a finer grid.

[7/11 (3 failed)] Routing VBUS (id=3)
    Blocking obstacles: SW(2)
  Re-route FAILED - 1 previously-routed nets blocking: SW
JSON_SUMMARY: {"routed_single": ["VPULL", "BTST", "PMID", "SYS", "GND"], \
"failed_single": ["BAT", "VBUS"], \
"failed_multipoint": [{"net_name": "PMID", "failed_pads": \
[{"component_ref": "U1", "pad_number": "17", "x": 147.3725, "y": 104.5875}]}], \
"multipoint_nets": 4, "multipoint_pads_connected": 14, \
"multipoint_pads_total": 18, "successful": 2, "failed": 9, "total_time": 0.13}
"""


def test_parse_json_summary():
    s = r._parse_json_summary(_KRT_STDOUT)
    assert s is not None
    assert s["routed_single"] == ["VPULL", "BTST", "PMID", "SYS", "GND"]
    assert s["failed_single"] == ["BAT", "VBUS"]
    assert s["multipoint_pads_connected"] == 14


def test_parse_json_summary_absent():
    assert r._parse_json_summary("no summary here\n") is None


def test_split_net_blocks_groups_by_net():
    blocks = r._split_net_blocks(_KRT_STDOUT)
    assert set(blocks) == {"VPULL", "BAT", "VBUS"}
    assert "no rippable blockers found" in blocks["BAT"]


def test_classify_placement_bound():
    block = r._split_net_blocks(_KRT_STDOUT)["BAT"]
    cls = r._classify_block(block)
    assert cls["kind"] == "placement"
    assert cls["blockers"] == ["SYS"]
    assert cls["hint"] and "boxed in" in cls["hint"]


def test_classify_congestion():
    block = r._split_net_blocks(_KRT_STDOUT)["VBUS"]
    cls = r._classify_block(block)
    assert cls["kind"] == "congestion"      # "previously-routed nets blocking"
    assert cls["blockers"] == ["SW"]


def test_classify_no_false_congestion_from_negation():
    # "No previously-routed nets blocking" must NOT read as congestion.
    block = r._split_net_blocks(_KRT_STDOUT)["BAT"]
    assert "No previously-routed nets blocking" in block
    assert r._classify_block(block)["kind"] == "placement"


def test_merge_failures_combines_json_and_text():
    summary = r._parse_json_summary(_KRT_STDOUT)
    blocks = r._split_net_blocks(_KRT_STDOUT)
    failed = {f.net: f for f in r._merge_failures(summary, blocks)}

    assert set(failed) == {"BAT", "VBUS", "PMID"}

    bat = failed["BAT"]
    assert bat.placement_bound is True
    assert bat.multipoint is False
    assert bat.blockers == ["SYS"]

    # PMID came only from the multipoint JSON — pad coords must survive, and
    # with no text block it classifies as unknown (not crash).
    pmid = failed["PMID"]
    assert pmid.multipoint is True
    assert pmid.failed_pads == [
        {"component": "U1", "pad": "17", "pos_mm": [147.3725, 104.5875]}]
    # SR-2041: "cannot say" is None, not False — nothing was named for PMID.
    assert pmid.placement_bound is None
    assert pmid.blocker_kind == "unknown" and pmid.placement_bound_reason


# --- KRT >= 0.16/0.17 post-pass drift (SR-1074, hermetic) ---------------------

# A faithful slice of real KRT v0.18.2 `--verbose` stdout on the T8
# ``boxed_pad`` toy. Two things changed under us since the v0.15.11 capture
# above, and both turned a genuine placement_bound verdict into "all routed":
#
#   1. the per-net fine-parameter RESCUE (KRT #331/#371) re-routes the failed
#      net at 0.127 mm track / 0.25 mm vias — sub-rule copper that carries 17
#      DRC errors when graded against this board's own .kicad_pro — and the
#      JSON_SUMMARY then lists it under ``routed_single``;
#   2. the FINAL RECONCILIATION pass prints a SECOND JSON_SUMMARY scoped to
#      just the retried nets. KRT says so on the following line; a reader that
#      takes the last summary reads the subset as the whole run.
_KRT_0182_RESCUE_STDOUT = """\
[1/4 (0 failed)] Routing BOXED (id=1)
  forward cell (173, 155, layer=0): ok, 0/8 neighbors blocked
  FAILED: Could not find route (0.08s)
  No previously-routed nets blocking
  Static blockers: pads:  (U1), W (R1)
  ROUTE FAILED - no rippable blockers found
  Hint: search exhausted after only 5053 iterations with no rippable blockers \
- the start/target pads are boxed in by static obstacles (neighboring pads + \
clearance), not by congestion.

Per-net fine-parameter rescue (#331/#371): 1 candidate net(s)
  Rescuing BOXED (failed, 2 disconnected parts)
    rescued a gap: grid 0.025, clearance 0.2, track 0.127 (12 segs, 2 vias)
    fully reconnected (2 -> 1 parts, 0.5s)
JSON_SUMMARY: {"routed_single": ["Z", "W", "Y", "BOXED"], "failed_single": [], \
"failed_multipoint": [], "multipoint_pads_connected": 0, \
"multipoint_pads_total": 0, "successful": 4, "failed": 0, "total_vias": 2, \
"rescue": {"attempted": 1, "recovered": ["BOXED"], "improved": [], \
"unchanged": [], "pads_reconnected": 0, "time": 0.47}}
"""

_KRT_0182_RECONCILE_STDOUT = """\
[1/4 (0 failed)] Routing BOXED (id=1)
  ROUTE FAILED - no rippable blockers found
JSON_SUMMARY: {"routed_single": ["Z", "W", "Y"], "failed_single": ["BOXED"], \
"failed_multipoint": [], "multipoint_pads_connected": 0, \
"multipoint_pads_total": 0, "successful": 3, "failed": 1}

Final reconciliation: retrying 1 incomplete net(s) against the finished board: BOXED
JSON_SUMMARY: {"routed_single": [], "failed_single": ["BOXED"], \
"failed_multipoint": [], "multipoint_pads_connected": 0, \
"multipoint_pads_total": 0, "successful": 0, "failed": 1}
Note: the JSON_SUMMARY above covers only the reconciliation subset; the run's \
full tally is the earlier JSON_SUMMARY plus these recoveries.
"""


def test_sub_rule_rescue_is_not_a_route():
    """A net KRT reconnected only below the board's rules stays FAILED.

    This is SR-1074's root cause: KRT's rescue reported the boxed T8 net routed
    (and rewrote the sibling .kicad_pro down to the floors it used, so the
    result graded clean), which silently erased the placement_bound signal the
    placer keys on. The diagnostic answers a rules-bound question, so the
    rescue must not launder a failure into a pass."""
    summary = r._parse_json_summary(_KRT_0182_RESCUE_STDOUT)
    assert summary["failed_single"] == []          # KRT's own verdict...
    assert r._sub_rule_rescued(summary) == ["BOXED"]

    blocks = r._split_net_blocks(_KRT_0182_RESCUE_STDOUT)
    failed = {f.net: f for f in r._merge_failures(summary, blocks)}
    assert set(failed) == {"BOXED"}                # ...ours disagrees
    # The main pass's diagnostics are still in the net's text block, so the
    # actionable classification survives the fold-back.
    assert failed["BOXED"].placement_bound is True
    assert failed["BOXED"].blocker_kind == "placement"


def test_reconciliation_subset_summary_does_not_replace_the_run_tally():
    """The LAST JSON_SUMMARY is the reconciliation subset, not the run."""
    # What a naive last-line read sees: 3 routed nets reported as 0.
    assert r._parse_json_summary(_KRT_0182_RECONCILE_STDOUT)["routed_single"] == []

    merged = r._reconciled_summary(_KRT_0182_RECONCILE_STDOUT)
    assert merged["routed_single"] == ["Z", "W", "Y"]
    assert merged["failed_single"] == ["BOXED"]


def test_reconciled_summary_applies_recoveries():
    """A net the reconciliation pass DID recover moves failed -> routed."""
    head, _, _ = _KRT_0182_RECONCILE_STDOUT.partition("\nFinal reconciliation:")
    stdout = head + (
        "\nFinal reconciliation: retrying 1 incomplete net(s): BOXED\n"
        'JSON_SUMMARY: {"routed_single": ["BOXED"], "failed_single": [], '
        '"failed_multipoint": [], "successful": 1, "failed": 0}\n')
    merged = r._reconciled_summary(stdout)
    assert merged["routed_single"] == ["Z", "W", "Y", "BOXED"]
    assert merged["failed_single"] == []


def test_reconciled_summary_is_identity_on_a_single_summary():
    """Every board that routes clean prints one summary — unchanged."""
    assert (r._reconciled_summary(_KRT_STDOUT)
            == r._parse_json_summary(_KRT_STDOUT))
    assert r._reconciled_summary("no summary here\n") is None


def test_diagnose_runs_krt_with_the_rescue_disabled(tmp_path, monkeypatch):
    """The probe hands KRT ``KICAD_NET_RESCUE=0`` — belt to the fold-back's
    braces, so the sub-rule copper is never even built. #980: the plan of the
    nets together narrows a boxed net too, so it is off as well, whatever the
    environment says."""
    monkeypatch.setenv("KICAD_NET_RESCUE", "3")
    monkeypatch.setenv("KICAD_PLAN_TOGETHER", "1")
    captured = {}

    class _Proc:
        returncode = 0
        stdout = _KRT_0182_RECONCILE_STDOUT
        stderr = ""

    def _fake_run(cmd, **kw):
        captured["env"] = kw.get("env")
        return _Proc()

    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    monkeypatch.setattr(r.subprocess, "run", _fake_run)
    monkeypatch.setattr(r.KiCadRoutingToolsBackend, "available",
                        lambda self: (True, "ok"))
    monkeypatch.setattr(r.KiCadRoutingToolsBackend, "__init__",
                        lambda self, *a, **k: setattr(self, "dir", tmp_path)
                        or setattr(self, "python", "python3")
                        or setattr(self, "version", "0.18.2"))

    out = diagnose_routability(pcb)
    assert captured["env"]["KICAD_NET_RESCUE"] == "0"
    assert captured["env"]["KICAD_PLAN_TOGETHER"] == "0"
    # SR-2041: this stdout says "no rippable blockers found" and names NOTHING.
    # It used to read ``placement_bound == ["BOXED"]`` with ``blockers: []`` —
    # the exact emission SR-1883's agents could not act on. KRT's word survives
    # in ``krt_verdict``; the placement claim does not.
    assert out["placement_bound"] == []
    assert out["undetermined"] == ["BOXED"]
    assert out["failed"][0]["krt_verdict"] == "boxed_in_static"
    assert out["routed_nets"] == ["Z", "W", "Y"]      # not the subset's []
    assert out["sub_rule_rescued"] == []


# --- board netclass auto-read (hermetic) ------------------------------------


def _write_pro(path, *, default_clearance=0.15, default_track_width=0.2,
               include_default=True):
    """Write a minimal .kicad_pro with a net_settings.classes list mirroring
    the real emitted structure (a non-Default class + an optional Default)."""
    classes = [{"name": "Power", "clearance": 0.15, "track_width": 0.3}]
    if include_default:
        classes.append({"name": "Default",
                        "clearance": default_clearance,
                        "track_width": default_track_width})
    path.write_text(json.dumps({"net_settings": {"classes": classes}}))


def test_board_netclass_rules_reads_default(tmp_path):
    # Sibling .kicad_pro with same stem as the .kicad_pcb.
    (tmp_path / "b.kicad_pcb").write_text("(kicad_pcb)")
    _write_pro(tmp_path / "b.kicad_pro",
               default_clearance=0.18, default_track_width=0.25)
    cl, tw = r._board_netclass_rules(tmp_path / "b.kicad_pcb")
    assert cl == 0.18
    assert tw == 0.25


def test_board_netclass_rules_stem_mismatch_single_pro(tmp_path):
    # No same-stem .kicad_pro, but exactly one in the dir → use it.
    (tmp_path / "board.kicad_pcb").write_text("(kicad_pcb)")
    _write_pro(tmp_path / "project.kicad_pro",
               default_clearance=0.12, default_track_width=0.22)
    cl, tw = r._board_netclass_rules(tmp_path / "board.kicad_pcb")
    assert (cl, tw) == (0.12, 0.22)


def test_board_netclass_rules_ambiguous_stem_mismatch(tmp_path):
    # Two .kicad_pro with neither matching the stem → ambiguous → (None, None).
    (tmp_path / "board.kicad_pcb").write_text("(kicad_pcb)")
    _write_pro(tmp_path / "a.kicad_pro")
    _write_pro(tmp_path / "b.kicad_pro")
    assert r._board_netclass_rules(tmp_path / "board.kicad_pcb") == (None, None)


def test_board_netclass_rules_missing_file(tmp_path):
    # No .kicad_pro at all → (None, None), no raise.
    assert r._board_netclass_rules(tmp_path / "nope.kicad_pcb") == (None, None)


def test_board_netclass_rules_bad_json(tmp_path):
    (tmp_path / "b.kicad_pcb").write_text("(kicad_pcb)")
    (tmp_path / "b.kicad_pro").write_text("{ this is not json ")
    assert r._board_netclass_rules(tmp_path / "b.kicad_pcb") == (None, None)


def test_board_netclass_rules_no_default_class(tmp_path):
    # net_settings present but no "Default" entry → (None, None).
    (tmp_path / "b.kicad_pcb").write_text("(kicad_pcb)")
    _write_pro(tmp_path / "b.kicad_pro", include_default=False)
    assert r._board_netclass_rules(tmp_path / "b.kicad_pcb") == (None, None)


def test_board_netclass_rules_missing_net_settings(tmp_path):
    # Valid JSON, no net_settings key → (None, None).
    (tmp_path / "b.kicad_pcb").write_text("(kicad_pcb)")
    (tmp_path / "b.kicad_pro").write_text(json.dumps({"meta": {"version": 1}}))
    assert r._board_netclass_rules(tmp_path / "b.kicad_pcb") == (None, None)


def test_board_netclass_rules_partial_keys(tmp_path):
    # Default class present but missing track_width → clearance only.
    (tmp_path / "b.kicad_pcb").write_text("(kicad_pcb)")
    (tmp_path / "b.kicad_pro").write_text(json.dumps(
        {"net_settings": {"classes": [{"name": "Default", "clearance": 0.2}]}}))
    cl, tw = r._board_netclass_rules(tmp_path / "b.kicad_pcb")
    assert cl == 0.2
    assert tw is None


def test_diagnose_returns_unavailable_when_not_installed(tmp_path, monkeypatch):
    # Point discovery at an empty dir → available() False → graceful, not raise.
    monkeypatch.setenv("KICAD_ROUTING_TOOLS_DIR", str(tmp_path))
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    out = diagnose_routability(pcb)
    assert out["ok"] is False
    assert out["available"] is False
    assert "not a KRT checkout" in out["reason"] or "not found" in out["reason"]


# --- live integration -------------------------------------------------------


@pytest.mark.krt
def test_diagnose_routability_live(tmp_path):
    """Real probe on a committed placed board: returns ok with a coherent
    summary and never mutates the input. Skips without KRT, FAILS under
    KICAD_MCP_KRT_REQUIRED=1 (SR-1112)."""
    require_krt()
    assert _FIXTURE_PCB.exists(), _FIXTURE_PCB
    pcb = tmp_path / "board.kicad_pcb"
    shutil.copy(_FIXTURE_PCB, pcb)             # probe a copy; assert original intact
    before = _FIXTURE_PCB.read_text()

    out = diagnose_routability(pcb, timeout_s=120.0)
    assert out["ok"] is True, out.get("reason")
    assert pcb.read_text() == before           # READ-ONLY contract (no --overwrite)
    assert out["router"].startswith("KRT v")

    s = out["summary"]
    assert s["nets_routed"] + s["nets_failed"] >= 1
    # routed_nets and failed are disjoint and consistent with the summary.
    assert len(out["routed_nets"]) == s["nets_routed"]
    assert len(out["failed"]) == s["nets_failed"]
    assert set(out["routed_nets"]).isdisjoint({f["net"] for f in out["failed"]})
    # placement_bound is exactly the placement-classified subset.
    assert out["placement_bound"] == [
        f["net"] for f in out["failed"] if f["placement_bound"]]
    for f in out["failed"]:
        assert f["blocker_kind"] in {"placement", "congestion", "unknown"}
        assert f["placement_bound"] == (f["blocker_kind"] == "placement")

    # New: probe geometry + rules_source are reported. The fixture board has
    # no sibling .kicad_pro in tmp_path, so both dimensions fall to KRT default.
    assert set(out["rules_source"]) == {"clearance", "track_width"}
    for dim in ("clearance", "track_width"):
        assert out["rules_source"][dim] in {"explicit", "kicad_pro", "krt_default"}
    assert "probe_geometry" in out


@pytest.mark.krt
def test_diagnose_rules_source_kicad_pro(tmp_path):
    """When a sibling .kicad_pro carries Default-netclass rules, the probe
    auto-reads them and reports ``rules_source == 'kicad_pro'`` with the
    board's own clearance/width as the probe geometry. Skips without KRT,
    FAILS under KICAD_MCP_KRT_REQUIRED=1 (SR-1112)."""
    require_krt()
    assert _FIXTURE_PCB.exists(), _FIXTURE_PCB
    pcb = tmp_path / "board.kicad_pcb"
    shutil.copy(_FIXTURE_PCB, pcb)
    _write_pro(tmp_path / "board.kicad_pro",
               default_clearance=0.18, default_track_width=0.25)

    out = diagnose_routability(pcb, timeout_s=120.0)
    assert out["ok"] is True, out.get("reason")
    assert out["rules_source"] == {"clearance": "kicad_pro",
                                   "track_width": "kicad_pro"}
    assert out["probe_geometry"] == {"clearance": 0.18, "track_width": 0.25}


@pytest.mark.krt
def test_diagnose_rules_source_explicit_wins(tmp_path):
    """Explicit clearance/track_width override the auto-read .kicad_pro."""
    require_krt()
    assert _FIXTURE_PCB.exists(), _FIXTURE_PCB
    pcb = tmp_path / "board.kicad_pcb"
    shutil.copy(_FIXTURE_PCB, pcb)
    _write_pro(tmp_path / "board.kicad_pro",
               default_clearance=0.18, default_track_width=0.25)

    out = diagnose_routability(pcb, clearance=0.3, track_width=0.4,
                               timeout_s=120.0)
    assert out["ok"] is True, out.get("reason")
    assert out["rules_source"] == {"clearance": "explicit",
                                   "track_width": "explicit"}
    assert out["probe_geometry"] == {"clearance": 0.3, "track_width": 0.4}

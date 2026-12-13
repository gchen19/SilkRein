"""SR-1449 — the router bench report subtracts the pre-route baseline and
renders every engine column, so a router is never charged for the stamped
copper's own violations (bq25622 carries 3 before any router runs)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import router_bench  # noqa: E402


def _rows(tmp_path: Path) -> Path:
    rows = [
        {"event": "start", "engines": ["fr", "krt_dir"]},
        {"board": "bq", "event": "built", "build_secs": 1.0, "pre_sha": "x", "route_nets": None,
         "stem": "bq", "baseline": {"unconnected": 20, "drc_errors": 3,
                                    "drc_kinds": {"shorting_items": 1, "solder_mask_bridge": 2}}},
        {"board": "bq", "engine": "fr", "rep": 0, "ok": True, "route_secs": 21.0,
         "engine_version": "freerouting 2.2.4", "unconnected": 3, "drc_errors": 3,
         "drc_kinds": {"shorting_items": 1, "solder_mask_bridge": 2}, "net_new_errors": 0,
         "net_new_floor": 3, "vias": 17, "track_mm": 35.3},
        {"board": "bq", "engine": "krt_dir", "rep": 0, "ok": True, "route_secs": 9.8,
         "engine_version": "krt 0.22.0", "unconnected": 1, "drc_errors": 6,
         "drc_kinds": {"shorting_items": 1, "solder_mask_bridge": 2, "hole_clearance": 3},
         "net_new_errors": 3, "net_new_floor": 4, "vias": 24, "track_mm": 43.9},
        {"board": "bq", "engine": "krt_dir", "rep": 1, "ok": False, "reason": "timeout"},
    ]
    p = tmp_path / "rows.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return p


def test_report_subtracts_baseline_and_lists_only_net_new_kinds(tmp_path, capsys):
    assert router_bench.report([_rows(tmp_path)]) == 0
    out = capsys.readouterr().out
    line = next(ln for ln in out.splitlines() if ln.startswith("| bq |"))
    cells = [c.strip() for c in line.strip("|").split("|")]
    assert cells[1].startswith("3e")                        # the baseline column
    assert "**3u / 0e**" in cells[2]                         # FR: 3 unconnected, 0 net-new
    assert "**1u / 3e** (hole_clearancex3)" in cells[3]      # KRT: only the NEW kind listed
    assert "shorting_items" not in cells[3]                  # baseline kinds never charged
    assert "ERR timeout" in cells[3]                         # a failed rep is visible, not dropped
    assert "`fr` = freerouting 2.2.4" in out and "`krt_dir` = krt 0.22.0" in out


def test_krt_layout_detects_flat_and_py_router(tmp_path):
    flat = tmp_path / "flat"
    flat.mkdir()
    (flat / "route.py").write_text("# route\n")
    assert router_bench._krt_layout(flat)[0] == flat / "route.py"
    new = tmp_path / "new"
    (new / "py_router").mkdir(parents=True)
    (new / "py_router" / "route.py").write_text("# route\n")
    assert router_bench._krt_layout(new)[0] == new / "py_router" / "route.py"
    assert router_bench._krt_layout(tmp_path / "nothing") is None


def test_rule_canary_fires_only_when_the_router_claims_clean_and_drc_disagrees():
    fired = router_bench.rule_canary({"ok": True, "krt_summary": {"failed": 0},
                                      "net_new_errors": 16, "drc_kinds": {"hole_clearance": 16}})
    assert fired and "failed=0" in fired and "hole_clearancex16" in fired
    assert router_bench.rule_canary({"ok": True, "krt_summary": {"failed": 2},
                                     "net_new_errors": 3}) is None          # it admitted failure
    assert router_bench.rule_canary({"ok": True, "krt_summary": {"failed": 0},
                                     "net_new_errors": 0}) is None          # genuinely clean
    assert router_bench.rule_canary({"ok": True, "net_new_errors": 5}) is None  # FR: no summary
    assert router_bench.rule_canary({"ok": False, "krt_summary": {"failed": 0}}) is None


def test_report_lists_canaries(tmp_path, capsys):
    rows = [
        {"board": "adp", "event": "built",
         "baseline": {"unconnected": 0, "drc_errors": 0, "drc_kinds": {}}},
        {"board": "adp", "engine": "krt_dir", "rep": 0, "ok": True, "unconnected": 2,
         "drc_errors": 16,
         "drc_kinds": {"hole_clearance": 16}, "net_new_errors": 16, "net_new_floor": 18,
         "vias": 76, "track_mm": 167.2, "route_secs": 30.0, "krt_summary": {"failed": 0},
         "rule_canary": "router reported failed=0 but DRC in place added 16 error(s)"},
    ]
    p = tmp_path / "rows.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    router_bench.report([p])
    out = capsys.readouterr().out
    assert "⚠ CANARY" in out and "Rule canaries (SR-1455)" in out and "adp / krt_dir" in out

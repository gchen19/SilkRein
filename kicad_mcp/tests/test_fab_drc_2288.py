"""SR-2288 — ``export_fab_package`` records KiCad's DRC of the board it exports.

Before the fix a bundle exported from a board with open nets came back
``ok: true`` with no warning and a manifest with no DRC record. The open-net
board here is made WITHOUT Freerouting: the committed, routed
``examples/phase_8/two_stage_lpf`` board (0 DRC errors, 0 unconnected) with
every segment of two nets deleted.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path

import pytest

from kicad_mcp import fab_drc

REPO_ROOT = Path(__file__).resolve().parent.parent
LPF = REPO_ROOT / "examples" / "phase_8" / "two_stage_lpf.kicad_pcb"
_SEG_ON = r'\t\(segment\n(?:\t\t.*\n)*?\t\t\(net "(?:{nets})"\)\n(?:\t\t.*\n)*?\t\)\n'


# --- pure: report → record ---------------------------------------------------


def _report(violations=(), unconnected=(), parity=()):
    return {"violations": list(violations), "unconnected_items": list(unconnected),
            "schematic_parity": list(parity)}


def _unc(net):
    return {"type": "unconnected_items", "severity": "error",
            "items": [{"description": f"Pad 1 [{net}] of R1 on F.Cu"},
                      {"description": f"Pad 2 [{net}] of C1 on F.Cu"}]}


def test_clean_report_passes_and_a_missing_field_does_not_fail_it():
    """#847: this said ``net_conflict``, which KiCad also writes for two crossed nets. What
    a parity warning means is graded by its type now (``test_parity_grade_847``)."""
    rec = fab_drc.summarize_drc_report(_report(
        violations=[{"type": "silk_overlap", "severity": "warning"}],
        parity=[{"type": "footprint_symbol_field_mismatch", "severity": "warning"}]))
    assert rec["verdict"] == "pass" and rec["complete"]
    assert rec["error_count"] == 0 and rec["warning_count"] == 1
    assert rec["parity_count"] == 1 and rec["parity_error_count"] == 0
    assert fab_drc.findings(rec) == []


def test_unconnected_items_fail_and_name_their_nets():
    rec = fab_drc.summarize_drc_report(_report(
        unconnected=[_unc("VOUT"), _unc("VOUT"), _unc("STAGE1"),
                     {"type": "unconnected_items", "items": [{"description": "?"}]}]))
    assert rec["verdict"] == "fail" and not rec["complete"]
    assert rec["unconnected_count"] == 4
    assert rec["unconnected_nets"] == ["<unnamed>", "STAGE1", "VOUT"]
    (msg,) = fab_drc.findings(rec)
    assert "4 unconnected" in msg and "STAGE1" in msg and "VOUT" in msg


def test_error_violations_and_parity_errors_fail():
    rec = fab_drc.summarize_drc_report(_report(
        violations=[{"type": "clearance", "severity": "error"}] * 2,
        parity=[{"type": "missing_footprint", "severity": "error"}]))
    assert rec["verdict"] == "fail" and rec["complete"]
    assert rec["errors_by_type"] == {"clearance": 2}
    assert len(fab_drc.findings(rec)) == 2


def test_unchecked_record_has_a_finding():
    msgs = fab_drc.findings({"checked": False, "reason": "boom"})
    assert len(msgs) == 1 and "boom" in msgs[0]


# --- kicad-cli: the bundle boundary -----------------------------------------


def _stage(tmp_path: Path, strip_nets: tuple[str, ...] = ()) -> Path:
    if not LPF.is_file():
        pytest.skip(f"fixture missing: {LPF}")
    for suf in (".kicad_pro", ".kicad_sch", ".kicad_pcb"):
        shutil.copy(LPF.with_suffix(suf), tmp_path / LPF.with_suffix(suf).name)
    pcb = tmp_path / LPF.name
    if strip_nets:
        text = pcb.read_text()
        stripped = re.sub(_SEG_ON.format(nets="|".join(strip_nets)), "", text)
        assert stripped.count("(segment") < text.count("(segment")
        pcb.write_text(stripped)
    return pcb.with_suffix(".kicad_pro")


@pytest.fixture(scope="module")
def cli():
    from kicad_mcp.cli import KiCadCli
    try:
        return KiCadCli()
    except Exception as exc:
        pytest.skip(f"kicad-cli unavailable: {exc}")


def _export(pro: Path, out: Path, **kw) -> dict:
    """Through the MCP tool wrapper — the seam an agent actually calls."""
    from kicad_mcp.tools import fab
    return fab.export_fab_package(str(pro), str(out), include_3d=False, **kw)


def test_open_net_board_warns_and_manifest_records_fail(tmp_path, cli):
    pro = _stage(tmp_path, ("STAGE1", "VOUT"))
    pcb = pro.with_suffix(".kicad_pcb")
    before = hashlib.sha256(pcb.read_bytes()).hexdigest()
    res = _export(pro, tmp_path / "fab")
    # default policy: warn, bundle ships, ok unchanged
    assert res["ok"], res["errors"]
    drc = res["drc"]
    assert drc["checked"] and drc["verdict"] == "fail" and not drc["complete"]
    assert drc["unconnected_count"] > 0
    assert set(drc["unconnected_nets"]) == {"STAGE1", "VOUT"}
    assert any("unconnected" in w and "VOUT" in w for w in res["warnings"])
    manifest = json.loads(Path(res["manifest_path"]).read_text())
    assert manifest["drc"] == drc
    assert any(f["path"] == "drc.json" and f["category"] == "drc"
               for f in manifest["files"])
    assert "## DRC verdict" in (tmp_path / "fab" / "README.md").read_text()
    # the in-memory refill never saves the board
    assert hashlib.sha256(pcb.read_bytes()).hexdigest() == before


def test_open_net_board_refused_under_strict_drc(tmp_path, cli):
    pro = _stage(tmp_path, ("STAGE1",))
    res = _export(pro, tmp_path / "fab", strict_drc=True)
    assert res["ok"] is False
    assert any("unconnected" in e and "strict_drc" in e for e in res["errors"])
    assert res["drc"]["verdict"] == "fail"


def test_clean_routed_board_passes(tmp_path, cli):
    pro = _stage(tmp_path)
    res = _export(pro, tmp_path / "fab", strict_drc=True)
    assert res["ok"], res["errors"]
    drc = res["drc"]
    assert drc["verdict"] == "pass" and drc["complete"]
    assert drc["error_count"] == 0 and drc["unconnected_count"] == 0
    assert drc["parity_checked"] is True
    assert not any(w.startswith("DRC:") for w in res["warnings"])


def test_mcp_tool_schema_exposes_strict_drc():
    """The registered MCP tool — not only the library function — takes the knob."""
    from kicad_mcp import server
    (tool,) = [t for t in server.mcp._tool_manager.list_tools()
               if t.name == "export_fab_package"]
    props = tool.parameters["properties"]
    assert "strict_drc" in props and props["strict_drc"].get("default") is False
    assert "verdict" in tool.description

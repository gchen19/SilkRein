"""#256 — a recorded verdict is staled by what graded it: the ``.kicad_dru``,
the ``.kicad_pro``'s rules, and every sub-sheet. View state is not a change, and
a trace recorded before this does not turn stale because the tool changed.
"""
from __future__ import annotations

import asyncio
import copy
import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp import traceability as tr
from kicad_mcp.traceability import design_inputs as DI

SOLAR = Path(__file__).resolve().parents[2] / "solar_charger"
PRO = {
    "board": {"design_settings": {
        "defaults": {"silk_line_width": 0.1}, "meta": {"version": 2},
        "rules": {"min_clearance": 0.2}, "rule_severities": {"clearance": "error"},
        "track_widths": [0.0, 0.25]}, "viewports": []},
    "erc": {"rule_severities": {"pin_not_connected": "error"}},
    "net_settings": {"classes": [{"name": "Default", "clearance": 0.2,
                                  "pcb_color": "rgba(0, 0, 0, 0.000)"}], "meta": {"version": 4}},
    "pcbnew": {"last_paths": {"gencad": ""}},
    "schematic": {"connection_grid_size": 50.0},
}


def _sheet(*children: str) -> str:
    blocks = "".join(f'(sheet (at 0 0) (property "Sheetname" "s") '
                     f'(property "Sheetfile" "{c}" (at 0 0 0)))\n' for c in children)
    return f"(kicad_sch (version 20250114)\n{blocks})\n"


@pytest.fixture
def proj(tmp_path) -> Path:
    """root -> sub/power -> sub/deep/ldo, with a board, its rules and project."""
    d = tmp_path / "brd"
    (d / "sub" / "deep").mkdir(parents=True)
    (d / "brd.kicad_pro").write_text(json.dumps(PRO))
    (d / "brd.kicad_dru").write_text("(version 1)\n(rule a (constraint clearance (min 0.3mm)))\n")
    (d / "brd.kicad_pcb").write_text("(kicad_pcb (version 20241229))\n")
    (d / "brd.kicad_sch").write_text(_sheet("sub/power.kicad_sch"))
    (d / "sub" / "power.kicad_sch").write_text(_sheet("deep/ldo.kicad_sch"))
    (d / "sub" / "deep" / "ldo.kicad_sch").write_text(_sheet())
    return d


class _Trace:
    def __init__(self, tmp_path: Path):
        self.path = tmp_path / "t.trace.json"
        self.trace = tr.new_trace("t")
        tr.upsert_requirements(self.trace, [
            {"id": "R-1", "text": "Clean.", "verification_method": "analysis"}])

    def record(self, **parameters) -> list[str]:
        check = tr.record_check(self.trace, self.path, tool="verify", result={"ok": True},
                                verdict_field="ok", requirement_ids=["R-1"],
                                parameters={k: str(v) for k, v in parameters.items()})
        tr.save(self.trace, self.path)                    # validates
        return [f["path"] for f in check["evidence"]["design_inputs"]["files"]]

    def changes(self) -> list[tuple[str, str]]:
        rep = tr.evaluate(tr.load(self.path), self.path)
        status = rep["requirements"][0]["status"]
        out = [(p["design_file"], p["change"]) for s in rep["stale"] for p in s["problems"]]
        assert status == ("stale" if out else "verified")
        return out


@pytest.fixture
def t(tmp_path) -> _Trace:
    return _Trace(tmp_path)


def _edit_pro(proj: Path, edit) -> None:
    data = copy.deepcopy(PRO)
    edit(data)
    (proj / "brd.kicad_pro").write_text(json.dumps(data, indent=2))


# --- a DRC recorded on the board --------------------------------------------

def test_a_board_brings_its_rule_files(t, proj):
    assert t.record(pcb_path=proj / "brd.kicad_pcb") == [
        "brd/brd.kicad_dru", "brd/brd.kicad_pcb", "brd/brd.kicad_pro"]
    assert t.changes() == []
    (proj / "brd.kicad_sch").write_text("(kicad_sch other)")     # not what DRC read
    assert t.changes() == []


def test_editing_removing_or_adding_the_dru(t, proj):
    t.record(pcb_path=proj / "brd.kicad_pcb")
    dru = proj / "brd.kicad_dru"
    dru.write_text("(version 1)\n(rule a (constraint clearance (min 0.1mm)))\n")
    assert t.changes() == [("brd/brd.kicad_dru", "modified")]
    dru.unlink()
    assert t.changes() == [("brd/brd.kicad_dru", "missing")]
    t.record(pcb_path=proj / "brd.kicad_pcb")                    # none now
    assert t.changes() == []
    dru.write_text("(version 1)\n")
    assert t.changes() == [("brd/brd.kicad_dru", "added")]


@pytest.mark.parametrize("edit", [
    lambda d: d["net_settings"]["classes"][0].update(clearance=0.1),
    lambda d: d["board"]["design_settings"]["rules"].update(min_clearance=0.0),
    lambda d: d["board"]["design_settings"]["rule_severities"].update(clearance="ignore"),
    lambda d: d["board"]["design_settings"].update(drc_exclusions=["clearance|1|2"]),
    lambda d: d["erc"]["rule_severities"].update(pin_not_connected="ignore"),
    lambda d: d["schematic"].update(connection_grid_size=25.0),
    lambda d: d.pop("net_settings"),
])
def test_relaxing_a_rule_in_the_project_stales(t, proj, edit):
    t.record(pcb_path=proj / "brd.kicad_pcb")
    _edit_pro(proj, edit)
    assert t.changes() == [("brd/brd.kicad_pro", "modified")]


@pytest.mark.parametrize("edit", [
    lambda d: d["pcbnew"]["last_paths"].update(gencad="out"),
    lambda d: d["board"].update(viewports=[{"name": "v"}], layer_presets=[]),
    lambda d: d["board"]["design_settings"].update(track_widths=[0.5], drc_exclusions=[]),
    lambda d: d["board"]["design_settings"]["defaults"].update(silk_line_width=0.2),
    lambda d: d["net_settings"]["classes"][0].update(pcb_color="rgba(9, 9, 9, 1.000)"),
    lambda d: d["net_settings"].update(net_colors=None, meta={"version": 5}),
    lambda d: d.update(sheets=[["u", "Root"]], text_variables={}),
    lambda d: d["schematic"].update(connection_grid_size=50),
])
def test_view_state_in_the_project_does_not(t, proj, edit):
    t.record(pcb_path=proj / "brd.kicad_pcb")
    _edit_pro(proj, edit)
    assert t.changes() == []


def test_a_project_file_that_does_not_parse_is_hashed_whole(t, proj):
    (proj / "brd.kicad_pro").write_text("{broken")
    t.record(pcb_path=proj / "brd.kicad_pcb")
    assert t.changes() == []
    (proj / "brd.kicad_pro").write_text("{broken too")
    assert t.changes() == [("brd/brd.kicad_pro", "modified")]


# --- an ERC recorded on the root sheet ---------------------------------------

def test_editing_any_sub_sheet_stales_an_erc_on_the_root(t, proj):
    assert t.record(sch_path=proj / "brd.kicad_sch") == [
        "brd/brd.kicad_pro", "brd/brd.kicad_sch", "brd/sub/deep/ldo.kicad_sch",
        "brd/sub/power.kicad_sch"]
    assert t.changes() == []
    (proj / "brd.kicad_dru").write_text("(version 1)\n")         # ERC reads no .kicad_dru
    assert t.changes() == []
    (proj / "sub" / "deep" / "ldo.kicad_sch").write_text("(kicad_sch rewired)\n")
    assert t.changes() == [("brd/sub/deep/ldo.kicad_sch", "modified")]


def test_a_project_root_reaches_sub_directories(t, proj):
    assert "brd/sub/deep/ldo.kicad_sch" in t.record(project_path=proj)
    (proj / "sub" / "power.kicad_sch").write_text(
        _sheet("deep/ldo.kicad_sch", "${KIPRJMOD}/new.kicad_sch"))
    (proj / "new.kicad_sch").write_text(_sheet())
    assert t.changes() == [("brd/sub/power.kicad_sch", "modified"),
                           ("brd/new.kicad_sch", "added")]


def test_a_missing_child_and_a_sheet_loop_are_survived(t, proj):
    (proj / "sub" / "power.kicad_sch").write_text(
        _sheet("../brd.kicad_sch", "gone.kicad_sch", "../../secret.txt"))
    assert t.record(sch_path=proj / "brd.kicad_sch") == [
        "brd/brd.kicad_pro", "brd/brd.kicad_sch", "brd/sub/power.kicad_sch"]
    assert t.changes() == []
    (proj / "sub" / "gone.kicad_sch").write_text(_sheet())
    assert t.changes() == [("brd/sub/gone.kicad_sch", "added")]


# --- traces recorded before this ---------------------------------------------

def _as_1_1(t: _Trace, proj: Path, roots: list[str], names: list[str]) -> None:
    """Rewrite the one check as the previous version recorded it: whole-file
    hashes of schematics and boards, no ``covers``."""
    (check,) = t.trace["checks"]
    check["evidence"]["design_inputs"] = {
        "source": "parameters", "roots": roots,
        "files": [tr.model.artifact_row(proj / n, t.path.parent, category="design")
                  for n in names]}
    t.trace["schema_version"] = "1.1"
    tr.save(t.trace, t.path)


@pytest.mark.parametrize("roots, names", [
    (["brd"], ["brd.kicad_pcb", "brd.kicad_sch"]),
    ([], ["brd.kicad_pcb"]),
    ([], ["brd.kicad_sch"]),
])
def test_an_old_record_loads_does_not_turn_stale_and_is_named(t, proj, roots, names):
    t.record(project_path=proj)
    _as_1_1(t, proj, roots, names)
    assert tr.load(t.path)["schema_version"] == "1.1"
    assert t.changes() == []                # rule files and sub-sheets are there
    rep = tr.evaluate(t.trace, t.path)
    assert rep["design_rules_not_recorded"] == ["CHK-0001"]
    assert rep["design_not_recorded"] == []
    (proj / names[0]).write_text("(edited)\n")        # ... and it still works
    assert t.changes() == [(f"brd/{names[0]}", "modified")]
    t.record(project_path=proj)                       # recorded again: covered
    rep = tr.evaluate(t.trace, t.path)
    assert rep["design_rules_not_recorded"] == [] and rep["stale"] == []


# --- the MCP seam and the real board ------------------------------------------

def _call(name: str, args: dict) -> dict:
    import kicad_mcp.server as server
    out = asyncio.run(server.mcp._tool_manager.call_tool(name, args))
    return out if isinstance(out, dict) else out[1]


def test_a_sheet_outside_the_workspace_is_refused_not_hashed(tmp_path, proj, monkeypatch):
    path = str(tmp_path / "brd" / "s.trace.json")
    _call("trace_requirements", {"trace_path": path, "requirements": [
        {"id": "R-1", "text": "Clean.", "verification_method": "analysis"}]})
    rec = _call("record_trace_check", {
        "trace_path": path, "tool": "run_erc", "result": {"ok": True}, "verdict_field": "ok",
        "parameters": {"sch_path": str(proj / "brd.kicad_sch")}, "requirement_ids": ["R-1"]})
    assert "sub/power.kicad_sch" in rec["design_files"]
    (tmp_path / "outside.kicad_sch").write_text(_sheet())
    (proj / "sub" / "power.kicad_sch").write_text(_sheet("../../outside.kicad_sch"))
    monkeypatch.setenv("KICAD_MCP_WORKSPACE_ROOT", str(proj))
    rep = _call("report_requirements_trace", {"trace_path": path})
    assert rep["ok"] is False and "requirements" not in rep
    assert "outside.kicad_sch" in json.dumps(rep)


@pytest.mark.skipif(not (SOLAR / "solar_charger.kicad_pro").exists(),
                    reason="solar_charger not present")
def test_solar_charger_net_class_and_child_sheet(t, tmp_path):
    proj = tmp_path / "solar"
    proj.mkdir()
    for f in SOLAR.iterdir():
        if f.suffix in (".kicad_sch", ".kicad_pro", ".kicad_pcb"):
            shutil.copy(f, proj / f.name)
    root = proj / "solar_charger.kicad_sch"
    children = [c.name for c in DI._sheets_of(root)]
    assert children
    recorded = t.record(sch_path=root)
    assert {f"solar/{c}" for c in children} < set(recorded)
    pro = proj / "solar_charger.kicad_pro"
    data = json.loads(pro.read_text())
    data["pcbnew"] = {"last_paths": {"step": "elsewhere"}}
    pro.write_text(json.dumps(data))
    assert t.changes() == []
    data["net_settings"]["classes"][0]["clearance"] /= 2
    pro.write_text(json.dumps(data))
    assert t.changes() == [("solar/solar_charger.kicad_pro", "modified")]

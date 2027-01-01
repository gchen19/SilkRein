"""#1162: ``compose_sheets`` and ``sync_board_to_schematic`` rewrite the ``.kicad_pro`` and the
``.kicad_pcb`` after a build. The next build took that for edits by hand: a ``.bak`` pair and two
warnings at every rebuild, and a stop under ``on_board_edited="refuse"``.

* SilkRein's own steps leave a project that ``"refuse"`` accepts;
* an edit by hand made before them is still found after them;
* a sync from a sheet somebody edited still leads to a backup: the board then has a change that
  the spec does not have, and no rebuild makes it again.
"""
from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import pytest
from silkrein.authoring.authoring.board_keep import BoardEditedError
from silkrein.authoring.authoring.project_builder import build_project
from silkrein.authoring.sheets.compose import compose_sheets
from silkrein.core.authoring import board_record, sheet_record
from silkrein.core.cli import KiCadCli
from silkrein.layout.authoring.pcb.board_schematic_sync import sync_board_file
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.sch import sheet_reuse

HEADER = {"footprint": "Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical",
          "symbol": "Connector_Generic:Conn_01x03", "sheet": "IO"}
SPEC = {
    "parts": [{"ref": "J1", "value": "IN", **HEADER}, {"ref": "J2", "value": "OUT", **HEADER},
              {"ref": "R1", "value": "27R", "symbol": "Device:R", "sheet": "IO",
               "footprint": "Resistor_SMD:R_0603_1608Metric"}],
    "nets": [{"name": "+5V", "nodes": [["J1", "1"], ["J2", "1"]]},
             {"name": "SIG_IN", "current_a": 2.0, "nodes": [["J1", "2"], ["R1", "1"]]},
             {"name": "SIG_OUT", "nodes": [["R1", "2"], ["J2", "2"]]},
             {"name": "GND", "nodes": [["J1", "3"], ["J2", "3"]]}],
    "sheets": [{"name": "IO", "title": "IO"}],
    "clusters": [{"name": "io", "title": "IO", "parts": ["J1", "J2", "R1"]}],
    "board": {"size_mm": [50, 30], "layers": 2, "fab_profile": "jlcpcb_2layer"}}


@pytest.fixture(scope="module")
def _needs_kicad():
    try:
        KiCadCli()
    except FileNotFoundError:
        pytest.skip("kicad-cli is not installed")
    if "Connector_Generic:Conn_01x03" not in stock_index():
        pytest.skip("KiCad's symbol libraries are not installed")


class Project:
    """The documented order of calls for composed sheets, in ``out``."""

    def __init__(self, out: Path):
        self.out = out
        self.pcb, self.pro = out / "p.kicad_pcb", out / "p.kicad_pro"

    def compose(self) -> dict:
        path = self.out / "spec.json"
        path.write_text(json.dumps(SPEC))
        got = compose_sheets(path, self.out, "p", render=False)
        assert got["ok"], got
        return got

    def build(self, mode: str = "backup") -> dict:
        spec = json.loads((self.out / "p.sheets.json").read_text())
        return build_project(copy.deepcopy(spec), self.out, project_name="p", schematic=False,
                             place_board=True, on_board_edited=mode)

    def sync(self) -> dict:
        got = sync_board_file(self.pcb, in_place=True, verify=False)
        assert got["ok"], got
        return got

    def copies(self) -> list[str]:
        return sorted(p.name.split(".")[1] for p in self.out.glob("*.bak"))


def _kept(r: dict) -> list[str]:
    return sorted(Path(e["file"]).name for e in r.get("board_preserved") or ())


@pytest.fixture(scope="module")
def _built(_needs_kicad, tmp_path_factory) -> Path:
    """The sheets composed and the board built once, before the steps that rewrite it."""
    p = Project(tmp_path_factory.mktemp("built"))
    p.compose()
    p.build()
    return p.out


@pytest.fixture
def project(_built, tmp_path) -> Project:
    shutil.copytree(_built, tmp_path / "p")
    return Project(tmp_path / "p")


def test_a_project_that_only_the_tools_wrote_is_no_edited_one(project):
    for _ in range(2):                                  # it came back at every rebuild
        before = project.pro.read_bytes(), project.pcb.read_bytes()
        project.compose()
        assert project.sync()["changed"]
        assert project.pro.read_bytes() != before[0]
        assert project.pcb.read_bytes() != before[1]
        r = project.build("refuse")
        assert _kept(r) == []
        assert not [w for w in r["warnings"] if "edited outside" in w]
    assert project.copies() == []


def test_edits_by_hand_before_those_steps_are_still_found(project):
    text = project.pcb.read_text().rstrip()
    note = ('\t(gr_text "BY HAND" (at 125 85) (layer "F.SilkS")'
            ' (uuid "0b8c1f0e-1162-4000-8000-000000000001")\n'
            '\t\t(effects (font (size 1 1) (thickness 0.15))))\n')
    project.pcb.write_text(text[:-1] + note + ")\n")
    pro = json.loads(project.pro.read_text())
    project.pro.write_text(json.dumps({**pro, "text_variables": {"BY": "HAND"}}, indent=2))
    project.compose()
    project.sync()
    with pytest.raises(BoardEditedError) as refused:
        project.build("refuse")
    assert {Path(e["file"]).name for e in refused.value.edited} == {"p.kicad_pcb", "p.kicad_pro"}
    r = project.build()
    assert _kept(r) == ["p.kicad_pcb", "p.kicad_pro"]
    copies = {Path(e["file"]).name: Path(e["backup"]).read_text() for e in r["board_preserved"]}
    assert "BY HAND" in copies["p.kicad_pcb"]
    assert "text_variables" in copies["p.kicad_pro"]


def test_a_board_synced_from_a_sheet_edited_by_hand_is_backed_up(project):
    """The decision of #1162: the board has the new value, and only that sheet has it.
    Changed for #1299 (owner's decision of 2027-01-01): this held that the board alone is kept.
    The project file that compose_sheets left is still no edit, and ``"refuse"`` does not name
    it, but the kept board was made under it, so it is kept with the board."""
    project.compose()
    (sheet,) = [s for s in project.out.glob("*.kicad_sch") if '"27R"' in s.read_text()]
    sheet.write_text(sheet.read_text().replace('"27R"', '"33R"'))
    project.sync()
    assert '"33R"' in project.pcb.read_text()
    with pytest.raises(BoardEditedError) as refused:
        project.build("refuse")
    assert [Path(e["file"]).name for e in refused.value.edited] == ["p.kicad_pcb"]
    under = project.pro.read_bytes()
    r = project.build()
    assert _kept(r) == ["p.kicad_pcb", "p.kicad_pro"]
    board, rules = r["board_preserved"]
    assert '"33R"' in Path(board["backup"]).read_text()
    assert Path(rules["backup"]).read_bytes() == under != project.pro.read_bytes()
    assert rules["kept_with"] == "p.kicad_pcb"


def test_a_sheet_of_the_search_engine_is_known_too(_needs_kicad, tmp_path):
    spec = {k: v for k, v in SPEC.items() if k not in ("sheets", "clusters")}

    def build(mode="backup"):
        return build_project(copy.deepcopy(spec), tmp_path, project_name="p",
                             single_sheet_global_labels=False, on_board_edited=mode)
    build()
    assert sync_board_file(tmp_path / "p.kicad_pcb", in_place=True, verify=False)["changed"]
    assert _kept(build("refuse")) == []


# --- the two records alone --------------------------------------------------------

def _record(pcb: Path, **keys) -> None:
    board_record.write_record(pcb, {"version": 1, **keys})


def test_a_rewrite_is_noted_only_over_what_the_record_has(tmp_path):
    pcb, pro = tmp_path / "p.kicad_pcb", tmp_path / "p.kicad_pro"
    pcb.write_bytes(b"built")
    board_record.rewrite_bytes(pcb, b"no record")
    assert pcb.read_bytes() == b"no record"
    assert not board_record.record_path(pcb).exists()   # none is started

    was = board_record.sha256(pcb)
    _record(pcb, files={pcb.name: was, pro.name: "x"}, dru_rules=["r"])
    board_record.rewrite_bytes(pcb, b"synced")
    after = board_record.read_record(pcb)
    assert after == {"version": 1, "dru_rules": ["r"],
                     "files": {pcb.name: board_record.sha256(pcb), pro.name: "x"}}
    pcb.write_bytes(b"by hand")
    board_record.rewrite_bytes(pcb, b"by hand, synced")
    assert board_record.read_record(pcb) == after       # still an edit


def test_a_rewrite_of_what_a_stopped_build_left_is_noted(tmp_path):
    pcb = tmp_path / "p.kicad_pcb"
    pcb.write_bytes(b"half a build")
    _record(pcb, files_pending={pcb.name: [board_record.sha256(pcb)]})
    board_record.rewrite_bytes(pcb, b"synced")
    assert board_record.read_record(pcb)["files_pending"] == {
        pcb.name: [board_record.sha256(pcb)]}


def test_a_sheet_nobody_noted_is_not_known(tmp_path):
    root, sub = tmp_path / "p.kicad_sch", tmp_path / "IO.kicad_sch"
    root.write_text("root")
    sub.write_text("sub")
    both = [root, sub]
    assert not sheet_record.left_by_tools(root, both)
    composed = tmp_path / "p.kicad_mcp.sheets.json"
    composed.write_text(json.dumps({"files": {root.name: board_record.sha256(root)}}))
    assert sheet_record.left_by_tools(root, [root])
    assert not sheet_record.left_by_tools(root, both)
    assert sheet_record.SEARCHED == sheet_reuse.SUFFIX
    sheet_reuse.record_path(sub).write_text(
        json.dumps({"file": {"sha256": board_record.sha256(sub)}}))
    assert sheet_record.left_by_tools(root, both)
    sub.write_text("edited")
    assert not sheet_record.left_by_tools(root, both)
    composed.write_text("[]")
    assert not sheet_record.left_by_tools(root, [root])
    assert not sheet_record.left_by_tools(root, [tmp_path / "gone.kicad_sch"])

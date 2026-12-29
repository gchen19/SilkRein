"""#872 — ``verify`` and ``design_review`` leave the project folder as they found it.

Both wrote ``<name>.erc.json`` / ``<name>.drc.json`` beside the design, over a file of that
name that was there, and kicad-cli left its ``.kicad_prl``. The phase 8 example is the
project here: it ships reports of its own beside the board.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from silkrein.analysis import design_records as dr
from silkrein.core import report_folder as rf
from silkrein.core.workspace import ENV_VAR as WORKSPACE
from silkrein.server.tools import core
from silkrein.server.tools import design_records as tools

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/phase_8"
STEM = "two_stage_lpf"
OWN = {f"{STEM}.erc.json": '{"mine": "erc"}', f"{STEM}.drc.json": '{"mine": "drc"}'}
needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
both_tools = pytest.mark.parametrize("tool", [core.verify, core.design_review],
                                     ids=["verify", "design_review"])


@pytest.fixture
def home(tmp_path) -> Path:
    folder = tmp_path / "p"
    folder.mkdir()
    for suffix in (".kicad_pro", ".kicad_sch", ".kicad_pcb"):
        shutil.copy2(EXAMPLE / f"{STEM}{suffix}", folder)
    return folder


def _files(home: Path) -> dict[str, tuple[bytes, int]]:
    return {str(p.relative_to(home)): (p.read_bytes(), p.stat().st_mtime_ns)
            for p in home.rglob("*") if p.is_file()}


def _reports(tool, result: dict) -> dict[str, Path]:
    said = (result["full_report"] if tool is core.verify
            else {k: result["checks"][k]["full_report"] for k in ("erc", "drc")})
    return {k: Path(v) for k, v in said.items()}


@needs_kicad
@both_tools
@pytest.mark.parametrize("own", [{}, OWN], ids=["no_report_there", "own_reports_there"])
def test_the_folder_is_as_it_was(home, tool, own):
    for name, text in own.items():
        (home / name).write_text(text)
    before = _files(home)
    result = tool(str(home / f"{STEM}.kicad_pro"))
    assert _files(home) == before
    reports = _reports(tool, result)
    assert "sheets" in json.loads(reports["erc"].read_text())
    assert "violations" in json.loads(reports["drc"].read_text())
    assert all(home not in p.parents for p in reports.values())


@needs_kicad
@both_tools
def test_a_local_settings_file_that_was_there_stays(home, tool):
    prl = home / f"{STEM}.kicad_prl"
    prl.write_text('{"board": {"active_layer": 0}}')
    before = _files(home)
    tool(str(home / f"{STEM}.kicad_pro"))
    assert _files(home) == before


@needs_kicad
@both_tools
def test_with_design_records_the_reports_are_in_them_and_the_check_finds_both(home, tool):
    for name, text in OWN.items():
        (home / name).write_text(text)
    project = dr.Project(home, STEM)
    project.index.mkdir(parents=True)
    before = _files(home)
    result = tool(str(home / f"{STEM}.kicad_pro"))
    assert result["design_records"]["recorded"] is True
    after = _files(home)
    assert {k: v for k, v in after.items() if not k.startswith(project.root.name)} == before
    rows = {r["record"]: r for r in tools.check_design_records(
        str(home / f"{STEM}.kicad_pro"))["records"]}
    for kind in ("erc", "drc"):
        assert rows[kind]["state"] == "match"
        assert rows[kind]["path"] == f"{project.root.name}/reports/{STEM}.{kind}.json"
        assert rows[kind]["outcome"]["errors"] is not None


@needs_kicad
def test_a_review_that_starts_the_records_leaves_its_reports_in_them(home):
    pro = home / f"{STEM}.kicad_pro"
    doc = json.loads(pro.read_text())
    doc["board"]["design_settings"].setdefault("rule_severities", {})["clearance"] = "ignore"
    pro.write_text(json.dumps(doc))
    got = core.design_review(str(pro), waivers={
        "drc": [{"check": "clearance", "by": "A. Reviewer", "reason": "hand-checked"}]})
    assert got["design_records"]["recorded"] is True, got
    index = dr.read_index(dr.Project(home, STEM))[0]
    for kind in ("erc", "drc"):
        assert index[kind]["path"] == f"{STEM}.kicad_mcp.records/reports/{STEM}.{kind}.json"


# --- where a report goes, no KiCad ---------------------------------------------------

def test_two_projects_of_one_name_keep_a_report_each(tmp_path, monkeypatch):
    monkeypatch.setenv(rf.ENV_VAR, str(tmp_path / "cache"))
    a, b = (rf.report_path(tmp_path / d / "x.kicad_pcb", "drc") for d in "ab")
    assert a != b and a.name == b.name == "x.drc.json"
    assert a == rf.report_path(tmp_path / "a" / "x.kicad_pcb", "drc")
    assert a.parent.is_dir() and (tmp_path / "cache") in a.parents


def test_the_cache_folder_is_the_users(tmp_path, monkeypatch):
    monkeypatch.delenv(rf.ENV_VAR)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    got = rf.report_path(tmp_path / "x.kicad_sch", "erc")
    assert got.parent.parent == tmp_path / "silkrein" / "reports"


def test_a_cache_that_cannot_be_written_does_not_stop_the_run(tmp_path, monkeypatch):
    (tmp_path / "file").write_text("")
    monkeypatch.setenv(rf.ENV_VAR, str(tmp_path / "file" / "below"))
    got = rf.report_path(tmp_path / "p" / "x.kicad_pcb", "drc")
    assert got.parent.is_dir() and got.parent != tmp_path / "p"


def test_records_outside_the_workspace_root_are_not_written_to(tmp_path, monkeypatch):
    root, outside = tmp_path / "root", tmp_path / "outside"
    root.mkdir()
    dr.Project(outside, "o").index.mkdir(parents=True)
    (outside / "o.kicad_sch").write_text("(kicad_sch)")
    board = root / "x.kicad_pcb"
    board.write_text("(kicad_pcb)")
    (root / "x.kicad_mcp.origin.json").write_text(
        json.dumps({"schematic": "../outside/o.kicad_sch"}))
    assert outside in rf.report_path(board, "drc").parents
    monkeypatch.setenv(WORKSPACE, str(root))
    assert outside not in rf.report_path(board, "drc").parents


def test_local_settings_are_put_back_and_a_new_file_is_removed(tmp_path):
    old, new = tmp_path / "a.kicad_prl", tmp_path / "b.kicad_prl"
    old.write_text("mine")
    with pytest.raises(RuntimeError), rf.no_local_settings(
            tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_sch", None):
        old.write_text("KiCad's")
        new.write_text("KiCad's")
        raise RuntimeError
    assert old.read_text() == "mine" and not new.exists()


def test_local_settings_that_cannot_be_read_are_left_alone(tmp_path, monkeypatch):
    """A ``.kicad_prl`` that is there and unreadable is not "absent": it must not be
    deleted when the block ends (deleting needs only the folder's permission)."""
    from pathlib import Path

    from silkrein.core import report_folder

    prl = tmp_path / "b.kicad_prl"
    prl.write_text("{}")
    real = Path.read_bytes

    def denied(self):
        if self == prl:
            raise PermissionError(13, "Permission denied", str(self))
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", denied)
    with report_folder.no_local_settings(tmp_path / "b.kicad_pcb"):
        pass
    assert prl.exists()

    monkeypatch.undo()
    gone = tmp_path / "c.kicad_prl"
    with report_folder.no_local_settings(tmp_path / "c.kicad_pcb"):
        gone.write_text("{}")          # as kicad-cli does where there was none
    assert not gone.exists()

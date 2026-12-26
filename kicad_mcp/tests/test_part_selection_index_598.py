"""#598 — the part selection record (#597) in the design-record index (#471)."""
from __future__ import annotations

import hashlib
import json
import shutil

import pytest
from silkrein.analysis import design_records as dr
from silkrein.parts.footprints.compare import selection as S
from silkrein.parts.footprints.compare.surface import compare_parts
from silkrein.server.tools import authoring, core
from silkrein.server.tools.design_records import check_design_records, record_design_change
from silkrein.server.tools.part_selection import record_part_selection

from tests._compare_parts import TABLES, amps, spec

WHO = "sourcing agent, on the rule 'cheapest that meets'"
needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")


@pytest.fixture
def saved(tmp_path):
    return compare_parts(spec(), amps(), out_dir=tmp_path / "cmp", name="amps",
                         electrical_characteristics=str(TABLES))["files"]["json"]


@pytest.fixture
def project(tmp_path) -> dr.Project:
    (tmp_path / "board").mkdir()
    return dr.Project(tmp_path / "board", "amp")


@pytest.fixture
def design(monkeypatch):
    """What the schematic holds, without KiCad: ``design(U3="TLV9001")``."""
    def holds(**mpns):
        found = {"components": [{"ref": r, "properties": {"MPN": m} if m else {}}
                                for r, m in mpns.items()]}
        monkeypatch.setattr(S, "describe_project", lambda _path: found)
    return holds


def record(saved, project, chosen="TLV9001", **kw) -> dict:
    res = record_part_selection(saved, chosen, str(project.home / "amp.kicad_pro"),
                                kw.pop("refs", ["U3"]), WHO, **kw)
    assert res["ok"], res
    return res


def check(project) -> dict:
    return check_design_records(str(project.home / f"{project.stem}.kicad_pro"))


def test_a_recorded_selection_is_in_the_index(saved, project, design):
    res = record(saved, project)
    entry = dr.read_index(project)[0]["part_selection.U3"]
    assert (entry["kind"], entry["hash_of"], entry["written_by"]) == (
        "intent", "bytes", "record_part_selection")
    assert entry["path"] == "amp.part_selection.U3.json"
    assert entry["sha256"] == res["index_entry"]["sha256"]
    assert res["design_records"]["updated"] == ["part_selection.U3"]
    [row] = dr.read_changes(project)[0][res["design_records"]["change"]]["records"]
    assert (row["record"], row["before"], row["after"]) == (
        "part_selection.U3", None, entry["sha256"])
    design(U3="TLV9001")
    got = check(project)
    assert got["ok"] is True
    assert got["part_selections"]["checked"] == 1


def test_a_replaced_selection_leaves_a_change_with_both_hashes(saved, project):
    first = record(saved, project)["index_entry"]["sha256"]
    res = record(saved, project, "TLV9062", reason="Two channels", replace=True)
    [row] = dr.read_changes(project)[0][res["design_records"]["change"]]["records"]
    assert (row["before"], row["after"]) == (first, res["index_entry"]["sha256"])


@pytest.mark.parametrize(("parts", "status"), [
    ({"U3": "OPA333"}, "changed"), ({"U4": "TLV9001"}, "missing"), ({"U3": None}, "unknown")])
def test_a_design_that_left_the_chosen_part_is_not_ok(saved, project, design, parts, status):
    record(saved, project)
    design(**parts)
    got = check(project)
    assert got["ok"] is False
    assert got["drift"] == got["stale"] == got["problems"] == []    # the record itself is fine
    assert [p["status"] for p in got["part_selections"]["parts"]] == [status]


def test_a_design_that_cannot_be_read_is_said_and_is_no_pass(saved, project):
    record(saved, project)                                          # no schematic yet
    got = check(project)
    assert got["ok"] is False
    assert "nothing was checked" in got["part_selections"]["error"]


def test_an_edited_and_a_deleted_record_are_drift(saved, project, design):
    path = record(saved, project)["path"]
    design(U3="TLV9001")
    with open(path, "a", encoding="utf-8") as f:
        f.write("\n")
    assert [(r["record"], r["state"]) for r in check(project)["drift"]] == [
        ("part_selection.U3", "modified")]
    (project.home / "amp.part_selection.U3.json").unlink()
    got = check(project)
    assert [r["state"] for r in got["drift"]] == ["missing"]
    assert got["part_selections"]["ok"] is False


def test_a_record_nobody_entered_is_shown_until_it_is_named(saved, project, design):
    record(saved, project)
    design(U3="TLV9001", U7="TLV9062")
    # the library function writes the file and no entry
    S.record_selection(saved, "TLV9062", project_path=project.home / "amp.kicad_pro",
                       refs=["U7"], decided_by=WHO, reason="Two channels")
    # another project's record in the same folder is not this one's
    (project.home / "amp2.part_selection.U1.json").write_text("{}")
    got = check(project)
    assert [(r["record"], r["state"]) for r in got["drift"]] == [
        ("part_selection.U7", "not_indexed")]
    record_design_change(str(project.home / "amp.kicad_pro"), "U7 chosen in a script",
                         records=["part_selection.U7"])
    got = check(project)
    assert got["ok"] is True
    assert got["part_selections"]["checked"] == 2


def test_a_record_kept_elsewhere_is_said_not_to_be_compared(saved, project, design, tmp_path):
    record(saved, project)
    design(U3="TLV9001")
    away = tmp_path / "away.json"
    shutil.copy(project.home / "amp.part_selection.U3.json", away)
    record_design_change(str(project.home / "amp.kicad_pro"), "One more",
                         record_files={"part_selection.U9": str(away)})
    got = check(project)
    assert got["ok"] is False
    assert "part_selection.U9 is kept in" in got["part_selections"]["messages"][0]


def test_a_refused_selection_starts_no_index(saved, project):
    res = record_part_selection(saved, "OPA333", str(project.home / "amp.kicad_pro"), ["U3"], WHO)
    assert res["ok"] is False
    assert not list(project.home.iterdir())


def test_an_index_that_cannot_be_written_does_not_lose_the_choice(saved, project):
    project.root.write_text("a file where the directory goes")
    res = record(saved, project)
    assert json.loads((project.home / "amp.part_selection.U3.json").read_text())["slot"] == "U3"
    assert res["design_records"]["recorded"] is False
    assert res["design_records"]["reason"]


def test_a_project_without_a_selection_reads_no_schematic(project, monkeypatch):
    def never(_path):
        raise AssertionError
    monkeypatch.setattr(S, "describe_project", never)
    (project.home / "amp.constraints.json").write_text("{}")
    record_design_change(str(project.home / "amp.kicad_pro"), "Start", records=["constraints"])
    got = check(project)
    assert got["ok"] is True
    assert "part_selections" not in got


def _board(mpn: str) -> dict:
    def part(ref, value, **props):
        return {"ref": ref, "value": value, "footprint": "Resistor_SMD:R_0402_1005Metric",
                "symbol": "Device:R", "properties": props}
    return {"parts": [part("R1", "10k", MPN=mpn), part("R2", "10k")],
            "nets": [{"name": "VCC", "nodes": [["R1", "1"]]},
                     {"name": "MID", "nodes": [["R1", "2"], ["R2", "1"]]},
                     {"name": "GND", "nodes": [["R2", "2"]]}],
            "board": {"layers": 2, "fab_profile": "jlcpcb", "size_mm": [30, 20]}}


@needs_kicad
def test_choice_build_and_check_on_a_real_project(saved, project):
    pro = str(project.home / "amp.kicad_pro")
    record(saved, project, refs=["R1"])             # chosen before anything was built
    authoring.build_project(_board("TLV9001"), str(project.home), "amp")
    core.verify(pro)
    got = check(project)
    assert got["ok"] is True, got
    assert got["part_selections"]["parts"][0]["status"] == "unchanged"
    authoring.build_project(_board("OPA333"), str(project.home), "amp")
    got = check(project)
    assert got["part_selections"]["changed"] == ["R1"]
    assert got["ok"] is False


# --- a selection the index cannot name, or names wrongly --------------------------

def _entry_file(project, slot="U3"):
    return project.index / f"part_selection.{slot}.json"


@pytest.mark.parametrize("broken", [True, False])
def test_a_selection_is_checked_whatever_became_of_its_entry(saved, project, design, broken):
    record(saved, project)
    design(U3="OPA333")
    if broken:
        _entry_file(project).write_text("{corrupt")
    else:
        _entry_file(project).unlink()
    got = check(project)
    assert got["ok"] is False
    assert [p["status"] for p in got["part_selections"]["parts"]] == ["changed"]


def test_a_broken_entry_of_a_selection_that_is_gone_is_still_checked(saved, project, design):
    record(saved, project)
    design(U3="TLV9001")
    _entry_file(project).write_text("{corrupt")
    (project.home / "amp.part_selection.U3.json").unlink()
    got = check(project)
    assert got["ok"] is False and "part_selections" in got


def test_a_renamed_project_compares_its_selections_and_says_so(saved, project, design):
    record(saved, project)
    for path in list(project.home.iterdir()):
        path.rename(path.with_name(path.name.replace("amp", "psu", 1)))
    design(U3="TLV9001")
    got = check(dr.Project(project.home, "psu"))
    assert got["ok"] is False                                   # the entry has the old name
    sel = got["part_selections"]
    assert [p["status"] for p in sel["parts"]] == ["unchanged"]
    [said] = [m for m in sel["messages"] if "part_selection.U3" in m]
    assert "amp.part_selection.U3.json, which is not there" in said
    assert "psu.part_selection.U3.json was compared" in said
    assert "not compared" not in json.dumps(sel)
    record_design_change(str(project.home / "psu.kicad_pro"), "Renamed",
                         record_files={"part_selection.U3": str(     # as the message says
                             project.home / "psu.part_selection.U3.json")})
    assert check(dr.Project(project.home, "psu"))["ok"] is True


def test_an_index_that_names_a_file_outside_the_workspace_is_not_used(
        saved, project, monkeypatch, tmp_path):
    record(saved, project)
    away = tmp_path / "outside.json"
    away.write_text("{}")
    entry = json.loads(_entry_file(project).read_text())
    _entry_file(project).write_text(json.dumps({**entry, "path": str(away)}))
    for f in tmp_path.glob("cmp/*"):
        shutil.copy(f, project.home / f.name)
    monkeypatch.setenv("KICAD_MCP_WORKSPACE_ROOT", str(project.home))
    res = record(str(project.home / "amps.json"), project, "TLV9062", reason="Two channels",
                 replace=True)
    assert res["design_records"]["recorded"] is False
    assert "outside" in res["design_records"]["reason"]
    assert json.loads(_entry_file(project).read_text())["path"] == str(away)    # left as it was


def test_an_index_that_could_not_be_read_at_the_start_is_not_written(
        saved, project, monkeypatch):
    from silkrein.server import design_record_hooks as hooks

    def fails(_project):
        msg = "no space"
        raise OSError(msg)
    monkeypatch.setattr(hooks.dr, "snapshot", fails)
    res = record(saved, project)
    assert res["design_records"] == {"recorded": False, "reason": "OSError: no space"}
    assert not project.index.exists()


def test_a_replaced_file_without_an_entry_leaves_its_old_hash_in_the_change(saved, project):
    S.record_selection(saved, "TLV9001", project_path=project.home / "amp.kicad_pro",
                       refs=["U3"], decided_by=WHO)             # the library: no entry
    old = (project.home / "amp.part_selection.U3.json").read_bytes()
    res = record(saved, project, "TLV9062", reason="Two channels", replace=True)
    [row] = dr.read_changes(project)[0][res["design_records"]["change"]]["records"]
    assert row["before"] == hashlib.sha256(old).hexdigest() != row["after"]

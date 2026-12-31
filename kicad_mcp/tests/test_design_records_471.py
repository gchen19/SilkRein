"""#471 — the design-record index: one entry per record, one file per change, and a
checker that says where they and the disk disagree.

The first half needs no KiCad: the store, two writers racing, drift, staleness and the
change records, on a project made of small files. The second half builds and verifies a
real one through the MCP tools.
"""
from __future__ import annotations

import asyncio
import json
import multiprocessing
import shutil
from pathlib import Path

import pytest
from silkrein.analysis import design_records as dr
from silkrein.server import design_record_hooks as hooks
from silkrein.server.tools import authoring, core
from silkrein.server.tools import design_records as tools

needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")

CONSTRAINTS = '{"version": 1, "fixed": []}'


@pytest.fixture
def project(tmp_path) -> dr.Project:
    """A project with rules and constraints on disk, and an index that knows both."""
    p = dr.Project(tmp_path, "demo")
    (tmp_path / "demo.kicad_pro").write_text('{"erc": {"rule_severities": {"a": "error"}}}')
    (tmp_path / "demo.constraints.json").write_text(CONSTRAINTS)
    _index(p, "project_rules", "constraints")
    return p


def _index(p: dr.Project, *names: str) -> None:
    for name in names:
        dr.put_entry(p, dr.entry(p, name, path=p.conventional(name), written_by="test"))


def _names(rows) -> dict[str, str]:
    return {r["record"]: r["state"] for r in rows}


def _files(folder: Path) -> dict[str, bytes]:
    return {str(f.relative_to(folder)): f.read_bytes()
            for f in sorted(folder.rglob("*")) if f.is_file()}


# --- the store ------------------------------------------------------------------

def test_an_entry_points_and_hashes_and_holds_no_content(project):
    doc = json.loads((project.index / "constraints.json").read_text())
    assert doc["schema"] == "kicad_mcp.design_record/1"
    assert doc["path"] == "demo.constraints.json"           # relative: the project can move
    assert doc["written_by"] == "test" and doc["recorded_at"]
    assert "fixed" not in json.dumps(doc)


def test_updating_one_entry_leaves_every_other_file_alone(project):
    before = _files(project.root)
    (project.home / "demo.constraints.json").write_text('{"version": 1, "fixed": [1]}')
    _index(project, "constraints")
    changed = {k for k, v in _files(project.root).items() if before.get(k) != v}
    assert changed == {"index/constraints.json"}


def test_an_entry_that_would_say_the_same_is_not_rewritten(project):
    before = _files(project.root)
    new = dr.entry(project, "constraints", path=project.conventional("constraints"),
                   written_by="another tool")
    assert dr.put_entry(project, new) is False
    assert _files(project.root) == before


def _race(home: str, record: str, n: int, barrier) -> None:
    p = dr.Project(Path(home), "demo")
    barrier.wait()
    for i in range(n):
        dr.put_entry(p, dr.entry(p, record, path=None, written_by=f"{record} {i}",
                                 sha256=f"{i:064d}"))
        dr.add_change(p, tool=record, request=None, records=[
            {"record": record, "path": None, "before": None, "after": f"{i:064d}"}])


def _run_race(home: Path, records: list[str], n: int) -> list[dict]:
    """One process per record name; returns every problem a reader saw meanwhile."""
    ctx = multiprocessing.get_context("spawn")
    barrier = ctx.Barrier(len(records) + 1)
    procs = [ctx.Process(target=_race, args=(str(home), r, n, barrier)) for r in records]
    for proc in procs:
        proc.start()
    barrier.wait(timeout=60)
    seen: list[dict] = []
    p = dr.Project(home, "demo")
    while any(proc.is_alive() for proc in procs):
        seen += dr.read_index(p)[1]
    for proc in procs:
        proc.join()
        assert proc.exitcode == 0
    return seen


def test_two_writers_racing_on_two_records_lose_nothing(tmp_path):
    n = 150
    assert _run_race(tmp_path, ["alpha", "beta"], n) == []
    p = dr.Project(tmp_path, "demo")
    entries, problems = dr.read_index(p)
    assert problems == []
    assert {k: e["sha256"] for k, e in entries.items()} == {
        "alpha": f"{n - 1:064d}", "beta": f"{n - 1:064d}"}
    changes, problems = dr.read_changes(p)
    assert problems == [] and len(changes) == 2 * n         # every append is there
    assert not list(p.root.rglob("*.tmp"))


def test_two_writers_racing_on_one_record_never_leave_half_an_entry(tmp_path):
    assert _run_race(tmp_path, ["alpha", "alpha"], 150) == []
    entries, problems = dr.read_index(dr.Project(tmp_path, "demo"))
    assert problems == [] and entries["alpha"]["sha256"] == f"{149:064d}"


# --- drift ------------------------------------------------------------------------

def test_a_project_that_agrees_is_ok_and_checking_writes_nothing(project):
    before = _files(project.home)
    got = tools.check_design_records(str(project.home / "demo.kicad_pro"))
    assert got["ok"] and got["drift"] == got["stale"] == got["problems"] == []
    assert got["no_result"] == ["build", "erc", "drc"]      # ok says nothing about them
    assert _files(project.home) == before


def test_modified_missing_and_not_indexed_are_told_apart(project):
    (project.home / "demo.constraints.json").write_text("{}")
    (project.home / "demo.kicad_pro").unlink()
    (project.home / "demo.kicad_dru").write_text("(version 1)")
    got = dr.check(project)
    assert not got["ok"]
    assert _names(got["drift"]) == {"constraints": "modified", "project_rules": "missing",
                                    "custom_rules": "not_indexed"}


def test_what_kicad_rewrites_in_the_project_file_is_not_drift(project):
    pro = project.home / "demo.kicad_pro"
    doc = json.loads(pro.read_text())
    pro.write_text(json.dumps({**doc, "text_variables": {"A": "1"}}))
    assert dr.check(project)["ok"]
    pro.write_text(json.dumps({"erc": {"rule_severities": {"a": "ignore"}}}))
    assert _names(dr.check(project)["drift"]) == {"project_rules": "modified"}


def test_a_changed_fab_floor_is_drift(project, monkeypatch):
    dr.put_entry(project, dr.entry(
        project, "fab_profile", path=None, written_by="t", value="jlcpcb_2layer",
        sha256=dr.fab_profile_sha256("jlcpcb_2layer")))
    assert dr.check(project)["ok"]
    monkeypatch.setattr(dr, "fab_profile_sha256", lambda _key: "0" * 64)
    assert _names(dr.check(project)["drift"]) == {"fab_profile": "modified"}


@pytest.mark.parametrize("text", [
    "{", "[]", '{"schema": "other/1"}',
    '{"schema": "kicad_mcp.design_record/1", "record": "lock"}',
    ('{"schema": "kicad_mcp.design_record/1", "record": "constraints", "kind": "result",'
     ' "path": null, "sha256": null, "hash_of": "bytes", "computed_from": {"design": 3}}')])
def test_a_damaged_entry_is_a_problem_and_the_rest_is_still_checked(project, text):
    (project.index / "constraints.json").write_text(text)
    got = dr.check(project)
    assert not got["ok"]
    assert [p["file"] for p in got["problems"]] == ["index/constraints.json"]
    assert _names(got["records"]) == {"project_rules": "match"}


def test_a_project_with_no_index_is_not_ok(tmp_path):
    (tmp_path / "demo.kicad_pro").write_text("{}")
    got = tools.check_design_records(str(tmp_path / "demo.kicad_pro"))
    assert (got["ok"], got["indexed"]) == (False, False) and got["reason"]
    assert [f.name for f in tmp_path.iterdir()] == ["demo.kicad_pro"]


# --- staleness --------------------------------------------------------------------

def _build_entry(p: dr.Project, **used) -> dict:
    return dr.entry(p, "build", path=None, written_by="build_project", outcome={"ok": True},
                    computed_from={"records": used})


def test_a_build_is_stale_when_a_record_it_used_changes_or_appears(project):
    entries = dr.read_index(project)[0]
    dr.put_entry(project, _build_entry(
        project, constraints=entries["constraints"]["sha256"], custom_rules=None))
    assert dr.check(project)["stale"] == []
    (project.home / "demo.constraints.json").write_text("{}")
    (project.home / "demo.kicad_dru").write_text("(version 1)")
    (stale,) = dr.check(project)["stale"]
    assert stale["written_by"] == "build_project"
    assert [p["record"] for p in stale["problems"]] == ["constraints", "custom_rules"]


# --- change records ---------------------------------------------------------------

def test_a_change_says_what_was_asked_and_what_it_changed(project):
    before = dr.read_index(project)[0]["constraints"]["sha256"]
    (project.home / "demo.constraints.json").write_text("{}")
    got = tools.record_design_change(str(project.home / "demo.kicad_pro"),
                                     "Free the USB connector", records=["constraints"])
    doc = json.loads((project.changes / f"{got['change']}.json").read_text())
    assert doc["schema"] == "kicad_mcp.design_change/1"
    assert doc["request"] == "Free the USB connector"
    (row,) = doc["records"]
    assert (row["record"], row["before"]) == ("constraints", before)
    assert row["after"] == dr.read_index(project)[0]["constraints"]["sha256"] != before
    assert dr.check(project)["ok"]


def test_changes_are_appended_and_never_edited(project):
    path = str(project.home / "demo.kicad_pro")
    tools.record_design_change(path, "one")
    first = _files(project.changes)
    tools.record_design_change(path, "two")
    after = _files(project.changes)
    assert len(after) == 2 and first.items() <= after.items()


def test_a_request_covers_the_changes_tools_wrote(project):
    def tool_change(before, after):
        return dr.add_change(project, tool="build_project", request=None, records=[
            {"record": "spec", "path": None, "before": before, "after": after}])
    ids = [tool_change("a", "b"), tool_change("b", "c")]
    assert dr.check(project)["changes"]["without_request"] == ids
    got = dr.record_request(project, "Swap the regulator", covers=ids)
    assert got["records"] == [{"record": "spec", "path": None, "before": "a", "after": "c"}]
    assert dr.check(project)["changes"] == {"count": 3, "without_request": []}


def test_a_result_cannot_be_asserted(project):
    with pytest.raises(ValueError, match="is a result"):
        dr.record_request(project, "ship it", records=["drc"])


@pytest.mark.parametrize(("kwargs", "why"), [
    ({"request": " "}, "what was asked"),
    ({"request": "x", "covers": ["nope"]}, "no change record"),
    ({"request": "x", "records": ["constraints", "custom_rules"]}, "no file was found"),
    ({"request": "x", "files": {"constraints": Path("absent.json")}}, "no such file"),
    ({"request": "x", "files": {"../up": Path(__file__)}}, "record name")])
def test_a_bad_call_writes_nothing(project, kwargs, why):
    (project.home / "demo.constraints.json").write_text("{}")
    before = _files(project.home)
    with pytest.raises((ValueError, FileNotFoundError), match=why):
        dr.record_request(project, **kwargs)
    assert _files(project.home) == before


def test_a_deleted_record_loses_its_entry_when_somebody_says_so(project):
    (project.home / "demo.constraints.json").unlink()
    got = dr.record_request(project, "No fixed parts any more", records=["constraints"])
    assert got["records"][0]["after"] is None
    assert dr.check(project)["ok"]


def test_a_record_kept_under_another_name_is_pointed_to(project):
    spec = project.home / "board.spec.json"
    spec.write_text(json.dumps({"parts": [], "nets": []}, indent=4))
    tools.record_design_change(str(project.home / "demo.kicad_pro"), "Keep the spec",
                               record_files={"spec": str(spec)})
    ent = dr.read_index(project)[0]["spec"]
    assert ent["path"] == "board.spec.json"
    assert ent["sha256"] == dr.spec_sha256({"nets": [], "parts": []})   # layout is no change


def test_an_entry_pointing_outside_the_workspace_is_refused(project, monkeypatch):
    outside = project.home / "other"
    outside.mkdir()
    entry = dr.read_index(project)[0]["constraints"]
    dr._write_json(project.index / "constraints.json",
                   {**entry, "path": str(outside.parent.parent / "secret.json")})
    path = str(project.home / "demo.kicad_pro")
    monkeypatch.setenv("KICAD_MCP_WORKSPACE_ROOT", str(project.home))
    with pytest.raises(ValueError, match="escapes"):
        tools.check_design_records(path)


# --- the wired tools ----------------------------------------------------------------

def _spec(r2: str = "10k") -> dict:
    fp = "Resistor_SMD:R_0402_1005Metric"
    return {"parts": [{"ref": "R1", "value": "10k", "footprint": fp, "symbol": "Device:R"},
                      {"ref": "R2", "value": r2, "footprint": fp, "symbol": "Device:R"}],
            "nets": [{"name": "VCC", "nodes": [["R1", "1"]]},
                     {"name": "MID", "nodes": [["R1", "2"], ["R2", "1"]]},
                     {"name": "GND", "nodes": [["R2", "2"]]}],
            "board": {"layers": 2, "fab_profile": "jlcpcb", "size_mm": [30, 20]}}


@pytest.fixture(scope="module")
def _built(tmp_path_factory):
    out = tmp_path_factory.mktemp("built")
    result = authoring.build_project(_spec(), str(out), "demo")
    checked = core.verify(str(out / "demo.kicad_pro"))
    return out, result, checked


@pytest.fixture
def built(_built, tmp_path):
    """``(project, build result, verify result)`` on a copy of the built bundle."""
    out, result, checked = _built
    shutil.copytree(out, tmp_path / "p")
    return dr.Project(tmp_path / "p", "demo"), result, checked


@needs_kicad
def test_build_and_verify_index_what_they_wrote(built):
    p, result, checked = built
    entries, problems = dr.read_index(p)
    assert problems == []
    assert {n: e["written_by"] for n, e in entries.items()} == {
        **dict.fromkeys(["spec", "fab_profile", "project_rules", "custom_rules", "lock",
                         "schematic", "build"], "build_project"), "erc": "verify", "drc": "verify"}
    assert entries["fab_profile"]["value"] == "jlcpcb_2layer"       # as the build resolved it
    assert entries["drc"]["outcome"]["errors"] == 0
    assert checked["design_records"]["updated"] == ["erc", "drc"]
    (change,) = dr.read_changes(p)[0].values()
    assert change["id"] == result["design_records"]["change"] and change["request"] is None
    got = dr.check(p)                       # on a COPY: no pointer names the first directory
    assert got["ok"] and got["no_result"] == []


@needs_kicad
def test_a_verdict_goes_stale_with_the_design_it_graded(built):
    p, _result, _checked = built
    board = p.home / "demo.kicad_pcb"
    board.write_text(board.read_text() + "\n")
    got = dr.check(p)
    assert not got["ok"] and got["drift"] == []
    (stale,) = got["stale"]
    assert stale["record"] == "drc"                       # the sheet's ERC still holds
    assert stale["problems"][0]["design_file"] == "demo.kicad_pcb"
    change = dr.record_request(p, "nudge U1")
    assert change["checks_not_current"] == ["drc"]


@needs_kicad
def test_a_rebuild_records_the_spec_change_and_stales_the_checks(built):
    p, _result, _checked = built
    out = authoring.build_project(_spec("22k"), str(p.home), "demo")["design_records"]
    rows = {r["record"]: r for r in dr.read_changes(p)[0][out["change"]]["records"]}
    assert rows["spec"]["before"] == dr.spec_sha256(_spec())
    assert rows["spec"]["after"] == dr.spec_sha256(_spec("22k"))
    assert "fab_profile" not in rows and "project_rules" not in rows
    assert {s["record"] for s in dr.check(p)["stale"]} == {"erc", "drc"}
    core.verify(str(p.home / "demo.kicad_pro"))
    assert dr.check(p)["ok"]


@needs_kicad
def test_an_unannounced_edit_a_rebuild_overwrites_is_in_the_change(built):
    p, _result, _checked = built
    pro = p.home / "demo.kicad_pro"          # a rebuild keeps what is added to the .kicad_dru
    was = dr.read_index(p)[0]["project_rules"]["sha256"]
    doc = json.loads(pro.read_text())
    doc["board"]["design_settings"]["rules"]["min_clearance"] = 0.01
    pro.write_text(json.dumps(doc))
    out = authoring.build_project(_spec(), str(p.home), "demo")["design_records"]
    (row,) = dr.read_changes(p)[0][out["change"]]["records"]
    assert row["record"] == "project_rules" and row["before"] == row["after"] == was
    assert row["on_disk_before"] not in (None, was)


@needs_kicad
def test_a_kept_spec_that_was_edited_and_not_rebuilt_stales_the_build(built):
    p, _result, _checked = built
    kept = p.home / "demo.spec.json"
    kept.write_text(json.dumps(_spec()))
    dr.record_request(p, "Keep the spec", files={"spec": kept})
    assert dr.check(p)["ok"]
    kept.write_text(json.dumps(_spec("47k")))
    got = dr.check(p)
    assert _names(got["drift"]) == {"spec": "modified"}
    assert [s["record"] for s in got["stale"]] == ["build"]
    authoring.build_project(_spec("47k"), str(p.home), "demo")
    assert dr.read_index(p)[0]["spec"]["path"] == "demo.spec.json"      # still pointed to
    assert dr.check(p)["drift"] == []


@needs_kicad
def test_the_summary_build_result_is_pointed_to(tmp_path):
    authoring.build_project(_spec(), str(tmp_path), "demo", max_rows=5)
    ent = dr.read_index(dr.Project(tmp_path, "demo"))[0]["build"]
    assert ent["path"] == "demo.build_result.json" and ent["sha256"]


@needs_kicad
def test_a_routed_copy_is_verified_into_its_origins_index(built):
    from silkrein.core import schematic
    p, _result, _checked = built
    for suffix in (".kicad_pcb", ".kicad_pro", ".kicad_dru"):
        shutil.copy(p.home / f"demo{suffix}", p.home / f"demo_routed{suffix}")
    (p.home / f"demo_routed{schematic.ORIGIN_RECORD_SUFFIX}").write_text(
        json.dumps({"schematic": "demo.kicad_sch"}))
    core.verify(str(p.home / "demo_routed.kicad_pcb"))
    assert dr.read_index(p)[0]["drc"]["path"] == (
        "demo.kicad_mcp.records/reports/demo_routed.drc.json")
    assert not (p.home / "demo_routed.kicad_mcp.records").exists()


@needs_kicad
def test_verify_starts_no_index(built):
    p, _result, _checked = built
    shutil.rmtree(p.root)
    assert "design_records" not in core.verify(str(p.home / "demo.kicad_pro"))
    assert not p.root.exists()


def test_a_build_that_left_no_project_file_indexes_nothing(tmp_path):
    def build_project(spec, out_dir, project_name="project"):
        return {"ok": False, "refused": True, "files": {}}
    got = hooks.indexes_build(build_project)({}, str(tmp_path))
    assert "design_records" not in got and not list(tmp_path.iterdir())


def test_an_index_that_cannot_be_written_does_not_fail_the_build(tmp_path):
    def build_project(spec, out_dir, project_name="project"):
        pro = Path(out_dir) / "project.kicad_pro"
        pro.write_text("{}")
        return {"ok": True, "files": {"pro": str(pro)}}
    (tmp_path / "project.kicad_mcp.records").write_text("a file where the directory goes")
    got = hooks.indexes_build(build_project)({"parts": []}, str(tmp_path))
    assert got["ok"] and got["design_records"]["recorded"] is False


def test_an_index_that_fails_in_any_way_returns_the_result_of_the_build(tmp_path, monkeypatch):
    """#1174: only ``OSError`` and ``ValueError`` were caught, and any other error stood in
    the place of the answer."""
    made = {"ok": False, "refused": True, "reason": "two nets are one",
            "files": {"pro": str(tmp_path / "project.kicad_pro")}}

    def build_project(spec, out_dir, project_name="project"):
        Path(made["files"]["pro"]).write_text("{}")
        return dict(made)

    def broken(*_args):
        return {}["seeded"]

    for step in ("_start_build", "_finish_build"):
        with monkeypatch.context() as m:
            m.setattr(hooks, step, broken)
            got = hooks.indexes_build(build_project)({"parts": []}, str(tmp_path))
        note = got.pop("design_records")
        assert note == {"recorded": False, "reason": "KeyError: 'seeded'"}
        assert got == made


def _one_name_twice() -> dict:
    """Two sheets, and two nets that KiCad reads as one name: refused once it is written."""
    fp = "Resistor_SMD:R_0402_1005Metric"
    return {"parts": [{"ref": f"R{i}", "value": "10k", "footprint": fp, "symbol": "Device:R",
                       "sheet": "A" if i < 3 else "B"} for i in range(1, 5)],
            "nets": [{"name": "P/0", "nodes": [["R1", "1"], ["R3", "1"]]},
                     {"name": "P{slash}0", "nodes": [["R2", "1"], ["R3", "2"]]},
                     {"name": "X", "nodes": [["R1", "2"], ["R4", "1"]]},
                     {"name": "Y", "nodes": [["R2", "2"], ["R4", "2"]]}]}


@needs_kicad
def test_a_refused_build_of_two_sheets_says_why_through_the_server(tmp_path):
    """#1174: the client got ``AttributeError`` for it."""
    from silkrein.server import server
    r = asyncio.run(server.mcp._tool_manager.call_tool("build_project", {
        "spec": _one_name_twice(), "out_dir": str(tmp_path), "project_name": "demo"}))
    assert r["ok"] is False
    assert r["refused"] is True, r
    why = r["error"]["message"]
    assert all(name in why for name in ("P/0", "P{slash}0", "R1.1", "R2.1")), why
    # and the build is in the index: every sheet and lock it left
    assert "reason" not in r["design_records"], r["design_records"]
    entries, problems = dr.read_index(dr.Project(tmp_path, "demo"))
    assert problems == []
    assert entries["build"]["outcome"]["ok"] is False
    left = {e["path"] for n, e in entries.items() if n.startswith(("schematic", "lock"))}
    assert {Path(p).name for p in left} == {
        f.name for f in tmp_path.iterdir() if f.name.endswith((".kicad_sch", ".lock.json"))}

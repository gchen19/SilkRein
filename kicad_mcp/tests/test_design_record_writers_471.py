"""#471 — every tool that writes a design record keeps its index entry.

For each wired tool: its entry appears, the entry changes when the record does, and
``check_design_records`` then reports no drift. The routers and the field solver are not
installed here, so their engines are stubbed at the seam the tool calls; everything else
(the schematic edits, the fab package, the reviews, the traces) runs for real.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
from pathlib import Path

import pytest
from silkrein.analysis import design_records as dr
from silkrein.core.cli import KiCadCli
from silkrein.server import design_record_writers as writers
from silkrein.server.tools import (
    analysis,
    authoring,
    core,
    fab,
    placement,
    placement_plan,
    routing,
    schematic_circuit,
    signal_integrity,
    synthesis,
    traceability,
)
from silkrein.server.tools import design_records as tools

from ._isolation_two_domain_snapshot import two_domain_spec
from .test_antenna_rules import _board as antenna_board
from .test_authoring_hierarchical import TWO_STAGE_DIVIDER
from .test_design_records_471 import _spec

needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")


@pytest.fixture(scope="module")
def _built(tmp_path_factory):
    out = tmp_path_factory.mktemp("built")
    authoring.build_project(_spec(), str(out), "demo")
    core.verify(str(out / "demo.kicad_pro"))
    return out


@pytest.fixture
def demo(_built, tmp_path) -> dr.Project:
    """A built and verified project whose index agrees with the disk."""
    shutil.copytree(_built, tmp_path / "p")
    p = dr.Project(tmp_path / "p", "demo")
    assert dr.check(p)["ok"]
    return p


def _index(p: dr.Project) -> dict[str, dict]:
    entries, problems = dr.read_index(p)
    assert problems == []
    return entries


def _checked(p: dr.Project, name: str = "demo.kicad_pro") -> dict:
    return tools.check_design_records(str(p.home / name))


def _stale(p: dr.Project) -> set[str]:
    return {s["record"] for s in _checked(p)["stale"]}


def _own_index(home: Path, stem: str = "demo", **files: str) -> dr.Project:
    """An index that exists and knows nothing yet, for a tool that needs no KiCad."""
    p = dr.Project(home, stem)
    p.index.mkdir(parents=True)
    for suffix, text in files.items():
        (home / f"{stem}.{suffix}").write_text(text)
    return p


# --- the schematic --------------------------------------------------------------------

@needs_kicad
def test_a_schematic_edit_after_a_build_is_recorded(demo):
    sch = str(demo.home / "demo.kicad_sch")
    built = _index(demo)["schematic"]
    assert built["written_by"] == "build_project" and built["path"] == "demo.kicad_sch"
    got = schematic_circuit.add_part(sch, "Device:C", 200, 150, value="100n")
    assert got["ok"], got
    entry = _index(demo)["schematic"]
    assert (entry["written_by"], got["design_records"]["updated"]) == ("add_part", ["schematic"])
    assert entry["sha256"] != built["sha256"]
    (row,) = dr.read_changes(demo)[0][got["design_records"]["change"]]["records"]
    assert (row["before"], row["after"]) == (built["sha256"], entry["sha256"])
    assert _checked(demo)["drift"] == []
    assert _stale(demo) == {"erc", "drc"}           # what graded the sheet before the edit


@needs_kicad
def test_a_build_after_a_schematic_edit_leaves_no_drift(demo):
    sch = str(demo.home / "demo.kicad_sch")
    assert schematic_circuit.add_part(sch, "Device:C", 200, 150)["ok"]
    edited = _index(demo)["schematic"]["sha256"]
    authoring.build_project(_spec(), str(demo.home), "demo")
    entry = _index(demo)["schematic"]
    assert entry["written_by"] == "build_project" and entry["sha256"] != edited
    assert _checked(demo)["drift"] == []


@needs_kicad
@pytest.mark.parametrize(("tool", "args"), [
    (authoring.move_symbol, {"ref": "R1", "dx_mm": 50.8}),
    (authoring.rotate_symbol, {"ref": "R1", "degrees": 90}),
    (authoring.mirror_symbol, {"ref": "R1", "axis": "y"}),
    (schematic_circuit.remove_part, {"ref": "R1"})])
def test_every_in_place_edit_is_recorded(demo, tool, args):
    got = tool(str(demo.home / "demo.kicad_sch"), **args)
    assert got["ok"] and got["written"], got
    assert _index(demo)["schematic"]["written_by"] == tool.__name__
    assert _checked(demo)["drift"] == []


@needs_kicad
def test_a_preview_a_refusal_and_a_copy_are_not_edits(demo, tmp_path):
    sch, before = str(demo.home / "demo.kicad_sch"), _index(demo)
    for got in (authoring.move_symbol(sch, "R1", 50.8, apply=False),
                authoring.move_symbol(sch, "R99", 50.8),
                authoring.move_symbol(sch, "R1", 50.8, out_path=str(tmp_path / "x.kicad_sch"))):
        assert "design_records" not in got
    assert _index(demo) == before


@needs_kicad
def test_an_edit_by_hand_shows_before_erc_grades_it(demo):
    sch = demo.home / "demo.kicad_sch"
    sch.write_text(sch.read_text() + "\n")
    assert [(d["record"], d["state"]) for d in _checked(demo)["drift"]] == [
        ("schematic", "modified")]


@needs_kicad
def test_a_sub_sheet_is_a_record_of_its_own(tmp_path):
    authoring.build_project(TWO_STAGE_DIVIDER, str(tmp_path), "two")
    p = dr.Project(tmp_path, "two")
    before = _index(p)
    assert {n for n in before if n.startswith("schematic")} == {
        "schematic", "schematic.stage_a", "schematic.stage_b"}
    shutil.copy(tmp_path / "two.kicad_pro", tmp_path / "two.routed.kicad_pro")
    got = authoring.move_symbol(str(tmp_path / "stage_a.kicad_sch"), "R1", 12.7)
    assert got["design_records"]["updated"] == ["schematic.stage_a"], got
    assert _index(p)["schematic"] == before["schematic"]
    assert _checked(p, "two.kicad_pro")["drift"] == []
    # one rename over two sheets is one change with two records
    got = schematic_circuit.rename_net(str(tmp_path / "two.kicad_sch"), "MID", "TAP")
    assert got["design_records"]["updated"] == ["schematic.stage_a", "schematic.stage_b"]
    assert _checked(p, "two.kicad_pro")["drift"] == []


# --- routing --------------------------------------------------------------------------

def _router(pcb_in, _backend, *, out_pcb, **_kw) -> dict:
    """A router that adds a track and grades its board the way the real one reports."""
    text = Path(pcb_in).read_text().rstrip()
    assert text.endswith(")")
    Path(out_pcb).write_text(text[:-1] + """
	(segment
		(start 1 1)
		(end 2 1)
		(width 0.25)
		(layer "F.Cu")
		(net 0)
		(uuid "00000000-0000-4000-8000-000000000471")
	)
)
""")
    for suffix in (".kicad_pro", ".kicad_dru"):
        src, dst = Path(pcb_in).with_suffix(suffix), Path(out_pcb).with_suffix(suffix)
        if src.is_file() and src != dst:
            shutil.copy(src, dst)
    return {"ok": True, "pcb_in": str(pcb_in), "pcb_out": str(out_pcb),
            "unconnected_after": 1, "drc_errors_by_type": {"clearance": 2}}


@pytest.fixture
def router(monkeypatch):
    monkeypatch.setattr(routing, "_autoroute", _router)


@needs_kicad
def test_autoroute_records_the_routed_board(demo, router):
    pcb = str(demo.home / "demo.kicad_pcb")
    got = routing.autoroute(pcb, cooperative=False)
    entry = _index(demo)["route"]
    assert got["design_records"]["updated"] == ["route"]
    assert (entry["path"], entry["written_by"]) == ("demo.routed.kicad_pcb", "autoroute")
    assert entry["outcome"] == {"ok": True, "drc_clean": False, "errors": 2, "unconnected": 1,
                                "engine": "freerouting"}
    assert "demo.kicad_pcb" in {f["path"] for f in entry["computed_from"]["design"]["files"]}
    assert _checked(demo)["ok"]
    core.verify(str(demo.home / "demo.routed.kicad_pcb"))
    assert _index(demo)["drc"]["path"] == (
        "demo.kicad_mcp.records/reports/demo.routed.drc.json")
    assert _checked(demo)["ok"]
    board = demo.home / "demo.kicad_pcb"
    board.write_text(board.read_text() + "\n")
    assert _stale(demo) == {"route"}                # routed from a board that changed


@needs_kicad
def test_a_chain_of_routing_steps_goes_stale_with_the_board_it_began_with(demo, router):
    routed = routing.autoroute(str(demo.home / "demo.kicad_pcb"), cooperative=False)["pcb_out"]
    first = _index(demo)["route"]
    got = routing.delete_tracks(routed, routed, layers=["F.Cu"], verify=False)
    assert got["total_removed"] == 1
    entry = _index(demo)["route"]
    assert got["design_records"]["updated"] == ["route"]
    assert entry["written_by"] == "delete_tracks" and entry["sha256"] != first["sha256"]
    assert _checked(demo)["ok"]
    board = demo.home / "demo.kicad_pcb"
    board.write_text(board.read_text() + "\n")
    assert _stale(demo) >= {"route"}


@needs_kicad
def test_a_board_under_another_name_still_finds_its_index(demo):
    pcb, bare = str(demo.home / "demo.kicad_pcb"), str(demo.home / "bare.kicad_pcb")
    got = routing.strip_tracks_and_vias(pcb, bare)
    assert Path(got["origin_record"]).is_file()
    assert _index(demo)["route"]["path"] == "bare.kicad_pcb"
    assert dr.project_of(bare).root.resolve() == demo.root.resolve()
    assert _checked(demo)["ok"] and _checked(demo, "bare.kicad_pcb")["ok"]


def _drc_beside_the_board(p: dr.Project) -> None:
    """The index as a routing step, or a ``verify`` before #872, left it: its DRC report is
    beside the board."""
    entry = _index(p)["drc"]
    beside = p.home / "demo.drc.json"
    shutil.copy2(p.resolve(entry["path"]), beside)
    dr.put_entry(p, {**entry, "path": p.stored(beside)})
    assert _checked(p)["ok"]


@needs_kicad
def test_a_drc_report_a_routing_step_overwrites_is_indexed_again(demo, monkeypatch):
    pcb = demo.home / "demo.kicad_pcb"
    _drc_beside_the_board(demo)

    def grades_in_place(pcb_in, *args, **kw):
        KiCadCli().drc(pcb_in, schematic_parity=False, rules_from=pcb_in)
        return _router(pcb_in, *args, **kw)
    monkeypatch.setattr(routing, "_autoroute", grades_in_place)
    routing.autoroute(str(pcb), cooperative=False, derived_rules=False)
    entry = _index(demo)["drc"]
    assert entry["written_by"] == "autoroute"
    assert entry["outcome"]["parity"] is None       # not run is not zero
    assert _checked(demo)["ok"]


@needs_kicad
def test_a_report_older_than_its_board_is_left_as_drift(demo, monkeypatch):
    _drc_beside_the_board(demo)

    def grades_then_writes(pcb_in, *_args, out_pcb, **_kw):
        KiCadCli().drc(pcb_in, schematic_parity=False, rules_from=pcb_in)
        # The board is unchanged, so this report differs from verify's only in KiCad's
        # "date", which counts seconds; and two quick writes can share an mtime (#732).
        report, board = Path(pcb_in).with_suffix(".drc.json"), Path(out_pcb)
        report.write_text(report.read_text() + "\n")
        board.write_text(board.read_text() + "\n")
        later = report.stat().st_mtime_ns + 1_000_000_000
        os.utime(board, ns=(later, later))
        return {"ok": True, "pcb_out": str(board)}
    monkeypatch.setattr(routing, "_autoroute", grades_then_writes)
    pcb = str(demo.home / "demo.kicad_pcb")
    got = routing.autoroute(pcb, out_pcb=pcb, cooperative=False, derived_rules=False)
    assert got["design_records"]["updated"] == ["route"]
    assert [d["record"] for d in _checked(demo)["drift"]] == ["drc"]


@needs_kicad
def test_a_pair_swapped_on_the_sheet_is_recorded(demo, monkeypatch):
    sch, before = demo.home / "demo.kicad_sch", _index(demo)["schematic"]

    def swaps(pcb_in, *, out_pcb, **_kw):
        sch.write_text(sch.read_text() + "\n")
        shutil.copy(pcb_in, out_pcb)
        return {"ok": True, "pcb_out": out_pcb}
    monkeypatch.setattr(routing, "_route_diff_pairs", swaps)
    got = routing.route_diff_pairs(
        str(demo.home / "demo.kicad_pcb"), out_pcb=str(demo.home / "demo.diff_routed.kicad_pcb"),
        schematic_dir=str(demo.home))
    assert got["design_records"]["updated"] == ["route", "schematic"]
    entry = _index(demo)["schematic"]
    assert entry["written_by"] == "route_diff_pairs" and entry["sha256"] != before["sha256"]
    assert _checked(demo)["drift"] == []


@needs_kicad
def test_a_router_that_left_no_board_records_none(demo, monkeypatch):
    monkeypatch.setattr(routing, "_autoroute", lambda *_a, **_k: {
        "ok": False, "stage": "backend", "reason": "no jar"})
    got = routing.autoroute(str(demo.home / "demo.kicad_pcb"), cooperative=False)
    assert "design_records" not in got and "route" not in _index(demo)


@needs_kicad
def test_route_feedback_records_an_improved_board_and_nothing_otherwise(demo, monkeypatch):
    from silkrein.layout.authoring.pcb import route_feedback
    moved = demo.home / "demo.route_refined.kicad_pcb"

    class _Result:
        out_pcb = None

        def to_dict(self):
            return {"available": True, "accepted": bool(self.out_pcb), "out_pcb": self.out_pcb}
    monkeypatch.setattr(route_feedback, "refine_pcb_by_routability", lambda *_a, **_k: _Result())
    pcb = str(demo.home / "demo.kicad_pcb")
    assert "design_records" not in placement.route_feedback(pcb, _spec())
    shutil.copy(pcb, moved)
    _Result.out_pcb = str(moved)
    placement.route_feedback(pcb, _spec())
    entry = _index(demo)["route"]
    assert (entry["path"], entry["written_by"]) == (moved.name, "route_feedback")
    assert entry["outcome"]["errors"] is None       # it graded nothing
    assert _checked(demo)["ok"]


# --- the fab package and the review ---------------------------------------------------

@needs_kicad
def test_export_fab_package_records_its_manifest(demo):
    pro, out = str(demo.home / "demo.kicad_pro"), str(demo.home / "fab")
    got = fab.export_fab_package(pro, out, include_3d=False)
    entry = _index(demo)["fab_package"]
    assert entry["path"] == "fab/manifest.json"
    assert entry["outcome"]["ok"] is got["ok"]
    assert entry["outcome"]["drc"] == got["drc"]["verdict"]
    assert _checked(demo)["ok"]
    fab.export_fab_package(pro, out, include_3d=False, name="rev_b")
    assert _index(demo)["fab_package"]["sha256"] != entry["sha256"]
    assert _checked(demo)["ok"]
    board = demo.home / "demo.kicad_pcb"
    board.write_text(board.read_text() + "\n")
    assert _stale(demo) == {"drc", "fab_package"}


@needs_kicad
def test_design_review_records_itself_and_the_reports_it_overwrites(demo):
    pro = str(demo.home / "demo.kicad_pro")
    got = core.design_review(pro, spec=_spec())
    entries = _index(demo)
    assert got["design_records"]["updated"] == ["design_review", "erc", "drc"]
    assert entries["design_review"]["outcome"]["verdict"] == got["verdict"]
    assert entries["erc"]["written_by"] == entries["drc"]["written_by"] == "design_review"
    assert entries["drc"]["outcome"]["parity"] == 0
    assert _checked(demo)["ok"]
    # the fab profile the build recorded is used unasked, so naming it changes nothing
    assert got["from_records"]["fab_profile"].startswith("jlcpcb")
    core.design_review(pro, fab_dir=str(demo.home))        # no package there: one row moves
    assert _index(demo)["design_review"]["outcome"] != entries["design_review"]["outcome"]
    core.design_review(pro, spec=_spec("22k"))      # not the spec this project was built from
    assert _stale(demo) == {"design_review"}


# --- the rules ------------------------------------------------------------------------

@needs_kicad
def test_apply_layout_rules_records_the_project_rules(demo):
    before = _index(demo)["project_rules"]
    pro = str(demo.home / "demo.kicad_pro")
    assert "design_records" not in signal_integrity.apply_layout_rules_tool(pro, dry_run=True)
    signal_integrity.apply_layout_rules_tool(pro)
    entry = _index(demo)["project_rules"]
    assert entry["written_by"] == "apply_layout_rules_tool"
    assert entry["sha256"] != before["sha256"]
    assert _checked(demo)["drift"] == []


@needs_kicad
def test_ensure_project_file_records_the_rules_it_writes(demo):
    for suffix in (".kicad_pro", ".kicad_dru"):
        (demo.home / f"demo{suffix}").unlink()
    core.ensure_project_file(str(demo.home / "demo.kicad_pcb"), fab_profile="generic_2layer")
    assert _index(demo)["project_rules"]["written_by"] == "ensure_project_file"
    # the fab has no custom rules, so the build's file is gone, and that is still said
    assert {d["record"]: d["state"] for d in _checked(demo)["drift"]} == {
        "custom_rules": "missing"}
    # a routed copy's rules are not the project's: a record of their own
    shutil.copy(demo.home / "demo.kicad_pcb", demo.home / "demo.routed.kicad_pcb")
    core.ensure_project_file(str(demo.home / "demo.routed.kicad_pcb"), fab_profile="jlcpcb")
    entries = _index(demo)
    assert entries["project_rules.demo.routed"]["path"] == "demo.routed.kicad_pro"
    assert entries["project_rules"]["path"] == "demo.kicad_pro"


@needs_kicad
def test_a_route_over_a_recorded_copys_rules_updates_them(demo, router):
    routed = demo.home / "demo.routed.kicad_pcb"
    shutil.copy(demo.home / "demo.kicad_pcb", routed)
    core.ensure_project_file(str(routed), fab_profile="generic_2layer")
    routing.autoroute(str(demo.home / "demo.kicad_pcb"), cooperative=False)
    assert _index(demo)["project_rules.demo.routed"]["written_by"] == "autoroute"
    assert _checked(demo)["ok"]


def test_generate_antenna_keepout_records_the_rules_of_its_board(tmp_path):
    pcb = antenna_board(tmp_path)
    p = _own_index(tmp_path, pcb.stem, kicad_pro="{}", kicad_sch="(kicad_sch)")
    dr.record_request(p, "index the board", records=["project_rules", "schematic"])
    kw = {"drc": False, "refill": False}
    got = signal_integrity.generate_antenna_keepout(str(pcb), "AE1", **kw)
    name = f"custom_rules.{pcb.stem}.keepout"
    entry = _index(p)[name]
    assert entry["path"] == Path(got["dru_path"]).name
    assert _checked(p, pcb.name)["ok"]
    signal_integrity.generate_antenna_keepout(str(pcb), "AE1", name="OTHER", **kw)
    assert _index(p)[name]["sha256"] != entry["sha256"]
    assert _checked(p, pcb.name)["ok"]


@needs_kicad
@pytest.mark.parametrize("tool", [authoring.build_pcb, placement.place_board])
def test_a_board_emitted_alone_records_the_rules_it_adds(demo, tool):
    (demo.home / "demo.kicad_pro").unlink()
    got = tool(_spec(), str(demo.home / "demo.kicad_pcb"))
    assert got["design_records"]["updated"] == ["project_rules"]
    assert _checked(demo)["drift"] == []


# --- constraints and the plan ---------------------------------------------------------

def test_plan_isolation_layout_records_the_constraints_and_starts_the_index(tmp_path):
    out = tmp_path / "demo.constraints.json"
    p = dr.Project(tmp_path, "demo")
    got = analysis.plan_isolation_layout(two_domain_spec(), constraints_out=str(out))
    assert got["ok"], got
    entry = _index(p)["constraints"]
    assert (entry["path"], entry["written_by"]) == (out.name, "plan_isolation_layout")
    assert _checked(p)["ok"]
    size = two_domain_spec()["board"]["size_mm"]
    analysis.plan_isolation_layout(two_domain_spec(), constraints_out=str(out),
                                   board_size_mm=[size[0] + 20, size[1] + 20])
    assert _index(p)["constraints"]["sha256"] != entry["sha256"]
    assert _checked(p)["ok"]


def test_no_index_is_started_beside_a_project_this_server_did_not_build(tmp_path):
    (tmp_path / "demo.kicad_pro").write_text("{}")
    got = analysis.plan_isolation_layout(
        two_domain_spec(), constraints_out=str(tmp_path / "demo.constraints.json"))
    traced = traceability.trace_requirements(
        str(tmp_path / "demo.trace.json"), [_requirement()],
        project_path=str(tmp_path / "demo.kicad_pro"))
    assert "design_records" not in got and "design_records" not in traced
    assert not dr.Project(tmp_path, "demo").root.exists()


@needs_kicad
def test_a_placement_plan_is_recorded_with_what_it_was_made_from(demo):
    out = str(demo.home / "demo.kicad_pcb")
    got = placement_plan.plan_placement(_spec(), out)
    entry = _index(demo)["placement_plan"]
    assert entry["path"] == "demo.placement.json" and entry["outcome"]["ok"] is got["ok"]
    assert _checked(demo)["ok"]
    plan = Path(got["path"])
    doc = json.loads(plan.read_text())
    doc["parts"]["R1"]["x_mm"] += 1
    plan.write_text(json.dumps(doc))
    assert [d["record"] for d in _checked(demo)["drift"]] == ["placement_plan"]
    placement_plan.check_placement_plan(_spec(), str(plan))
    after = _index(demo)["placement_plan"]
    assert after["written_by"] == "check_placement_plan" and after["sha256"] != entry["sha256"]
    assert _checked(demo)["ok"]
    (demo.home / "demo.constraints.json").write_text('{"version": 1, "fixed": {}}')
    assert "placement_plan" in _stale(demo)


# --- the trace ------------------------------------------------------------------------

def _requirement(text: str = "VCC is 3.3 V") -> dict:
    return {"id": "REQ-1", "text": text, "verification_method": "analysis"}


@needs_kicad
def test_a_trace_written_before_the_build_is_known_after_it(tmp_path):
    p, trace = dr.Project(tmp_path, "demo"), str(tmp_path / "demo.trace.json")
    traceability.trace_requirements(trace, [_requirement()],
                                    project_path=str(tmp_path / "demo.kicad_pro"))
    first = _index(p)["requirements_trace"]
    authoring.build_project(_spec(), str(tmp_path), "demo")
    assert _checked(p)["ok"]
    traceability.trace_requirements(trace, [_requirement("VCC is 5 V")])
    second = _index(p)["requirements_trace"]
    traceability.record_trace_check(trace, "verify", {"ok": True}, "ok", ["REQ-1"])
    third = _index(p)["requirements_trace"]
    assert third["written_by"] == "record_trace_check"
    assert len({first["sha256"], second["sha256"], third["sha256"]}) == 3
    assert _checked(p)["ok"]


def test_a_trace_kept_elsewhere_belongs_to_the_project_it_names(tmp_path):
    home = tmp_path / "board"
    home.mkdir()
    p = _own_index(home)
    for name in ("safety", "emc"):
        traceability.trace_requirements(str(tmp_path / f"{name}.trace.json"), [_requirement()],
                                        project_path=str(home / "demo.kicad_pro"))
    entries = _index(p)
    assert set(entries) == {"requirements_trace", "requirements_trace.emc"}
    assert dr.check(p)["ok"]


def test_a_trace_of_no_project_starts_no_index(tmp_path):
    got = traceability.trace_requirements(str(tmp_path / "any.trace.json"), [_requirement()])
    assert "design_records" not in got
    assert [f.name for f in tmp_path.iterdir()] == ["any.trace.json"]


@needs_kicad
@pytest.mark.skipif(shutil.which("ngspice") is None, reason="needs ngspice")
def test_synthesize_design_records_its_build_erc_and_trace(tmp_path):
    def run(cutoff):
        return synthesis.synthesize_design(
            {"bode_mask": {"kind": "lowpass", "cutoff_hz": cutoff}}, str(tmp_path), "lp",
            trace_path=str(tmp_path / "lp.trace.json"))
    got = run(1e6)
    stem = Path(got["files"]["pro"]).stem
    p = dr.Project(tmp_path, stem)
    entries = _index(p)
    assert set(entries) >= {"spec", "schematic", "project_rules", "lock", "build", "erc",
                            "requirements_trace"}
    assert {e["written_by"] for e in entries.values()} == {"synthesize_design"}
    assert entries["build"]["outcome"] == {"ok": got["ok"], "status": got["status"]}
    assert _checked(p, f"{stem}.kicad_pro")["ok"]
    run(2e6)
    assert _index(p)["spec"]["sha256"] != entries["spec"]["sha256"]
    assert _checked(p, f"{stem}.kicad_pro")["ok"]


# --- the antenna gate -----------------------------------------------------------------

def test_the_antenna_gate_verdict_is_recorded(tmp_path):
    p = _own_index(tmp_path, kicad_pcb="(kicad_pcb)")
    verdict = tmp_path / "demo.antenna_verdict.json"

    def openems_antenna_gate(pcb_path, antenna_ref, passed=True, corners=None):
        verdict.write_text(json.dumps({"passed": passed}))
        return {"ok": True, "passed": passed, "verdict_path": str(verdict),
                "corners": corners and {"passed": False, "cases": []}}
    gate = writers.keeps_openems_records(openems_antenna_gate)
    pcb = str(tmp_path / "demo.kicad_pcb")
    gate(pcb, "AE1")
    entry = _index(p)["antenna_verdict"]
    assert entry["outcome"] == {"antenna_ref": "AE1", "passed": True}
    gate(pcb, "AE1", corners=True)                  # a failed corner does not move `passed`
    assert _index(p)["antenna_verdict"]["outcome"] == {
        "antenna_ref": "AE1", "passed": True, "corners_passed": False}
    gate(pcb, "AE1", passed=False)
    assert _index(p)["antenna_verdict"]["sha256"] != entry["sha256"]
    assert dr.check(p)["ok"]
    Path(pcb).write_text("(kicad_pcb )")
    assert [s["record"] for s in dr.check(p)["stale"]] == ["antenna_verdict"]


def test_the_server_registers_the_wrapped_gate():
    from silkrein.server import server  # noqa: F401  (registers the openEMS tools)
    from silkrein.server.mcp_app import mcp
    fn = mcp._tool_manager.get_tool("openems_antenna_gate").fn
    chain = []
    while fn is not None:
        chain.append(fn.__code__.co_filename)
        fn = getattr(fn, "__wrapped__", None)
    assert any(name.endswith("design_record_writers.py") for name in chain)


# --- the decorator --------------------------------------------------------------------

@needs_kicad
def test_a_project_with_no_index_gets_none_and_an_unchanged_result(demo, router):
    shutil.rmtree(demo.root)
    got = [routing.autoroute(str(demo.home / "demo.kicad_pcb"), cooperative=False),
           authoring.move_symbol(str(demo.home / "demo.kicad_sch"), "R1", 50.8),
           core.design_review(str(demo.home / "demo.kicad_pro"))]
    assert not any("design_records" in g for g in got) and not demo.root.exists()


def test_a_bug_in_the_bookkeeping_does_not_lose_the_result():
    def start(_call, _tool):
        return lambda _result: 1 / 0

    @writers.keeps(start)
    def tool(x):
        return {"ok": True, "x": x}
    assert tool(1) == {"ok": True, "x": 1, "design_records": {
        "recorded": False, "reason": "ZeroDivisionError: division by zero"}}


def test_a_tool_called_by_a_tool_records_nothing():
    ran = []

    def start(_call, tool):
        return lambda _result: ran.append(tool)

    @writers.keeps(start)
    def inner():
        return {}

    @writers.keeps(start)
    def outer():
        return inner()
    outer()
    inner()
    assert ran == ["outer", "inner"]


@pytest.mark.skipif(os.name == "nt", reason="posix paths")
def test_a_project_a_trace_names_outside_the_workspace_is_not_written_to(tmp_path, monkeypatch):
    inside, outside = tmp_path / "in", tmp_path / "out"
    inside.mkdir()
    outside.mkdir()
    p = _own_index(outside)
    trace = inside / "demo.trace.json"
    traceability.trace_requirements(str(trace), [_requirement()])
    doc = json.loads(trace.read_text())
    doc["project"] = {"name": "demo", "path": str(outside / "demo.kicad_pro")}
    trace.write_text(json.dumps(doc))
    monkeypatch.setenv("KICAD_MCP_WORKSPACE_ROOT", str(inside))
    got = traceability.trace_requirements(str(trace), [_requirement("other")])
    assert got["ok"] and got["design_records"]["recorded"] is False
    assert "escapes" in got["design_records"]["reason"]
    assert _index(p) == {}


def test_the_spec_a_caller_passed_is_not_changed(tmp_path):
    spec = two_domain_spec()
    before = copy.deepcopy(spec)
    analysis.plan_isolation_layout(spec, constraints_out=str(tmp_path / "d.constraints.json"))
    assert spec == before

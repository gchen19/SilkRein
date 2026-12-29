"""SR-1728 — ``build_project(schematic=False)``: the BOARD-ONLY build mode.

``recipes/place_best.py`` and ``pcb/toys.py`` pinned ``engine="legacy"`` for one reason —
the fastest way to a ``.kicad_pro`` + ``.kicad_pcb`` on the spec's rules — and that pin was
the first of the four package reasons the legacy engine still exists (SR-1727, decision
``design/legacy_engine_decision_2026-09-23.md``). Board-only runs the SR-1668 pipeline
without the schematic stages: same project file, same board, byte for byte; no schematic,
no lock, no engine; the schematic-side result keys ABSENT rather than empty.
"""
from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

import kicad_mcp.authoring as authoring
import kicad_mcp.tools.authoring as tools_authoring
from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.authoring import project_builder_stages as stages
from kicad_mcp.authoring.pcb.toys import build_toy
from kicad_mcp.authoring.project_builder_options import _BuildOptions, _resolve_engine
from kicad_mcp.authoring.recipes import place_best
from kicad_mcp.authoring.sch.uuids import sheet_uuid_for

_FX = Path(__file__).resolve().parent / "datasets"
_mcp_build_project = getattr(tools_authoring.build_project, "fn", tools_authoring.build_project)

SPEC = {
    "parts": [{"ref": "R1", "value": "10k", "footprint": "0402"},
              {"ref": "R2", "value": "10k", "footprint": "0402"}],
    "nets": [{"name": "N1", "nodes": [["R1", "1"], ["R2", "1"]]},
             {"name": "GND", "nodes": [["R1", "2"], ["R2", "2"]]}],
}
# What a schematic supplies and a board-only result therefore does not carry.
_SCHEMATIC_KEYS = {"sheet_layout",                                       # #366: who drew it
                   "strict_defaults", "preserved_refs", "placed_refs", "lethal_wire_on_pin",
                   "lethal_net_merge", "lethal_visual_short", "lethal_wire_on_body",
                   "lethal_other",                                       # SR-2054
                   "scans_unchecked", "schematic_erc", "pwr_flags",                   # #366
                   "schematic_overrides"}        # #403: poses the shipped sheet did not keep
_SCH_GD_ONLY_KEYS = {"layer2", "lever_selection", "schematic_reused", "one_global_label",
                     "schematic_reuse",       # SR-3275: how the sheet was answered
                     "captions"}              # the caption pass (``place_captions``)


def _ref(name: str) -> dict:
    return json.loads((_FX / "hand_authored_references" / name / "spec.json").read_text())


# What a board-only build writes; #251 added the record of the board files it left.
_BOARD_ONLY_FILES = ["p.kicad_mcp.board.json", "p.kicad_pcb", "p.kicad_pro"]


def _files(d: Path) -> list[str]:
    return sorted(p.name for p in Path(d).iterdir())


# --- the knob ------------------------------------------------------------------------------

def test_the_knob_is_on_the_library_the_options_and_the_mcp_tool_defaulting_on():
    for fn in (pb.build_project, _mcp_build_project):
        params = inspect.signature(fn).parameters
        assert "schematic" in params and params["schematic"].default is True, fn
    assert _BuildOptions().schematic is True


def test_board_only_writes_the_project_file_and_the_board_and_nothing_else(tmp_path):
    r = pb.build_project(SPEC, tmp_path, project_name="p", schematic=False)
    assert _files(tmp_path) == _BOARD_ONLY_FILES
    assert r["ok"] is True and r["engine"] is None and r["schematic"] is False
    assert r["files"] == {"pro": str(tmp_path / "p.kicad_pro"), "sch": None,
                          "pcb": str(tmp_path / "p.kicad_pcb"), "lock": None, "dru": None}
    assert r["sheet_uuid"] == sheet_uuid_for("p")
    assert r["part_count"] == 2 and r["net_count"] == 2
    assert not (_SCHEMATIC_KEYS | _SCH_GD_ONLY_KEYS) & set(r), sorted(set(r))


def test_the_mcp_tool_forwards_it(tmp_path):
    r = _mcp_build_project(SPEC, str(tmp_path), project_name="p", schematic=False)
    assert r["schematic"] is False and r["files"]["sch"] is None
    # the tool, not the library, also keeps the design-record index (#471) and records
    # what the build was doing (#498)
    assert _files(tmp_path) == sorted([*_BOARD_ONLY_FILES, "p.kicad_mcp.records",
                                       "p.kicad_mcp.build_status.json"])


# --- the equivalence: the board side of a full build, byte for byte --------------------------

def test_board_only_bytes_equal_a_full_builds_and_the_board_side_of_the_result_agrees(tmp_path):
    """The place_best shape (``place_board=True``): the two files a full build writes for
    the board are what board-only writes, and every board-side result key says the same
    thing. (A tiny spec since SR-1732: the full build is sch_gd now, minutes on lmr33630.)"""
    spec = SPEC
    full = pb.build_project(spec, tmp_path / "full", project_name="p", place_board=True,
                            sheet_layout="search")    # #366: its board has the spec's net names
    bo = pb.build_project(spec, tmp_path / "bo", project_name="p", schematic=False,
                          place_board=True)
    assert _files(tmp_path / "full") == ["p.kicad_mcp.board.json",              # #251
                                         "p.kicad_mcp.lock.json", "p.kicad_mcp.reuse.json",
                                         "p.kicad_pcb", "p.kicad_pro", "p.kicad_sch"]  # SR-3275
    assert _files(tmp_path / "bo") == _BOARD_ONLY_FILES
    for name in ("p.kicad_pro", "p.kicad_pcb"):
        assert (tmp_path / "full" / name).read_bytes() == \
            (tmp_path / "bo" / name).read_bytes(), name
    # the result: the full result's keys minus the schematic's, plus ``schematic``
    assert set(bo) - {"schematic"} == set(full) - _SCHEMATIC_KEYS - _SCH_GD_ONLY_KEYS
    # ``schematic_sync`` (SR-1797) is what the board took FROM the schematic: nothing on this
    # spec (no hint fields, no no-connect pin). That is why these bytes were equal even
    # while a board-only build had no sync at all (SR-1969 —
    # ``test_build_project_1969_board_only_parity`` uses specs where it writes something).
    # Board-only now predicts the same two things from the spec and says that it did.
    assert full["schematic_sync"] == {"synced": True, "fields_added": 0, "pads_named": 0}
    assert bo["schematic_sync"] == {"synced": True, "source": "spec",
                                    "fields_added": 0, "pads_named": 0}
    # ``netlist_partition`` (SR-1974) is carried by both and says "not run" on board-only.
    assert bo["netlist_partition"]["checked"] is False and "ok" not in bo["netlist_partition"]
    differ = {"engine", "files", "out_dir", "schematic", "schematic_sync", "netlist_partition",
              "work_bound"}                  # SR-3114: "ran: False" on board-only
    assert {k: v for k, v in bo.items() if k not in differ} == \
        {k: v for k, v in full.items() if k in bo and k not in differ}
    assert bo["placement"] == full["placement"]          # SR-1326: the placer's own report rides


def test_a_hierarchical_spec_builds_the_same_board_and_a_root_only_project_file(tmp_path):
    spec = json.loads((_FX / "cross_sheet" / "two_sheet_signal_clean.spec.json").read_text())
    pb.build_project(spec, tmp_path / "full", project_name="p")
    bo = pb.build_project(spec, tmp_path / "bo", project_name="p", schematic=False)
    assert len(_files(tmp_path / "full")) > 4                     # root + sub-sheets + lock
    assert _files(tmp_path / "bo") == _BOARD_ONLY_FILES
    # The same board — KiCad's ``unconnected-(…)`` net on each no-connect pad (SR-1797)
    # included, which board-only left netless until SR-1969.
    full_pcb = (tmp_path / "full" / "p.kicad_pcb").read_text()
    assert "unconnected-(" in full_pcb, "control: this spec has no-connect pins"
    assert (tmp_path / "bo" / "p.kicad_pcb").read_text() == full_pcb
    full_pro = json.loads((tmp_path / "full" / "p.kicad_pro").read_text())
    bo_pro = json.loads((tmp_path / "bo" / "p.kicad_pro").read_text())
    assert len(full_pro["sheets"]) > 1                            # control: the hierarchy
    assert bo_pro["sheets"] == [[sheet_uuid_for("p"), "Root"]]    # no sheet was written
    assert {k: v for k, v in full_pro.items() if k != "sheets"} == \
        {k: v for k, v in bo_pro.items() if k != "sheets"}
    assert bo["auto_split"]["applied"] is True                    # the planner still ran


# --- what board-only must NOT do -------------------------------------------------------------

def test_a_stale_schematic_in_out_dir_is_neither_scanned_nor_touched(tmp_path, monkeypatch):
    """The four emit-block scans glob ``out/*.kicad_sch``; on a board-only build they
    would read — and under a strict gate refuse on — a schematic some EARLIER build left
    behind. They are not called. The control proves the patch is on the live binding."""
    full = pb.build_project(SPEC, tmp_path, project_name="p")
    sch, lock = Path(full["files"]["sch"]), Path(full["files"]["lock"])
    sch_bytes, lock_bytes = sch.read_bytes(), lock.read_bytes()

    def scanned(*a, **k):
        msg = "a board-only build scanned a schematic"
        raise AssertionError(msg)
    for name in ("_scan_lethal_wire_on_pin", "_scan_net_merge", "_scan_visual_shorts",
                 "_scan_lethal_wire_on_body", "_scan_lethal_other", "_scan_netlist_partition"):
        monkeypatch.setattr(stages, name, scanned)
    r = pb.build_project(SPEC, tmp_path, project_name="p", schematic=False,
                         strict_wire_on_pin=True, strict_net_merge=True,
                         strict_visual_short=True, strict_wire_on_body=True)
    assert r["files"]["sch"] is None and r["files"]["lock"] is None
    assert sch.read_bytes() == sch_bytes and lock.read_bytes() == lock_bytes
    with pytest.raises(AssertionError, match="scanned a schematic"):        # control
        pb.build_project(SPEC, tmp_path / "again", project_name="p")


def test_reuse_schematic_with_no_schematic_refuses_before_anything_is_written(tmp_path):
    with pytest.raises(ValueError, match="reuse_schematic=True with schematic=False"):
        pb.build_project(SPEC, tmp_path / "out", project_name="p", schematic=False,
                         reuse_schematic=True)
    assert not (tmp_path / "out").exists()


def test_a_lever_budget_on_a_board_only_build_is_reported_not_swallowed(tmp_path):
    r = pb.build_project(SPEC, tmp_path, project_name="p", schematic=False,
                         lever_budget_seconds=2.0)
    hits = [w for w in r["warnings"] if "lever_budget_seconds=2.0 ignored" in w]
    assert len(hits) == 1 and "schematic=False" in hits[0], r["warnings"]
    # ... and it is ONE warning whatever the engine resolved to
    for engine in ("auto", "sch_gd"):
        o = _BuildOptions(schematic=False, engine=engine, lever_budget_seconds=2.0)
        _, _, warns, _ = _resolve_engine(o, SPEC)
        assert len(warns) == 1 and "schematic=False" in warns[0], (engine, warns)


def test_the_isolation_gate_still_runs_on_a_board_only_build(tmp_path):
    from tests.test_isolation import _opto, _r, _spec
    parts = [_r("R1", "PRI"), _r("R2", "SEC"), _opto()]
    nets = [{"name": "PRI_DRV", "nodes": [["R1", "1"], ["U1", "1"]]},
            {"name": "PRI_RTN", "nodes": [["R1", "2"], ["U1", "2"]]},
            {"name": "SEC_OUT", "nodes": [["U1", "3"], ["R2", "1"]]},
            {"name": "SEC_RTN", "nodes": [["U1", "4"], ["R2", "2"]]}]
    ok = _spec(parts, nets, isolation={"domains": ["PRI", "SEC"]})
    r = pb.build_project(ok, tmp_path / "ok", project_name="p", schematic=False)
    assert r["isolation_ok"] is True and r["isolation"]["checked"] is True
    full = pb.build_project(ok, tmp_path / "full", project_name="p")

    def _scrub(iso: dict, out: Path) -> dict:           # the verdict names the .kicad_pro it graded
        return json.loads(json.dumps(iso).replace(str(out), "<OUT>"))
    assert _scrub(r["isolation"], tmp_path / "ok") == _scrub(full["isolation"], tmp_path / "full")
    assert (r["files"]["dru"] is None) == (full["files"]["dru"] is None)  # and its spacing rules
    # a net spanning a PRI part and a SEC part — the galvanic bridge the gate refuses
    bridged = _spec([*parts, _r("R3", "PRI"), _r("R4", "SEC")],
                    [*nets, {"name": "BRIDGE", "nodes": [["R3", "1"], ["R4", "1"]]}],
                    isolation={"domains": ["PRI", "SEC"]})
    with pytest.raises(ValueError, match="isolation-topology"):
        pb.build_project(bridged, tmp_path / "bad", project_name="p", schematic=False)
    assert not (tmp_path / "bad").exists()


def test_the_antenna_verdict_rides_on_a_board_only_build_too(tmp_path):
    """SR-1715 reads only the board, so a board-only build carries the same verdict a full
    build does — and a spec that declares nothing still has no key."""
    spec = {**SPEC, "rf": {"antennas": [{"ref": "R1", "f0_hz": 2.45e9}]}}
    full = pb.build_project(spec, tmp_path / "full", project_name="p",
                            sheet_layout="search")    # #366: its board has the spec's net names
    bo = pb.build_project(spec, tmp_path / "bo", project_name="p", schematic=False)
    strip = {"pcb"}                                     # the one field that names the out dir
    assert {k: v for k, v in bo["antenna"]["antennas"]["R1"].items() if k not in strip} == \
        {k: v for k, v in full["antenna"]["antennas"]["R1"].items() if k not in strip}
    assert bo["antenna"]["rules_ok"] == full["antenna"]["rules_ok"]
    assert [w for w in bo["warnings"] if w.startswith("antenna ")] == \
        [w for w in full["warnings"] if w.startswith("antenna ")]
    plain = pb.build_project(SPEC, tmp_path / "plain", project_name="p", schematic=False)
    assert "antenna" not in plain


# --- the two callers this was built for ------------------------------------------------------

@pytest.mark.parametrize("toy", ["decap_ladder", "boxed_pad"])       # a placed one, a fixed one
def test_toys_build_the_board_only(tmp_path, toy):
    b = build_toy(toy, tmp_path)
    assert b.pcb.is_file()
    names = _files(tmp_path / toy)
    assert f"{toy}.kicad_pro" in names and f"{toy}.kicad_pcb" in names
    assert not [n for n in names if n.endswith((".kicad_sch", ".lock.json"))], names


def test_place_best_sweeps_build_the_board_only(tmp_path, monkeypatch):
    class _Stop(Exception):
        pass
    seen: list[dict] = []

    def spy(spec, out_dir, **kw):
        seen.append(kw)
        raise _Stop
    monkeypatch.setattr(authoring, "build_project", spy)     # ``from .. import build_project``
    with pytest.raises(_Stop):
        place_best.place_best_by_rules(SPEC, [], None, out_dir=tmp_path, project_name="p",
                                       part="U1", n_seeds=1)
    with pytest.raises(_Stop):
        place_best.place_best_by_topology(SPEC, [], None, out_dir=tmp_path, project_name="p",
                                          part="U1", n_seeds=1)
    assert len(seen) == 2
    for kw in seen:
        assert kw["schematic"] is False and kw["place_board"] is True and "engine" not in kw

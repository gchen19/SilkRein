"""#802 — a sheet whose every part carries ``sch_at_mm`` is drawn once, with no lever search
(``silkrein.schematic.authoring.sch.one_pass``).

* the fully pinned sheet runs the pipeline once, holds every pin, has the spec's netlist
  and no ERC error, and the result says the search was skipped and why;
* a sheet that may not ship falls back to the full search, whose files it then writes byte
  for byte, and the result says that too;
* after a full search only a changed pose is drawn under the combo it found;
* any other spec is searched as before, and its reuse record gains nothing.
"""
from __future__ import annotations

import copy
import json
import shutil
import warnings
from pathlib import Path

import pytest
from silkrein.core.authoring.netlist_partition import check_netlist_partition
from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.schematic.authoring.sch import one_pass, sheet_reuse
from silkrein.schematic.authoring.sch.unit_pins import emitted_poses
from silkrein.schematic.authoring.sch_gd import run_stats
from silkrein.schematic.authoring.sch_gd.verification.golden import load_spec

from kicad_mcp.authoring.project_builder import build_project

_KICAD = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli")
_PARTLY = "parts have no sch_at_mm"


def _build(spec, out, **kw) -> tuple[dict, int]:
    """The build, and how many times the pipeline ran for it."""
    with warnings.catch_warnings(), run_stats.collecting() as stats:
        warnings.simplefilter("ignore")
        res = build_project(copy.deepcopy(spec), out_dir=out, project_name="t",
                            preserve_edits=False, **kw)
    return res, int(stats.get("pipeline_runs", 0))


def _sheet(out: Path) -> bytes:
    return (out / "t.kicad_sch").read_bytes()


@pytest.fixture(scope="module")
def pinned(tmp_path_factory) -> dict:
    """The op-amp stage, every part pinned where the engine's own default pass put it."""
    out = tmp_path_factory.mktemp("seed")
    spec = load_spec("opamp_inverting")
    _build(spec, out, sheet_layout="search", sch_gd_levers={"decap_anchor": False})
    poses = emitted_poses(out / "t.kicad_sch", frozenset())
    for p in spec["parts"]:
        at, rot = poses[p["ref"]]
        p.pop("at_mm", None)
        p.pop("rotation_deg", None)
        p["sch_at_mm"], p["sch_rotation_deg"] = [round(v, 2) for v in at], rot
    return spec


def _moved(spec: dict, ref: str, dx: float) -> dict:
    out = copy.deepcopy(spec)
    part = next(p for p in out["parts"] if p["ref"] == ref)
    part["sch_at_mm"][0] = round(part["sch_at_mm"][0] + dx, 2)
    return out


# -- the fully pinned sheet --------------------------------------------------------------

@_KICAD
def test_a_fully_pinned_sheet_is_drawn_in_one_pass_and_says_so(tmp_path, pinned):
    res, passes = _build(pinned, tmp_path)
    assert passes == 1
    assert res["schematic_reuse"]["how"] == "one_pass"
    assert "search was skipped" in res["schematic_reuse"]["reason"]
    assert "every part has sch_at_mm" in res["schematic_reuse"]["reason"]
    assert (res["lever_selection"]["ran"], res["lever_selection"]["reason"]) == (
        False, one_pass.REASON)
    assert res["schematic_pins"]["kept"] == len(pinned["parts"])
    circuit = parse_spec(pinned, strict=False)
    report = check_netlist_partition(tmp_path / "t.kicad_sch",
                                     [(n.name, n.nodes) for n in circuit.nets])
    assert report["checked"] and not report.get("merged") and not report.get("split")
    assert one_pass.erc_errors(tmp_path / "t.kicad_sch") == []
    again, passes = _build(pinned, tmp_path)
    assert (again["schematic_reuse"]["how"], passes) == ("kept", 0)


@_KICAD
def test_a_changed_pose_is_drawn_under_the_combo_of_the_last_full_search(tmp_path, pinned):
    """The search picks a lever here, so its sheet is not the default pass's."""
    searched, _ = _build(pinned, tmp_path / "a", reuse_schematic="search")
    combo = searched["lever_selection"]["combo"]
    assert searched["schematic_reuse"]["how"] == "searched" and combo
    moved = _moved(pinned, "J1" if any(p["ref"] == "J1" for p in pinned["parts"])
                   else pinned["parts"][-1]["ref"], -5.08)
    res, _ = _build(moved, tmp_path / "a")
    assert res["schematic_reuse"]["how"] == "one_pass"
    assert "its last full search chose" in res["schematic_reuse"]["reason"]
    assert res["lever_selection"]["combo"] == combo
    other = copy.deepcopy(moved)
    other["parts"][0]["value"] = "other"                      # not only a pose any more
    res, _ = _build(other, tmp_path / "a")
    assert "any posed sheet" in res["schematic_reuse"]["reason"]
    assert res["lever_selection"]["combo"] == one_pass.POSED


@_KICAD
def test_a_searched_combo_whose_own_sheet_may_not_ship_is_not_followed(
        tmp_path, monkeypatch, pinned):
    monkeypatch.setattr(one_pass, "refusal", lambda _out, _circuit: "it is no good")
    _build(pinned, tmp_path, reuse_schematic="search")
    record = json.loads(sheet_reuse.record_path(tmp_path / "t.kicad_sch").read_text())
    assert record["runs"] and "pins" not in record


# -- the fallback ------------------------------------------------------------------------

@_KICAD
def test_a_sheet_that_may_not_ship_is_the_full_searchs(tmp_path, monkeypatch, pinned):
    full, _ = _build(pinned, tmp_path / "ref", reuse_schematic="search")
    seen = []
    monkeypatch.setattr(one_pass, "refusal",
                        lambda out, _circuit: seen.append(Path(out)) or "it is no good")
    res, passes = _build(pinned, tmp_path / "a")
    assert len(seen) == 2 and passes >= 2          # the one pass, then the searched sheet
    assert res["schematic_reuse"]["how"] == "searched"
    assert "not used: it is no good" in res["schematic_reuse"]["reason"]
    assert res["lever_selection"] == full["lever_selection"]
    assert _sheet(tmp_path / "a") == _sheet(tmp_path / "ref")


@_KICAD
def test_a_wrong_netlist_an_erc_error_or_no_report_is_refused(tmp_path, monkeypatch, pinned):
    _build(pinned, tmp_path)
    sheet, circuit = tmp_path / "t.kicad_sch", parse_spec(pinned, strict=False)
    assert one_pass.refusal(sheet, circuit) == ""
    swapped = copy.deepcopy(pinned)
    a, b = swapped["nets"][0]["nodes"], swapped["nets"][1]["nodes"]
    a[0], b[0] = b[0], a[0]
    assert "netlist" in one_pass.refusal(sheet, parse_spec(swapped, strict=False))
    monkeypatch.setattr(one_pass, "erc_errors", lambda _p: ["pin_not_connected"])
    assert "pin_not_connected" in one_pass.refusal(sheet, circuit)
    monkeypatch.setattr(one_pass, "erc_errors", lambda _p: None)
    assert "no ERC report" in one_pass.refusal(sheet, circuit)


@_KICAD
def test_erc_errors_reads_kicads_own_report(tmp_path):
    bare = tmp_path / "bare.kicad_sch"
    bare.write_text("not a schematic")
    assert one_pass.erc_errors(bare) is None
    assert [p.name for p in tmp_path.iterdir()] == ["bare.kicad_sch"]


# -- who is not drawn this way -------------------------------------------------------------

def _plan(spec, *, budget=None, levers=None, standalone=True, recorded=None):
    return one_pass.plan(spec, budget or {}, levers or {}, standalone=standalone,
                         recorded=recorded)


def _spec(n: int = 3, pins: int | None = None) -> dict:
    parts = [{"ref": f"R{i}", "value": "1k"} for i in range(n)]
    for i, p in enumerate(parts[:n if pins is None else pins]):
        p["sch_at_mm"] = [12.7 * i, 50.8]
    return {"parts": parts, "nets": [{"name": "A", "nodes": [["R0", "1"], ["R1", "1"]]}]}


def test_an_unpinned_sheet_has_no_plan_and_nothing_to_say():
    assert _plan(_spec(pins=0)) == one_pass.Plan()


def test_a_partly_pinned_sheet_is_searched_and_names_the_free_parts():
    got = _plan(_spec(12, pins=2))
    assert not got.draw and not got.gated
    assert got.note.startswith(f"10 of 12 {_PARTLY} (R2, R3, R4, R5, R6, R7 and 4 more)")


def test_a_choice_of_the_callers_or_a_sheet_nobody_can_check_is_searched(monkeypatch):
    monkeypatch.setattr(sheet_reuse, "cli_identity", lambda: ["kicad-cli", 1, 1])
    assert _plan(_spec()).draw
    assert _plan(_spec(), levers={"hex_label_nets": frozenset({"A"})}).draw   # context
    motif = {**_spec(), "clusters": [{"name": "c", "motif": "divider"}]}
    for plan in (_plan(_spec(), levers={"port_labels": True}),
                 _plan(_spec(), budget={"lever_budget_seconds": 60.0}),
                 _plan(_spec(), standalone=False), _plan(motif)):
        assert not plan.draw and plan.note.startswith("every part has sch_at_mm, but ")
    monkeypatch.setattr(sheet_reuse, "cli_identity", lambda: None)
    assert "kicad-cli" in _plan(_spec()).note


def test_a_sheet_over_the_searchs_limit_is_only_worded():
    got = _plan(_spec(31))
    assert got.gated and not got.draw and "over 30 parts" in got.note


@_KICAD
def test_a_partly_pinned_sheet_takes_the_search_and_its_record_is_unchanged(tmp_path, pinned):
    spec = copy.deepcopy(pinned)
    free = spec["parts"][-1]
    del free["sch_at_mm"], free["sch_rotation_deg"]
    res, passes = _build(spec, tmp_path / "a")
    assert res["schematic_reuse"]["how"] == "searched" and passes > 1
    assert f"1 of {len(spec['parts'])} {_PARTLY} ({free['ref']})" in \
        res["schematic_reuse"]["reason"]
    record = json.loads(sheet_reuse.record_path(tmp_path / "a" / "t.kicad_sch").read_text())
    assert set(record) == {"schema", "runs", "file"}
    _build(spec, tmp_path / "ref", reuse_schematic="search")
    assert _sheet(tmp_path / "a") == _sheet(tmp_path / "ref")

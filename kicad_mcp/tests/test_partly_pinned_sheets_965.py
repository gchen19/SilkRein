"""#965 — on a partly pinned sheet no search step moves a pinned part, and the sheet that
ships is the sheet that was scored (``sch_gd/pinned_sheet.py``).

#839 held a sheet with every part pinned. With 9 of lmr33630's 10 parts pinned the search
still picked a sheet with the pinned parts moved; the bridge put them back after the last
score and shipped up to 13 LETHAL.
"""
from __future__ import annotations

import copy
import shutil
import warnings
from dataclasses import replace
from types import SimpleNamespace

import pytest
from silkrein.core import sexpr
from silkrein.core.authoring.sch.pose import schematic_view
from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.schematic.authoring.sch.boundary_score import score_schematic
from silkrein.schematic.authoring.sch.unit_pins import emitted_poses
from silkrein.schematic.authoring.sch_gd import open_lanes, pin_pose, pin_seed, pinned_sheet
from silkrein.schematic.authoring.sch_gd.glue import _run_once
from silkrein.schematic.authoring.sch_gd.layer2_templates import cluster_clear, lane_arbiter
from silkrein.schematic.authoring.sch_gd.verification.golden import load_spec, shipped_text

from kicad_mcp.authoring.project_builder import build_project

_KICAD = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli")


def _build(spec, out, **kw) -> dict:
    """The default build without its two passes over the finished file, which it runs on
    every sheet, pinned or not: the captions and the one global label per net."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return build_project(copy.deepcopy(spec), out_dir=out, project_name="t",
                             preserve_edits=False, sheet_layout="search",
                             place_captions=False, single_sheet_global_labels=False, **kw)


def _pinned(name: str, out, free: set) -> dict:
    """The fixture with every part but ``free`` pinned where one pass of the engine
    puts it."""
    spec = load_spec(name)
    _build(spec, out, sch_gd_levers={"decap_anchor": False})
    poses = emitted_poses(out / "t.kicad_sch", frozenset())
    for p in spec["parts"]:
        if p["ref"] in free:
            continue
        (x, y), rot = poses[p["ref"]]
        p.pop("at_mm", None)
        p.pop("rotation_deg", None)
        p["sch_at_mm"], p["sch_rotation_deg"] = [round(x, 2), round(y, 2)], rot
    return spec


def _drawing(text: str, ref: str) -> dict:
    """Every symbol, wire, label and junction of a sheet, measured from part ``ref`` (the
    score reads the sheet centred on its page, the file is in the pins' frame)."""
    rows = [n for n in sexpr.loads(text) if isinstance(n, list)]
    prop = {id(n): {p[1]: p[2] for p in n if isinstance(p, list) and sexpr.tag_of(p) == "property"}
            for n in rows if sexpr.tag_of(n) == "symbol"}
    ox, oy = next(sexpr.first(n, "at")[1:3] for n in rows
                  if prop.get(id(n), {}).get("Reference") == ref)

    def rel(p):
        return (round(float(p[0]) - float(ox), 2), round(float(p[1]) - float(oy), 2))
    out = {"symbols": [], "wires": [], "labels": [], "junctions": []}
    for n in rows:
        tag = sexpr.tag_of(n)
        if tag == "symbol":
            at, props = sexpr.first(n, "at"), prop[id(n)]
            name = props["Value"] if props["Reference"].startswith("#") else props["Reference"]
            out["symbols"].append((name, rel(at[1:3]), float(at[3])))
        elif tag == "wire":
            out["wires"].append(tuple(sorted(rel(p[1:3]) for p in sexpr.first(n, "pts")[1:])))
        elif tag in ("label", "global_label", "hierarchical_label"):
            out["labels"].append((n[1], rel(sexpr.first(n, "at")[1:3])))
        elif tag == "junction":
            out["junctions"].append(rel(sexpr.first(n, "at")[1:3]))
    return {k: sorted(v) for k, v in out.items()}


def _ships_what_it_scored(name: str, free: set, tmp_path) -> None:
    spec = _pinned(name, tmp_path / "seed", free)
    res = _build(spec, tmp_path / "search")
    assert res["lever_selection"]["ran"]
    assert not res["netlist_partition"]["merged"] and not res["netlist_partition"]["split"]
    rows = res["schematic_pins"]["parts"]
    assert len(rows) == len(spec["parts"]) - len(free)
    assert [r["ref"] for r in rows
            if r["pipeline_drift_mm"] or r["pipeline_turned"] or r["reposed"]] == []
    # the sheet the ship guard scored for this pick, and the file on disk
    view, combo = schematic_view(spec), res["lever_selection"]["combo"]
    scored = shipped_text(view, _run_once(view, **combo), combo)
    shipped = (tmp_path / "search" / "t.kicad_sch").read_text()
    assert _drawing(shipped, rows[0]["ref"]) == _drawing(scored, rows[0]["ref"])
    sheet = score_schematic(tmp_path / "search" / "t.kicad_sch",
                            spec=parse_spec(spec, strict=False))
    assert len(sheet.lethal) == 0


@_KICAD
@pytest.mark.parametrize("free", ["C1", pytest.param("D1", marks=pytest.mark.slow)])
def test_the_regulator_ships_what_was_scored(tmp_path, free):
    """Shipped 6 and 9 LETHAL, through ``lane_arbiter``."""
    _ships_what_it_scored("regulator_with_fb_and_indicator", {free}, tmp_path)


@_KICAD
@pytest.mark.slow
def test_lmr33630_with_nine_of_ten_pinned(tmp_path):
    """Shipped 13 LETHAL, through ``pin_pose``."""
    _ships_what_it_scored("lmr33630", {"C2"}, tmp_path)


@_KICAD
@pytest.mark.slow
def test_max38641_with_six_of_seven_pinned(tmp_path):
    """Shipped 6 LETHAL, with one pinned part moved and put back."""
    _ships_what_it_scored("max38641", {"L1"}, tmp_path)


# -- the movers, one by one ------------------------------------------------------------

def _half_pinned(name: str = "regulator_with_fb_and_indicator", free=("C1", "Rpg")):
    """``(schematic view, pins)``: every part but ``free`` pinned where one pass puts it."""
    spec = load_spec(name)
    was = _run_once(copy.deepcopy(spec)).parts
    for p in spec["parts"]:
        if p["ref"] not in free:
            x, y = was[p["ref"]].at_mm
            p["sch_at_mm"] = [round(x, 2), round(y, 2)]
            p["sch_rotation_deg"] = was[p["ref"]].rotation_deg % 360
    spec = schematic_view(spec)
    return spec, {p["ref"]: (*p["sch_at_mm"], p["sch_rotation_deg"])
                  for p in spec["parts"] if "sch_at_mm" in p}


def _off(res, pins: dict) -> list:
    """The pinned parts not standing as authored, relative to U1."""
    (ux, uy), (px, py, _r) = res.parts["U1"].at_mm, pins["U1"]
    return [r for r, (x, y, rot) in pins.items()
            if abs(res.parts[r].at_mm[0] - ux - (x - px)) > 1e-3
            or abs(res.parts[r].at_mm[1] - uy - (y - py)) > 1e-3
            or res.parts[r].rotation_deg % 360 != rot]


@pytest.mark.parametrize("lever", [
    {"lane_arbiter": True}, {"stat_fanout": True}, {"stack_divider_floaters": True},
    {"host_nudge": True}, {"pin_pose": "U1.1=series.Rfb1:10.16"},
    {"open_lanes": "C2:2.54,0;Rfb1:0,2.54;C1:2.54,0"}])
def test_no_lever_takes_a_pinned_part_off_its_pin(lever):
    spec, pins = _half_pinned()
    res = _run_once(spec, **lever)
    assert _off(res, pins) == []
    assert res.geometry.pins_settled == {}          # it was never moved, not moved back


def test_the_comb_planner_leaves_a_pinned_pull_up():
    """It lifted Rpg 5 mm off U1's pin row, turned, to clear a comb tooth."""
    spec, pins = _half_pinned(free=("C1", "C2", "C3", "C4"))
    res = _run_once(spec, comb_planner=True)
    assert _off(res, pins) == [] and res.geometry.pins_settled == {}


def test_the_lane_shift_still_moves_the_free_part():
    spec, _pins = _half_pinned()
    a, b = _run_once(spec), _run_once(spec, open_lanes="C1:2.54,0;C2:2.54,0")
    assert b.parts["C1"].at_mm[0] - a.parts["C1"].at_mm[0] == pytest.approx(2.54)
    assert b.parts["C2"].at_mm == a.parts["C2"].at_mm


def test_a_mover_that_does_not_ask_is_undone_before_the_score(monkeypatch):
    spec, pins = _half_pinned()

    def shift(_value, parts, _diag=None, _snap=None):
        parts["Rfb1"] = replace(parts["Rfb1"], at_mm=(parts["Rfb1"].at_mm[0] + 12.7,
                                                     parts["Rfb1"].at_mm[1]))
    monkeypatch.setattr(open_lanes, "apply", shift)
    res = _run_once(spec)
    assert _off(res, pins) == []
    assert res.geometry.pins_settled == {"Rfb1": {"mm": 12.7, "turned": False}}
    assert any(r.rule == "sch_pin" and r.decision == "settled" and r.subject == "Rfb1"
               for r in res.diag.records)
    x0, _y0, x1, _y1 = res.ref_bboxes["Rfb1"]       # measured again at the pin
    assert x0 <= res.parts["Rfb1"].at_mm[0] <= x1


def test_the_search_offers_no_pinned_part():
    spec, pins = _half_pinned()
    res = _run_once(spec)
    _pins, _on, movable = open_lanes._census(res, parse_spec(spec, strict=False))
    assert set(pins) <= open_lanes._frozen(res)
    assert not any(movable(r) for r in pins)


def test_a_generated_chain_through_a_pinned_part_is_left_out():
    spec = {"parts": [{"ref": "U1"}, {"ref": "R1", "sch_at_mm": [0, 0]}, {"ref": "R2"},
                      {"ref": "R3", "sch_rotation_deg": 0}]}
    value = "U1.1=down.R2:5.08,down.R1:5.08;U1.2=series.R2:10.16;U1.3=up.R3:5.08"
    got = pin_pose.inject(spec, value)["draw"]
    assert [e["anchor"] for e in got] == ["U1.2"]
    assert pin_pose.inject(spec, "U1.1=series.R1:5.08") is spec
    entries = pin_pose.entries(value)
    assert pinned_sheet.without_held(entries, {"parts": [{"ref": "R1"}]}) is entries


def test_lanes_are_built_from_the_free_chains(monkeypatch):
    group = lane_arbiter.LaneGroup
    groups = [group("divider", "1", "FB", ("R1", "R2")),
              group("indicator", "2", "PG", ("R3", "D1"))]
    monkeypatch.setattr(lane_arbiter, "detect_multi_group_ic", lambda *a, **k: ("U1", list(groups)))
    parts = {}                      # never read: one group left is no trigger
    assert lane_arbiter.arbitrate_lanes(parts, None, None, held=frozenset({"R2"})) == set()


def test_a_pinned_anchor_is_not_shifted_off_an_earlier_cluster(monkeypatch):
    monkeypatch.setattr(cluster_clear, "pin_world_position", lambda *a: (0.0, 0.0))
    monkeypatch.setattr(cluster_clear, "_lib_id", lambda p: "x")
    part = SimpleNamespace(sch_at_mm=(1.0, 2.0), at_mm=(1.0, 2.0))
    ctx = SimpleNamespace(part_at={"U1": part}, user_placed=None,
                          catalog=SimpleNamespace(pin_numbers=lambda lib: ["1"]))
    local = SimpleNamespace(placed_parts={"U1": ((1.0, 2.0), 0.0)})
    assert "pinned" in cluster_clear._dependents(ctx, "U1", local, [], {})[0]
    part.sch_at_mm = None
    assert cluster_clear._dependents(ctx, "U1", local, [], {}) == []


def test_a_rotation_pin_turned_by_a_pair_motif_is_turned_back():
    spec, _pins = _half_pinned()
    parts = {p.ref: p for p in parse_spec(spec, strict=False).parts}
    parts["C2"] = replace(parts["C2"], rotation_deg=parts["C2"].rotation_deg + 90)
    parts["C1"] = replace(parts["C1"], rotation_deg=90.0)
    pin_seed.restore_rotations(parts)
    assert parts["C2"].rotation_deg == parts["C2"].sch_rotation_deg
    assert parts["C1"].rotation_deg == 90.0                                 # not pinned


def test_a_sheet_with_no_pin_is_not_touched(monkeypatch):
    parts = {p.ref: p for p in parse_spec(load_spec("lmr33630"), strict=False).parts}
    before = dict(parts)
    assert pinned_sheet.held(parts) == frozenset()
    pin_seed.restore_rotations(parts)
    assert pinned_sheet.settle(None, parts, None, None) is None        # reads nothing
    assert parts == before

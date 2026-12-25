"""#716 — a pose per unit of a multi-unit part, and a warning for a legacy pose the sheet
did not keep.

``sch_at_mm`` on the entries of a per-unit part pins each unit's body on its own
(``sch/unit_pins.py``); a legacy ``at_mm`` / ``rotation_deg`` the shipped sheet dropped is
one line with their number and the ``sch_*`` keys (``schematic_overrides`` has the poses).
"""
from __future__ import annotations

import copy
import json
import shutil
import warnings
from pathlib import Path

import pytest
from silkrein.authoring.authoring import schematic_overrides as so
from silkrein.authoring.authoring.multi_unit_gate import expand_single_entry_multi_unit
from silkrein.core.sch_build_error import SchematicBuildError
from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.schematic.authoring.sch import sch_pins
from silkrein.schematic.authoring.sch.unit_pins import emitted_poses, unit_box, with_unit_nodes
from silkrein.schematic.authoring.sch_gd import pin_seed
from silkrein.schematic.authoring.sch_gd._util import _catalog_for

from kicad_mcp.authoring.project_builder import build_project
from tests.test_multi_unit_auto_expand_1862 import _dual, _stock_lib_present

_KICAD = pytest.mark.skipif(
    shutil.which("kicad-cli") is None or not _stock_lib_present(),
    reason="kicad-cli and the KiCad op-amp library")
_POSES = {1: ([101.6, 63.5], 0), 2: ([101.6, 101.6], 180)}
_RC = Path(__file__).parent / "data" / "build_latency_3260" / "rc_filter_masked.json"


def _units(poses) -> dict:
    spec, _ = expand_single_entry_multi_unit(_dual())
    for p in spec["parts"]:
        if p["ref"] == "U1" and p["unit"] in poses:
            p["sch_at_mm"], p["sch_rotation_deg"] = poses[p["unit"]]
    return spec


def _build(spec, out, **kw) -> dict:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return build_project(copy.deepcopy(spec), out_dir=out, project_name="t", **kw)


def _on_sheet(out) -> dict:
    return emitted_poses(out / "t.kicad_sch", {"U1"})


# -- a pin per unit ----------------------------------------------------------------------

@_KICAD
def test_every_unit_is_a_pin_of_its_own_and_an_unposed_unit_is_free():
    circuit = parse_spec(_units(_POSES), strict=False)
    pins = sch_pins.pins_of(circuit)
    assert pins == {"U1#u1": sch_pins.Pin("U1#u1", (101.6, 63.5), 0.0),
                    "U1#u2": sch_pins.Pin("U1#u2", (101.6, 101.6), 180.0)}
    wired = with_unit_nodes(circuit, _catalog_for(circuit, {}))
    nodes = {n.name: n.nodes for n in wired.nets}
    assert nodes["FB_B"] == [("U1#u2", "7"), ("U1#u2", "6"), ("R2", "1")]
    assert nodes["VCC"][0] == ("U1#u3", "8")


@_KICAD
def test_a_supply_unit_may_be_drawn_on_a_gate_but_a_gate_may_not():
    spec = _units({u: ([101.6, 63.5], 0) for u in (1, 3)})
    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, {})
    parts = {p.ref: p for p in with_unit_nodes(circuit, catalog).parts}
    sch_pins.validate(sch_pins.pins_of(circuit), parts, catalog)
    turned = _units({1: ([101.6, 63.5], 0), 3: ([101.6, 63.5], 90)})
    two_gates = _units({u: ([101.6, 63.5], 0) for u in (1, 2)})
    for bad in (turned, two_gates):
        pins = sch_pins.pins_of(parse_spec(bad, strict=False))
        with pytest.raises(SchematicBuildError) as e:
            sch_pins.validate(pins, parts, catalog)
        assert e.value.code == "pose_conflict" and set(e.value.parts) == set(pins)


@_KICAD
def test_a_unit_covers_its_own_drawing_not_the_whole_symbols():
    """A supply unit draws two pins and no body, so a part beside them is no conflict; with
    the symbol's op-amp body for a box, the engine's own afe4ch sheet refused itself."""
    circuit = parse_spec(_units(_POSES), strict=False)
    catalog = _catalog_for(circuit, {})
    parts = {p.ref: p for p in with_unit_nodes(circuit, catalog).parts}
    assert unit_box(parts["U1#u1"], (100.0, 50.0), 0.0, catalog) == (94.92, 44.92, 105.08, 55.08)
    x0, y0, x1, y1 = unit_box(parts["U1#u3"], (100.0, 50.0), 0.0, catalog)
    assert x0 == x1 == pytest.approx(97.46) and (y0, y1) == pytest.approx((42.38, 57.62))
    assert unit_box(parts["R1"], (100.0, 50.0), 0.0, catalog) is None


@_KICAD
def test_a_position_on_a_part_listed_once_pins_its_lowest_unit_and_says_so():
    spec, notes = expand_single_entry_multi_unit(_dual(sch_at_mm=[101.6, 63.5]))
    assert ["sch_at_mm" in p for p in spec["parts"] if p["ref"] == "U1"] == [True, False, False]
    assert "sch_at_mm pins unit 1 only" in notes[0]
    assert "sch_at_mm" not in expand_single_entry_multi_unit(_dual())[1][0]


@_KICAD
@pytest.mark.parametrize("seeded", [True, False])
def test_the_sheet_holds_every_unit_on_its_pin(tmp_path, monkeypatch, seeded):
    """``seeded=False``: the layout never hears of the pins, so the re-pose alone puts the
    units back, dragging each unit's own wires; the netlist is exact either way. It has
    its own poses: lever selection is remembered per spec within a process."""
    poses = _POSES if seeded else {1: ([101.6, 63.5], 0), 2: ([101.6, 114.3], 180)}
    if not seeded:
        monkeypatch.setattr(pin_seed, "position_pins", lambda parts, *, exclude=(): {})
    res = _build(_units(poses), tmp_path)
    block = res["schematic_pins"]
    assert (block["asked"], block["kept"]) == (2, 2)
    if not seeded:
        assert any(r["reposed"] for r in block["parts"])
    have = _on_sheet(tmp_path)
    for unit, (at, rot) in poses.items():
        assert have[f"U1#u{unit}"] == (tuple(at), float(rot))
    assert res["netlist_partition"]["ok"]


@_KICAD
def test_a_moved_unit_pin_releases_the_lock_like_a_moved_part(tmp_path):
    _build(_units(_POSES), tmp_path)
    res = _build(_units({**_POSES, 2: ([114.3, 101.6], 180)}), tmp_path)
    assert res["lock_yielded_to_spec"]["changed"] == ["U1#u2"]
    assert _on_sheet(tmp_path)["U1#u2"] == ((114.3, 101.6), 180.0)
    assert res["netlist_partition"]["ok"]


# -- a legacy pose the sheet did not keep ----------------------------------------------------

def _lock(path: Path, poses: dict) -> str:
    path.write_text(json.dumps({"version": 1, "parts": {
        r: {"at_mm": list(at), "rotation_deg": rot} for r, (at, rot) in poses.items()}}))
    return str(path)


def test_the_warning_counts_the_parts_and_names_the_keys_to_write(tmp_path):
    spec = {"parts": [{"ref": "R1", "at_mm": [10, 10]}, {"ref": "R2", "at_mm": [20, 10]},
                      {"ref": "U1", "unit": 1, "at_mm": [30, 10]},
                      {"ref": "U1", "unit": 2, "at_mm": [40, 10], "rotation_deg": 90}]}
    lock = _lock(tmp_path / "l.json", {
        "R1": ((60, 60), 0.0), "R2": ((70, 60), 0.0), "U1#u1": ((80, 60), 0.0),
        "U1#u2": ((99, 99), 0.0)})
    res = so.with_schematic_overrides(spec, {"files": {"lock": lock}, "warnings": []})
    (text,) = res["warnings"]
    assert text == ("schematic: 1 part uses at_mm / rotation_deg, which the sheet does not keep; "
                    "write sch_at_mm / sch_rotation_deg to hold a symbol (schematic_overrides)")
    assert [(r["part"], r["key"], r["asked"], r["got"]) for r in res["schematic_overrides"]] == [
        ("U1#u2", "at_mm", [40.0, 10.0], [99, 99]), ("U1#u2", "rotation_deg", 90.0, 0.0)]
    kept = {"parts": spec["parts"][:3]}
    assert so.with_schematic_overrides(kept, {"files": {"lock": lock}, "warnings": []}) \
        ["warnings"] == []


def test_a_turned_part_alone_is_shown_its_rotation_key(tmp_path):
    lock = _lock(tmp_path / "l.json", {"R1": ((60, 60), 0.0)})
    rows = so.schematic_overrides({"parts": [{"ref": "R1", "rotation_deg": 450}]},
                                  {"files": {"lock": lock}})
    text = so.legacy_pose_warning(rows)
    assert text == ("schematic: 1 part uses rotation_deg, which the sheet does not keep; "
                    "write sch_rotation_deg to hold a symbol (schematic_overrides)")
    assert so.legacy_pose_warning([]) is None


@_KICAD
@pytest.mark.parametrize("preserve", [True, False])
def test_a_build_that_drops_legacy_poses_warns_with_and_without_a_lock(tmp_path, preserve):
    spec = json.loads(_RC.read_text())["spec"]
    spec.pop("board", None)                       # its fixed outline is not these poses'
    at = [[50.8, 76.2], [12.7, 190.5], [190.5, 12.7], [88.9, 152.4]]
    for p, xy in zip(spec["parts"], at, strict=True):
        p["at_mm"] = xy
    res = _build(spec, tmp_path, preserve_edits=preserve)
    lost = {r["part"] for r in res["schematic_overrides"] if r["key"] == "at_mm"}
    (text,) = [w for w in res["warnings"] if "sch_at_mm" in w]
    assert len(lost) > 1
    assert text == (f"schematic: {len(lost)} parts use at_mm, which the sheet does not keep; "
                    "write sch_at_mm to hold a symbol (schematic_overrides)")

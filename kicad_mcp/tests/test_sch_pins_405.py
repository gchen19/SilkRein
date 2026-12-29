"""#405 — an authored schematic pose (``sch_at_mm`` / ``sch_rotation_deg``) is a pin.

The contract (``sch/sch_pins.py``): the emitted sheet holds every pin exactly, or the
build refuses with a ``SchematicBuildError`` — ``pose_invalid`` (off the grid),
``pose_conflict`` (two pinned bodies overlap), ``pose_off_sheet``, ``pose_unroutable``
(the pinned layout opens or shorts a net). The result carries
``schematic_pins: {asked, kept, parts, frame, motifs_withdrawn}``. Legacy ``at_mm`` /
``rotation_deg`` keep seeding only (the #404 tests hold a key-less spec byte-identical).
"""
from __future__ import annotations

import copy
import json
import shutil
import warnings
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.authoring.authoring.sch_pins_note import note_schematic_pins, pins_refusal
from silkrein.core.authoring.sch.pose import schematic_view
from silkrein.core.sch_build_error import SchematicBuildError
from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.schematic.authoring.lockfile import extract_part_positions
from silkrein.schematic.authoring.sch import sch_pins
from silkrein.schematic.authoring.sch.unit_pins import pin_names
from silkrein.schematic.authoring.sch_gd import pin_seed
from silkrein.schematic.authoring.sch_gd.layer2_templates import pin_yield
from silkrein.schematic.authoring.sch_gd.serialize_frame import (
    PinnedFrame,
    _page_translation,
    _paper_for_pinned,
)

from kicad_mcp.authoring.project_builder import build_project

_DATA = Path(__file__).parent / "data" / "build_latency_3260"
_KICAD = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli")
_SCH = [[50.8, 76.2], [88.9, 63.5], [114.3, 76.2], [152.4, 76.2]]
_ROT = [0, 90, 270, 180]


def _spec() -> dict:
    return json.loads((_DATA / "rc_filter_masked.json").read_text())["spec"]


def _pinned_spec() -> dict:
    spec = _spec()
    for p, at, rot in zip(spec["parts"], _SCH, _ROT, strict=True):
        p.update(sch_at_mm=at, sch_rotation_deg=rot)
    return spec


def _build(spec, out, **kw) -> dict:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return build_project(copy.deepcopy(spec), out_dir=out, project_name="t",
                             preserve_edits=False, **kw)


def _circuit(spec):
    return parse_spec(spec, strict=False)


# -- what is a pin ---------------------------------------------------------------------

def test_only_the_sch_keys_pin():
    spec = _spec()
    spec["parts"][0].update(at_mm=[10, 20], rotation_deg=90)          # legacy: a seed
    spec["parts"][1].update(sch_at_mm=[50.8, 76.2])                   # position pin
    spec["parts"][2].update(sch_rotation_deg=270)                     # rotation pin
    pins = sch_pins.pins_of(_circuit(spec))
    assert sorted(pins) == ["C1", "R1"]
    assert pins["R1"] == sch_pins.Pin("R1", (50.8, 76.2), None)
    assert pins["C1"] == sch_pins.Pin("C1", None, 270.0)


def test_a_pin_off_the_grid_is_pose_invalid():
    spec = _spec()
    spec["parts"][1]["sch_at_mm"] = [50.0, 76.2]
    with pytest.raises(SchematicBuildError) as e:
        sch_pins.check_grid(sch_pins.pins_of(_circuit(spec)))
    assert (e.value.code, e.value.parts) == ("pose_invalid", ("R1",))


def _parts_and_catalog(spec):
    parts = {p.ref: p for p in _circuit(spec).parts}
    return parts, None           # no catalog: bodies fall back to a point at the pin


def test_two_pins_on_one_point_is_pose_conflict_naming_both():
    spec = _pinned_spec()
    spec["parts"][2]["sch_at_mm"] = spec["parts"][1]["sch_at_mm"]
    pins = sch_pins.pins_of(_circuit(spec))
    with pytest.raises(SchematicBuildError) as e:
        sch_pins.validate(pins, *_parts_and_catalog(spec))
    assert e.value.code == "pose_conflict"
    assert set(e.value.parts) == {"R1", "C1"}


def test_a_pin_off_every_sheet_is_pose_off_sheet():
    spec = _pinned_spec()
    spec["parts"][3]["sch_at_mm"] = [-12.7, 76.2]
    pins = sch_pins.pins_of(_circuit(spec))
    with pytest.raises(SchematicBuildError) as e:
        sch_pins.validate(pins, *_parts_and_catalog(spec))
    assert (e.value.code, e.value.parts) == ("pose_off_sheet", ("J2",))


def test_the_frame_is_the_mode_of_pin_minus_placed():
    pins = {r: sch_pins.Pin(r, (10.0 * i, 0.0), None) for i, r in enumerate("ABC")}
    parts = {"A": SimpleNamespace(at_mm=(2.54, 1.27), rotation_deg=0.0),
             "B": SimpleNamespace(at_mm=(12.54, 1.27), rotation_deg=0.0),
             "C": SimpleNamespace(at_mm=(0.0, 0.0), rotation_deg=0.0)}
    assert sch_pins.frame(pins, parts) == (-2.54, -1.27)
    assert sch_pins.targets(pins, parts, (-2.54, -1.27))["C"] == ((22.54, 1.27), 0.0)


# -- the seeding layer -----------------------------------------------------------------

def _seed_parts():
    spec = _pinned_spec()
    spec["parts"][2].pop("sch_at_mm")
    return {p.ref: p for p in _circuit(schematic_view(spec)).parts}


def test_seeds_move_into_the_pins_frame_and_the_pins_ride_as_one_body():
    parts = _seed_parts()
    band = {"J1": (0.0, 0.0), "R1": (10.0, 0.0), "C1": (20.0, 0.0), "J2": (30.0, 0.0)}
    seeds = pin_seed.seed(band, parts)
    assert seeds["J1"] == (50.8, 76.2) and seeds["R1"] == (88.9, 63.5)
    # the unpinned part keeps its place relative to the band, shifted by the mean
    dx = ((50.8 - 0) + (88.9 - 10) + (152.4 - 30)) / 3
    assert seeds["C1"] == pytest.approx((20.0 + dx, (76.2 + 63.5 + 76.2) / 3))
    rules = pin_seed.rigid_rules(parts)
    assert rules[0][1] == "J1" and {r for r, _l, _o in rules} == {"J2", "R1"}
    assert {r: o for r, _l, o in rules}["J2"] == pytest.approx((101.6, 0.0))


def test_no_pin_no_change():
    parts = {p.ref: p for p in _circuit(_spec()).parts}
    seeds = dict.fromkeys(parts, (1.0, 2.0))
    assert pin_seed.seed(seeds, parts) is seeds
    assert pin_seed.rigid_rules(parts) == []
    assert pin_seed.reassert(parts) == set()


def test_a_motif_that_moves_a_pin_is_named():
    parts = _seed_parts()
    ctx = SimpleNamespace(part_at=parts)
    local = SimpleNamespace(placed_parts={"R1": ((88.9, 63.5), 0.0),      # turned only
                                          "J1": ((50.8, 76.2), 0.0),      # unchanged
                                          "C1": ((1.0, 1.0), 270.0)})     # rotation pin kept
    assert pin_yield.moved_pins(local, ctx) == ["R1"]


# -- the serializer holds the frame ------------------------------------------------------

def test_a_pinned_frame_is_never_recentred_and_escalates_the_paper():
    assert _page_translation(None, {}, None, "A4", frozenset(), PinnedFrame(-500.0, 3.0)) \
        == (-500.0, 3.0)
    assert _paper_for_pinned((10.0, 10.0, 100.0, 80.0), (0.0, 0.0)) == "A4"
    assert _paper_for_pinned((10.0, 10.0, 100.0, 80.0), (300.0, 0.0)) == "A3"


# -- build_project's side --------------------------------------------------------------

def test_an_open_on_a_pinned_build_is_pose_unroutable():
    plain = ValueError("build_project: the emitted schematic's netlist (kicad-cli) splits "
                       "1 spec net(s) — First: spec net OUT is 2 nets [R1.2 | C1.1]")
    got = pins_refusal(plain, _circuit(_pinned_spec()))
    assert isinstance(got, SchematicBuildError) and got.code == "pose_unroutable"
    assert str(plain) in str(got) and got.__cause__ is plain
    assert got.detail["cause"] == "netlist_partition"
    structured = SchematicBuildError("net_split", "split", nets=["OUT"])
    got = pins_refusal(structured, _circuit(_pinned_spec()))
    assert (got.code, got.nets, got.parts) == ("pose_unroutable", ("OUT",), ("C1", "J2", "R1"))
    # a broken net no pinned part sits on keeps its own code
    unrelated = SchematicBuildError("net_split", "split", nets=["NOPE"])
    assert pins_refusal(unrelated, _circuit(_pinned_spec())) is unrelated
    # no pin, or another refusal: unchanged
    assert pins_refusal(plain, _circuit(_spec())) is plain
    other = ValueError("something else")
    assert pins_refusal(other, _circuit(_pinned_spec())) is other


def test_a_hierarchy_merges_its_sheets_blocks():
    result: dict = {}
    block = {"asked": 1, "kept": 1, "frame": [0, 0], "parts": [{"ref": "R1"}],
             "motifs_withdrawn": []}
    note_schematic_pins(result, [{"name": "a", "schematic_pins": block}, {"name": "b"}])
    assert result["schematic_pins"]["parts"] == [{"ref": "R1", "sheet": "a"}]
    empty: dict = {}
    note_schematic_pins(empty, [{"name": "b"}])
    assert empty == {}


@_KICAD
def test_every_pin_is_on_the_emitted_sheet(tmp_path):
    res = _build(_pinned_spec(), tmp_path / "b")
    pins = res["schematic_pins"]
    assert pins["asked"] == pins["kept"] == 4
    have = extract_part_positions(tmp_path / "b" / "t.kicad_sch")
    for p, at, rot in zip(_spec()["parts"], _SCH, _ROT, strict=True):
        (x, y), r = have[p["ref"]]
        assert (x, y) == pytest.approx(at, abs=1e-6) and r % 360 == rot
    assert res["netlist_partition"]["ok"]
    # rc_lowpass would have re-posed R1 and C1: it yields to the pins, and says so
    assert {m["motif"] for m in pins["motifs_withdrawn"]} == {"rc_lowpass"}


@_KICAD
def test_a_rotation_only_pin_is_kept(tmp_path):
    spec = _spec()
    spec["parts"][1]["sch_rotation_deg"] = 0
    res = _build(spec, tmp_path / "b")
    assert res["schematic_pins"]["kept"] == 1
    (_xy, rot) = extract_part_positions(tmp_path / "b" / "t.kicad_sch")["R1"]
    assert rot % 360 == 0
    assert res["netlist_partition"]["ok"]


@_KICAD
def test_build_project_refuses_two_pins_on_one_point(tmp_path):
    spec = _pinned_spec()
    spec["parts"][2]["sch_at_mm"] = spec["parts"][1]["sch_at_mm"]
    with pytest.raises(SchematicBuildError) as e:
        _build(spec, tmp_path / "b")
    assert e.value.code == "pose_conflict" and set(e.value.parts) == {"R1", "C1"}


@_KICAD
def test_no_pin_no_block(tmp_path):
    assert "schematic_pins" not in _build(_spec(), tmp_path / "b")


def test_two_units_of_a_part_on_one_point_are_pose_conflict():
    spec = {"parts": [
        {"ref": "U1", "value": "LM358", "footprint": "SOIC-8", "unit": 1,
         "sch_at_mm": [50.8, 50.8]},
        {"ref": "U1", "value": "LM358", "footprint": "SOIC-8", "unit": 2,
         "sch_at_mm": [50.8, 50.8]},
        {"ref": "R1", "value": "1k", "footprint": "0805", "sch_at_mm": [76.2, 50.8]}],
        "nets": []}
    circuit = _circuit(spec)
    circuit = replace(circuit, parts=[replace(p, ref=n) for n, p in pin_names(circuit)])
    with pytest.raises(SchematicBuildError) as e:
        sch_pins.validate(sch_pins.pins_of(circuit), {p.ref: p for p in circuit.parts}, None)
    assert (e.value.code, e.value.parts) == ("pose_conflict", ("U1#u1", "U1#u2"))

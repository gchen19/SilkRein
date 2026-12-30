"""#78 — a capacitor that bridges two pins of one IC side is seated on those pins.

A bootstrap capacitor (BOOT to SW) left behind its IC shipped BOOT as two
labels. ``sch_gd/cap_bridge`` seats it on the BOOT pin's axis, and one neighbour
on its own pin when that neighbour is what the seat runs into.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.schematic.authoring.sch_gd import cap_bridge as cb
from silkrein.schematic.authoring.sch_gd import open_lanes as ol
from silkrein.schematic.authoring.sch_gd.verification import golden

from tests._tps56a37_assets import tps56a37_symbol  # noqa: F401  (autouse)
from tests._withheld_data import require_spec


@pytest.fixture
def sheet(monkeypatch):
    """U1: BOOT 1, SW 2, MODE 3, FB 4 on the right, EN 5 on the left, GND 6.
    C1 bridges BOOT-SW, R1 hangs on MODE, R2 on EN. BOOT is on labels."""
    side = {"1": 1, "2": 1, "3": 1, "4": 1, "5": -1, "6": None}
    monkeypatch.setattr(cb, "_side", lambda _res, _hub, pad: side[pad])
    monkeypatch.setattr("silkrein.schematic.authoring.sch.geometry.pin_world_position",
                        lambda _part, pad, _cat: (0.0, 2.54 * int(pad)))
    monkeypatch.setattr(ol, "converted_nets", lambda _b: {"BOOT": {}})
    monkeypatch.setattr(ol, "_labels", lambda _r: frozenset({"BOOT"}))
    nets = {"BOOT": [("U1", "1"), ("C1", "1")], "SW": [("U1", "2"), ("C1", "2"), ("L1", "1")],
            "MODE": [("U1", "3"), ("R1", "1")], "FB": [("U1", "4"), ("R3", "1")],
            "EN": [("U1", "5"), ("R2", "1")],
            "GND": [("U1", "6"), ("R1", "2"), ("R2", "2"), ("R3", "2")],
            "VOUT": [("L1", "2")]}
    refs = ("U1", "C1", "L1", "R1", "R2", "R3")
    res = SimpleNamespace(parts=dict.fromkeys(refs), ref_bboxes=dict.fromkeys(refs, (0, 0, 1, 1)),
                          lane_owned=frozenset(), coupled_decaps=frozenset(), pinned_report={},
                          catalog=None, layer2={"engaged": []})
    return res, nets


def _circuit(nets):
    return SimpleNamespace(nets=[SimpleNamespace(name=n, nodes=m) for n, m in nets.items()])


def test_a_bootstrap_cap_is_a_bridge_by_shape(sheet):
    res, nets = sheet
    (b,) = cb.bridges(res, _circuit(nets))
    assert (b["ref"], b["net"], b["other"], b["hub"], b["pad"]) == ("C1", "BOOT", "SW", "U1", "1")


@pytest.mark.parametrize("change", ["other side", "rail", "third member", "owned", "resistor"])
def test_what_is_not_a_bridge(sheet, change):
    res, nets = sheet
    if change == "other side":          # the far net leaves the IC on the left
        nets["SW"][0], nets["EN"][0] = ("U1", "5"), ("U1", "2")
    elif change == "rail":              # a decoupler across its own supply pins
        nets["+5V"] = nets.pop("SW")
    elif change == "third member":      # a series boot resistor or a boot diode
        nets["BOOT"].append(("D1", "1"))
    elif change == "owned":
        res.layer2["engaged"] = [{"template": "fb_divider", "owns_refs": ["C1"]}]
    else:
        nets["BOOT"][1], nets["SW"][1] = ("R9", "1"), ("R9", "2")
        res.parts["R9"], res.ref_bboxes["R9"] = None, (0, 0, 1, 1)
    assert cb.bridges(res, _circuit(nets)) == []


def test_neighbours_are_the_sides_other_companions_nearest_first(sheet):
    res, nets = sheet
    circuit = _circuit(nets)
    (b,) = cb.bridges(res, circuit)
    # not L1 (on the bridge's own SW), not R2 (the other side)
    assert cb.neighbours(res, circuit, b) == [("3", "R1"), ("4", "R3")]


def test_a_posed_part_gives_up_its_lane_shift():
    got = cb._combo({"open_lanes": "C1:2.54,0;R7:0,2.54", "pin_anchor": True},
                    {"U1.1": [("series", "C1", 5.08)]})
    assert got == {"open_lanes": "R7:0,2.54", "pin_anchor": True,
                   "pin_pose": "U1.1=series.C1:5.08"}


def _search(monkeypatch, sheet, verdicts):
    """``search`` with each trial's refusal read off ``verdicts`` in turn."""
    res, nets = sheet
    seen: list = []
    monkeypatch.setattr(ol, "shipped", lambda _s, _c: res)

    def judge(_ctx, combo, _cur, _area):
        seen.append(combo["pin_pose"])
        return verdicts[len(seen) - 1] if len(seen) <= len(verdicts) else "refused"
    monkeypatch.setattr(cb, "_judge", judge)
    combo = {"pin_anchor": True}
    out = cb.search(SimpleNamespace(spec={}, circuit=_circuit(nets)), combo, 1.0)
    return combo, out, seen


def test_a_seat_in_a_neighbours_way_is_tried_with_that_neighbour_seated(monkeypatch, sheet):
    _c, out, seen = _search(monkeypatch, sheet, ["puts a power glyph on a part", None])
    assert seen == ["U1.1=series.C1:5.08", "U1.1=series.C1:5.08;U1.3=series.R1:5.08"]
    assert out["pin_pose"] == seen[1]


def test_a_seat_that_wires_nothing_buys_no_neighbour_builds(monkeypatch, sheet):
    combo, out, seen = _search(monkeypatch, sheet, ["no net comes off labels"] * 2)
    assert out is combo and seen == ["U1.1=series.C1:5.08", "U1.1=series.C1:10.16"]


def test_the_search_is_bounded_and_yields_to_poses_already_there(monkeypatch, sheet):
    monkeypatch.setattr(cb, "MAX_TRIALS", 4)
    combo, out, seen = _search(monkeypatch, sheet, [])
    assert out is combo and len(seen) == 4
    posed = {"pin_pose": "U1.9=series.R9:5.08"}
    assert cb.search(SimpleNamespace(spec={}, circuit=None), posed, 1.0) is posed


def test_a_seat_a_plates_width_from_another_body_is_crowded():
    """lt8640: C4 on BST's row and C5 on the next, 1.02 mm apart along the rows and
    overlapping across them. No body touches; the blind judge read one part."""
    res = SimpleNamespace(ref_bboxes={"C4": (133.86, 90.68, 135.38, 94.74),
                                      "C5": (136.4, 88.14, 137.92, 92.2), "J1": None})
    assert cb.crowded(res, {"C4"}) and not cb.crowded(res, {"J1"})
    res.ref_bboxes["C5"] = (136.7, 88.14, 138.2, 92.2)
    assert not cb.crowded(res, {"C4"})


def test_tps56a37_ships_boot_as_a_wire():
    """On the combo the golden records, BOOT is drawn and the sheet gains no LETHAL or
    HARD over the build without the poses."""
    rec = json.loads((golden.GOLDEN_DIR / "tps56a37.combo.json").read_text())["combo"]
    assert rec.get("pin_pose") == "U1.7=series.C5:5.08"
    spec = golden.load_spec("tps56a37")
    plain = {k: v for k, v in rec.items() if k != "pin_pose"}
    with_pose, without = ol.shipped(spec, rec), ol.shipped(spec, plain)
    if with_pose is None:  # what ``ol.shipped`` makes of a missing vendor symbol
        require_spec(spec)
    assert "BOOT" in ol._labels(without) and "BOOT" not in ol._labels(with_pose)
    assert ol._labels(with_pose) < ol._labels(without)
    assert not cb.crowded(with_pose, {"C5", "R3"})
    ctx = SimpleNamespace(spec=spec, circuit=parse_spec(spec, strict=False))
    assert ol.step_refusal(ctx, (rec, with_pose), (plain, without), ol.ink_area(without),
                           rewired_owe=False) is None

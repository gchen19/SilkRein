"""Pin-1 and cathode marks compared with the pads (#575)."""
from __future__ import annotations

import pytest
import sexpdata
from silkroute.core import sexpr
from silkroute.parts.footprints.diff import exposed_lands
from silkroute.parts.footprints.package_reference import footprint_roots
from silkroute.parts.footprints.pad_land import pads_box
from silkroute.parts.footprints.parse import parse_kicad_mod
from silkroute.parts.footprints.pin1_mark import cathode_pin, marked_pad, misplaced_mark

from tests._footprint_text import box, footprint, pad, soic8, write


@pytest.mark.parametrize(("names", "cathode"), [
    ({"1": "K", "2": "A"}, "1"), ({"1": "A", "2": "K"}, "2"), ({"1": "C", "2": "A"}, "1"),
    ({"1": "Anode", "2": "Cathode"}, "2"), ({"1": "CATHODE (K)", "2": "ANODE (A)"}, "1"),
    ({"1": "A", "2": "COM"}, "2"),
    # no diode, or nothing that says so
    ({"1": "1", "2": "2"}, None), ({"1": "K1", "2": "K2"}, None), ({"1": "+", "2": "-"}, None),
    ({"1": "K", "2": "A", "3": "NC"}, None), ({}, None),
])
def test_the_cathode_is_read_from_the_pin_names(names, cathode):
    assert cathode_pin(names) == cathode


@pytest.mark.parametrize(("names", "cathode"), [
    ({"1": "+", "2": "-"}, "2"), ({"1": "-", "2": "+"}, "1"), ({"1": "\u2212", "2": "+"}, "1"),
    ({"-": "", "+": ""}, "-"), ({"CATHODE": None, "ANODE": None}, "CATHODE"),
    ({"1": "Kathode", "2": ""}, "1"), ({"1": "+", "2": "+"}, None), ({"1": "", "2": ""}, None)])
def test_a_diodes_signs_and_pad_labels_name_its_ends(names, cathode):
    assert cathode_pin(names, diode=True) == cathode


def test_a_lone_c_or_a_plus_makes_no_diode():
    """A capacitor's + is its pin 1, and a transistor has a C."""
    assert cathode_pin({"1": "+", "2": "-"}, diode=False) is None
    assert cathode_pin({"1": "C", "2": "B"}, diode=False) is None
    assert cathode_pin({"1": "A", "2": "K"}, diode=False) == "2"


@pytest.mark.parametrize("family", ["SOD-123", "0603", "DFN1006-2", "EIA-3528-21", "MYSTERY"])
def test_the_builder_and_the_verdict_read_the_same_cathode(family):
    """The builder draws the mark at one end and the verdict looks for it there."""
    from silkroute.parts.extraction.explicit_land import cathode_number
    from silkroute.parts.extraction.models import FootprintExtraction
    said = ("+", "-", "K", "A", "C", "Cathode", "ANODE (A)", "Cathode band", "K1", "1", "", "NC",
            "A/K", "COM")
    for one in said:
        for two in said:
            e = FootprintExtraction.model_validate({
                "part_number": "X", "package_family": family, "pin_count": 2,
                "pads": [{"number": n, "position_mm": [x, 0], "size_mm": [1, 1], "shape": "rect"}
                         for n, x in (("1", -1), ("2", 1))],
                "pins": [{"number": n, "name": name, "function": "passive"}
                         for n, name in (("1", one), ("2", two))]})
            drawn, assumed = cathode_number(e, family)
            read = marked_pad(family, {"1": one, "2": two})
            assert (None if assumed else drawn) == read, (one, two)


_TANTALUMS = ("EIA-3528-21", "CP_EIA-3528-21", "CP_EIA-3528-21_Kemet-B", "Tantalum Case B",
              "CASE-B", "B case", "3528-21", "Tantalum-B (3528)", "MOLDED TANTALUM B",
              "CP_Elec_4x5.4", "SMD Aluminum Electrolytic")
_DIODES = ("SOD-123", "D_SMA", "SMB (DO-214AA)", "LED_0603", "LED 0603", "0603 LED", "PLCC-2",
           "PowerDI-123", "MiniMELF", "SMF")


@pytest.mark.parametrize(("plus", "minus"), [
    ("Anode", "Cathode"), ("A", "K"), ("ANODE (+)", "CATHODE (-)"), ("+", "-"), ("+", "\u2212"),
    ("Positive", "Negative"), ("(+)", "(-)"), ("+", "")])
def test_a_capacitor_is_marked_at_its_plus_end_and_a_diode_at_its_cathode(plus, minus):
    for one, two, positive in ((plus, minus, "1"), (minus, plus, "2")):
        names = {"1": one, "2": two}
        negative = "2" if positive == "1" else "1"
        assert {f: marked_pad(f, names) for f in _TANTALUMS} == dict.fromkeys(_TANTALUMS, positive)
        assert {f: marked_pad(f, names) for f in _DIODES} == dict.fromkeys(_DIODES, negative)


@pytest.mark.parametrize("family", ["MYSTERY", "CASE 403A", "3528", "SMA CASE B", "", None])
def test_a_package_that_may_hold_either_gets_no_mark(family):
    """CASE 403A is a diode's and CASE B a tantalum's; a 3528 is both."""
    assert marked_pad(family, {"1": "Anode", "2": "Cathode"}) is None


def test_a_chip_is_a_diode_when_its_cathode_is_called_k():
    assert marked_pad("0603", {"1": "A", "2": "K"}) == "2"
    assert marked_pad("1206", {"1": "Anode", "2": "Cathode"}) is None
    assert marked_pad("DFN1006-2", {"1": "Cathode", "2": "Anode"}) == "1"
    assert marked_pad("DFN1006-2", {"1": "+", "2": "-"}) is None


def _marked(tmp_path, text: str, wanted: str) -> str | None:
    fp = parse_kicad_mod(write(tmp_path / "a.kicad_mod", text))
    return misplaced_mark(fp, {p.number: pads_box([p]) for p in fp.pads if p.number}, wanted)


def _dot(x: float, y: float) -> str:
    return (f'(fp_circle (center {x:g} {y:g}) (end {x + 0.2:g} {y:g}) '
            '(stroke (width 0.12) (type solid)) (fill solid) (layer "F.SilkS"))')


@pytest.mark.parametrize(("x", "y", "said"), [
    (-3.7, -1.9, None), (3.7, 1.9, "at pad 5"), (3.7, -1.9, "at pad 8")])
def test_a_dot_belongs_to_the_pad_it_is_next_to(tmp_path, x, y, said):
    text = soic8().rstrip(")\n") + "))\n" + _dot(x, y) + ")"
    found = _marked(tmp_path, text, "1")
    assert (found is None) if said is None else (said in found and "pad 1 is" in found)


def _diode(bar: float | None) -> str:
    drawn = [] if bar is None else [
        (f'(fp_line (start {bar:g} -1) (end {bar:g} 1) (stroke (width 0.12) (type solid)) '
         '(layer "F.SilkS"))')]
    return footprint("D", [pad("1", -1.65, 0, 0.9, 1.2), pad("2", 1.65, 0, 0.9, 1.2)],
                     box("F.Fab", 2.7, 1.6), *drawn)


@pytest.mark.parametrize(("bar", "cathode", "wrong"), [
    (-2.4, "1", False), (2.4, "1", True), (-2.4, "2", True), (2.4, "2", False),
    (0.0, "2", False), (None, "1", False)])
def test_a_bar_belongs_to_the_pad_it_is_drawn_at(tmp_path, bar, cathode, wrong):
    assert (_marked(tmp_path, _diode(bar), cathode) is not None) is wrong


@pytest.mark.skipif(not footprint_roots(), reason="KiCad footprint libraries not installed")
@pytest.mark.parametrize("lib", ["Package_SO", "Package_QFP", "Package_TO_SOT_SMD"])
def test_kicads_own_marks_are_right(lib):
    """Every footprint of the library with a pad 1, exposed pads left out."""
    wrong = []
    for path in sorted((footprint_roots()[0] / f"{lib}.pretty").glob("*.kicad_mod"))[::4]:
        fp = parse_kicad_mod(path)
        lands: dict[str, list] = {}
        for p in fp.pads:
            if p.number not in {"", *exposed_lands(fp)} and p.pad_type != "np_thru_hole":
                lands.setdefault(p.number, []).append(p)
        if "1" in lands and misplaced_mark(
                fp, {n: pads_box(ps) for n, ps in lands.items()}, "1"):
            wrong.append(path.stem)
    assert wrong == []


@pytest.mark.skipif(not footprint_roots(), reason="KiCad footprint libraries not installed")
def test_renumbered_from_another_corner_the_mark_is_wrong(tmp_path):
    root = sexpr.loads((footprint_roots()[0] / "Package_QFP.pretty"
                        / "LQFP-48_7x7mm_P0.5mm.kicad_mod").read_text())
    for p in sexpr.find_all(root, "pad"):
        p[1] = str((int(p[1]) + 11) % 48 + 1)
    assert "at pad 13" in _marked(tmp_path, sexpdata.dumps(root), "1")

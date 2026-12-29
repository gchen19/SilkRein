"""A part is compared with KiCad's footprint of its own form (#884).

EasyEDA's ``LS`` is the width over a DIP's spread leads as often as its row spacing,
and a TO-220 that lies on the board is another footprint than one that stands.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
from silkrein.parts.extraction import part_verification
from silkrein.parts.extraction.generate_part_result import GeneratePartResult
from silkrein.parts.extraction.turned_part import turned_footprint, verify_in_any_turn
from silkrein.parts.footprints.flat_tabs import spelled_out, tab_hole_numbers, tab_side
from silkrein.parts.footprints.package_reference import query_from_footprint
from silkrein.parts.footprints.parse import parse_kicad_mod

from tests._footprint_text import THT, dip8, footprint, pad, symbol, write

TAB_DOWN, TAB_UP = -16.7, 16.7


def _to(name: str, leads: int = 3, *, pitch: float = 2.54, tab: float | None = None,
        tab_number: str = "", backwards: bool = False) -> str:
    """Leads in a row from left to right, and the tab's mounting hole."""
    xs = [pitch * i for i in range(leads)]
    pads = [pad(str(i), x, 0, 1.9, 2, kind="thru_hole oval", layers=THT, extra="(drill 1.1)")
            for i, x in enumerate(reversed(xs) if backwards else xs, 1)]
    if tab is not None:
        kind, size = ("thru_hole circle", 5.7) if tab_number else ("np_thru_hole circle", 3.5)
        pads.append(pad(tab_number, xs[-1] / 2, tab, size, size, kind=kind, layers=THT,
                        extra="(drill 3.5)"))
    return footprint(name, pads, attr="through_hole")


@pytest.fixture(autouse=True)
def library(tmp_path, monkeypatch) -> Path:
    root = tmp_path / "stock"
    dips, tos = root / "Package_DIP.pretty", root / "Package_TO_SOT_THT.pretty"
    write(dips / "DIP-8_W7.62mm.kicad_mod", dip8())
    write(dips / "DIP-8_W10.16mm.kicad_mod", dip8(span=10.16))
    write(dips / "SMDIP-8_W9.53mm.kicad_mod", dip8(
        span=9.53, land=(2, 1.78), kind="smd rect", layers='"F.Cu" "F.Mask"', drill=None))
    for code, leads, pitch in (("220", 2, 5.08), ("220", 3, 2.54), ("247", 3, 5.45),
                               ("247", 4, 2.54)):
        for form, tab in (("Vertical", None), ("Horizontal_TabDown", TAB_DOWN),
                          ("Horizontal_TabUp", TAB_UP)):
            name = f"TO-{code}-{leads}_{form}"
            write(tos / f"{name}.kicad_mod", _to(name, leads, pitch=pitch, tab=tab))
    monkeypatch.setattr("silkrein.parts.footprints.package_reference.footprint_roots",
                        lambda: [root])
    return root


def _verdict(tmp_path: Path, text: str) -> dict:
    fp = parse_kicad_mod(Path("x"), text=text)
    pins = sorted({p.number for p in fp.pads if p.number})
    result = GeneratePartResult(
        ok=True, part_number="ZZ1234", source="cern",
        kicad_mod_path=write(tmp_path / "out" / f"{fp.name}.kicad_mod", text),
        kicad_sym_path=symbol(tmp_path / "out" / "x.kicad_sym", pins))
    verify_in_any_turn(result, lambda r: part_verification.verify(
        r, None, package_lookup=True, trusted_source=False))
    said = " ".join(result.verification["reasons"])
    reference = (result.verification["reference"] or {}).get("name", "").split(":")[-1]
    return {"status": result.verification["status"], "said": said, "reference": reference}


# --- the rows of a DIP -------------------------------------------------------------------

@pytest.mark.parametrize(("span", "drawn", "status", "reference", "word"), [
    ("7.6", 7.62, "confirmed", "DIP-8_W7.62mm", ""),
    ("9.1", 7.62, "confirmed", "DIP-8_W7.62mm", ""),          # LM358P
    ("10.9", 7.62, "confirmed", "DIP-8_W7.62mm", ""),
    # spread leads of the narrow DIP, or the straight ones of a wide one
    ("10.2", 7.62, "unconfirmed", "DIP-8_W7.62mm", "between rows 10.16 mm apart"),
    ("10.2", 10.16, "confirmed", "DIP-8_W10.16mm", ""),
    # leads do not spread inwards
    ("7.6", 10.16, "contradicted", "DIP-8_W7.62mm", "the size is not"),
])
def test_a_lead_span_is_not_always_the_row_spacing(tmp_path, span, drawn, status, reference,
                                                   word):
    name = f"DIP-8_L9.4-W6.4-P2.54-LS{span}-BL"
    verdict = _verdict(tmp_path, dip8(name, span=drawn))
    assert (verdict["status"], verdict["reference"]) == (status, reference), verdict["said"]
    assert word in verdict["said"]


@pytest.mark.parametrize(("body", "span"), [("9.0", "11.5"), ("8.4", "10.9"), ("7.9", "9.1")])
def test_a_wide_body_still_needs_wide_rows(tmp_path, body, span):
    """The name says more than 7.62 mm, and this body usually has its rows further apart."""
    verdict = _verdict(tmp_path, dip8(f"DIP-8_L9.4-W{body}-P2.54-LS{span}-BL", span=7.62))
    assert verdict["status"] != "confirmed", verdict["said"]


# --- parts that lie on the board -------------------------------------------------------------

@pytest.mark.parametrize(("name", "form"), [
    ("TO-220-2-H", "TO-220-2_HORIZONTAL_TABDOWN"), ("TO-247-hflip", "TO-247_HORIZONTAL_TABUP"),
    ("TO-220-h_a", "TO-220_HORIZONTAL_TABDOWN"), ("TO-247-4L-V", "TO-247-4L_VERTICAL"),
    ("TO-220-3", "TO-220-3"), ("TO-220-3_Vertical", "TO-220-3_Vertical"), ("SOT-23-H", "SOT-23-H"),
])
def test_the_form_is_read_from_the_suffix(name, form):
    assert spelled_out(name) == form


@pytest.mark.parametrize(("name", "leads", "pitch", "number", "reference"), [
    ("TO-220-2-H", 2, 5.08, "3", "TO-220-2_Horizontal_TabDown"),
    ("TO-220-H", 3, 2.54, "4", "TO-220-3_Horizontal_TabDown"),
    ("TO-247-h", 3, 5.45, "4", "TO-247-3_Horizontal_TabDown"),
    ("TO-247-hflip", 3, 5.45, "4", "TO-247-3_Horizontal_TabUp"),
])
def test_a_numbered_tab_hole_is_no_lead(tmp_path, name, leads, pitch, number, reference):
    flipped = name.endswith("flip")
    text = _to(name, leads, pitch=pitch, tab=TAB_DOWN, tab_number=number, backwards=flipped)
    verdict = _verdict(tmp_path, text)
    assert (verdict["status"], verdict["reference"]) == ("unconfirmed", reference), verdict["said"]
    assert f"mounting hole is land {number} here" in verdict["said"]


@pytest.mark.parametrize("name", ["TO-220-H", "TO-247-h"])
@pytest.mark.parametrize("number", ["1", "2", "3"])
def test_a_tab_on_a_leads_net_is_asked(tmp_path, name, number):
    """It may be the wrong lead. KiCad's plain hole says nothing about it."""
    text = _to(name, pitch=5.45 if "247" in name else 2.54, tab=TAB_DOWN, tab_number=number)
    verdict = _verdict(tmp_path, text)
    assert verdict["status"] == "unconfirmed", verdict["said"]
    assert f"mounting hole is joined to lead {number} here" in verdict["said"]


def test_a_plain_tab_hole_leaves_nothing_to_ask(tmp_path):
    verdict = _verdict(tmp_path, _to("TO-247-h", pitch=5.45, tab=TAB_DOWN))
    assert verdict["status"] == "confirmed", verdict["said"]
    assert "mounting hole" not in verdict["said"]


@pytest.mark.parametrize("name", ["TO-220-H", "TO-247-h", "TO-220-HFLIP", "TO-247-hflip"])
@pytest.mark.parametrize("number", ["", "4"])
def test_exchanged_outer_leads_are_refused(tmp_path, name, number):
    """The leads alone fit either way round. Only the tab shows that 1 and 3 are exchanged."""
    text = _to(name, pitch=5.45 if "247" in name else 2.54, tab=TAB_DOWN, tab_number=number,
               backwards=not name.lower().endswith("flip"))
    verdict = _verdict(tmp_path, text)
    assert verdict["status"] == "contradicted", verdict["said"]
    assert "numbered from the wrong end" in verdict["said"]


def test_wrong_leads_are_refused_whatever_the_tab(tmp_path):
    verdict = _verdict(tmp_path, _to("TO-247-h", pitch=5.0, tab=TAB_DOWN, tab_number="4"))
    assert verdict["status"] == "contradicted"


def test_a_high_voltage_to247_is_another_package(tmp_path):
    """Its leads 1 and 2 are close together and 3 is far away; KiCad has none."""
    fp = parse_kicad_mod(Path("x"), text=_to("TO-247-HV-v", pitch=5.45))
    assert query_from_footprint(fp) is None


def test_the_side_of_the_tab_does_not_depend_on_the_turn():
    text = _to("TO-220-H", tab=TAB_DOWN, tab_number="4")
    sides = {tab_side(parse_kicad_mod(Path("x"), text=turned_footprint(text, turn)))
             for turn in (0, 90, 180, 270)}
    assert sides == {-1}
    assert tab_side(parse_kicad_mod(Path("x"), text=_to("TO-220-HFLIP", tab=TAB_UP))) == 1
    assert tab_side(parse_kicad_mod(Path("x"), text=_to("TO-220-V"))) == 0


def test_a_lead_that_shares_the_tabs_number_stays_a_lead():
    text = _to("TO-220-4-H", 4, tab=TAB_DOWN, tab_number="4")
    assert tab_hole_numbers(parse_kicad_mod(Path("x"), text=text)) == []
    assert re.search(r'"4" thru_hole oval', text)

"""23 real parts, from their datasheets' numbers to a footprint and a symbol (#570).

``datasets/live_parts/<part>/truth.json`` holds what each datasheet prints, read by
hand twice. ``_live_parts.truth_extraction`` turns it into what a perfect extractor
would return, so these tests grade everything after the reading. Before #573 and
#574, 10 of the 23 footprints and 363 of 400 pin types were right.
"""
from __future__ import annotations

import pytest
from silkrein.parts.extraction.exposed_pad import exposed_pad_number
from silkrein.parts.extraction.generate import build_footprint_from_extraction
from silkrein.parts.extraction.symbol_build import build_symbol_from_extraction
from silkrein.parts.footprints.parse import parse_kicad_mod
from silkrein.parts.symbols.layout import PinSpec, with_types
from silkrein.parts.symbols.symbol_pins import read_symbol_pins

from tests import _live_parts as live

PARTS = sorted(live.PACKAGES)

#: Pins whose type differs from the datasheet's on purpose. A second pin of the
#: same supply or switch output is passive, as in KiCad's libraries: two outputs
#: on one net are an ERC error.
STACKED = {
    "MCP73831T-2ACI-MC": {"4"},             # VBAT, with pin 3
    "TPS546D24ARVFR": {"9", "10", "11", "12"},      # SW, with pin 8
    "TPS61088RHLR": {"5", "6", "7", "15", "16"},    # SW, with pin 4; VOUT, with pin 14
    "TPS62130RGTR": {"2", "3"},             # SW, with pin 1
    "TPS7A4700RGWR": {"20"},                # OUT, with pin 1
}


def _exposed(part: str) -> tuple[str | None, str | None]:
    """The exposed pad's label in the datasheet and its number in KiCad."""
    e = live.truth_extraction(part)
    label = live._exposed_number(live.load_truth(part))
    return label, (exposed_pad_number(e) if e.exposed_pad else label)


@pytest.mark.parametrize("part", PARTS)
def test_the_footprint_has_the_datasheets_copper(part, tmp_path):
    built = build_footprint_from_extraction(
        live.truth_extraction(part), tmp_path / "x.kicad_mod", run_kicad_drc=False)
    assert built.ok, built.error
    pads = [p for p in parse_kicad_mod(built.path).pads if (p.number or "").strip()]
    lands = [live.Land(p.number, *p.position_mm, *p.size_mm) for p in pads if not p.drill_mm]
    label, number = _exposed(part)
    truth = [live.Land(number if t.number == label else t.number, t.x, t.y, t.w, t.h)
             for t in live.truth_lands(part)]
    assert live.worst_error_mm(lands, truth) <= 0.01


@pytest.mark.parametrize("part", PARTS)
def test_the_symbol_has_every_pin_with_the_datasheets_type(part, tmp_path):
    built = build_symbol_from_extraction(live.truth_extraction(part), tmp_path / "x.kicad_sym")
    assert built.ok, built.error
    got = {p.number: p.electrical_type for p in read_symbol_pins(tmp_path / "x.kicad_sym")}
    label, number = _exposed(part)
    want = {number if str(p["number"]) == label else str(p["number"]): p["type"]
            for p in live.load_truth(part)["pins"]}
    assert set(got) == set(want)
    differs = {n for n, t in want.items() if got[n] != t}
    assert differs == STACKED.get(part, set())
    assert {got[n] for n in differs} <= {"passive"}


#: The switching converters of the set (all bucks but TPS61088, a boost: #811), and pins
#: that take an external part and have no name rule of their own (BOOT, COMP and SS have
#: one: ``test_support_pins_743``).
CONVERTERS = ("LMR33630ADDAR", "TPS54331DDAR", "TPS54331DR", "TPS546D24ARVFR", "TPS563201DDCR",
              "TPS61088RHLR", "TPS62130RGTR")
EXTERNAL_PART = {"DRV8825PWPR": {"CP1", "CP2", "VCP", "ISENA", "ISENB"},
                 "TAS5731MPHPR": {"PLL_FLTM", "PLL_FLTP", "OSC_RES"},
                 "TPS61088RHLR": {"FSW", "ILIM"}}


def test_pins_the_datasheets_label_differently_follow_one_rule():
    """#794: the I/O columns disagree on these, so the key does not copy them."""
    switch = [p for part in CONVERTERS for p in live.load_truth(part)["pins"]
              if p["name"] in ("SW", "PH")]
    assert len(switch) == 16
    assert {p["type"] for p in switch} == {"power_out"}
    labels = {p.get("datasheet_type", p["type"]) for p in switch}
    assert labels == {"power_out", "output", "bidirectional", "input"}
    for part, names in EXTERNAL_PART.items():
        pins = [p for p in live.load_truth(part)["pins"] if p["name"] in names]
        assert {p["name"] for p in pins} == names
        assert all(p["type"] == "passive" and p["datasheet_type"] != "passive" for p in pins)


@pytest.mark.parametrize("part", CONVERTERS)
def test_a_reader_that_follows_the_label_gets_the_switch_pins_right(part):
    """#1361: TPS61088 labels SW ``I``, and the symbol then had an input there."""
    pins = live.load_truth(part)["pins"]
    typed = {p.number: p.electrical_type for p in with_types([
        PinSpec(str(p["number"]), p["name"],
                live._FUNCTION[p.get("datasheet_type", p["type"])])
        for p in pins])}
    switch = [str(p["number"]) for p in pins if p["name"] in ("SW", "PH")]
    first, *stacked = switch
    assert typed[first] == "power_out"
    assert {typed[n] for n in stacked} <= {"passive"}


def test_the_antenna_keepout_reaches_the_footprint(tmp_path):
    built = build_footprint_from_extraction(
        live.truth_extraction("ESP32-S3-WROOM-1"), tmp_path / "x.kicad_mod", run_kicad_drc=False)
    text = built.path.read_text()
    assert "(keepout" in text and "(copperpour not_allowed)" in text

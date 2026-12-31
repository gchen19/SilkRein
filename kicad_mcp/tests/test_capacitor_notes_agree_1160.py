"""#1160: a capacitor with ``decouples`` got the same note twice, and one that named another pin of
its supply than the declared one, because that pin was nearer on the drawing."""
from __future__ import annotations

import collections
import re

import pytest
from silkrein.authoring.sheets import compose_sheets
from silkrein.core.cli import KiCadCli
from silkrein.parts.authoring.stock_symbols import stock_index
from silkrein.schematic.authoring.rule_layout.notes import served_in

from tests._circuits_366 import written
from tests._two_sheets_719 import saved

_PARTS = """
J1 | 5 V in | x2
U1 | AP2112K-3.3 | Regulator_Linear:AP2112K-3.3 | Package_TO_SOT_SMD:SOT-23-5
C1 | 1uF
C2 | 1uF
U2 | CP2102N | Interface_USB:CP2102N-Axx-xQFN24 |
  Package_DFN_QFN:QFN-24-1EP_4x4mm_P0.5mm_EP2.6x2.6mm
C4 | 4.7uF
C5 | 100nF
R6 | 1k
J2 | UART | x3
"""
# pin 5 is VIO, pin 6 VDD, pin 7 VREGIN
_NETS = """
+5V: J1.1 U1.1 U1.3 C1.1
+3V3: U1.5 C2.1 U2.5 U2.6 U2.7 C4.1 C5.1 R6.1
GND: J1.2 U1.2 C1.2 C2.2 U2.2 U2.25 C4.2 C5.2 J2.3
CP_RST: R6.2 U2.9
TXD: U2.21 J2.1
RXD: U2.20 J2.2
"""


@pytest.fixture(scope="module", autouse=True)
def _needs_kicad():
    try:
        KiCadCli()
    except FileNotFoundError:
        pytest.skip("kicad-cli is not installed")
    if "Interface_USB:CP2102N-Axx-xQFN24" not in stock_index():
        pytest.skip("KiCad's symbol libraries are not installed")


def _notes(folder, decouples):
    """The lines of the sheet's comments that name C4 or C5."""
    spec = written(_PARTS, _NETS)
    for p in spec["parts"]:
        if p["ref"] in decouples:
            p["decouples"] = decouples[p["ref"]]
    spec["clusters"] = [{"name": "ldo", "title": "Regulator", "parts": ["J1", "U1", "C1", "C2"]},
                        {"name": "br", "title": "Bridge", "parts": ["U2", "C4", "C5", "R6", "J2"]}]
    got = compose_sheets(saved(folder, spec), folder / "out", "x", effort="preview", render=False)
    assert got["ok"], got
    text = (folder / "out" / "main.kicad_sch").read_text()
    lines = [line for t in re.findall(r'\(text "((?:[^"\\]|\\.)*)"', text)
             for line in t.split("\\n")]
    return [line for line in lines if re.search(r"\bC[45]\b", line)]


@pytest.mark.parametrize("decouples", [
    {"C4": "U2.6", "C5": "U2.6"}, {"C4": "U2.6", "C5": "U2.7"}, {"C5": "U2.6"},
    {"C4": "U2", "C5": "U2"}],
    ids=["one pin", "a pin each", "the small one", "the chip"])
def test_the_notes_say_once_whom_a_capacitor_serves_and_name_its_pin(tmp_path, decouples):
    notes = _notes(tmp_path, decouples)
    served = collections.Counter()
    for line in notes:
        about = set(re.findall(r"\bC[45]\b", line)) & set(decouples)
        pins = {f"U2.{p}" for p in re.findall(r"\bU2(?:\.| pins? )(\d+)", line)}
        if "closest" not in line:  # the order in the row is another thing to say
            served.update(about)
        assert all(not pins or "." not in decouples[c] or decouples[c] in pins
                   for c in about), notes
    assert served and max(served.values()) == 1, notes


def test_without_a_declaration_the_nearest_pin_is_named(tmp_path):
    assert "C5 closest to U2 pin 5" in _notes(tmp_path, {})


def test_the_capacitors_that_a_note_places_are_read_from_it():
    assert served_in(["C4, C5: at U2 pin 6"]) == {"C4", "C5"}
    assert served_in(["C1-C3, Cbulk: at U2\npin 6\nC9: at U1"]) == {"C1", "C2", "C3", "Cbulk", "C9"}
    assert served_in(["C7: bypass\nU2 pin 6"]) == {"C7"}
    assert served_in(["C1: bypass, +3V3", "C2 is for U1.5", "C3: must be close to U2"]) == set()

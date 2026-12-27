"""#911 — a spec that lost which pin is on which net is not called exact.

A spec names a pin by (reference, number). ``U8`` below is a 4-pin display whose pins have
names and no numbers, as in the benchmark project the issue is about: all four become
``(U8, "")``, on four nets, and exchanging SCL and SDA gave the same spec with
``exact: true`` and no warning.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from silkrein.parts.authoring.pcb.spec_parse import _parse_net_nodes
from silkrein.schematic.authoring.sch_to_spec import netlist_check, sch_to_spec

from tests.test_schematic_to_spec_157 import _FX, _HID, _LIB, _R, _nl, _sym

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                               reason="kicad-cli not on PATH")
_PINS = ("VCC", "GND", "SCL", "SDA")
_AS_DRAWN = ("+3V3", "GND", "SCL", "SDA")
_EXCHANGED = ("+3V3", "GND", "SDA", "SCL")


def _oled(numbers) -> str:
    pins = "".join(
        f'\n\t\t\t\t(pin passive line (at -7.62 {3.81 - 2.54 * i:.2f} 0) (length 2.54) '
        f'(name "{name}" {_FX}) (number "{no}" {_FX}))'
        for i, (name, no) in enumerate(zip(_PINS, numbers, strict=True)))
    return (f'\n\t\t(symbol "Test:OLED"\n\t\t\t(exclude_from_sim no) (in_bom yes) (on_board yes)'
            f'\n\t\t\t(property "Reference" "U" (at 0 7 0) {_FX})'
            f'\n\t\t\t(property "Value" "OLED" (at 0 -7 0) {_FX})'
            f'\n\t\t\t(property "Footprint" "" (at 0 0 0) {_HID})'
            f'\n\t\t\t(symbol "OLED_1_1"{pins}))\n\t)')


def _sheet(folder: Path, nets, numbers=("", "", "", "")) -> Path:
    """U8 with its pins on ``nets``, and a resistor on each net so that it has two pins."""
    def label(net, x, y, i):
        return (f'\n  (global_label "{net}" (shape passive) (at {x:.2f} {y:.2f} 180) {_FX} '
                f'(uuid "eeeeeeee-0000-0000-0000-0000000000{i:02d}"))')
    body = f"""
  (symbol (lib_id "Test:OLED") (at 101.6 101.6 0) (unit 1) (exclude_from_sim no)
    (in_bom yes) (on_board yes) (dnp no) (uuid "aaaaaaaa-0000-0000-0000-000000000008")
    (property "Reference" "U8" (at 101.6 93 0) {_FX})
    (property "Value" "OLED" (at 101.6 110 0) {_FX})
    (property "Footprint" "" (at 101.6 101.6 0) {_HID})
    (instances (project "t" (path "/{_R}" (reference "U8") (unit 1)))))"""
    for i, net in enumerate(nets):
        body += label(net, 93.98, 97.79 + 2.54 * i, i)
    for i, net in enumerate(_AS_DRAWN):
        x = 25.4 + 12.7 * i
        body += _sym(f"aaaaaaaa-0000-0000-0000-00000000001{i}", x, 50.8,
                     [(f"/{_R}", f"R{i + 1}")]) + label(net, x, 46.99, 10 + i)
    lib = _LIB.rstrip()[:-1].rstrip() + _oled(numbers)
    folder.mkdir()
    sch = folder / "t.kicad_sch"
    sch.write_text('(kicad_sch (version 20250114) (generator "eeschema") '
                   f'(generator_version "9.0") (uuid "{_R}")\n  (paper "A4")\n\t{lib}{body}'
                   '\n  (sheet_instances (path "/" (page "1")))\n  (embedded_fonts no))\n')
    return sch


def _nodes(res: dict) -> dict:
    return {n["name"]: sorted(map(tuple, n["nodes"])) for n in res["spec"]["nets"]}


@needs_cli
@pytest.mark.parametrize("nets_from", ["kicad", "drawing"])
def test_an_exchange_on_a_symbol_without_pin_numbers_is_not_read_as_exact(tmp_path, nets_from):
    a, b = (sch_to_spec(_sheet(tmp_path / name, nets), nets_from=nets_from)
            for name, nets in (("a", _AS_DRAWN), ("b", _EXCHANGED)))
    for res in (a, b):
        check = res["netlist_check"]
        assert check["checked"] and not check["exact"] and not check["nets"]["exact"]
        said = [w for w in res["warnings"] if w.startswith("U8: ")]
        assert len(said) == 1 and "pins with no number" in said[0]
        assert "its own number" in said[0]
    if nets_from == "kicad":
        assert _nodes(a) == _nodes(b)                 # the spec itself cannot tell them apart,
        assert len(a["warnings"]) == 1                # nothing else is wrong with it,
        assert "SCL on SCL" in a["warnings"][0] and "SCL on SDA" in b["warnings"][0]
        (row,) = b["netlist_check"]["nets"]["ambiguous"]
        assert (row["ref"], row["pin"]) == ("U8", "")
        assert {o["pin_name"]: o["net"] for o in row["on"]} == dict(
            zip(_PINS, _EXCHANGED, strict=True))      # and the report can


@needs_cli
def test_the_same_symbol_with_numbers_is_exact(tmp_path):
    a, b = (sch_to_spec(_sheet(tmp_path / name, nets, "1234"))
            for name, nets in (("a", _AS_DRAWN), ("b", _EXCHANGED)))
    for res in (a, b):
        assert res["netlist_check"]["exact"] and res["warnings"] == []
        assert res["netlist_check"]["nets"]["ambiguous_pins"] == 0
    assert _nodes(a) != _nodes(b)


def _check(nets: dict) -> dict:
    refs = sorted({r for nodes in nets.values() for r, _ in nodes})
    spec = {"parts": [{"ref": r} for r in refs],
            "nets": [{"name": n, "nodes": [list(p) for p in nodes]}
                     for n, nodes in nets.items() if len(nodes) > 1]}
    return netlist_check(spec, _nl(refs, nets))


def test_one_key_on_two_nets_is_ambiguous_whatever_the_number():
    r = _check({"A": [("U1", "3"), ("R1", "1")], "B": [("U1", "3"), ("R1", "2")]})
    assert not r["exact"] and r["parts"]["exact"]
    assert [(p["ref"], p["pin"]) for p in r["nets"]["ambiguous"]] == [("U1", "3")]
    # the other pin is not connected: the spec has one net, and still not which pin is on it
    r = _check({"A": [("U1", ""), ("R1", "1")], "unconnected-(U1-NC-Pad)": [("U1", "")]})
    assert not r["exact"] and r["nets"]["ambiguous_pins"] == 1


def test_pins_that_share_a_number_on_one_net_are_not_ambiguous():
    """A connector's four shield tabs, all numbered SH, all on GND."""
    r = _check({"GND": [("J1", "SH"), ("J1", "SH"), ("R1", "1")], "A": [("J1", "1"), ("R1", "2")]})
    assert r["exact"] and r["nets"]["ambiguous"] == []


@pytest.mark.parametrize("pad,said", [("", "have no number"), ("3", "One physical pad")])
def test_the_refusal_of_such_a_spec_says_the_pins_have_no_number(pad, said):
    owner: dict = {}
    kw = {"seen_units": {"U8": {None}}, "pad_owner": owner, "allow_pad_conflicts": False}
    _parse_net_nodes(n={"name": "SCL", "nodes": [["U8", pad]]}, i=0, **kw)
    with pytest.raises(ValueError, match="two different nets") as exc:
        _parse_net_nodes(n={"name": "SDA", "nodes": [["U8", pad]]}, i=1, **kw)
    assert said in str(exc.value) and "U8" in str(exc.value)

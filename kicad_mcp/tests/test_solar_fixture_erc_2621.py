"""SR-2621 — the solar fixtures named nets KiCad cannot draw, and typed pins ERC cannot pass.

solar_charger_full's default build shipped 5 ERC errors. Neither kind was the writer's:

* 3 ``label_dangling`` — ``Net-(U6-Pad3)``, ``Net-(U6-Pad4)``, ``Net-(J4-Pad7)``. The
  extractor gave every unwired pin a ``Net-(<ref>-Pad<n>)`` single-pin net, including the
  three whose electrical type is ``no_connect`` (TPS2514A ``NC``, the SWD header's
  ``KEY``). KiCad will not join such a pin to a label: the label dangles and the netlist
  still says ``unconnected-(U6-NC-Pad3)`` (the real board's name), which is also the
  build's three ``netlist_partition.renamed`` rows. Not in the spec, the pin is an
  un-netted pad and the writer draws a ``(no_connect)`` on it.
* 2 ``pin_to_pin`` — MAX38641 ``OUT`` typed ``output`` under +3V0's PWR_FLAG, and
  TPS22917 ``QOD`` (``open_collector``) tied to ``VOUT`` as its datasheet allows. The real
  project's own ERC carries both; the generator now re-types the two pins in the
  fixture's symbol copies (``_PIN_TYPE_FIXES``).

#1078 — the same kind again: once #571 put U3.15 on GND, BQ25622 ``GND`` and MAX38641
``GND``, both typed ``power_out``, met on one net. The weekly build showed it after two
hours; ``test_no_net_ties_two_clashing_pins`` reads it off the spec, by KiCad's own matrix
(#1116).

All cheap: no emit.
"""
from __future__ import annotations

import importlib.util
import json
import re
from itertools import combinations
from pathlib import Path

import pytest

_PKG = Path(__file__).resolve().parents[1]
_SOLAR = _PKG.parent / "solar_charger"
_CORPUS = _PKG / "tests" / "datasets" / "hand_authored_references"
_LARGE = ("solar_mcu_display", "solar_charger_pd", "solar_charger_full")


def _pin_types(block: str) -> dict[str, str]:
    return {m.group(2): m.group(1) for m in re.finditer(
        r'\(pin (\w+) \w+(?:(?!\(pin ).)*?\(number "([^"]*)"', block, re.DOTALL)}


def _spec(name: str) -> dict:
    return json.loads((_CORPUS / name / "spec.json").read_text())


@pytest.mark.parametrize(("sheet", "ref", "pad"), [
    ("charger_and_usb_pd", "U6", "3"),
    ("charger_and_usb_pd", "U6", "4"),
    ("mcu_touch_display", "J4", "7"),
])
def test_extractor_drops_a_lone_no_connect_type_pin(sheet, ref, pad):
    """The pin is in no extracted net — not as the invented ``Net-(U6-Pad3)``."""
    from kicad_mcp.authoring.sch_extractor import extract_spec
    src = _SOLAR / f"{sheet}.kicad_sch"
    if not src.exists():
        pytest.skip(f"{src} not present")
    spec = extract_spec(src)
    on = [n["name"] for n in spec["nets"] if [ref, pad] in [list(x) for x in n["nodes"]]]
    assert on == [], f"{ref}.{pad} (a no_connect-typed pin) extracted onto {on}"


def test_extractor_keeps_a_lone_pin_of_another_type():
    """Only the NC type is dropped: J4.8 (``NC/TDI``, typed ``output``) stays a net."""
    from kicad_mcp.authoring.sch_extractor import extract_spec
    src = _SOLAR / "mcu_touch_display.kicad_sch"
    if not src.exists():
        pytest.skip(f"{src} not present")
    nets = {n["name"]: n["nodes"] for n in extract_spec(src)["nets"]}
    assert [list(x) for x in nets.get("Net-(J4-Pad8)", [])] == [["J4", "8"]]


@pytest.mark.parametrize("name", _LARGE)
def test_no_single_pin_net_on_a_no_connect_type_pin(name):
    """No fixture names a one-pin net KiCad's netlist cannot give that name."""
    spec = _spec(name)
    sym = {p["ref"]: p.get("symbol") for p in spec["parts"]}
    types = {k: _pin_types(v) for k, v in spec["_lib_symbols"].items()}
    bad = [n["name"] for n in spec["nets"] if len(n["nodes"]) == 1
           and types.get(sym.get(n["nodes"][0][0]), {}).get(str(n["nodes"][0][1]))
           == "no_connect"]
    assert bad == []


@pytest.mark.parametrize(("lib_id", "pad", "want"), [
    ("BQ25622RYKR:BQ25622RYKR", "15", "power_in"),
    ("MAX38641AELT-:MAX38641AELT+", "3", "power_in"),
    ("MAX38641AELT-:MAX38641AELT+", "5", "power_out"),
    ("Power_Management:TPS22917DBV", "5", "passive"),
])
def test_fixture_pin_types_are_the_fixed_ones(lib_id, pad, want):
    for name in _LARGE:
        block = _spec(name)["_lib_symbols"].get(lib_id)
        if block is not None:
            assert _pin_types(block)[pad] == want, name


def _pin_clashes(spec: dict) -> dict[str, list[str]]:
    """Net -> the pin pairs KiCad's default ERC matrix makes a ``pin_to_pin`` ERROR.

    The default is the matrix that applies: the fixtures' builds ship no ``erc.pin_map``.
    """
    from silkrein.schematic.authoring.sch.pwr_flag_pin_map import (
        KICAD_DEFAULT_PIN_MAP,
        PIN_TYPE_ORDER,
    )
    sym = {p["ref"]: p.get("symbol") for p in spec["parts"]}
    types = {k: _pin_types(v) for k, v in spec["_lib_symbols"].items()}
    clashes: dict[str, list[str]] = {}
    for net in spec["nets"]:
        pins = [(f"{ref}.{pad}", types.get(sym[ref], {}).get(str(pad)))
                for ref, pad in net["nodes"]]
        bad = [f"{a} {ka} / {b} {kb}"
               for (a, ka), (b, kb) in combinations(pins, 2) if ka and kb
               and KICAD_DEFAULT_PIN_MAP[PIN_TYPE_ORDER.index(ka)][PIN_TYPE_ORDER.index(kb)] == 2]
        if bad:
            clashes[net["name"]] = bad
    return clashes


@pytest.mark.parametrize("name", _LARGE)
def test_no_net_ties_two_clashing_pins(name):
    """The sheet cannot clear a ``pin_to_pin`` error, so the spec may not hold one."""
    assert _pin_clashes(_spec(name)) == {}


@pytest.mark.parametrize(("one", "other", "clash"), [
    ("power_out", "power_out", True),       # #1078's pair
    ("power_out", "open_collector", True),  # SR-2621's
    ("output", "output", True),             # #1116: these four passed the hand-made list
    ("output", "open_emitter", True),
    ("power_out", "tri_state", True),
    ("passive", "no_connect", True),
    ("power_out", "power_in", False),
    ("bidirectional", "power_out", False),  # a warning, not an error
])
def test_the_clash_check_follows_kicads_matrix(one, other, clash):
    """The check above can fail, on every kind of pair and in either order."""
    def sym(kind: str) -> str:
        return f'(pin {kind} line (at 0 0 0) (name "X") (number "1"))'
    for first, second in ((one, other), (other, one)):
        spec = {"parts": [{"ref": "U1", "symbol": "a"}, {"ref": "U2", "symbol": "b"}],
                "_lib_symbols": {"a": sym(first), "b": sym(second)},
                "nets": [{"name": "N", "nodes": [["U1", "1"], ["U2", "1"]]}]}
        assert bool(_pin_clashes(spec)) is clash, (first, second)


def test_retype_pin_refuses_a_pin_not_drawn_as_expected():
    spec = importlib.util.spec_from_file_location(
        "gen_solar", _PKG / "scripts" / "gen_solar_charger_fixtures.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    block = '(pin output line\n(at 0 0 0)\n(name "OUT")\n(number "5")\n)'
    assert gen._retype_pin(block, "5", "output", "power_out").startswith("(pin power_out ")
    with pytest.raises(SystemExit):
        gen._retype_pin(block, "5", "input", "power_out")
    with pytest.raises(SystemExit):
        gen._retype_pin(block, "6", "output", "power_out")

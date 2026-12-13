"""Resolution of KiCad `(extends "Parent")` derived symbols in symbol_lib.

A derived symbol carries no geometry of its own — its pins, body, and multi-unit
sub-symbols are inherited from a base symbol in the same library. `extract_symbol_block`
flattens it so the catalog reports real pins (the constructive placer needs them) and the
emitted block is a self-contained, KiCad-valid symbol (no dangling extends).

These exercise the stock KiCad libraries; each skips cleanly if the symbol isn't installed.
"""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.symbol_lib import (
    SymbolNotFound, extract_symbol_block, parse_body_bbox,
    parse_pins_from_symbol_block,
)


def _block(lib_id: str) -> str:
    try:
        return extract_symbol_block(lib_id)
    except SymbolNotFound:
        pytest.skip(f"stock symbol {lib_id} not installed")


def test_extends_inherits_parent_pins():
    """A simple derived symbol (2N7002 extends Q_NMOS_GSD) gets the parent's 3 pins."""
    pins = parse_pins_from_symbol_block(_block("Transistor_FET:2N7002"))
    by_num = {p["number"]: p["name"] for p in pins}
    assert by_num == {"1": "G", "2": "S", "3": "D"}


def test_extends_inherits_parent_body_bbox():
    bbox = parse_body_bbox(_block("Transistor_FET:2N7002"))
    assert bbox == parse_body_bbox(_block("Transistor_FET:Q_NMOS_GSD"))
    assert bbox != (-1.27, -1.27, 1.27, 1.27)        # not the empty-body default


def test_extends_multi_unit_inherits_all_units():
    """LM358 extends the multi-unit LM2904 — all 8 pins across its units resolve."""
    pins = parse_pins_from_symbol_block(_block("Amplifier_Operational:LM358"))
    assert {p["number"] for p in pins} == {"1", "2", "3", "4", "5", "6", "7", "8"}


def test_flatten_is_self_contained_and_rebinds_units():
    block = _block("Amplifier_Operational:LM358")
    assert "(extends" not in block                   # flattened, no dangling reference
    assert block.splitlines()[0].strip().startswith('(symbol "Amplifier_Operational:LM358"')
    # multi-unit sub-symbols renamed to the child's prefix so KiCad binds them
    subs = re.findall(r'\(symbol\s+"([^"]+)"', block)
    assert "LM358_1_1" in subs and not any(s.startswith("LM2904_") for s in subs)


def test_child_value_overrides_parent():
    block = _block("Transistor_FET:2N7002")
    m = re.search(r'\(property\s+"Value"\s+"([^"]+)"', block)
    assert m and m.group(1) == "2N7002"              # child identity, not the parent's


def test_flat_symbol_unaffected():
    """A non-derived symbol round-trips through the (now extends-aware) extractor as before."""
    block = _block("Device:R")
    assert "(extends" not in block
    assert {p["number"] for p in parse_pins_from_symbol_block(block)} == {"1", "2"}


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
@pytest.mark.parametrize("lib_id", [
    "Transistor_FET:2N7002",
    "Amplifier_Operational:LM358",
    "Regulator_Linear:AMS1117-3.3",
])
def test_flattened_symbol_parses_via_kicad_cli(lib_id, tmp_path: Path):
    """KiCad accepts the flattened derived symbol — rejects malformed S-expressions
    with a non-zero exit, so a clean `sym upgrade` proves the splice is valid."""
    block = _block(lib_id)
    lib = f"(kicad_symbol_lib (version 20241209) (generator test)\n{block}\n)\n"
    f = tmp_path / "derived.kicad_sym"
    f.write_text(lib)
    res = subprocess.run(["kicad-cli", "sym", "upgrade", str(f)],
                         stdin=subprocess.DEVNULL, capture_output=True, text=True,
                         timeout=30)
    assert res.returncode == 0, f"kicad-cli rejected {lib_id}:\n{res.stderr}\n{res.stdout}"


# --------------------------------------------------------------------------- SR-2020
# A flattened derived symbol must equal KiCad's OWN flatten of it, or every sheet
# that embeds it ships an ERC ``lib_symbol_mismatch`` warning. Two differences did:
# an EMPTY mandatory field on the child is not an override (KiCad keeps the
# parent's field whole), and a ``(property private …)`` is a property.

_PARENT = '''\t(symbol "Lib:P"
\t\t(in_bom yes)
\t\t(property "Reference" "U"
\t\t\t(at 0 5 0)
\t\t)
\t\t(property "Value" "P"
\t\t\t(at 0 3 0)
\t\t)
\t\t(property "Footprint" "Pkg:SO-8"
\t\t\t(at 0 -22.86 0)
\t\t)
\t\t(property "Datasheet" ""
\t\t\t(at 1 1 0)
\t\t)
\t\t(property "ki_keywords" "parent words"
\t\t\t(at 0 0 0)
\t\t)
\t\t(symbol "P_1_1"
\t\t\t(pin input line
\t\t\t\t(at 0 0 0)
\t\t\t\t(length 2.54)
\t\t\t\t(name "A")
\t\t\t\t(number "1")
\t\t\t)
\t\t)
\t)'''

_CHILD = '''\t(symbol "C"
\t\t(extends "P")
\t\t(property "Reference" "U"
\t\t\t(at 0 5 0)
\t\t)
\t\t(property "Value" "C"
\t\t\t(at 0 3 0)
\t\t)
\t\t(property "Footprint" ""
\t\t\t(at 0 -17.78 0)
\t\t)
\t\t(property "Datasheet" ""
\t\t\t(at 2 2 0)
\t\t)
\t\t(property private "KLC_S6.2" "a private note"
\t\t\t(at 0 0 0)
\t\t)
\t)'''


def _props(block: str) -> dict[str, tuple[str, str]]:
    """``{name: (value, at)}`` of a block's symbol-level properties."""
    return {m.group(1): (m.group(2), m.group(3)) for m in re.finditer(
        r'\n\t\t\(property\s+(?:private\s+)?"([^"]+)"\s+"([^"]*)"\s+\(at ([^)]*)\)', block)}


def test_empty_mandatory_child_field_inherits_the_parents_whole_field():
    from kicad_mcp.authoring.symbol_lib import _flatten_extends
    props = _props(_flatten_extends(_CHILD, _PARENT, "C", "P"))
    assert props["Footprint"] == ("Pkg:SO-8", "0 -22.86 0")   # text AND position
    assert props["Datasheet"] == ("", "1 1 0")                # empty on both: parent's place
    assert props["Value"] == ("C", "0 3 0")                   # a non-empty child still wins


def test_private_child_property_survives_the_flatten():
    from kicad_mcp.authoring.symbol_lib import _flatten_extends
    flat = _flatten_extends(_CHILD, _PARENT, "C", "P")
    assert flat.count('(property private "KLC_S6.2" "a private note"') == 1
    assert "(extends" not in flat and '(symbol "C_1_1"' in flat


def _lib_symbol_mismatches(lib_id: str, tmp_path: Path) -> list[str]:
    """Embed ``lib_id`` the way a build does (``SymbolCatalog``) in a one-symbol sheet
    and return kicad-cli ERC's ``lib_symbol_mismatch`` descriptions."""
    import json

    from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
    cat = SymbolCatalog()
    try:
        cat.ensure(lib_id)
    except SymbolNotFound:
        pytest.skip(f"stock symbol {lib_id} not installed")
    root = "11111111-2222-3333-4444-555555555555"
    sch = tmp_path / "one.kicad_sch"
    sch.write_text(
        '(kicad_sch\n\t(version 20250114)\n\t(generator "test")\n\t(generator_version "0.1")\n'
        f'\t(uuid "{root}")\n\t(paper "A4")\n\t(lib_symbols\n{cat._blocks[lib_id].rstrip()}\n\t)\n'
        f'\t(symbol\n\t\t(lib_id "{lib_id}")\n\t\t(at 101.6 101.6 0)\n\t\t(unit 1)\n'
        '\t\t(exclude_from_sim no)\n\t\t(in_bom yes)\n\t\t(on_board yes)\n\t\t(dnp no)\n'
        '\t\t(uuid "11111111-2222-3333-4444-666666666666")\n'
        '\t\t(property "Reference" "U1"\n\t\t\t(at 101.6 99 0)\n'
        '\t\t\t(effects (font (size 1.27 1.27)))\n\t\t)\n'
        '\t\t(property "Value" "v"\n\t\t\t(at 101.6 104 0)\n'
        '\t\t\t(effects (font (size 1.27 1.27)))\n\t\t)\n'
        f'\t\t(instances\n\t\t\t(project ""\n\t\t\t\t(path "/{root}"\n\t\t\t\t\t(reference "U1")\n'
        '\t\t\t\t\t(unit 1)\n\t\t\t\t)\n\t\t\t)\n\t\t)\n\t)\n'
        '\t(sheet_instances\n\t\t(path "/" (page "1"))\n\t)\n)\n')
    out = tmp_path / "erc.json"
    res = subprocess.run(["kicad-cli", "sch", "erc", "--format", "json", "--severity-all",
                          "-o", str(out), str(sch)],
                         stdin=subprocess.DEVNULL, capture_output=True, text=True,
                         timeout=120, check=False)
    assert out.is_file(), f"kicad-cli wrote no ERC report:\n{res.stderr}\n{res.stdout}"
    return [v["description"] for s in json.loads(out.read_text())["sheets"]
            for v in s["violations"] if v["type"] == "lib_symbol_mismatch"]


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
@pytest.mark.parametrize("lib_id", [
    "Interface_UART:MAX485E",       # the issue: Footprint "" two levels below a named one
    "Sensor_Temperature:LM75B",     # Footprint "" on BOTH, at different positions
    "MCU_Microchip_PIC16:PIC16F1454-ISL",   # Datasheet ""
    "Relay_SolidState:AQY280S",     # a (property private …) on the child
    "Amplifier_Operational:LM358",  # derived, was already clean — must stay so
    "Device:R",                     # not derived
])
def test_embedded_symbol_matches_the_library_per_kicad_erc(lib_id, tmp_path: Path):
    """The oracle itself: kicad-cli ERC, comparing our embedded copy with the installed
    library's, reports no ``lib_symbol_mismatch`` (SR-2020 — MAX485E shipped one in every
    build, and no gate looked: the corpus ERC gate asserts error severity only)."""
    assert _lib_symbol_mismatches(lib_id, tmp_path) == []

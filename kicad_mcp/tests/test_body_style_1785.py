"""SR-1785: a symbol with an alternate (De Morgan) body style must be wired by the
pins of the body style KiCad draws.

``Logic:MT25QU512ABB8ESF-0SIT`` (an Altium import from kicad_demos/vme-wren) has
sub-symbols ``…_0_1`` and ``…_0_2`` that define the same 16 pin numbers at
different positions. The catalog read both, style 2 overwrote style 1, and
every wire landed on the wrong pin. On the SR-1777 fixture that cost 8 of 10 net
partitions (``pin_not_connected`` ×8); the carved sheet here is IC19 with its
pull-ups and decoupling cap.
"""
from __future__ import annotations

import json
import re
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
import sexpdata

from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from kicad_mcp.authoring.symbol_lib import (
    lib_symbols_body_style,
    parse_pins_from_symbol_block,
    select_body_style,
    subsymbol_body_style,
)

SPEC = Path(__file__).parent / "datasets" / "body_style_1785" / "spec.json"
LIB_ID = "Logic:MT25QU512ABB8ESF-0SIT"


def _spec() -> dict:
    return json.loads(SPEC.read_text())


def _block() -> str:
    return _spec()["_lib_symbols"][LIB_ID]


def _pins_of_style(style: int) -> dict[str, tuple]:
    """Pin positions read straight out of ONE style's sub-symbol text."""
    block = _block()
    name = f"MT25QU512ABB8ESF-0SIT_0_{style}"
    start = block.index(f'(symbol "{name}"')
    end = block.find('(symbol "MT25QU512ABB8ESF-0SIT_0_', start + 1)
    sub = block[start:end if end > 0 else len(block)]
    return {p["number"]: p["at"] for p in parse_pins_from_symbol_block(sub)}


def test_the_symbol_really_draws_its_pins_twice_at_different_positions():
    one, two = _pins_of_style(1), _pins_of_style(2)
    assert set(one) == set(two) and len(one) == 16
    assert sum(one[n] != two[n] for n in one) >= 8   # the premise of the bug


@pytest.mark.parametrize("name, style", [
    ("MT25QU512ABB8ESF-0SIT_0_1", 1), ("LM2904_3_2", 2), ("R_0_0", 0),
    ("Logic:MT25QU512ABB8ESF-0SIT", None),
])
def test_subsymbol_body_style(name, style):
    assert subsymbol_body_style(name) == style


def test_select_body_style_keeps_style_1_and_drops_style_2():
    block = _block()
    kept = select_body_style(block)
    assert '_0_1"' in kept and '_0_2"' not in kept
    assert {p["number"]: p["at"] for p in parse_pins_from_symbol_block(kept)} == _pins_of_style(1)
    assert select_body_style(kept) is kept            # no alternate style → same object


def test_select_body_style_is_a_no_op_without_an_alternate_style():
    plain = ('(symbol "Device:R" (symbol "R_0_1" (rectangle)) (symbol "R_1_1" '
             '(pin passive line (at 0 3.81 270) (length 1.27) (name "~") (number "1"))))')
    assert select_body_style(plain) is plain


def test_catalog_places_pins_where_kicad_draws_them():
    cat = SymbolCatalog(preloaded={LIB_ID: _block()})
    cat.ensure(LIB_ID)
    want = _pins_of_style(1)
    for num, (x, y, _rot) in want.items():
        assert cat.pin_local(LIB_ID, num) == pytest.approx((x, y)), num
    assert '_0_2"' in cat.block(LIB_ID)   # the EMBEDDED symbol keeps both styles


def test_lib_symbols_body_style_filters_a_parsed_tree():
    tree = sexpdata.loads(f"(lib_symbols {_block()})")
    out = lib_symbols_body_style(tree)
    subs = [c[1] for c in out[1] if isinstance(c, list) and str(c[0]) == "symbol"]
    assert subs == ["MT25QU512ABB8ESF-0SIT_0_1"]
    plain = sexpdata.loads('(lib_symbols (symbol "Device:R" (symbol "R_0_1")))')
    assert lib_symbols_body_style(plain) is plain


def _partitions(spec: dict, sch: Path, kicad_cli: str) -> tuple[set, set]:
    xml = sch.with_suffix(".net.xml")
    subprocess.run([kicad_cli, "sch", "export", "netlist", "--format", "kicadxml",
                    "-o", str(xml), str(sch)], check=True, capture_output=True, timeout=300)
    refs = {p["ref"] for p in spec["parts"]}
    emitted = set()
    for net in ET.parse(xml).findall(".//net"):
        nodes = frozenset((n.get("ref"), str(n.get("pin")))
                          for n in net.findall("node") if n.get("ref") in refs)
        if len(nodes) >= 2:
            emitted.add(nodes)
    wanted = {frozenset((r, str(p)) for r, p in n["nodes"])
              for n in spec["nets"] if len(n["nodes"]) >= 2}
    return wanted, emitted


def test_emitted_sheet_has_netlist_parity(tmp_path: Path):
    from kicad_mcp.authoring.sch.entry import build_sch
    from kicad_mcp.cli import find_kicad_cli
    try:
        kicad_cli = find_kicad_cli()
    except Exception:
        pytest.skip("kicad-cli not installed")
    spec = _spec()
    out = tmp_path / "body_style_1785.kicad_sch"
    build_sch(spec, out, preserve_edits=False)
    wanted, emitted = _partitions(spec, out, kicad_cli)
    assert emitted == wanted, (sorted(map(sorted, wanted - emitted)),
                               sorted(map(sorted, emitted - wanted)))
    # the placed instance is body style 1 (the default the fix assumes)
    assert not re.search(r"\((?:body_style|convert)\s+[2-9]", out.read_text())

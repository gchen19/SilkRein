"""#352: ``openems_emit_chip_antenna_board`` — a catalog chip antenna's board over MCP.

The emitter drew the 2450AT18A EVB's tee (1.0 pF, 2.7 nH, 3.9 nH) whatever part
it was given. It now draws each part's own catalog values, and refuses a part
whose catalog network is not a tee rather than drawing someone else's. The tool
and ``openems_chip_antenna_check(stage="rules")`` together are the no-solver
loop the README chip demo records. No solver, no openEMS bindings.
"""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

import pytest
from silkroute.em.openems.chip_board_tool import openems_emit_chip_antenna_board

from kicad_mcp.openems.server import openems_chip_antenna_check

AT18A, AT18B = "2450AT18A0100001E", "2450AT18B0100001E"


def _values(path) -> dict[str, str]:
    """Footprint ref -> Value property, read off the written board."""
    text = Path(path).read_text(encoding="utf-8")
    refs = re.findall(r'property "Reference" "([^"]+)"', text)
    vals = re.findall(r'property "Value" "([^"]+)"', text)
    return dict(zip(refs, vals, strict=True))


def test_each_part_gets_its_own_catalog_tee(tmp_path):
    a = openems_emit_chip_antenna_board(AT18A, str(tmp_path / "a.kicad_pcb"))
    b = openems_emit_chip_antenna_board(AT18B, str(tmp_path / "b.kicad_pcb"))
    assert a["ok"] and b["ok"]
    # Source -> antenna: series C, shunt L, series L, the catalog's order.
    assert [m["value"] for m in a["matching_drawn"]] == ["1.0 pF", "2.7 nH", "3.9 nH"]
    assert [m["value"] for m in b["matching_drawn"]] == ["1.2 pF", "2.7 nH", "3.3 nH"]
    assert _values(a["path"]) == {"AE1": AT18A, "L2": "3.9nH", "L1": "2.7nH", "C1": "1.0pF"}
    # Before #352 this board carried 3.9 nH and 1.0 pF, the 2450AT18A's values.
    assert _values(b["path"]) == {"AE1": AT18B, "L2": "3.3nH", "L1": "2.7nH", "C1": "1.2pF"}


@pytest.mark.parametrize(("mpn", "shape"), [("0868AT43A0020001E", "a pi network"),
                                            ("NN03-310", "no parseable matching values")])
def test_a_network_that_is_not_a_tee_is_refused_not_redrawn(tmp_path, mpn, shape):
    r = openems_emit_chip_antenna_board(mpn, str(tmp_path / "x.kicad_pcb"))
    assert r == {"ok": False, "error": r["error"]}
    assert shape in r["error"] and "matching=False" in r["error"]
    assert not (tmp_path / "x.kicad_pcb").exists()
    bare = openems_emit_chip_antenna_board(mpn, str(tmp_path / "x.kicad_pcb"), matching=False)
    assert bare["ok"] and bare["matching_drawn"] is None


def test_an_unknown_part_is_an_error_naming_find_antennas(tmp_path):
    r = openems_emit_chip_antenna_board("NOT-A-PART", str(tmp_path / "x.kicad_pcb"))
    assert r["ok"] is False and "find_antennas" in r["error"]


def test_the_rules_check_refuses_a_small_keepout_and_passes_the_catalogs(tmp_path):
    """The demo's loop: the same chip, a trimmed keepout, then the catalog's."""
    kw = {"board_mm": [46, 20], "fab_profile": "jlcpcb_2layer"}
    small = openems_emit_chip_antenna_board(AT18A, str(tmp_path / "small.kicad_pcb"),
                                            clearance_mm=[3.5, 2.0], **kw)
    full = openems_emit_chip_antenna_board(AT18A, str(tmp_path / "full.kicad_pcb"), **kw)
    assert full["catalog"]["clearance_mm"] == [6.5, 4.0]
    bad = openems_chip_antenna_check(small["path"], AT18A, "AE1")
    good = openems_chip_antenna_check(full["path"], AT18A, "AE1")
    assert bad["ok"] and bad["passed"] is False
    assert bad["rules"]["chip_clearance_vs_catalog"]["status"] == "fail"
    assert good["ok"] and good["passed"] is True and good["reasons"] == []


def test_a_centre_mount_is_refused_for_a_corner_part(tmp_path):
    r = openems_emit_chip_antenna_board(AT18A, str(tmp_path / "c.kicad_pcb"), position="centre")
    check = openems_chip_antenna_check(r["path"], AT18A, "AE1")
    assert check["rules"]["chip_mounting_location"]["status"] == "fail"


def test_the_tool_is_served_over_mcp():
    from kicad_mcp.server import mcp
    names = [t.name for t in asyncio.run(mcp.list_tools())]
    assert "openems_emit_chip_antenna_board" in names
    emit, check = (names.index(n) for n in ("openems_emit_chip_antenna_board",
                                            "openems_chip_antenna_check"))
    assert emit < check

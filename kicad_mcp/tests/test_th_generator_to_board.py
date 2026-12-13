"""SR-314/SR-320 milestone 3: generate_part / generate_connector TH output flows
into build_pcb.

Since ``footprint_resolver._UNSUPPORTED_PAD_TYPES`` is empty, a fetched
through-hole ``.kicad_mod`` (a generate_connector 2.54 mm header, a KiCad-lib
DIP-8) adapts into a catalog entry with ``pad_meta`` and emits real drilled
lands. This test builds a small board from those, runs kicad-cli DRC (must be
clean of actionable errors), exports the Excellon drill file, and asserts it
carries the component holes.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.authoring import build_pcb
from kicad_mcp.authoring import library_footprint as lf
from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
from kicad_mcp.authoring.pcb_writer import register_footprint
from kicad_mcp.connectors import generate_connector
from kicad_mcp.footprints.parse import parse_kicad_mod
from kicad_mcp import sexpr
from kicad_mcp.cli import KiCadCli


DIP8 = "Package_DIP:DIP-8_W7.62mm"


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


@pytest.fixture(autouse=True)
def _restore_catalog():
    """Drop generated/library entries this test registered so the module-global
    FOOTPRINT_CATALOG stays pristine for order-independent runs."""
    from kicad_mcp.authoring.pcb_writer import FOOTPRINT_CATALOG
    before = set(FOOTPRINT_CATALOG)
    yield
    for k in list(FOOTPRINT_CATALOG):
        if k not in before:
            del FOOTPRINT_CATALOG[k]


def _register_generated_header(out_dir: Path, pincount: int = 4) -> str:
    """Generate a THT pin header, adapt its .kicad_mod into a catalog entry."""
    res = generate_connector("PIN_HEADER", pincount, out_dir=str(out_dir))
    assert res.ok, res.error
    fp = parse_kicad_mod(res.kicad_mod_path)
    entry, warns = footprint_to_catalog_entry(fp)
    assert "pad_meta" in entry, "TH header must carry pad_meta"
    assert all(m["pad_type"] == "thru_hole" for m in entry["pad_meta"].values())
    key = f"GEN_HDR_{pincount}"
    register_footprint(key, entry)
    return key


def test_generated_header_emits_drills(tmp_path: Path):
    key = _register_generated_header(tmp_path)
    spec = {
        "parts": [{"ref": "J1", "value": "Conn_01x04", "footprint": key, "at_mm": [100, 60]}],
        "nets": [{"name": f"P{i}", "nodes": [["J1", str(i)]]} for i in range(1, 5)],
    }
    out = tmp_path / "hdr.kicad_pcb"
    build_pcb(spec, out)
    text = out.read_text()
    assert text.count("thru_hole") == 4
    assert text.count("(drill 1)") == 4


@pytest.mark.skipif(
    lf.resolve_library_footprint_path(DIP8)[0] is None,
    reason="KiCad Package_DIP library not installed",
)
def test_dip8_plus_header_board_drc_and_drill(cli: KiCadCli, tmp_path: Path):
    """A DIP-8 (NE555-class) + 4-pin THT header board: DRC clean of actionable
    errors, and the exported Excellon drill file carries the component holes."""
    key = _register_generated_header(tmp_path, 4)
    spec = {
        "parts": [
            {"ref": "U1", "value": "NE555P", "footprint": DIP8, "at_mm": [100, 60]},
            {"ref": "J1", "value": "Conn_01x04", "footprint": key, "at_mm": [120, 60]},
        ],
        # Wire every pad so DRC has no unconnected gripe; U1.3(OUT)->J1.1 etc.
        "nets": [
            {"name": "GND", "nodes": [["U1", "1"], ["J1", "4"]]},
            {"name": "TRIG", "nodes": [["U1", "2"]]},
            {"name": "OUT", "nodes": [["U1", "3"], ["J1", "1"]]},
            {"name": "RESET", "nodes": [["U1", "4"]]},
            {"name": "CTRL", "nodes": [["U1", "5"], ["J1", "3"]]},
            {"name": "THRES", "nodes": [["U1", "6"]]},
            {"name": "DISCH", "nodes": [["U1", "7"]]},
            {"name": "VCC", "nodes": [["U1", "8"], ["J1", "2"]]},
        ],
    }
    out = tmp_path / "board.kicad_pcb"
    build_pcb(spec, out)

    res = cli.drc(out, report_path=tmp_path / "drc.json", schematic_parity=False)
    assert res.returncode == 0, res.stderr
    types = {v["type"] for v in (res.report.get("violations", []) or [])}
    _COSMETIC = {"lib_footprint_issues", "silk_over_copper"}
    assert not (types - _COSMETIC), f"actionable DRC violations: {sorted(types - _COSMETIC)}"

    # Export Excellon drill and confirm the component holes are present. 8 DIP
    # pins @0.8mm + 4 header pins @1.0mm = 12 plated holes.
    drill_dir = tmp_path / "drill"
    dres = cli.export_drill(out, drill_dir, generate_report=True)
    assert dres.ok, dres.stderr
    drl_files = list(drill_dir.glob("*.drl"))
    assert drl_files, "no Excellon drill file produced"
    body = "\n".join(f.read_text() for f in drl_files)
    # Both drill diameters appear as tool definitions.
    assert "0.800" in body or "0.8" in body, "0.8mm DIP drill missing from Excellon"
    assert "1.000" in body or "1.0" in body, "1.0mm header drill missing from Excellon"
    # Count drilled hits: each 'T<n>' tool line then coordinate hits. Simplest
    # honest check — the file names both tools and has at least 12 hit lines.
    hit_lines = [ln for ln in body.splitlines() if ln.startswith("X") and "Y" in ln]
    assert len(hit_lines) >= 12, f"expected >=12 drilled holes, got {len(hit_lines)}"

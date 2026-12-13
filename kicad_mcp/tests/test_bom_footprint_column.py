"""Issue SR-316 (footprint half) — the BOM's Footprint column must be populated.

``build_project`` assigns every part a PCB land pattern, but the schematic
symbol never carried a ``Footprint`` property, so ``kicad-cli sch export bom``
(the exact path ``export_fab_package`` runs per BOM variant) emitted an empty
Footprint column for every part. The fix stamps the PCB-resolved land-pattern
id (``FOOTPRINT_CATALOG[key]["namespace"]``) onto each emitted symbol.

Three tiers here:

1. emission-level — the ``.kicad_sch`` carries one ``Footprint`` property per
   part, resolved to the same namespace the PCB's ``(footprint …)`` block uses;
2. extraction round-trip — re-extracting the emitted sheet maps the namespace
   back to the spec catalog key, so extract → build still validates;
3. end-to-end (needs kicad-cli) — ``_export_bom_variant`` (the
   ``export_fab_package`` BOM path) produces a CSV whose Footprint column is
   non-empty for every part row.

The MPN/LCSC-resolution half of SR-316 (empty ``LCSC Part #`` column) is NOT
covered here — it stays open on the issue.
"""
from __future__ import annotations

import csv
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import FOOTPRINT_CATALOG
from kicad_mcp.authoring.sch_extractor import _prop_value
from kicad_mcp.authoring.sch_extractor import extract_spec
from kicad_mcp import sexpr


def _have_kicad_cli() -> bool:
    try:
        from kicad_mcp.cli import find_kicad_cli
        find_kicad_cli()
        return True
    except Exception:
        return False


need_kicad_cli = pytest.mark.skipif(
    not _have_kicad_cli(), reason="kicad-cli not found",
)


SPEC = {
    "parts": [
        {"ref": "R1", "value": "10k", "footprint": "0603"},
        {"ref": "R2", "value": "22k", "footprint": "0805"},
        {"ref": "C1", "value": "100n", "footprint": "0402"},
        {"ref": "U1", "value": "NE555", "footprint": "SOIC-8"},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["R1", "1"]]},
        {"name": "MID", "nodes": [["R1", "2"], ["R2", "1"], ["U1", "2"]]},
        {"name": "GND", "nodes": [["R2", "2"], ["C1", "2"], ["U1", "1"]]},
        {"name": "VCC", "nodes": [["C1", "1"], ["U1", "8"]]},
    ],
}

EXPECTED_NAMESPACES = {
    "R1": "kicad_mcp:R_0603",
    "R2": "kicad_mcp:R_0805",
    # SR-417: chip passives carry the class letter — a cap is NOT R_0402.
    "C1": "kicad_mcp:C_0402",
    "U1": FOOTPRINT_CATALOG["SOIC-8"]["namespace"],
}


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> dict:
    out = tmp_path_factory.mktemp("fp_bom") / "proj"
    result = build_project(SPEC, out, project_name="fp_bom")
    return {"out": out, "sch": out / "fp_bom.kicad_sch", "result": result}


def _instance_footprints(sch_path: Path) -> dict[str, str]:
    """``{ref: footprint-property}`` for every non-power symbol INSTANCE
    (skips lib_symbols templates, whose Footprint property is legitimately
    empty, and ``#PWR``/``#FLG`` plumbing symbols, which carry none)."""
    tree = sexpr.load(sch_path)
    fps: dict[str, str] = {}
    for sym in tree[1:]:
        if not isinstance(sym, list) or sexpr.tag_of(sym) != "symbol":
            continue
        if sexpr.first(sym, "instances") is None:
            continue  # lib_symbols template, not an instance
        ref = _prop_value(sym, "Reference")
        if ref is None or ref.startswith("#"):
            continue
        fps[ref] = _prop_value(sym, "Footprint") or ""
    return fps


def test_emitted_sch_stamps_resolved_footprint(built):
    fps = _instance_footprints(built["sch"])
    assert fps == EXPECTED_NAMESPACES, (
        f"symbol Footprint properties drifted from the PCB land patterns: {fps}"
    )
    # Parity: the PCB emits the exact same land-pattern names.
    pcb_text = (built["out"] / "fp_bom.kicad_pcb").read_text()
    for ns in EXPECTED_NAMESPACES.values():
        assert f'(footprint "{ns}"' in pcb_text, f"PCB missing land {ns}"


def test_extract_roundtrips_to_catalog_key(built):
    spec_b = extract_spec(built["sch"])
    fps = {p["ref"]: p["footprint"] for p in spec_b["parts"]}
    assert fps == {"R1": "0603", "R2": "0805", "C1": "0402", "U1": "SOIC-8"}, (
        f"extract_spec should reverse-map namespaces to catalog keys: {fps}"
    )


@need_kicad_cli
def test_bom_export_footprint_column_populated(built):
    """The ``export_fab_package`` BOM path fills Footprint for every part."""
    from kicad_mcp.cli import KiCadCli
    from kicad_mcp.manufacturing import _export_bom_variant

    res = _export_bom_variant(KiCadCli(), built["sch"], "raw", built["out"])
    assert res.ok, f"bom export failed: {res.stderr}"
    bom_path = built["out"] / "bom.csv"
    rows = list(csv.DictReader(bom_path.read_text().splitlines()))
    assert rows, "BOM has no data rows"
    by_ref = {row["Refs"]: row["Footprint"] for row in rows}
    for ref, ns in EXPECTED_NAMESPACES.items():
        assert by_ref.get(ref) == ns, (
            f"BOM Footprint column wrong for {ref}: "
            f"{by_ref.get(ref)!r} != {ns!r} (issue SR-316)"
        )

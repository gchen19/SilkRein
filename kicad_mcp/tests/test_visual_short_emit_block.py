"""H1 — visual-short emit-block (_scan_visual_shorts + strict_visual_short).

The visual-short family (overlay-short + different-net wire crossing) reads as a
connection ERC misses (no junction). This gate surfaces it on every build
(report-only) and can REFUSE to emit when strict. See
design/sch_gd_visual_short_lethal_hardening_scope_2026-06-06.md.
"""
from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring import _scan_visual_shorts, build_project

_FX = Path(__file__).parent / "datasets" / "hand_authored_references"


def _sheet_dir(src_sch: Path, name: str) -> Path:
    """A temp dir containing ``src_sch`` renamed to ``{name}.kicad_sch`` (so the
    scan's ``*.kicad_sch`` glob picks it up as an emitted sheet)."""
    d = Path(tempfile.mkdtemp())
    shutil.copy(src_sch, d / f"{name}.kicad_sch")
    return d


@pytest.mark.parametrize("name", ["mcu_quad_decoupling", "opamp_inverter", "bq25622_charger"])
def test_scan_visual_shorts_gold_clean_passes_strict(name):
    """Gold references carry zero visual shorts → report (0,0) AND strict PASSES
    (no raise). This is the terminal state the ratchet drives every design toward."""
    d = _sheet_dir(_FX / name / "hand_wired.kicad_sch", name)
    rep = _scan_visual_shorts(d, strict_visual_short=True)  # strict + clean → no raise
    assert rep == {"overlay": 0, "crossing": 0, "total": 0, "items": []}


def test_scan_visual_shorts_dirty_reports_and_raises():
    """A crowded mcu emit with the DEFAULT-ON glyph/wire cleaners disabled carries
    overlay shorts — the chip-edge per-pin power-glyph cluster: report-only surfaces
    them with item detail; strict_visual_short REFUSES (raise); a floor >= total is
    the documented escape hatch (Strategy-B ratchet at the boundary).

    Cleaners OFF (``glyph_pierce_refine`` + ``wire_hygiene``, both default-ON) for a
    STABLE dirty exemplar: the plain single-pass emit is now clean on mcu (the layer
    passes clear the crowding, and ``run_on_spec`` auto-selects the comb), so a test
    that relied on the raw pass staying dirty silently passed with ``total == 0``
    (SR-178). Disabling the cleaners exposes the raw crowded geometry the scanner must
    still catch — independent of how much the emitter has since cleaned the default."""
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file

    spec = json.loads((_FX / "mcu_quad_decoupling" / "spec.json").read_text())
    # Raw crowded emit: the cleaners that now clear mcu's per-pin glyph pierces off.
    res = _run_once(spec, glyph_pierce_refine=False, wire_hygiene=False)
    d = Path(tempfile.mkdtemp())
    serialize_to_file(res.geometry, res.parts, res.catalog, d / "mcu.kicad_sch",
                      paper="A4", driven_power_nets=res.driven_power_nets)

    rep = _scan_visual_shorts(d, strict_visual_short=False)   # report-only
    assert rep["total"] >= 1 and rep["overlay"] >= 1
    assert rep["items"] and {"sheet", "kind", "description"} <= set(rep["items"][0])

    with pytest.raises(ValueError, match="visual-short"):
        _scan_visual_shorts(d, strict_visual_short=True)

    # Strategy-B escape hatch: a per-design floor >= the current count does NOT raise.
    ok = _scan_visual_shorts(d, strict_visual_short=True, floor=rep["total"])
    assert ok["total"] == rep["total"]


def test_build_project_surfaces_visual_short_field():
    """build_project's result carries a well-formed lethal_visual_short report
    (the field is present on every build, report-only by default)."""
    spec = {
        "parts": [
            {"ref": "U1", "value": "MCU", "symbol": "Connector_Generic:Conn_01x04",
             "footprint": "SOIC-8", "at_mm": [100.0, 100.0]},
            {"ref": "R1", "value": "10k", "symbol": "Device:R",
             "footprint": "0402", "at_mm": [120.0, 100.0]},
        ],
        "nets": [
            {"name": "VCC", "nodes": [["U1", "1"], ["R1", "1"]]},
            {"name": "OUT", "nodes": [["U1", "2"], ["R1", "2"]]},
        ],
    }
    out = Path(tempfile.mkdtemp())
    res = build_project(spec, out, project_name="vs_smoke", strict_footprints=False)
    assert res["ok"]
    vs = res["lethal_visual_short"]
    assert {"overlay", "crossing", "total", "items"} <= set(vs)
    assert all(isinstance(vs[k], int) for k in ("overlay", "crossing", "total"))


# --- H2: selector guard (monotone — never PICK a combo that raises visual-short) ---
# Tuple shape: (combo, res, honest_area, serial_lex, xnet, overlay, crossing). The
# picker only reads combo/area/lex/counts, so res can be None here.
def _run(combo, area, lex, overlay, crossing, xnet=0):
    return (combo, None, area, lex, xnet, overlay, crossing)


def test_selector_excludes_combo_that_raises_overlay():
    """A lower-AREA candidate that RAISES overlay past the default is excluded → the
    picker keeps the default (the monotone guard, even though area would prefer it)."""
    from kicad_mcp.authoring.sch_gd.glue import _pick_best_lever_run
    base = _run({}, 10.0, (0, 0, 5, 2), overlay=6, crossing=1)
    raises_overlay = _run({"bad": True}, 5.0, (0, 0, 5, 2), overlay=8, crossing=1)
    assert _pick_best_lever_run([base, raises_overlay])[0] == {}


def test_selector_excludes_combo_that_raises_crossing():
    """Same for the faithful different-net crossing (incl. wire×stub)."""
    from kicad_mcp.authoring.sch_gd.glue import _pick_best_lever_run
    base = _run({}, 10.0, (0, 0, 5, 2), overlay=6, crossing=1)
    raises_crossing = _run({"bad": True}, 5.0, (0, 0, 5, 2), overlay=6, crossing=2)
    assert _pick_best_lever_run([base, raises_crossing])[0] == {}


def test_selector_allows_combo_that_holds_or_lowers_visual_short():
    """A lower-area candidate that HOLDS/LOWERS visual-short is allowed (guard is
    monotone non-regression, not a freeze) — and a visual-short reduction is exempt
    from the churn guard."""
    from kicad_mcp.authoring.sch_gd.glue import _pick_best_lever_run
    base = _run({}, 10.0, (0, 0, 5, 2), overlay=6, crossing=1)
    better = _run({"good": True}, 5.0, (0, 0, 5, 2), overlay=5, crossing=0)
    assert _pick_best_lever_run([base, better])[0] == {"good": True}

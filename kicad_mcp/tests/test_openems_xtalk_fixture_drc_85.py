"""Issue #85 — the crosstalk fixtures are boards KiCad loads and DRC passes.

Both coupled-line fixtures poured GND flush with Edge.Cuts, with no zone fill
settings, the way the IFA counterpoise (SR-3396) and the distributed-element
boards (SR-3330) did:

* ``emit_coupled_pair_pcb``: a ``copper_edge_clearance`` error under KiCad's
  default 0.5 mm rule, a refill that pulled the pour back, a stored fill read
  as a legacy stroked one, and four ``silk_overlap`` warnings (the two lines'
  port references and values, 0.4 mm apart, drawn over each other);
* ``emit_coupled_stripline_pcb``: "Failed to load board" in kicad-cli 10. The
  board had THREE copper layers (F.Cu / In1.Cu / B.Cu) and KiCad loads only an
  even copper count; the lower plane is now In2.Cu over a backing core.

Held here with real DRC (``run_drc`` under a generated project, as stored and
after a refill), plus the property the solve depends on: the pour keeps its
size and its place relative to the traces, so the openEMS rig — whose
substrate extent is the pours' outline, never Edge.Cuts — is the rig the
floors were measured on, translated by the edge clearance.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from kicad_mcp.drc import run_drc
from kicad_mcp.openems.run import _extract_coupled_lines
from kicad_mcp.openems.xtalk import (
    EDGE_CLEARANCE_MM,
    emit_coupled_pair_pcb,
    emit_coupled_stripline_pcb,
)
from kicad_mcp.project_file import ensure_project_file

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                               reason="kicad-cli not on PATH")

#: What KiCad still says of a clean fixture, per kind: the pours have no pad
#: or via on their net; the microstrip ports' footprint library is not in the
#: project's table; the stripline traces end in no pad (it has no ports).
EXPECTED_WARNINGS = {
    "microstrip": {"isolated_copper", "lib_footprint_issues"},
    "stripline": {"isolated_copper", "track_dangling"},
}

EMIT = {
    "microstrip": (emit_coupled_pair_pcb, {"width_mm": 0.2, "gap_mm": 0.2, "h_mm": 0.2}),
    "stripline": (emit_coupled_stripline_pcb, {"width_mm": 0.2, "gap_mm": 0.2, "b_mm": 0.4}),
}


def _emit(kind: str, tmp_path: Path) -> Path:
    fn, kw = EMIT[kind]
    out = fn(tmp_path / f"{kind}.kicad_pcb", **kw)
    made = ensure_project_file(out, fab_profile=None)
    assert made["ok"], made
    return out


@needs_cli
@pytest.mark.parametrize("refill", [False, True], ids=["stored", "refilled"])
@pytest.mark.parametrize("kind", sorted(EMIT))
def test_fixture_loads_and_passes_kicad_drc(kind, refill, tmp_path: Path):
    out = _emit(kind, tmp_path)
    res = run_drc(out, schematic_parity=False, refill_zones=refill,
                  report_path=out.with_suffix(f".drc{int(refill)}.json"))
    assert res.report is not None, res.stderr        # the board loaded
    assert res.design_rules["builtin_rules"] is False
    errors = [v for v in res.report["violations"] if v["severity"] == "error"]
    warnings = {v["type"] for v in res.report["violations"] if v["severity"] != "error"}
    assert [(v["type"], v["description"]) for v in errors] == []
    assert res.report["unconnected_items"] == []
    assert warnings <= EXPECTED_WARNINGS[kind]
    assert "silk_overlap" not in warnings
    assert "Legacy zone fill" not in (res.stderr or "")


def test_stripline_fixture_has_an_even_copper_count(tmp_path: Path):
    text = _emit("stripline", tmp_path).read_text()
    layers = text[text.index("\t(layers"):text.index("\t(setup")]
    copper = [ln for ln in layers.splitlines() if '.Cu" signal' in ln]
    assert len(copper) == 4
    assert '(zone (net 3) (net_name "GND") (layer "F.Cu")' in text
    assert '(zone (net 3) (net_name "GND") (layer "In2.Cu")' in text
    assert '(layer "B.Cu")' not in text[text.index("(net 0"):]   # B.Cu is empty


@pytest.mark.parametrize("kind", sorted(EMIT))
def test_the_outline_is_drawn_outside_the_pours(kind, tmp_path: Path):
    """Pour = (c, c)..(L + c, W + c); Edge.Cuts = (0, 0)..(L + 2c, W + 2c);
    the zone carries KiCad's fill settings; nothing is at a negative
    coordinate."""
    from kicad_mcp.analysis.pdn import _parse_pcb

    c = EDGE_CLEARANCE_MM
    assert c == 0.5
    out = _emit(kind, tmp_path)
    text = out.read_text()
    pcb = _parse_pcb(out)
    zones = pcb["zones"]
    assert len(zones) == (1 if kind == "microstrip" else 2)
    for z in zones:
        xs = [p[0] for p in z.outline]
        ys = [p[1] for p in z.outline]
        assert (min(xs), min(ys), max(xs), max(ys)) == pytest.approx((c, c, 50.0 + c, 8.0 + c))
        assert list(z.fills.values()) == [[z.outline]]
    assert "(end 51.0 0)" in text and "(end 51.0 9.0)" in text
    assert text.count("(filled_areas_thickness no)") == len(zones)
    # footprint-local field offsets may be negative; board coordinates not
    assert not re.search(r"\(xy -|\((?:start|end) -|\(footprint [^\n]*\(at -", text)


@pytest.mark.parametrize("kind", sorted(EMIT))
def test_the_solved_rig_is_the_old_one_translated(kind, tmp_path: Path):
    """What the solve reads — traces, gap, stackup, substrate extent — is the
    pre-#85 fixture's, every coordinate shifted by the edge clearance."""
    c = EDGE_CLEARANCE_MM
    g = _extract_coupled_lines(_emit(kind, tmp_path))
    old = {"x0": 5.0, "x1": 45.0, "yA": 3.8, "yB": 4.2,
           "sub_xmin": 0.0, "sub_xmax": 50.0, "sub_ymin": 0.0, "sub_ymax": 8.0}
    for k, v in old.items():
        assert g[k] == pytest.approx(v + c, abs=1e-9), k
    assert g["width_mm"] == pytest.approx(0.2) and g["gap_mm"] == pytest.approx(0.2)
    if kind == "stripline":
        assert g["kind"] == "stripline" and g["signal_layer"] == "In1.Cu"
        assert g["b_mm"] == pytest.approx(0.4) and g["z_strip_mm"] == pytest.approx(0.2)
    else:
        assert g["kind"] == "microstrip" and g["h_mm"] == pytest.approx(0.2)

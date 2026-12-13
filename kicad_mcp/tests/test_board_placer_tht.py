"""SR-466: board placers must respect through-hole library-footprint envelopes.

The ne555_pwm template spec (DIP-8 + axial R + 3386P pot + 2x DO-35 + 3x disc
caps + pin header — all real KiCad TH library footprints) is the measured
repro: with pad-union-only envelopes the cascade left silk-vs-ref-text
overlaps and the global placer packed parts into each other's courtyards
(5 courtyards_overlap + 2 pth_inside_courtyard + 10 silk_overlap).
:func:`footprint_geom._library_envelope` now merges the parsed F.CrtYd/silk
graphics + Reference-text box into the spacing half-extents; these tests pin
the end-to-end DRC result for both strategies plus the envelope unit facts.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.board_placer import placer_config
from kicad_mcp.authoring.templates import synthesize_from_template


@pytest.fixture(scope="module")
def _kicad():
    from kicad_mcp.cli import KiCadCli
    cli = KiCadCli()
    if not cli.binary or not Path(cli.binary).exists():
        pytest.skip("kicad-cli not available")
    return cli


def _tht_spec():
    return synthesize_from_template("ne555_pwm", {})["spec"]


def _footprint_extent_mm2(pcb: Path) -> float:
    """Board occupancy proxy: bbox area of footprint origins (anchor spread)."""
    import re
    xs, ys = [], []
    for m in re.finditer(
            r'\(footprint "[^"]+"\s*\(layer[^)]*\)\s*\(uuid[^)]*\)\s*'
            r'\(at ([-\d.]+) ([-\d.]+)', pcb.read_text()):
        xs.append(float(m.group(1)))
        ys.append(float(m.group(2)))
    assert xs, "no footprints found in emitted PCB"
    return (max(xs) - min(xs)) * (max(ys) - min(ys))


def _drc_violations(_kicad, pcb: Path, out: Path) -> list[dict]:
    drc = _kicad.drc(pcb, report_path=out / "drc.json")
    assert drc.returncode == 0, drc.stderr
    return drc.report.get("violations", [])


def test_tht_cascade_place_board_drc_zero(_kicad, tmp_path):
    """Cascade placement of the TH spec is DRC-0 — and stays compact.

    Pre-SR-466: 2 silk_overlap (neighbour silk crossing D1/C3 ref text).
    Measured post-fix: 58 x 30.5 mm, 1769 mm² anchor spread — the area bound
    guards against "fixing" overlaps by spreading (template stopgap is
    6930 mm²).
    """
    out = tmp_path / "tht_cascade"
    res = build_project(_tht_spec(), out, project_name="tht_cascade",
                        place_board=True)
    assert res["ok"], res
    pcb = Path(res["files"]["pcb"])
    violations = _drc_violations(_kicad, pcb, out)
    assert not violations, [v.get("type") for v in violations]
    assert _footprint_extent_mm2(pcb) < 2500.0


def test_tht_global_placer_no_courtyard_violations(_kicad, tmp_path):
    """Global (force-directed) placement never packs TH parts into each
    other's courtyards.

    Pre-SR-466: 5 courtyards_overlap + 2 pth_inside_courtyard + 10 silk_overlap.
    Only the courtyard classes are pinned hard (silk-0 was measured but is a
    bonus, not the adaptive-clearance contract).
    """
    out = tmp_path / "tht_global"
    res = build_project(_tht_spec(), out, project_name="tht_global",
                        place_board=True, placer=placer_config("global"))
    assert res["ok"], res
    pcb = Path(res["files"]["pcb"])
    violations = _drc_violations(_kicad, pcb, out)
    bad = [v for v in violations
           if v.get("type") in ("courtyards_overlap", "pth_inside_courtyard")]
    assert not bad, [(v.get("type"), v.get("description")) for v in bad]


# --- envelope unit facts (no kicad-cli needed) -------------------------------

def _part_of(spec, ref):
    from kicad_mcp.authoring.pcb_writer import parse_spec
    circuit = parse_spec(spec)
    return next(p for p in circuit.parts if p.ref == ref)


def test_tht_envelope_covers_ref_text_and_courtyard():
    """A disc cap's spacing envelope covers its library courtyard AND its
    Reference text (at local (2.5, -2.5), the pre-SR-466 silk_overlap source)."""
    spec = _tht_spec()
    part = _part_of(spec, "C3")  # C_Disc_D5.0mm: pads y-extent only ±0.8
    env = geom._library_envelope(part.footprint)
    assert env is not None and env["gfx_bbox"] is not None
    assert env["ref"] is not None
    hw, hh = geom.courtyard_half_extents(part)
    x0, y0, x1, y1 = env["gfx_bbox"]
    assert hw >= max(abs(x0), abs(x1)) and hh >= max(abs(y0), abs(y1))
    ry = env["ref"][1]
    assert hh > abs(ry), "envelope must extend past the ref-text anchor"


def test_smd_catalog_envelope_unchanged():
    """SMD catalog families carry no library source — the envelope stays the
    exact pad-union derivation (byte-identical placements)."""
    from kicad_mcp.authoring.pcb_writer import FOOTPRINT_CATALOG, parse_spec
    assert geom._library_envelope("0603") is None
    spec = {
        "parts": [{"ref": "R1", "value": "1k", "footprint": "0603"}],
        "nets": [],
    }
    part = parse_spec(spec).parts[0]
    # hand-walked pad union of the 0603 entry + default clearance
    max_rx = max(abs(px) + pw / 2 for (_n, (px, _py), (pw, _ph))
                 in FOOTPRINT_CATALOG["0603"]["pads"])
    max_ry = max(abs(py) + ph / 2 for (_n, (_px, py), (_pw, ph))
                 in FOOTPRINT_CATALOG["0603"]["pads"])
    assert geom.courtyard_half_extents(part) == (
        max_rx + geom.COURTYARD_CLEARANCE_MM,
        max_ry + geom.COURTYARD_CLEARANCE_MM)

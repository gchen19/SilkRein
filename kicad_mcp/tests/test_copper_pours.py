"""Phase 16 B′.2 — copper-pour (zone) generation.

``build_pcb(generate_pours=True)`` emits copper pours: a ground **return plane**
always (B.Cu on 2-layer, In1.Cu on ≥4-layer), and — opt-in — a dominant power
rail on an inner plane (≥4-layer). Pours are emitted as the zone *outline*; KiCad
materialises the fill (anti-pads + thermal reliefs) on refill
(``KiCadCli.refill_zones`` / ``export gerbers --check-zones``). The analysis
stack (``pdn`` / ``ac_pdn``) meshes the outline directly, so a generated pour is
immediately gradeable. Default-off is byte-identical ("no zones").

⚠ A power plane is *not* unconditionally beneficial (its interplane capacitance
can introduce a PDN anti-resonance — see ``ac_pdn`` / the B1 finding); it is
opt-in and oracle-gradeable, not default.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import build_pcb, parse_spec
from kicad_mcp.analysis.ac_pdn import analyze_ac_pdn
from kicad_mcp.cli import KiCadCli


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


def _spec(layers=2, size=(40.0, 30.0)):
    return {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "SOIC-8"},
            {"ref": "C1", "value": "100nF", "footprint": "0402"},
            {"ref": "C2", "value": "10uF", "footprint": "0805"},
        ],
        "nets": [
            {"name": "+3V3", "nodes": [["U1", "8"], ["C1", "1"], ["C2", "1"]]},
            {"name": "GND", "nodes": [["U1", "5"], ["C1", "2"], ["C2", "2"]]},
            {"name": "SIG", "nodes": [["U1", "1"], ["U1", "4"]]},
        ],
        "board": {"layers": layers, "size_mm": list(size)},
    }


def _zones(text):
    """[(net_name, layer)] for every emitted zone."""
    return re.findall(
        r'\(zone\s+\(net \d+\)\s+\(net_name "([^"]+)"\)\s+\(layer "([^"]+)"\)', text)


# --- default-off byte-identical --------------------------------------------

def test_default_off_byte_identical(tmp_path: Path):
    a, b = tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb"
    build_pcb(parse_spec(_spec()), a)
    build_pcb(parse_spec(_spec()), b, generate_pours=False)
    assert a.read_bytes() == b.read_bytes()
    assert "(zone" not in a.read_text()


# --- ground return plane ---------------------------------------------------

def test_ground_pour_on_bcu_for_2layer(tmp_path: Path):
    out = tmp_path / "p.kicad_pcb"
    build_pcb(parse_spec(_spec(layers=2)), out, generate_pours=True)
    assert _zones(out.read_text()) == [("GND", "B.Cu")]


def test_ground_pour_on_inner_for_4layer(tmp_path: Path):
    out = tmp_path / "p.kicad_pcb"
    build_pcb(parse_spec(_spec(layers=4)), out, generate_pours=True)
    assert ("GND", "In1.Cu") in _zones(out.read_text())


# --- power plane is opt-in (≥4-layer only) ---------------------------------

def test_power_plane_opt_in(tmp_path: Path):
    out = tmp_path / "p.kicad_pcb"
    build_pcb(parse_spec(_spec(layers=4)), out, generate_pours=True)
    assert not any(n == "+3V3" for n, _ in _zones(out.read_text()))  # off by default

    out2 = tmp_path / "p2.kicad_pcb"
    build_pcb(parse_spec(_spec(layers=4)), out2, generate_pours=True,
              pour_power_planes=True)
    z = _zones(out2.read_text())
    assert ("GND", "In1.Cu") in z and ("+3V3", "In2.Cu") in z


def test_no_inner_power_plane_on_2layer(tmp_path: Path):
    out = tmp_path / "p.kicad_pcb"
    build_pcb(parse_spec(_spec(layers=2)), out, generate_pours=True,
              pour_power_planes=True)
    # No inner layer exists → only the GND return plane on B.Cu.
    assert _zones(out.read_text()) == [("GND", "B.Cu")]


# --- geometry: inset from the board edge -----------------------------------

def test_pour_inset_from_board_edge(tmp_path: Path):
    out = tmp_path / "p.kicad_pcb"
    build_pcb(parse_spec(_spec(layers=2, size=(40.0, 30.0))), out,
              generate_pours=True, pour_clearance_mm=0.5)
    # The zone polygon sits inside the 0,0..40,30 board by the 0.5 mm clearance.
    m = re.search(r'\(zone.*?\(polygon\s+\(pts\s+(.*?)\)\s*\)', out.read_text(), re.S)
    xs = [float(x) for x in re.findall(r'\(xy ([\d.]+) [\d.]+\)', m.group(1))]
    ys = [float(y) for y in re.findall(r'\(xy [\d.]+ ([\d.]+)\)', m.group(1))]
    assert min(xs) == pytest.approx(0.5) and max(xs) == pytest.approx(39.5)
    assert min(ys) == pytest.approx(0.5) and max(ys) == pytest.approx(29.5)


def test_tiny_board_emits_no_pour(tmp_path: Path):
    out = tmp_path / "p.kicad_pcb"
    # 0.6×0.6 board can't be inset by 0.5/side → no pour (degenerate).
    build_pcb(parse_spec(_spec(layers=2, size=(0.6, 0.6))), out,
              generate_pours=True, pour_clearance_mm=0.5)
    assert "(zone" not in out.read_text()


# --- the analysis stack reads the generated pour ---------------------------

def test_ac_pdn_reads_generated_power_plane(tmp_path: Path):
    """A generated power plane is discovered by analyze_ac_pdn and contributes
    plane capacitance (the pour is immediately gradeable — no human-drawn zone)."""
    out = tmp_path / "p.kicad_pcb"
    build_pcb(parse_spec(_spec(layers=4)), out, generate_pours=True,
              pour_power_planes=True)
    res = analyze_ac_pdn(out, "+3V3", v_ripple_v=0.05, i_transient_a=1.0)
    assert res["ok"], res
    assert res["branches"]["plane_cap_f"] > 0.0


# --- DRC-clean + refill materialises the fill (need kicad-cli) --------------

def test_poured_board_is_drc_clean(cli: KiCadCli, tmp_path: Path):
    out = tmp_path / "p.kicad_pcb"
    build_pcb(parse_spec(_spec(layers=4)), out, generate_pours=True,
              pour_power_planes=True)
    res = cli.drc(out, report_path=tmp_path / "drc.json", schematic_parity=False)
    errs = [v for v in res.report.get("violations", []) if v["severity"] == "error"]
    assert errs == [], errs


def test_refill_materialises_filled_copper(cli: KiCadCli, tmp_path: Path):
    out = tmp_path / "p.kicad_pcb"
    build_pcb(parse_spec(_spec(layers=4)), out, generate_pours=True,
              pour_power_planes=True)
    assert out.read_text().count("filled_polygon") == 0  # outline only at emit
    res = cli.refill_zones(out)
    assert res.ok
    assert out.read_text().count("filled_polygon") >= 2  # GND + power planes filled

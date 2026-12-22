"""The product antenna tools against known answers, on the real engine (#612)."""
from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("CSXCAD")
from silkroute.em.openems import product_tool

from tests._fdtd_gate_health import grade_every_run

pytestmark = pytest.mark.openems

BLE = Path(__file__).parent / "fixtures" / "openems_2442" / "ble_ifa.kicad_pcb"


def two_dipoles(path: Path, spacing_mm: float) -> list[dict]:
    """Two parallel 54 mm strip dipoles on a thin film, each fed across a 1 mm gap."""
    length, w, gap = 54.0, 1.0, 1.0
    width, height = length + 10, spacing_mm + 12
    cx, rows = width / 2, [height / 2 - spacing_mm / 2, height / 2 + spacing_mm / 2]

    def arm(x0, x1, y):
        pts = " ".join(f"(xy {x} {v})" for x, v in (
            (x0, y - w / 2), (x1, y - w / 2), (x1, y + w / 2), (x0, y + w / 2)))
        return (f'(gr_poly (pts {pts}) (stroke (width 0) (type solid)) (fill yes)'
                ' (layer "F.Cu"))')

    copper = "\n".join(arm(cx - length / 2, cx - gap / 2, y) + arm(cx + gap / 2, cx + length / 2, y)
                       for y in rows)
    path.write_text(f'''(kicad_pcb (version 20241229) (generator "test") (general (thickness 0.27))
(paper "A4") (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))
(setup (stackup (layer "F.Cu" (type "copper") (thickness 0.035))
 (layer "dielectric 1" (type "core") (thickness 0.2) (epsilon_r 1.05) (loss_tangent 0))
 (layer "B.Cu" (type "copper") (thickness 0.035))))
(net 0 "")
{copper}
(gr_rect (start 0 0) (end {width} {height}) (stroke (width 0.1) (type solid)) (fill no)
 (layer "Edge.Cuts")))''')
    return [{"name": n, "band_hz": [2.45e9, 2.55e9],
             "port": {"at": [cx, y], "gap_mm": gap, "width_mm": w, "direction": "x"}}
            for n, y in zip("ab", rows, strict=True)]


def test_two_dipoles_a_quarter_wave_apart_couple_as_the_textbook_says(tmp_path, monkeypatch):
    """Induced-EMF mutual impedance at 0.25 wavelengths, 40.8 - j28.4 ohm: -9.28 dB."""
    pcb = tmp_path / "two.kicad_pcb"
    ants = two_dipoles(pcb, 30.0)
    runs = grade_every_run(monkeypatch)
    r = product_tool.openems_antenna_isolation(str(pcb), ants, cell_mm=1.6)
    assert r["ok"] and not r["warnings"], r
    assert len(runs) == 2
    [pair] = r["pairs"]
    assert pair["bands"][0]["isolation_db"] == pytest.approx(9.28, abs=0.7)
    assert pair["reciprocity_error_db"] < 0.3
    assert pair["bands"][0]["ecc"] < 0.02


def test_a_plastic_slab_pulls_the_ble_antenna_down_as_a_second_solver_says(tmp_path, monkeypatch):
    """2 mm of eps_r 3 held 1 mm over the board: -4.3 % in EMerge (FEM, 2026-12-22)."""
    slab = {"x_mm": [-2, 37], "y_mm": [-2, 31], "z_mm": [1, 3],
            "material": {"eps_r": 3.0, "tan_delta": 0.01}}
    runs = grade_every_run(monkeypatch)
    r = product_tool.openems_antenna_in_product(
        str(BLE), 2.44e9, [{"name": "slab", "bodies": [slab]}], band_hz=[2.4e9, 2.4835e9],
        port={"at": [5.7838, 10.0], "width_mm": 2.949, "axis": "x"}, cell_mm=1.6)
    assert r["ok"] and not r["warnings"], r
    assert len(runs) == 2
    [case] = r["cases"]
    assert case["delta_f_pct"] == pytest.approx(-4.3, abs=1.0)
    assert r["bare"]["f_dip_hz"] == pytest.approx(2.471e9, rel=0.03)

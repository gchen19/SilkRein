"""#573: the generators draw in KiCad's frame, top view with Y down.

A land read off a drawing with Y up comes out mirrored: every pin lands on another
pin's pad and nothing in the file says so. Leads run counter-clockwise on all of
these parts.
"""
from __future__ import annotations

import math
from pathlib import Path

import pytest
from silkrein.parts.extraction import build_footprint_from_extraction
from silkrein.parts.extraction.models import (
    BodyDimensions,
    FootprintExtraction,
    PackageDrawing,
    Toleranced,
)
from silkrein.parts.footprints import generators as G
from silkrein.parts.footprints import land_patterns_ti, save_to_pretty
from silkrein.parts.footprints.parse import parse_kicad_mod

from ._stock_extraction import STOCK

GOLDEN = Path(__file__).parent / "datasets" / "hand_authored_references"


def _pads(path: Path) -> dict[str, tuple]:
    return {p.number: (p.position_mm, p.size_mm) for p in parse_kicad_mod(path).pads if p.number}


def _turns(at: list[tuple[float, float]]) -> int:
    """+1 when the points go once around counter-clockwise as seen on screen."""
    x = [p[0] for p in at]
    y = [p[1] for p in at]
    cx, cy = (min(x) + max(x)) / 2, (min(y) + max(y)) / 2
    angles = [math.atan2(-(b - cy), a - cx) for a, b in at]
    steps = [math.remainder(b - a, 2 * math.pi)
             for a, b in zip(angles, [*angles[1:], angles[0]], strict=True)]
    return round(sum(steps) / (2 * math.pi))


@pytest.mark.parametrize("make", [
    G.wqfn_fcrlf33, G.qfn18_udcf, G.vqfn_rhl0020a,
    land_patterns_ti.vqfn_hr9_rwl0009a, land_patterns_ti.vqfn_hr10_rpa0010a],
    ids=lambda f: f.__name__)
def test_hard_coded_lands_run_counter_clockwise(tmp_path, make):
    pads = _pads(save_to_pretty(make(), tmp_path, "x"))
    outer = max(max(abs(x), abs(y)) for (x, y), _ in pads.values())
    ring = [pads[n][0] for n in sorted((n for n in pads if n.isdigit()), key=int)
            if max(abs(v) for v in pads[n][0]) > 0.55 * outer]
    assert len(ring) >= 6
    assert _turns(ring) == 1


def test_rhl20_matches_its_corrected_reference(tmp_path):
    built = _pads(save_to_pretty(G.vqfn_rhl0020a(), tmp_path, "x"))
    assert built == _pads(GOLDEN / "tps61088" / "footprints" / "RHL0020A.kicad_mod")


def test_rhl20_pins_lie_where_stock_has_them(tmp_path):
    stock = STOCK / "Package_DFN_QFN.pretty" / "Texas_VQFN-RHL-20.kicad_mod"
    if not stock.exists():
        pytest.skip("KiCad's stock footprints are not installed")
    built, want = _pads(save_to_pretty(G.vqfn_rhl0020a(), tmp_path, "x")), _pads(stock)
    for n in map(str, range(1, 21)):
        # Both read TI's drawing: 0.15 mm apart until #1114 corrected ours, now the same.
        assert built[n][0] == pytest.approx(want[n][0], abs=1e-6), n


def _sot23(**more):
    return G.sot23(name="s", pin12_span_mm=1.9, row_span_mm=1.875, pad_length_mm=1.475,
                   pad_width_mm=0.6, body_length_mm=2.9, body_width_mm=1.3, **more)


def test_sot23_is_the_stock_pose(tmp_path):
    """It was turned and mirrored: base and emitter changed places."""
    pads = _pads(save_to_pretty(_sot23(), tmp_path, "x"))
    assert pads == {"1": ((-0.9375, -0.95), (1.475, 0.6)), "2": ((-0.9375, 0.95), (1.475, 0.6)),
                    "3": ((0.9375, 0.0), (1.475, 0.6))}
    stock = STOCK / "Package_TO_SOT_SMD.pretty" / "SOT-23.kicad_mod"
    if stock.exists():
        assert _pads(stock) == pads


def _drawn_sot23(tmp_path, pitch: float, length: float = 2.9):
    def t(low: float, high: float) -> Toleranced:
        return Toleranced(min=low, max=high)
    e = FootprintExtraction(
        part_number="S", package_family="SOT-23", pin_count=3, pitch_mm=pitch,
        body_mm=BodyDimensions(width=1.3, length=length),
        package_drawing=PackageDrawing(lead_span_mm=t(2.1, 2.64), terminal_length_mm=t(0.4, 0.6),
                                       terminal_width_mm=t(0.3, 0.5)))
    return build_footprint_from_extraction(e, tmp_path / "x.kicad_mod", run_kicad_drc=False)


@pytest.mark.parametrize("pitch,said", [(0.95, False), (1.9, True)])
def test_sot23_drawing_with_either_pitch(tmp_path, pitch, said):
    """Drawings print e = 0.95 and e1 = 1.9; e1 put pins 1 and 2 3.8 mm apart."""
    res = _drawn_sot23(tmp_path, pitch)
    assert res.ok, res.error
    assert res.copper_source == "calculated"
    at = {n: p[0] for n, p in _pads(res.path).items()}
    assert (at["1"][1], at["2"][1]) == (-0.95, 0.95)
    assert at["1"][0] == at["2"][0] < 0 < at["3"][0]
    assert any("e1" in w for w in res.land_pattern["warnings"]) is said


def test_sot23_pitch_wider_than_the_body_is_refused(tmp_path):
    res = _drawn_sot23(tmp_path, 1.3, length=2.0)
    assert not res.ok
    assert "do not fit" in res.error


def test_qfn_rectangular_exposed_pad_off_centre(tmp_path):
    fp = G.qfn(name="q", pincount=24, pitch_mm=0.5, pad_length_mm=0.8, pad_width_mm=0.25,
               pad_span_mm=3.9, pad_span_y_mm=4.9, body_size_mm=4.0, body_width_mm=5.0,
               ep_size_mm=2.4, ep_size_y_mm=3.4, ep_offset_mm=(0.1, -0.2))
    pads = _pads(save_to_pretty(fp, tmp_path, "x"))
    assert pads["25"] == ((0.1, -0.2), (2.4, 3.4))


def test_lqfp_exposed_pad_and_long_body(tmp_path):
    fp = G.lqfp(name="q", pincount=64, pitch_mm=0.5, pad_length_mm=1.5, pad_width_mm=0.3,
                pad_span_mm=11.4, body_size_mm=10.0, body_width_mm=14.0, pad_span_y_mm=15.4,
                ep_size_mm=5.0, ep_size_y_mm=6.0)
    pads = _pads(save_to_pretty(fp, tmp_path, "x"))
    assert pads["65"] == ((0.0, 0.0), (5.0, 6.0))
    assert (pads["1"][0][0], pads["17"][0][1]) == (-5.7, 7.7)


def test_to252_takes_lead_numbers_and_its_own_origin(tmp_path):
    fp = G.to252(name="t", lead_pincount=2, lead_pitch_mm=4.56, lead_pad_length_mm=3.0,
                 lead_pad_width_mm=1.6, tab_pad_length_mm=6.4, tab_pad_width_mm=5.8,
                 tab_to_lead_span_mm=6.3, body_length_mm=6.6, body_width_mm=6.1,
                 lead_numbers=("1", "3"), lead_y_mm=4.2)
    pads = _pads(save_to_pretty(fp, tmp_path, "x"))
    assert set(pads) == {"1", "2", "3"}
    assert pads["1"][0][1] == pads["3"][0][1] == 4.2
    assert pads["2"][0] == pytest.approx((0.0, -2.1))


def test_bga_rows_and_columns_may_start_anywhere(tmp_path):
    fp = G.bga(name="b", rows=2, cols=3, pitch_mm=0.8, ball_diameter_mm=0.4, first_row="J",
               first_col=5, body_length_mm=5.0, body_width_mm=3.0)
    path = save_to_pretty(fp, tmp_path, "x")
    assert set(_pads(path)) == {"J5", "J6", "J7", "K5", "K6", "K7"}

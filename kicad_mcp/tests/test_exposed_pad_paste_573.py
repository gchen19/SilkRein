"""#573: an exposed pad's paste is split into windows, as KiCad's stock parts do."""
from __future__ import annotations

import statistics

import pytest
from silkroute.parts.footprints import qfn, run_drc, save_to_pretty, soic
from silkroute.parts.footprints.parse import parse_kicad_mod
from silkroute.parts.footprints.validate import validate_footprint

from ._stock_extraction import STOCK, stock_files


def _split(path):
    pads = parse_kicad_mod(path).pads
    windows = [p for p in pads if not p.number and p.layers == ["F.Paste"]]
    return [p for p in pads if p.number], windows


def _coverage(windows, w: float, h: float) -> float:
    """Paste area over land area; a rounded corner of radius r loses (4 - pi) r^2."""
    area = sum(p.size_mm[0] * p.size_mm[1] for p in windows)
    lost = sum(0.8584 * min(0.25 * min(p.size_mm), 0.25) ** 2 for p in windows)
    return (area - lost) / (w * h)


def _qfn(tmp_path, w: float, h: float, **more):
    fp = qfn(name="q", pincount=32, pitch_mm=0.5, pad_length_mm=0.8, pad_width_mm=0.25,
             pad_span_mm=6.8, body_size_mm=7.0, ep_size_mm=w, ep_size_y_mm=h, **more)
    return save_to_pretty(fp, tmp_path, "q")


@pytest.mark.parametrize("w,h", [(0.8, 0.8), (1.7, 1.7), (3.1, 3.1), (5.6, 5.6), (1.2, 4.6),
                                 (0.6, 2.4)])
def test_paste_covers_about_two_thirds(tmp_path, w, h):
    pads, windows = _split(_qfn(tmp_path, w, h))
    (ep,) = [p for p in pads if p.number == "33"]
    assert ep.size_mm == (w, h)
    assert set(ep.layers) == {"F.Cu", "F.Mask"}          # no paste of its own
    assert 0.58 <= _coverage(windows, w, h) <= 0.66
    for p in windows:                                    # and none beside the land
        assert abs(p.position_mm[0]) + p.size_mm[0] / 2 <= w / 2
        assert abs(p.position_mm[1]) + p.size_mm[1] / 2 <= h / 2


def test_leads_keep_their_own_paste(tmp_path):
    pads, _ = _split(_qfn(tmp_path, 3.1, 3.1))
    assert all("F.Paste" in p.layers for p in pads if p.number != "33")


@pytest.mark.skipif(not (STOCK / "Package_DFN_QFN.pretty").is_dir(),
                    reason="KiCad's stock footprints are not installed")
def test_coverage_is_the_stock_one():
    covers = []
    for path in stock_files("Package_DFN_QFN", 60, pattern="*QFN-*-1EP*"):
        pads, windows = _split(path)
        ep = [p for p in pads if set(p.layers) == {"F.Cu", "F.Mask"} and p.shape != "custom"]
        if len(ep) == 1 and windows:
            covers.append(_coverage(windows, *ep[0].size_mm))
    assert len(covers) > 30
    assert statistics.median(covers) == pytest.approx(0.64, abs=0.03)


def test_thermal_vias_are_big_enough_for_a_cheap_fab(tmp_path):
    """0.3 mm holes in 0.6 mm pads; the stock 0.2 mm is below several fabs (#548)."""
    pads, windows = _split(_qfn(tmp_path, 3.1, 3.1, thermal_vias=True))
    vias = [p for p in pads if p.drill_mm]
    assert len(vias) >= 4
    assert {(p.number, p.size_mm, p.drill_mm) for p in vias} == {("33", (0.6, 0.6), 0.3)}
    back = [p for p in pads if p.layers == ["B.Cu"]]
    assert [(p.number, p.size_mm) for p in back] == [("33", (3.1, 3.1))]
    for via in vias:                                     # no paste over a hole
        for win in windows:
            dx = max(0.0, abs(via.position_mm[0] - win.position_mm[0]) - win.size_mm[0] / 2)
            dy = max(0.0, abs(via.position_mm[1] - win.position_mm[1]) - win.size_mm[1] / 2)
            assert (dx * dx + dy * dy) ** 0.5 >= 0.15
    assert 0.35 <= _coverage(windows, 3.1, 3.1) <= 0.66


def test_vias_that_do_not_fit_are_said():
    from silkroute.parts.footprints.exposed_pad_paste import add_exposed_pad
    from silkroute.parts.footprints.writer import Footprint
    assert "do not fit" in add_exposed_pad(Footprint("x"), "9", 0, 0, 0.5, 1.4, thermal_vias=True)
    assert add_exposed_pad(Footprint("x"), "9", 0, 0, 0.5, 1.4) is None


@pytest.mark.parametrize("vias", [False, True])
def test_the_pad_is_valid_in_kicad(tmp_path, vias):
    fp = soic(name="s", pincount=8, pitch_mm=1.27, pad_length_mm=1.5, pad_width_mm=0.6,
              pad_span_mm=5.4, body_length_mm=4.9, body_width_mm=3.9, ep_size_mm=2.4,
              ep_size_y_mm=3.1, ep_offset_mm=(0.0, 0.1), ep_number="9", thermal_vias=vias)
    path = save_to_pretty(fp, tmp_path, "s")
    (ep,) = [p for p in parse_kicad_mod(path).pads if p.number == "9" and "F.Cu" in p.layers]
    assert (ep.position_mm, ep.size_mm) == ((0.0, 0.1), (2.4, 3.1))
    assert not [i for i in validate_footprint(path).issues if "overlap" in i.kind]
    from silkroute.core.cli import find_kicad_cli
    try:
        find_kicad_cli()
    except FileNotFoundError:
        pytest.skip("kicad-cli not installed")
    drc = run_drc(path)
    assert not drc.error
    assert drc.hard_violations() == []

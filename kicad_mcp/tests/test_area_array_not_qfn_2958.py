"""SR-2958 — a QFN is not an area array.

``board_craft.array_geometry`` is the one detector ``report_bga_escape``,
``check_placement``, the SR-2550 build note, ``fanout`` and the backside-decap
placer share. It used to call a footprint an array when >= 4 pads sat off
ring 0 of its pad GRID, where a ring is a grid-level index. A hot-rod QFN's
side pads sit at several staggered offsets, and a plain QFN's corner pads sit
on the diagonal, so each read as an inner ring: solar_charger's U3
(WQFN-HR18, 0.4 mm) carried a false ``bga_escape: … blocked`` warning on every
build. An array now needs >= 4 pads off the outer ring whose copper stands a
quarter pitch clear of the land pattern's convex outline, thermal pads
excluded — and a BGA with a depopulated centre keeps all of its inner rings.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb.board_craft import _rings, array_geometry

_TESTS = Path(__file__).parent
_REPO = _TESTS.parent.parent
_WQFN = (_TESTS / "datasets" / "phase17_bq25622" / "footprints.pretty"
         / "WQFN-HR18__RYK_TEX.kicad_mod")
_SOLAR = _REPO / "solar_charger" / "solar_charger.kicad_pcb"


@dataclass(frozen=True)
class _P:
    num: str
    local_at: tuple[float, float]
    size: tuple[float, float]


def _old_rule(pads) -> bool:
    return sum(1 for r in _rings(pads).values() if r >= 1) >= 4


def _firsts(entry_pads) -> list[_P]:
    seen: dict[str, _P] = {}
    for num, (x, y), (w, h) in entry_pads:
        seen.setdefault(str(num), _P(str(num), (float(x), float(y)), (float(w), float(h))))
    return list(seen.values())


def _wqfn_pads() -> list[_P]:
    from kicad_mcp.authoring.library_footprint import build_catalog_entry
    return _firsts(build_catalog_entry("BQ25622RYKR:WQFN-HR18__RYK_TEX", _WQFN)["pads"])


def _grid(n: int, pitch: float, d: float, hole: int = 0) -> list[_P]:
    """An ``n`` x ``n`` ball grid with the central ``hole`` x ``hole`` removed."""
    lo, out = (n - hole) // 2, []
    for i in range(n):
        for j in range(n):
            if hole and lo <= i < lo + hole and lo <= j < lo + hole:
                continue
            c = (n - 1) / 2
            out.append(_P(f"{chr(65 + i)}{j + 1}", ((j - c) * pitch, (i - c) * pitch), (d, d)))
    return out


def _qfn_with_corner_pads() -> list[_P]:
    """A 20-pad 3 x 3 QFN, 0.5 mm, whose corner pads sit on the diagonal
    (KiCad's SiliconLabs_QFN-20-1EP), plus its exposed pad."""
    pads, k = [], 1
    for side in range(4):
        for t in (-0.75, -0.25, 0.25, 0.75):
            x, y, w, h = [(-1.55, t, 0.9, 0.3), (t, 1.55, 0.3, 0.9),
                          (1.55, -t, 0.9, 0.3), (-t, -1.55, 0.3, 0.9)][side]
            pads.append(_P(str(k), (x, y), (w, h)))
            k += 1
    for x, y in ((-1.25, -1.25), (1.25, -1.25), (1.25, 1.25), (-1.25, 1.25)):
        pads.append(_P(str(k), (x, y), (0.3, 0.3)))
        k += 1
    pads.append(_P(str(k), (0.0, 0.0), (1.8, 1.8)))
    return pads


def test_the_hot_rod_wqfn_is_not_an_area_array():
    pads = _wqfn_pads()
    assert len(pads) == 18
    assert _old_rule(pads), "the fixture no longer shows the SR-2958 misread"
    assert array_geometry(pads)[2] is False


def test_a_qfn_whose_corner_pads_sit_on_the_diagonal_is_not_an_area_array():
    pads = _qfn_with_corner_pads()
    assert _old_rule(pads)
    assert array_geometry(pads)[2] is False


def test_a_full_bga_is_an_area_array():
    assert array_geometry(_grid(10, 0.8, 0.4))[2] is True


def test_a_multi_ring_bga_with_a_depopulated_centre_stays_an_area_array():
    pads = _grid(15, 0.8, 0.4, hole=5)            # rings 0..4, centre 5 x 5 empty
    assert set(_rings(pads).values()) == {0, 1, 2, 3, 4}
    pitch, _rings_of, area = array_geometry(pads)
    assert area is True and pitch == pytest.approx(0.8)
    # one inner ring around an empty middle is still an array
    assert array_geometry(_grid(8, 0.5, 0.25, hole=4))[2] is True


def test_a_depopulated_wlcsp_stays_an_area_array():
    # Macronix WLCSP-12: a 4 x 4 grid without B1/B4/C1/C4 — the inner balls
    # have no neighbour beside them, but they are well inside the outline
    pads = [p for p in _grid(4, 0.5, 0.2) if p.num not in {"B1", "B4", "C1", "C4"}]
    assert array_geometry(pads)[2] is True


def test_a_large_center_pad_does_not_make_an_array():
    """Thermal pads are excluded: a 3 x 3 field of module ground pads alone,
    inside a ring of signal lands, is not a ball field."""
    ring = [p for p in _grid(12, 0.8, 0.4) if _rings(_grid(12, 0.8, 0.4))[p.num] == 0]
    hot = [_P(f"G{i}", (x, y), (1.6, 1.6)) for i, (x, y) in enumerate(
        (x, y) for x in (-2.0, 0.0, 2.0) for y in (-2.0, 0.0, 2.0))]
    assert array_geometry(ring + hot)[2] is False


@pytest.mark.skipif(not _SOLAR.is_file(), reason="solar_charger board not in the tree")
def test_solar_charger_u3_gets_no_escape_report_or_placement_note():
    from kicad_mcp.authoring.pcb.bga_escape import report_bga_escape
    from kicad_mcp.authoring.pcb.placement_check import check_placement
    rep = report_bga_escape(_SOLAR)
    assert rep["ok"], rep
    assert [p["ref"] for p in rep["parts"]] == [] and rep["warnings"] == []
    placed = check_placement(_SOLAR, run_drc=False)
    assert "bga_escape" not in placed
    assert "bga_escape_warnings" not in placed["counts"]


def test_the_backside_decap_placer_sees_no_array_under_a_qfn():
    from kicad_mcp.authoring import pcb_writer
    from kicad_mcp.authoring.library_footprint import build_catalog_entry
    from kicad_mcp.authoring.pcb.decap_underside import area_array_pitch
    from tests.conftest import seeded_footprints

    @dataclass
    class _Part:
        ref: str
        footprint: str
        layer: str = "F.Cu"

    with seeded_footprints("WQFN-HR18__RYK_TEX"):
        pcb_writer.FOOTPRINT_CATALOG["WQFN-HR18__RYK_TEX"] = build_catalog_entry(
            "BQ25622RYKR:WQFN-HR18__RYK_TEX", _WQFN)
        assert area_array_pitch(_Part("U3", "WQFN-HR18__RYK_TEX")) is None

"""Off-sheet content detector (SR-279, boundary_score.detect_outside_sheet).

Content past the drawn page is cut off on print/PDF — information loss the
oracle previously could not see (kit shipped 330/367 symbol instances
off-page with a clean-looking lex). Opt-in via ``score_pool(sheet_rect=)`` /
``score_schematic(detect_outside_sheet=True)``; default-off keeps every
existing scoring surface byte-identical. ``diagnose()`` (the eyeball-truth
superset) opts in.
"""
from pathlib import Path

from kicad_mcp.authoring.sch.boundary_score import (
    SHEET_DIMS_MM,
    ViolationKind,
    detect_outside_sheet,
    score_pool,
    sheet_rect_from_sch,
)
from kicad_mcp.authoring.sch.obstacle_pool import (
    ObstaclePool,
    make_body_obstacle,
    make_label_obstacle,
    make_pin_text_obstacle,
    make_power_symbol_obstacle,
    make_wire_obstacle,
)

A4 = (0.0, 0.0, 297.0, 210.0)


def _bb(x: float, y: float) -> dict:
    return {0: (x - 1.0, y - 1.0, x + 1.0, y + 1.0)}


def _kinds(violations) -> list[str]:
    return sorted(v.kind.value for v in violations)


def _pool_all_inside() -> ObstaclePool:
    pool = ObstaclePool()
    pool.add(make_body_obstacle("u1", "U1", (100.0, 100.0, 120.0, 130.0)))
    pool.add(make_label_obstacle("l1", "SDA", (130.0, 100.0), 0, _bb(130.0, 100.0)))
    pool.add(make_wire_obstacle("w1", "SDA", (120.0, 100.0), (129.0, 100.0)))
    return pool


def test_all_inside_is_silent() -> None:
    assert detect_outside_sheet(_pool_all_inside(), A4) == []


def test_body_straddling_edge_is_lethal_part_outside() -> None:
    pool = ObstaclePool()
    # 20mm-wide body, 10mm of it past the right page edge.
    pool.add(make_body_obstacle("u1", "U1", (287.0, 100.0, 307.0, 110.0)))
    out = detect_outside_sheet(pool, A4)
    assert _kinds(out) == ["part_outside_sheet"]
    v = out[0]
    assert v.tier.name == "LETHAL"
    assert v.items == ("u1",)
    assert abs(v.overlap_area_mm2 - 10.0 * 10.0) < 1e-9  # ink lost off-page


def test_label_and_power_symbol_outside_are_hard() -> None:
    pool = ObstaclePool()
    pool.add(make_label_obstacle("l1", "SDA", (326.0, 205.0), 0, _bb(326.0, 205.0)))
    pool.add(make_power_symbol_obstacle(
        "g1", "GND", (300.0, 50.0), 0, _bb(300.0, 50.0), lib_id="power:GND"))
    out = detect_outside_sheet(pool, A4)
    assert _kinds(out) == ["label_outside_sheet", "label_outside_sheet"]
    assert all(v.tier.name == "HARD" for v in out)


def test_wire_crossing_edge_is_hard() -> None:
    pool = ObstaclePool()
    pool.add(make_wire_obstacle("w1", "SDA", (290.0, 100.0), (320.0, 100.0)))
    out = detect_outside_sheet(pool, A4)
    assert _kinds(out) == ["wire_outside_sheet"]


def test_pin_text_is_not_double_counted() -> None:
    # PIN_TEXT is derived from its body — one off-sheet part must be ONE
    # violation, not one per pin.
    pool = ObstaclePool()
    pool.add(make_body_obstacle("u1", "U1", (300.0, 100.0, 320.0, 130.0)))
    pool.add(make_pin_text_obstacle(
        "u1.1", "U1.1/VIN", (301.0, 102.0, 308.0, 104.0), (301.0, 103.0)))
    out = detect_outside_sheet(pool, A4)
    assert _kinds(out) == ["part_outside_sheet"]


def test_off_sheet_area_grows_until_fully_outside() -> None:
    # The area-outside measure grows as an item slides off-page and
    # saturates at the full bbox area once nothing remains on the sheet —
    # partial straddles are strictly cheaper than full ejection.
    def outside_at(x0: float) -> float:
        pool = ObstaclePool()
        pool.add(make_body_obstacle("u1", "U1", (x0, 100.0, x0 + 20.0, 110.0)))
        return detect_outside_sheet(pool, A4)[0].overlap_area_mm2

    assert outside_at(290.0) < outside_at(296.0) < outside_at(300.0)
    assert outside_at(300.0) == outside_at(320.0) == 20.0 * 10.0


def test_score_pool_opt_in_is_byte_identical_off() -> None:
    pool = ObstaclePool()
    pool.add(make_body_obstacle("u1", "U1", (300.0, 100.0, 320.0, 130.0)))
    base = score_pool(pool)
    assert base.lex_tuple() == score_pool(pool, sheet_rect=None).lex_tuple()
    on = score_pool(pool, sheet_rect=A4)
    assert on.lex_tuple()[0] == base.lex_tuple()[0] + 1


def test_sheet_rect_from_sch(tmp_path: Path) -> None:
    p = tmp_path / "a.kicad_sch"
    p.write_text('(kicad_sch (version 20250114) (paper "A4")\n)')
    assert sheet_rect_from_sch(p) == (0.0, 0.0, 297.0, 210.0)
    p.write_text('(kicad_sch (version 20250114) (paper "A3" portrait)\n)')
    assert sheet_rect_from_sch(p) == (0.0, 0.0, 297.0, 420.0)
    p.write_text('(kicad_sch (version 20250114) (paper "User" 400 300)\n)')
    assert sheet_rect_from_sch(p) is None  # unknown size ⇒ detector disables
    assert SHEET_DIMS_MM["A4"] == (297.0, 210.0)


def test_committed_corpus_goldens_fit_their_page() -> None:
    # Ratchet floor: every committed canonical emit fits its own page. If a
    # future emitter/placer change pushes corpus content off-sheet, this is
    # the tripwire (held-out boards are measurement-only and NOT gated here).
    from kicad_mcp.authoring.sch.boundary_score import score_schematic

    golden_dir = Path(__file__).parent / "goldens" / "sch_gd_emit"
    canons = sorted(golden_dir.glob("*.canon.sch"))
    assert canons, "no committed canonical emits found"
    OUTSIDE = {ViolationKind.PART_OUTSIDE_SHEET, ViolationKind.LABEL_OUTSIDE_SHEET,
               ViolationKind.WIRE_OUTSIDE_SHEET}
    offenders = {}
    for sch in canons:
        sc = score_schematic(sch, detect_outside_sheet=True)
        n = sum(1 for v in sc.all() if v.kind in OUTSIDE)
        if n:
            offenders[sch.name] = n
    assert offenders == {}, f"corpus emits with off-sheet content: {offenders}"

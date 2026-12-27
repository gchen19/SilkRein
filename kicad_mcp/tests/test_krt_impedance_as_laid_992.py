"""#992 — the impedance record reads the widths that were laid, each of them.

Since KRT 0.25.2 a ``track_width`` rule of the board outranks the width KRT solved. A
call with two nets, one ruled and one not, lays both widths on one layer; the record must
have a row for the ruled one, or its "target is not met" warning is silently lost.
"""
from __future__ import annotations

from silkrein.route.autorouter.krt_impedance import KRT_MODEL, _as_laid, record_warnings

PLAN = [{"layer": "F.Cu", "width_mm": 0.133, "krt_ohm": 50.0, "clamped": False}]


def _extra(copper: dict) -> list[tuple[float, float]]:
    return [(r["width_mm"], r["solved_mm"]) for r in _as_laid(PLAN, copper) if "solved_mm" in r]


def test_a_ruled_net_beside_one_at_the_solved_width_gets_its_row():
    assert _extra({("F.Cu", 0.133): 20.0, ("F.Cu", 0.155): 18.0}) == [(0.155, 0.133)]


def test_a_layer_all_at_the_solved_width_gets_none():
    assert _extra({("F.Cu", 0.133): 20.0, ("F.Cu", 0.134): 3.0}) == []


def test_a_neck_at_a_pad_is_no_row():
    assert _extra({("F.Cu", 0.133): 40.0, ("F.Cu", 0.1): 0.6}) == []      # short
    assert _extra({("F.Cu", 0.133): 40.0, ("F.Cu", 0.1): 2.0}) == []      # a small share


def test_with_nothing_at_the_solved_width_the_longest_laid_is_the_row():
    assert _extra({("F.Cu", 0.155): 0.4}) == [(0.155, 0.133)]
    assert _extra({("F.Cu", 0.155): 12.0, ("F.Cu", 0.2): 9.0}) == [(0.155, 0.133), (0.2, 0.133)]


def test_every_width_laid_at_length_is_a_row_longest_first():
    got = _extra({("F.Cu", 0.133): 20.0, ("F.Cu", 0.2): 9.0, ("F.Cu", 0.155): 12.0})
    assert got == [(0.155, 0.133), (0.2, 0.133)]


def test_another_layer_is_not_this_layers_width():
    assert _extra({("F.Cu", 0.133): 20.0, ("B.Cu", 0.3): 30.0}) == []


def _record(*rows: dict) -> dict:
    return {"target_ohm": 50.0, "gap_mm": None, "source": "krt", "model": KRT_MODEL,
            "tolerance_pct": 10.0, "layers": list(rows),
            "build_geometry": {"used": False, "reason": ""}}


def _row(width: float, reads: float, **more) -> dict:
    return {"layer": "F.Cu", "width_mm": width, "krt_ohm": None, "clamped": False,
            "reads_ohm": reads, "error_pct": round(100 * (reads / 50 - 1), 1),
            "routed_mm": 10.0, **more}


def test_the_warning_names_the_board_rule_as_the_source_of_a_ruled_width():
    (said,) = record_warnings(_record(_row(0.133, 50.0), _row(0.155, 43.0, solved_mm=0.133)))
    assert "0.155 mm on F.Cu reads 43 ohm" in said
    assert "track_width rule of the board" in said and "KRT solved 0.133 mm" in said
    assert said.endswith("The width is from the board's track_width rule")
    assert KRT_MODEL not in said


def test_a_width_krt_solved_that_misses_still_names_krts_model():
    (said,) = record_warnings(_record(_row(0.133, 60.0)))
    assert f"The width is from {KRT_MODEL}" in said

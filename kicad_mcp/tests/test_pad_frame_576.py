"""#576: a quad or SOT land pattern read with +Y up is a mirror image; and lands
wider than long that fit their row are left as the datasheet draws them."""
from __future__ import annotations

import math

import pytest
from silkroute.parts.extraction.pad_frame import (
    counts_clockwise,
    is_dual_row_family,
    normalize_extraction_dict,
)


def _quad(per_side=4, pitch=0.5, reach=2.0):
    """Pads 1..4N in KiCad's frame: down the left, along the bottom, up, back."""
    run = [(i - (per_side - 1) / 2) * pitch for i in range(per_side)]
    spots = ([(-reach, t) for t in run] + [(t, reach) for t in run]
             + [(reach, -t) for t in run] + [(-t, -reach) for t in run])
    return [{"number": str(i + 1), "position_mm": [x, y], "size_mm": [0.3, 0.3]}
            for i, (x, y) in enumerate(spots)]


def _flip(pads):
    return [{**p, "position_mm": [p["position_mm"][0], -p["position_mm"][1]]} for p in pads]


SOT23 = [{"number": n, "position_mm": list(xy), "size_mm": [1.4, 1.0]}
         for n, xy in (("1", (-1.1, -0.95)), ("2", (-1.1, 0.95)), ("3", (1.1, 0.0)))]


def _close(a, b):
    return all(math.dist(p["position_mm"], q["position_mm"]) < 1e-6
               for p, q in zip(a, b, strict=True))


@pytest.mark.parametrize(("family", "pads"), [
    ("QFN-16-1EP", _quad()), ("LQFP-32", _quad(8)), ("SOT-23", SOT23)])
def test_mirrored_part_is_mirrored_back(family, pads):
    good = {"package_family": family, "pads": pads}
    assert normalize_extraction_dict(good) == (good, None)
    bad = {"package_family": family, "pads": _flip(pads),
           "exposed_pad": {"size_mm": [2.0, 2.0], "position_mm": [0.0, 0.2]},
           "keepouts": [{"name": "k", "polygon_mm": [[0, 1], [1, 1], [1, 2]]}],
           "mechanical_holes": [{"position_mm": [1, 3], "drill_mm": [1.0, 2.0]}]}
    assert counts_clockwise(bad["pads"])
    fixed, note = normalize_extraction_dict(bad)
    assert _close(fixed["pads"], pads)
    assert fixed["exposed_pad"]["position_mm"] == [0.0, -0.2]
    assert fixed["keepouts"][0]["polygon_mm"][0] == [0.0, -1.0]
    assert fixed["mechanical_holes"][0] == {"position_mm": [1.0, -3.0], "drill_mm": [1.0, 2.0]}
    assert "mirror image" in note


def test_families_whose_numbering_is_not_a_ring_are_left_alone():
    """TO-252 pads 1, 2 (tab), 3 count the other way round, correctly."""
    pads = [{"number": "1", "position_mm": [-5, -2.3], "size_mm": [2, 1]},
            {"number": "2", "position_mm": [1, 0], "size_mm": [6, 5]},
            {"number": "3", "position_mm": [-5, 2.3], "size_mm": [2, 1]}]
    given = {"package_family": "TO-252-3", "pads": pads}
    assert counts_clockwise(pads)
    assert normalize_extraction_dict(given) == (given, None)


def test_holes_and_keepouts_turn_with_a_dual_row_part():
    """Rows on +/-Y, pin 1 bottom left: a quarter turn puts them on +/-X."""
    pads = [{"number": str(n), "position_mm": [x, y], "size_mm": [0.6, 1.5]}
            for n, x, y in ((1, -0.635, 2.7), (2, 0.635, 2.7), (3, 0.635, -2.7), (4, -0.635, -2.7))]
    fixed, note = normalize_extraction_dict({
        "package_family": "SOIC-4", "pads": pads,
        "keepouts": [{"name": "k", "polygon_mm": [[0, 3], [1, 3], [1, 4]]}],
        "mechanical_holes": [{"position_mm": [0, 3], "drill_mm": [1.0, 2.0],
                              "pad_size_mm": [1.5, 2.5]}]})
    assert "KiCad frame" in note
    pin1_side = fixed["pads"][0]["position_mm"][0]
    hole = fixed["mechanical_holes"][0]
    assert pin1_side == -2.7
    assert hole["position_mm"] == [-3.0, 0.0]
    assert (hole["drill_mm"], hole["pad_size_mm"]) == ([2.0, 1.0], [2.5, 1.5])
    assert fixed["keepouts"][0]["polygon_mm"][0] == [-3.0, 0.0]


def _row_pair(pitch, size):
    rows = [(-3, -pitch / 2), (-3, pitch / 2), (3, pitch / 2), (3, -pitch / 2)]
    return [{"number": str(i + 1), "position_mm": list(xy), "size_mm": list(size)}
            for i, xy in enumerate(rows)]


def test_lands_wider_than_long_stay_when_they_fit():
    given = {"package_family": "DFN-4", "pads": _row_pair(1.27, (0.5, 0.8))}
    assert normalize_extraction_dict(given) == (given, None)


def test_lands_that_would_touch_are_turned():
    fixed, note = normalize_extraction_dict(
        {"package_family": "SOIC-4", "pads": _row_pair(1.27, (0.6, 1.55))})
    assert fixed["pads"][0]["size_mm"] == [1.55, 0.6]
    assert "pad sizes turned" in note


@pytest.mark.parametrize(("family", "dual"), [
    ("LFCSP-8", True), ("X2SON-4", True), ("uMAX-8", True), ("QFN-16", False), ("SOT-23-6", False)])
def test_other_vendors_names_for_dual_row_parts(family, dual):
    assert is_dual_row_family(family) is dual

"""SR-3201: the exposed pad's size gets the same turn its pads needed.

SR-3184 moved a dual-row package's exposed pad with its pads but left its size
as the model gave it, so a DFN-8 returned with its rows on +/-Y kept a thermal
pad long along X, and the generator would have built it turned.
"""
from __future__ import annotations

import pytest

from kicad_mcp.extraction.pad_frame import normalize_extraction_dict


def _dfn8(pad: tuple[float, float] = (0.8, 0.3)) -> list[dict]:
    """KiCad-frame DFN-8: rows on +/-X, pin 1 top left, 0.5 mm pitch."""
    ys = (-0.75, -0.25, 0.25, 0.75)
    left = [{"number": str(i + 1), "position_mm": [-1.45, y], "size_mm": list(pad)}
            for i, y in enumerate(ys)]
    right = [{"number": str(i + 5), "position_mm": [1.45, y], "size_mm": list(pad)}
             for i, y in enumerate(reversed(ys))]
    return left + right


def _rows_on_y(pads: list[dict]) -> list[dict]:
    """The same package rotated 90 degrees, sizes in that frame too."""
    return [{**p, "position_mm": [p["position_mm"][1], -p["position_mm"][0]],
             "size_mm": p["size_mm"][::-1]} for p in pads]


def _norm(pads, ep, family="DFN-8"):
    return normalize_extraction_dict({"package_family": family, "pads": pads,
                                      "exposed_pad": ep})


def test_rows_on_y_turns_the_exposed_pad_long_along_y():
    fixed, note = _norm(_rows_on_y(_dfn8()),
                        {"position_mm": [0.0, 0.0], "size_mm": [1.75, 1.05]})
    assert fixed["exposed_pad"]["size_mm"] == [1.05, 1.75]
    assert note is not None
    assert "exposed pad size turned" in note
    assert "SR-3201" not in note
    for got, want in zip(fixed["pads"], _dfn8(), strict=True):
        assert got["position_mm"] == pytest.approx(want["position_mm"])
        assert got["size_mm"] == want["size_mm"]


def test_exposed_pad_position_and_size_both_follow():
    fixed, _ = _norm(_rows_on_y(_dfn8()),
                     {"position_mm": [0.1, 0.0], "size_mm": [1.75, 1.05]})
    # (x, y) -> (y, -x) on the way in; back out puts it at (0, 0.1)
    assert fixed["exposed_pad"]["position_mm"] == pytest.approx([0.0, 0.1])
    assert fixed["exposed_pad"]["size_mm"] == [1.05, 1.75]


def test_square_exposed_pad_is_untouched():
    ep = {"position_mm": [0.0, 0.0], "size_mm": [1.2, 1.2]}
    fixed, note = _norm(_rows_on_y(_dfn8()), ep)
    assert fixed["exposed_pad"]["size_mm"] == [1.2, 1.2]
    assert "exposed pad" not in note


def test_kicad_frame_dfn_with_correct_exposed_pad_is_unchanged():
    extraction = {"package_family": "DFN-8", "pads": _dfn8(),
                  "exposed_pad": {"position_mm": [0.0, 0.0], "size_mm": [1.05, 1.75]}}
    fixed, note = normalize_extraction_dict(extraction)
    assert note is None
    assert fixed is extraction


def test_kicad_frame_dfn_with_a_wide_exposed_pad_is_unchanged():
    # DFN-8 3x2 mm: the body is wider than long and so is its EP (KiCad's own
    # DFN-8-1EP_3x2mm_P0.5mm_EP1.7x1.4mm). "Long along Y" would turn it wrong.
    extraction = {"package_family": "DFN-8", "pads": _dfn8(),
                  "exposed_pad": {"position_mm": [0.0, 0.0], "size_mm": [1.7, 1.4]}}
    fixed, note = normalize_extraction_dict(extraction)
    assert note is None
    assert fixed is extraction


def test_wide_exposed_pad_rotated_comes_back_wide():
    fixed, _ = _norm(_rows_on_y(_dfn8()),
                     {"position_mm": [0.0, 0.0], "size_mm": [1.4, 1.7]})
    assert fixed["exposed_pad"]["size_mm"] == [1.7, 1.4]


def test_sizes_already_in_kicad_frame_keep_the_exposed_pad_size():
    # LM358-style: positions rotated, sizes already KiCad (pads long along X).
    broken = [{**p, "position_mm": [p["position_mm"][1], -p["position_mm"][0]]}
              for p in _dfn8()]
    fixed, note = _norm(broken, {"position_mm": [0.0, 0.0], "size_mm": [1.05, 1.75]})
    assert note is not None
    assert fixed["exposed_pad"]["size_mm"] == [1.05, 1.75]


def test_pads_turned_in_place_turn_the_exposed_pad_too():
    # Right positions, every size transposed: the EP was transposed with them.
    broken = [{**p, "size_mm": p["size_mm"][::-1]} for p in _dfn8()]
    fixed, note = _norm(broken, {"position_mm": [0.0, 0.0], "size_mm": [1.75, 1.05]})
    assert fixed["pads"][0]["size_mm"] == [0.8, 0.3]
    assert fixed["exposed_pad"]["size_mm"] == [1.05, 1.75]
    assert "exposed pad size turned" in note


def test_round_pads_fall_back_to_the_transform():
    round_pads = _dfn8(pad=(0.4, 0.4))
    fixed, _ = _norm(_rows_on_y(round_pads),
                     {"position_mm": [0.0, 0.0], "size_mm": [1.75, 1.05]}, family="SOIC-8")
    assert fixed["exposed_pad"]["size_mm"] == [1.05, 1.75]
    mirrored = [{**p, "position_mm": [-p["position_mm"][0], p["position_mm"][1]]}
                for p in round_pads]
    fixed, _ = _norm(mirrored, {"position_mm": [0.0, 0.0], "size_mm": [1.05, 1.75]},
                     family="SOIC-8")
    assert fixed["exposed_pad"]["size_mm"] == [1.05, 1.75]


def test_qfn_is_untouched():
    extraction = {"package_family": "QFN-8", "pads": _rows_on_y(_dfn8()),
                  "exposed_pad": {"position_mm": [0.0, 0.0], "size_mm": [1.75, 1.05]}}
    fixed, note = normalize_extraction_dict(extraction)
    assert note is None
    assert fixed is extraction

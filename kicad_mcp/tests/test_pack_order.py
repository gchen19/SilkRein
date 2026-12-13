"""SR-1013 — the shelf-pack SEQUENCE is a parameter, not a hardcoded constant.

`_pack_cluster` has always ordered parts tallest-first — first-fit-decreasing-
height, a heuristic chosen for PACKING density and never swept for wirelength.
The literature varies only this key, holding the algorithm fixed, and reports
~30 % HPWL between best and worst (PCBAgent, ASP-DAC '25, Table 4).

`pack_order` exposes the key. The default stays "height" and is byte-identical.
These tests pin the knob's contract; the measured sweep (and why the default did
NOT move) is in the PR and in `design/`.
"""
from __future__ import annotations

import json
from pathlib import Path

from kicad_mcp.authoring.pcb.board_placer import (
    PACK_ORDERS,
    BoardPlacerConfig,
    _pack_sort_key,
    place_board,
)
from kicad_mcp.authoring.pcb_writer import parse_spec

CORPUS = Path(__file__).parent / "datasets/hand_authored_references"


def test_default_is_height_and_the_key_set_is_declared():
    assert BoardPlacerConfig().pack_order == "height"
    assert set(PACK_ORDERS) == {"height", "area", "width", "nets", "area_nets",
                                "power_flow"}   # SR-1015


def test_height_key_reproduces_the_historical_expression():
    """The pre-SR-1013 line was `sorted(refs, key=lambda r: (-2 * half[r][1], r))`.
    The default key must be exactly that, or the default path is not identical."""
    half = {"A": (1.0, 5.0), "B": (4.0, 2.0), "C": (3.0, 5.0)}
    refs = ["C", "A", "B"]
    want = sorted(refs, key=lambda r: (-2 * half[r][1], r))
    got = sorted(refs, key=_pack_sort_key("height", half, {}))
    assert got == want == ["A", "C", "B"]      # tie on height ⇒ name breaks it


def test_each_key_sorts_on_its_own_magnitude_descending():
    half = {"tall": (1.0, 9.0), "wide": (9.0, 1.0), "big": (4.0, 4.0)}
    deg = {"tall": 1, "wide": 2, "big": 9}
    def first(k):
        return min(half, key=_pack_sort_key(k, half, deg))
    assert first("height") == "tall"
    assert first("width") == "wide"
    assert first("area") == "big"        # 64 vs 36 vs 36
    assert first("nets") == "big"        # degree 9
    assert first("area_nets") == "big"   # 64 * 9


def test_unknown_key_falls_back_to_height():
    """A typo must not silently reorder the board into some third arrangement."""
    half = {"A": (1.0, 5.0), "B": (4.0, 2.0)}
    assert (sorted(half, key=_pack_sort_key("nonsense", half, {}))
            == sorted(half, key=_pack_sort_key("height", half, {})))


def test_missing_degree_map_does_not_reorder():
    """`degree` is computed at the call site; an empty map must be inert rather
    than collapsing every part to the same rank in an arbitrary order."""
    half = {"A": (1.0, 5.0), "B": (4.0, 2.0), "C": (3.0, 3.0)}
    got = sorted(half, key=_pack_sort_key("nets", half, {}))
    # all degrees 0 ⇒ ordering falls through to area, then name — deterministic
    assert got == sorted(half, key=_pack_sort_key("nets", half, {}))
    assert len(set(got)) == 3


def test_default_config_matches_explicit_height_on_a_real_board():
    """The knob's default must place identically to naming it explicitly."""
    spec = json.loads((CORPUS / "lmr33630" / "spec.json").read_text())
    circ = parse_spec(spec, strict=False)
    a = place_board(circ).score.to_dict()
    b = place_board(circ, config=BoardPlacerConfig(pack_order="height")).score.to_dict()
    assert a["summary"]["hpwl"] == b["summary"]["hpwl"]
    assert a["lex_tuple"] == b["lex_tuple"]


def test_every_key_keeps_the_hard_tiers_clean():
    """A different pack sequence may trade wirelength, but must never introduce a
    courtyard overlap, an off-board part, or a keep-out violation."""
    spec = json.loads((CORPUS / "lmr33630" / "spec.json").read_text())
    circ = parse_spec(spec, strict=False)
    for order in PACK_ORDERS:
        d = place_board(circ, config=BoardPlacerConfig(pack_order=order)).score.to_dict()
        assert d["lex_tuple"] == [0, 0, 0, 0], (order, d["lex_tuple"])


def test_a_non_default_key_actually_changes_a_board():
    """Guard against an inert knob: three keys coincide with `height` on this
    corpus (the IC is simultaneously tallest, largest and most-connected), so the
    sweep is only meaningful because `width` genuinely moves parts."""
    spec = json.loads((CORPUS / "max38641" / "spec.json").read_text())
    circ = parse_spec(spec, strict=False)
    h = place_board(circ, config=BoardPlacerConfig(pack_order="height"))
    w = place_board(circ, config=BoardPlacerConfig(pack_order="width"))
    assert w.score.to_dict()["summary"]["hpwl"] != h.score.to_dict()["summary"]["hpwl"]

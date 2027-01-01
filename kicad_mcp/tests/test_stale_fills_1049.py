"""#1049 — a fill is stale wherever another net's copper lies in it, not only at a track's end.

``detect_stale_fills`` looked at the two ends of a track, so a track that crosses a pour with
both ends outside it left the fill reading as fresh. Every case here starts from a fill
KiCad made, and a refill after the edit has to change it.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from silkrein.analysis.analysis.pdn import detect_stale_fills, stale_fill_text
from silkrein.core import file_queries, net_copper
from silkrein.core.analysis.pdn_parse import _parse_pcb
from silkrein.core.cli import KiCadCli

from tests.test_copper_pieces_989 import COMMITTED
from tests.util import copper_cases_989 as cases
from tests.util.copper_cases_989 import OTHER, THT, UNUSED, arc, pad, part, track, via, zone

needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")

SQUARE = (0, 0, 10, 10)
OWN = part(pad(1, 1)) + part(pad(9, 9))
POUR = OWN + zone(SQUARE, outline=SQUARE)


def _other(item: str) -> str:
    return item.replace(cases.NET, OTHER)


#: An edit after the fill -> the kinds of sign it leaves.
STALE = {
    "a track across, both ends outside": (track(-2, 5, 12, 5, net=OTHER), ["track"]),
    "an arc across, its chord outside": (_other(arc((3, -1), (5, 3), (7, -1))), ["track"]),
    "a track whose edge alone is in": (track(-2, -0.05, 12, -0.05, net=OTHER), ["track"]),
    "a track that ends inside": (track(-2, 5, 5, 5, net=OTHER), ["track"]),
    "a pad with its middle outside": (part(pad(-0.4, 5, net=OTHER)), ["pad"]),
    "a via": (via(5, 5, net=OTHER), ["via"]),
}


def _board(tmp_path: Path, name: str, items: str) -> Path:
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(cases, "CASES", {"pour": (items, None)})
        return cases.write(tmp_path / f"{name}.kicad_pcb")


def _signs(pcb: Path) -> tuple[list[dict], bool]:
    """``(detect_stale_fills' rows, whether net_copper calls the fill stale)``."""
    said = net_copper.copper_pieces(file_queries._BoardFile(pcb), "pour")["not_decided"] or ""
    return detect_stale_fills(_parse_pcb(pcb)), "stale" in said


def _fills(pcb: Path) -> list:
    return [z.fills for z in _parse_pcb(pcb)["zones"]]


@pytest.mark.parametrize("name", STALE)
def test_copper_of_another_net_in_the_fill_is_seen(tmp_path, name):
    more, kinds = STALE[name]
    rows, other_reader = _signs(_board(tmp_path, "b", POUR + more))
    assert [r["kind"] for r in rows] == kinds and other_reader
    (row,) = rows
    x, y = row["at"][0] - 20, row["at"][1] - 20                  # where the cases are laid out
    assert -0.5 <= x <= 10 and -0.1 <= y <= 10
    assert row["net_id"] == 1 and row["zone_net_id"] == 2
    assert stale_fill_text(row).startswith(f"{kinds[0]} of net 1 at (")


def test_a_fill_that_leaves_its_outline_is_seen(tmp_path):
    pcb = _board(tmp_path, "b", OWN + zone(SQUARE, outline=(0, 0, 10, 6)))
    rows, other_reader = _signs(pcb)
    assert [(r["kind"], r["net_id"], r["zone_net_id"]) for r in rows] == [("outline", 2, 2)]
    assert other_reader and "reaches out of its zone's outline" in stale_fill_text(rows[0])


@pytest.mark.parametrize("more", [
    track(-2, 5, 12, 5),                                         # the pour's own net
    track(-2, 5, 12, 5, layer="B.Cu", net=OTHER),                # another layer
    track(-2, -0.105, 12, -0.105, net=OTHER),                    # beside it
], ids=["own net", "other layer", "beside"])
def test_what_is_no_sign(tmp_path, more):
    assert _signs(_board(tmp_path, "b", POUR + more)) == ([], False)


def test_the_report_is_capped(tmp_path):
    tracks = "".join(track(-2, y, 12, y, net=OTHER) for y in range(1, 10))
    pcb = _parse_pcb(_board(tmp_path, "b", POUR + tracks))
    assert (len(detect_stale_fills(pcb)), len(detect_stale_fills(pcb, max_report=3))) == (8, 3)


# --- held against KiCad's own filler ------------------------------------------------------


@needs_kicad
def test_an_edit_that_is_called_stale_changes_kicads_fill(tmp_path):
    for i, (name, (more, _kinds)) in enumerate(STALE.items()):
        pcb = _board(tmp_path, f"b{i}", POUR + more)
        stored = _fills(pcb)
        KiCadCli().refill_zones(pcb)
        assert _fills(pcb) != stored, name
        assert _signs(pcb) == ([], False), name


@needs_kicad
def test_a_fresh_fill_has_no_sign_round_every_shape_of_pad(tmp_path):
    """The fill follows the pad's true shape, and where a land is taken off, its hole: a
    check by the pad's rectangle, or by the land, would call these stale."""
    others = [
        part(pad(3, 3, 2, 2, "circle", net=OTHER)),
        part(pad(7, 3, 2.4, 1, "oval", angle=30, net=OTHER)),
        part(pad(3, 7, 2, 2, "roundrect", more="(roundrect_rratio 0) (chamfer_ratio 0.4) "
                 "(chamfer top_left bottom_right)", net=OTHER)),
        part(pad(7, 7, 1.5, 1.5, "trapezoid", more="(rect_delta 0 0.8)", net=OTHER)),
        part(pad(5, 5, 0.3, 0.3, "custom", more=cases.FINGER, net=OTHER)),
    ]
    inner = zone(SQUARE, layer="In1.Cu", outline=SQUARE) + part(pad(1, 1, **THT))
    boards = [OWN + zone(SQUARE, outline=SQUARE) + "".join(others),
              inner + via(5, 5, 1.6, more=UNUSED, net=OTHER)
              + part(pad(7, 7, 2, 2, more=UNUSED, **THT, net=OTHER))]
    for i, items in enumerate(boards):
        pcb = _board(tmp_path, f"f{i}", items)
        KiCadCli().refill_zones(pcb)
        assert any(_fills(pcb)) and _signs(pcb) == ([], False)


@pytest.mark.parametrize("pcb", COMMITTED, ids=lambda b: b.stem)
def test_no_fresh_committed_board_reads_stale(pcb):
    assert detect_stale_fills(_parse_pcb(pcb)) == []

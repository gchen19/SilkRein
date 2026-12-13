"""SR-2693 — a built board's Fab layer chamfers the pin-1 corner of an ``"A1"``
part (BGA ball A1, USB-C contact A1), not only of a pad-``"1"`` part.

SR-2658 moved the KLC F5.2 rules into ``footprints.klc_marks`` and the
generators treat ``"1"`` or ``"A1"`` as pin 1 (``PIN1_NUMBERS``), but the
board emitter (``fab_layer._pad1_corner``, SR-2608) passed ``numbers=("1",)``
to stay byte-identical, so a registered BGA with no Fab art of its own was
drawn as a plain box. Now both writers share the rule.

What does NOT move: a part with a pad ``"1"`` (pad ``"1"`` still wins over an
``"A1"`` on the same part), and a part that brings its own Fab art (library
pass-through, an ingested ``.kicad_mod`` — verbatim, never re-drawn).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp import fab_drawings as fd
from kicad_mcp import sexpr
from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring.pcb import fab_layer
from kicad_mcp.authoring.pcb.board_emit import build_pcb
from kicad_mcp.footprints import klc_marks as K
from tests.conftest import seeded_footprints

_BGA = "t2693:bga9"
_ROWS = "ABC"


def _bga_entry() -> dict:
    # 3x3 balls at 1.0 mm, A1 at the upper left (-1, -1), like KiCad's Package_BGA.
    pads = [(f"{r}{c + 1}", ((c - 1) * 1.0, (i - 1) * 1.0), (0.5, 0.5))
            for i, r in enumerate(_ROWS) for c in range(3)]
    return {"pads": pads, "attr": "smd", "namespace": "t2693"}


@pytest.fixture(scope="module", autouse=True)
def _registered():
    with seeded_footprints(_BGA):
        pcb_writer.register_footprint(_BGA, _bga_entry())
        yield


def _spec(rot: float = 0.0) -> dict:
    parts = [{"ref": "U1", "value": "x", "footprint": _BGA, "pcb_at_mm": [10, 10],
              "rotation_deg": rot, "layer": "F.Cu"},
             {"ref": "U2", "value": "x", "footprint": "SOIC-8", "pcb_at_mm": [20, 10],
              "rotation_deg": 0, "layer": "F.Cu"}]
    nets = [{"name": f"U1_{p[0]}", "nodes": [["U1", p[0]]]} for p in _bga_entry()["pads"]]
    nets += [{"name": f"U2_{n}", "nodes": [["U2", str(n)]]} for n in range(1, 9)]
    return {"board": {"layers": 2, "size_mm": [30, 20]}, "parts": parts, "nets": nets}


def _fab_poly_pts(pcb: Path, ref: str) -> list[tuple[float, float]] | None:
    for fp in sexpr.loads(pcb.read_text()):
        if not (isinstance(fp, list) and sexpr.tag_of(fp) == "footprint"):
            continue
        r = next(c[2] for c in fp if isinstance(c, list)
                 and sexpr.tag_of(c) == "property" and c[1] == "Reference")
        if str(r) != ref:
            continue
        for c in fp:
            if (isinstance(c, list) and sexpr.tag_of(c) == "fp_poly"
                    and str(sexpr.value_of(c, "layer")).endswith(".Fab")):
                return [(float(p[1]), float(p[2])) for p in sexpr.first(c, "pts")[1:]]
        return None
    pytest.fail(f"{ref} not on the board")


@pytest.fixture(scope="module")
def board(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("b2693") / "a1.kicad_pcb"
    build_pcb(_spec(), path, place_board=False)
    return path


def test_a1_part_is_chamfered_at_the_a1_corner(board):
    pts = _fab_poly_pts(board, "U1")
    assert pts is not None, "an A1 part must get a chamfered Fab outline, not a box"
    xs, ys = zip(*pts, strict=True)
    body = (min(xs), min(ys), max(xs), max(ys))   # three corners survive the chamfer
    corner = K.pad1_corner((-1.0, -1.0), body)            # A1 is upper left
    assert corner == (body[0], body[1])
    assert corner not in pts
    want = K.chamfered_outline(body, corner)
    assert pts[0] == pytest.approx(want[0]) and pts[-1] == pytest.approx(want[-1])


def test_pad_1_parts_do_not_move(board):
    """SOIC-8's chamfer is the SR-2608 one, exactly."""
    pts = _fab_poly_pts(board, "U2")
    assert pts[0] == pytest.approx((-1.95 + 0.975, -2.45))
    assert pts[-1] == pytest.approx((-1.95, -2.45 + 0.975))


def test_pad_1_wins_over_a1():
    cat = {"pads": [("A1", (1.0, 1.0), (0.5, 0.5)), ("1", (-1.0, -1.0), (0.5, 0.5)),
                    ("2", (1.0, -1.0), (0.5, 0.5))]}
    assert fab_layer._pad1_corner(cat, (-2, -2, 2, 2)) == (-2, -2)
    cat = {"pads": [("A1", (1.0, 1.0), (0.5, 0.5)), ("B1", (-1.0, -1.0), (0.5, 0.5))]}
    assert fab_layer._pad1_corner(cat, (-2, -2, 2, 2)) == (2, 2)
    assert fab_layer._pad1_corner({"pads": [("X", (0, 0), (1, 1))]}, (-1, -1, 1, 1)) is None


def test_assembly_drawing_carries_the_a1_chamfer(board):
    """The SR-2589 assembly drawing reads the board's Fab art: U1's art is the
    chamfered polygon, and the drawing still adds no reference."""
    infos = {f["ref"]: f for f in fd.read_footprints(board.read_text())}
    assert infos["U1"]["fab_art"] and infos["U1"]["ref_on_fab"]
    _annotated, info = fd.annotate_for_assembly(board.read_text(), "F", "fab", ())
    assert info["refs_added"] == []

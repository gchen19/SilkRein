"""SR-2886 item 5: the chip-antenna rig reads a stackup-less board through the
one stackup accessor (SR-2554), not its own 1.6 mm / εr 4.4.

Before, a board with no ``(stackup)`` was a 1.6 mm εr 4.4 board to the chip
rig and a 1.53 mm εr 4.5 board to the openEMS export (which SR-2554 moved onto
:func:`resolve_board_stackup`), so the static plan and the solve modelled two
different substrates.
"""
from __future__ import annotations

import pytest

from kicad_mcp.analysis.board_stackup import (
    STACKUP_SOURCE_ASSUMED,
    STACKUP_SOURCE_BOARD,
    resolve_board_stackup,
)
from kicad_mcp.openems.chip_antenna_static import (
    board_geometry_from_pcb,
    emit_chip_antenna_board,
)

MPN = "2450AT18A0100001E"


def _strip_stackup(path) -> None:
    """Remove the ``(stackup …)`` block, balanced parens, in place."""
    text = path.read_text()
    start = text.index("(stackup")
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                break
    path.write_text(text[:start] + text[i + 1:])


def _accessor_substrate(path) -> tuple[float, float]:
    rs = resolve_board_stackup(path)
    diel = [ly for ly in rs.layers if ly.kind == "dielectric"]
    h = sum(ly.thickness_mm for ly in diel)
    eps = sum(ly.thickness_mm * ly.eps_r for ly in diel) / h
    return h, eps


def test_a_stackup_less_board_gets_the_accessors_assumed_stack(tmp_path):
    b = emit_chip_antenna_board(MPN, tmp_path / "bare.kicad_pcb", board_mm=(50.0, 30.0))
    path = tmp_path / "bare.kicad_pcb"
    _strip_stackup(path)
    assert resolve_board_stackup(path).source == STACKUP_SOURCE_ASSUMED

    g = board_geometry_from_pcb(b["path"], "AE1", MPN)
    h, eps = _accessor_substrate(path)
    assert g["stackup_source"] == STACKUP_SOURCE_ASSUMED
    assert g["h_mm"] == pytest.approx(h)
    assert g["eps_r"] == pytest.approx(eps)
    # The emitter's default 2-layer stack: not the rig's old 1.6 mm / 4.4.
    assert (g["h_mm"], g["eps_r"]) != (1.6, 4.4)
    # The assumption is named, and the loss tangent is not taken from it (SR-1182).
    assert any("assumed the emitter's default stack" in a for a in g["assumptions"])
    assert g["loss_tangent"] is None


def test_a_declared_stackup_is_kept_and_says_so(tmp_path):
    b = emit_chip_antenna_board(MPN, tmp_path / "chip.kicad_pcb", board_mm=(50.0, 30.0))
    g = board_geometry_from_pcb(b["path"], "AE1", MPN)
    assert g["stackup_source"] == STACKUP_SOURCE_BOARD
    assert g["h_mm"] == 1.0 and g["eps_r"] == 4.4
    assert not any("default stack" in a for a in g["assumptions"])

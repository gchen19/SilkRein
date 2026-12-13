"""Regenerate ``kicad_flipped.kicad_pcb`` — KiCad's own flip of ``front.kicad_pcb``.

Run with the interpreter that ships with KiCad (it has ``pcbnew``), after
``test_backside_footprint_flip_3506.py::write_front_board`` has rewritten
``front.kicad_pcb``::

    <kicad>/bin/python3 make_reference.py

Every footprint on the front board is flipped the way the PCB editor's Flip
command does by default (left-right, about its own position), then the board
is saved. Nothing of ours is in that step: the result is the oracle the test
compares a back-side emission with.
"""
from pathlib import Path

import pcbnew

HERE = Path(__file__).resolve().parent
board = pcbnew.LoadBoard(str(HERE / "front.kicad_pcb"))
for fp in board.GetFootprints():
    fp.Flip(fp.GetPosition(), pcbnew.FLIP_DIRECTION_LEFT_RIGHT)
pcbnew.SaveBoard(str(HERE / "kicad_flipped.kicad_pcb"), board)
for extra in ("kicad_flipped.kicad_pro", "kicad_flipped.kicad_prl"):
    (HERE / extra).unlink(missing_ok=True)      # the save's by-products
print("pcbnew", pcbnew.Version(), "flipped", len(board.GetFootprints()), "footprints")

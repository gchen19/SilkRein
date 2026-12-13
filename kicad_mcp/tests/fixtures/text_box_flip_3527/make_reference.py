"""Regenerate ``kicad_placed.kicad_pcb`` — the fixture footprints as pcbnew itself places them.

Run with the interpreter that ships with KiCad (it has ``pcbnew``)::

    <kicad>/bin/python3 make_reference.py

Two steps, neither with anything of ours in it:

1. ``lib/Box3527.pretty/Boxes<angle>.kicad_mod`` are made from the hand-written
   ``Boxes.kicad_mod`` (two text boxes, no angle) by turning each text box about
   its own position with pcbnew's ``Rotate`` and saving with ``FootprintSave`` —
   so a library box with an angle of its own is spelled the way KiCad spells it
   (``start`` / ``end`` at 90° and 180°, four ``pts`` at 30° and 200°).
2. Each row of ``poses.json`` — ``[ref, "Lib:Name", x_mm, y_mm, rotation_deg, side]``,
   ``rotation_deg`` being the angle the BOARD FILE stores for the part — is loaded
   from ``lib/``, moved and turned with ``SetPosition`` / ``SetOrientationDegrees``;
   a ``back`` row is placed on the front at ``180 - rotation`` and flipped the way
   the PCB editor's Flip command does by default (left-right, about its own
   position), which stores it at ``rotation``. The saved board is the oracle the
   test compares an emission of the same poses with.

No pose puts a text box at a multiple of 90° on the BOARD while its footprint is
not (box angle + footprint rotation, e.g. ``Boxes30`` on the back at 30°): KiCad
10.0.0 saves such a box as ``start`` / ``end`` of two opposite corners of a
rectangle that is not axis-aligned in the footprint's frame, and reads it back as
a different box (measured: load + save of its own file moves the corners).
"""
import json
from pathlib import Path

import pcbnew

HERE = Path(__file__).resolve().parent
LIB = str(HERE / "lib" / "Box3527.pretty")
ANGLES = (30, 90, 180, 200)

for angle in ANGLES:
    fp = pcbnew.FootprintLoad(LIB, "Boxes")
    for item in fp.GraphicalItems():
        if item.GetClass() == "PCB_TEXTBOX":
            item.Rotate(item.GetPosition(), pcbnew.EDA_ANGLE(angle, pcbnew.DEGREES_T))
    fp.SetFPID(pcbnew.LIB_ID("Box3527", f"Boxes{angle}"))
    pcbnew.FootprintSave(LIB, fp)

board = pcbnew.BOARD()
for ref, fp_id, x, y, rot, side in json.loads((HERE / "poses.json").read_text()):
    lib, name = fp_id.split(":")
    fp = pcbnew.FootprintLoad(str(HERE / "lib" / f"{lib}.pretty"), name)
    board.Add(fp)
    fp.SetReference(ref)
    fp.SetPosition(pcbnew.VECTOR2I(pcbnew.FromMM(float(x)), pcbnew.FromMM(float(y))))
    fp.SetOrientationDegrees((180.0 - rot) % 360.0 if side == "back" else float(rot))
    if side == "back":
        fp.Flip(fp.GetPosition(), pcbnew.FLIP_DIRECTION_LEFT_RIGHT)
    stored = fp.GetOrientationDegrees() % 360.0
    assert abs((stored - rot + 180.0) % 360.0 - 180.0) < 1e-6, (ref, rot, stored)
    assert fp.IsFlipped() == (side == "back"), ref
pcbnew.SaveBoard(str(HERE / "kicad_placed.kicad_pcb"), board)
for extra in ("kicad_placed.kicad_pro", "kicad_placed.kicad_prl"):
    (HERE / extra).unlink(missing_ok=True)      # the save's by-products
print("pcbnew", pcbnew.Version(), "placed", len(board.GetFootprints()), "footprints")

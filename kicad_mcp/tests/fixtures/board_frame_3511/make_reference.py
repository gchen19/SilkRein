"""Regenerate ``kicad_placed.kicad_pcb`` — KiCad's own placement of the fixture footprint.

Run with the interpreter that ships with KiCad (it has ``pcbnew``)::

    <kicad>/bin/python3 make_reference.py

Each row of ``poses.json`` is ``[ref, "Lib:Name", x_mm, y_mm, rotation_deg, side]``,
with ``rotation_deg`` the angle the BOARD FILE stores for the part. The footprint is
loaded from ``lib/`` by pcbnew, moved and turned with ``SetPosition`` /
``SetOrientationDegrees``; a ``back`` row is placed on the front at ``180 - rotation``
and flipped the way the PCB editor's Flip command does by default (left-right, about
its own position), which stores it at ``rotation``. Nothing of ours is in that: the
saved board is the oracle the test compares an emission of the same poses with.
"""
import json
from pathlib import Path

import pcbnew

HERE = Path(__file__).resolve().parent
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

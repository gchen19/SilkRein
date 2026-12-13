"""Regenerate ``kicad_placed.kicad_pcb`` — the fixture footprints as pcbnew itself places them.

Run with the interpreter that ships with KiCad (it has ``pcbnew``)::

    <kicad>/bin/python3 make_reference.py

Nothing of ours is in it. Each row of ``poses.json`` —
``[ref, "Lib:Name", x_mm, y_mm, rotation_deg, side]``, ``rotation_deg`` being
the angle the BOARD FILE stores for the part — is loaded from ``lib/``, moved
and turned with ``SetPosition`` / ``SetOrientationDegrees``; a ``back`` row is
placed on the front at ``180 - rotation`` and flipped the way the PCB editor's
Flip command does by default (left-right, about its own position), which
stores it at ``rotation``. The Value stays the library's (the footprint's
name). The saved board is the oracle the test compares an emission of the same
poses with (``tests/test_library_text_angle_3556.py``).

The two hand-written footprints in ``lib/Text3556.pretty`` carry the kinds of
text the stock libraries have: a Reference and a Value, a hidden field and a
shown one with an angle of its own, ``${REFERENCE}`` on Fab at 90, user texts
at 180 / 30 / 200, justified ones, ``(unlocked yes)`` ones (KiCad does not
keep those upright), one on a back layer with ``justify mirror``, a drawing-
and a comment-layer note, and (``Turned``) a hidden Reference at 180 with an
unlocked Value at 270.

No hidden ``fp_text``: pcbnew 10 loads one as a field (``Field5``), and no
stock footprint has one.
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

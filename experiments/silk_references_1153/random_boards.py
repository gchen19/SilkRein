"""Boards of random KiCad footprints at random angles, on both sides, placed and saved by KiCad (#1153).

    <KiCad's python> random_boards.py OUT FOOTPRINTS    # FOOTPRINTS: KiCad's folder of .pretty folders

Then ``measure.py OUT2 --boards OUT``. The same seed gives the same boards for one KiCad version.
"""

import random
import sys
from pathlib import Path

import pcbnew

SMALL = (
    "Resistor_SMD Capacitor_SMD LED_SMD Diode_SMD Package_TO_SOT_SMD Package_SO Inductor_SMD "
    "Crystal Fiducial Jumper TestPoint"
).split()
WIDE = 90
mm = pcbnew.FromMM


def any_part(b, rng, libs, small, number):
    """On the board: a footprint no larger than 40 mm, turned and perhaps on the back."""
    while True:
        lib = rng.choice(small if rng.random() < 0.7 else libs)
        names = sorted(p.stem for p in lib.glob("*.kicad_mod"))
        fp = pcbnew.FootprintLoad(str(lib), rng.choice(names)) if names else None
        if fp is None:
            continue
        b.Add(fp)  # KiCad flips it only there
        fp.SetReference(f"{rng.choice('R C U J D TP FB SW LED'.split())}{number}")
        if rng.random() < 0.3:
            fp.Flip(pcbnew.VECTOR2I(0, 0), pcbnew.FLIP_DIRECTION_LEFT_RIGHT)
        fp.SetOrientationDegrees(rng.choice([0, 90, 180, 270, 0, 90, 45, 30, rng.uniform(0, 360)]))
        box = fp.GetBoundingBox(False)
        if max(box.GetWidth(), box.GetHeight()) <= mm(40):
            return fp, box
        b.Delete(fp)


def board(rng, libs, small):
    b = pcbnew.BOARD()
    x = y = row = 0.0
    for number in range(1, 35):
        fp, box = any_part(b, rng, libs, small, number)
        w, h = pcbnew.ToMM(box.GetWidth()), pcbnew.ToMM(box.GetHeight())
        gap = rng.uniform(0.2, 2.2)
        if x + w > WIDE:
            x, y, row = 0.0, y + row + gap, 0.0
        fp.Move(pcbnew.VECTOR2I(mm(20 + x) - box.GetLeft(), mm(20 + y) - box.GetTop()))
        x, row = x + w + gap, max(row, h)
    edge = pcbnew.PCB_SHAPE(b)
    edge.SetShape(pcbnew.SHAPE_T_RECT)
    edge.SetStart(pcbnew.VECTOR2I(mm(19), mm(19)))
    edge.SetEnd(pcbnew.VECTOR2I(mm(22 + WIDE), mm(22 + y + row)))
    edge.SetLayer(pcbnew.Edge_Cuts)
    edge.SetWidth(mm(0.05))
    b.Add(edge)
    return b


def main():
    out, libs = Path(sys.argv[1]), sorted(Path(sys.argv[2]).glob("*.pretty"))
    out.mkdir(parents=True, exist_ok=True)
    small = [p for p in libs if any(s in p.name for s in SMALL)]
    rng = random.Random(1)
    for n in range(24):
        pcbnew.SaveBoard(str(out / f"r{n:02}.kicad_pcb"), board(rng, libs, small))


main()

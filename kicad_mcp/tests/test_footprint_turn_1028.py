"""A part the placement portfolio turns or swaps has the pads KiCad would give it (#1028).

A ``.kicad_pcb`` stores the angle of a pad, and of a footprint's text, absolute. The old
writer changed the footprint's own ``(at …)`` alone: the pads went round to their new
places and kept their old outlines. So these tests compare the copper, not the positions.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from silkrein.core import sexpr
from silkrein.core.pad_rect import iter_file_pad_rects
from silkrein.layout.authoring.pcb import placement_portfolio as pp
from silkrein.layout.authoring.pcb.footprint_geom import _rotate2
from silkrein.layout.authoring.pcb.route_feedback import _set_footprint_at

from tests._quench_boards import board

# number, x, y, width, height, the pad's own angle in the footprint
CAP = [(1, -1.5, 0, 1.2, 1.4, 0), (2, 1.5, 0, 1.2, 1.4, 0)]
QFN = [(1, -2, 0.5, 0.9, 0.3, 0), (2, 0.5, 2, 0.9, 0.3, 90), (3, 2, -0.5, 0.9, 0.3, 180),
       (4, -0.5, -2, 0.9, 0.3, 45)]


def _part(ref: str, x: float, y: float, rot: float, pads: list, *, side: str = "F",
          name: str = "lib:P") -> str:
    """A footprint as KiCad saves one: every pad and text angle has ``rot`` in it."""
    effects = "(effects (font (size 1 1) (thickness 0.15))" + (
        " (justify left mirror))" if side == "B" else ")")
    text = (f'\t(footprint "{name}"\n\t\t(layer "{side}.Cu")\n\t\t(at {x} {y} {rot:g})\n'
            f'\t\t(property "Reference" "{ref}"\n\t\t\t(at 0 -3 {rot:g})\n'
            f'\t\t\t(layer "{side}.SilkS")\n\t\t\t{effects}\n\t\t)\n'
            f'\t\t(fp_text user "note {ref}"\n\t\t\t(at 1 3 {(rot + 90) % 360:g})\n'
            f'\t\t\t(layer "{side}.Fab")\n\t\t\t{effects}\n\t\t)\n')
    for n, px, py, w, h, own in pads:
        text += (f'\t\t(pad "{n}" smd rect\n\t\t\t(at {px} {py} {(rot + own) % 360:g})\n'
                 f'\t\t\t(size {w} {h})\n\t\t\t(layers "{side}.Cu" "{side}.Mask")\n\t\t)\n')
    return text + "\t)\n"


def _board(tmp_path: Path) -> Path:
    return board(tmp_path, _part("C1", 10, 10, 0, CAP), _part("C2", 20, 10, 90, CAP),
                 _part("U1", 30, 10, 0, QFN), _part("U2", 10, 25, 90, QFN),
                 _part("U3", 20, 25, 30, QFN), _part("U4", 30, 25, 90, QFN, side="B"),
                 size=(40, 40))


def _copper(text: str) -> dict[tuple[str, str], list[tuple[float, float]]]:
    """``(ref, pad) -> the four corners of its copper`` in board coordinates, sorted."""
    out = {}
    for fp, pad, rect in iter_file_pad_rects(sexpr.loads(text)):
        ref = next(p[2] for p in sexpr.find_all(fp, "property") if p[1] == "Reference")
        out[ref, str(pad[1])] = _points(rect.corners())
    return out


def _points(pts) -> list[tuple[float, float]]:
    return sorted((round(x, 3) + 0.0, round(y, 3) + 0.0) for x, y in pts)


def _box(corners) -> tuple[float, float]:
    xs, ys = zip(*corners, strict=True)
    return round(max(xs) - min(xs), 3), round(max(ys) - min(ys), 3)


def _turns(text: str, turn: float) -> dict[str, dict]:
    return {r: {"x": f["x"], "y": f["y"], "rot": (f["rot"] + turn) % 360}
            for r, f in pp.read_footprints(text).items()}


def test_a_quarter_turn_swaps_the_width_and_height_of_a_pad(tmp_path):
    text = _board(tmp_path).read_text()
    assert _box(_copper(text)["C1", "1"]) == (1.2, 1.4)
    assert _box(_copper(text)["C2", "1"]) == (1.4, 1.2)
    new = _copper(pp.apply_moves(text, _turns(text, 90)))
    assert _box(new["C1", "1"]) == (1.4, 1.2)
    assert _box(new["C2", "1"]) == (1.2, 1.4)


@pytest.mark.parametrize("turn", [90, -90, 180, 30])
def test_the_copper_turns_as_one_piece_with_the_part(tmp_path, turn):
    """Every corner of every pad goes round the part's origin by the turn: parts that start
    at 0, 90 and 30 degrees, pads with an angle of their own, and a part on the back."""
    text = _board(tmp_path).read_text()
    poses = _turns(text, turn)
    want = {}
    for (ref, n), corners in _copper(text).items():
        x, y = poses[ref]["x"], poses[ref]["y"]
        turned = (_rotate2(cx - x, cy - y, turn) for cx, cy in corners)
        want[ref, n] = [(x + dx, y + dy) for dx, dy in turned]
    one_by_one = text
    for ref, p in poses.items():
        one_by_one = _set_footprint_at(one_by_one, ref, p["x"], p["y"], p["rot"])
    for new in (pp.apply_moves(text, poses), one_by_one):
        got = _copper(new)
        assert set(got) == set(want) and len(got) == 20
        for key, corners in want.items():
            for a, b in zip(got[key], _points(corners), strict=True):
                assert a == pytest.approx(b, abs=0.002), key


def test_swapped_parts_of_different_rotation_take_each_others_copper(tmp_path):
    text = _board(tmp_path).read_text()
    fps, before = pp.read_footprints(text), _copper(text)
    for a, b in (("C1", "C2"), ("U1", "U2"), ("U2", "U3")):
        pose = {r: {k: fps[r][k] for k in ("x", "y", "rot")} for r in (a, b)}
        after = _copper(pp.apply_moves(text, {a: pose[b], b: pose[a]}))
        for (ref, n), corners in before.items():
            to = {a: b, b: a}.get(ref, ref)
            assert after[to, n] == corners, (a, b, ref, n)


# Turns every footprint, or none, and prints what KiCad then has: each pad's box and angle,
# each text's box and drawn angle.
_KICAD = """
import json, sys, pcbnew
board, turn, out = pcbnew.LoadBoard(sys.argv[1]), float(sys.argv[2]), {}
for fp in board.GetFootprints():
    if turn:
        fp.SetOrientationDegrees((fp.GetOrientationDegrees() + turn) % 360)
    items = [("pad " + p.GetNumber(), p, p.GetOrientationDegrees()) for p in fp.Pads()]
    texts = [t for t in fp.GraphicalItems() if isinstance(t, pcbnew.PCB_TEXT)]
    items += [(t.GetText(), t, t.GetDrawRotation().AsDegrees()) for t in [fp.Reference(), *texts]]
    for name, item, angle in items:
        b = item.GetBoundingBox()
        out[fp.GetReference() + " " + name] = [
            b.GetX() / 1e6, b.GetY() / 1e6, b.GetWidth() / 1e6, b.GetHeight() / 1e6, angle % 360]
print("RESULT" + json.dumps(out))
"""


def _kicad(pcb: Path, turn: float) -> dict[str, list[float]]:
    run = subprocess.run(["/usr/bin/python3", "-c", _KICAD, str(pcb), str(turn)], check=True,
                         capture_output=True, text=True, stdin=subprocess.DEVNULL)
    return json.loads(run.stdout.split("RESULT", 1)[1])


@pytest.mark.parametrize("turn", [90, 180, 30])
def test_a_turned_part_is_the_one_kicad_turns(tmp_path, turn):
    python = "/usr/bin/python3"
    if not Path(python).exists() or subprocess.run(
            [python, "-c", "import pcbnew"], capture_output=True, stdin=subprocess.DEVNULL,
            check=False).returncode:
        pytest.skip("no pcbnew")
    pcb = _board(tmp_path)
    want = _kicad(pcb, turn)
    text = pcb.read_text()
    pcb.write_text(pp.apply_moves(text, _turns(text, turn)))
    got = _kicad(pcb, 0)
    assert set(got) == set(want) and len(got) == 32
    for name, row in want.items():
        assert got[name] == pytest.approx(row, abs=0.002), name

"""#112 — a catalog part's Reference / Value turn with the part.

A text's angle in a board file is absolute (SR-3556). The catalog emitter
(``sexpr_emit._emit_footprint``) used to write a literal ``0`` at every
rotation, so on a part at 90 / 270 the designator stayed horizontal while
both silk text models (``silk_labels._ref_text_box``, ``silk_ladder._RefText``)
swapped its width and height as if it had turned. The emitter now stores the
angle pcbnew stores for a library text at angle 0 (the SR-3556 rule): front
``r``; back ``180 + r`` folded by 180 because KiCad keeps the text upright.

Before (KiCad 10.0.0, one catalog 0603 ``R100`` at (50, 50), F.SilkS):
rotation 90 drew a 3.43 x 1.00 mm text (stroke centrelines) where the model
reserved a 2.10 x 5.10 box. The drawing check below is that measurement.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
from silkrein.layout.authoring.pcb import sexpr_emit
from silkrein.layout.authoring.pcb.silk_labels import _ref_text_box

from kicad_mcp.authoring.pcb_writer import build_pcb

ROTATIONS = (0, 90, 180, 270)
# (side, rotation) -> stored angle. Front adds the rotation and never folds;
# back is the flip (180) plus the rotation, folded below 180.
EXPECTED = {
    ("F", 0): 0, ("F", 90): 90, ("F", 180): 180, ("F", 270): 270,
    ("B", 0): 0, ("B", 90): 90, ("B", 180): 0, ("B", 270): 90,
}


def _board(tmp_path: Path, side: str, rot: float, name: str = "b") -> Path:
    out = tmp_path / f"{name}.kicad_pcb"
    spec = {"parts": [{"ref": "R100", "value": "10k", "footprint": "0603",
                       "layer": f"{side}.Cu", "at_mm": [50, 50], "rotation_deg": rot}],
            "nets": [], "board": {"silk_references": "library"}}
    build_pcb(spec, out, place_board=False, center_on_page=False)
    return out


def _stored(pcb: Path, prop: str) -> tuple[float, float, float]:
    m = re.search(rf'\(property "{prop}" "[^"]*"\s*\(at (\S+) (\S+) (\S+)\)',
                  pcb.read_text())
    assert m, prop
    return float(m.group(1)), float(m.group(2)), float(m.group(3))


@pytest.mark.parametrize("side", ["F", "B"])
@pytest.mark.parametrize("rot", ROTATIONS)
def test_reference_and_value_store_the_rotation(tmp_path, side, rot):
    pcb = _board(tmp_path, side, rot)
    want = EXPECTED[(side, rot)]
    assert _stored(pcb, "Reference") == (0, -1.5, want)
    assert _stored(pcb, "Value") == (0, 1.5, want)


@pytest.mark.parametrize("side", ["F", "B"])
def test_an_unrotated_part_keeps_the_literal_zero(tmp_path, side):
    text = _board(tmp_path, side, 0).read_text()
    assert "(at 0 -1.5 0)" in text and "(at 0 1.5 0)" in text


@pytest.mark.parametrize(("rot", "back", "want"), [
    (45, False, "45"), (45, True, "45"), (-90, False, "270"), (-90, True, "90"),
    (30.5, False, "30.5"), (210, True, "30"),
])
def test_odd_rotations(rot, back, want):
    assert sexpr_emit._catalog_text_angle(rot, back=back) == want


def test_a_nudged_reference_keeps_the_angle():
    from silkrein.core.authoring.pcb.spec_model import PartSpec
    part = PartSpec(ref="R1", value="1k", footprint="0603", at_mm=(10.0, 10.0),
                    rotation_deg=90)
    text = sexpr_emit._emit_footprint(part, {}, ref_at=(1.25, -2.0))
    assert "(at 1.25 -2 90)" in text


# --- what KiCad draws -----------------------------------------------------------

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
_PATH_D = re.compile(r'<path[^>]*\sd="([^"]+)"')
_NUM = re.compile(r"-?\d+(?:\.\d+)?")


def _drawn_box(pcb: Path, layer: str) -> tuple[float, float, float, float]:
    """Stroke-centreline AABB of everything ``kicad-cli`` draws on ``layer``
    (a catalog part's only silk is its Reference)."""
    svg = pcb.with_suffix(".svg")
    subprocess.run(["kicad-cli", "pcb", "export", "svg", "--layers", layer,
                    "--exclude-drawing-sheet", "--page-size-mode", "0",
                    "--black-and-white", "-o", str(svg), str(pcb)],
                   check=True, capture_output=True, timeout=180)
    xs: list[float] = []
    ys: list[float] = []
    for d in _PATH_D.findall(svg.read_text()):
        nums = [float(n) for n in _NUM.findall(d)]
        xs += nums[::2]
        ys += nums[1::2]
    assert xs, f"nothing drawn on {layer}"
    return min(xs), min(ys), max(xs), max(ys)


@needs_cli
@pytest.mark.parametrize("side", ["F", "B"])
@pytest.mark.parametrize("rot", ROTATIONS)
def test_the_drawn_designator_sits_in_the_model_box(tmp_path, side, rot):
    """The text KiCad draws has the model's orientation (tall at 90 / 270)
    and lies inside ``_ref_text_box`` — before #112 it reached 0.67 mm past
    the box on both sides at 90."""
    x0, y0, x1, y1 = _drawn_box(_board(tmp_path, side, rot), f"{side}.SilkS")
    m0, n0, m1, n1 = _ref_text_box("R100", 50, 50, rot, (0, -1.5))
    w, h = x1 - x0, y1 - y0
    assert (h > w) == (rot % 180 == 90), (w, h)
    assert m0 <= x0 and x1 <= m1 and n0 <= y0 and y1 <= n1, ((x0, y0, x1, y1), (m0, n0, m1, n1))


@needs_cli
def test_the_drawing_check_sees_the_old_angle(tmp_path, monkeypatch):
    """Guard on the check: with the old literal 0 the drawn text at 90 is
    wide and leaves the model box."""
    monkeypatch.setattr(sexpr_emit, "_catalog_text_angle", lambda brot, *, back: "0")
    x0, y0, x1, y1 = _drawn_box(_board(tmp_path, "F", 90), "F.SilkS")
    m0, _, m1, _ = _ref_text_box("R100", 50, 50, 90, (0, -1.5))
    assert x1 - x0 > y1 - y0
    assert x0 < m0 and x1 > m1

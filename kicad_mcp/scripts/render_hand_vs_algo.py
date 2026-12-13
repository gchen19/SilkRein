#!/usr/bin/env python3
"""Side-by-side PCB renders: hand-placed GOLD vs the algorithm's placement.

For each non-switcher gold (ams1117/lm2662/lmr33630) this renders the hand board
and the placer's ``build_project(place_board=True)`` board to cropped PNGs, then
stitches them side by side (gold left, algorithm right) with the placement-suite
M-scores in the caption. Output under the dated ``pcb`` render dir per the
render-outputs convention; writes one comparison PNG per board, a stacked
``all_boards.png``, and ``INDEX.md``.

Usage:  .venv/bin/python3 scripts/render_hand_vs_algo.py [name ...]
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
if str(PKG) not in sys.path:
    sys.path.insert(0, str(PKG))

from kicad_mcp.authoring import build_project          # noqa: E402
from kicad_mcp.authoring.pcb_writer import parse_spec   # noqa: E402
from kicad_mcp.authoring.recipes import bind_recipe, library_recipe  # noqa: E402
from kicad_mcp.authoring.recipes import placement_suite as ps        # noqa: E402
from kicad_mcp.rendering import render_pcb              # noqa: E402
from kicad_mcp.render_dir import category_render_dir    # noqa: E402

CORPUS = PKG / "tests/datasets/hand_authored_references"
LIB = PKG / "../packages/silkroute-layout/src/silkroute/layout/authoring/recipes/library"
NON_SWITCHER = ["ams1117", "lm2662", "lmr33630"]
DPI = 300
PAD = 28
GAP = 24


def _font(size: int):
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"):
        if Path(p).is_file():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


_PANEL_H = 560          # common board height; both panels match


def _panel(img: Image.Image, title: str, sub: str) -> Image.Image:
    """Scale ``img`` to the common height, widen the panel to fit the label text,
    centre the board, and add a title bar — so no caption is ever clipped."""
    f, fs = _font(32), _font(22)
    bar = 92
    if img.height != _PANEL_H:
        img = img.resize((round(img.width * _PANEL_H / img.height), _PANEL_H))
    d0 = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    tw = max(d0.textlength(title, font=f), d0.textlength(sub, font=fs))
    w = max(img.width, int(tw) + 24)
    out = Image.new("RGB", (w, img.height + bar), "white")
    out.paste(img, ((w - img.width) // 2, bar))
    d = ImageDraw.Draw(out)
    d.text((12, 8), title, fill="black", font=f)
    d.text((12, 52), sub, fill=(70, 70, 70), font=fs)
    return out


def _scores(name, c, pcb) -> str:
    s = ps.score_suite(pcb, c["bound"], c["spec"], c["gold"]).values()
    return (f"M1={s['m1_pose_mm']:.2f} M2={s['m2_tightness']:.2f} "
            f"M3={s['m3_orient']:.0%} M4={s['m4_arrange']:.0%} "
            f"M6={s['m6_pin_gap_mm']:.2f}  loop(M7)={s['m7_loop_mm']:.2f}mm")


def _ctx(name):
    spec = json.loads((CORPUS / name / "spec.json").read_text())
    bound = bind_recipe(parse_spec(spec, strict=True), library_recipe(name))[0]
    good = CORPUS / name / "good_placement.kicad_pcb"
    gold = ps.derive_gold(good, bound, spec, part=name, source=f"{name} GOLD")
    return {"spec": spec, "bound": bound, "good": good, "gold": gold}


def _side_by_side(left: Image.Image, right: Image.Image) -> Image.Image:
    h = max(left.height, right.height)
    w = left.width + right.width + GAP + 2 * PAD
    out = Image.new("RGB", (w, h + 2 * PAD), "white")
    out.paste(left, (PAD, PAD))
    # thin divider between the two panels
    xdiv = PAD + left.width + GAP // 2
    ImageDraw.Draw(out).line([(xdiv, PAD), (xdiv, h + PAD)], fill=(210, 210, 210), width=2)
    out.paste(right, (PAD + left.width + GAP, PAD))
    return out


def main(names):
    out_dir = category_render_dir("pcb", "hand-vs-algo")
    rows, index = [], ["# Hand (gold) vs algorithm placement\n",
                       "Left = hand-placed GOLD · Right = `build_project(place_board=True)`.",
                       "M1 pose / M2 tightness (lower=tighter) / M3 facing / "
                       "M4 column+chain / M6 decap→pin excess (lower=tighter).\n"]
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        for name in names:
            c = _ctx(name)
            rec = json.loads((LIB / f"{name}.json").read_text())
            res = build_project(c["spec"], td / name, project_name=name,
                                place_board=True, layout_recipes=[rec])
            placer = Path(res["files"]["pcb"])
            g_png, p_png = td / f"{name}_gold.png", td / f"{name}_algo.png"
            render_pcb(c["good"], g_png, dpi=DPI, crop=True)
            render_pcb(placer, p_png, dpi=DPI, crop=True)
            gi = _panel(Image.open(g_png), f"{name} — HAND (gold)", _scores(name, c, c["good"]))
            pi = _panel(Image.open(p_png), f"{name} — ALGORITHM", _scores(name, c, placer))
            comp = _side_by_side(gi, pi)
            comp_path = out_dir / f"{name}_hand_vs_algo.png"
            comp.save(comp_path)
            rows.append(comp)
            index.append(f"## {name}\n![{name}]({comp_path.name})\n")
            print(f"  {name}: {comp_path}")

    # stacked all-boards image
    if rows:
        w = max(r.width for r in rows)
        H = sum(r.height for r in rows) + GAP * (len(rows) - 1)
        allimg = Image.new("RGB", (w, H), "white")
        y = 0
        for r in rows:
            allimg.paste(r, (0, y))
            y += r.height + GAP
        allimg.save(out_dir / "all_boards.png")
        index.insert(3, "## all boards\n![all](all_boards.png)\n")
    (out_dir / "INDEX.md").write_text("\n".join(index))
    print(f"\nWrote {out_dir}/INDEX.md")


if __name__ == "__main__":
    main(sys.argv[1:] or NON_SWITCHER)

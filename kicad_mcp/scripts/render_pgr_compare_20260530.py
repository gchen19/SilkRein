#!/usr/bin/env python3
"""Render power_glyph_refine=True vs default vs gold, side-by-side per fixture.

For each fixture renders the default pipeline, the opt-in power_glyph_refine
variant, and the hand-wired gold; auto-crops each to its circuit region and
montages the three with labels. Prints the honest area/lex for all three.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from PIL import Image, ImageChops, ImageDraw, ImageFont  # noqa: E402

from kicad_mcp.authoring.sch_gd.glue import run_on_spec  # noqa: E402
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file  # noqa: E402
from kicad_mcp.rendering import render_schematic  # noqa: E402
from kicad_mcp.authoring.sch.boundary_score import score_pool  # noqa: E402
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch  # noqa: E402
from kicad_mcp.authoring.sch_gd.layer0_invariants.legibility import (  # noqa: E402
    area_weighted_legibility_cost,
)

FX = REPO / "tests" / "datasets" / "hand_authored_references"
OUT = REPO.parent / "renders" / "sch_gd_review_2026-05-30"
FIXTURES = [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing",
]


def cost(sch):
    pool = build_pool_from_sch(sch)
    sc = score_pool(pool, detect_net_merge=True)
    return sc.lex_tuple(), area_weighted_legibility_cost(sc, pool).total


def content_bbox(im, pad=24):
    """Bbox of the circuit, ignoring the page frame + title block."""
    im = im.convert("RGB")
    w, h = im.size
    bg = im.getpixel((6, 6))
    m = im.copy()
    d = ImageDraw.Draw(m)
    b = int(min(w, h) * 0.055)                       # blank the frame ruler/border
    d.rectangle([0, 0, w, b], fill=bg)
    d.rectangle([0, h - b, w, h], fill=bg)
    d.rectangle([0, 0, b, h], fill=bg)
    d.rectangle([w - b, 0, w, h], fill=bg)
    d.rectangle([int(w * 0.57), int(h * 0.76), w, h], fill=bg)  # title block
    diff = ImageChops.difference(m, Image.new("RGB", im.size, bg)).convert("L")
    diff = diff.point(lambda p: 255 if p > 28 else 0)
    bb = diff.getbbox()
    if not bb:
        return (0, 0, w, h)
    x0, y0, x1, y1 = bb
    return (max(0, x0 - pad), max(0, y0 - pad), min(w, x1 + pad), min(h, y1 + pad))


def crop_to_circuit(path):
    im = Image.open(path).convert("RGB")
    return im.crop(content_bbox(im))


def font(sz):
    for f in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
        if Path(f).exists():
            return ImageFont.truetype(f, sz)
    return ImageFont.load_default()


def montage(panels, labels, out_path, target_h=720, gap=26, top=40):
    crops = []
    for p in panels:
        im = crop_to_circuit(p)
        scale = target_h / im.height
        crops.append(im.resize((max(1, int(im.width * scale)), target_h)))
    W = sum(c.width for c in crops) + gap * (len(crops) + 1)
    H = target_h + top + gap
    canvas = Image.new("RGB", (W, H), (255, 255, 255))
    d = ImageDraw.Draw(canvas)
    fnt = font(22)
    x = gap
    for c, lab in zip(crops, labels):
        canvas.paste(c, (x, top))
        d.text((x + 4, 8), lab, fill=(0, 0, 0), font=fnt)
        d.rectangle([x - 1, top - 1, x + c.width, top + target_h], outline=(180, 180, 180))
        x += c.width + gap
    canvas.save(out_path)


def main():
    print(f"{'fixture':<22} {'default':>16} {'power_glyph_refine':>22} {'gold':>14}")
    print(f"{'':<22} {'lex / area':>16} {'lex / area':>22} {'lex / area':>14}")
    print("-" * 96)
    for name in FIXTURES:
        d = OUT / name
        spec = json.loads((FX / name / "spec.json").read_text())

        # default already rendered as ours.png; (re)build to score consistently
        rd = run_on_spec(spec)
        ours_sch = d / "ours.kicad_sch"
        serialize_to_file(rd.geometry, rd.parts, rd.catalog, ours_sch, paper="A4",
                          driven_power_nets=rd.driven_power_nets)
        dlex, darea = cost(ours_sch)

        rp = run_on_spec(spec, power_glyph_refine=True)
        pgr_sch = d / "pgr.kicad_sch"
        serialize_to_file(rp.geometry, rp.parts, rp.catalog, pgr_sch, paper="A4",
                          driven_power_nets=rp.driven_power_nets)
        plex, parea = cost(pgr_sch)
        render_schematic(pgr_sch, d / "pgr.png", dpi=150)

        gold = FX / name / "hand_wired.kicad_sch"
        glex, garea = cost(gold) if gold.exists() else (None, None)

        montage([d / "ours.png", d / "pgr.png", d / "gold.png"],
                ["default", "power_glyph_refine=True", "gold (hand-wired)"],
                d / "compare.png")

        gs = f"{glex} {garea:.1f}" if glex else "n/a"
        print(f"{name:<22} {str(dlex)+' '+format(darea,'.1f'):>16} "
              f"{str(plex)+' '+format(parea,'.1f'):>22} {gs:>14}")
    print("-" * 96)
    print(f"compare.png (default | power_glyph_refine | gold) per fixture under {OUT}")


if __name__ == "__main__":
    main()

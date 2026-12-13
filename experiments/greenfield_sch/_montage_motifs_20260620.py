"""Tile the auto-built fixture renders into one montage for review.

Crops each A4 render to its drawn content (excluding the page frame + title block),
labels it with fixture + recognised motif(s) + lex, and grids them.

    cd kicad_mcp && .venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/_montage_motifs_20260620.py
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
RENDERS = HERE / "renders"

# (render-dir suffix, caption, lex) — caption names the motif(s) the recogniser placed.
FIXTURES = [
    ("i2c_bidir_ports",                 "i2c · pullup bank", "(0,0,4,3)"),
    ("mcu_quad_decoupling",             "mcu · bridge decaps (BOOT0 fans down)", "(0,0,3,5)"),
    ("bq25622_charger",                 "bq25622 · decaps+twin pullups+indicator", "(0,0,4,6)"),
    ("crystal_load_caps",               "crystal · oscillator + Cvcc", "(0,1,1,3)"),
    ("regulator_with_fb_and_indicator", "regulator · fb_divider+indicator (rails wired)", "(0,0,3,6)"),
    ("mosfet_gate_drive",               "gate drive · nmos switch (2N7002)", "(0,0,1,1)"),
    ("powertree",                       "power tree · 2x LM317 (GND-down, Co clear)", "(0,0,1,1)"),
]
LABEL = "montsrc-20260620"


def _content_bbox(im):
    """Bbox of the drawn circuit: saturated/dark pixels inside the page (frame + title
    block excluded by clipping to a central window first)."""
    w, h = im.size
    win = (int(w * 0.10), int(h * 0.10), int(w * 0.92), int(h * 0.74))  # drop frame + title
    crop = im.crop(win).convert("RGB")
    px = crop.load()
    cw, ch = crop.size
    xs0, ys0, xs1, ys1 = cw, ch, 0, 0
    found = False
    for y in range(0, ch, 2):
        for x in range(0, cw, 2):
            r, g, b = px[x, y]
            if (max(r, g, b) - min(r, g, b) > 40) or (max(r, g, b) < 150):  # colored or dark
                found = True
                xs0, ys0 = min(xs0, x), min(ys0, y)
                xs1, ys1 = max(xs1, x), max(ys1, y)
    if not found:
        return win
    pad = 22
    return (win[0] + max(0, xs0 - pad), win[1] + max(0, ys0 - pad),
            win[0] + min(cw, xs1 + pad), win[1] + min(ch, ys1 + pad))


def _font(sz, bold=True):
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    try:
        return ImageFont.truetype(f"/usr/share/fonts/truetype/dejavu/{name}", sz)
    except Exception:
        return ImageFont.load_default()


def main():
    title_f, cap_f, sub_f = _font(30), _font(22), _font(19, bold=False)

    # Uniform letterboxed cells → a clean grid regardless of each fixture's aspect.
    CW, CH = 760, 470          # cell content area
    caph = 38
    gap = 22
    cols = 2
    tiles = []
    for fx, cap, lex in FIXTURES:
        png = RENDERS / f"{LABEL}-auto-{fx}" / "p.png"
        if not png.exists():
            print("MISSING", png); continue
        im = Image.open(png).convert("RGB")
        crop = im.crop(_content_bbox(im))
        s = min(CW / crop.width, CH / crop.height)
        fit = crop.resize((max(1, int(crop.width * s)), max(1, int(crop.height * s))))
        cell = Image.new("RGB", (CW, CH), (255, 255, 255))
        cell.paste(fit, ((CW - fit.width) // 2, (CH - fit.height) // 2))
        tiles.append((cell, cap, lex))

    rows = (len(tiles) + cols - 1) // cols
    W = cols * CW + (cols + 1) * gap
    H = rows * (CH + caph) + (rows + 1) * gap + 64
    canvas = Image.new("RGB", (W, H), (248, 248, 246))
    d = ImageDraw.Draw(canvas)
    d.text((gap, 16), "greenfield constructive motifs — auto-built from spec graph (build_auto.py) · 2026-06-20",
           fill=(20, 20, 20), font=title_f)
    d.text((gap, 52), "lex = (lethal, hard, soft, cosmetic); all netlist == spec, ERC-clean",
           fill=(90, 90, 90), font=sub_f)

    y = 80 + gap
    for r in range(rows):
        x = gap
        for t, cap, lex in tiles[r * cols:(r + 1) * cols]:
            d.rectangle([x - 1, y - 1, x + CW, y + caph + CH], outline=(170, 170, 170))
            d.rectangle([x - 1, y - 1, x + CW, y + caph - 1], fill=(232, 232, 244))
            d.text((x + 10, y + 8), cap, fill=(10, 10, 90), font=cap_f)
            tw = d.textlength(lex, font=sub_f)
            d.text((x + CW - tw - 10, y + 10), lex, fill=(120, 60, 60), font=sub_f)
            canvas.paste(t, (x, y + caph))
            x += CW + gap
        y += CH + caph + gap

    out = RENDERS / f"motif-structure-montage-{LABEL}.png"
    canvas.save(out)
    print("WROTE", out, canvas.size)


if __name__ == "__main__":
    main()

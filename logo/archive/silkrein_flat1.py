#!/usr/bin/env python3
"""SilkRein flat logo: one geometry, flat fills, no gradients, shadows or opacity.

Weights are shown by pad SIZE, not colour, so the mark survives one-colour printing.
Usage: python3 silkrein_flat.py [outdir]     (needs cairosvg and pillow for PNGs)
"""
import io, math, os, sys
THEMES = {  # name: (tile, ribbon, pads, ratsnest)
    "color": ("#F2EFE6", "#C4281C", "#1F2A2B", "#5F6B7C"),
    "red":   ("#A81E16", "#FFFFFF", "#FFFFFF", "#FFFFFF"),
    "dark":  ("#1F2A2B", "#F0604F", "#F2EFE6", "#A9B3BF"),
    "black": (None, "#000000", "#000000", "#000000"),
    "white": (None, "#FFFFFF", "#FFFFFF", "#FFFFFF"),
}
def n(v): return f"{v:.2f}".rstrip("0").rstrip(".")
def ribbon(off, R, top, bot, xa, x0, x1):
    """One strand of the S, offset from the centreline; arcs stay concentric."""
    q = math.sqrt(.5); c1 = (xa, top + R); yb = bot - R
    c2x = (xa - R*q) + ((yb - R*q) - (c1[1] + R*q)) - R*q
    a, b = R + off, R - off                    # radii in the upper and lower bowl
    return (f"M{n(x0)} {n(c1[1]-a)}H{n(xa)}A{n(a)} {n(a)} 0 0 0 {n(xa-a*q)} {n(c1[1]+a*q)}"
            f"L{n(c2x+b*q)} {n(yb-b*q)}A{n(b)} {n(b)} 0 0 1 {n(c2x)} {n(yb+b)}H{n(x1)}")
def mark(theme, small=False):
    _, rib, pad, air = THEMES[theme]; o = []
    path = lambda d, c, w: o.append(f'<path d="{d}" fill="none" stroke="{c}" stroke-width="{n(w)}" stroke-linecap="round"/>')
    dot = lambda x, y, r: o.append(f'<circle cx="{n(x)}" cy="{n(y)}" r="{n(r)}" fill="{pad}"/>')
    if small:                                  # 16-24 px: one solid band, three pads in, one out
        path(ribbon(0, 11.5, 24, 78, 41, 49, 32), rib, 15)
        for x, y, r in ((68, 17, 4), (83, 24, 8), (69, 34, 6.5)): dot(x, y, r)
        dot(15, 78, 7)
        return "".join(o)
    R, top, bot, p, xa = 12.5, 23, 78, 7.5, 40
    rows = [top - p, top, top + p]; ends = [47, 47, 47]
    for off, x0 in zip((p, 0, -p), ends): path(ribbon(off, R, top, bot, xa, x0, 29), rib, 4.4)
    xs = (70, 78.5, 87)
    size = [[2.2, 3.4, 1.6], [3.2, 1.6, 3], [2.6, 2.4, 3.4]]
    for (sx, sr), (tx, tr) in (((ends[0], 0), (0, 2)), ((ends[1], 1), (0, 0)), ((ends[2], 2), (0, 1))):
        path(f"M{n(sx+4.2)} {n(rows[sr])}L{n(xs[tx])} {n(rows[tr])}", air, 1.4)
    for y, rr in zip(rows, size):
        for x, r in zip(xs, rr): dot(x, y, r)
    for y in (bot - p, bot, bot + p): dot(19, y, 2.7)      # the ordered end: equal, aligned
    return "".join(o)
def svg(theme, small=False, size=512):
    t = THEMES[theme][0]; bg = f'<rect width="100" height="100" rx="22" fill="{t}"/>' if t else ""
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" width="{size}" height="{size}" role="img" aria-label="SilkRein">{bg}{mark(theme, small)}</svg>'
if __name__ == "__main__":
    import cairosvg
    from PIL import Image, ImageDraw
    out = sys.argv[1] if len(sys.argv) > 1 else "."; os.makedirs(out, exist_ok=True)
    png = lambda s, z: Image.open(io.BytesIO(cairosvg.svg2png(bytestring=s.encode(), output_width=z, output_height=z))).convert("RGBA")
    for t in THEMES:
        for sm in (False, True): open(f"{out}/silkrein-{'small' if sm else 'logo'}-{t}.svg", "w").write(svg(t, sm))
    im = Image.new("RGB", (1180, 620), "#FFFFFF"); d = ImageDraw.Draw(im); d.rectangle((940, 0, 1180, 620), fill="#30363D")
    for i, t in enumerate(("color", "red", "dark", "black", "white")):
        x = 20 + i*232
        im.paste(png(svg(t), 212), (x, 20), png(svg(t), 212)); im.paste(png(svg(t, True), 212), (x, 250), png(svg(t, True), 212))
        xx = x
        for z in (48, 32, 24, 16):
            a = png(svg(t, z < 32), z); im.paste(a, (xx, 490 + (48-z)//2), a); xx += z + 14
    im.save(f"{out}/silkrein-flat-sheet.png")

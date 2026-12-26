#!/usr/bin/env python3
"""SilkRein flat logo, revision 2: gold square pads on a standard footprint.

Flat fills only. Gold tones hint at model weights, but nothing depends on them:
the one-colour themes use the same geometry with every pad solid.
Usage: python3 silkrein_flat2.py [outdir]     (cairosvg + pillow only for the sheet)
"""
import io, math, os, sys
G = ("#B8692F", "#E2B44B", "#F8E7AE")          # v6 gold plating: low, mid, high weight
THEMES = {  # tile, ribbon, silkscreen, ratsnest, end pads, (chip pad tones)
    "red":   ("#A11D17", "#F5EFE4", "#F5EFE4", "#F5EFE4", "#E9BE55", G),
    "light": ("#F2EFE6", "#B8241A", "#1F2A2B", "#5F6B7C", "#D99A1F", ("#A85A22", "#D99A1F", "#EDBB45")),
    "dark":  ("#1F2A2B", "#E8503F", "#F2EFE6", "#A9B3BF", "#E9BE55", G),
    "black": (None,) + ("#000000",)*4 + (("#000000",)*3,),
    "white": (None,) + ("#FFFFFF",)*4 + (("#FFFFFF",)*3,),
}
def n(v): return f"{v:.2f}".rstrip("0").rstrip(".")
def ribbon(off, R, top, bot, xa, x0, x1):
    """One strand of the S, offset from the centreline; arcs stay concentric."""
    q = math.sqrt(.5); c1y = top + R; yb = bot - R
    c2x = (xa - R*q) + ((yb - R*q) - (c1y + R*q)) - R*q
    a, b = R + off, R - off
    return (f"M{n(x0)} {n(c1y-a)}H{n(xa)}A{n(a)} {n(a)} 0 0 0 {n(xa-a*q)} {n(c1y+a*q)}"
            f"L{n(c2x+b*q)} {n(yb-b*q)}A{n(b)} {n(b)} 0 0 1 {n(c2x)} {n(yb+b)}H{n(x1)}")
def mark(theme, kind="lga"):
    _, rib, silk, air, gold, tone = THEMES[theme]; o = []
    line = lambda d, c, w, cap="round": o.append(f'<path d="{d}" fill="none" stroke="{c}" stroke-width="{n(w)}" stroke-linecap="{cap}" stroke-linejoin="miter"/>')
    pad = lambda x, y, w, h, c: o.append(f'<rect x="{n(x-w/2)}" y="{n(y-h/2)}" width="{n(w)}" height="{n(h)}" rx="0.6" fill="{c}"/>')
    if kind == "small":                        # 16-24 px: solid S, four lands, one landing pad
        line(ribbon(0, 11.5, 24, 78, 40, 47, 30), rib, 15, "butt")
        for i, (x, y) in enumerate(((67, 19), (82, 19), (67, 34), (82, 34))): pad(x, y, 11, 11, tone[(1, 2, 2, 1)[i]])
        pad(20, 78, 13, 19, gold); return "".join(o)
    R, top, bot, p, xa = 12.5, 25, 78, 7.5, 38; x0 = 45
    for off in (p, 0, -p): line(ribbon(off, R, top, bot, xa, x0, 27), rib, 4.4)
    for y in (bot - p, bot, bot + p): pad(22.5, y, 8, 5.6, gold)
    cx, cy, e = 77, 25, 14.5; ch = 5
    line(f"M{n(cx-e+ch)} {n(cy-e)}H{n(cx+e)}V{n(cy+e)}H{n(cx-e)}V{n(cy-e+ch)}Z", silk, 1.5)
    if kind == "lga":                          # 3 x 3 land grid array
        w = ((1, 2, 0), (2, 0, 1), (0, 1, 2)); q = 7.9; near = cx - q
        lands = [(cx+(j-1)*q, cy+(i-1)*q, 5.4, 5.4, w[i][j]) for i in range(3) for j in range(3)]; rows = [cy-q, cy, cy+q]
    else:                                      # QFN-12: three pads a side and an exposed pad
        q = 6; r = 10; w = (1, 2, 0, 2, 0, 1, 0, 1, 2, 1, 2, 0); near = cx - r; k = 0; lands = [(cx, cy, 9.5, 9.5, 1)]; rows = [cy-q, cy, cy+q]
        for sx, sy in ((-1, 0), (0, 1), (1, 0), (0, -1)):
            for i in (-1, 0, 1):
                lands.append((cx + sx*r + (i*q if sy else 0), cy + sy*r + (i*q if sx else 0), 4.6 if sx else 3.4, 3.4 if sx else 4.6, w[k])); k += 1
    for x, y, a, b, t in lands: pad(x, y, a, b, tone[t])
    for s, t in ((0, 2), (1, 0), (2, 1)): line(f"M{n(x0+4)} {n(top+(s-1)*p)}L{n(near)} {n(rows[t])}", air, 1.2)
    return "".join(o)
def svg(theme, kind="lga", size=512):
    t = THEMES[theme][0]; bg = f'<rect width="100" height="100" rx="22" fill="{t}"/>' if t else ""
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" width="{size}" height="{size}" role="img" aria-label="SilkRein">{bg}{mark(theme, kind)}</svg>'
def sheet(kinds, path):
    import cairosvg
    from PIL import Image, ImageDraw
    png = lambda s, z: Image.open(io.BytesIO(cairosvg.svg2png(bytestring=s.encode(), output_width=z, output_height=z))).convert("RGBA")
    H = 20 + 232*len(kinds) + 70; im = Image.new("RGB", (1180, H), "#FFFFFF"); ImageDraw.Draw(im).rectangle((940, 0, 1180, H), fill="#30363D")
    for i, t in enumerate(THEMES):
        x = 20 + i*232
        for k, kd in enumerate(kinds): a = png(svg(t, kd), 212); im.paste(a, (x, 20 + k*232), a)
        for z in (48, 32, 24, 16): a = png(svg(t, "small" if z < 40 else kinds[0]), z); im.paste(a, (x, H - 62 + (48-z)//2), a); x += z + 14
    im.save(path)
if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "."; os.makedirs(out, exist_ok=True)
    for t in THEMES:
        for k, nm in (("lga", "logo"), ("small", "small")): open(f"{out}/silkrein-{nm}-{t}.svg", "w").write(svg(t, k))
    sheet(("lga", "small"), f"{out}/silkrein-flat2-sheet.png")

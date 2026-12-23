#!/usr/bin/env python3
"""SilkRein flat logo (revision 3, archived): masked copper traces, tented vias, gold lands.

The S is a G S S G bus on the v6 centreline: 45-degree diagonal, two concentric
135-degree arcs, constant pitch. GND strands carry staggered tented vias and end
in one; the signal pair stops short, with its ratsnest crossing to the LGA.
Flat fills only: no gradients, shadows or opacity.
Usage: python3 silkrein_flat.py [outdir]      writes svg/ and silkrein-sheet.png (default: beside this file)
Needs: shapely (one-colour files), cairosvg and pillow (sheet)
"""
import io, math, os, sys
G = ("#B8692F", "#E2B44B", "#F8E7AE")
THEMES = {  # tile, masked copper, via dimple, silkscreen, ratsnest, end lands, LGA tones
    "red":   ("#8A1510", "#E4513D", "#8A1510", "#F5EFE4", "#F5EFE4", "#E9BE55", G),
    "light": ("#F2EFE6", "#C4281C", "#F2EFE6", "#1F2A2B", "#5F6B7C", "#D99A1F", ("#A85A22", "#D99A1F", "#EDBB45")),
    "dark":  ("#1F2A2B", "#E4513D", "#1F2A2B", "#F2EFE6", "#A9B3BF", "#E9BE55", G),
    "black": (None, "#000000", None) + ("#000000",)*3 + (("#000000",)*3,),
    "white": (None, "#FFFFFF", None) + ("#FFFFFF",)*3 + (("#FFFFFF",)*3,),
}
def n(v): return f"{v:.2f}".rstrip("0").rstrip(".")
class Sash:
    """v6 sash_path(): west run, 135-deg arc, 45-deg diagonal, 135-deg arc, west run."""
    def __init__(s, R, top, bot, xa, x0, x1):
        q = math.sqrt(.5); s.R = R; s.c1 = (xa, top + R); yb = bot - R
        p1 = (xa - R*q, s.c1[1] + R*q); s.c2 = (p1[0] + (yb - R*q - p1[1]) - R*q, yb)
        p2 = (s.c2[0] + R*q, yb - R*q); s.x0, s.x1 = x0, x1
        s.segs = [("L", (x0, top), (xa, top)), ("A", s.c1, 270, 135), ("L", p1, p2), ("A", s.c2, -45, 90), ("L", (s.c2[0], bot), (x1, bot))]
        s.lens = [math.dist(g[1], g[2]) if g[0] == "L" else math.radians(135)*R for g in s.segs]; s.total = sum(s.lens)
    def at(s, t, d):
        """Point at centreline arc length t, offset d, same sign as in d()."""
        for g, L in zip(s.segs, s.lens):
            if t <= L + 1e-9: break
            t -= L
        u = t/L
        if g[0] == "L":
            (ax, ay), (bx, by) = g[1:]; h = ((bx-ax)/L, (by-ay)/L); p = (ax+(bx-ax)*u, ay+(by-ay)*u)
        else:
            a = math.radians(g[2] + (g[3]-g[2])*u); k = 1 if g[3] > g[2] else -1
            h = (-k*math.sin(a), k*math.cos(a)); p = (g[1][0] + s.R*math.cos(a), g[1][1] + s.R*math.sin(a))
        return p[0] - h[1]*d, p[1] + h[0]*d
    def d(s, off, x0):
        q = math.sqrt(.5); a, b = s.R + off, s.R - off; (x, y), (X, Y) = s.c1, s.c2
        return (f"M{n(x0)} {n(y-a)}H{n(x)}A{n(a)} {n(a)} 0 0 0 {n(x-a*q)} {n(y+a*q)}L{n(X+b*q)} {n(Y-b*q)}"
                f"A{n(b)} {n(b)} 0 0 1 {n(X)} {n(Y+b)}H{n(s.x1)}")
def mark(theme, kind="logo"):
    _, cu, dim, silk, air, gold, tone = THEMES[theme]; body = []; holes = []; top_ = []
    path = lambda o, d, c, w: o.append(f'<path d="{d}" fill="none" stroke="{c}" stroke-width="{n(w)}" stroke-linecap="round"/>')
    pad = lambda x, y, w, h, c: top_.append(f'<rect x="{n(x-w/2)}" y="{n(y-h/2)}" width="{n(w)}" height="{n(h)}" rx="0.6" fill="{c}"/>')
    def via(p, r, h):
        body.append(f'<circle cx="{n(p[0])}" cy="{n(p[1])}" r="{n(r)}" fill="{cu}"/>'); holes.append((p, h))
    if kind == "small":
        P = Sash(12.5, 25, 78, 38, 46, 30); p = 10.5
        for off in (p/2, -p/2): path(body, P.d(off, 50 if off > 0 else 46), cu, 7); pad(22, P.c2[1] + P.R - off, 13, 8, gold)
        for i, (x, y) in enumerate(((68, 19), (83, 19), (68, 34), (83, 34))): pad(x, y, 11, 11, tone[(1, 2, 2, 1)[i]])
        pass
    else:
        P = Sash(12.8, 25, 78.5, 39.5, 52, 27); p = 5.8; w = 3.5
        offs = (1.5*p, .5*p, -.5*p, -1.5*p)
        for off, x0 in zip(offs, (54, 47, 47, 54)): path(body, P.d(off, x0), cu, w)
        for off, ph in ((offs[0], 12), (offs[3], 6)):
            via((54, 25 - off), 2.5, 1.1); run = 0; last = P.at(0, off); t = 0; want = ph
            while t < P.total - 9:             # step along the strand's own length, not the centreline's
                t += .1; q_ = P.at(t, off); run += math.dist(q_, last); last = q_
                g = next(i for i in range(5) if t <= sum(P.lens[:i+1]) + 1e-9)
                tight = g in (1, 3) and P.R + (off if g == 1 else -off) < 8
                if run >= want and not tight: via(q_, 2.5, 1.1); want = run + 13
        for off in offs: pad(22.5, P.c2[1] + P.R - off, 8, 4.3, gold)
        cx, cy, e, ch, q = 78, 25, 14, 5, 7.7
        top_.append(f'<path d="M{n(cx-e+ch)} {n(cy-e)}H{n(cx+e)}V{n(cy+e)}H{n(cx-e)}V{n(cy-e+ch)}Z" fill="none" stroke="{silk}" stroke-width="1.4"/>')
        for i, r in enumerate(((1, 2, 0), (2, 0, 1), (0, 1, 2))):
            for j, t in enumerate(r): pad(cx+(j-1)*q, cy+(i-1)*q, 5.3, 5.3, tone[t])
        for off, row in ((offs[1], 1), (offs[2], -1)): path(top_, f"M50.6 {n(25-off)}L{n(cx-q)} {n(cy+row*q)}", air, 1.2)
    c = lambda col: "".join(f'<circle cx="{n(x)}" cy="{n(y)}" r="{n(h)}" fill="{col}"/>' for (x, y), h in holes)
    if dim: return "".join(body) + c(dim) + "".join(top_)
    return outline(body, holes, cu) + "".join(top_)
def outline(body, holes, col):
    """Union the copper and subtract the drills, so any viewer or cutter gets true holes."""
    import re
    from shapely.geometry import LineString, Point
    from shapely.ops import unary_union
    parts = []
    for e in body:
        if e.startswith("<circle"): x, y, r = map(float, re.findall(r'(?:cx|cy| r)="([\d.]+)"', e)); parts.append(Point(x, y).buffer(r, 32)); continue
        d = re.search(r' d="([^"]+)"', e)[1]; w = float(re.search(r'stroke-width="([\d.]+)"', e)[1]); pts = []
        for cmd, a in re.findall(r"([MHLA])([^MHLA]+)", d):
            v = list(map(float, a.split()))
            if cmd == "H": pts.append((v[0], pts[-1][1]))
            elif cmd in "ML": pts.append(tuple(v))
            else:                              # circular arc under 180 degrees
                (x0, y0), rad, sw, (x1, y1) = pts[-1], v[0], v[4], v[5:]; mx, my, L = (x0+x1)/2, (y0+y1)/2, math.dist((x0, y0), (x1, y1))
                h = math.sqrt(max(rad*rad - L*L/4, 0)) * (1 if sw else -1); cx, cy = mx - (y1-y0)/L*h, my + (x1-x0)/L*h
                a0, a1 = math.atan2(y0-cy, x0-cx), math.atan2(y1-cy, x1-cx); da = (a1-a0) % (2*math.pi) - (0 if sw else 2*math.pi)
                pts += [(cx + rad*math.cos(a0+da*k/48), cy + rad*math.sin(a0+da*k/48)) for k in range(1, 49)]
        parts.append(LineString(pts).buffer(w/2, 16))
    g = unary_union(parts).difference(unary_union([Point(p).buffer(h, 24) for p, h in holes])) if holes else unary_union(parts)
    rings = [r for q in getattr(g, "geoms", [g]) for r in (q.exterior, *q.interiors)]
    return f'<path fill="{col}" fill-rule="evenodd" d="' + "".join("M" + "L".join(f"{n(x)} {n(y)}" for x, y in r.coords[:-1]) + "Z" for r in rings) + '"/>'
def svg(theme, kind="logo", size=512):
    t = THEMES[theme][0]; bg = f'<rect width="100" height="100" rx="22" fill="{t}"/>' if t else ""
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" width="{size}" height="{size}" role="img" aria-label="SilkRein">{bg}{mark(theme, kind)}</svg>'
if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__)); os.makedirs(f"{out}/svg", exist_ok=True)
    for t in THEMES:
        for k in ("logo", "small"): open(f"{out}/svg/silkrein-{k}-{t}.svg", "w").write(svg(t, k))
    import cairosvg
    from PIL import Image, ImageDraw
    png = lambda s, z: Image.open(io.BytesIO(cairosvg.svg2png(bytestring=s.encode(), output_width=z, output_height=z))).convert("RGBA")
    im = Image.new("RGB", (1180, 560), "#FFFFFF"); ImageDraw.Draw(im).rectangle((940, 0, 1180, 560), fill="#30363D")
    for i, t in enumerate(THEMES):
        x = 20 + i*232
        for k, kd in enumerate(("logo", "small")): a = png(svg(t, kd), 212); im.paste(a, (x, 20 + k*232), a)
        for z in (48, 32, 24, 16): a = png(svg(t, "small" if z < 40 else "logo"), z); im.paste(a, (x, 498 + (48-z)//2), a); x += z + 14
    im.save(f"{out}/silkrein-sheet.png")

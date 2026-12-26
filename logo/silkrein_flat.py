#!/usr/bin/env python3
"""SilkRein flat logo (revision 4, current).

logo   the plait: four traces braided over and under along the 45-degree diagonal of the S
board  the same S with the diagonal on back copper, through interlaced vias
small  a plain S, for 32 px and below
Flat fills only: no gradients, shadows or opacity.
Usage: python3 silkrein_flat.py [outdir]   writes svg/ and silkrein-sheet.png (default: beside this file)
Needs: shapely (one-colour files), cairosvg and pillow (sheet)
"""
import io, math, os, sys
G = ("#B8692F", "#E2B44B", "#F8E7AE")
THEMES = {  # tile, front copper, back copper, silkscreen, ratsnest, end lands, LGA tones
    "light": ("#F2EFE6", "#C4281C", "#8C1A12", "#1F2A2B", "#5F6B7C", "#D99A1F", ("#A85A22", "#D99A1F", "#EDBB45")),
    "red":   ("#8A1510", "#E4513D", "#BE3F31", "#F5EFE4", "#F5EFE4", "#E9BE55", G),
    "dark":  ("#1F2A2B", "#E4513D", "#A8392D", "#F2EFE6", "#A9B3BF", "#E9BE55", G),
    "black": (None,) + ("#000000",)*5 + (("#000000",)*3,),
    "white": (None,) + ("#FFFFFF",)*5 + (("#FFFFFF",)*3,),
}
def n(v): return f"{v:.2f}".rstrip("0").rstrip(".")
def lerp(a, b, f): return a[0] + (b[0]-a[0])*f, a[1] + (b[1]-a[1])*f

class Sash:
    """Centreline: west run, 135-degree arc, 45-degree diagonal, 135-degree arc, west run."""
    def __init__(s, R, top, bot, xa, x0, x1):
        q = math.sqrt(.5); s.R = R; s.c1 = (xa, top + R); yb = bot - R
        p1 = (xa - R*q, s.c1[1] + R*q); s.c2 = (p1[0] + (yb - R*q - p1[1]) - R*q, yb)
        p2 = (s.c2[0] + R*q, yb - R*q)
        s.segs = [("L", (x0, top), (xa, top)), ("A", s.c1, 270, 135), ("L", p1, p2), ("A", s.c2, -45, 90), ("L", (s.c2[0], bot), (x1, bot))]
        s.lens = [math.dist(g[1], g[2]) if g[0] == "L" else math.radians(135)*R for g in s.segs]
        s.total = sum(s.lens); s.mid = s.lens[0] + s.lens[1] + s.lens[2]/2
    def at(s, t, d):
        """Point at centreline length t, offset d (positive = outside of the upper curve)."""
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
    def run(s, a, b, d):
        """Points from a to b at offset d; straights keep only their ends."""
        ts = {a, b}; t = 0
        for g, L in zip(s.segs, s.lens):
            ts |= {t + L*i/48 for i in range(49)} if g[0] == "A" else {t, t+L}; t += L
        return [s.at(t, d) for t in sorted(ts) if a <= t <= b]

# A drawing is a list of steps, painted in order: (layer, points, width, cap). "cut" removes copper.
def plait(steps=5, p=5.2, w=3.2):
    P = Sash(10.6, 24, 80.5, 37, 53, 27); t0 = P.mid - steps*p/2; pos = [(1.5-i)*p for i in range(4)]
    order = [0, 1, 2, 3]; path = [P.run(4 if k in (1, 2) else 0, t0, pos[k]) for k in range(4)]; over, under = [], []
    for st in range(steps):
        a, b = t0 + st*p, t0 + (st+1)*p
        for i in (0, 2) if st % 2 == 0 else (1,):      # alternate pairs, so every strand goes over, under, over
            hi, lo = (i, i+1) if i % 2 == 0 else (i+1, i)
            over.append((P.at(a, pos[hi]), P.at(b, pos[lo]))); under.append((P.at(a, pos[lo]), P.at(b, pos[hi])))
            order[i], order[i+1] = order[i+1], order[i]
        for q in range(4): path[order[q]].append(P.at(b, pos[q]))
    for q in range(4): path[order[q]] += P.run(t0 + steps*p, P.total, pos[q])[1:]
    ops = [("front", k, w, "round") for k in path]
    ops += [("back", (lerp(a, b, .02), lerp(a, b, .98)), w, "butt") for a, b in under]
    ops += [("cut", (lerp(a, b, .27), lerp(a, b, .73)), w + 1.7, "butt") for a, b in over]
    ops += [("front", (lerp(a, b, .1), lerp(a, b, .9)), w, "butt") for a, b in over]
    return P, pos, ops, [P.at(0, pos[i]) for i in (0, 3)]
def fold(mono, p=5.4, w=3.3, half=9.6, stagger=2.2):
    P = Sash(11.4, 25, 79.5, 38, 52, 27); pos = [(1.5-i)*p for i in range(4)]; front, back, vias = [], [], []
    for i, d in enumerate(pos):
        a, b = (P.mid + s*half - stagger*(-1)**i for s in (-1, 1))
        back.append(("back", (P.at(a, d), P.at(b, d)), 1.5 if mono else w, "butt"))
        front += [("front", P.run(4 if i in (1, 2) else 0, a, d), w, "round"), ("front", P.run(b, P.total, d), w, "round")]
        vias += [P.at(a, d), P.at(b, d)]
    return P, pos, back + front, vias + [P.at(0, pos[i]) for i in (0, 3)]
def plain(R=15.4, h=62, w=18):
    P = Sash(R, 50-h/2, 50+h/2, 0, 0, 0); lo, hi = -R - w/2, P.c2[0] + R + w/2; xa = 50 - (lo+hi)/2
    P = Sash(R, 50-h/2, 50+h/2, xa, xa+hi-1, xa+lo+1)
    return [("front", P.run(0, P.total, 0), w, "butt")]

def paint(ops, holes, theme):
    tile, cu, bk = THEMES[theme][:3]; col = {"front": cu, "back": bk, "cut": tile}
    if tile:
        return "".join('<path d="M' + "L".join(f"{n(x)} {n(y)}" for x, y in pts) + f'" fill="none" stroke="{col[k]}" stroke-width="{n(w)}" stroke-linecap="{cap}" stroke-linejoin="round"/>'
                       for k, pts, w, cap in ops) + "".join(
            f'<circle cx="{n(x)}" cy="{n(y)}" r="2.3" fill="{cu}"/><circle cx="{n(x)}" cy="{n(y)}" r="1" fill="{tile}"/>' for x, y in holes)
    from shapely.geometry import LineString, Point, Polygon      # one colour: real gaps and holes, no painted ones
    g = Polygon()
    for k, pts, w, cap in ops:
        s = LineString(pts).buffer(w/2, 16, cap_style={"butt": "flat"}.get(cap, cap)); g = g.difference(s) if k == "cut" else g.union(s)
    for q in holes: g = g.union(Point(q).buffer(2.3, 32))
    for q in holes: g = g.difference(Point(q).buffer(1, 24))
    rings = [r for q in getattr(g, "geoms", [g]) for r in (q.exterior, *q.interiors)]
    return f'<path fill="{cu}" fill-rule="evenodd" d="' + "".join("M" + "L".join(f"{n(x)} {n(y)}" for x, y in r.coords[:-1]) + "Z" for r in rings) + '"/>'
def mark(theme, kind="logo"):
    tile, cu, bk, silk, air, gold, tone = THEMES[theme]
    if kind == "small": return paint(plain(), [], theme)
    P, pos, ops, vias = plait() if kind == "logo" else fold(tile is None); out = [paint(ops, vias, theme)]
    pad = lambda x, y, w, h, c: out.append(f'<rect x="{n(x-w/2)}" y="{n(y-h/2)}" width="{n(w)}" height="{n(h)}" rx="0.6" fill="{c}"/>')
    for d in pos: pad(22.5, P.at(P.total, d)[1], 8, 4.1, gold)
    cx, cy, e, ch, q = 78, 25, 14, 5, 7.7
    out.append(f'<path d="M{cx-e+ch} {cy-e}H{cx+e}V{cy+e}H{cx-e}V{cy-e+ch}Z" fill="none" stroke="{silk}" stroke-width="1.4"/>')
    for i, r in enumerate(((1, 2, 0), (2, 0, 1), (0, 1, 2))):
        for j, t in enumerate(r): pad(cx+(j-1)*q, cy+(i-1)*q, 5.3, 5.3, tone[t])
    for d, row in ((pos[1], 1), (pos[2], -1)):
        x, y = P.at(4, d); out.append(f'<path d="M{n(x+2.7)} {n(y)}L{n(cx-q)} {n(cy+row*q)}" fill="none" stroke="{air}" stroke-width="1.2" stroke-linecap="round"/>')
    return "".join(out)
def svg(theme, kind="logo", size=512):
    t = THEMES[theme][0]; bg = f'<rect width="100" height="100" rx="22" fill="{t}"/>' if t else ""
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" width="{size}" height="{size}" role="img" aria-label="SilkRein">{bg}{mark(theme, kind)}</svg>'

if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__)); os.makedirs(f"{out}/svg", exist_ok=True)
    for t in THEMES:
        for k in ("logo", "board", "small"):
            with open(f"{out}/svg/silkrein-{k}-{t}.svg", "w") as f: f.write(svg(t, k))
    import cairosvg
    from PIL import Image, ImageDraw
    png = lambda s, z: Image.open(io.BytesIO(cairosvg.svg2png(bytestring=s.encode(), output_width=z, output_height=z))).convert("RGBA")
    im = Image.new("RGB", (1180, 800), "#FFFFFF"); ImageDraw.Draw(im).rectangle((940, 0, 1180, 800), fill="#30363D")
    for i, t in enumerate(THEMES):
        x = 20 + i*232
        for k, kd in enumerate(("logo", "small", "board")): a = png(svg(t, kd), 212); im.paste(a, (x, 20 + k*232), a)
        for z in (64, 32, 24, 16): a = png(svg(t, "logo" if z > 40 else "small"), z); im.paste(a, (x, 722 + (64-z)//2), a); x += z + 14
    im.save(f"{out}/silkrein-sheet.png")

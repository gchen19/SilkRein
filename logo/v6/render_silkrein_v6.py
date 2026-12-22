#!/usr/bin/env python3
"""Render the SilkRein v6 artwork by reading the saved .kicad_pcb back (KiCad 7 pcbnew).

What is drawn comes only from the board file: F.Cu tracks, arcs and vias as copper
raised under red solder mask (tented), pads as bare gold (BGA pads shaded by the
weight-matrix value kept in the .meta.json), F.Mask openings as gold windows,
F.Silkscreen lines, and Dwgs.User lines as the ratsnest. Needs cairosvg, PIL.
"""
import io, json, math, os, sys
import pcbnew
HERE = os.path.dirname(os.path.abspath(__file__))
O = (50.0, 50.0)
C = dict(mask="#A11D17", weave="#8E1712", cu="#C8392D", hi="#EF7E6A", sh="#5E0C08", silk="#F5EFE4", air="#F7E9D6",
         lo="#B8692F", mid="#E2B44B", top="#F8E7AE", gold="#E9BE55", hole="#2C0604")
def mm(v): return pcbnew.ToMM(v)
def pt(v): return (mm(v.x) - O[0], mm(v.y) - O[1])
def f(v): return f"{v:.3f}"
def mix(a, b, t):
    a = [int(a[i:i+2], 16) for i in (1, 3, 5)]; b = [int(b[i:i+2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x)*t):02X}" for x, y in zip(a, b))
def heat(v): return mix(C["lo"], C["mid"], v/0.55) if v < 0.55 else mix(C["mid"], C["top"], (v-0.55)/0.45)
def poly(pts): return "M " + " L ".join(f"{f(x)} {f(y)}" for x, y in pts)
def stroke(pts, col, w, op=1, dx=0, dy=0, cap="round"):
    t = f' transform="translate({f(dx)},{f(dy)})"' if dx or dy else ""
    return (f'<path d="{poly(pts)}"{t} fill="none" stroke="{col}" stroke-width="{f(w)}" stroke-linecap="{cap}" '
            f'stroke-linejoin="round" opacity="{op}"/>')
def arc_pts(a, m, e, n=48):
    (x1, y1), (x2, y2), (x3, y3) = a, m, e
    d = 2*(x1*(y2-y3) + x2*(y3-y1) + x3*(y1-y2))
    ux = ((x1*x1+y1*y1)*(y2-y3) + (x2*x2+y2*y2)*(y3-y1) + (x3*x3+y3*y3)*(y1-y2))/d
    uy = ((x1*x1+y1*y1)*(x3-x2) + (x2*x2+y2*y2)*(x1-x3) + (x3*x3+y3*y3)*(x2-x1))/d
    R = math.hypot(x1-ux, y1-uy)
    a1, a2, a3 = (math.atan2(y-uy, x-ux) for x, y in (a, m, e))
    def norm(t): return (t - a1) % (2*math.pi)
    sweep = norm(a3); 
    if norm(a2) > sweep: sweep -= 2*math.pi
    return [(ux + R*math.cos(a1 + sweep*i/n), uy + R*math.sin(a1 + sweep*i/n)) for i in range(n + 1)]

def render(pcb, k=1.0, s=4):
    b = pcbnew.LoadBoard(pcb)
    meta = json.load(open(pcb.replace(".kicad_pcb", ".meta.json")))
    W = {tuple(map(float, key.split(","))): v for key, v in meta["weights"].items()}
    body = f'<rect width="100" height="100" rx="22" fill="{C["mask"]}"/>'
    body += "".join(f'<line x1="0" y1="{y}" x2="100" y2="{y}" stroke="{C["weave"]}" stroke-width="0.3" opacity="0.45"/>' for y in range(3, 100, 3))
    cu = []; vias = []
    for t in b.GetTracks():
        if t.GetLayer() != pcbnew.F_Cu and t.Type() != pcbnew.PCB_VIA_T: continue
        if t.Type() == pcbnew.PCB_VIA_T: vias.append((pt(t.GetPosition()), mm(t.GetWidth())/2)); continue
        if t.Type() == pcbnew.PCB_ARC_T: pts = arc_pts(pt(t.GetStart()), pt(t.GetMid()), pt(t.GetEnd()))
        else: pts = [pt(t.GetStart()), pt(t.GetEnd())]
        cu.append((pts, mm(t.GetWidth())))
    # copper under the mask: shadow, highlight, masked copper
    body += "".join(stroke(p, C["sh"], w, 0.9, 0.45*k, 0.45*k) for p, w in cu)
    body += "".join(stroke(p, C["hi"], w, 0.85, -0.32*k, -0.32*k) for p, w in cu)
    for (x, y), r in vias:
        body += f'<circle cx="{f(x+0.4*k)}" cy="{f(y+0.4*k)}" r="{f(r)}" fill="{C["sh"]}" opacity="0.9"/>'
        body += f'<circle cx="{f(x-0.3*k)}" cy="{f(y-0.3*k)}" r="{f(r)}" fill="{C["hi"]}" opacity="0.85"/>'
    body += "".join(stroke(p, C["cu"], w) for p, w in cu)
    for (x, y), r in vias:   # tented: masked copper ring, dimple over the drill
        body += f'<circle cx="{f(x)}" cy="{f(y)}" r="{f(r)}" fill="{C["cu"]}"/><circle cx="{f(x)}" cy="{f(y)}" r="{f(r*0.42)}" fill="{C["sh"]}" opacity="0.6"/>'
    # pads: bare metal
    for fp in b.GetFootprints():
        for pd in fp.Pads():
            x, y = pt(pd.GetPosition()); sx, sy = mm(pd.GetSize().x), mm(pd.GetSize().y)
            if pd.GetShape() == pcbnew.PAD_SHAPE_CIRCLE:
                v = min(W.items(), key=lambda kv: math.dist(kv[0], (x, y)))[1]
                body += f'<circle cx="{f(x)}" cy="{f(y)}" r="{f(sx/2 + 0.4)}" fill="{C["sh"]}" opacity="0.7"/>'
                body += f'<circle cx="{f(x)}" cy="{f(y)}" r="{f(sx/2)}" fill="{heat(v)}"/>'
            else:
                rr = min(sx, sy) * pd.GetRoundRectRadiusRatio()
                body += f'<rect x="{f(x-sx/2)}" y="{f(y-sy/2)}" width="{f(sx)}" height="{f(sy)}" rx="{f(rr)}" fill="{C["gold"]}"/>'
    # mask openings across the bus: copper shows bare (gold) inside each window
    for d in b.GetDrawings():
        if d.GetLayer() == pcbnew.F_Mask and d.GetShape() == pcbnew.SHAPE_T_RECT:
            (x0, y0), (x1, y1) = pt(d.GetStart()), pt(d.GetEnd())
            body += f'<rect x="{f(min(x0,x1))}" y="{f(min(y0,y1))}" width="{f(abs(x1-x0))}" height="{f(abs(y1-y0))}" rx="0.2" fill="{C["sh"]}"/>'
            body += f'<rect x="{f(min(x0,x1))}" y="{f(min(y0,y1)+0.2)}" width="{f(abs(x1-x0))}" height="{f(abs(y1-y0)-0.4)}" fill="{C["gold"]}"/>'
    for d in b.GetDrawings():
        L = d.GetLayer()
        if L not in (pcbnew.F_SilkS, pcbnew.Dwgs_User): continue
        col, op = (C["silk"], 1) if L == pcbnew.F_SilkS else (C["air"], 0.85)
        if d.GetShape() == pcbnew.SHAPE_T_SEGMENT:
            body += stroke([pt(d.GetStart()), pt(d.GetEnd())], col, mm(d.GetWidth()), op, cap="round" if L == pcbnew.Dwgs_User else "square")
        elif d.GetShape() == pcbnew.SHAPE_T_CIRCLE:
            (cx, cy) = pt(d.GetCenter()); body += f'<circle cx="{f(cx)}" cy="{f(cy)}" r="{f(mm(d.GetRadius()))}" fill="{col}"/>'
    return (f'<svg viewBox="0 0 100 100" width="{100*s}" height="{100*s}" xmlns="http://www.w3.org/2000/svg">'
            f'<defs><clipPath id="t"><rect width="100" height="100" rx="22"/></clipPath></defs><g clip-path="url(#t)">{body}</g></svg>')

SANS = "Nimbus Sans, Helvetica, Arial, sans-serif"
def sheet(items):
    W, H = 20 + 117*len(items) - 7, 150; body = f'<rect width="{W}" height="{H}" fill="#F2EFE8"/>'
    for kx, (label, s) in enumerate(items):
        inner = s.split(">", 1)[1].rsplit("</svg>", 1)[0].replace('id="t"', f'id="t{kx}"').replace("url(#t)", f"url(#t{kx})")
        x = 10 + kx*117
        body += f'<g transform="translate({x},10)">{inner}</g>'
        body += f'<text x="{x+50}" y="126" text-anchor="middle" font-family="{SANS}" font-weight="700" font-size="11" fill="#2A1A12">SilkRein</text>'
        body += f'<text x="{x+50}" y="140" text-anchor="middle" font-family="{SANS}" font-size="7.5" fill="#5A4A40">{label}</text>'
    return f'<svg viewBox="0 0 {W} {H}" width="{W*3}" height="{H*3}" xmlns="http://www.w3.org/2000/svg">{body}</svg>'

if __name__ == "__main__":
    import cairosvg
    from PIL import Image
    L = render(os.path.join(HERE, "silkrein-v6.kicad_pcb"))
    I = render(os.path.join(HERE, "silkrein-v6-icon.kicad_pcb"), k=2.2)
    files = {"silkrein-v6.svg": L, "silkrein-v6-icon.svg": I, "silkrein-v6-sheet.svg": sheet([("Logo", L), ("Icon", I)])}
    for n, s in files.items():
        open(os.path.join(HERE, n), "w").write(s)
        cairosvg.svg2png(bytestring=s.encode(), write_to=os.path.join(HERE, n[:-4] + ".png"))
    sizes = (128, 64, 32, 16)
    im = Image.new("RGB", (sum(sizes) + 12*5, 2*140 + 12), (242, 239, 232))
    for row, s in enumerate((L, I)):
        x = 12
        for sz in sizes:
            t = Image.open(io.BytesIO(cairosvg.svg2png(bytestring=s.encode(), output_width=sz, output_height=sz))).convert("RGBA")
            im.paste(t, (x, 12 + row*140 + (128 - sz)//2), t); x += sz + 12
    im.save(os.path.join(HERE, "silkrein-v6-sizes.png"))

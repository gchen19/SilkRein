"""SR-2387 census: does a rail's drawn net name touch neighbour ink? Oracle = KiCad SVG text spans."""
import re, sys, json, math, subprocess, tempfile, os
from pathlib import Path
CAP = 1.27
TXT = re.compile(r'(?:<g transform="rotate\(([-\d.]+) ([-\d.]+) ([-\d.]+)\)">\s*)?<text x="([-\d.]+)" y="([-\d.]+)"\s*textLength="([-\d.]+)" font-size="[-\d.]+" lengthAdjust="[^"]*"\s*text-anchor="(\w+)" opacity="0" stroke-opacity="0">([^<]*)</text>')
PWR = re.compile(r'\(lib_id "(power:[^"]+)"\)\s*\(at ([-\d.]+) ([-\d.]+) (\d+)\).*?\(property "Value" "([^"]*)"\s*\(at ([-\d.]+) ([-\d.]+) [-\d.]+\)\s*\(effects([^\n]*)', re.S)
NC = re.compile(r'\(no_connect\s*\(at ([-\d.]+) ([-\d.]+)\)')
WIRE = re.compile(r'\(wire\s*\(pts\s*\(xy ([-\d.]+) ([-\d.]+)\)\s*\(xy ([-\d.]+) ([-\d.]+)\)')

def text_boxes(svg):
    out = []
    for m in TXT.finditer(svg):
        rot, rcx, rcy, x, y, L, anc, s = m.groups()
        x, y, L = float(x), float(y), float(L)
        x0 = {'start': x, 'middle': x - L/2, 'end': x - L}[anc]
        pts = [(x0, y - CAP), (x0 + L, y - CAP), (x0, y), (x0 + L, y)]
        if rot:
            a = math.radians(float(rot)); cx, cy = float(rcx), float(rcy)
            pts = [(cx + (px-cx)*math.cos(a) - (py-cy)*math.sin(a), cy + (px-cx)*math.sin(a) + (py-cy)*math.cos(a)) for px, py in pts]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        if s.strip():
            out.append((s, (min(xs), min(ys), max(xs), max(ys))))
    return out

def gap(a, b):
    dx = max(b[0]-a[2], a[0]-b[2], 0); dy = max(b[1]-a[3], a[1]-b[3], 0)
    if dx == 0 and dy == 0:
        return -min(a[2]-b[0], b[2]-a[0], a[3]-b[1], b[3]-a[1])
    return math.hypot(dx, dy)

def seg_hits(box, x1, y1, x2, y2, pad=0.0):
    bx0, by0, bx1, by1 = box[0]-pad, box[1]-pad, box[2]+pad, box[3]+pad
    if x1 == x2:
        return bx0 <= x1 <= bx1 and min(y1,y2) <= by1 and max(y1,y2) >= by0
    if y1 == y2:
        return by0 <= y1 <= by1 and min(x1,x2) <= bx1 and max(x1,x2) >= bx0
    return False

def census(sch: Path, near=0.25):
    s = sch.read_text()
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / (sch.stem.replace('.canon','') + '.kicad_sch'); f.write_text(s)
        subprocess.run(['kicad-cli','sch','export','svg','--no-background-color','-o',d,str(f)], capture_output=True)
        svg = (Path(d) / (f.stem + '.svg')).read_text()
    texts = text_boxes(svg)
    ncs = [(float(a)-0.64, float(b)-0.64, float(a)+0.64, float(b)+0.64) for a, b in NC.findall(s)]
    wires = [tuple(map(float, w)) for w in WIRE.findall(s)]
    rows = []
    for m in PWR.finditer(s):
        lib, ax, ay, r, v, vx, vy, eff = m.groups()
        if 'hide' in eff or 'GND' in lib or 'FLAG' in lib: continue
        ax, ay, vx, vy = map(float, (ax, ay, vx, vy))
        cand = [t for t in texts if t[0] == v and abs((t[1][0]+t[1][2])/2 - vx) < 0.8 and abs((t[1][1]+t[1][3])/2 - vy) < 0.8]
        if not cand: rows.append((v, ax, ay, r, 'NO_SVG_MATCH', [])); continue
        box = cand[0][1]
        hits = []
        for s2, b2 in texts:
            if b2 == box: continue
            g = gap(box, b2)
            if g < near: hits.append(('text', s2, round(g, 2)))
        for b2 in ncs:
            g = gap(box, b2)
            if g < near: hits.append(('nc', '', round(g, 2)))
        for w in wires:
            if (abs(w[0]-ax) < 1e-3 and abs(w[1]-ay) < 1e-3) or (abs(w[2]-ax) < 1e-3 and abs(w[3]-ay) < 1e-3): continue
            if seg_hits(box, *w, pad=near): hits.append(('wire', '', 0))
        rows.append((v, ax, ay, r, box, hits))
    return rows

if __name__ == '__main__':
    res = {}
    for p in sys.argv[1:]:
        rows = census(Path(p)); res[Path(p).name.split('.')[0]] = rows
        for v, ax, ay, r, box, hits in rows:
            if hits or box == 'NO_SVG_MATCH':
                print(Path(p).name.split('.')[0], v, ax, ay, r, box if box == 'NO_SVG_MATCH' else '', hits)
    n = sum(len(r) for r in res.values()); k = sum(1 for r in res.values() for x in r if x[5])
    print(f'rails {n}, touching {k}, sheets {sum(1 for r in res.values() if any(x[5] for x in r))}')

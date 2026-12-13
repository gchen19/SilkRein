"""crtyd.py <pcb>: per-footprint world courtyard bbox from the emitted board; list pairs closer than 0.3 mm."""
import re, sys, math, itertools
txt = open(sys.argv[1]).read()
# split footprints
fps = []
i = 0
while True:
    i = txt.find("(footprint ", i)
    if i < 0: break
    depth = 0; j = i
    while True:
        c = txt[j]
        if c == "(": depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0: break
        j += 1
    fps.append(txt[i:j+1]); i = j
boxes = {}
for blk in fps:
    ref = re.search(r'\(property "Reference" "([^"]+)"', blk).group(1)
    m = re.search(r'\n\s*\(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\)', blk)
    fx, fy, frot = float(m.group(1)), float(m.group(2)), float(m.group(3) or 0)
    pts = []
    for lm in re.finditer(r'\(fp_line\s*\(start ([-\d.]+) ([-\d.]+)\)\s*\(end ([-\d.]+) ([-\d.]+)\)(.*?)\(layer "F.CrtYd"\)', blk, re.S):
        for x, y in ((float(lm.group(1)), float(lm.group(2))), (float(lm.group(3)), float(lm.group(4)))):
            pts.append((x, y))
    for rm in re.finditer(r'\(fp_rect\s*\(start ([-\d.]+) ([-\d.]+)\)\s*\(end ([-\d.]+) ([-\d.]+)\)(.*?)\(layer "F.CrtYd"\)', blk, re.S):
        pts += [(float(rm.group(1)), float(rm.group(2))), (float(rm.group(3)), float(rm.group(4)))]
    if not pts:
        print("no courtyard:", ref); continue
    a = math.radians(frot)
    wpts = [(fx + x*math.cos(a) + y*math.sin(a), fy - x*math.sin(a) + y*math.cos(a)) for x, y in pts]
    xs = [p[0] for p in wpts]; ys = [p[1] for p in wpts]
    boxes[ref] = (min(xs), min(ys), max(xs), max(ys))
def gap(a, b):
    ax0, ay0, ax1, ay1 = a; bx0, by0, bx1, by1 = b
    dx = max(bx0 - ax1, ax0 - bx1, 0); dy = max(by0 - ay1, ay0 - by1, 0)
    if dx == 0 and dy == 0: return -min(min(ax1, bx1) - max(ax0, bx0), min(ay1, by1) - max(ay0, by0))
    return math.hypot(dx, dy)
bad = []
for r1, r2 in itertools.combinations(sorted(boxes), 2):
    g = gap(boxes[r1], boxes[r2])
    if g < 0.3: bad.append((round(g, 2), r1, r2))
for g, r1, r2 in sorted(bad): print(f"gap {g:6.2f}  {r1} {boxes[r1]}  {r2} {boxes[r2]}")
print("pairs under 0.3 mm:", len(bad))
W = max(b[2] for b in boxes.values()); Hh = max(b[3] for b in boxes.values())
print("extent x", min(b[0] for b in boxes.values()), W, " y", min(b[1] for b in boxes.values()), Hh)

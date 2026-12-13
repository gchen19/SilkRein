#!/usr/bin/env python3
"""SR-3014 - drop the named nets' copper OUTSIDE U1's field (box grown 0.55 mm),
so the hand escapes inside it survive a re-route.

    python rip_outside.py <in.kicad_pcb> <out.kicad_pcb> NET,NET [dx dy]
"""
import re
import sys
from pathlib import Path

X0, Y0, X1, Y1 = 157.52 - .55, 92.5075 - .55, 169.52 + .55, 104.5075 + .55
src, dst, nets = sys.argv[1], Path(sys.argv[2]), set(sys.argv[3].split(","))
DX, DY = (float(v) for v in (sys.argv[4:6] or (0, 0)))
X0, X1, Y0, Y1 = X0 + DX, X1 + DX, Y0 + DY, Y1 + DY
t = Path(src).read_text()
names = dict(re.findall(r'^\t\(net (\d+) "([^"]+)"\)', t, re.M))
n = 0


def keep(m):
    global n
    blk = m.group(0)
    net = re.search(r'\(net (?:(\d+)|"([^"]*)")\)', blk)
    if not net or (net.group(2) or names.get(net.group(1))) not in nets:
        return blk
    pts = [tuple(map(float, p)) for p in re.findall(r"\((?:start|end|at) ([-\d.]+) ([-\d.]+)", blk)]
    if any(X0 <= x <= X1 and Y0 <= y <= Y1 for x, y in pts):
        return blk
    n += 1
    return ""


t = re.sub(r"^\t\((?:segment|via)\n(?:\t\t[^\n]*\n)+?\t\)\n", keep, t, flags=re.M)
dst.parent.mkdir(parents=True, exist_ok=True)
dst.write_text(t)
print("removed", n)

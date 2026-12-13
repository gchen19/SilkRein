#!/usr/bin/env python3
"""SR-2995 — re-plan the escape of the six-via cluster (G2 G3 H2 H3 J2 J3)
on the fanout board: PA0 and PA4 leave west at rows F and E, PA1 diagonally
through J1's site, PA2 straight down; PA5 / PA6 keep the fanout's escape. Coordinates are bga100_stm32f103's U1
(columns 1-3 at x = 147.1975 / 147.9975 / 148.7975, rows E-J at 0.8 mm), the
field's west edge is x = 146.7975; every stub ends 0.5 mm outside it. Vias are
the Default class's 0.6 / 0.3 mm.

    python3 hand_escape.py <fanned.kicad_pcb> <out.kicad_pcb>
"""
import re, sys, uuid
src, dst = sys.argv[1], sys.argv[2]
t = open(src).read()
nid = {n: int(i) for i, n in re.findall(r'^\t\(net (\d+) "([^"]+)"\)', t, re.M)}
# drop the fanout's B.Cu escape tracks of PA4 and PA2 (their vias stay)
drop = {nid["PA4"], nid["PA2"]}
def keep(m):
    blk = m.group(0)
    n = int(re.search(r"\(net (\d+)\)", blk).group(1))
    return "" if n in drop else blk
t, k = re.subn(r"\t\(segment\n(?:\t\t[^\n]*\n)+?\t\)\n", keep, t)
X = {1: 147.1975, 2: 147.9975, 3: 148.7975}
Y = {"E": 80.36, "F": 81.16, "G": 81.96, "H": 82.76, "J": 83.56}
OUT = 146.3
def via(net, x, y):
    return (f'\t(via\n\t\t(at {x:.6f} {y:.6f})\n\t\t(size 0.6)\n\t\t(drill 0.3)\n'
            f'\t\t(layers "F.Cu" "B.Cu")\n\t\t(locked yes)\n\t\t(net {nid[net]})\n'
            f'\t\t(uuid "{uuid.uuid4()}")\n\t)\n')
def path(net, pts):
    return "".join(
        f'\t(segment\n\t\t(start {a[0]:.6f} {a[1]:.6f})\n\t\t(end {b[0]:.6f} {b[1]:.6f})\n'
        f'\t\t(width 0.2)\n\t\t(layer "B.Cu")\n\t\t(locked yes)\n\t\t(net {nid[net]})\n'
        f'\t\t(uuid "{uuid.uuid4()}")\n\t)\n' for a, b in zip(pts, pts[1:]))
add = (via("PA0", X[2], Y["G"]) + via("PA1", X[2], Y["H"])
       + path("PA0", [(X[2], Y["G"]), (X[2], Y["F"]), (OUT, Y["F"])])
       + path("PA4", [(X[3], Y["G"]), (X[3], Y["E"]), (OUT, Y["E"])])
       + path("PA1", [(X[2], Y["H"]), (X[1], Y["J"]), (OUT, Y["J"])])
       + path("PA2", [(X[2], Y["J"]), (X[2], 85.3)]))
last = t.rstrip().rfind(")")
open(dst, "w").write(t[:last] + add + t[last:])
print("segments matched", k, "nets", {n: nid[n] for n in ("PA0", "PA1", "PA2", "PA4")})

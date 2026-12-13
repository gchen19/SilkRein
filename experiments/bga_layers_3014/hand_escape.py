#!/usr/bin/env python3
"""SR-3014 — re-plan the escapes the fanout gets wrong on bga216_stm32f429_sdram
with In3 / In4 forbidden (F.Cu + B.Cu only), on the fanned board.

The fanout drops M2 (SD_NWE), N6 (SD_A7) and N9 (SD_DQ5): their via-in-pads
have no free exit once the neighbours' escapes are laid. The plan (all B.Cu,
0.2 mm, Default via 0.6 / 0.3, every stub ending 0.5 mm outside the field):

* west face, rows K-M: the col-2 gap between J2's and M2's vias holds three
  tracks and col 1 (one plane via, M1) four — SD_A5 (K3), SD_A6 (M6, now west
  along row M then up between K3 and PA0), PA0 (N3) and SD_NWE (M2) leave
  there, in that order top to bottom;
* south face, site P5: PA4 (kept) and SD_A7 (N6, diagonally to P5) — SD_A6
  used to take P5;
* east, the row-M band between the L-row vias and the N-row vias holds two
  tracks: SD_A9 (M8) and SD_DQ5 (N9). VCAP_1 (L11) used to take one; it now
  leaves north through K11 / K12 and east along y = 99.1, under SD_CLK's via.

Coordinates are this fixture's U1 (columns 1-15 at x = 157.92 + 0.8 k, rows
A-R at y = 92.9075 + 0.8 k; field edges x 157.52 / 169.52, y 104.5075).

    python3 hand_escape.py <fanned.kicad_pcb> <out.kicad_pcb> [dx dy]   # U1 moved by dx, dy (spaced build)
"""
import re
import sys
import uuid

src, dst = sys.argv[1], sys.argv[2]
DX, DY = (float(v) for v in (sys.argv[3:5] or (0, 0)))
t = open(src).read()
nid = {n: int(i) for i, n in re.findall(r'^\t\(net (\d+) "([^"]+)"\)', t, re.M)}
REPLAN = ("SD_A5", "SD_A6", "PA0", "SD_A9", "VCAP_1")   # escapes re-laid: drop the fanout's
drop = {nid[n] for n in REPLAN}


def keep(m):
    blk = m.group(0)
    n = re.search(r"\(net (\d+)\)", blk)
    return "" if n and int(n.group(1)) in drop else blk


t, k = re.subn(r"\t\(segment\n(?:\t\t[^\n]*\n)+?\t\)\n", keep, t)
W, E, S = 157.02, 170.02, 105.0075          # 0.5 mm outside the field


def via(net, x, y):
    return (f'\t(via\n\t\t(at {x + DX:.4f} {y + DY:.4f})\n\t\t(size 0.6)\n\t\t(drill 0.3)\n'
            f'\t\t(layers "F.Cu" "B.Cu")\n\t\t(locked yes)\n\t\t(net {nid[net]})\n'
            f'\t\t(uuid "{uuid.uuid4()}")\n\t)\n')


def path(net, pts):
    return "".join(
        f'\t(segment\n\t\t(start {a[0] + DX:.4f} {a[1] + DY:.4f})\n\t\t(end {b[0] + DX:.4f} {b[1] + DY:.4f})\n'
        f'\t\t(width 0.2)\n\t\t(layer "B.Cu")\n\t\t(locked yes)\n\t\t(net {nid[net]})\n'
        f'\t\t(uuid "{uuid.uuid4()}")\n\t)\n' for a, b in zip(pts, pts[1:]))


# KRT rounds PA4's stub end to 0.1 mm: 0.035 mm nearer SD_A7 on the moved build
A7X = 161.29 if DX or DY else 161.25
M2, N6, N9 = (158.72, 101.7075), (161.92, 102.5075), (164.32, 102.5075)
add = (via("SD_NWE", *M2) + via("SD_A7", *N6) + via("SD_DQ5", *N9)
       # west face, top to bottom
       + path("SD_A5", [(159.52, 100.1075), (158.62, 100.06), (W, 100.06)])
       # SD_A6 and PA0 step down together with a shallow slope (parallel 45-degree
       # jogs would bring them to 0.06 mm), so both are low enough by x = 158.45
       # for SD_NWE to rise past M1's plane via under them
       + path("SD_A6", [(161.92, 101.7075), (160.70, 101.7075), (159.70, 100.69),
                        (159.45, 100.69), (158.45, 100.42), (W, 100.42)])
       + path("PA0", [(159.52, 102.5075), (159.52, 101.06), (159.45, 101.06),
                      (158.45, 100.79), (W, 100.79)])
       + path("SD_NWE", [M2, (158.30, 101.15), (W, 101.15)])
       # south face, site P5 (PA4 keeps the fanout's lane at x = 160.895)
       + path("SD_A7", [N6, (A7X, 102.5075 + 161.92 - A7X), (A7X, S)])
       # east, the row-M band
       + path("SD_A9", [(163.52, 101.7075), (163.765, 101.4625), (E, 101.4625)])
       + path("SD_DQ5", [N9, (165.00, 101.8275), (E, 101.8275)])
       + path("VCAP_1", [(165.92, 100.9075), (166.52, 100.3075), (166.52, 99.10), (E, 99.10)]))
last = t.rstrip().rfind(")")
open(dst, "w").write(t[:last] + add + t[last:])
print("segments dropped from", REPLAN, "matched", k)

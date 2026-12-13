#!/usr/bin/env python
"""Re-route variant B's RF chain by hand, at the impedance-correct width.

Two separate reasons Freerouting cannot be left to do this:

1. `RF_ANT` is UNROUTABLE by the autorouter. The antenna keep-out exports to DSN
   as a blanket `(keepout ... tracks not_allowed)` and DSN has no per-net
   exception, so the router is barred from exactly the region the antenna feed
   must enter. The `.kicad_dru` rule DOES carry the exception
   (`insideArea('ANTENNA_KEEPOUT') && !(A.NetName == 'RF_ANT')`), so a
   hand-placed track there is legal and DRC-clean — the router just can't find it.

2. `RF_FEED` was routed at the WRONG WIDTH. The board declares
   `impedance_targets: [{net: RF_FEED, z0: 50, width_mm: 0.90}]`, but that width
   never reaches the autorouter — Freerouting used the 0.25 mm default track
   width. On this 0.6 mm 2-layer stackup 0.25 mm is roughly 116 ohm, and the feed
   is ~16 mm, about a quarter wave at 2.45 GHz in FR4, so the mismatch is real
   rather than academic.

So: drop whatever is on the two RF nets and redraw both at 0.90 mm, the 50 ohm
microstrip width for this stackup (IPC-2141A, eps_r 4.5, 35 um Cu).
"""
from __future__ import annotations

import math
import re
import sys
from pathlib import Path

RF_WIDTH_MM = 0.90
# Neck-down leaving U1's 0.65 mm-pitch ANT pad (see the taper note in route_rf).
NECK_WIDTH_MM = 0.30
NECK_LEN_MM = 1.20
LAYER = "F.Cu"
RF_NETS = ("RF_FEED", "RF_ANT")
# Idempotency marker: our segments all share this uuid prefix. A ";" comment
# is NOT usable here — KiCad s-expressions have no comment syntax and the
# board fails to load ("Failed to load board").
UUID_PREFIX = "a55e77a0-0000-4000-8000"


def _pad_world(pcb_text: str, ref: str, pad: str) -> tuple[float, float]:
    """Global (x, y) of a footprint pad, honouring the footprint's rotation."""
    for blk in re.split(r"\n\t\(footprint ", pcb_text)[1:]:
        if not re.search(rf'"{re.escape(ref)}"', blk):
            continue
        at = re.search(r"\(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\)", blk)
        fx, fy, frot = float(at.group(1)), float(at.group(2)), float(at.group(3) or 0)
        rad = math.radians(-frot)
        for pm in re.finditer(r'\(pad "(\w+)"', blk):
            if pm.group(1) != pad:
                continue
            seg = blk[pm.start():pm.start() + 700]
            a = re.search(r"\(at ([-\d.]+) ([-\d.]+)", seg)
            px, py = float(a.group(1)), float(a.group(2))
            return (fx + (px * math.cos(rad) - py * math.sin(rad)),
                    fy + (px * math.sin(rad) + py * math.cos(rad)))
    raise KeyError(f"{ref}.{pad} not found")


def _strip_net_segments(text: str, nets: tuple[str, ...]) -> tuple[str, int]:
    """Remove every top-level (segment ...) / (via ...) carrying one of `nets`."""
    out, idx, removed = [], 0, 0
    while True:
        m = re.search(r"\n\t\((?:segment|via)\b", text[idx:])
        if not m:
            out.append(text[idx:])
            break
        start = idx + m.start()
        out.append(text[idx:start])
        i, depth = start + 2, 0
        while i < len(text):
            if text[i] == "(":
                depth += 1
            elif text[i] == ")":
                depth -= 1
                if depth == 0:
                    i += 1
                    break
            i += 1
        blk = text[start:i]
        if any(f'(net "{n}")' in blk for n in nets):
            removed += 1
        else:
            out.append(blk)
        idx = i
    return "".join(out), removed


def _segment(x1, y1, x2, y2, net, uid, width: float = RF_WIDTH_MM) -> str:
    return (f"\t(segment\n\t\t(start {x1:.4f} {y1:.4f})\n\t\t(end {x2:.4f} {y2:.4f})\n"
            f'\t\t(width {width})\n\t\t(layer "{LAYER}")\n\t\t(net "{net}")\n'
            f'\t\t(uuid "{uid}")\n\t)')


def route_rf(pcb_path: Path | str) -> dict:
    p = Path(pcb_path)
    t = p.read_text()
    t, removed = _strip_net_segments(t, RF_NETS)

    pads = {k: _pad_world(t, *k.split(".")) for k in
            ("U1.6", "C10.1", "L1.1", "L1.2", "C11.1", "E1.1")}
    # RF_FEED: module ANT pad -> shunt C10 -> series L1. All three pads sit on
    # y = 8.90, so this is a straight run with nothing in the way.
    #
    # RF_ANT: series L1 -> shunt C11 -> antenna feed. NOT a straight run. Going
    # directly from C11.1 (22.50, 8.90) to E1.1 (17.00, 8.20) sweeps within
    # 0.70 mm of E1 pad 2 at (19.10, 8.20) — the antenna's GROUND pad — which DRC
    # caught as `shorting_items (RF_ANT and GND)` plus a 0.025 mm clearance error.
    # It also cannot climb over the pad: the radiating meander occupies
    # y[3.05, 8.45] directly above it. So the feed drops BELOW the pad row and
    # comes back up onto the feed point:
    #
    #     C11.1 --left--> (20.80, 8.90) --down--> (20.80, 9.90)
    #           --left--> (17.00, 9.90) --up----> E1.1 (17.00, 8.20)
    #
    # x = 20.80 for the descent (clears C11's own GND pad at x = 22.50, y = 9.96);
    # y = 9.90 for the run (1.70 mm below E1 pad 2, vs 0.75 pad radius + 0.45 track
    # half-width + 0.15 clearance = 1.35 needed).
    ant_path = [pads["L1.2"], pads["C11.1"],
                (20.80, pads["C11.1"][1]), (20.80, 9.90),
                (pads["E1.1"][0], 9.90), pads["E1.1"]]
    chains = {
        "RF_FEED": [pads["U1.6"], pads["C10.1"], pads["L1.1"]],
        "RF_ANT": ant_path,
    }
    body, n, length = [], 0, 0.0
    for net, pts in chains.items():
        first = True
        for a, b in zip(pts, pts[1:]):
            # keep the long run straight; jog only at the antenna pad
            if abs(a[1] - b[1]) > 1e-6 and abs(a[0] - b[0]) > 1e-6:
                knee = (b[0], a[1])
                legs = [(a, knee), (knee, b)]
            else:
                legs = [(a, b)]
            for s, e in legs:
                # NECK-DOWN at the module pad. U1's pads are on a 0.65 mm pitch:
                # ANT is pin 6 at y = 8.90 and pin 7 (GND) is 0.65 mm away at
                # y = 9.55. A 0.90 mm trace centred on the ANT pad spans
                # y[8.45, 9.35] and lands 0.025 mm from pin 7 — DRC error
                # "netclass 'Ground' clearance 0.1500 mm; actual 0.0250 mm".
                # You simply cannot leave a fine-pitch pad at the impedance
                # width, so the first NECK_LEN_MM runs narrow and then widens.
                # The taper is short relative to lambda so it is not a
                # meaningful impedance discontinuity at 2.45 GHz.
                if first and net == "RF_FEED":
                    dx, dy = e[0] - s[0], e[1] - s[1]
                    seg_len = math.hypot(dx, dy)
                    if seg_len > NECK_LEN_MM:
                        ux, uy = dx / seg_len, dy / seg_len
                        mid = (s[0] + ux * NECK_LEN_MM, s[1] + uy * NECK_LEN_MM)
                        body.append(_segment(s[0], s[1], mid[0], mid[1], net,
                                             f"a55e77a0-0000-4000-8000-{n:012d}",
                                             width=NECK_WIDTH_MM))
                        n += 1
                        s = mid
                first = False
                body.append(_segment(s[0], s[1], e[0], e[1], net,
                                     f"a55e77a0-0000-4000-8000-{n:012d}"))
                length += math.hypot(e[0] - s[0], e[1] - s[1])
                n += 1

    idx = t.rstrip().rfind("\n)")
    t = t[:idx] + "\n" + "\n".join(body) + t[idx:]
    p.write_text(t)
    return {"removed_router_segments": removed, "added": n,
            "width_mm": RF_WIDTH_MM, "total_len_mm": round(length, 2)}


if __name__ == "__main__":
    print(route_rf(sys.argv[1]))

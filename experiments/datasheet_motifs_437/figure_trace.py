"""Trace a datasheet typical-application figure into an IC body, its pins and
a netlist of the parts around it (stdlib only; run under ``python -I``).

Input: the vendor PDF, a page and a region (page points, y down). Output: JSON
with the IC body rectangle, each pin terminal (name, side, position), the
two-terminal parts (C, R, L) with their terminal nets and the value / refdes
text next to them, ground and port markers, and the nets.

What is read from the vector art (exact) and what from text (positions only):

* wires, plates, zigzags, inductor humps, junction dots, ground bars, port
  circles and arrows are ``pdftocairo -svg`` paths;
* paint order matters: ADI draws wires straight through a part or the IC and
  hides the piece with a later white stroke or the body's fill, so a wire is
  cut wherever a later shape of another colour covers it ("what you see");
* pin names, values, refdes and port names are ``pdftotext -bbox`` words,
  attached by distance. Nothing is read from raster.

    python -I figure_trace.py <pdf> <page> <x0> <y0> <x1> <y1> [pin names...]
"""
from __future__ import annotations

import itertools
import json
import math
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # -I drops the script dir

from svg_prims import Prim, Word, page_prims, page_words

TOL = 1.0          # pt: an endpoint this close to a segment touches it
# a value carries a unit or a k / M multiplier; a bare number ("5" of "5 V") is not one
_VALUE = re.compile(r"^(\d+x)?\d+(\.\d+)?([µμunpm]?[FH]|[kM]Ω?|Ω)$")


def _norm(name: str) -> str:
    return re.sub(r"[^A-Z0-9/]", "", name.upper())


# --- geometry ------------------------------------------------------------------

def _pt_seg_dist(p, a, b) -> float:
    (px, py), (ax, ay), (bx, by) = p, a, b
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    if L2 == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L2))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _in_poly(p, poly) -> bool:
    x, y = p
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            xin = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < xin:
                inside = not inside
    return inside


def _axis_aligned(a, b, eps=0.15) -> bool:
    return abs(a[0] - b[0]) < eps or abs(a[1] - b[1]) < eps


def _is_rect(prim: Prim) -> bool:
    pts = prim.subpaths[0]
    if len(pts) < 4:
        return False
    xs = sorted({round(x, 1) for x, _ in pts})
    ys = sorted({round(y, 1) for _, y in pts})
    return len(xs) == 2 and len(ys) == 2


def _segments(prim: Prim):
    for sp in prim.subpaths:
        for a, b in itertools.pairwise(sp):
            if math.hypot(b[0] - a[0], b[1] - a[1]) > 1e-3:
                yield a, b


# --- occlusion ---------------------------------------------------------------------

def _covers(occ: Prim, p) -> bool:
    if occ.filled and occ.fill not in ("none",):
        for sp in occ.subpaths:
            if len(sp) >= 3 and _in_poly(p, sp):
                return True
    if occ.stroked:
        half = occ.width / 2 + 0.05
        for a, b in _segments(occ):
            if _butt_dist(p, a, b) <= half:
                return True
    return False


def _butt_dist(p, a, b) -> float:
    """Distance from ``p`` to segment a-b as a butt-capped stroke sees it: inf
    past either end (an eraser stroke stops exactly at its ends)."""
    (px, py), (ax, ay), (bx, by) = p, a, b
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    if L2 == 0:
        return math.inf
    t = ((px - ax) * dx + (py - ay) * dy) / L2
    if t < -1e-6 or t > 1 + 1e-6:
        return math.inf
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _visible_runs(a, b, prim: Prim, occluders: list[Prim]):
    """Pieces of segment a-b not covered by a later shape of another colour."""
    L = math.hypot(b[0] - a[0], b[1] - a[1])
    n = max(2, int(L / 0.25))
    later = [o for o in occluders if o.order > prim.order and o is not prim]
    vis = []
    for k in range(n + 1):
        t = k / n
        p = (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
        vis.append(not any(_covers(o, p) for o in later))
    runs, start = [], None
    for k, v in enumerate(vis + [False]):
        if v and start is None:
            start = k
        elif not v and start is not None:
            if k - 1 > start:
                t0, t1 = start / n, (k - 1) / n
                runs.append(((a[0] + t0 * (b[0] - a[0]), a[1] + t0 * (b[1] - a[1])),
                             (a[0] + t1 * (b[0] - a[0]), a[1] + t1 * (b[1] - a[1]))))
            start = None
    return runs


# --- the trace ---------------------------------------------------------------------

class UF:
    def __init__(self):
        self.p = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        self.p[self.find(a)] = self.find(b)


def trace(pdf: str, page: int, region, pin_names: list[str]) -> dict:
    prims = page_prims(pdf, page, region)
    words = page_words(pdf, page, region)
    want = {_norm(n) for n in pin_names}

    # 1. IC body: the largest rectangle with pin-table names inside it
    def names_inside(pr):
        x0, y0, x1, y1 = pr.bbox
        return [w for w in words if x0 < w.cx < x1 and y0 < w.cy < y1 and _norm(w.text) in want]
    rects = [p for p in prims if _is_rect(p) and (p.filled or p.stroked)]
    body_prim = max((r for r in rects if len(names_inside(r)) >= 3),
                    key=lambda r: (r.bbox[2] - r.bbox[0]) * (r.bbox[3] - r.bbox[1]))
    bx0, by0, bx1, by1 = body_prim.bbox
    pin_words = names_inside(body_prim)
    title_words = [w.text for w in words if bx0 < w.cx < bx1 and by0 < w.cy < by1
                   and w not in pin_words]

    # 2. classify the rest
    dots, circles, arrows, glyphs, straight = [], [], [], [], []
    for p in prims:
        if p is body_prim:
            continue
        x0, y0, x1, y1 = p.bbox
        w, h = x1 - x0, y1 - y0
        small = max(w, h) < 6.5
        if p.curved and small and p.filled and p.fill != "rgb(100%, 100%, 100%)":
            dots.append(p)
        elif p.curved and small:
            circles.append(p)
        elif p.filled and not p.stroked and not p.curved and small and len(p.points) <= 5:
            arrows.append(p)
        elif p.stroked and (p.curved or any(not _axis_aligned(a, b) for a, b in _segments(p))):
            glyphs.append(p)
        elif p.stroked:
            straight.append(p)
    # TI strokes an outline round each junction dot: that circle is the dot
    dot_c = [((d.bbox[0] + d.bbox[2]) / 2, (d.bbox[1] + d.bbox[3]) / 2) for d in dots]
    circles = [c for c in circles if not any(
        math.hypot((c.bbox[0] + c.bbox[2]) / 2 - x, (c.bbox[1] + c.bbox[3]) / 2 - y) < 0.8
        for x, y in dot_c)]
    wire_colour = {}
    for p in straight:
        wire_colour[p.stroke] = wire_colour.get(p.stroke, 0) + 1
    ink = max(wire_colour, key=wire_colour.get)
    occluders = [p for p in prims if (p.filled and p.fill not in ("none", ink)) or
                 (p.stroked and p.stroke not in ("none", ink))]
    ink_straight = [p for p in straight if p.stroke == ink]

    # 3. visible straight pieces (wires, plates, ground bars) + arrows as stubs
    segs: list[tuple] = []
    for p in ink_straight:
        for a, b in _segments(p):
            for ra, rb in _visible_runs(a, b, p, occluders):
                segs.append((ra, rb))
    wire_ends = [e for s_ in segs for e in s_]
    for p in arrows:  # an arrow carries its wire up to the pin it points at
        x0, y0, x1, y1 = p.bbox
        cy, cx = (y0 + y1) / 2, (x0 + x1) / 2

        def fed(pt):
            return any(math.hypot(e[0] - pt[0], e[1] - pt[1]) < 1.2 for e in wire_ends)
        horizontal = fed((x0, cy)) or fed((x1, cy))
        segs.append(((x0, cy), (x1, cy)) if horizontal else ((cx, y0), (cx, y1)))
    arrow_ids = set(range(len(segs) - len(arrows), len(segs)))

    uf = UF()
    for i in range(len(segs)):
        uf.find(i)
    touched = {i: 0 for i in range(len(segs))}
    for i, (a, b) in enumerate(segs):
        for j, (c, d) in enumerate(segs):
            if i == j:
                continue
            for e in (a, b):
                if _pt_seg_dist(e, c, d) < TOL:
                    uf.union(i, j)
                    touched[j] += 1
    for dp in dots:  # a dot joins everything through it (crossings included)
        x0, y0, x1, y1 = dp.bbox
        c = ((x0 + x1) / 2, (y0 + y1) / 2)
        hit = [i for i, (a, b) in enumerate(segs) if _pt_seg_dist(c, a, b) < 1.5]
        for i in hit[1:]:
            uf.union(hit[0], i)

    def seg_len(i):
        (a, b) = segs[i]
        return math.hypot(b[0] - a[0], b[1] - a[1])

    def horiz(i):
        (a, b) = segs[i]
        return abs(a[1] - b[1]) < 0.15

    def touched_at_middle(i):
        (a, b) = segs[i]
        mid = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        for j, (c, d) in enumerate(segs):
            if j != i and any(math.hypot(e[0] - mid[0], e[1] - mid[1]) < 1.2 for e in (c, d)):
                return j
        return None

    # 4. ground glyphs: a touched short bar with a shorter parallel bar just past it
    short = [i for i in range(len(segs)) if 2.0 < seg_len(i) < 16 and i not in arrow_ids]
    gnd_bars, bars_used = set(), set()
    for i in short:
        lead = touched_at_middle(i)
        if lead is None:
            continue
        (a, b) = segs[i]
        for j in short:
            if j == i or horiz(i) != horiz(j):
                continue
            (c, d) = segs[j]
            off = (c[1] - a[1]) if horiz(i) else (c[0] - a[0])
            along_i = ((a[0] + b[0]) / 2) if horiz(i) else ((a[1] + b[1]) / 2)
            along_j = ((c[0] + d[0]) / 2) if horiz(j) else ((c[1] + d[1]) / 2)
            if (0.8 < abs(off) < 4.5 and abs(along_i - along_j) < 1.0
                    and seg_len(j) < seg_len(i) - 0.8 and touched_at_middle(j) is None):
                gnd_bars.add(i)
                bars_used.add(j)
    # 5. capacitors: two parallel, equal, centred plates, each fed at its middle
    caps, plate_used = [], set()
    for i in short:
        if i in gnd_bars or i in bars_used or i in plate_used:
            continue
        for j in short:
            if j <= i or j in plate_used or j in gnd_bars or j in bars_used:
                continue
            if horiz(i) != horiz(j) or abs(seg_len(i) - seg_len(j)) > 1.5:
                continue
            (a, b), (c, d) = segs[i], segs[j]
            mi = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            mj = ((c[0] + d[0]) / 2, (c[1] + d[1]) / 2)
            gap = abs(mi[1] - mj[1]) if horiz(i) else abs(mi[0] - mj[0])
            lateral = abs(mi[0] - mj[0]) if horiz(i) else abs(mi[1] - mj[1])
            li, lj = touched_at_middle(i), touched_at_middle(j)
            if 1.2 < gap < 9 and lateral < 1.0 and li is not None and lj is not None:
                caps.append((i, j, mi, mj))
                plate_used |= {i, j}
                break

    comps = []
    for k, (i, j, mi, mj) in enumerate(caps):
        comps.append({"kind": "C", "center": [(mi[0] + mj[0]) / 2, (mi[1] + mj[1]) / 2],
                      "axis": "v" if horiz(i) else "h",
                      "terminals": [{"pos": list(mi), "seg": i}, {"pos": list(mj), "seg": j}]})
    for g in glyphs:
        pts = g.points
        x0, y0, x1, y1 = g.bbox
        vertical = (y1 - y0) > (x1 - x0)
        ends = sorted(pts, key=lambda p: p[1] if vertical else p[0])
        t0, t1 = ends[0], ends[-1]
        terms = []
        for t in (t0, t1):
            best = min(range(len(segs)), key=lambda s: _pt_seg_dist(t, *segs[s]))
            terms.append({"pos": list(t), "seg": best if _pt_seg_dist(t, *segs[best]) < 1.6
                          else None})
        comps.append({"kind": "L" if g.curved else "R",
                      "center": [(x0 + x1) / 2, (y0 + y1) / 2],
                      "axis": "v" if vertical else "h", "terminals": terms})

    # 6. pins: a visible piece that ends on the body edge
    pins = []
    for i, (a, b) in enumerate(segs):
        for e, other in ((a, b), (b, a)):
            side = None
            if abs(e[0] - bx0) < TOL and by0 < e[1] < by1 and other[0] < e[0]:
                side = "left"
            elif abs(e[0] - bx1) < TOL and by0 < e[1] < by1 and other[0] > e[0]:
                side = "right"
            elif abs(e[1] - by0) < TOL and bx0 < e[0] < bx1 and other[1] < e[1]:
                side = "top"
            elif abs(e[1] - by1) < TOL and bx0 < e[0] < bx1 and other[1] > e[1]:
                side = "bottom"
            if side is None:
                continue
            if side in ("left", "right"):
                cands = [w for w in pin_words if abs(w.cy - e[1]) < 5]
                w = min(cands, key=lambda w: abs((w.x0 if side == "left" else w.x1) - e[0]),
                        default=None)
            else:
                cands = [w for w in pin_words if abs(w.cx - e[0]) < 12]
                w = min(cands, key=lambda w: abs(w.cy - e[1]), default=None)
            pins.append({"name": w.text if w else None, "side": side, "pos": list(e), "seg": i})
    named = {p["name"] for p in pins if p["name"]}
    for w in pin_words:
        if w.text not in named:
            # a pin name with no wire reaching it: side from where it sits
            d = {"left": w.x0 - bx0, "right": bx1 - w.x1, "top": w.y0 - by0, "bottom": by1 - w.y1}
            side = min(d, key=d.get)
            pins.append({"name": w.text, "side": side, "pos": [w.cx, w.cy], "seg": None,
                         "unwired": True})

    # 7. ports: open circles, arrows, and dangling wire ends with a name beside them
    ports = []
    for c in circles:
        x0, y0, x1, y1 = c.bbox
        cc = ((x0 + x1) / 2, (y0 + y1) / 2)
        best = min(range(len(segs)), key=lambda s: _pt_seg_dist(cc, *segs[s]))
        ports.append({"kind": "terminal", "pos": list(cc), "seg": best})
    for idx, p in zip(sorted(arrow_ids), arrows):
        ports.append({"kind": "arrow", "pos": list(segs[idx][0]), "seg": idx})

    # 8. nets
    net_of = {i: uf.find(i) for i in range(len(segs))}
    gnd_nets = {net_of[i] for i in gnd_bars}
    ids: dict = {}

    def nid(seg):
        if seg is None:
            return None
        root = net_of[seg]
        if root in gnd_nets:
            return "GND"
        return ids.setdefault(root, f"N{len(ids) + 1}")

    for p in pins:
        p["net"] = nid(p.pop("seg"))
    for c in comps:
        for t in c["terminals"]:
            t["net"] = nid(t.pop("seg"))
    for p in ports:
        p["net"] = nid(p.pop("seg"))

    # 9. labels: values / refdes beside each part, names beside ports
    free = [w for w in words if not (bx0 < w.cx < bx1 and by0 < w.cy < by1)]
    phrases = _phrases(free)
    for ph in phrases:
        if _VALUE.match(ph.text.replace(" ", "")) or re.match(r"^\d+x", ph.text):
            kind = "value"
        elif re.match(r"^[CRL][A-Z0-9]*$", ph.text) and len(ph.text) <= 6:
            kind = "refdes"
        else:
            continue
        cand = [c for c in comps if c["kind"] in ph.text[:1] or kind == "value"]
        if not cand:
            continue
        c = min(cand, key=lambda c: math.hypot(c["center"][0] - ph.cx, c["center"][1] - ph.cy))
        if math.hypot(c["center"][0] - ph.cx, c["center"][1] - ph.cy) < 30:
            c.setdefault(kind, []).append(ph.text)
    used_ports = set()
    for ph in phrases:
        if not re.match(r"^V?[A-Z]{2,}[A-Z0-9]*$", ph.text) or ph.text.startswith(("C", "R")):
            continue
        terms = [p for p in ports if p["kind"] == "terminal" and "name" not in p]
        if terms:
            t = min(terms, key=lambda p: math.hypot(p["pos"][0] - ph.cx, p["pos"][1] - ph.cy))
            if math.hypot(t["pos"][0] - ph.cx, t["pos"][1] - ph.cy) < 20:
                t["name"] = ph.text
                continue
        ends = []
        for i, (a, b) in enumerate(segs):
            for e in (a, b):
                ends.append((math.hypot(e[0] - ph.cx, e[1] - ph.cy), i, e))
        d, i, e = min(ends)
        if d < 14 and i not in used_ports:
            used_ports.add(i)
            ports.append({"kind": "name", "name": ph.text, "pos": list(e), "net": nid(i)})

    nets: dict[str, dict] = {}
    for p in pins:
        if p.get("net"):
            nets.setdefault(p["net"], {"pins": [], "terms": [], "ports": []})["pins"].append(p["name"])
    for k, c in enumerate(comps):
        c["id"] = f"{c['kind']}{k + 1}"
        for t_i, t in enumerate(c["terminals"]):
            if t["net"]:
                nets.setdefault(t["net"], {"pins": [], "terms": [], "ports": []})["terms"].append(
                    [c["id"], t_i])
    for p in ports:
        if p.get("net"):
            nets.setdefault(p["net"], {"pins": [], "terms": [], "ports": []})["ports"].append(
                p.get("name") or p["kind"])
    return {"pdf_page": page, "region": list(region), "body": [bx0, by0, bx1, by1],
            "title_words": title_words, "pins": pins, "components": comps, "ports": ports,
            "nets": nets}


def _phrases(words: list[Word]) -> list[Word]:
    """Join the pieces of one value on a baseline: a bare number and the unit
    after it (``8`` + ``µH``), a count and its value (``4x`` + ``22`` + ``µF``).
    Two complete values side by side (``0.1µF`` ``3.3µH``) stay apart."""
    unit = re.compile(r"^[µμunpmkM]?[FHΩ]$")
    bare = re.compile(r"^\d+(\.\d+)?$|^\d+x$")
    out: list[Word] = []
    for w in sorted(words, key=lambda w: w.x0):
        for k, o in enumerate(out):
            last = o.text.split(" ")[-1]
            if (abs(o.cy - w.cy) < 1.0 and 0 <= w.x0 - o.x1 < 6.0 and bare.match(last)
                    and (unit.match(w.text) or bare.match(w.text))):
                out[k] = Word(o.text + " " + w.text, o.x0, min(o.y0, w.y0), w.x1,
                              max(o.y1, w.y1))
                break
        else:
            out.append(Word(w.text, w.x0, w.y0, w.x1, w.y1))
    return out


if __name__ == "__main__":
    pdf, page = sys.argv[1], int(sys.argv[2])
    region = tuple(float(v) for v in sys.argv[3:7])
    names = sys.argv[7:]
    print(json.dumps(trace(pdf, page, region, names), indent=1))

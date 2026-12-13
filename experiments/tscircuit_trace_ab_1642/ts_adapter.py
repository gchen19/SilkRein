"""SR-1642 — run tscircuit/schematic-trace-solver on a sch_gd sheet with placement held fixed.

ctl.kicad_sch  ->  InputProblem JSON  ->  node run.ts  ->  wires/labels/glyphs  ->  ts.kicad_sch

Placement, symbols, fields and no-connects are copied verbatim from the control; every wire,
junction, net label and power symbol is stripped and replaced by the solver's output.
"""
from __future__ import annotations

import json
import os
import math
import re
import shutil
import subprocess
import uuid as _uuid
from collections import defaultdict
from pathlib import Path

from kicad_mcp.authoring.sch.obstacle_pool import Kind
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch_gd.verification.netlist import _run_cli_netlist, parse_kicad_netlist

UNIT_MM = 12.7  # tscircuit pin pitch is 0.2 units == KiCad's 2.54 mm
GRID = 1.27
STS = Path(os.environ.get("TS1642_STS", Path(__file__).resolve().parent / "sts"))  # schematic-trace-solver checkout

_GROUND = re.compile(r"(^|[^A-Z])(GND|VSS|VEE|AGND|DGND|PGND|SGND|GROUND)", re.I)
_RAIL = re.compile(r"^(\+|V(CC|DD|IN|BUS|BAT|SYS|OUT|REF|DDA|CCA|IO|CORE|3V3|5V|12V)|\d+V\d*|\+?\d+V)", re.I)


def is_ground(net: str) -> bool:
    return bool(_GROUND.search(net))


def is_rail(net: str) -> bool:
    return bool(_RAIL.match(net)) and not is_ground(net)


# ----------------------------------------------------------------------------- sch text blocks
def top_level_blocks(text: str) -> list[tuple[int, int, str]]:
    """(start, end, head) for every child of (kicad_sch ...) — tab-indented emitter format."""
    lines = text.split("\n")
    out, i = [], 0
    offs = [0]
    for ln in lines:
        offs.append(offs[-1] + len(ln) + 1)
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("\t(") and not ln.startswith("\t\t"):
            head = ln.strip()
            if head.endswith(")") and head.count("(") == head.count(")"):
                out.append((offs[i], offs[i + 1], head)); i += 1; continue
            j = i + 1
            while j < len(lines) and lines[j] != "\t)":
                j += 1
            block = "\n".join(lines[i:j + 1])
            out.append((offs[i], offs[j + 1], block)); i = j + 1; continue
        i += 1
    return out


def strip_routing(text: str) -> tuple[str, dict[str, str]]:
    """Remove wires/junctions/labels/power symbols. Returns (text, {net_value: power-symbol block template})."""
    templates: dict[str, str] = {}
    keep, cursor = [], 0
    for s, e, block in top_level_blocks(text):
        head = block.split("\n", 1)[0].strip()
        drop = False
        if head.startswith("(wire") or head.startswith("(junction") or head.startswith("(label"):
            drop = True
        elif head == "(symbol":
            m = re.search(r'\(lib_id "power:([^"]+)"\)', block)
            if m:
                drop = True
                if m.group(1) != "PWR_FLAG":
                    val = re.search(r'\(property "Value" "([^"]*)"', block).group(1)
                    templates.setdefault(val, block)
        if drop:
            keep.append(text[cursor:s]); cursor = e
    keep.append(text[cursor:])
    return "".join(keep), templates


# ----------------------------------------------------------------------------- problem
def _dir_from_body(tip, bbox) -> str:
    x0, y0, x1, y1 = bbox
    x, y = tip
    d = {"x-": x0 - x, "x+": x - x1, "y+": y0 - y, "y-": y - y1}  # KiCad y grows down; y+ is up
    best = max(d, key=d.get)
    if d[best] > -1e-6:
        return best
    # tip inside the body box: leave by the nearest edge
    inside = {"x-": x - x0, "x+": x1 - x, "y+": y - y0, "y-": y1 - y}
    return min(inside, key=inside.get)


def build_problem(sch: Path, max_pair_units: float) -> tuple[dict, dict]:
    pool = build_pool_from_sch(str(sch), drop_hidden_pin_names=True)
    bodies = {o.uuid: o for o in pool.iter_kind(Kind.BODY) if not (o.lib_id or o.name or "").startswith("power:")}
    tips_by_body: dict[str, list] = defaultdict(list)
    ref_of: dict[str, str] = {}
    orphan: dict[str, list] = defaultdict(list)
    for o in pool.iter_kind(Kind.PIN_TIP):
        bu = o.uuid.split("/pintip/")[0]
        if o.name.startswith("#"):
            continue
        if bu not in bodies:  # e.g. a multi-unit part's supply unit drawn with no body graphics
            orphan[bu].append(o)
        else:
            tips_by_body[bu].append(o)
        ref_of[bu] = o.name.rsplit(".", 1)[0]
    from types import SimpleNamespace
    for bu, tips in orphan.items():
        xs = [t.anchor[0] for t in tips]; ys = [t.anchor[1] for t in tips]
        cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        # a synthetic body: the tips' box shrunk toward its centre so every tip is outside it
        hw, hh = max((max(xs) - min(xs)) / 2 - 2.54, 1.27), max((max(ys) - min(ys)) / 2 - 2.54, 1.27)
        bodies[bu] = SimpleNamespace(bbox=(cx - hw, cy - hh, cx + hw, cy + hh), lib_id="", name="")
        tips_by_body[bu] = tips

    net_text, log, rc = _run_cli_netlist(sch)
    nets = parse_kicad_netlist(net_text)

    def U(x, y):  # mm (KiCad, y down) -> tscircuit units (y up)
        return x / UNIT_MM, -y / UNIT_MM

    chips, pin_xy_mm = [], {}
    for bu, body in bodies.items():
        tips = tips_by_body.get(bu)
        if not tips:
            continue
        bx0, by0, bx1, by1 = body.bbox
        xs = [bx0, bx1] + [t.anchor[0] for t in tips]
        ys = [by0, by1] + [t.anchor[1] for t in tips]
        X0, X1, Y0, Y1 = min(xs), max(xs), min(ys), max(ys)
        cx, cy = U((X0 + X1) / 2, (Y0 + Y1) / 2)
        pins = []
        for t in tips:
            px, py = U(*t.anchor)
            pins.append({"pinId": t.name, "x": px, "y": py, "_facingDirection": _dir_from_body(t.anchor, body.bbox)})
            pin_xy_mm[t.name] = (round(t.anchor[0], 4), round(t.anchor[1], 4))
        chips.append({"chipId": ref_of[bu], "center": {"x": cx, "y": cy},
                      "width": max((X1 - X0) / UNIT_MM, 1e-3), "height": max((Y1 - Y0) / UNIT_MM, 1e-3), "pins": pins})

    known = set(pin_xy_mm)
    net_conns, orient = [], {}
    for name, members in nets.items():
        pins = sorted(f"{r}.{p}" for r, p in members if not r.startswith("#") and f"{r}.{p}" in known)
        net = name.lstrip("/")
        if len(pins) < 1 or net.startswith("unconnected-"):
            continue
        if len(pins) == 1 and net.startswith("Net-("):
            continue
        w = (0.8 * len(net) * 1.27 + 1.27) / UNIT_MM
        net_conns.append({"netId": net, "pinIds": pins, "netLabelWidth": w, "isGround": is_ground(net) or None})
        orient[net] = ["y-"] if is_ground(net) else ["y+"] if is_rail(net) else ["x+", "x-", "y+", "y-"]
    for nc in net_conns:
        if nc["isGround"] is None:
            del nc["isGround"]

    texts = []
    for o in pool.iter_kind(Kind.FREE_TEXT):
        chip = None
        if "/prop/" in o.uuid:
            bu = o.uuid.split("/prop/")[0]
            if bu not in ref_of:
                continue
            chip = ref_of[bu]
        x0, y0, x1, y1 = o.bbox
        cx, cy = U((x0 + x1) / 2, (y0 + y1) / 2)
        texts.append({**({"chipId": chip} if chip else {}), "center": {"x": cx, "y": cy},
                      "width": (x1 - x0) / UNIT_MM, "height": (y1 - y0) / UNIT_MM,
                      "text": o.name.split("] ", 1)[-1]})

    problem = {"chips": chips, "directConnections": [], "netConnections": net_conns,
               "textBoxes": texts, "availableNetLabelOrientations": orient,
               "maxMspPairDistance": max_pair_units}
    net_of_pin = {pid: nc["netId"] for nc in net_conns for pid in nc["pinIds"]}
    return problem, {"pin_xy_mm": pin_xy_mm, "nets": nets, "net_of_pin": net_of_pin}


# ----------------------------------------------------------------------------- emit
def _u() -> str:
    return str(_uuid.uuid4())


def _snap(v: float, keep: set[float]) -> float:
    r = round(v, 4)
    if r in keep:
        return r
    return round(round(v / GRID) * GRID, 4)


def emit(ctl: Path, out: Path, solution: dict, meta: dict, *, snap: bool = True) -> dict:
    text = ctl.read_text()
    body, templates = strip_routing(text)
    pin_xy = meta["pin_xy_mm"]
    keep_x = {x for x, _ in pin_xy.values()}
    keep_y = {y for _, y in pin_xy.values()}

    # one raw-coordinate -> snapped-coordinate map per axis, shared by traces AND label anchors,
    # so an anchor that sits on a trace lands on the same snapped wire
    xmap: dict[float, float] = {}
    ymap: dict[float, float] = {}
    for t in solution["traces"]:
        for p in t["path"]:
            rx, ry = round(p["x"] * UNIT_MM, 6), round(-p["y"] * UNIT_MM, 6)
            xmap.setdefault(rx, _snap(rx, keep_x) if snap else round(rx, 4))
            ymap.setdefault(ry, _snap(ry, keep_y) if snap else round(ry, 4))

    def _lookup(m, v, keep):
        r = round(v, 6)
        if r in m:
            return m[r]
        for k in m:  # tolerate float noise between trace and anchor
            if abs(k - r) < 1e-4:
                return m[k]
        return _snap(v, keep) if snap else round(v, 4)

    def MM(p):
        x, y = p["x"] * UNIT_MM, -p["y"] * UNIT_MM
        return (_lookup(xmap, x, keep_x), _lookup(ymap, y, keep_y))

    net_of_pin = meta["net_of_pin"]

    def net_key(item):  # the solver sometimes reports its internal connectivity id; key by the pins' net
        for pid in item.get("pins") or []:
            if pid in net_of_pin:
                return net_of_pin[pid]
        return item["net"]

    for t in solution["traces"]:
        t["net"] = net_key(t)
    for lab in solution["labels"]:
        lab["net"] = net_key(lab)

    segs_by_net: dict[str, list] = defaultdict(list)
    for t in solution["traces"]:
        pts = [MM(p) for p in t["path"]]
        clean = [pts[0]]
        for q in pts[1:]:
            if q != clean[-1]:
                clean.append(q)
        for a, b in zip(clean, clean[1:]):
            if a[0] != b[0] and a[1] != b[1]:  # snapping broke orthogonality: split with an elbow
                mid = (b[0], a[1])
                segs_by_net[t["net"]] += [(a, mid), (mid, b)]
            else:
                segs_by_net[t["net"]].append((a, b))

    # tscircuit parks a port-only label a short gap off its pin and its renderer draws that gap as
    # connected; KiCad needs the stub drawn. Add pin->anchor stubs for anchors not on a wire/pin.
    def _on_any(p, segs):
        return any((a[0] == b[0] == p[0] and min(a[1], b[1]) - 1e-6 <= p[1] <= max(a[1], b[1]) + 1e-6) or
                   (a[1] == b[1] == p[1] and min(a[0], b[0]) - 1e-6 <= p[0] <= max(a[0], b[0]) + 1e-6)
                   for a, b in segs)
    n_stub = 0
    for lab in solution["labels"]:
        anc = MM(lab["anchor"])
        net = lab["net"]
        if _on_any(anc, segs_by_net.get(net, [])):
            continue
        cand = [pin_xy[pid] for pid in lab.get("pins") or [] if pid in pin_xy]
        if not cand or anc in cand:
            continue
        px, py = min(cand, key=lambda q: abs(q[0] - anc[0]) + abs(q[1] - anc[1]))
        if px == anc[0] or py == anc[1]:
            segs_by_net[net].append(((px, py), anc))
        else:
            segs_by_net[net] += [((px, py), (anc[0], py)), ((anc[0], py), anc)]
        n_stub += 1

    # a symbol pin (power glyph) only connects at a wire END in KiCad: split wires at every anchor
    anchors_by_net: dict[str, set] = defaultdict(set)
    for lab in solution["labels"]:
        anchors_by_net[lab["net"]].add(MM(lab["anchor"]))
    for net, pts in anchors_by_net.items():
        segs = segs_by_net.get(net, [])
        for p in pts:
            nxt = []
            for a, b in segs:
                inside = p not in (a, b) and (
                    (a[0] == b[0] == p[0] and min(a[1], b[1]) < p[1] < max(a[1], b[1])) or
                    (a[1] == b[1] == p[1] and min(a[0], b[0]) < p[0] < max(a[0], b[0])))
                nxt += [(a, p), (p, b)] if inside else [(a, b)]
            segs = nxt
        if net in segs_by_net:
            segs_by_net[net] = segs

    parts: list[str] = []
    n_wires = 0
    for net, segs in segs_by_net.items():
        seen = set()
        for a, b in segs:
            k = (min(a, b), max(a, b))
            if k in seen:
                continue
            seen.add(k); n_wires += 1
            parts.append(f'\t(wire\n\t\t(pts (xy {a[0]:.4f} {a[1]:.4f}) (xy {b[0]:.4f} {b[1]:.4f}))\n'
                         f'\t\t(stroke (width 0) (type default))\n\t\t(uuid "{_u()}")\n\t)')
    # junctions: >=3 wire ends meet, or a wire end lands inside another wire of the same net
    n_junc = 0
    for net, segs in segs_by_net.items():
        ends = defaultdict(int)
        for a, b in segs:
            ends[a] += 1; ends[b] += 1
        for p, c in ends.items():
            interior = sum(1 for a, b in segs if p not in (a, b) and (
                (a[0] == b[0] == p[0] and min(a[1], b[1]) < p[1] < max(a[1], b[1])) or
                (a[1] == b[1] == p[1] and min(a[0], b[0]) < p[0] < max(a[0], b[0]))))
            if c + 2 * interior >= 3:
                n_junc += 1
                parts.append(f'\t(junction\n\t\t(at {p[0]:.4f} {p[1]:.4f})\n\t\t(diameter 0)\n\t\t(color 0 0 0 0)\n\t\t(uuid "{_u()}")\n\t)')

    n_lab = n_glyph = n_forced = 0
    pwr_idx = 900
    for lab in solution["labels"]:
        net = lab["net"]
        ax, ay = MM(lab["anchor"])
        o = lab["orientation"]
        tmpl = templates.get(net)
        # a net the control drew with a power glyph is a GLOBAL name (hidden power pins join on it):
        # it must stay a glyph whatever side the solver chose, or connectivity changes
        if tmpl:
            if not ((is_ground(net) and o == "y-") or (not is_ground(net) and o == "y+")):
                n_forced += 1
            m = re.search(r"\(at ([\d.\-]+) ([\d.\-]+) (\d+)\)", tmpl)
            dx, dy = ax - float(m.group(1)), ay - float(m.group(2))
            blk = re.sub(r"\(at ([\d.\-]+) ([\d.\-]+) (\d+)\)",
                         lambda mm: f"(at {float(mm.group(1)) + dx:.4f} {float(mm.group(2)) + dy:.4f} {mm.group(3)})", tmpl)
            blk = re.sub(r'\(uuid "[^"]+"\)', lambda _: f'(uuid "{_u()}")', blk)
            pwr_idx += 1
            blk = re.sub(r'"#PWR[^"]*"', f'"#PWR{pwr_idx}"', blk)
            parts.append(blk); n_glyph += 1
            continue
        ang, just = {"x+": (0, "left"), "x-": (180, "right"), "y+": (90, "left"), "y-": (270, "right")}[o]
        esc = net.replace('"', '\\"')
        parts.append(f'\t(label "{esc}"\n\t\t(at {ax:.4f} {ay:.4f} {ang})\n'
                     f'\t\t(effects (font (size 1.27 1.27)) (justify {just}))\n\t\t(uuid "{_u()}")\n\t)')
        n_lab += 1

    idx = body.rfind("\t(sheet_instances")
    if idx < 0:
        idx = body.rstrip().rfind(")")
    out.write_text(body[:idx] + "\n".join(parts) + "\n" + body[idx:])
    return {"wires": n_wires, "junctions": n_junc, "labels": n_lab, "glyphs": n_glyph, "glyph_side_forced": n_forced, "label_stubs": n_stub}


def run_solver(problem: dict, work: Path) -> dict:
    pj, sj = work / "problem.json", work / "solution.json"
    pj.write_text(json.dumps(problem))
    r = subprocess.run(["npx", "--yes", "tsx", "run.ts", str(pj), str(sj)], cwd=STS,
                       capture_output=True, text=True, timeout=600)
    if not sj.exists():
        return {"traces": [], "labels": [], "error": (r.stderr or r.stdout)[-2000:], "solved": False}
    return json.loads(sj.read_text())

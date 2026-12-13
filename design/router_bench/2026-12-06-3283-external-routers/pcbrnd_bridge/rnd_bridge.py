"""KiCad 10 board <-> pcb-rnd 3.1.4 bridge, for benching pcb-rnd's routers.

pcb-rnd's io_kicad reads only the KiCad 5-era s-expr (`version 20171130`), so
the pre-route board is DOWNGRADED to a minimal legacy board (outline, footprints
with pads + nets, the pre-stamped fixed copper), pcb-rnd routes it in batch
mode, its output is saved as kicad s-expr, and the NEW tracks/vias it laid are
injected back into a copy of the ORIGINAL KiCad 10 board (zones, rules, every
other KiCad-10 construct untouched). Grading is the bench's own.
"""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import time
import uuid
from pathlib import Path

RND = Path(os.environ.get("PCB_RND_HOME", Path.home() / ".local/opt/pcb-rnd"))

# ---------------------------------------------------------------- s-expr

_TOK = re.compile(r'\s*(?:(\()|(\))|"((?:[^"\\]|\\.)*)"|([^\s()"]+))')


def parse(text: str):
    stack, cur = [], []
    pos = 0
    n = len(text)
    while pos < n:
        m = _TOK.match(text, pos)
        if not m:
            break
        pos = m.end()
        if m.group(1):
            stack.append(cur)
            cur = []
        elif m.group(2):
            done = cur
            cur = stack.pop()
            cur.append(done)
        elif m.group(3) is not None:
            cur.append(("Q", m.group(3)))
        elif m.group(4) is not None:
            cur.append(m.group(4))
    return cur[0]


def s(x):
    return x[1] if isinstance(x, tuple) else x


def kids(node, tag):
    return [c for c in node if isinstance(c, list) and c and c[0] == tag]


def kid(node, tag):
    k = kids(node, tag)
    return k[0] if k else None


def q(v: str) -> str:
    return '"' + str(v).replace('"', "'") + '"'


# ---------------------------------------------------------------- board model

def load_rules(pro: Path) -> dict:
    d = json.loads(pro.read_text())
    classes = d.get("net_settings", {}).get("classes", [])
    default = next((c for c in classes if c.get("name") == "Default"), classes[0] if classes else {})
    rules = d.get("board", {}).get("design_settings", {}).get("rules", {})
    clr = max([c.get("clearance", 0.2) for c in classes] + [rules.get("min_clearance", 0)])
    return {
        "track": max(default.get("track_width", 0.25), rules.get("min_track_width", 0)),
        "clearance": clr,
        "via_dia": max(default.get("via_diameter", 0.6), rules.get("min_via_diameter", 0)),
        "via_drill": max(default.get("via_drill", 0.3), rules.get("min_through_hole_diameter", 0)),
        # copper-to-hole clearance is a KiCad rule pcb-rnd does not model;
        # recorded so the report can say so
        "hole_clearance": rules.get("min_hole_clearance", 0.25),
    }


def copper_layers(root) -> list[tuple[str, str]]:
    """[(name, type)] in stack order F.Cu, In1.., B.Cu."""
    lay = kid(root, "layers")
    out = []
    for e in lay[1:]:
        name, typ = s(e[1]), s(e[2])
        if name.endswith(".Cu"):
            out.append((name, typ))

    def order(nt):
        n = nt[0]
        if n == "F.Cu":
            return 0
        if n == "B.Cu":
            return 999
        return int(re.sub(r"\D", "", n) or 0)
    return sorted(out, key=order)


# ---------------------------------------------------------------- downgrade

LEGACY_NUM = {"F.Cu": 0, "B.Cu": 31}


def _legacy_layer_num(name: str) -> int:
    if name in LEGACY_NUM:
        return LEGACY_NUM[name]
    return int(re.sub(r"\D", "", name))


def downgrade(pre: Path, route_nets: list[str] | None, routable: list[str], pad_clr: float | None = None) -> tuple[str, dict]:
    """Return (legacy_text, meta). ``routable`` = copper layer names the router
    may use; other copper layers are not emitted at all (their pads' copper on
    those layers is irrelevant to an SMD/THT route on the others)."""
    root = parse(pre.read_text())
    nets = {}
    for n in kids(root, "net"):
        nets[int(s(n[1]))] = s(n[2])
    keep_net = (lambda name: True) if not route_nets else (lambda name: name in set(route_nets))
    # renumber: only routed nets get a number; everything else is net 0 (an obstacle)
    names = [nm for i, nm in sorted(nets.items()) if i and keep_net(nm)]
    newnum = {nm: i + 1 for i, nm in enumerate(names)}

    def nref(node):
        nn = kid(node, "net")
        if not nn:
            return 0, ""
        name = s(nn[2]) if len(nn) > 2 else nets.get(int(s(nn[1])), "")
        if len(nn) == 2:
            name = nets.get(int(s(nn[1])), "")
        k = newnum.get(name, 0)
        return k, (name if k else "")

    L = []
    L.append("(kicad_pcb (version 20171130) (host pcbnew 5.1.9)")
    L.append("  (general (thickness 1.6))")
    L.append("  (page A4)")
    L.append("  (layers")
    for name in routable:
        L.append(f"    ({_legacy_layer_num(name)} {name} signal)")
    L.append("    (32 B.Adhes user) (33 F.Adhes user) (34 B.Paste user) (35 F.Paste user)")
    L.append("    (36 B.SilkS user) (37 F.SilkS user) (38 B.Mask user) (39 F.Mask user)")
    L.append("    (44 Edge.Cuts user)")
    L.append("  )")
    L.append("  (net 0 \"\")")
    for nm, i in newnum.items():
        L.append(f"  (net {i} {q(nm)})")
    # outline
    for g in kids(root, "gr_rect"):
        if s(kid(g, "layer")[1]) != "Edge.Cuts":
            continue
        (x0, y0), (x1, y1) = [(float(s(kid(g, t)[1])), float(s(kid(g, t)[2]))) for t in ("start", "end")]
        for a, b in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))):
            L.append(f"  (gr_line (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (layer Edge.Cuts) (width 0.1))")
    for g in kids(root, "gr_line") + kids(root, "gr_arc"):
        if s(kid(g, "layer")[1]) != "Edge.Cuts":
            continue
        st, en = kid(g, "start"), kid(g, "end")
        L.append(f"  (gr_line (start {s(st[1])} {s(st[2])}) (end {s(en[1])} {s(en[2])}) (layer Edge.Cuts) (width 0.1))")
    for g in kids(root, "gr_poly"):
        if s(kid(g, "layer")[1]) != "Edge.Cuts":
            continue
        pts = [(s(p[1]), s(p[2])) for p in kid(g, "pts")[1:] if p[0] == "xy"]
        for a, b in zip(pts, pts[1:] + pts[:1]):
            L.append(f"  (gr_line (start {a[0]} {a[1]}) (end {b[0]} {b[1]}) (layer Edge.Cuts) (width 0.1))")
    # footprints
    rset = set(routable)
    for fp in kids(root, "footprint"):
        at = kid(fp, "at")
        fx, fy = s(at[1]), s(at[2])
        frot = s(at[3]) if len(at) > 3 else "0"
        side = s(kid(fp, "layer")[1])
        ref = "?"
        for p in kids(fp, "property"):
            if s(p[1]) == "Reference":
                ref = s(p[2])
        L.append(f"  (module {q(s(fp[1]).replace(':', '_'))} (layer {side}) (tedit 0) (at {fx} {fy} {frot})")
        L.append(f"    (fp_text reference {q(ref)} (at 0 0) (layer {'F' if side == 'F.Cu' else 'B'}.Fab) hide"
                 " (effects (font (size 1 1) (thickness 0.15))))")
        L.append(f"    (fp_text value {q(ref)} (at 0 0) (layer {'F' if side == 'F.Cu' else 'B'}.Fab) hide"
                 " (effects (font (size 1 1) (thickness 0.15))))")
        for pad in kids(fp, "pad"):
            num, kind, shape = s(pad[1]), s(pad[2]), s(pad[3])
            pat = kid(pad, "at")
            prot = s(pat[3]) if len(pat) > 3 else ""
            size = kid(pad, "size")
            lays = [s(x) for x in kid(pad, "layers")[1:]]
            if kind in ("thru_hole", "np_thru_hole"):
                cu = [l for l in routable] if any(l.startswith("*") for l in lays) else [l for l in lays if l in rset]
                lay_s = " ".join(cu + ["*.Mask"]) if any(l.startswith("*") for l in lays) else " ".join(cu)
                lay_s = "*.Cu *.Mask" if any(l == "*.Cu" for l in lays) else lay_s
            else:
                cu = [l for l in lays if l in rset]
                if not cu:
                    continue
                lay_s = " ".join(cu + [l for l in lays if not l.endswith(".Cu")])
            if shape == "custom":
                shape = "rect"
            if shape == "roundrect":
                shape_s = "roundrect"
            else:
                shape_s = shape
            extra = ""
            rr = kid(pad, "roundrect_rratio")
            if shape == "roundrect":
                extra += f" (roundrect_rratio {s(rr[1]) if rr else 0.25})"
            dr = kid(pad, "drill")
            drill_s = ""
            if dr:
                if s(dr[1]) == "oval":
                    drill_s = f" (drill oval {s(dr[2])} {s(dr[3]) if len(dr) > 3 and not isinstance(dr[3], list) else s(dr[2])})"
                else:
                    drill_s = f" (drill {s(dr[1])})"
            k, nm = nref(pad)
            net_s = f" (net {k} {q(nm)})" if k else ""
            num_s = q(num)
            clr_s = f" (clearance {pad_clr})" if pad_clr else ""
            L.append(f"    (pad {num_s} {kind} {shape_s} (at {s(pat[1])} {s(pat[2])}"
                     f"{(' ' + prot) if prot else ''}) (size {s(size[1])} {s(size[2])}){drill_s}"
                     f" (layers {lay_s}){extra}{net_s}{clr_s})")
        L.append("  )")
    # fixed copper already on the board (stamped escapes / return vias)
    fixed = {"segments": 0, "vias": 0}
    for seg in kids(root, "segment"):
        lay = s(kid(seg, "layer")[1])
        if lay not in rset:
            continue
        k, _ = nref(seg)
        st, en, w = kid(seg, "start"), kid(seg, "end"), kid(seg, "width")
        L.append(f"  (segment (start {s(st[1])} {s(st[2])}) (end {s(en[1])} {s(en[2])}) (width {s(w[1])})"
                 f" (layer {lay}) (net {k}))")
        fixed["segments"] += 1
    for v in kids(root, "via"):
        at, size, drill = kid(v, "at"), kid(v, "size"), kid(v, "drill")
        k, _ = nref(v)
        L.append(f"  (via (at {s(at[1])} {s(at[2])}) (size {s(size[1])}) (drill {s(drill[1])})"
                 f" (layers {routable[0]} {routable[-1]}) (net {k}))")
        fixed["vias"] += 1
    L.append(")")
    meta = {"nets": newnum, "fixed": fixed, "routable": routable,
            "n_footprints": len(kids(root, "footprint"))}
    return "\n".join(L) + "\n", meta


# ---------------------------------------------------------------- run pcb-rnd

def run_rnd(legacy: Path, out: Path, router_actions: list[str], timeout_s: float, log: Path) -> dict:
    legacy, out = Path(legacy).resolve(), Path(out).resolve()
    env = dict(os.environ, LD_LIBRARY_PATH=str(RND / "usr/lib"),
               PATH=str(RND / "usr/bin") + os.pathsep + os.environ.get("PATH", ""))
    acts = list(router_actions) + [f"SaveTo(LayoutAs, {out}, kicad)"]
    t0 = time.time()
    import signal
    p = subprocess.Popen([str(RND / "usr/bin/pcb-rnd"), "--gui", "batch", str(legacy)],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, env=env, cwd=legacy.parent, start_new_session=True)
    try:
        txt, _ = p.communicate("\n".join(acts) + "\n", timeout=timeout_s)
        rc = p.returncode
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)       # route-rnd is a grandchild
        txt, _ = p.communicate()
        rc = "timeout"
    log.write_text(txt)
    return {"rc": rc, "secs": round(time.time() - t0, 1), "saved": out.exists()}


# ---------------------------------------------------------------- extract + inject

def _rkey(x):
    return round(float(x), 3)


def extract(out_kicad: Path, legacy_text: str):
    """New segments/vias in the pcb-rnd output that were not in the input."""
    oroot = parse(out_kicad.read_text())
    iroot = parse(legacy_text)
    onets = {int(s(n[1])): s(n[2]) for n in kids(oroot, "net") if len(n) > 2}
    olayers = {}
    for e in kid(oroot, "layers")[1:]:
        olayers[s(e[1])] = s(e[1])

    def segkeys(root):
        ks = set()
        for sg in kids(root, "segment"):
            st, en = kid(sg, "start"), kid(sg, "end")
            a = (_rkey(s(st[1])), _rkey(s(st[2])))
            b = (_rkey(s(en[1])), _rkey(s(en[2])))
            ks.add(tuple(sorted([a, b])))
        return ks

    def viakeys(root):
        return {(_rkey(s(kid(v, "at")[1])), _rkey(s(kid(v, "at")[2]))) for v in kids(root, "via")}

    old_s, old_v = segkeys(iroot), viakeys(iroot)
    segs, vias = [], []
    for sg in kids(oroot, "segment"):
        st, en = kid(sg, "start"), kid(sg, "end")
        a = (_rkey(s(st[1])), _rkey(s(st[2])))
        b = (_rkey(s(en[1])), _rkey(s(en[2])))
        if tuple(sorted([a, b])) in old_s or a == b:
            continue
        nn = kid(sg, "net")
        segs.append({"a": a, "b": b, "w": float(s(kid(sg, "width")[1])),
                     "layer": s(kid(sg, "layer")[1]),
                     "net": onets.get(int(s(nn[1])), "") if nn else ""})
    for v in kids(oroot, "via"):
        at = kid(v, "at")
        k = (_rkey(s(at[1])), _rkey(s(at[2])))
        if k in old_v:
            continue
        nn = kid(v, "net")
        vias.append({"at": k, "size": float(s(kid(v, "size")[1])),
                     "drill": float(s(kid(v, "drill")[1])),
                     "net": onets.get(int(s(nn[1])), "") if nn else ""})
    return segs, vias


def pad_offset_check(out_kicad: Path, pre: Path) -> float | None:
    """Max |delta| between a footprint's (at) in pre and in pcb-rnd's output,
    matched by order — a coordinate-frame sanity check."""
    o = parse(out_kicad.read_text())
    p = parse(pre.read_text())
    omods = kids(o, "module") + kids(o, "footprint")
    pmods = kids(p, "footprint")
    if not omods or len(omods) != len(pmods):
        return None
    pts_o = sorted((round(float(s(kid(m, "at")[1])), 2), round(float(s(kid(m, "at")[2])), 2)) for m in omods)
    pts_p = sorted((round(float(s(kid(m, "at")[1])), 2), round(float(s(kid(m, "at")[2])), 2)) for m in pmods)
    return max(max(abs(a[0] - b[0]), abs(a[1] - b[1])) for a, b in zip(pts_o, pts_p))


def map_layer(name: str, routable: list[str]) -> str:
    """pcb-rnd's kicad writer names inner layers Inner<n>.Cu; map by position."""
    if name in ("F.Cu", "B.Cu"):
        return name
    m = re.match(r"(?:Inner|In)(\d+)\.Cu", name)
    if m:
        return f"In{int(m.group(1))}.Cu"
    return name


def inject(pre: Path, routed: Path, segs, vias, routable: list[str]) -> dict:
    text = pre.read_text()
    root = parse(text)
    netnum = {s(n[2]): int(s(n[1])) for n in kids(root, "net")}
    lines = []
    unknown = 0
    for sg in segs:
        n = netnum.get(sg["net"], 0)
        if sg["net"] and sg["net"] not in netnum:
            unknown += 1
        lines.append(
            f'\t(segment\n\t\t(start {sg["a"][0]} {sg["a"][1]})\n\t\t(end {sg["b"][0]} {sg["b"][1]})\n'
            f'\t\t(width {sg["w"]})\n\t\t(layer "{map_layer(sg["layer"], routable)}")\n\t\t(net {n})\n'
            f'\t\t(uuid "{uuid.uuid4()}")\n\t)')
    for v in vias:
        n = netnum.get(v["net"], 0)
        lines.append(
            f'\t(via\n\t\t(at {v["at"][0]} {v["at"][1]})\n\t\t(size {v["size"]})\n\t\t(drill {v["drill"]})\n'
            f'\t\t(layers "{routable[0]}" "{routable[-1]}")\n\t\t(net {n})\n\t\t(uuid "{uuid.uuid4()}")\n\t)')
    idx = text.rstrip().rfind(")")
    routed.write_text(text[:idx] + "\n".join(lines) + "\n)\n")
    nonet = sum(1 for x in segs + vias if not x["net"])
    return {"new_segments": len(segs), "new_vias": len(vias), "no_net_items": nonet,
            "unknown_net_items": unknown,
            "track_mm_new": round(sum(math.dist(x["a"], x["b"]) for x in segs), 2)}


# ---------------------------------------------------------------- DSN extraction (nets + arcs)

def _fp_positions(pre_root) -> dict[str, tuple[float, float]]:
    out = {}
    for fp in kids(pre_root, "footprint"):
        ref = next((s(p[2]) for p in kids(fp, "property") if s(p[1]) == "Reference"), None)
        at = kid(fp, "at")
        if ref:
            out[ref] = (float(s(at[1])), float(s(at[2])))
    return out


def extract_dsn(dsn: Path, pre: Path, routable: list[str]):
    """Wires/vias from pcb-rnd's DSN writer (it names the net of every wire),
    mapped back into the KiCad frame by fitting x'=x+dx, y'=c-y on the
    component placements. Returns (segs, arcs, vias, frame)."""
    root = parse(re.sub(r'\(string_quote\s+"\s*\)', '', dsn.read_text()))
    pre_root = parse(pre.read_text())
    fps = _fp_positions(pre_root)
    pairs = []
    for comp in kids(kid(root, "placement"), "component"):
        for pl in kids(comp, "place"):
            ref = s(pl[1])
            if ref in fps:
                pairs.append(((float(s(pl[2])), float(s(pl[3]))), fps[ref]))
    if not pairs:
        raise RuntimeError("no placement pairs to fit the DSN frame")
    dx = sum(k[0] - d[0] for d, k in pairs) / len(pairs)
    flip = sum(abs((k[1] + d[1]) - (pairs[0][1][1] + pairs[0][0][1])) for d, k in pairs) < \
        sum(abs((k[1] - d[1]) - (pairs[0][1][1] - pairs[0][0][1])) for d, k in pairs)
    c = sum((k[1] + d[1]) if flip else (k[1] - d[1]) for d, k in pairs) / len(pairs)
    resid = max(max(abs(d[0] + dx - k[0]), abs(((c - d[1]) if flip else (d[1] + c)) - k[1])) for d, k in pairs)

    def X(x, y):
        x, y = float(x), float(y)
        return (round(x + dx, 4), round((c - y) if flip else (y + c), 4))

    struct = kid(root, "structure")
    dlayers = [s(l[1]) for l in kids(struct, "layer")]
    lmap = {}
    for i, name in enumerate(dlayers):
        lmap[name] = routable[i] if i < len(routable) else name
    segs, arcs, vias = [], [], []
    wiring = kid(root, "wiring") or []
    for w in kids(wiring, "wire"):
        nn = kid(w, "net")
        net = s(nn[1]) if nn else ""
        path = kid(w, "path")
        qarc = kid(w, "qarc")
        if path:
            lay, width = lmap.get(s(path[1]), s(path[1])), float(s(path[2]))
            co = [s(v) for v in path[3:] if not isinstance(v, list)]
            pts = [X(co[i], co[i + 1]) for i in range(0, len(co) - 1, 2)]
            for a, b in zip(pts, pts[1:]):
                if a != b:
                    segs.append({"a": a, "b": b, "w": width, "layer": lay, "net": net})
        elif qarc:
            lay, width = lmap.get(s(qarc[1]), s(qarc[1])), float(s(qarc[2]))
            v = [float(s(t)) for t in qarc[3:9]]
            a, b, cc = X(v[0], v[1]), X(v[2], v[3]), X(v[4], v[5])
            arcs.append({"a": a, "b": b, "c": cc, "w": width, "layer": lay, "net": net})
    for v in kids(wiring, "via"):
        nn = kid(v, "net")
        vias.append({"at": X(s(v[2]), s(v[3])), "net": s(nn[1]) if nn else "", "pstk": s(v[1])})
    # drop the fixed copper the pre board already had
    old_v = {(_rkey(s(kid(v, "at")[1])), _rkey(s(kid(v, "at")[2]))) for v in kids(pre_root, "via")}
    old_s = set()
    for sg in kids(pre_root, "segment"):
        a = (_rkey(s(kid(sg, "start")[1])), _rkey(s(kid(sg, "start")[2])))
        b = (_rkey(s(kid(sg, "end")[1])), _rkey(s(kid(sg, "end")[2])))
        old_s.add(tuple(sorted([a, b])))
    vias = [v for v in vias if (_rkey(v["at"][0]), _rkey(v["at"][1])) not in old_v]
    segs = [g for g in segs if tuple(sorted([(_rkey(g["a"][0]), _rkey(g["a"][1])),
                                             (_rkey(g["b"][0]), _rkey(g["b"][1]))])) not in old_s]
    return segs, arcs, vias, {"dx": dx, "c": c, "flip": flip, "fit_resid_mm": round(resid, 4)}


def _arc_mid(a, b, c):
    """Mid point of the arc a->b around centre c (shorter sweep — qarc is a quarter or less)."""
    r = math.dist(a, c)
    ang_a = math.atan2(a[1] - c[1], a[0] - c[0])
    ang_b = math.atan2(b[1] - c[1], b[0] - c[0])
    d = (ang_b - ang_a + math.pi) % (2 * math.pi) - math.pi
    m = ang_a + d / 2
    return (round(c[0] + r * math.cos(m), 4), round(c[1] + r * math.sin(m), 4))


def inject2(pre: Path, routed: Path, segs, arcs, vias, routable, via_size, via_drill) -> dict:
    text = pre.read_text()
    root = parse(text)
    netnum = {s(n[2]): int(s(n[1])) for n in kids(root, "net")}
    lines, unknown = [], 0

    def nn(name):
        nonlocal unknown
        if name and name not in netnum:
            unknown += 1
        return netnum.get(name, 0)
    for g in segs:
        lines.append(f'\t(segment (start {g["a"][0]} {g["a"][1]}) (end {g["b"][0]} {g["b"][1]}) '
                     f'(width {g["w"]}) (layer "{g["layer"]}") (net {nn(g["net"])}) (uuid "{uuid.uuid4()}"))')
    for g in arcs:
        m = _arc_mid(g["a"], g["b"], g["c"])
        lines.append(f'\t(arc (start {g["a"][0]} {g["a"][1]}) (mid {m[0]} {m[1]}) (end {g["b"][0]} {g["b"][1]}) '
                     f'(width {g["w"]}) (layer "{g["layer"]}") (net {nn(g["net"])}) (uuid "{uuid.uuid4()}"))')
    for v in vias:
        lines.append(f'\t(via (at {v["at"][0]} {v["at"][1]}) (size {via_size}) (drill {via_drill}) '
                     f'(layers "{routable[0]}" "{routable[-1]}") (net {nn(v["net"])}) (uuid "{uuid.uuid4()}"))')
    idx = text.rstrip().rfind(")")
    routed.write_text(text[:idx] + "\n".join(lines) + "\n)\n")
    track = sum(math.dist(g["a"], g["b"]) for g in segs)
    for g in arcs:
        r = math.dist(g["a"], g["c"])
        ang = abs((math.atan2(g["b"][1] - g["c"][1], g["b"][0] - g["c"][0]) -
                   math.atan2(g["a"][1] - g["c"][1], g["a"][0] - g["c"][0]) + math.pi) % (2 * math.pi) - math.pi)
        track += r * ang
    return {"new_segments": len(segs), "new_arcs": len(arcs), "new_vias": len(vias),
            "no_net_items": sum(1 for x in segs + arcs + vias if not x["net"]),
            "unknown_net_items": unknown, "track_mm_new": round(track, 2)}

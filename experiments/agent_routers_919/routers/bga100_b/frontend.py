"""Read the board and its rules, hand a geometric problem to the C++ core, write the copper back."""
import fnmatch, json, math, os, re, signal, subprocess, sys, tempfile, time, uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
TOK = re.compile(r'\(|\)|"(?:[^"\\]|\\.)*"|[^\s()"]+')

def sexpr(text):
    stack = [[]]
    for t in TOK.findall(text):
        if t == "(": stack.append([])
        elif t == ")":
            n = stack.pop(); stack[-1].append(n)
        else: stack[-1].append(t[1:-1] if t[0] == '"' else t)
    return stack[0][0]

def kids(n, k): return [c for c in n if isinstance(c, list) and c and c[0] == k]
def kid(n, k):
    r = kids(n, k); return r[0] if r else None
def nums(n): return [float(x) for x in n[1:] if re.fullmatch(r"-?[\d.]+(e-?\d+)?", x)] if n else []

def rot(x, y, deg):
    a = math.radians(deg); c, s = math.cos(a), math.sin(a)
    return x * c + y * s, -x * s + y * c

def load_rules(board):
    pro = json.loads(board.with_suffix(".kicad_pro").read_text())
    rules = pro.get("board", {}).get("design_settings", {}).get("rules", {})
    ns = pro.get("net_settings", {})
    classes = {c["name"]: c for c in ns.get("classes", [])}
    r = dict(min_w=rules.get("min_track_width", 0.127), min_c=rules.get("min_clearance", 0.127),
             hole_c=rules.get("min_hole_clearance", 0.25), h2h=rules.get("min_hole_to_hole", 0.25),
             edge=rules.get("min_copper_edge_clearance", 0.5))
    r["via_hole_c"] = r["hole_c"]
    dru = board.with_suffix(".kicad_dru")
    if dru.exists():
        # only the generic via hole-clearance rule is modelled; footprint-local relaxations are ignored (safe side)
        for block in re.split(r"\(rule\b", dru.read_text())[1:]:
            m = re.search(r"constraint\s+hole_clearance\s+\(min\s+([\d.]+)", block)
            if m and "A.Type == 'Via'" in block and "memberOf" not in block: r["via_hole_c"] = float(m[1])
    def class_of(net):
        names = [p["netclass"] for p in ns.get("netclass_patterns", []) if fnmatch.fnmatchcase(net, p["pattern"])]
        a = (ns.get("netclass_assignments") or {}).get(net)
        if a: names += a if isinstance(a, list) else [a]
        cand = [classes[n] for n in names if n in classes]
        cand.sort(key=lambda c: c.get("priority", 0))
        return cand[0] if cand else classes["Default"]
    return r, class_of

def parse_board(path):
    tree = sexpr(path.read_text())
    nets = {int(n[1]): n[2] for n in kids(tree, "net")}
    by_name = {v: k for k, v in nets.items()}
    named = not nets          # newer files have no net table and refer to nets by name
    if named:
        nets = {0: ""}; by_name = {"": 0}
    def net_id(tok):
        if not named and re.fullmatch(r"\d+", tok): return int(tok)
        if tok not in by_name:
            by_name[tok] = len(nets); nets[len(nets)] = tok
        return by_name[tok]
    pads = []
    for fp in kids(tree, "footprint"):
        at = nums(kid(fp, "at")); fx, fy = at[0], at[1]; fr = at[2] if len(at) > 2 else 0
        for p in kids(fp, "pad"):
            kind, shape = p[2], p[3]
            pat = nums(kid(p, "at")); px, py = rot(pat[0], pat[1], fr); pa = pat[2] if len(pat) > 2 else 0
            w, h = nums(kid(p, "size"))[:2]
            layers = kid(p, "layers")[1:]
            sides = (1 if any(l in ("F.Cu", "*.Cu", "F&B.Cu") for l in layers) else 0) | \
                    (2 if any(l in ("B.Cu", "*.Cu", "F&B.Cu") for l in layers) else 0)
            if not sides: continue
            off = kid(kid(p, "drill") or [], "offset")
            if off:
                ox, oy = rot(*nums(off)[:2], pa); px += ox; py += oy
            rad = 0.0
            if shape in ("circle", "oval"): rad = min(w, h) / 2
            elif shape == "roundrect": rad = min(w, h) * (nums(kid(p, "roundrect_rratio")) or [0.25])[0]
            d = kid(p, "drill"); dv = nums(d) if d else []
            drill = max(dv) if dv else 0.0
            net = kid(p, "net")
            nid = 0
            if net:
                nid = net_id(net[-1] if named else net[1])
            npth = kind == "np_thru_hole"
            pads.append(dict(net=0 if npth else nid, npth=int(npth), sides=sides, x=fx + px, y=fy + py,
                             hx=w / 2, hy=h / 2, r=rad, a=pa, drill=drill))
    edges = []
    def on_edge(g): return kid(g, "layer") and kid(g, "layer")[1] == "Edge.Cuts"
    for g in kids(tree, "gr_rect"):
        if on_edge(g):
            (x0, y0), (x1, y1) = nums(kid(g, "start")), nums(kid(g, "end"))
            q = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
            edges += [(*q[i], *q[(i + 1) % 4]) for i in range(4)]
    for g in kids(tree, "gr_line"):
        if on_edge(g): edges.append((*nums(kid(g, "start")), *nums(kid(g, "end"))))
    for g in kids(tree, "gr_arc"):
        if on_edge(g):
            s, m, e = (nums(kid(g, k)) for k in ("start", "mid", "end"))
            edges += [(*s, *m), (*m, *e)]
    for g in kids(tree, "gr_circle"):
        if on_edge(g):
            (cx, cy), (ex, ey) = nums(kid(g, "center")), nums(kid(g, "end")); R = math.hypot(ex - cx, ey - cy)
            q = [(cx + R * math.cos(i * math.pi / 32), cy + R * math.sin(i * math.pi / 32)) for i in range(64)]
            edges += [(*q[i], *q[(i + 1) % 64]) for i in range(64)]
    planes = set()
    for z in kids(tree, "zone"):
        if kid(z, "keepout"):
            print("warning: keepout areas are not supported", file=sys.stderr); continue
        l = kid(z, "layer") or kid(z, "layers")
        n = kid(z, "net")
        if n and l and any(x.startswith("In") for x in l[1:]):
            planes.add(net_id(n[1]))
    return nets, pads, edges, planes, named

def build_core():
    exe, src = HERE / "core", HERE / "core.cpp"
    if not exe.exists() or exe.stat().st_mtime < max(src.stat().st_mtime, (HERE / "smooth.h").stat().st_mtime):
        subprocess.run(["g++", "-O3", "-march=native", "-std=c++17", "-o", str(exe), str(src)], check=True)
    return exe

def write_output(src_text, result, nets, named, out):
    def ref(n): return '"%s"' % nets[int(n)] if named else n
    items = []
    for i, line in enumerate(result.read_text().split("\n") if result.exists() else []):
        f = line.split()
        if not f: continue
        uid = uuid.uuid5(uuid.NAMESPACE_OID, f"{i} {line}")
        if f[0] == "S":
            x0, y0, x1, y1, w = map(float, f[1:6]); layer = "F.Cu" if f[6] == "0" else "B.Cu"
            items.append(f'\t(segment (start {x0:.4f} {y0:.4f}) (end {x1:.4f} {y1:.4f}) (width {w:.4f}) (layer "{layer}") (net {ref(f[7])}) (uuid "{uid}"))')
        else:
            x, y, d, dr = map(float, f[1:5])
            items.append(f'\t(via (at {x:.4f} {y:.4f}) (size {d}) (drill {dr}) (layers "F.Cu" "B.Cu") (net {ref(f[5])}) (uuid "{uid}"))')
    tmp = out.with_suffix(".tmp")
    tmp.write_text(src_text.rstrip()[:-1] + "".join(s + "\n" for s in items) + ")\n")
    os.replace(tmp, out)

def main(inp, outp, seconds):
    t0 = time.time()
    board, out = Path(inp), Path(outp)
    rules, class_of = load_rules(board)
    nets, pads, edges, planes, named = parse_board(board)
    used = sorted({p["net"] for p in pads} | {0})
    L = [f"R {rules['min_w']} {rules['hole_c']} {rules['via_hole_c']} {rules['h2h']} {rules['edge']}"]
    count = {}
    for p in pads: count[p["net"]] = count.get(p["net"], 0) + 1
    for n in used:
        c = class_of(nets.get(n, ""))
        route = n != 0 and (count.get(n, 0) > 1 or n in planes)
        L.append(f"N {n} {int(route)} {int(n in planes)} {c['track_width']} {max(c['clearance'], rules['min_c'])} {c['via_diameter']} {c['via_drill']}")
    for p in pads:
        L.append("P {net} {npth} {sides} {x:.5f} {y:.5f} {hx:.5f} {hy:.5f} {r:.5f} {a} {drill}".format(**p))
    for e in edges: L.append("E " + " ".join(f"{v:.5f}" for v in e))
    with tempfile.TemporaryDirectory() as td:
        prob, res = Path(td) / "problem.txt", Path(td) / "result.txt"
        prob.write_text("\n".join(L) + "\n")
        exe = build_core()
        src = board.read_text()
        write_output(src, res, nets, named, out)
        budget = max(1.0, seconds - (time.time() - t0) - max(2.0, seconds * 0.02))
        proc = subprocess.Popen([str(exe), str(prob), str(res), str(budget)])
        def stop(*_):
            proc.kill(); write_output(src, res, nets, named, out); sys.exit(1)
        signal.signal(signal.SIGTERM, stop)
        try: proc.wait(timeout=budget + 1)
        except subprocess.TimeoutExpired:
            proc.kill(); proc.wait()
        write_output(src, res, nets, named, out)

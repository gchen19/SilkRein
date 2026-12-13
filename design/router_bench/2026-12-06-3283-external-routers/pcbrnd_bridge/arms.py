"""pcb-rnd router arms for scripts/router_bench.py (scratch; not product code)."""
import shutil, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import rnd_bridge as rb

METHODS = {
    "rnd_auto": None,                      # gEDA PCB's classic autorouter (pcb-rnd autoroute plugin)
    "rnd_topo_crbs": "route-rnd/topo_crbs",
    "rnd_topo_trbs": "route-rnd/topo_trbs",
    "rnd_horver": "route-rnd/horver",
}


def route_rnd(pre: Path, routed: Path, ctx: dict, timeout_s: float, *, arm: str, extra: str = "") -> dict:
    rules = rb.load_rules(pre.with_suffix(".kicad_pro"))
    root = rb.parse(pre.read_text())
    cl = rb.copper_layers(root)
    routable = [n for n, t in cl if t in ("signal", "mixed")] or [n for n, _ in cl]
    if len(routable) < 2:
        routable = [n for n, _ in cl]
    txt, meta = rb.downgrade(pre, ctx.get("route_nets"), routable, pad_clr=rules["clearance"])
    routed = Path(routed).resolve()
    w = routed.parent / (routed.stem + ".rnd")
    if w.exists():
        shutil.rmtree(w)
    w.mkdir()
    leg = w / "in.kicad_pcb"
    leg.write_text(txt)
    tw, clr, vd, vh = rules["track"], rules["clearance"], rules["via_dia"], rules["via_drill"]
    pen = [f"conf(set, design/line_thickness, {tw}mm, design)",
           f"conf(set, design/clearance, {clr}mm, design)",
           f"conf(set, design/via_thickness, {vd}mm, design)",
           f"conf(set, design/via_drilling_hole, {vh}mm, design)",
           "AddRats(AllRats)"]
    if METHODS[arm] is None:
        acts = pen + ["AutoRoute(AllRats)"]
    else:
        ck = f"wire_thick={tw}mm, wire_clr={clr}mm, via_dia={vd}mm, via_clr={clr}mm"
        if extra:
            ck += ", " + extra
        acts = pen + [f"extroute(board, {METHODS[arm]}, {ck})"]
    acts += ["AddRats(AllRats)", f"SaveTo(LayoutAs, {w / 'out.dsn'}, dsn)"]
    t0 = time.time()
    r = rb.run_rnd(leg, w / "out.kicad_pcb", acts, timeout_s, w / "log.txt")
    d = {"route_secs": round(time.time() - t0, 1), "engine_version": "pcb-rnd 3.1.4 / route-rnd 0.9.2",
         "rnd_rc": r["rc"], "routable_layers": routable, "rules": rules, "fixed_in": meta["fixed"]}
    log = (w / "log.txt").read_text(errors="replace")
    import re
    m = re.findall(r"(\d+) rat lines remaining", log)
    d["rnd_rats_remaining"] = [int(x) for x in m]
    m = re.findall(r"(\d+) of (\d+) nets successfully routed", log)
    if m:
        d["rnd_nets_routed"] = m[-1]
    if not (w / "out.dsn").exists():
        d.update(ok=False, reason=f"pcb-rnd rc={r['rc']} produced no dsn")
        return d
    segs, arcs, vias, frame = rb.extract_dsn(w / "out.dsn", pre, routable)
    d["frame"] = frame
    d.update(rb.inject2(pre, routed, segs, arcs, vias, routable, vd, vh))
    shutil.copy(pre.with_suffix(".kicad_pro"), routed.with_suffix(".kicad_pro"))
    d["ok"] = frame["fit_resid_mm"] < 0.01
    if not d["ok"]:
        d["reason"] = f"frame fit residual {frame['fit_resid_mm']} mm"
    return d


# ---- rnd_auto_nc: gEDA autoroute with one route style per KiCad netclass
import fnmatch, json, re as _re


def _netclass_map(pro: Path):
    d = json.loads(pro.read_text())
    ns = d.get("net_settings", {})
    classes = {c["name"]: c for c in ns.get("classes", [])}
    pats = ns.get("netclass_patterns") or []
    return classes, pats


def _class_of(net, pats):
    for p in pats:
        if fnmatch.fnmatchcase(net, p["pattern"]):
            return p["netclass"]
    return "Default"


def route_rnd_nc(pre: Path, routed: Path, ctx: dict, timeout_s: float) -> dict:
    routed = Path(routed).resolve()
    rules = rb.load_rules(pre.with_suffix(".kicad_pro"))
    classes, pats = _netclass_map(pre.with_suffix(".kicad_pro"))
    root = rb.parse(pre.read_text())
    cl = rb.copper_layers(root)
    routable = [n for n, t in cl if t in ("signal", "mixed")] or [n for n, _ in cl]
    if len(routable) < 2:
        routable = [n for n, _ in cl]
    txt, meta = rb.downgrade(pre, ctx.get("route_nets"), routable, pad_clr=rules["clearance"])
    w = routed.parent / (routed.stem + ".rnd")
    if w.exists():
        shutil.rmtree(w)
    w.mkdir()
    leg = w / "in.kicad_pcb"
    leg.write_text(txt)
    base = w / "base.lht"
    rb.run_rnd(leg, w / "dummy.kicad_pcb", [f"SaveTo(LayoutAs, {base}, lihata)"], timeout_s, w / "log0.txt")
    lht = base.read_text()
    vd, vh, clr = rules["via_dia"], rules["via_drill"], rules["clearance"]
    order = ["Default"] + [n for n in classes if n != "Default"]
    sty = "\n".join(
        f"  ha:{n} {{\n   thickness = {max(classes[n].get('track_width', rules['track']), 0.1)}mm\n"
        f"   clearance = {max(classes[n].get('clearance', clr), clr)}mm\n   diameter = {vd}mm\n   hole = {vh}mm\n"
        f"   text_thick = 0.0\n   text_scale = 0\n  }}" for n in order if n in classes)
    lht = lht.replace(" li:styles {\n }", " li:styles {\n" + sty + "\n }", 1)
    used = {}

    def add_attr(m):
        net = m.group(1)
        c = _class_of(net, pats)
        used[net] = c
        return f"    ha:{net} {{\n    ha:attributes {{ style = {c}; }}\n"
    i0 = lht.index(" ha:netlists {")
    i1 = lht.index("\n   }", lht.index("li:input", i0))
    lht = lht[:i0] + _re.sub(r"^    ha:([^ {]+) \{\n", add_attr, lht[i0:i1], flags=_re.M) + lht[i1:]
    nc = w / "nc.lht"
    nc.write_text(lht)
    acts = [f"conf(set, design/line_thickness, {rules['track']}mm, design)",
            f"conf(set, design/clearance, {clr}mm, design)",
            f"conf(set, design/via_thickness, {vd}mm, design)",
            f"conf(set, design/via_drilling_hole, {vh}mm, design)",
            "AddRats(AllRats)", "AutoRoute(AllRats)", "AddRats(AllRats)",
            f"SaveTo(LayoutAs, {w / 'out.dsn'}, dsn)"]
    t0 = time.time()
    r = rb.run_rnd(nc, w / "out.kicad_pcb", acts, timeout_s, w / "log.txt")
    d = {"route_secs": round(time.time() - t0, 1), "engine_version": "pcb-rnd 3.1.4 autoroute + netclass styles",
         "rnd_rc": r["rc"], "routable_layers": routable, "net_styles": used}
    log = (w / "log.txt").read_text(errors="replace")
    m = _re.findall(r"(\d+) of (\d+) nets successfully routed", log)
    if m:
        d["rnd_nets_routed"] = m[-1]
    if not (w / "out.dsn").exists():
        d.update(ok=False, reason=f"pcb-rnd rc={r['rc']} produced no dsn")
        return d
    segs, arcs, vias, frame = rb.extract_dsn(w / "out.dsn", pre, routable)
    d["frame"] = frame
    d.update(rb.inject2(pre, routed, segs, arcs, vias, routable, vd, vh))
    shutil.copy(pre.with_suffix(".kicad_pro"), routed.with_suffix(".kicad_pro"))
    d["ok"] = frame["fit_resid_mm"] < 0.01
    from collections import Counter
    d["widths"] = dict(Counter(round(g["w"], 3) for g in segs))
    return d

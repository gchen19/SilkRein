"""SR-1852 pose-fidelity bench — does build_project do what an agent-specified layout says?

The fixtures are the arm-E agents' final layouts from SR-1810: a spec with `draw`
poses plus a constraints sidecar locking every footprint. Each is replayed with the
exact build_project arguments that agent used. No LLM is involved, so every number
here is deterministic on a given commit and each SR-1852 child moves its own column.

usage (from the repo root, with the kicad_mcp venv):
    PYTHONPATH=kicad_mcp python experiments/mechanics_bench_1852/bench.py [--only ID ...] [--route] [--out DIR]

Columns (results.jsonl, one row per fixture; summary.md is the table):
  conn_ok        fixture spec is connectivity-identical to the canonical spec (a precondition)
  netlist_exact  kicad-cli netlist == canonical pin-set partitions
  lex            diagnose lex (LETHAL, HARD, ...) summed over every emitted sheet; lex_kinds = the LETHAL/HARD kinds
  fused_nets     ERC multiple_net_names — two declared nets fused into one (SR-1821)
  erc_errors     ERC errors
  parity         kicad-cli --schematic-parity items (SR-1797)
  poses / declined   build_project's result["draw"] (SR-1854): entries posed / not honoured (declined or never reached)
  moved_refs / max_move_mm   result["draw"]["drift"]: posed or adopted parts whose EMITTED position is > 0.5 mm off
                 where the pose held them, after the sheet's emit translation (taken over every part) — the
                 decap-pass / post-pose movers (SR-1852 children)
  retracted / anomalies      result["draw"] counts: motifs a pose withdrew; fragile pose decisions
  posed_wires_rewritten      result["draw"]["rewritten_wires"] (SR-1855): posed wire segments a repair pass redrew
                 after the pose drew them (rerouted and reported — the accepted behaviour); posed_wires_detail
                 names each net, its draw[i], the segment count and why
  fp_off / crtyd   footprints not at their locked constraints position; courtyard overlaps on the unrouted board
  build_s        build_project wall time
  with --route:  unconnected, drc_errors, inner_plane_segments (FOREIGN-net tracks on a plane layer, SR-1824;
                 plane_own_net_segments = the plane's own net on it, legitimate), subfab_vias
"""
import argparse, collections, fcntl, json, os, re, shutil, subprocess, time
import xml.etree.ElementTree as ET

# SR-2971: Freerouting's pass-cap memo is box-wide history keyed on the DSN — a board
# routed before runs capped and leaves its finish more time. Comparisons pin it off.
os.environ["SILKROUTE_FR_PASS_CAPS"] = "off"

HERE = os.path.dirname(os.path.abspath(__file__))
FR_LOCK = "/tmp/scratch"   # shared with the SR-1792 harnesses


def run(cmd, timeout=1200):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def partitions(nets):
    return {frozenset(map(tuple, n["nodes"])) for n in nets if len(n["nodes"]) > 1}


def canon_conn(spec):
    """Nets keyed by (ref, pin) — a per-unit expansion (same ref, `unit` key) leaves this unchanged."""
    return partitions(spec["nets"]), sorted({p["ref"] for p in spec["parts"]})


def blocks(text, head, indent="\t"):
    out, i = [], 0
    pat = re.compile(r"^" + indent + r"\(" + head + r"\b", re.M)
    while True:
        m = pat.search(text, i)
        if not m:
            return out
        depth = 0
        for k in range(m.start() + len(indent), len(text)):
            if text[k] == "(":
                depth += 1
            elif text[k] == ")":
                depth -= 1
                if depth == 0:
                    break
        out.append(text[m.start():k + 1]); i = k + 1


def sheet_lex(d):
    """diagnose lex summed over EVERY emitted sheet (a hierarchical root alone scores a vacuous zero),
    plus the LETHAL/HARD kinds."""
    from kicad_mcp import schematic_inspect as S
    lex, kinds = [0, 0, 0, 0], collections.Counter()
    for f in sorted(x for x in os.listdir(d) if x.endswith(".kicad_sch")):
        try:
            r = S.score_schematic_report(os.path.join(d, f))
        except Exception as ex:
            kinds[f"score_error:{type(ex).__name__}"] += 1
            continue
        lex = [a + b for a, b in zip(lex, r.get("lex") or [0, 0, 0, 0])]
        kinds.update(f"{t}:{v['kind']}" for t in ("lethal", "hard") for v in r["violations"][t])
    return lex, dict(sorted(kinds.items()))


def bench_one(fx, out_root, route):
    fid = fx["id"]; d = os.path.join(HERE, "fixtures", fid); out = os.path.join(out_root, fid)
    shutil.rmtree(out, ignore_errors=True); os.makedirs(out)
    spec = json.load(open(f"{d}/spec.json")); canon = json.load(open(os.path.join(HERE, fx["canonical"])))
    name = fx["circuit"]; row = {"id": fid}
    row["conn_ok"] = canon_conn(spec) == canon_conn(canon)
    if fx["constraints"]:
        shutil.copy(f"{d}/constraints.json", f"{out}/{name}.constraints.json")
    kw = dict(fx["build_kwargs"])
    from kicad_mcp.tools import authoring
    t = time.time()
    try:
        res = authoring.build_project(spec, out, project_name=name, **kw)
        row["build_ok"] = bool(res.get("ok"))
    except Exception as ex:
        res = {}
        row["build_ok"] = False; row["build_error"] = repr(ex)[:300]
    row["build_s"] = round(time.time() - t, 1)
    sch = f"{out}/{name}.kicad_sch"; pcb = f"{out}/{name}.kicad_pcb"
    if not os.path.exists(sch):
        return row
    run(["kicad-cli", "sch", "erc", "--format", "json", "--severity-all", "-o", f"{out}/erc.json", sch])
    e = json.load(open(f"{out}/erc.json"))
    v = [x for s in e["sheets"] for x in s["violations"]]
    row["erc_errors"] = sum(x["severity"] == "error" for x in v)
    row["fused_nets"] = sum(x["type"] == "multiple_net_names" for x in v)
    run(["kicad-cli", "sch", "export", "netlist", "--format", "kicadxml", "-o", f"{out}/net.xml", sch])
    got = {frozenset((n.get("ref"), n.get("pin")) for n in net.iter("node")) for net in ET.parse(f"{out}/net.xml").getroot().iter("net")}
    row["netlist_exact"] = {g for g in got if len(g) > 1} == partitions(canon["nets"])
    row["lex"], row["lex_kinds"] = sheet_lex(out)
    # pose columns: build_project's own ``draw`` report (SR-1854) — the SHIPPED run, drift measured on the
    # emitted sheet with the emit translation taken over every part (a posed-refs-only frame absorbs a
    # lone posed part's move). Absent on a multi-sheet build (sub-sheet runs carry no ``draw``).
    dr = res.get("draw")
    if dr:
        c = dr["counts"]
        row["poses"], row["declined"] = c["posed"], c["declined"] + c["not_reached"]
        row["declined_detail"] = [(f"draw[{e['index']}]", e["rationale"][:160])
                                  for e in dr["entries"] if e["decision"] != "posed"]
        row["held_refs"] = len({r for e in dr["entries"] for r in e.get("placed", []) + e.get("adopted", [])})
        drift = dr.get("drift") or {}
        row["moved_refs"], row["max_move_mm"] = len(drift), max(drift.values()) if drift else 0.0
        row["moved_detail"] = dict(sorted(drift.items(), key=lambda kv: -kv[1])[:12])
        row["retracted"] = c["retracted"] + c["partially_retracted"]
        row["anomalies"] = c["anomalies"]
        rw = dr.get("rewritten_wires") or []
        row["posed_wires_rewritten"] = sum(len(x["segments"]) for x in rw)
        row["posed_wires_detail"] = [(x["draw"], x["net"], len(x["segments"]), x["why"][:160]) for x in rw]
    if os.path.exists(pcb):
        run(["kicad-cli", "pcb", "drc", "--schematic-parity", "--format", "json", "-o", f"{out}/drc_unrouted.json", pcb])
        dr = json.load(open(f"{out}/drc_unrouted.json"))
        row["parity"] = len(dr.get("schematic_parity", []))
        row["crtyd"] = sum(x["type"] == "courtyards_overlap" for x in dr["violations"])
        if fx["constraints"]:
            cons = {c["ref"]: c for c in json.load(open(f"{d}/constraints.json"))["fixed"]}
            off = 0
            for fb in blocks(open(pcb).read(), "footprint"):
                ref = re.search(r'\(property "Reference" "([^"]+)"', fb); at = re.search(r"^\t\t\(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\)", fb, re.M)
                if ref and at and ref.group(1) in cons:
                    c = cons[ref.group(1)]
                    if abs(float(at.group(1)) - c["x_mm"]) > 0.01 or abs(float(at.group(2)) - c["y_mm"]) > 0.01 or \
                            abs(((float(at.group(3) or 0) - c.get("rotation_deg", 0)) + 180) % 360 - 180) > 0.1:
                        off += 1
            row["fp_off"] = off
    if route and os.path.exists(pcb):
        from kicad_mcp.tools import routing
        os.makedirs(os.path.dirname(FR_LOCK), exist_ok=True)
        with open(FR_LOCK, "w") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            t = time.time(); r = routing.autoroute(pcb, out_pcb=pcb, engine="best", timeout_s=1200)
            row["route_s"] = round(time.time() - t, 1)
        row["unconnected"] = r.get("unconnected_after"); row["drc_errors_by_type"] = r.get("drc_errors_by_type")
        row["route_keys"] = sorted(r)   # which engine / finish the router reports, for attribution
        row["route_meta"] = {k: r[k] for k in r if any(w in k for w in ("engine", "finish", "adopt", "arm", "winner"))}
        txt = open(pcb).read()
        # a plane layer = an inner layer carrying a zone; its zone nets are its OWN nets. A track of the plane's
        # own net on it is legitimate; a FOREIGN signal on it cuts the plane (SR-1824).
        planes = collections.defaultdict(set)
        for b in blocks(txt, "zone"):
            n = re.search(r'\(net "([^"]*)"\)', b); l = re.search(r'\(layer "([^"]+)"\)', b)
            if n and l and l.group(1).startswith("In"):
                planes[l.group(1)].add(n.group(1))
        foreign = own = 0
        for b in blocks(txt, "segment") + blocks(txt, "arc"):
            m = re.search(r'\(layer "([^"]+)"\)', b); lay = m.group(1) if m else "?"
            if lay in planes:
                n = re.search(r'\(net "([^"]*)"\)', b)
                if n and n.group(1) in planes[lay]:
                    own += 1
                else:
                    foreign += 1
        row["inner_plane_segments"], row["plane_own_net_segments"] = foreign, own
        row["subfab_vias"] = sum(n for k, n in (r.get("drc_errors_by_type") or {}).items() if k in ("drill_out_of_range", "annular_width", "via_diameter"))
    return row


COLS = ["id", "conn_ok", "build_ok", "netlist_exact", "lex", "fused_nets", "erc_errors", "parity", "poses", "declined",
        "held_refs", "moved_refs", "max_move_mm", "retracted", "anomalies", "posed_wires_rewritten", "fp_off", "crtyd", "build_s", "unconnected", "inner_plane_segments", "subfab_vias"]


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--only", nargs="*"); ap.add_argument("--route", action="store_true")
    ap.add_argument("--out", default=os.path.join(HERE, "out")); a = ap.parse_args()
    fxs = [f for f in json.load(open(os.path.join(HERE, "fixtures.json")))["fixtures"] if not a.only or f["id"] in a.only]
    os.makedirs(a.out, exist_ok=True); rows = []
    head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=HERE).stdout.strip()
    for fx in fxs:
        row = bench_one(fx, a.out, a.route); row["commit"] = head; rows.append(row)
        print(json.dumps({k: row.get(k) for k in COLS}), flush=True)
        with open(os.path.join(a.out, "results.jsonl"), "a") as f:
            f.write(json.dumps(row, default=str) + "\n")
    with open(os.path.join(a.out, "summary.md"), "w") as f:
        f.write(f"commit {head}\n\n| " + " | ".join(COLS) + " |\n|" + "---|" * len(COLS) + "\n")
        for r in rows:
            f.write("| " + " | ".join(str(r.get(c, "")) for c in COLS) + " |\n")


if __name__ == "__main__":
    main()

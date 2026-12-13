#!/usr/bin/env python3
"""SR-3436 — collate base / base-repeat / head router_bench rows into one table."""
import hashlib, json, re, sys
from pathlib import Path
S = Path(sys.argv[1]); ARMS = sys.argv[2].split(","); TMO = {"solar_charger": 3600.0}
def rows(arm):
    out = {}
    p = S / arm / "rows.jsonl"
    if not p.exists(): return out
    for l in p.read_text().splitlines():
        r = json.loads(l)
        if "engine" in r: out[(r["board"], r["engine"])] = r
        elif r.get("event") == "built": out[(r["board"], "_built")] = r
    return out
R = {a: rows(a) for a in ARMS}
loads = {}
if (S / "loads.jsonl").exists():
    for l in (S / "loads.jsonl").read_text().splitlines():
        d = json.loads(l); loads[(d["arm"], d["board"])] = (d["load_start"].split()[0], d["load_end"].split()[0])
def copper(p):
    """sha of the board's segment/via/arc geometry lines, uuid-free, order-free."""
    if not p.exists(): return None
    t = p.read_text()
    items = re.findall(r"\((?:segment|via|arc)\b(?:[^()]|\((?:[^()]|\([^()]*\))*\))*\)", t)
    items = sorted(re.sub(r'\(uuid "[^"]*"\)|\s+', "", i) for i in items)
    return hashlib.sha256("\n".join(items).encode()).hexdigest()[:10]
def kcli(arm, b):
    p = S / arm / f"kcli_{b}.log"
    if not p.exists(): return (0, 0)
    ls = [l for l in p.read_text().splitlines() if "\tpcb drc " in l]
    return (len(ls), sum("--all-track-errors" in l for l in ls))
boards = []
for a in ARMS:
    for (b, e) in R[a]:
        if b not in boards: boards.append(b)
engs = ["krt_pin", "krt_then_fr"]
def cell(arm, b, e):
    r = R[arm].get((b, e))
    if r is None: return "—"
    if "error" in r or not r.get("ok"):
        return "ERR " + str(r.get("error") or r.get("reason") or r.get("stage"))[:60]
    kinds = ",".join(f"{k}×{v}" for k, v in (r.get("drc_kinds") or {}).items())
    tmo = TMO.get(b, 1200.0)
    cut = " ⚠CUT" if (r.get("route_secs") or 0) >= 0.9 * tmo or "timed_out" in str(r.get("stage")) else ""
    return (f"{r['unconnected']}u / {r['net_new_errors']}e{' (' + kinds + ')' if kinds else ''} · "
            f"{r.get('vias')}v · {r.get('track_mm')} mm · {r.get('route_secs')} s{cut}")
print("| board | engine | " + " | ".join(ARMS) + " | copper identical | KRT `pcb drc` calls (with flag) | 1-min load start→end |")
print("|---|---|" + "---|" * (len(ARMS) + 3))
tot = {(a, e): [0, 0, 0, 0.0, 0.0, 0] for a in ARMS for e in engs}
for b in boards:
    for e in engs:
        cs = [cell(a, b, e) for a in ARMS]
        hs = [copper(S / a / "work" / b / f"{e}.rep0.kicad_pcb") for a in ARMS]
        same = "all" if len(set(hs)) == 1 and hs[0] else " ".join(str(h) for h in hs)
        kc = " · ".join("{}({})".format(*kcli(a, b)) for a in ARMS)
        ld = " · ".join("→".join(loads.get((a, b), ("?", "?"))) for a in ARMS)
        print(f"| {b} | {e} | " + " | ".join(cs) + f" | {same} | {kc} | {ld} |")
        for a in ARMS:
            r = R[a].get((b, e))
            if r and r.get("ok") and "unconnected" in r:
                t = tot[(a, e)]; t[0] += r["unconnected"]; t[1] += r["net_new_errors"]; t[2] += r.get("vias") or 0
                t[3] += r.get("track_mm") or 0; t[4] += r.get("route_secs") or 0; t[5] += 1
for e in engs:
    print(f"| **total** | {e} | " + " | ".join(
        "**{}u / {}e** · {}v · {:.1f} mm · {:.0f} s (n={})".format(*tot[(a, e)]) for a in ARMS) + " | | | |")
print()
for a in ARMS:
    st = [l for l in (S / a / "rows.jsonl").read_text().splitlines() if '"event": "start"' in l]
    if st: print(f"`{a}` imports: {json.loads(st[0])['kicad_mcp']}")
    shas = {b: R[a].get((b, "_built"), {}).get("pre_sha") for b in boards}
    print(f"`{a}` pre_sha: {shas}")
vers = {r["engine"]: r.get("engine_version") for a in ARMS for r in R[a].values() if r.get("engine_version")}
print("Engines:", vers)

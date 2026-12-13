"""Summarise the SR-3389 bench rows: (u, e, plane segs, vias, track, wall) per board x engine,
plus the `best` pick under selection_key for named arm sets."""
import json
import sys
from pathlib import Path

W = Path.home() / "tmp/rb3389"
BOARDS = ["ams1117", "lm2662", "lmr33630", "max38641", "tps25810", "tps61235", "bq25622", "adp5052", "tps65263", "tps546c23", "solar_charger"]
rows = {}
for f in sys.argv[1:]:
    for line in (W / f).read_text().splitlines():
        r = json.loads(line)
        if "engine" in r and "board" in r:
            rows[(r["board"], r["engine"])] = r

def planes(board, eng):
    from silkroute.route.autorouter.plane_layers import (
        detect_plane_layers,
        plane_layer_report,
    )
    pre = W / "work" / board / "pre.kicad_pcb"
    out = W / "work" / board / f"{eng}.rep0.kicad_pcb"
    if not out.exists():
        return None
    rep = plane_layer_report(detect_plane_layers(pre), pre, out, allow_routing=False)
    return rep.get("signal_segments_on_plane_layers") or 0

def key(r, p):
    if not r or r.get("unconnected") is None:
        return None
    e = r.get("net_new_errors") or 0
    return (e > 0 or bool(p), r["unconnected"], e, r.get("vias") or 0, r.get("track_mm") or 0.0)

def cell(r, p):
    if not r:
        return "—"
    if r.get("unconnected") is None:
        return f"no board ({(r.get('reason') or r.get('error') or r.get('stage') or '')[:40]})"
    s = f"{r['unconnected']}u/{r.get('net_new_errors')}e"
    if p:
        s += f" P{p}"
    return s + f" · {r.get('vias')}v {r.get('track_mm')} · {r.get('route_secs')}s"

if __name__ == "__main__":
    engs = []
    for (_, e) in rows:
        if e not in engs:
            engs.append(e)
    P = {k: planes(*k) for k in rows}
    out = {"engines": engs, "rows": []}
    print("| board | " + " | ".join(engs) + " |")
    print("|---|" + "---|" * len(engs))
    for b in BOARDS:
        print(f"| {b} | " + " | ".join(cell(rows.get((b, e)), P.get((b, e))) for e in engs) + " |")
    print()
    sets = {"default4": ["fr", "krt_pin", "krt_then_fr", "ext:trouting"]}
    for e in engs:
        if e not in sets["default4"]:
            sets[f"default4+{e}"] = sets["default4"] + [e]
    for name, arms in sets.items():
        picks = []
        for b in BOARDS:
            ks = [(key(rows.get((b, a)), P.get((b, a))), a) for a in arms]
            ks = [x for x in ks if x[0] is not None]
            picks.append(f"{b}:{min(ks)[1] if ks else '-'}" if ks else f"{b}:-")
        print(name, " ".join(picks))
    (W / "plane_segs.json").write_text(json.dumps({f"{b}|{e}": P[(b, e)] for (b, e) in P}))

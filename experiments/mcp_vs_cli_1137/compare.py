"""Placement of the same eight circuits against the reference boards, before and after a change. No model runs.

usage: replay.py OUT specs/*.json --board-only --jobs 4 [--floorplan]   then   compare.py OUT [OLDER_OUT]
Reference: data/measurements.json, arm "cli" (a board an agent placed by writing KiCad's files itself).
Columns: wire = half-perimeter length of all nets but ground, in mm; ratio = wire / reference; far = small parts more
than 10 mm from what they serve; cap = worst decoupling distance in mm (- = none could be measured); bare = supply pins with
no decoupling capacitor on their net; silk = silkscreen warnings of
KiCad's DRC with all its silkscreen checks on, whatever the project says."""
import json
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REF = {r["brief"]: r for r in json.loads((HERE / "data/measurements.json").read_text()) if r["arm"] == "cli"}

def line(r):
    g = r["geom"]
    return {"wire": g["hpwl_mm"], "far": len(g["satellite_over_10mm"]), "cap": g["decap_max_mm"], "bare": sum(d["mm"] is None for d in g["decap"]),
            "silk": sum(r["silk"].values()), "errors": r["drc_errors"], "off": len(g["pads_off_board"])}

def load(d):
    """The boards of a run. A board that was refused or never built is not one of them, nor is one whose geometry or DRC failed."""
    rows = {}
    for b in REF:  # replay.py leaves each project's measure.json there, and in row.json whether the build was ok
        p, r = Path(d) / b / "m/measure.json", Path(d) / b / "row.json"
        if p.exists() and (not r.exists() or json.loads(r.read_text()).get("ok") is not False):
            m = json.loads(p.read_text())
            if "hpwl_mm" in m.get("geom", {}) and "drc_errors" in m and "silk" in m:
                rows[b] = line(m)
    if not rows:
        sys.exit(f"no measured board under {d}")
    return rows

def mm(x):
    return "-" if x is None else f"{x:.2f}"

def worse_than(a, b, k):
    """Is b worse than a in column k? A distance that can no longer be measured is worse, not perfect."""
    if k == "cap" and (a[k] is None or b[k] is None):
        return a[k] is not None
    return b[k] > a[k] * (1.05 if k == "wire" else 1) + (0.5 if k == "cap" else 0)

def show(name, rows):
    print(f"\n{name}\n{'brief':15}{'wire':>8}{'ref':>8}{'ratio':>7}{'far':>5}{'ref':>5}{'cap':>7}{'ref':>7}{'bare':>6}{'ref':>5}{'silk':>6}{'ref':>5}{'errors':>8}")
    ratios = []
    for b, r in rows.items():
        q = line(REF[b]); ratios.append(r["wire"] / q["wire"])
        print(f"{b:15}{r['wire']:8.1f}{q['wire']:8.1f}{ratios[-1]:7.2f}{r['far']:5}{q['far']:5}{mm(r['cap']):>7}{mm(q['cap']):>7}{r['bare']:6}{q['bare']:5}{r['silk']:6}{q['silk']:5}{r['errors']:8}")
    t = {"boards": len(rows), "median_ratio": round(statistics.median(ratios), 2), "worst_ratio": round(max(ratios), 2), "far": sum(r["far"] for r in rows.values()),
         "caps_over_3mm": sum((r["cap"] or 0) > 3 for r in rows.values()), "bare": sum(r["bare"] for r in rows.values()),
         "silk": sum(r["silk"] for r in rows.values()), "errors": sum(r["errors"] + r["off"] for r in rows.values())}
    print("total", json.dumps(t)); return t

if __name__ == "__main__":
    new = load(sys.argv[1]); lost = [f"{b}: no board that was built and measured in this run" for b in REF if b not in new]
    show(sys.argv[1].rstrip("/").split("/")[-1], new)
    if len(sys.argv) > 2:
        old = load(sys.argv[2]); show(sys.argv[2].rstrip("/").split("/")[-1], old)
        worse = [f"{b}: {k} {old[b][k]} -> {new[b][k]}" for b in new if b in old for k in ("wire", "far", "cap", "bare", "silk", "errors", "off")
                 if worse_than(old[b], new[b], k)]
        print("\nworse than before:", *(lost + worse or ["nothing"]), sep="\n  "); sys.exit(bool(lost or worse))
    print(*lost, sep="\n"); sys.exit(bool(lost))

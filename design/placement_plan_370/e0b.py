"""E0b: geometric preflight on boards people (not this repo's agents) laid out."""
import json, sys, time, subprocess
from pathlib import Path
WT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WT / "kicad_mcp"))
import kicad_mcp
from silkroute.layout.authoring.pcb.placement_check import check_placement
HERE = Path(__file__).resolve().parent
files = subprocess.run(["git", "ls-files", "*.kicad_pcb"], cwd=WT, capture_output=True, text=True).stdout.split()
files = [f for f in files if not f.startswith("experiments/authoring_ab_1792/")]
print(len(files), "boards", flush=True)
rows = []
for f in files:
    t = time.time()
    try:
        c = check_placement(WT / f, run_drc=False)
    except Exception as exc:
        rows.append({"pcb": f, "exc": repr(exc)[:200]}); continue
    rows.append({"pcb": f, "ok": c.get("ok"), "reason": (c.get("reason") or "")[:80], "errors": c.get("errors"), "parts": c.get("parts"),
                 "counts": {k: v for k, v in (c.get("counts") or {}).items() if v}, "s": round(time.time() - t, 2)})
(HERE / "e0b.json").write_text(json.dumps(rows, indent=1))
ok = [r for r in rows if r.get("ok")]
print("read", len(ok), "unreadable", len(rows) - len(ok), "flagged", sum(1 for r in ok if r["errors"]))
from collections import Counter
print(Counter(f.split("/")[0] + "/" + (f.split("/")[1] if "/" in f else "") for f in files).most_common(12))
for r in ok:
    if r["errors"]: print(r["pcb"][-90:], r["parts"], r["errors"], r["counts"])
print("slowest", sorted((r["s"], r["parts"], r["pcb"][-50:]) for r in ok)[-3:])

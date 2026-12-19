"""E5 (#370 follow-up 5): which preflight findings only ever appear on broken boards?"""
import json, subprocess, sys
from collections import Counter
from pathlib import Path
WT = Path(__file__).resolve().parents[2] 
sys.path.insert(0, str(WT / "kicad_mcp"))
import kicad_mcp
import silkroute.layout.authoring.pcb.placement_check as pc
pc._MAX_ROWS = 10**6
files = subprocess.run(["git", "ls-files", "*.kicad_pcb"], cwd=WT, capture_output=True, text=True).stdout.split()
rows = []
for f in files:
    try:
        c = pc.check_placement(WT / f, run_drc=False)
    except Exception as exc:
        rows.append({"pcb": f, "exc": repr(exc)[:120]}); continue
    if not c.get("ok"):
        rows.append({"pcb": f, "unreadable": True}); continue
    kinds = Counter(r["kind"] for r in c.get("pad_conflicts", []))
    same_part = sum(1 for r in c.get("pad_conflicts", []) if len({p.split(".")[0] for p in r["pads"]}) == 1)
    out = Counter(r["finding"] for r in c.get("outside_outline", []))
    rows.append({"pcb": f, "parts": c["parts"], "errors": c["errors"], "overlaps": c["counts"]["courtyard_overlaps"],
                 "short": kinds.get("short", 0), "clearance": kinds.get("clearance", 0), "same_part_conflicts": same_part,
                 "pth_in_courtyard": c["counts"]["pth_in_courtyard"], "keepout": c["counts"]["footprints_in_keepout"],
                 "outline": dict(out), "ab": f.startswith("experiments/authoring_ab_1792/")})
(Path(__file__).resolve().parent / "e5.json").write_text(json.dumps(rows, indent=1) + "\n")
ok = [r for r in rows if "errors" in r]
print("boards read", len(ok), "of", len(rows))
for key in ("overlaps", "short", "clearance", "pth_in_courtyard", "keepout"):
    hit = [r for r in ok if r[key]]
    print(key, "boards", len(hit), "| AB", sum(r["ab"] for r in hit), "other", sum(not r["ab"] for r in hit))
for key in ("pad_off_board", "pad_over_edge"):
    hit = [r for r in ok if r["outline"].get(key)]
    print(key, "boards", len(hit), [r["pcb"][-60:] for r in hit][:8])
print("--- boards with short/clearance/pth:")
for r in ok:
    if r["short"] or r["clearance"] or r["pth_in_courtyard"]:
        print(r["pcb"][-75:], "parts", r["parts"], "ov", r["overlaps"], "short", r["short"], "clr", r["clearance"], "pth", r["pth_in_courtyard"], "samepart", r["same_part_conflicts"])
print("--- overlap-only boards:", [(r["pcb"][-60:], r["overlaps"]) for r in ok if r["overlaps"] and not (r["short"] or r["clearance"] or r["pth_in_courtyard"])])

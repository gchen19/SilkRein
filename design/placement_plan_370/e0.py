"""E0: geometric preflight (run_drc=False) vs KiCad DRC on the A/B corpus boards."""
import json, sys, time
from pathlib import Path
WT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WT / "kicad_mcp"))
import kicad_mcp
assert str(WT) in kicad_mcp.__path__[0]
from silkroute.layout.authoring.pcb.placement_check import check_placement
rows = []
for pcb in sorted((WT / "experiments/authoring_ab_1792").rglob("*.kicad_pcb")):
    t = time.time(); g = check_placement(pcb, run_drc=False); tg = time.time() - t
    t = time.time(); d = check_placement(pcb, run_drc=True); td = time.time() - t
    row = {"pcb": str(pcb.relative_to(WT / "experiments/authoring_ab_1792")), "ok": g.get("ok"),
           "geo_errors": g.get("errors"), "geo_counts": g.get("counts"), "geo_s": round(tg, 3),
           "geo_unchecked": g.get("unchecked"), "parts": g.get("parts"),
           "drc_ran": (d.get("drc") or {}).get("ran"), "drc_reason": (d.get("drc") or {}).get("reason"),
           "drc_errors_total": (d.get("drc") or {}).get("errors"),
           "drc_extra": len((d.get("drc") or {}).get("items") or []),
           "drc_extra_kinds": sorted({i["kind"] for i in (d.get("drc") or {}).get("items") or []}),
           "full_errors": d.get("errors"), "full_s": round(td, 2)}
    rows.append(row); print(json.dumps(row), flush=True)
(Path(__file__).resolve().parent / "e0.json").write_text(json.dumps(rows, indent=1))

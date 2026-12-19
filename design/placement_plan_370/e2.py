"""E2: plan -> apply -> build(place_board=False) vs a direct build(place_board=True)."""
import json, sys, time, hashlib
from pathlib import Path
WT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WT / "kicad_mcp"))
import kicad_mcp
assert str(WT) in kicad_mcp.__path__[0]
from kicad_mcp.tools import authoring
from silkroute.layout.authoring.pcb.placement_plan import plan_placement, apply_placement_plan
from silkroute.layout.authoring.pcb.placement_board import read_placed_board
from silkroute.layout.authoring.pcb.placement_check import check_placement
HERE = Path(__file__).resolve().parent
KW = {"schematic": False, "generate_pours": True}
def poses(pcb):
    b = read_placed_board(pcb)
    return {p.ref: (round(p.at[0], 4), round(p.at[1], 4), round(p.rot % 360, 3), p.side) for p in b.parts.values()}, b.outline
rows = []
for name in ("afe4ch", "rp2040_min", "rs485_node", "daq_node"):
    spec = json.loads((WT / f"experiments/authoring_ab_1792/specs/{name}.spec.json").read_text())
    d1, d2 = HERE / f"e2/{name}/direct", HERE / f"e2/{name}/planned"
    for d in (d1, d2): d.mkdir(parents=True, exist_ok=True)
    t = time.time(); r1 = authoring.build_project(spec, str(d1), project_name=name, place_board=True, **KW); t_direct = time.time() - t
    t = time.time(); plan = plan_placement(spec, d2 / f"{name}.kicad_pcb", place_board=True, write=True); t_plan = time.time() - t
    posed, applied = apply_placement_plan(spec, plan)
    t = time.time(); r2 = authoring.build_project(posed, str(d2), project_name=name, place_board=False, **KW); t_planned = time.time() - t
    p1, o1 = poses(d1 / f"{name}.kicad_pcb"); p2, o2 = poses(d2 / f"{name}.kicad_pcb")
    diff = {r: (p1.get(r), p2.get(r)) for r in sorted(set(p1) | set(p2)) if p1.get(r) != p2.get(r)}
    c1 = check_placement(d1 / f"{name}.kicad_pcb", run_drc=False); c2 = check_placement(d2 / f"{name}.kicad_pcb", run_drc=False)
    h = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()[:12]
    row = {"board": name, "parts": len(p1), "ok_direct": r1.get("ok"), "ok_planned": r2.get("ok"),
           "pose_diffs": len(diff), "diff_sample": dict(list(diff.items())[:4]),
           "outline_same": [round(v, 3) for v in o1] == [round(v, 3) for v in o2] if o1 and o2 else (o1, o2),
           "outline": (o1, o2), "byte_identical": h(d1 / f"{name}.kicad_pcb") == h(d2 / f"{name}.kicad_pcb"),
           "check_direct": c1.get("errors"), "check_planned": c2.get("errors"),
           "plan_errors": plan["errors"], "plan_warnings": plan["warnings"],
           "applied": len(applied["applied"]), "not_in_plan": applied["not_in_plan"],
           "t_direct_s": round(t_direct, 1), "t_plan_s": round(t_plan, 2), "t_planned_build_s": round(t_planned, 1),
           "warn_direct": len(r1.get("warnings") or []), "warn_planned": len(r2.get("warnings") or [])}
    rows.append(row); print(json.dumps(row, default=str), flush=True)
(HERE / "e2.json").write_text(json.dumps(rows, indent=1, default=str))

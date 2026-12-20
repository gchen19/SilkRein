"""E6 (#381): a build_pcb-level plan vs a build_project-level plan on a recipe build."""
import hashlib, json, sys, time
from pathlib import Path
WT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WT / "kicad_mcp")); sys.path.insert(0, str(WT / "kicad_mcp" / "tests"))
import kicad_mcp
assert str(WT) in kicad_mcp.__path__[0]
import max38641_build as m
from kicad_mcp.authoring import build_project
from silkroute.authoring.authoring.placement_plan_project import plan_project_placement
from silkroute.layout.authoring.pcb.placement_board import read_placed_board
from silkroute.layout.authoring.pcb.placement_plan import apply_placement_plan, plan_placement
HERE = Path(__file__).resolve().parent
KW = {"place_board": True, "use_library_recipes": True, "schematic": False}
def poses(pcb):
    return {r: (round(p.at[0], 4), round(p.at[1], 4), round(p.rot % 360, 3), p.side) for r, p in read_placed_board(pcb).parts.items()}
def plan_poses(plan):
    return {r: (p["x_mm"], p["y_mm"], round(p["rotation_deg"] % 360, 3), "B" if p["layer"].startswith("B") else "F") for r, p in plan["parts"].items()}
def diff(a, b): return sorted(r for r in set(a) | set(b) if a.get(r) != b.get(r))
sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()[:12]
d = {k: HERE / k for k in ("direct", "pcb_level", "proj_level", "planned")}
for v in d.values(): v.mkdir(exist_ok=True)
t = time.time(); r = build_project(m.spec(), str(d["direct"]), project_name="x", **KW); t_direct = time.time() - t
A = poses(d["direct"] / "x.kicad_pcb")
low = plan_placement(m.spec(), d["pcb_level"] / "x.kicad_pcb", place_board=True)
t = time.time(); high = plan_project_placement(m.spec(), d["proj_level"], project_name="x", write=True, **KW); t_plan = time.time() - t
posed, applied = apply_placement_plan(m.spec(), high)
r2 = build_project(posed, str(d["planned"]), project_name="x", **{**KW, "place_board": False})
B = poses(d["planned"] / "x.kicad_pcb")
print(json.dumps({"parts": len(A), "recipe": r["layout_recipes"].get("matched_ics"), "anchored": r["layout_recipes"].get("anchored_refs"),
  "pcb_level_plan_vs_board": diff(A, plan_poses(low)), "project_level_plan_vs_board": diff(A, plan_poses(high)),
  "sources": high["sources"], "anchor_refs": sorted(k for k, v in high["parts"].items() if v["source"] == "anchor"),
  "planned_build_vs_direct_poses": diff(A, B), "byte_identical": sha(d["direct"] / "x.kicad_pcb") == sha(d["planned"] / "x.kicad_pcb"),
  "files_written_by_plan": sorted(p.name for p in d["proj_level"].iterdir()), "plan_errors": high["errors"], "plan_warnings": high["warnings"],
  "t_direct_s": round(t_direct, 2), "t_plan_s": round(t_plan, 2), "ok": (r.get("ok"), r2.get("ok"))}, indent=1))

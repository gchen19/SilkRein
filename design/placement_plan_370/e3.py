"""E3: plan rules on agent-authored specs vs check_placement on the boards they emitted."""
import json, sys, time, shutil, traceback
from pathlib import Path
WT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WT / "kicad_mcp"))
import kicad_mcp
assert str(WT) in kicad_mcp.__path__[0]
from silkroute.layout.authoring.pcb.placement_plan import plan_placement
from silkroute.layout.authoring.pcb.placement_board import read_placed_board
from silkroute.layout.authoring.pcb.placement_check import check_placement
import silkroute.layout.authoring.pcb.placement_rules as _pr, silkroute.layout.authoring.pcb.placement_check as _pc
_pr._MAX_ROWS = _pc._MAX_ROWS = 10**6
HERE = Path(__file__).resolve().parent
AB = WT / "experiments/authoring_ab_1792"
rows = []
for specf in sorted(AB.glob("runs*/*/*/*.spec.json")):
    name = specf.name.split(".")[0]; run = specf.parent
    pcb = run / f"{name}.kicad_pcb"
    if not pcb.exists(): continue
    row = {"run": str(run.relative_to(AB)), "board": name}
    try:
        spec = json.loads(specf.read_text())
        tmp = HERE / "e3" / row["run"].replace("/", "__"); tmp.mkdir(parents=True, exist_ok=True)
        for ext in (".kicad_pro", ".constraints.json"):
            if (run / (name + ext)).exists(): shutil.copy(run / (name + ext), tmp / (name + ext))
        t = time.time(); pb = (tmp / (name + ".constraints.json")).exists(); row["place_board"] = pb
        plan = plan_placement(spec, tmp / f"{name}.kicad_pcb", place_board=pb, write=True); row["sources"] = plan["sources"]; row["plan_s"] = round(time.time() - t, 2)
        b = read_placed_board(pcb)
        row["rot_match"] = sum(1 for r, p in plan["parts"].items() if r in b.parts and abs(((p["rotation_deg"] - b.parts[r].rot) + 180) % 360 - 180) < 0.01)
        same = sum(1 for r, p in plan["parts"].items() if r in b.parts and abs(p["x_mm"] - b.parts[r].at[0]) < 0.011 and abs(p["y_mm"] - b.parts[r].at[1]) < 0.011)
        row["parts"] = len(plan["parts"]); row["pose_match"] = same; row["board_parts"] = len(b.parts)
        chk = check_placement(pcb, run_drc=False)
        R = plan["rules"]
        row["plan"] = {k: v["count"] for k, v in R.items()}
        row["plan_errors"], row["plan_warnings"] = plan["errors"], plan["warnings"]
        row["board_counts"], row["board_errors"] = chk["counts"], chk["errors"]
        pc = {frozenset(r["refs"]) for r in R["collisions"]["rows"]}
        ps = {frozenset(r["refs"]) for r in R["spacing"]["rows"]}
        bo = {frozenset(r["refs"]) for r in chk.get("courtyard_overlaps", [])}
        bp = {frozenset(x.split(".")[0] for x in r["pads"]) for r in chk.get("pad_conflicts", [])}
        bp = {s for s in bp if len(s) == 2}
        bad = bo | bp
        row["pairs"] = {"plan_collisions": len(pc), "plan_spacing": len(ps), "board_bad": len(bad),
                        "both": len(pc & bad), "plan_only": sorted(map(sorted, pc - bad))[:6],
                        "board_only": sorted(map(sorted, bad - pc))[:6], "board_only_in_spacing": len((bad - pc) & ps)}
        m = plan["measured"]
        row["crystals"] = [(c["ref"], c["distance_mm"]) for c in m["crystals"]]
        d = [x["distance_mm"] for x in m["decouplers"]]
        row["decaps"] = {"n": len(d), "far": R["decoupler_far"]["count"], "median": round(sorted(d)[len(d)//2], 2) if d else None, "max": max(d) if d else None}
        row["companions"] = [(c["ref"], c["distance_mm"]) for c in m["companions"]]
        row["connectors"] = [(c["ref"], c["gap_mm"]) for c in m["connectors"]]
    except Exception as exc:
        row["error"] = f"{type(exc).__name__}: {exc}"[:300]; traceback.print_exc()
    rows.append(row); print(json.dumps(row), flush=True)
(HERE / "e3.json").write_text(json.dumps(rows, indent=1))

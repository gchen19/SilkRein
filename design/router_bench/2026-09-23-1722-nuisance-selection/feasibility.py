"""SR-1722 feasibility: on the DEFAULT recipe path (intent refine, no explicit placer),
do placer_overrides nuisance members still move the board?"""
import hashlib, json, sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
sys.path.insert(0, "scripts"); sys.path.insert(0, str(Path(__file__).parent))
import router_bench as RB
from kicad_mcp.authoring.recipes.place_nuisance import nuisance_members as members

def one(args):
    board, i, m, work = args
    from render_nogold_placements import _load
    from render_nogold_wiring import _route_plan
    stem, module = RB.resolve(board)
    spec, recipe, bound, lib = _load(board, stem, module)
    rec = json.loads((RB.LIB / f"{stem}.json").read_text())
    rspec, kw, _ = _route_plan(spec, rec)
    d = Path(work) / board / f"m{i}"
    try:
        res = RB.build_project(rspec, d, project_name=board, place_board=True, layout_recipes=[rec],
                               extra_lib_symbols=lib, signal_taxonomy=True, engine="legacy",
                               placer_overrides=m if i else None, **kw)
        pcb = Path(res["files"]["pcb"])
        obj = ((res.get("recipe_report") or {}).get("placement_objective")
               or (res.get("recipe_report") or {}).get("objective"))
        return {"board": board, "i": i, "m": m, "sha": hashlib.sha256(pcb.read_bytes()).hexdigest()[:12],
                "objective": obj, "keys": sorted((res.get("recipe_report") or {}).keys())[:30]}
    except Exception as e:
        return {"board": board, "i": i, "error": f"{type(e).__name__}: {e}"[:300]}

if __name__ == "__main__":
    work = sys.argv[1]
    jobs = [(b, i, m, work) for b in sys.argv[2:] for i, m in enumerate(members(8))]
    with ProcessPoolExecutor(8) as pool:
        for r in pool.map(one, jobs):
            print(json.dumps(r), flush=True)

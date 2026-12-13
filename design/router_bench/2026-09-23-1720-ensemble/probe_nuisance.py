"""Which nuisance knob changes move the pre-route board (sha), per board?"""
import json, sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
sys.path.insert(0, "scripts")
import ensemble_ab as E

VARIANTS = [{}] + [{k: v} for k, vs in {
    "cluster_gap_mm": (1.0, 2.0),
    "inter_cluster_gap_mm": (4.0, 6.0),
    "board_margin_mm": (1.5, 2.5),
    "rel_anchor_gap_mm": (0.25, 0.75),
    "pack_aspect": (1.2, 1.6),
    "grid_mm": (0.25,),
}.items() for v in vs]

def one(args):
    board, i, v = args
    try:
        ctx = E.build_pre(board, {"pack_order": "height", **v},
                          Path(sys.argv[1]) / board / f"v{i}", E.RB.KiCadCli())
        return {"board": board, "i": i, "v": v, "sha": ctx["pre_sha"]}
    except Exception as exc:
        return {"board": board, "i": i, "v": v, "error": f"{type(exc).__name__}: {exc}"[:200]}

if __name__ == "__main__":
    jobs = [(b, i, v) for b in sys.argv[2:] for i, v in enumerate(VARIANTS)]
    with ProcessPoolExecutor(8) as pool:
        for r in pool.map(one, jobs):
            print(json.dumps(r), flush=True)

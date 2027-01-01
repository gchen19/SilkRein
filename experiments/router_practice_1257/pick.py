"""Choose the main and practice boards (#1257) by rule, before any agent runs.

    pick.py <boards.json> [--jobs 6]

Pool: the boards of #1054's ``causes/``, which are not among the twelve unseen ones. A board
with custom rules is left out, since neither form of the problem file has them.

Main: the six on which the eight pilot routers, with corrected facts, left the largest median
share open; not the six main boards of the last trial, which its agents mostly finished clean.
Practice: three more for each main board, one after the other the board of the rest of the pool
that shows most features not seen yet (``SEEN``); between equals the one with more connections.
The features are kinds of thing that a router has to handle. The unseen boards had no part in it.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / "router_brief_1054"
sys.path[:0] = [str(HERE), str(OLD), str(OLD / "causes"), str(OLD / "pilot"),
                str(HERE.parents[1] / "kicad_mcp/scripts")]

ROWS = (HERE.parents[1] / "design/router_bench/2026-12-28-1054-router-brief/causes_rows.jsonl")
#: Feature: does a board (its problem file and the counts of ``causes/facts.py``) have it?
SEEN = {
    "two copper layers": lambda p, f: f["layers"] == 2,
    "six or more copper layers": lambda p, f: f["layers"] >= 6,
    "an inner layer for signals": lambda p, f: any(
        ly["signals_allowed"] for ly in p["layers"][1:-1]),
    "500 connections or more": lambda p, f: f["connections"] >= 500,
    "mask opening wider than the clearance": lambda p, f: f["mask_wider"] > 0,
    "hole distance larger at vias": lambda p, f: f["via_hole_rules"] > 0,
    "hole distance larger at pads": lambda p, f: f["pad_hole_rules"] > 0,
    "bare holes": lambda p, f: f["bare_holes"] > 0,
    "keepout for tracks or vias": lambda p, f: f["keepouts"] > 0,
    "keepout with an open middle": lambda p, f: any(k["holes"] for k in p["keepouts"]),
    "cutout": lambda p, f: f["cutouts"] > 0,
    "outline not closed": lambda p, f: not f["closed"],
    "pads with a clearance of their own": lambda p, f: f["own_clearance"] > 0,
    "drawn copper": lambda p, f: f["graphics"] > 0,
    "pour on a signal layer": lambda p, f: f["signal_pours"] > 0,
    "pads of custom shape": lambda p, f: any("polygons" in q["copper"] for q in p["pads"]),
    "pads that no pour joins": lambda p, f: any(q.get("pour") == "none" for q in p["pads"]),
    "parts at odd angles": lambda p, f: any(q["copper"]["angle"] % 90 > 0.01 for q in p["pads"]),
    "several net classes": lambda p, f: len({n["class"] for n in p["nets"]}) > 1,
    "differential pairs": lambda p, f: bool(p["pairs"]),
}


def look(source: str) -> tuple[list[str], int, bool]:
    """``(features, connections, custom rules)`` of the board in that folder."""
    import backtest as bt
    import facts
    from silkrein.layout.authoring.pcb.router_brief.problem import problem
    with tempfile.TemporaryDirectory() as tmp:
        v = bt.stripped_view(Path(source), Path(tmp))
        p = problem(v)
        f = facts.facts(p, v)
        custom = f["custom"] or Path(source).with_suffix(".kicad_dru").is_file()
        return [k for k, has in SEEN.items() if has(p, f)], f["connections"], custom


def main() -> int:
    import router_bench_corpus as corpus
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("out", type=Path)
    ap.add_argument("--jobs", type=int, default=6)
    a = ap.parse_args()
    old = json.loads((OLD / "trial/boards.json").read_text())["boards"]
    far = [b for b in old if b["name"].startswith("far")]
    before = {b["board"] for b in old if b["name"].startswith("own")}
    rows = [json.loads(x) for x in ROWS.read_text().splitlines()]
    left = {}
    for r in rows:
        if r["form"] == "every":
            left.setdefault(r["board"], []).append(min(1, r["open"] / r["connections"]))
    pool = [b for b in json.loads((OLD / "causes/chosen.json").read_text())["boards"]
            if b["name"] in left and b["board"] not in {x["board"] for x in far}]
    def at(b: dict) -> str:
        return str(corpus.cache_root() / b["list"] / b["board"] / "board.kicad_pcb")
    with ProcessPoolExecutor(a.jobs) as ex:
        seen = list(ex.map(look, [at(b) for b in [*pool, *far]]))
    for b, (has, size, custom) in zip([*pool, *far], seen, strict=True):
        b |= {"has": has, "connections": size, "custom": custom}
    pool = [b for b in pool if not b["custom"]]
    share = {b["name"]: median(left[b["name"]]) for b in pool}
    mains = sorted((b for b in pool if b["board"] not in before),
                   key=lambda b: (-share[b["name"]], b["name"]))[:6]
    out = {"what": "written by pick.py; main1-main6 are the main boards, far01-far12 are never "
                   "given to agents", "mains": [], "far": []}
    used = {}
    for k, m in enumerate(mains, 1):
        got, extra = set(m["has"]), []
        for _ in range(3):
            rest = [b for b in pool if b is not m and b not in extra]
            best = max(rest, key=lambda b: (len(set(b["has"]) - got), b["connections"]))
            extra.append(best)
            got |= set(best["has"])
        for b in (m, *extra):
            used[b["name"]] = b
        out["mains"].append({"name": f"main{k}", "board": m["name"],
                             "open_share_before": round(share[m["name"]], 4),
                             "practice": [b["name"] for b in extra],
                             "features_alone": sorted(m["has"]), "features_of_four": sorted(got)})
    keys = ("name", "list", "board", "connections", "has")
    out["boards"] = [{k: b[k] for k in keys} for _, b in sorted(used.items())]
    out["far"] = [{k: b[k] for k in keys} for b in far]
    a.out.write_text(json.dumps(out, indent=1) + "\n")
    for m in out["mains"]:
        print(m["name"], used[m["board"]]["board"], used[m["board"]]["connections"],
              f"{m['open_share_before']:.3f} open; practice",
              [(used[n]["board"], used[n]["connections"]) for n in m["practice"]],
              f"features {len(m['features_alone'])} -> {len(m['features_of_four'])} of {len(SEEN)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

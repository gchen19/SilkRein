#!/usr/bin/env python3
"""SR-1082 — should ``autoroute(board_edge_clearance_mm=…)`` default ON?

Controlled A/B on the gallery boards where parts actually sit near an edge.

**Why not `fr_residual_count.py`.** That harness answers a different question:
its `after` number is `unconnected_items` only and its own header calls it
"SHORT- and DRC-BLIND". The edge ring's entire benefit is a **DRC error class**
(`copper_edge_clearance`), so a residual-only measurement would show the ring's
cost and none of its benefit. Every arm here DRCs the routed board and counts
violations **by type**.

**The placement is held FIXED.** The board is built ONCE per run and both arms
route that same `.kicad_pcb`, so the only difference between them is the keepout
ring — no placement variance to confound the delta. Arms are **interleaved**
(off, on, off, on, …) rather than blocked, so machine load drifts across both
equally.

`FANOUT=0` FR-alone is the arm: the manufacturable one. Never quote these
against a full-flow number (SR-118's lesson) — the arm is printed on every row.

    cd kicad_mcp
    FREEROUTING_JAVA=~/.local/opt/jdk25/bin/java \
        .venv/bin/python scripts/edge_ring_ab.py <board> [reps=3] [--mm 0.5]

One JSON line per (rep, arm), flushed, so a killed run keeps every sample.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
for p in (str(PKG), str(HERE), str(PKG / "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

from render_nogold_wiring import _best_seed                        # noqa: E402
from kicad_mcp.authoring import build_project                      # noqa: E402
from kicad_mcp.autorouter import FreeroutingJarBackend, autoroute  # noqa: E402
from kicad_mcp.cli import KiCadCli                                 # noqa: E402
from silkrein.core.run_report import require_report  # noqa: E402


def drc_census(routed: Path, cli: KiCadCli) -> dict:
    """``unconnected`` + ERROR-severity violations **by type**. The by-type split
    is the whole point: `copper_edge_clearance` is the class the ring targets,
    and any OTHER type appearing is the ring's cost."""
    rep = require_report(cli.drc(routed, report_path=routed.with_suffix(".drc.json"),
                                 schematic_parity=False, rules_from=routed))
    unc = rep.get("unconnected_items", []) or []
    errs = [v for v in rep.get("violations", []) if v.get("severity") == "error"]
    kinds: dict[str, int] = {}
    for v in errs:
        kinds[str(v.get("type"))] = kinds.get(str(v.get("type")), 0) + 1
    return {"unconnected": len(unc), "drc_errors": len(errs), "drc_kinds": kinds,
            "edge_violations": kinds.get("copper_edge_clearance", 0),
            "floor": len(unc) + len(errs)}


def count_copper(pcb: Path) -> dict:
    import math
    import re
    txt = pcb.read_text()
    # KiCad writes "(via\n…" — count("(via ") is always 0 (recorded trap).
    vias = len(re.findall(r"\(via\s", txt))
    seg = re.compile(r"\(segment\s*\(start (-?[\d.]+) (-?[\d.]+)\)\s*\(end (-?[\d.]+) (-?[\d.]+)\)")
    length = sum(math.hypot(float(m.group(3)) - float(m.group(1)),
                            float(m.group(4)) - float(m.group(2)))
                 for m in seg.finditer(txt))
    return {"vias": vias, "track_mm": round(length, 2)}


def main(name: str, reps: int, mm: float) -> int:
    backend = FreeroutingJarBackend()
    ok, why = backend.available()
    if not ok:
        print(f"FR unavailable: {why}", file=sys.stderr)
        return 3
    if os.environ.get("FANOUT", "0") != "0":
        print("refusing to run: this A/B is defined at FANOUT=0 (FR-alone)",
              file=sys.stderr)
        return 2
    cli = KiCadCli()

    module = next((m for n, _s, m, *_ in __import__("render_nogold_placements").PARTS
                   if n == name), None)
    spec, rec, lib, seed, _qual, build_kw, _strip = _best_seed(name, name, module)

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        res = build_project(spec, td / name, project_name=name, place_board=True,
                            layout_recipes=[rec], extra_lib_symbols=lib,
                            refine_seed=seed, signal_taxonomy=True, **build_kw)
        placed = Path(res["files"]["pcb"])
        print(json.dumps({"board": name, "seed": seed, "placed": str(placed),
                          "note": "one placement, both arms"}), flush=True)

        rows = []
        for rep in range(1, reps + 1):
            for arm, val in (("off", None), ("on", mm)):   # INTERLEAVED
                out = td / f"{name}.r{rep}.{arm}.kicad_pcb"
                t0 = time.time()
                r = autoroute(placed, backend, options={"threads": 1, "passes": 25},
                              timeout_s=3600, out_pcb=out,
                              board_edge_clearance_mm=val)
                row = {"board": name, "rep": rep, "arm": f"ring:{arm}",
                       "edge_clearance_mm": val, "fr_arm": "fr-alone(FANOUT=0)",
                       "secs": round(time.time() - t0, 1)}
                if not r.get("ok"):
                    row.update(ok=False, reason=r.get("reason"), stage=r.get("stage"))
                else:
                    row.update(ok=True, **drc_census(out, cli), **count_copper(out))
                rows.append(row)
                print(json.dumps(row), flush=True)

        summary = {"board": name, "reps": reps, "edge_clearance_mm": mm}
        for arm in ("ring:off", "ring:on"):
            a = [r for r in rows if r["arm"] == arm and r.get("ok")]
            if not a:
                summary[arm] = None
                continue
            summary[arm] = {
                "n": len(a),
                "unconnected": sorted({r["unconnected"] for r in a}),
                "edge_violations": sorted({r["edge_violations"] for r in a}),
                "drc_errors": sorted({r["drc_errors"] for r in a}),
                # the WORST sample is the floor (the SR-1045 ledger convention)
                "floor_worst": max(r["floor"] for r in a),
                "vias": sorted({r["vias"] for r in a}),
                "track_mm": sorted({r["track_mm"] for r in a}),
                "kinds": sorted({k for r in a for k in r["drc_kinds"]}),
            }
        print(json.dumps(summary), flush=True)
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    argv = [a for a in sys.argv[1:] if not a.startswith("--")]
    mm = 0.5
    if "--mm" in sys.argv:
        mm = float(sys.argv[sys.argv.index("--mm") + 1])
        argv = [a for a in argv if a != str(mm)]
    sys.exit(main(argv[0], int(argv[1]) if len(argv) > 1 else 3, mm))

#!/usr/bin/env python3
"""SR-2551 — the default path is byte-identical: route one board with the tree on
``PYTHONPATH`` at ``autoroute``'s defaults and print the routed board's SHA-256.

Run it from two trees (``origin/main`` and the branch) on the same input and
compare. Freerouting 2.5.0 is deterministic per configuration, so the control
is the same tree twice; ``--normalize`` also hashes the board with every uuid
blanked, for a tree pair whose only difference is pcbnew's random ids.

    cd <tree>/kicad_mcp
    PYTHONPATH=$PWD .venv/bin/python <this file> solar --work /tmp/x --tag main_1
    PYTHONPATH=$PWD .venv/bin/python <this file> a.kicad_pcb --work /tmp/x --tag br

``solar`` = the tree's ``solar_charger/solar_charger.kicad_pcb`` with its
tracks and vias stripped (the Phase 6b routing input). One Freerouting at a
time: refuses (exit 3) while another is live.
"""
from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import os
import re
import resource
import shutil
import sys
import time
from pathlib import Path

import kicad_mcp

# SR-2971: Freerouting's pass-cap memo is box-wide history keyed on the DSN — a board
# routed before runs capped and leaves its finish more time. Comparisons pin it off.
os.environ["SILKREIN_FR_PASS_CAPS"] = "off"
os.environ["SILKROUTE_FR_PASS_CAPS"] = "off"  # legacy-name: a base tree from before the rename

TREE = Path(kicad_mcp.__path__[0]).resolve().parents[1]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("board")
    ap.add_argument("--work", required=True)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--engine", default="freerouting")
    ap.add_argument("--timeout", type=float, default=600.0)
    ap.add_argument("--no-cooperative", action="store_true",
                    help="pure Freerouting (deterministic): no KRT finish pass")
    a = ap.parse_args()
    from kicad_mcp.autorouter import strip_tracks_and_vias
    from kicad_mcp.autorouter.freerouting import freerouting_busy
    from kicad_mcp.tools import routing

    work = Path(a.work) / a.tag
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    if a.board == "solar":
        src = TREE / "solar_charger" / "solar_charger.kicad_pcb"
        pcb = work / "solar_charger.kicad_pcb"
        strip_tracks_and_vias(src, pcb)
    else:
        src = Path(a.board)
        pcb = work / src.name
        shutil.copy2(src, pcb)
    shutil.copy2(src.with_suffix(".kicad_pro"), pcb.with_suffix(".kicad_pro"))
    if a.engine != "krt" and (busy := freerouting_busy()):
        print(f"REFUSED: another Freerouting is live: {busy}", file=sys.stderr)
        return 3
    t, load = time.time(), os.getloadavg()[0]
    res = routing.autoroute(str(pcb), out_pcb=str(work / "routed.kicad_pcb"),
                            timeout_s=a.timeout, engine=a.engine,
                            cooperative=not a.no_cooperative)
    ru = resource.getrusage(resource.RUSAGE_CHILDREN)
    out = Path(res.get("pcb_out") or work / "routed.kicad_pcb")
    data = out.read_bytes() if out.exists() else b""
    blank = re.sub(rb'\(uuid "[0-9a-fA-F-]+"\)', b'(uuid "")', data)
    print(json.dumps({
        "tag": a.tag, "tree": str(TREE), "board": a.board, "engine": a.engine,
        "cooperative": not a.no_cooperative,
        "has_fanout_param":
            "fanout" in inspect.signature(routing.autoroute).parameters,
        "input_sha256": hashlib.sha256(pcb.read_bytes()).hexdigest(),
        "routed_sha256": hashlib.sha256(data).hexdigest() if data else None,
        "routed_sha256_uuids_blanked": hashlib.sha256(blank).hexdigest() if data else None,
        "routed_bytes": len(data), "ok": res.get("ok"), "stage": res.get("stage"),
        "unconnected_after": res.get("unconnected_after"),
        "drc_errors_by_type": res.get("drc_errors_by_type"),
        "wall_s": round(time.time() - t, 1),
        "cpu_s": round(ru.ru_utime + ru.ru_stime, 1), "load1": load}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

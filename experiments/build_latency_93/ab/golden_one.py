"""#93 (after SR-3463) — one routine emit-golden fixture under PRODUCTION selection, in a fresh process.

    SILKROUTE_93_SKIP_PRIOR=0|1 PYTHONPATH=<tree>/kicad_mcp <venv>/python golden_one.py FIX OUTDIR

``golden.select_combo`` (registry pick, #102 ladder, ``open_lanes.after_rescue``, ship
guard: what a bare ``run_on_spec`` ships) then ``golden.emit_shipped``. Writes
``OUTDIR/<FIX>.json`` (passes, CPU s, combo, sheet sha256, open-lanes trace) and
``OUTDIR/sch/<FIX>.kicad_sch``.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time

import kicad_mcp  # noqa: F401 — path setup

import harness


def main() -> None:
    fix, outdir = sys.argv[1], sys.argv[2]
    harness.install()
    from silkroute.schematic.authoring.sch_gd.verification import golden
    os.makedirs(os.path.join(outdir, "sch"), exist_ok=True)
    c0, w0 = harness.cpu(), time.perf_counter()
    row = {"fixture": fix, "variant": harness.variant()}
    try:
        combo = golden.select_combo(fix)
        text = golden.emit_shipped(golden.load_spec(fix), combo)
        row["combo"] = combo
        row["sha"] = hashlib.sha256(text.encode()).hexdigest()
        # Is this the committed golden? (combo and canonical sheet, as check_emit_golden)
        gp, cp = golden._canon_path(fix), golden._combo_path(fix)
        row["golden_sheet_match"] = gp.exists() and golden.canonicalize(text) == gp.read_text()
        row["golden_combo_match"] = cp.exists() and json.loads(cp.read_text())["combo"] == combo
        with open(os.path.join(outdir, "sch", f"{fix}.kicad_sch"), "w") as fh:
            fh.write(text)
    except Exception as exc:  # noqa: BLE001 — record it, do not hide it
        row["error"] = f"{type(exc).__name__}: {exc}"
    row["passes"] = harness.STATE["n"]
    row["cpu_s"] = round(harness.cpu() - c0, 2)
    row["wall_s"] = round(time.perf_counter() - w0, 2)
    row["load"] = os.getloadavg()[0]
    row["trace"] = harness.take_trace()
    with open(os.path.join(outdir, f"{fix}.json"), "w") as fh:
        json.dump(row, fh, indent=1, sort_keys=True)
    print(f"RESULT {fix} passes={row['passes']} cpu={row['cpu_s']} "
          f"trials={len(row['trace'])} sha={row.get('sha', 'ERR')[:16]}", flush=True)


if __name__ == "__main__":
    main()

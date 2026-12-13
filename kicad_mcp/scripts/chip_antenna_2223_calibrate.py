#!/usr/bin/env python
"""SR-2223 — calibrate a chip-antenna surrogate on its vendor EVB and record it.

    PYTHONPATH=kicad_mcp python kicad_mcp/scripts/chip_antenna_2223_calibrate.py \
        --mpn 2450AT18A0100001E --out /tmp/cal_2450AT18.json [--record]

Every solve runs under ``flock /tmp/silkroute-openems.lock`` (openEMS is
single-tenant on the box) and the script refuses to start inside the nightly
``openems-solver`` lane's window (13:00Z–17:30Z). Run it detached
(``setsid … > log 2>&1 &``) and poll the log; a calibration is 4–10 solves at
3–8 min each on the gate mesh.

``--record`` writes the result into ``footprints/data/chip_antenna_calibration.json``
(the sidecar the solve stage reads) — only do that from a worktree you intend
to commit, and only after reading ``meets`` and ``stop_reason``.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import fcntl
import json
import sys
import time
from pathlib import Path

LOCK = "/tmp/silkroute-openems.lock"


def refuse_in_nightly_window() -> None:
    now = _dt.datetime.now(_dt.timezone.utc)
    if (now.hour, now.minute) >= (13, 0) and (now.hour, now.minute) < (17, 30):
        sys.exit("refusing: inside the nightly openems-solver window (13:00Z-17:30Z)")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--mpn", default="2450AT18A0100001E")
    ap.add_argument("--out", required=True, help="JSON of the full calibration result")
    ap.add_argument("--record", action="store_true",
                    help="also write footprints/data/chip_antenna_calibration.json")
    ap.add_argument("--max-solves", type=int, default=10)
    ap.add_argument("--eps-start", type=float, default=60.0, help="eps_r_block start")
    ap.add_argument("--seed", action="append", default=[],
                    help="eps_r_block:err_pct point already measured on this rig (repeatable)")
    ap.add_argument("--end-criteria", type=float, default=1e-5,
                    help="engine ring-down criterion (1e-4 halves a high-Q solve; f_res is robust)")
    ap.add_argument("--stub", type=float, default=None, help="stub_len_mm (default: package)")
    ap.add_argument("--f-tol-pct", type=float, default=1.0)
    args = ap.parse_args()
    refuse_in_nightly_window()
    from kicad_mcp.openems.chip_antenna import calibrate_chip_surrogate

    with open(LOCK, "w") as lk:
        print("waiting for the openEMS lock", flush=True)
        fcntl.flock(lk, fcntl.LOCK_EX)
        print("lock taken", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), flush=True)
        t0 = time.time()
        r = calibrate_chip_surrogate(
            args.mpn, f_tol_pct=args.f_tol_pct, max_solves=args.max_solves,
            eps_r_start=args.eps_start, stub_len_mm=args.stub,
            end_criteria=args.end_criteria,
            seed=[tuple(float(v) for v in sp.split(":")) for sp in args.seed],
            record=args.record)
    r["wall_s"] = round(time.time() - t0, 1)
    Path(args.out).write_text(json.dumps(r, indent=1, default=str))
    print(json.dumps({k: r.get(k) for k in
                      ("ok", "error", "converged", "params", "residual_pct", "meets",
                       "stop_reason", "n_solves", "wall_s", "record_path")},
                     indent=1, default=str))
    for row in r.get("history", []):
        print(f"  {row['params']}  f_res {row.get('f_res_hz')}  det {row.get('detuning_pct')} %"
              f"  in-band max {((row.get('in_band') or {}).get('max_db'))} dB"
              f"  eta {row.get('eta_rad')}  health {row.get('engine_health')}")
    return 0 if r.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python
"""SR-2223 lane B3 — the ground-plane sweep: the calibrated 2450AT18 surrogate on
20 mm-wide planes of several lengths. The EVB point (39.5 mm) is the known
answer; the table lands in ``design/openems_2223_chip_antenna_surrogate_*.md``.

    PYTHONPATH=kicad_mcp python kicad_mcp/scripts/chip_antenna_2223_sweep.py \
        --out /tmp/sweep_2450AT18.json [--planes 15 25 39.5 60 90] [--cal cal.json]

Parameters come from the recorded calibration (``footprints/data/
chip_antenna_calibration.json``) unless ``--cal`` names a calibration result
JSON. Same lock and nightly-window rules as the calibrate script.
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
    ap.add_argument("--out", required=True)
    ap.add_argument("--planes", type=float, nargs="+", default=[15.0, 25.0, 39.5, 60.0, 90.0])
    ap.add_argument("--cal", default=None, help="calibration result JSON (else the sidecar)")
    args = ap.parse_args()
    refuse_in_nightly_window()
    from kicad_mcp.openems.chip_antenna import ground_plane_sweep, load_calibration

    if args.cal:
        params = json.loads(Path(args.cal).read_text())["params"]
    else:
        rec = load_calibration(args.mpn)
        if rec is None:
            sys.exit(f"{args.mpn}: no recorded calibration; pass --cal")
        params = rec["params"]
    with open(LOCK, "w") as lk:
        print("waiting for the openEMS lock", flush=True)
        fcntl.flock(lk, fcntl.LOCK_EX)
        print("lock taken", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), flush=True)
        r = ground_plane_sweep(args.mpn, params, args.planes)
    Path(args.out).write_text(json.dumps(r, indent=1, default=str))
    print(f"params {params}")
    print("| plane (mm) | f_res (MHz) | vs 2450 | bw_10dB (MHz) | in-band max |S11| (dB) "
          "| eta_rad f0 | eta_rad f_res | R@res (ohm) | health | cells | wall (s) |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for row in r["rows"]:
        if not row["ok"]:
            print(f"| {row['plane_len_mm']:g} | FAILED: {row['error']} |")
            continue
        ib = row.get("in_band") or {}
        print(f"| {row['plane_len_mm']:g} | {row['f_res_hz'] / 1e6:.0f} "
              f"| {row['detuning_pct']:+.1f} % "
              f"| {(row['bw_10db_hz'] or 0) / 1e6:.0f} | {ib.get('max_db')} | {row['eta_rad']} "
              f"| {row['eta_rad_at_res']} | {row['r_at_res_ohm']} | {row['engine_health']} "
              f"| {row['cells']} | {row['wall_s']} |")
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())

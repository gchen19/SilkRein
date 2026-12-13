#!/usr/bin/env python
"""SR-2270 — the Q ladder: the chip-antenna surrogate on its vendor EVB with ONE
Q knob moved at a time from the calibrated point, every solve cached, and the
raw dip width / band-edge impedance / matched in-band max read off each.

    PYTHONPATH=kicad_mcp python kicad_mcp/scripts/chip_antenna_2270_q_ladder.py \\
        --state /path/to/state_dir --out /path/to/ladder.json \\
        --point tand:tan_d_block=0.05 --point strip:strip_width_mm=0.6 \\
        --point gap:gcpw_gap_mm=0.6 [--eps-r 33.846] [--wait-for-window]

Each ``--point`` is ``<name>:<knob>=<value>[,<knob>=<value>]`` on top of the
recorded (or ``--eps-r``) permittivity, two full meander layers, the package
stub. The recorded calibration's retained ``port_sweep`` is row 0 of the
table (``record``, no solve) so the ladder is read against the point it
starts from. Every solve runs under ``flock /tmp/silkroute-openems.lock``
(one at a time, per solve), refuses inside the nightly solver window unless
``--wait-for-window``, and is cached in ``--state`` by
:func:`chip_antenna_2251_match_calibrate.solve_key` so a killed run resumes.

What each row reports (all from the one solve, no re-solve): the RAW port's
block mode (``unmatched.f_res_hz``, the feature the knob may move), its dip
width at −6 and −3 dB (:func:`~kicad_mcp.openems.chip_antenna.s11_dip_width`),
Z at 2400 / 2450 / 2500 MHz, the raw and the tee-MATCHED in-band max |S11|
(tracked to the raw resonance — the tee has its own dip, SR-2251), the tuned
L-section's in-band max and −10 dB bandwidth, η_rad, engine health, wall.
The ranking the issue asks for: raw dip ≥ 60 MHz at −6 dB AND the matched
in-band max within 2 dB of the −9.5 dB bar; the winner is then re-calibrated
on ``unmatched.f_res_hz`` by ``chip_antenna_2251_match_calibrate.py --knob …``.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from chip_antenna_2251_match_calibrate import (  # noqa: E402
    _jsonable,
    _stamp,
    cached_simulate,
    nightly_window,
    parse_knobs,
)

BAND_READ_MHZ = (2400.0, 2450.0, 2500.0)
BAR_DB = -9.5
WIDTH_BAR_HZ = 60e6
BAR_SLACK_DB = 2.0


def _z_at(ps: dict, f_mhz: float) -> list | None:
    f = np.asarray(ps.get("f_hz") or [], dtype=float)
    if not f.size:
        return None
    k = int(np.argmin(np.abs(f - f_mhz * 1e6)))
    return [round(float(ps["re_z_ohm"][k]), 1), round(float(ps["im_z_ohm"][k]), 1)]


def row_from_result(name: str, knobs: dict, r: dict, *, solved: bool) -> dict:
    """One ladder row out of a solve result (or the record's ``measured``)."""
    un = r.get("unmatched") or {}
    ib = r.get("in_band") or {}
    m = r.get("matching") or {}
    tu = m.get("tuned") or {}
    ps = r.get("port_sweep") or {}
    d6 = r.get("raw_dip_6db") or {}
    d3 = r.get("raw_dip_3db") or {}
    if not d6 and ps.get("f_hz"):
        from kicad_mcp.openems.chip_surrogate_q import s11_dip_width
        near = un.get("f_res_hz") or r.get("f_res_hz")
        d6 = s11_dip_width(ps["f_hz"], ps["re_z_ohm"], ps["im_z_ohm"], near_hz=near)
        d3 = s11_dip_width(ps["f_hz"], ps["re_z_ohm"], ps["im_z_ohm"], level_db=-3.0,
                           near_hz=near)
    width6 = float(d6.get("width_hz") or 0.0)
    matched_max = ib.get("max_db")
    su = r.get("setup") or {}
    return {
        "name": name, "knobs": knobs, "solved": solved,
        "params": r.get("params"),
        "raw_f_res_mhz": round((un.get("f_res_hz") or r.get("f_res_hz") or 0) / 1e6, 2),
        "raw_detuning_pct": un.get("detuning_pct", r.get("detuning_pct")),
        "raw_f_res_from": un.get("f_res_from", r.get("f_res_from")),
        "raw_r_at_res_ohm": un.get("r_at_res_ohm", r.get("r_at_res_ohm")),
        "raw_dip_6db": d6, "raw_dip_3db": d3,
        "raw_dip_6db_width_mhz": round(width6 / 1e6, 2),
        "raw_dip_3db_width_mhz": round(float(d3.get("width_hz") or 0.0) / 1e6, 2),
        "z_at_band_mhz": {f"{f:g}": _z_at(ps, f) for f in BAND_READ_MHZ},
        "raw_in_band_max_db": (un.get("in_band") or {}).get("max_db", ib.get("max_db")),
        "matched_f_res_mhz": (round(r["f_res_hz"] / 1e6, 2)
                              if m.get("applied") and r.get("f_res_hz") else None),
        "matched_in_band_max_db": matched_max if m.get("applied") else None,
        "matched_tracked": m.get("tracked_hz"),
        "tuned_elements": [x.get("label") for x in tu.get("elements") or []],
        "tuned_in_band_max_db": tu.get("in_band_max_db"),
        "tuned_bw_10db_mhz": round((tu.get("bw_10db_hz") or 0.0) / 1e6, 1),
        "eta_rad": r.get("eta_rad"), "eta_rad_at_res": r.get("eta_rad_at_res"),
        "engine_health": (r.get("engine_health") or {}).get("verdict"),
        "cells": su.get("cells"), "wall_s": su.get("wall_s"),
        "nr_timesteps": su.get("nr_timesteps"),
        "meets": {
            "width_6db": width6 >= WIDTH_BAR_HZ,
            "matched_bar_within_2db": (matched_max is not None and m.get("applied")
                                       and matched_max <= BAR_DB + BAR_SLACK_DB),
        },
    }


def print_table(rows: list) -> None:
    print("| point | knobs | raw f_res (MHz) | vs f0 | feature | R@res | dip −6 / −3 dB (MHz) "
          "| Z 2400 / 2450 / 2500 (Ω) | in-band max raw / tee (dB) | tuned max / bw10 "
          "| η_rad f0 / f_res | health | wall (s) |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for w in rows:
        z = w["z_at_band_mhz"]

        def zs(v):
            return f"{v[0]:g} {'−' if v[1] < 0 else '+'} j{abs(v[1]):g}" if v else "—"

        print(f"| {w['name']} | {w['knobs'] or '—'} | {w['raw_f_res_mhz']} "
              f"| {w['raw_detuning_pct']:+.1f} % | {w['raw_f_res_from']} | {w['raw_r_at_res_ohm']} "
              f"| {w['raw_dip_6db_width_mhz']} / {w['raw_dip_3db_width_mhz']} "
              f"| {zs(z['2400'])} / {zs(z['2450'])} / {zs(z['2500'])} "
              f"| {w['raw_in_band_max_db']} / {w['matched_in_band_max_db']} "
              f"| {w['tuned_in_band_max_db']} / {w['tuned_bw_10db_mhz']} MHz "
              f"| {w['eta_rad']} / {w['eta_rad_at_res']} | {w['engine_health']} "
              f"| {w['wall_s']} |")


def parse_points(items: list) -> list:
    """``["tand:tan_d_block=0.05", …]`` → ``[(name, knobs), …]``."""
    points = []
    for it in items:
        name, _, spec = it.partition(":")
        if not name or not spec:
            sys.exit(f"--point wants <name>:<knob>=<value>[,…], got {it!r}")
        points.append((name, parse_knobs(spec.split(","))))
    return points


def record_row(e, rec: dict, matching) -> dict | None:
    """Row 0: the recorded calibration's retained sweep, re-graded (no solve)."""
    from kicad_mcp.openems.chip_antenna import regrade_result
    from kicad_mcp.openems.chip_surrogate_q import SURROGATE_KNOBS
    rec_params = rec.get("params") or {}
    m = dict(rec["measured"])
    m.setdefault("f0_hz", rec.get("f0_hz") or 2.45e9)
    m.setdefault("band_hz", rec.get("band_hz") or [2.4e9, 2.5e9])
    m.setdefault("layout", {"feed_in_plane_mm": 4.0, "feed_unreferenced_mm": 1.8,
                            **{k: rec_params.get(k) for k in
                               ("limb_mm", "limb2_mm", "limb3_mm", "load_nh", "eps_r_block")}})
    m.setdefault("params", rec_params)
    m.setdefault("in_band", {"bar_db": BAR_DB})
    rg = regrade_result(e, m, matching=matching)
    row = row_from_result(f"record ({(rec.get('rig') or {}).get('rig_version')})",
                          {k: rec_params.get(k) for k in SURROGATE_KNOBS
                           if rec_params.get(k) is not None}, rg, solved=False)
    row["wall_s"] = (rec["measured"].get("setup") or {}).get("wall_s")
    return row


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--mpn", default="2450AT18A0100001E")
    ap.add_argument("--state", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--point", action="append", default=[],
                    help="<name>:<knob>=<value>[,<knob>=<value>] (repeatable)")
    ap.add_argument("--eps-r", type=float, default=None,
                    help="eps_r_block for every point (default: the recorded value)")
    ap.add_argument("--end-criteria", type=float, default=1e-4)
    ap.add_argument("--matching", default="catalog")
    ap.add_argument("--no-record-row", action="store_true",
                    help="skip row 0 (the recorded calibration's retained sweep)")
    ap.add_argument("--wait-for-window", action="store_true")
    args = ap.parse_args()
    nightly_window(args.wait_for_window)
    from kicad_mcp.openems.chip_antenna import evb_geometry, load_calibration, resolve_entry

    e = resolve_entry(args.mpn)
    rec = load_calibration(e)
    rec_params = (rec or {}).get("params") or {}
    eps_r = (args.eps_r if args.eps_r is not None
             else float(rec_params.get("eps_r_block") or 33.846))
    pkg_w = float(e.package_mm.width)
    base = {"limb_mm": pkg_w, "limb2_mm": pkg_w, "limb3_mm": 0.0,
            "stub_len_mm": float(e.package_mm.length), "eps_r_block": round(eps_r, 3)}
    points = parse_points(args.point)
    state = Path(args.state)
    state.mkdir(parents=True, exist_ok=True)
    progress = state / "progress.json"
    log = json.loads(progress.read_text()) if progress.exists() else []
    matching = None if args.matching.lower() in ("none", "off", "") else args.matching
    sim = cached_simulate(state, log, end_criteria=args.end_criteria, matching=matching)
    geo = evb_geometry(e)
    rows = []
    if rec and not args.no_record_row and (rec.get("measured") or {}).get("port_sweep"):
        rows.append(record_row(e, rec, matching))
    t0 = time.time()
    print(f"[{_stamp()}] ladder on {e.mpn} EVB at eps_r {eps_r}: {[p[0] for p in points]} "
          f"(matching={matching!r}, state {state})", flush=True)
    for name, knobs in points:
        params = {**base, **knobs}
        r = sim(e, geo, params)
        if not r.get("ok"):
            rows.append({"name": name, "knobs": knobs, "solved": True, "ok": False,
                         "error": r.get("error")})
            print(f"[{_stamp()}] {name}: FAILED {r.get('error')}", flush=True)
            continue
        rows.append(row_from_result(name, knobs, r, solved=True))
        print(f"[{_stamp()}] {name}: " + json.dumps(
            {k: rows[-1][k] for k in ("raw_f_res_mhz", "raw_detuning_pct",
                                      "raw_dip_6db_width_mhz", "raw_dip_3db_width_mhz",
                                      "raw_in_band_max_db", "matched_in_band_max_db",
                                      "tuned_in_band_max_db", "tuned_bw_10db_mhz",
                                      "engine_health", "wall_s", "meets")}), flush=True)
    out = {"issue": 2270, "mpn": e.mpn, "entry_id": e.id, "eps_r_block": eps_r,
           "base_params": base, "matching": matching, "end_criteria": args.end_criteria,
           "bars": {"width_6db_hz": WIDTH_BAR_HZ, "matched_in_band_max_db": BAR_DB,
                    "slack_db": BAR_SLACK_DB},
           "rows": rows, "wall_s": round(time.time() - t0, 1), "recorded_at": _stamp()}
    Path(args.out).write_text(json.dumps(_jsonable(out), indent=1))
    print_table([w for w in rows if w.get("ok", True)])
    return 0


if __name__ == "__main__":
    sys.exit(main())

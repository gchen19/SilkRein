#!/usr/bin/env python
"""SR-2251 — re-calibrate a chip-antenna surrogate on its vendor EVB behind the
vendor matching network, RESUMABLY, and record it.

    PYTHONPATH=kicad_mcp python kicad_mcp/scripts/chip_antenna_2251_match_calibrate.py \\
        --state /path/to/state_dir --out /path/to/cal_2450AT18.json [--record]

Every solve runs under ``flock /tmp/silkroute-openems.lock`` (openEMS is
single-tenant on the box; the lock is taken PER SOLVE so other queued jobs
interleave) and the script refuses to start inside the nightly
``openems-solver`` lane's window (13:00Z–17:30Z) unless ``--wait-for-window``
makes it sleep until 17:31Z instead. Run it detached (``setsid nohup … &``)
and poll the log.

**Resumable.** Each solve is cached in ``--state`` as
``solve_<eps_r>_<stub>[_<knobs>].json`` (the full result, ``port_sweep``
included; the SR-2270 Q knobs ``--knob tan_d_block=0.05`` etc. are part of the
key when given, so an old cache stays valid for the default rig), and a
re-run with the same ``--state`` replays cached solves instead of re-solving
— the secant continues from where the previous run was killed. ``progress.json``
in the same directory is the running history. The result is also
``--out``; ``--record`` writes it into ``footprints/data/chip_antenna_calibration.json``
(the sidecar the solve stage reads) — only from a worktree you intend to
commit, and only after reading ``meets`` and ``stop_reason``.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import fcntl
import json
import sys
import time
from pathlib import Path

import numpy as np

LOCK = "/tmp/silkroute-openems.lock"
WINDOW = ((13, 0), (17, 30))


def _in_window(now: _dt.datetime) -> bool:
    hm = (now.hour, now.minute)
    return WINDOW[0] <= hm < WINDOW[1]


def nightly_window(wait: bool) -> None:
    now = _dt.datetime.now(_dt.timezone.utc)
    if not _in_window(now):
        return
    if not wait:
        sys.exit("refusing: inside the nightly openems-solver window (13:00Z-17:30Z); "
                 "pass --wait-for-window to sleep until 17:31Z")
    while _in_window(_dt.datetime.now(_dt.timezone.utc)):
        print("inside the nightly solver window, sleeping 60 s", flush=True)
        time.sleep(60)
    time.sleep(60)
    # SR-2377: the clock window is a guess — the job's start drifts with the
    # queue (10-29 it started 15:53Z). The local probe sees the job itself.
    from kicad_mcp.ci_solver_job import solver_job_busy, wait_until_free
    busy = solver_job_busy()
    if busy:
        if not wait:
            sys.exit("refusing: the nightly openems-solver job is running on this box "
                     f"(SR-2377):\n  {busy}\npass --wait-for-window to wait for it")
        wait_until_free(say=lambda m: print(m, flush=True))


def _jsonable(o):
    if isinstance(o, dict):
        return {str(k): _jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_jsonable(v) for v in o]
    if isinstance(o, np.ndarray):
        return [_jsonable(v) for v in o.tolist()]
    if isinstance(o, np.generic):
        return o.item()
    if isinstance(o, (str, int, float, bool)) or o is None:
        return o
    return str(o)


def _stamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def solve_key(params: dict) -> str:
    """The cache key of a solve: eps_r + stub, plus any SR-2270 knob the params
    carry (so the pre-SR-2270 caches keep their names)."""
    from kicad_mcp.openems.chip_antenna import SURROGATE_KNOBS
    key = (f"eps{float(params['eps_r_block']):.3f}"
           f"_stub{float(params['stub_len_mm']):.3f}")
    for k in SURROGATE_KNOBS:
        if params.get(k) is not None:
            key += f"_{k}{float(params[k]):g}"
    return key


def parse_knobs(items: list) -> dict:
    """``["tan_d_block=0.05", "strip_width_mm=0.6"]`` → ``{…}``; a name that is
    not a knob is refused here, before any solve."""
    from kicad_mcp.openems.chip_antenna import SURROGATE_KNOBS
    out = {}
    for it in items or []:
        name, _, val = it.partition("=")
        if name not in SURROGATE_KNOBS or not val:
            sys.exit(f"--knob wants <name>=<value> with name in {SURROGATE_KNOBS}, got {it!r}")
        out[name] = float(val)
    return out


def cached_simulate(state: Path, log: list, **fixed):
    """A ``simulate`` for :func:`calibrate_chip_surrogate` that replays a
    cached solve for the same parameters and otherwise solves under the
    lock and caches the full result."""
    from kicad_mcp.openems.chip_antenna import regrade_result, simulate_chip_antenna

    def sim(entry, geo, params, **kw):
        key = solve_key(params)
        path = state / f"solve_{key}.json"
        if path.exists():
            r = json.loads(path.read_text())
            if r.get("ok"):
                print(f"[{_stamp()}] replaying cached solve {path.name} (re-graded from its "
                      f"port_sweep behind matching={fixed.get('matching')!r})", flush=True)
                r = regrade_result(entry, r, matching=fixed.get("matching", "catalog"))
                r["replayed_from"] = str(path)
                return r
        print(f"[{_stamp()}] waiting for the openEMS lock for {key}", flush=True)
        with open(LOCK, "w") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            print(f"[{_stamp()}] lock taken; solving {params}", flush=True)
            t0 = time.time()
            r = simulate_chip_antenna(entry, geo, params, **fixed, **kw)
        r = _jsonable(r)
        r["solved_at"] = _stamp()
        path.write_text(json.dumps(r, indent=1))
        row = {"key": key, "ok": r.get("ok"), "error": r.get("error"),
               "f_res_mhz": (r.get("f_res_hz") or 0) / 1e6, "detuning_pct": r.get("detuning_pct"),
               "in_band_max_db": (r.get("in_band") or {}).get("max_db"),
               "unmatched_in_band_max_db": (((r.get("unmatched") or {}).get("in_band") or {})
                                            .get("max_db")),
               "tuned": {k: ((r.get("matching") or {}).get("tuned") or {}).get(k)
                         for k in ("in_band_max_db", "bw_10db_hz", "elements")},
               "health": (r.get("engine_health") or {}).get("verdict"),
               "wall_s": round(time.time() - t0, 1)}
        log.append(row)
        (state / "progress.json").write_text(json.dumps(log, indent=1))
        print(f"[{_stamp()}] solved {key}: {json.dumps(row)}", flush=True)
        return r
    return sim


def _print_table(r: dict) -> None:
    print("| eps_r_block | f_res (MHz) | vs f0 | feature | R@res "
          "| raw dip −6 / −3 dB (MHz) "
          "| in-band max |S11| matched / raw (dB) "
          "| tuned max / bw10 | eta_rad f0 / f_res | health | wall (s) |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for row in r.get("history", []):
        if not row.get("ok"):
            print(f"| {row['params'].get('eps_r_block')} | FAILED: {row.get('error')} |")
            continue
        ib = row.get("in_band") or {}
        un = (row.get("unmatched") or {}).get("in_band") or {}
        tu = (row.get("matching") or {}).get("tuned") or {}
        su = row.get("setup") or {}
        d6 = (row.get("raw_dip_6db") or {}).get("width_hz") or 0.0
        d3 = (row.get("raw_dip_3db") or {}).get("width_hz") or 0.0
        print(f"| {row['params']['eps_r_block']} | {(row.get('f_res_hz') or 0) / 1e6:.1f} "
              f"| {row.get('detuning_pct'):+.1f} % | {row.get('f_res_from')} "
              f"| {row.get('r_at_res_ohm')} "
              f"| {d6 / 1e6:.1f} / {d3 / 1e6:.1f} "
              f"| {ib.get('max_db')} / {un.get('max_db')} "
              f"| {tu.get('in_band_max_db')} / {((tu.get('bw_10db_hz') or 0) / 1e6):.0f} MHz "
              f"| {row.get('eta_rad')} / {row.get('eta_rad_at_res')} | {row.get('engine_health')} "
              f"| {su.get('wall_s')} |")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--mpn", default="2450AT18A0100001E")
    ap.add_argument("--state", required=True, help="directory for cached solves + progress")
    ap.add_argument("--out", required=True, help="JSON of the full calibration result")
    ap.add_argument("--record", action="store_true",
                    help="also write footprints/data/chip_antenna_calibration.json")
    ap.add_argument("--max-solves", type=int, default=4)
    ap.add_argument("--eps-start", type=float, default=None,
                    help="eps_r_block start (default: the recorded value, else 33.846)")
    ap.add_argument("--seed", action="append", default=[],
                    help="eps_r_block:err_pct point already measured on this rig (repeatable)")
    ap.add_argument("--end-criteria", type=float, default=1e-4)
    ap.add_argument("--f-tol-pct", type=float, default=1.0)
    ap.add_argument("--matching", default="catalog",
                    help="'catalog' (default), 'none', or an evb_values-style string")
    ap.add_argument("--knob", action="append", default=[],
                    help="SR-2270 Q knob held through the fit, name=value (repeatable: "
                         "tan_d_block, strip_width_mm, gcpw_gap_mm); default = the "
                         "record's knobs, else the SR-2223 rig")
    ap.add_argument("--wait-for-window", action="store_true",
                    help="sleep through the nightly solver window instead of refusing")
    args = ap.parse_args()
    nightly_window(args.wait_for_window)
    from kicad_mcp.openems.chip_antenna import calibrate_chip_surrogate, load_calibration

    state = Path(args.state)
    state.mkdir(parents=True, exist_ok=True)
    from kicad_mcp.openems.chip_antenna import SURROGATE_KNOBS
    rec = load_calibration(args.mpn)
    eps0 = args.eps_start
    if eps0 is None:
        eps0 = float((rec or {}).get("params", {}).get("eps_r_block") or 33.846)
    knobs = parse_knobs(args.knob) or {
        k: v for k, v in ((rec or {}).get("params") or {}).items()
        if k in SURROGATE_KNOBS and v is not None}
    progress = state / "progress.json"
    log = json.loads(progress.read_text()) if progress.exists() else []
    matching = None if args.matching.lower() in ("none", "off", "") else args.matching
    sim = cached_simulate(state, log, end_criteria=args.end_criteria, matching=matching)
    t0 = time.time()
    print(f"[{_stamp()}] calibrating {args.mpn} from eps_r {eps0} (matching={matching!r}, "
          f"knobs={knobs}, max {args.max_solves} solves, state {state})", flush=True)
    r = calibrate_chip_surrogate(
        args.mpn, f_tol_pct=args.f_tol_pct, max_solves=args.max_solves,
        eps_r_start=eps0, simulate=sim, knobs=knobs,
        seed=[tuple(float(v) for v in sp.split(":")) for sp in args.seed],
        record=args.record)
    r["wall_s"] = round(time.time() - t0, 1)
    r = _jsonable(r)
    Path(args.out).write_text(json.dumps(r, indent=1))
    print(json.dumps({k: r.get(k) for k in
                      ("ok", "error", "converged", "params", "residual_pct", "meets",
                       "stop_reason", "n_solves", "wall_s", "record_path")}, indent=1))
    m = r.get("matching") or {}
    print("matching:", json.dumps({k: m.get(k) for k in
                                   ("applied", "source", "topology", "z_port_at_f0_ohm",
                                    "z_in_at_f0_ohm", "s11_at_f0_db")}))
    print("tuned:", json.dumps(m.get("tuned")))
    _print_table(r)
    return 0 if r.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())

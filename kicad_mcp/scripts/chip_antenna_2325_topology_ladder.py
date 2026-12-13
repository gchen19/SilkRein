#!/usr/bin/env python
"""SR-2325 — the topology ladder: a second chip-antenna surrogate radiator on
the vendor EVB, one candidate at a time, each a secant calibration of the
block's permittivity with the topology knobs held (``layers``,
``top_plate_mm``, plus any SR-2270 knob), every solve cached and read the way
the SR-2270 Q ladder read its rows.

    PYTHONPATH=kicad_mcp python kicad_mcp/scripts/chip_antenna_2325_topology_ladder.py \\
        --state <dir> --out <ladder.json> \\
        --candidate A1:layers=1,strip_width_mm=0.3,top_plate_mm=1.0@20 \\
        --candidate B1:layers=1,strip_width_mm=0.6@95 \\
        [--eps-range 7,200] [--max-solves 4] [--wait-for-gate-train] [--wait-for-window]

A ``--candidate`` is ``<name>:<knob>=<value>[,…]@<eps_r_start>``. Exactly the
knobs named are held — an absent ``gcpw_gap_mm`` is the PACKAGE RULE slot
(0.263 mm on the 2450AT18), not the SR-2270 record's 1.0 mm; name it. For each,
:func:`calibrate_chip_surrogate` runs its secant on ``f_res(eps_r_block)``
(the RAW block mode, never the matched feature — SR-2251) with the catalog
tee applied by ``regrade_result`` on every row; the row carries the raw
dip's −6 / −3 dB width, R at the dip, Z across the band, the matched and
tuned in-band maxima, η_rad, engine health and wall. The bars are SR-2270's:
raw dip ≥ 60 MHz at −6 dB AND the matched in-band max within 2 dB of the
−9.5 dB bar. Nothing is recorded to the calibration sidecar here — a
candidate that meets both bars is re-recorded by hand on a new rig version.

Box etiquette: every solve takes ``/tmp/silkroute-openems.lock`` (per
solve, via :func:`cached_simulate`); ``--wait-for-gate-train`` waits until
``/tmp/kicad_mcp_gate_train.lock`` is free before the first solve;
``--wait-for-window`` sleeps through the nightly solver window AND while a
``nightly-heavy`` run is in progress on GitHub (the job does not take the
flock). Results are written after every candidate; ``--report`` prints the
tables from ``--out`` without solving.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from chip_antenna_2251_match_calibrate import (  # noqa: E402
    _jsonable,
    _stamp,
    cached_simulate,
    nightly_window,
)
from chip_antenna_2270_q_ladder import print_table, row_from_result  # noqa: E402

GATE_TRAIN_LOCK = "/tmp/kicad_mcp_gate_train.lock"


def parse_candidates(items: list) -> list:
    """``["A1:layers=1,strip_width_mm=0.3,top_plate_mm=1.0@20", …]`` →
    ``[(name, knobs, eps_start), …]``."""
    from kicad_mcp.openems.chip_antenna import SURROGATE_KNOBS
    out = []
    for it in items or []:
        name, _, rest = it.partition(":")
        spec, _, eps = rest.partition("@")
        if not name or not spec or not eps:
            sys.exit(f"--candidate wants <name>:<knob>=<v>[,…]@<eps_r_start>, got {it!r}")
        knobs = {}
        for kv in spec.split(","):
            k, _, v = kv.partition("=")
            if k not in SURROGATE_KNOBS or not v:
                sys.exit(f"knob {kv!r} is not one of {SURROGATE_KNOBS}")
            knobs[k] = int(v) if k == "layers" else float(v)
        out.append((name, knobs, float(eps)))
    return out


def wait_for_gate_train() -> None:
    """Block until no gate train holds its box-wide flock (the user's
    condition for starting this ladder)."""
    while True:
        with open(GATE_TRAIN_LOCK, "a") as fh:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                print(f"[{_stamp()}] gate train holds {GATE_TRAIN_LOCK}; sleeping 120 s",
                      flush=True)
                time.sleep(120)
                continue
            fcntl.flock(fh, fcntl.LOCK_UN)
        print(f"[{_stamp()}] gate-train lock is free", flush=True)
        return


def _gh_json(args: list) -> str:
    try:
        return subprocess.run(["gh", *args], capture_output=True, text=True,
                              timeout=60, check=False).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def nightly_job_running() -> bool:
    """True while a ``nightly-heavy`` run's **openems-solver job** is queued or
    in progress on GitHub (it solves on this box without the flock).  The
    JOB, not the run: the slow-regression and router-bench jobs queue behind
    it on the same runner for hours and never touch openEMS."""
    runs = _gh_json(["run", "list", "--workflow", "nightly-heavy.yml", "--limit", "2",
                     "--json", "databaseId,status",
                     "--jq", '.[]|select(.status!="completed")|.databaseId'])
    for run_id in runs.split():
        job = _gh_json(["run", "view", run_id, "--json", "jobs", "--jq",
                        '.jobs[]|select(.name|startswith("openems-solver"))|.status'])
        if any(s.strip() in ("in_progress", "queued") for s in job.splitlines()):
            return True
    return False


def wait_for_nightly(wait: bool) -> None:
    nightly_window(wait)
    while nightly_job_running():
        if not wait:
            sys.exit("refusing: a nightly-heavy run is in progress (its solver job "
                     "does not take the flock); pass --wait-for-window")
        print(f"[{_stamp()}] nightly-heavy run in progress; sleeping 300 s", flush=True)
        time.sleep(300)


def _rows_for(name: str, knobs: dict, r: dict, state: Path) -> list:
    """One table row per solve of a candidate, read from the cached full
    result (the calibration's history rows are summaries)."""
    from chip_antenna_2251_match_calibrate import solve_key
    rows = []
    for h in r.get("history", []):
        if not h.get("ok"):
            rows.append({"name": name, "knobs": knobs, "solved": False,
                         "error": h.get("error"), "params": h.get("params")})
            continue
        # The history row's params are the SOLVE's recorded ones (every knob
        # filled in); the cache was keyed on the REQUESTED ones — try both.
        hp = h.get("params") or {}
        asked = {"eps_r_block": hp.get("eps_r_block"), "stub_len_mm": hp.get("stub_len_mm"),
                 **knobs}
        try:
            full = None
            for key in (solve_key(asked), solve_key(hp)):
                f = state / f"solve_{key}.json"
                if f.exists():
                    full = json.loads(f.read_text())
                    break
            if full is None:
                raise OSError(f"no cache for {solve_key(asked)}")
        except (OSError, ValueError, KeyError) as exc:
            print(f"[{_stamp()}] no cached full result for {h.get('params')}: {exc!r}; "
                  f"reading the summary row", flush=True)
            full = h
        if isinstance(full.get("engine_health"), str):      # the summary row's form
            full = {**full, "engine_health": {"verdict": full["engine_health"]}}
        rows.append(row_from_result(f"{name} εr {h['params']['eps_r_block']}", knobs,
                                    full, solved=True))
    return rows


def _run_candidate(args, state: Path, log: list, name: str, knobs: dict,
                   eps0: float, eps_range: tuple, matching) -> dict:
    from kicad_mcp.openems.chip_antenna import calibrate_chip_surrogate
    cached = cached_simulate(state, log, end_criteria=args.end_criteria, matching=matching)

    def sim(entry, geo, params, **kw):
        # The nightly guard per SOLVE, not per candidate: a secant that starts
        # at 13:00Z must not put its third solve under the nightly job.
        wait_for_nightly(args.wait_for_window)
        return cached(entry, geo, params, **kw)

    n0, t0 = len(log), time.time()
    print(f"[{_stamp()}] candidate {name}: knobs={knobs} eps_r start {eps0}, "
          f"range {list(eps_range)}, max {args.max_solves} solves", flush=True)
    try:
        r = calibrate_chip_surrogate(
            args.mpn, f_tol_pct=args.f_tol_pct, max_solves=args.max_solves,
            eps_r_start=eps0, eps_r_range=eps_range, simulate=sim, knobs=knobs)
    except (ValueError, RuntimeError, OSError) as exc:
        r = {"ok": False, "error": repr(exc), "history": []}
    rows = _rows_for(name, knobs, r, state)
    engine_s = sum(float(x.get("wall_s") or 0) for x in log[n0:])
    c = {"name": name, "knobs": knobs, "eps_start": eps0, "ok": r.get("ok"),
         "error": r.get("error"), "stop_reason": r.get("stop_reason"),
         "n_solves": r.get("n_solves", len(r.get("history", []))),
         "params": r.get("params"), "residual_pct": r.get("residual_pct"),
         "meets": r.get("meets"), "measured": r.get("measured"),
         "rows": rows, "wall_s": round(time.time() - t0), "engine_s": round(engine_s),
         "finished": _stamp()}
    print(f"[{_stamp()}] {name} done: ok={c['ok']} stop={c['stop_reason']} "
          f"residual={c['residual_pct']} meets={c['meets']} engine {engine_s / 60:.0f} min",
          flush=True)
    ok_rows = [w for w in rows if w.get("solved")]
    if ok_rows:
        print_table(ok_rows)
    return _jsonable(c)


def _report(out: Path) -> int:
    doc = json.loads(out.read_text())
    for c in doc["candidates"]:
        print(f"\n### {c['name']} knobs={c['knobs']} eps_start={c['eps_start']} "
              f"→ {c.get('stop_reason')} ({c.get('n_solves')} solves, "
              f"{c.get('engine_s', 0) / 60:.0f} min engine)")
        print_table([w for w in c["rows"] if w.get("solved")])
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--mpn", default="2450AT18A0100001E")
    ap.add_argument("--state", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--candidate", action="append", default=[])
    ap.add_argument("--eps-range", default="7,200")
    ap.add_argument("--max-solves", type=int, default=4)
    ap.add_argument("--end-criteria", type=float, default=1e-4)
    ap.add_argument("--f-tol-pct", type=float, default=1.0)
    ap.add_argument("--matching", default="catalog")
    ap.add_argument("--wait-for-gate-train", action="store_true")
    ap.add_argument("--wait-for-window", action="store_true")
    ap.add_argument("--report", action="store_true")
    args = ap.parse_args()
    out = Path(args.out)
    if args.report:
        return _report(out)
    cands = parse_candidates(args.candidate)
    if not cands:
        sys.exit("no --candidate given")
    if args.wait_for_gate_train:
        wait_for_gate_train()
    state = Path(args.state)
    state.mkdir(parents=True, exist_ok=True)
    eps_range = tuple(float(v) for v in args.eps_range.split(","))
    matching = None if args.matching.lower() in ("none", "off", "") else args.matching
    progress = state / "progress.json"
    log = json.loads(progress.read_text()) if progress.exists() else []
    doc = {"issue": 2325, "mpn": args.mpn, "started": _stamp(), "eps_range": list(eps_range),
           "max_solves": args.max_solves, "end_criteria": args.end_criteria, "candidates": []}
    if out.exists():
        try:
            doc["candidates"] = [c for c in json.loads(out.read_text()).get("candidates", [])
                                 if c["name"] not in {n for n, _k, _e in cands}]
        except ValueError:
            pass
    for name, knobs, eps0 in cands:
        wait_for_nightly(args.wait_for_window)
        doc["candidates"].append(_run_candidate(args, state, log, name, knobs, eps0,
                                                eps_range, matching))
        doc["updated"] = _stamp()
        out.write_text(json.dumps(doc, indent=1))
    doc["finished"] = _stamp()
    out.write_text(json.dumps(doc, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())

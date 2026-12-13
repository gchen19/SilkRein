#!/usr/bin/env python
"""SR-2272 — A/B of the tuner's height knob on two real boards.

Two boards, the 2-D tuner (arm + tap) WITHOUT the height step as the control
and WITH it as the treatment, the band and bar declared, the polish on; then
ONE gate (SR-767, the emitted board, the oracle) on each board's winner — the
arm with more of the band covered, then the shallower worst in-band point,
read from the tuner's own ``coverage``; a tie goes to the control.

    PYTHONPATH=kicad_mcp python kicad_mcp/scripts/openems_2272_height_ab.py \\
        --out <results.json> --sim-dir <scratch> [--boards A B] [--arms on off] \\
        [--max-iter 10] [--skip-gates] [--report]

Boards: ``A`` is the SR-2192 sweep's control (BLE 2.44175 GHz, 0.6 mm trace on
1.6 mm FR4 εr 4.4 tan δ 0.02, σ 5.8e7, 20 × 35 mm counterpoise, height 5 mm,
feed 0.25; the sweep put X = 0 near 7.5 mm) and ``B`` is SR-2184 run B's
(5.5 GHz, 5.150–5.850 GHz at −10 dB, 1.0 mm FR4, 30 × 50 mm, height 4 mm,
feed 0.3, trace 0.6 mm — the wifi5 scenario's brief).

Solver etiquette (SR-2201): the box has ONE solver. Every solve takes
``/tmp/silkroute-openems.lock`` — this script wraps each ``simulate_ifa``
call (and the one gate solve) in ``flock``, PER SOLVE, and never holds the
lock between solves, so other agents' solves interleave; it refuses to start
inside the nightly 13:00Z–17:30Z window. Results are written after every
arm (the file is valid JSON throughout); ``--report`` prints the tables.
Budget: ~10 solver calls, ~6 h of engine on a loaded box.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import fcntl
import functools
import json
import sys
import time
from pathlib import Path

LOCK = "/tmp/silkroute-openems.lock"

BOARDS = {
    # The SR-2192 sweep's control row, verbatim (design/openems_2192_x_sweep_A.json).
    "A": {
        "name": "BLE control board (SR-2192 sweep, 10-21 eval A)",
        "kw": {"f0_hz": 2.44175e9, "eps_r": 4.4, "h_mm": 1.6, "trace_width_mm": 0.6,
               "gnd_width_mm": 35.0, "gnd_len_mm": 20.0, "loss_tangent": 0.02,
               "copper_conductivity_s_per_m": 5.8e7, "dielectric_model": "constant_kappa",
               "height_mm": 5.0, "feed_frac": 0.25},
        "band_hz": [2.4e9, 2.4835e9], "bar_db": -10.0,
        # The sweep ran 3-10 mm; 10 mm is where X went capacitive and R fell.
        "height_max_mm": 10.0,
    },
    # SR-2184 run B: evals/examples/antenna_ifa_wifi5/20261026_212437Z_* (best.setup / dims).
    "B": {
        "name": "Wi-Fi 5 board (SR-2184 run B, evals/scenarios/antenna_ifa_wifi5.json)",
        "kw": {"f0_hz": 5.5e9, "eps_r": 4.4, "h_mm": 1.0, "trace_width_mm": 0.6,
               "gnd_width_mm": 50.0, "gnd_len_mm": 30.0, "loss_tangent": 0.02,
               "copper_conductivity_s_per_m": 5.8e7, "dielectric_model": "constant_kappa",
               "height_mm": 4.0, "feed_frac": 0.3},
        "band_hz": [5.15e9, 5.85e9], "bar_db": -10.0,
        "height_max_mm": 8.0,
    },
}
ARMS = {"off": {"tune_height": False}, "on": {"tune_height": True}}


def refuse_in_nightly_window() -> None:
    now = _dt.datetime.now(_dt.timezone.utc)
    if (now.hour, now.minute) >= (13, 0) and (now.hour, now.minute) < (17, 30):
        sys.exit("refusing: inside the nightly openems-solver window (13:00Z-17:30Z)")


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _locked(fn):
    """Wrap one engine call in the box flock — taken per call, released after."""
    @functools.wraps(fn)
    def wrapper(*a, **kw):
        with open(LOCK, "w") as lk:
            t0 = time.time()
            fcntl.flock(lk, fcntl.LOCK_EX)
            waited = time.time() - t0
            if waited > 5:
                print(f"      (waited {waited:.0f} s for the solver lock)", flush=True)
            try:
                return fn(*a, **kw)
            finally:
                fcntl.flock(lk, fcntl.LOCK_UN)
    return wrapper


def install_per_solve_lock() -> None:
    """``tune_ifa`` calls ``simulate_ifa`` by the name bound in ``ifa_tune``;
    the gate runs its one solve through ``antenna_gate``. Both take the lock
    per solve, so nothing here holds it between solves."""
    from kicad_mcp.openems import ifa_tune
    ifa_tune.simulate_ifa = _locked(ifa_tune.simulate_ifa)


def _compact_run(run: dict | None) -> dict | None:
    if not run:
        return None
    res = dict(run.get("resonance") or {})
    res.pop("band_trace", None)
    return {"iter": run.get("iter"), "dims": run.get("dims"),
            "control": run.get("control"), "resonance": res,
            "setup": run.get("setup"), "engine_health": run.get("engine_health"),
            "loss_model": run.get("loss_model"), "metrics": run.get("metrics"),
            "sim_path": run.get("sim_path")}


def tune_arm(board: str, arm: str, *, max_iter: int, sim_dir: str | None,
             out_dir: Path) -> dict:
    from kicad_mcp.openems.ifa_geometry import emit_ifa_board, prune_sim_dirs, write_ifa_result
    from kicad_mcp.openems.ifa_tune import (
        VERDICT_MESH_RES_BG_MM,
        VERDICT_MESH_RES_FINE_MM,
        tune_ifa,
    )
    b = BOARDS[board]
    t0 = time.time()
    row: dict = {"board": board, "arm": arm, "started": _now(),
                 "settings": {"max_iter": max_iter, "tol_pct": 1.0, "tune_tap": True,
                              "r_tol_ohm": 10.0, "x_tol_ohm": 10.0,
                              "height_max_mm": b["height_max_mm"], **ARMS[arm]}}
    try:
        t = tune_ifa(max_iter=max_iter, tol_pct=1.0, tune_tap=True,
                     match_target_db=b["bar_db"], band_hz=tuple(b["band_hz"]),
                     s11_max_db=b["bar_db"], band_trace=True,
                     polish_res_fine_mm=VERDICT_MESH_RES_FINE_MM,
                     polish_res_bg_mm=VERDICT_MESH_RES_BG_MM,
                     height_max_mm=b["height_max_mm"], sim_dir=sim_dir,
                     **ARMS[arm], **b["kw"])
    except (RuntimeError, ValueError, OSError) as exc:
        return {**row, "ok": False, "error": str(exc), "wall_s": round(time.time() - t0)}
    row["wall_s"] = round(time.time() - t0)
    if not t.get("ok") or not t.get("best"):
        return {**row, "ok": False, "error": t.get("error"), "history": t.get("history")}
    pcb = out_dir / f"{board}_{arm}.kicad_pcb"
    try:
        t["board"] = emit_ifa_board(t, pcb)
    except (ValueError, OSError) as exc:
        t["board"] = {"error": str(exc)}
    if sim_dir:
        t["sim_dirs"] = prune_sim_dirs(t, "best")
    try:
        write_ifa_result(t, pcb)
    except OSError as exc:
        t["result_file"] = {"error": str(exc)}
    best = t["best"]
    row.update({
        "ok": True, "pcb": str(pcb), "port": (t.get("board") or {}).get("port"),
        "solves": t["solves"], "converged": t["converged"],
        "stop_reason": t.get("stop_reason"),
        "dims": t.get("dims"), "height_mm": t.get("height_mm"),
        "coverage": t.get("coverage"), "match": t.get("match"),
        "best_pick": t.get("best_pick"), "polish": t.get("polish"),
        "height_steps": t.get("height_steps"), "height_law": t.get("height_law"),
        "height_hint": t.get("height_hint"),
        "tap_steps": t.get("tap_steps"), "arm_steps": t.get("arm_steps"),
        "scaling_law": t.get("scaling_law"), "tap_law": t.get("tap_law"),
        "mesh_bias": t.get("mesh_bias"), "resolution": t.get("resolution"),
        "history": t.get("history"),
        "best": _compact_run(best),
        "control_checks": (best.get("control") or {}).get("checks"),
        "control_passed": (best.get("control") or {}).get("passed"),
    })
    return row


def gate_winner(board: str, winner: dict, *, sim_dir: str | None) -> dict:
    from kicad_mcp.openems.antenna_gate import antenna_gate
    b = BOARDS[board]
    t0 = time.time()
    try:
        v = _locked(antenna_gate)(
            winner["pcb"], antenna_ref="AE1", f0_hz=b["kw"]["f0_hz"],
            port=winner.get("port"), band_hz=list(b["band_hz"]),
            s11_max_db=b["bar_db"], loss_tangent=b["kw"]["loss_tangent"],
            dielectric_model="constant_kappa",
            copper_conductivity_s_per_m=b["kw"]["copper_conductivity_s_per_m"],
            sim_dir=sim_dir)
    except (RuntimeError, ValueError, OSError) as exc:
        return {"board": board, "arm": winner["arm"], "ok": False, "error": str(exc),
                "wall_s": round(time.time() - t0)}
    keep = ("ok", "passed", "reasons", "refused_on", "s11", "coverage", "resonance",
            "rules_skipped", "subject", "engine_health", "timestep_budget", "mesh",
            "loss_model", "caveats", "verdict_path", "warnings", "error")
    return {"board": board, "arm": winner["arm"], "pcb": winner["pcb"],
            "wall_s": round(time.time() - t0), "started": _now(),
            **{k: v.get(k) for k in keep if k in v}}


def pick_winner(rows: list) -> dict | None:
    """More of the band covered, then the shallower worst point; tie → off."""
    ok = [r for r in rows if r.get("ok") and r.get("coverage")]
    if not ok:
        return None

    def key(r):
        c = r["coverage"]
        return (round(1.0 - (c.get("covered_frac") or 0.0), 4),
                c.get("worst_db") if c.get("worst_db") is not None else 0.0,
                0 if r["arm"] == "off" else 1)
    return min(ok, key=key)


def _fmt(v, nd=1):
    return "—" if v is None else f"{v:.{nd}f}"


def report(doc: dict) -> str:
    out = []
    for board in ("A", "B"):
        rows = [r for r in doc["rows"] if r.get("board") == board]
        if not rows:
            continue
        out.append(f"\n**{board} — {BOARDS[board]['name']}** "
                   f"(band {BOARDS[board]['band_hz'][0]/1e9:.4g}-"
                   f"{BOARDS[board]['band_hz'][1]/1e9:.4g} GHz at {BOARDS[board]['bar_db']:g} dB)\n")
        out.append("| arm | solves | wall | height (mm) | arm (mm) | feed | f_res (MHz) | det % "
                   "| Z at f0 (Ω) | R, X at dip (Ω) | |S11| f0 (dB) | covered | worst (dB) "
                   "| converged | stop |")
        out.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
        for r in rows:
            if not r.get("ok"):
                out.append(f"| {r['arm']} | — | {r.get('wall_s')} s | ERROR: {r.get('error')} |")
                continue
            res = (r.get("best") or {}).get("resonance") or {}
            z = res.get("z_at_f0_ohm") or [None, None]
            cov = r.get("coverage") or {}
            d = r.get("dims") or {}
            out.append(
                f"| {r['arm']} | {r['solves']} | {r['wall_s']} s | {_fmt(d.get('height_mm'), 2)} "
                f"| {_fmt(d.get('arm_mm'), 2)} | {_fmt((r.get('history') or [{}])[-1].get('feed_frac'), 3)} "
                f"| {_fmt(res.get('f_res_hz', 0) / 1e6)} | {_fmt(res.get('detuning_pct'), 2)} "
                f"| {_fmt(z[0])} {'+' if (z[1] or 0) >= 0 else ''}{_fmt(z[1])}j "
                f"| {_fmt(res.get('r_at_res_ohm'))}, {_fmt(res.get('x_at_res_ohm'))} "
                f"| {_fmt(res.get('s11_at_f0_db'), 2)} | {_fmt((cov.get('covered_frac') or 0) * 100, 0)} % "
                f"| {_fmt(cov.get('worst_db'), 2)} | {r.get('converged')} | {str(r.get('stop_reason'))[:60]} |")
        for r in rows:
            if r.get("ok") and r.get("height_steps"):
                out.append(f"\nheight steps ({r['arm']}):")
                for s in r["height_steps"]:
                    out.append(f"  - {s.get('detail')}"
                               + (f" → measured X {s.get('x_measured_ohm'):+.1f} Ω "
                                  f"(law ratio {s.get('law_ratio')})"
                                  if s.get("x_measured_ohm") is not None else ""))
                law = r.get("height_law") or {}
                out.append(f"  height_law: {law.get('detail')}")
            if r.get("ok"):
                out.append(f"\nper-solve ({r['arm']}): " + "; ".join(
                    f"#{h['iter']} {h.get('knob')} h={h.get('height_mm')} arm={h['arm_mm']:.3f} "
                    f"ff={h['feed_frac']:.3f} f={h['f_res_hz']/1e6:.1f} R={h.get('r_at_res_ohm')} "
                    f"X={h.get('x_at_res_ohm')} cov={h.get('covered_frac')}"
                    + (f" [{h['rig']}]" if h.get("rig") else "")
                    for h in r.get("history") or []))
        w = pick_winner(rows)
        out.append(f"\nwinner on the tuner's coverage: **{w['arm'] if w else '—'}**")
        for g in [g for g in doc.get("gates", []) if g.get("board") == board]:
            s11 = g.get("s11") or {}
            cov = g.get("coverage") or {}
            out.append(f"gate on {g.get('arm')}: **{'PASSED' if g.get('passed') else 'REFUSED'}** — "
                       f"in-band worst {s11.get('in_band_max_db')} dB, at f0 {s11.get('at_f0_db')} dB, "
                       f"covered {_fmt((cov.get('covered_frac') or 0) * 100, 0)} %, "
                       f"{g.get('wall_s')} s; {'; '.join(g.get('reasons') or [])}"
                       + (f"; ERROR {g.get('error')}" if g.get("error") else ""))
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--sim-dir", default=None)
    ap.add_argument("--boards", nargs="+", default=["A", "B"])
    ap.add_argument("--arms", nargs="+", default=["on", "off"])
    ap.add_argument("--max-iter", type=int, default=10)
    ap.add_argument("--skip-gates", action="store_true")
    ap.add_argument("--gate-arms", nargs="*", default=[],
                    help="extra BOARD:ARM rows to gate besides each board's winner, "
                         "e.g. A:off — so a board's two arms compare like with like")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--no-window-check", action="store_true")
    args = ap.parse_args()
    out = Path(args.out)
    if args.report:
        print(report(json.loads(out.read_text())))
        return 0
    if not args.no_window_check:
        refuse_in_nightly_window()
    install_per_solve_lock()
    doc: dict = {"issue": 2272, "boards": BOARDS, "started": _now(), "rows": [], "gates": []}
    if out.exists():
        prev = json.loads(out.read_text())
        doc["rows"] = [r for r in prev.get("rows", []) if r.get("ok")]
        doc["gates"] = [g for g in prev.get("gates", []) if g.get("ok") is not False]
        print(f"resuming: {len(doc['rows'])} arm(s), {len(doc['gates'])} gate(s) done", flush=True)
    out.parent.mkdir(parents=True, exist_ok=True)

    def save():
        doc["updated"] = _now()
        out.write_text(json.dumps(doc, indent=1, default=str))

    done = {(r["board"], r["arm"]) for r in doc["rows"]}
    # Treatment arms first on both boards: the slope's reproducibility across
    # the boards is the stop condition, so it is measured before the controls.
    for arm in args.arms:
        for board in args.boards:
            if (board, arm) in done:
                continue
            sd = f"{args.sim_dir}/{board}_{arm}" if args.sim_dir else None
            print(f"[{_now()}] {board} / height {arm}", flush=True)
            row = tune_arm(board, arm, max_iter=args.max_iter, sim_dir=sd,
                           out_dir=out.parent)
            doc["rows"].append(row)
            save()
            cov = row.get("coverage") or {}
            print(f"   -> ok={row.get('ok')} solves={row.get('solves')} "
                  f"height={row.get('height_mm')} covered={cov.get('covered_frac')} "
                  f"worst={cov.get('worst_db')} dB wall={row.get('wall_s')} s "
                  f"{row.get('error') or row.get('stop_reason')}", flush=True)
    if not args.skip_gates:
        gated = {(g["board"], g.get("arm")) for g in doc["gates"]}
        todo: list = []
        for board in args.boards:
            if any(b == board for b, _a in gated):
                continue
            w = pick_winner([r for r in doc["rows"] if r["board"] == board])
            if w is not None:
                todo.append(w)
        for spec in args.gate_arms:
            board, arm = spec.split(":")
            row = next((r for r in doc["rows"] if r["board"] == board
                        and r["arm"] == arm and r.get("ok")), None)
            if row is not None and (board, arm) not in gated \
                    and all(not (w["board"] == board and w["arm"] == arm) for w in todo):
                todo.append(row)
        for w in todo:
            board = w["board"]
            print(f"[{_now()}] gate {board} on the {w['arm']} arm", flush=True)
            sd = f"{args.sim_dir}/{board}_{w['arm']}_gate" if args.sim_dir else None
            g = gate_winner(board, w, sim_dir=sd)
            doc["gates"].append(g)
            save()
            print(f"   -> passed={g.get('passed')} {g.get('reasons') or g.get('error')} "
                  f"wall={g.get('wall_s')} s", flush=True)
    doc["finished"] = _now()
    save()
    print(report(doc))
    return 0 if all(r.get("ok") for r in doc["rows"]) else 1


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""SR-1720 — judge a placement lever over an ENSEMBLE of nearby placements, paired.

Why: placement is chaotic (SR-1522 — a 0.6 mm land change moves a part >2 mm on
6/8 boards, median max displacement 18.6 mm), and every lever verdict on
record compares ONE placement per arm per board. Re-routing the same board
(FR x3) resamples the router, never the placement. So a one-board verdict such
as SR-1154's cannot tell the lever's effect from the placement's mood.

What it does: for each board, K **nuisance members** — the default placer
config, plus seeded small changes to spacing knobs a designer would call
equivalent (``cluster_gap_mm`` 1.5 +/- 0.5, ``rel_anchor_gap_mm`` 0.5 +/- 0.25,
``grid_mm`` 0.5 or 0.25 — see :data:`NUISANCE` for why these three). Each arm is built ON EACH member (same nuisance → the pair differs only
by the lever), routed by one engine, and graded by ``router_bench.grade`` —
recipe pours → refill → DRC in place, pre-route violations subtracted — so the
rows sit on the lane's footing. The unit of evidence is the per-member
**paired delta** of ``net_new_floor`` (= unconnected + net-new DRC errors).

Two things it proves before it reports anything:

* the knob reached the board — per member, the two arms' ``pre_sha`` differ
  (a recipe override would otherwise compare a board with itself);
* the ensemble is an ensemble — the members' ``pre_sha`` differ per arm
  (a nuisance knob the recipe overrides would give K copies of one sample).

Usage (from ``kicad_mcp/``)::

    PYTHONPATH=$PWD .venv/bin/python scripts/ensemble_ab.py run OUT.jsonl WORK \\
        --lever pack_order=height,power_flow --members 6 --jobs 6 \\
        tps59124 tps546c23 tps65263 adp5052
    .venv/bin/python scripts/ensemble_ab.py report OUT.jsonl

The engine is ``krt_pin`` by default (deterministic, no box-wide lock).
``--engine fr`` works but Freerouting is one-user-per-box: ``--jobs 1``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
import time
import traceback
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import router_bench as RB  # noqa: E402  (puts PKG and tests/ on sys.path)

#: nuisance knobs and their jitter grids. Member 0 is always the default.
#: Chosen by MEASUREMENT (2026-09-23, tps59124 / tps546c23 / tps65263 / adp5052 on
#: the recipe path): of cluster_gap, inter_cluster_gap, board_margin,
#: rel_anchor_gap, pack_aspect and grid, only these three move the pre-route
#: board on every board (inter_cluster_gap / pack_aspect: 0/4 — the recipe boards
#: are one cluster; board_margin: 1/4). ``cluster_gap_mm`` is inert on tps546c23.
NUISANCE = {
    "cluster_gap_mm": (1.5, (-0.5, -0.25, 0.0, 0.25, 0.5)),
    "rel_anchor_gap_mm": (0.5, (-0.25, -0.125, 0.0, 0.125, 0.25)),
    "grid_mm": (0.5, (-0.25, 0.0)),
}


def members(k: int, seed: int = 1720) -> list[dict]:
    """``k`` distinct nuisance dicts; ``members[0]`` is the default config."""
    rng = random.Random(seed)
    out = [{n: base for n, (base, _g) in NUISANCE.items()}]
    seen = {tuple(sorted(out[0].items()))}
    while len(out) < k:
        m = {n: round(base + rng.choice(grid), 3) for n, (base, grid) in NUISANCE.items()}
        key = tuple(sorted(m.items()))
        if key not in seen:
            seen.add(key)
            out.append(m)
    return out


def _parse_value(v: str):
    for cast in (int, float):
        try:
            return cast(v)
        except ValueError:
            pass
    return {"true": True, "false": False}.get(v.lower(), v)


def build_pre(name: str, placer_kw: dict, bdir: Path, cli) -> dict:
    """``router_bench.build_pre`` with a caller placer config (bench_1154's shape).

    Builds the BOARD only (``schematic=False``, SR-1728): the ``.kicad_pcb`` is
    engine-independent and the sch_gd emit is ~99 % of a build's wall — SR-1154's first
    builds took 55-80 min under load. This used to pin the legacy schematic writer for
    the same reason; that writer was removed in SR-1732."""
    from render_nogold_placements import _load
    from render_nogold_wiring import _route_plan

    from kicad_mcp.authoring.pcb.board_placer import BoardPlacerConfig

    stem, module = RB.resolve(name)
    spec, recipe, bound, lib = _load(name, stem, module)
    rec = json.loads((RB.LIB / f"{stem}.json").read_text())
    rspec, build_kw, _strip = _route_plan(spec, rec)
    circuit = RB.parse_spec(rspec, strict=True)
    bdir.mkdir(parents=True, exist_ok=True)
    pre = bdir / "pre.kicad_pcb"
    ctx = {"pre": pre, "circuit": circuit, "recipe": recipe, "bound": bound,
           "route_nets": build_kw.get("route_nets"), "stem": stem}
    out_dir = bdir / "build"
    t0 = time.time()
    res = RB.build_project(rspec, out_dir, project_name=name, place_board=True,
                           layout_recipes=[rec], extra_lib_symbols=lib,
                           signal_taxonomy=True, schematic=False,
                           **({"placer": BoardPlacerConfig(**placer_kw)} if placer_kw else {}),
                           **build_kw)
    placed = Path(res["files"]["pcb"])
    sw = RB.generate_sw_escape(bound, circuit, placed)
    RB.stamp_fixed_wiring_file(placed, sw,
                               RB.generate_return_vias(bound, circuit, placed, cli=cli))
    RB._copy_pair(placed, pre)
    ctx["build_secs"] = round(time.time() - t0, 1)
    ctx["baseline"] = RB._drc_census(cli, pre, pre)
    ctx["pre_sha"] = hashlib.sha256(pre.read_bytes()).hexdigest()[:16]
    ctx["hpwl"] = ((res.get("placement_report") or {}).get("hpwl") or {}).get("after")
    ctx["sch_engine"] = res.get("engine")      # None: no schematic is built
    return ctx


def job(board: str, mi: int, member: dict, lever: str, arm, engine: str,
        work: str, timeout: float) -> dict:
    """One (board, member, arm): build → route → grade. Runs in a worker."""
    row = {"board": board, "member": mi, "nuisance": member, "lever": lever,
           "arm": arm, "engine": engine}
    try:
        cli = RB.KiCadCli()

        class _A:
            engines, krt_dir, fr_jar = [engine], None, None
        _A.timeout = timeout
        bdir = Path(work) / board / f"m{mi}" / str(arm)
        ctx = build_pre(board, {**member, lever: arm}, bdir, cli)
        row.update({"pre_sha": ctx["pre_sha"], "build_secs": ctx["build_secs"],
                    "sch_engine": ctx["sch_engine"],
                    "hpwl": ctx["hpwl"], "baseline_floor": ctx["baseline"]["floor"]})
        routed = bdir / f"{engine}.kicad_pcb"
        t0 = time.time()
        row.update(RB.engine_table(_A())[engine](ctx["pre"], routed, ctx))
        row["route_secs"] = round(time.time() - t0, 1)
        if row.get("ok") and routed.exists():
            row.update(RB.grade(routed, ctx, cli))
            if (c := RB.rule_canary(row)):
                row["rule_canary"] = c
    except Exception as exc:  # noqa: BLE001 — one failed cell is a row, not a crash
        row["error"] = f"{type(exc).__name__}: {exc}"
        row["trace"] = traceback.format_exc()[-600:]
    return row


def run(a) -> int:
    lever, arms_s = a.lever.split("=", 1)
    arms = [_parse_value(x) for x in arms_s.split(",")]
    ms = members(a.members, a.seed)
    out = Path(a.out).resolve()
    work = Path(a.work).resolve()
    work.mkdir(parents=True, exist_ok=True)
    todo = [(b, mi, m, arm) for b in a.boards for mi, m in enumerate(ms) for arm in arms]
    print(f"[ensemble] {len(todo)} cells: {len(a.boards)} boards x {len(ms)} members "
          f"x {len(arms)} arms, engine={a.engine}, jobs={a.jobs}", flush=True)
    with out.open("a") as fh, ProcessPoolExecutor(max_workers=a.jobs) as pool:
        futs = {pool.submit(job, b, mi, m, lever, arm, a.engine, str(work), a.timeout):
                (b, mi, arm) for b, mi, m, arm in todo}
        for f in as_completed(futs):
            row = f.result()
            fh.write(json.dumps(row, default=str) + "\n")
            fh.flush()
            print(json.dumps({k: row.get(k) for k in (
                "board", "member", "arm", "pre_sha", "unconnected", "net_new_errors",
                "net_new_floor", "vias", "error")}, default=str), flush=True)
    return 0


# --------------------------------------------------------------------------
# report
# --------------------------------------------------------------------------

def _sign_test_p(pos: int, neg: int) -> float:
    """Two-sided exact sign test (ties dropped)."""
    from math import comb
    n = pos + neg
    if n == 0:
        return 1.0
    k = min(pos, neg)
    p = sum(comb(n, i) for i in range(k + 1)) / 2 ** n
    return min(1.0, 2 * p)


def report(a) -> int:
    rows = [json.loads(line) for p in a.paths for line in Path(p).read_text().splitlines()
            if line.strip()]
    # last write wins per cell (a re-run appends)
    cells: dict = {}
    for r in rows:
        cells[(r["board"], r["member"], str(r["arm"]))] = r
    arms = sorted({k[2] for k in cells}, key=lambda s: [str(r["arm"]) for r in rows].index(s))
    if len(arms) != 2:
        print(f"report needs exactly two arms, got {arms}")
        return 2
    a0, a1 = arms
    boards = sorted({k[0] for k in cells}, key=lambda b: [r["board"] for r in rows].index(b))
    metric = a.metric
    print(f"### `{rows[0]['lever']}`: `{a1}` − `{a0}` on `{metric}` "
          f"(engine `{rows[0]['engine']}`; negative = `{a1}` better)\n")
    print("| board | members (paired) | knob moved board | members distinct | "
          f"`{a0}` per member | `{a1}` per member | Δ per member | Δ member 0 | "
          "mean Δ | wins/ties/losses | sign p | nuisance spread (max−min of each arm) |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    pooled, spreads, m0 = [], [], []
    for b in boards:
        mids = sorted({k[1] for k in cells if k[0] == b})
        v0, v1, deltas, moved = [], [], [], 0
        for m in mids:
            r0, r1 = cells.get((b, m, a0)), cells.get((b, m, a1))
            if not r0 or not r1 or metric not in r0 or metric not in r1:
                continue
            moved += r0.get("pre_sha") != r1.get("pre_sha")
            v0.append(r0[metric])
            v1.append(r1[metric])
            deltas.append(r1[metric] - r0[metric])
        shas = {a_: {cells[(b, m, a_)].get("pre_sha") for m in mids if (b, m, a_) in cells}
                for a_ in (a0, a1)}
        distinct = "/".join(str(len(s)) for s in shas.values())
        w = sum(d < 0 for d in deltas)
        t = sum(d == 0 for d in deltas)
        lo = sum(d > 0 for d in deltas)
        d0 = deltas[0] if deltas and mids and mids[0] == 0 else "—"
        mean = f"{sum(deltas) / len(deltas):+.2f}" if deltas else "—"
        pooled += deltas
        print(f"| {b} | {len(deltas)} | {moved}/{len(deltas)} | {distinct} | {v0} | {v1} | "
              f"{deltas} | {d0} | {mean} | {w}/{t}/{lo} | {_sign_test_p(w, lo):.3f} | "
              f"{(max(v0) - min(v0)) if v0 else '—'} / {(max(v1) - min(v1)) if v1 else '—'} |")
        spreads.append(max(v0) - min(v0) if v0 else 0)
        m0.append(d0)
    w = sum(d < 0 for d in pooled)
    lo = sum(d > 0 for d in pooled)
    print(f"\npooled: n={len(pooled)} wins/ties/losses {w}/{len(pooled) - w - lo}/{lo}, "
          f"sign p={_sign_test_p(w, lo):.3f}, mean Δ "
          f"{(sum(pooled) / len(pooled)) if pooled else float('nan'):+.2f}")
    flips = sum(1 for b, d in zip(boards, m0) if isinstance(d, int) and d != 0)
    print(f"member-0 (the single-placement verdict) Δ non-zero on {flips}/{len(boards)} boards; "
          f"median `{a0}` nuisance spread {sorted(spreads)[len(spreads) // 2] if spreads else '—'}")
    errs = [r for r in cells.values() if r.get("error")]
    if errs:
        print(f"\n{len(errs)} cell(s) errored:")
        for r in errs:
            print(f"- {r['board']} m{r['member']} {r['arm']}: {r['error'][:160]}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("out")
    r.add_argument("work")
    r.add_argument("boards", nargs="+")
    r.add_argument("--lever", required=True, help="knob=armA,armB (BoardPlacerConfig field)")
    r.add_argument("--members", type=int, default=6)
    r.add_argument("--seed", type=int, default=1720)
    r.add_argument("--engine", default="krt_pin")
    r.add_argument("--jobs", type=int, default=6)
    r.add_argument("--timeout", type=float, default=1800.0)
    p = sub.add_parser("report")
    p.add_argument("paths", nargs="+")
    p.add_argument("--metric", default="net_new_floor")
    a = ap.parse_args(argv)
    return run(a) if a.cmd == "run" else report(a)


if __name__ == "__main__":
    sys.exit(main())

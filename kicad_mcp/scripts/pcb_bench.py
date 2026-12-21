#!/usr/bin/env python3
"""PCB placement/routing bench → the committed ledger (SR-1045, lane 9 of SR-1009).

Builds the toy corpus (``kicad_mcp.authoring.pcb.toys``) — and optionally the
rule-primary hand-gold corpus — measures each board route-free (hard tiers,
HPWL, datasheet-rule compliance, the toy's known answer), optionally routes
it with Freerouting ×N and probes it with KRT, and writes the rows to ONE
machine-readable ledger::

    tests/goldens/pcb/pcb_ledger.json

The ledger is the ratchet ``tests/test_pcb_toys.py`` reads. Its semantics
mirror ``evals/floors.json``: a run never edits floors by itself — ``--write``
records the measurement as the new ledger row and the commit that carries it
is the bless. ``--ratchet`` compares a fresh measurement against the ledger
and exits 1 on a regression (a hard tier up, HPWL up beyond tolerance, a
known answer lost, an FR floor up, a via count up).

Tiers (what each costs on this box, measured 2026-08-21):

* **A — route-free** (default): every toy builds in 0.1–1 s. Every PR.
* **B — ``--fr N``**: Freerouting ×N per toy, ~15–25 s each. Nightly.
* **C — ``--boards ...``** the frontier boards through ``fr_residual_count.py``
  (minutes to ~an hour each) — not driven from here; append those rows with
  ``--merge <json>``.

Usage (from ``kicad_mcp/``)::

    .venv/bin/python scripts/pcb_bench.py                    # tier A, print table
    .venv/bin/python scripts/pcb_bench.py --fr 3 --krt       # tier A+B
    .venv/bin/python scripts/pcb_bench.py --fr 3 --krt --write
    .venv/bin/python scripts/pcb_bench.py --ratchet          # compare vs ledger
    .venv/bin/python scripts/pcb_bench.py --regen-fixtures   # tests/datasets/pcb_toys

``FREEROUTING_JAVA`` must point at a Java 25 for ``--fr`` (see the
``silkroute-machine`` skill). FR is a shared resource on this box: the script
refuses to start ``--fr`` while another Freerouting process is running.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG_ROOT = HERE.parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from kicad_mcp.authoring.pcb import toys  # noqa: E402
from kicad_mcp.autorouter.freerouting import freerouting_busy  # noqa: E402

LEDGER = toys.ledger_path()
SCHEMA = 2
NOTE = (
    "Never-regress ledger for PCB placement/routing (SR-1045). One row per "
    "board x arm: route-free metrics (hard tiers, HPWL, datasheet-rule "
    "compliance, the toy's known answer) and, when measured, FR xN "
    "(floor = unconnected + DRC errors; the WORST sample is the floor) and the "
    "KRT placement_bound probe. Written only by scripts/pcb_bench.py --write; "
    "the commit carrying a changed row is the bless. tests/test_pcb_toys.py "
    "ratchets against it.")


def _git_rev() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=PKG_ROOT,
                              capture_output=True, text=True,
                              check=False).stdout.strip() or "?"
    except Exception:
        return "?"


def load_ledger() -> dict:
    if LEDGER.exists():
        return json.loads(LEDGER.read_text())
    return {"schema": SCHEMA, "note": NOTE, "boards": {}}


# --- measurement --------------------------------------------------------------

def measure_toy(name: str, work: Path, *, fr: int = 0, krt: bool = False,
                arms: bool = True) -> dict:
    """One ledger entry for a toy: ``{route_free, arms{...}, fr?, krt?}``."""
    t = toys.TOYS[name]
    b = toys.build_toy(name, work)
    entry: dict = {"tag": t.tag, "isolates": t.isolates, "tier": t.tier,
                   "route_free": toys.route_free_metrics(b)}
    if arms and t.bad_arms:
        entry["arms"] = {}
        for arm in t.bad_arms:
            ab = toys.build_toy(name, work, arm=arm)
            m = toys.route_free_metrics(ab)
            entry["arms"][arm] = {"known_ok": m["known_ok"], "hpwl": m["hpwl"],
                                  "lex": m["lex"],
                                  **({"considerations": m["considerations"]}
                                     if "considerations" in m else {})}
    if krt:
        entry["krt"] = toys.diagnose(b)
    if fr > 0:
        samples = []
        for _ in range(fr):
            r = toys.route_toy(b)
            samples.append({k: r.get(k) for k in
                            ("ok", "unconnected", "drc_errors", "floor", "vias",
                             "vias_built", "track_mm", "secs", "reason", "stage")})
        good = [s for s in samples if s.get("ok")]
        entry["fr"] = {
            "n": fr, "samples": samples,
            "floor": (max(s["floor"] for s in good) if good else None),
            "vias": (max(s["vias"] for s in good) if good else None),
            "track_mm": (max(s["track_mm"] for s in good) if good else None),
            "secs_max": (max(s["secs"] for s in good) if good else None),
            "jar": (r.get("jar") if good else None),
        }
    return entry


# --- ratchet (shared with tests/test_pcb_toys.py) ------------------------------

compare = toys.compare_entry
improvements = toys.improvements_of


# --- table -------------------------------------------------------------------

def _fmt_row(name: str, e: dict) -> str:
    rf = e["route_free"]
    c = rf.get("considerations") or {}
    cons = (f"{c.get('verdict', '-'):8s} {c.get('placement_mean') or '-'}"
            if c else "-")
    arms = ",".join(f"{a}:{'REJ' if not v['known_ok'] else 'ACCEPTED!'}"
                    for a, v in (e.get("arms") or {}).items()) or "-"
    fr = e.get("fr") or {}
    frs = (f"floor={fr.get('floor')} vias={fr.get('vias')} "
           f"{fr.get('secs_max')}s" if fr else "-")
    krt = e.get("krt") or {}
    krts = (f"pb={krt.get('placement_bound')}" if krt else "-")
    return (f"{name:18s} {e['tag']:3s} lex={rf['lex']} hpwl={rf['hpwl']:8.3f} "
            f"known={'ok ' if rf['known_ok'] else 'NO '} cons={cons:18s} "
            f"arms={arms:28s} fr={frs:28s} krt={krts}")


def _fr_busy() -> str:
    """Another Freerouting JOB on this box — see
    ``kicad_mcp.autorouter.freerouting.freerouting_busy``.

    SR-1454 moved the predicate into the package. It used to live only here (the
    SR-1064 hardening), which is exactly why ``router_bench`` shipped a naive copy
    that matched the caller's own shell. One definition now.
    """
    return freerouting_busy()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--toys", nargs="*", default=None,
                    help="toy names (default: all)")
    ap.add_argument("--fr", type=int, default=0, metavar="N",
                    help="route each toy with Freerouting N times (tier B)")
    ap.add_argument("--krt", action="store_true", help="KRT placement_bound probe")
    ap.add_argument("--no-arms", action="store_true", help="skip the bad arms")
    ap.add_argument("--write", action="store_true",
                    help="write the measurement into the ledger (the bless)")
    ap.add_argument("--ratchet", action="store_true",
                    help="compare against the ledger; exit 1 on regression")
    ap.add_argument("--merge-bench", type=Path, default=None, metavar="JSONL",
                    help="fold scripts/router_bench.py rows into routers.<engine>")
    ap.add_argument("--ratchet-bench", type=Path, default=None, metavar="JSONL",
                    help="compare scripts/router_bench.py rows against the ledger's "
                         "routers.<engine> floors; exit 1 on a regression, a rule "
                         "canary or a board that failed to build (SR-1530 item 3)")
    ap.add_argument("--merge", type=Path, default=None,
                    help="merge rows from a JSON file ({name: entry}) into the ledger")
    ap.add_argument("--regen-fixtures", action="store_true",
                    help="rewrite tests/datasets/pcb_toys/*.json from toys.TOYS")
    ap.add_argument("--work", type=Path, default=None,
                    help="build dir (default: a temp dir)")
    ap.add_argument("--json", type=Path, default=None, help="dump entries to JSON")
    a = ap.parse_args(argv)

    if a.regen_fixtures:
        for p in toys.write_fixtures():
            print("wrote", p)
        return 0

    ledger = load_ledger()
    if a.ratchet_bench:
        return _ratchet_bench(a.ratchet_bench, ledger)
    if a.merge_bench:
        return _merge_bench(a.merge_bench, ledger)
    if a.merge:
        return _merge(a.merge, ledger)

    if a.fr > 0:
        busy = _fr_busy()
        if busy:
            print("REFUSING --fr: another Freerouting process is running:\n" + busy)
            return 2
        if not os.environ.get("FREEROUTING_JAVA"):
            print("warning: FREEROUTING_JAVA unset — FR 2.2.4 needs Java 25", file=sys.stderr)

    names = a.toys or list(toys.TOYS)
    work = a.work or Path(tempfile.mkdtemp(prefix="pcb_bench_"))
    rev = _git_rev()
    entries: dict[str, dict] = {}
    for n in names:
        e = measure_toy(n, work, fr=a.fr, krt=a.krt, arms=not a.no_arms)
        e["rev"] = rev
        entries[n] = e
        print(_fmt_row(n, e), flush=True)

    if a.json:
        a.json.write_text(json.dumps(entries, indent=2, sort_keys=True) + "\n")

    rc = _ratchet(entries, ledger) if a.ratchet else 0
    if a.write:
        _write(entries, ledger)
    print("\nwork dir:", work)
    return rc


def _merge(path: Path, ledger: dict) -> int:
    rows = json.loads(path.read_text())
    for name, entry in rows.items():
        entry["rev"] = entry.get("rev") or _git_rev()
        ledger["boards"][name] = entry
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    LEDGER.write_text(json.dumps(ledger, indent=2, sort_keys=True) + "\n")
    print(f"merged {len(rows)} row(s) into {LEDGER}")
    return 0


def bench_rows_to_routers(rows: list[dict]) -> dict:
    """``router_bench`` jsonl -> ``{board: {engine: {floor, vias, ...}}}``.

    router_bench emits one row per (board, engine, rep). The ledger wants one
    floor per (board, engine), and the floor is the WORST successful rep — the
    same rule ``--fr N`` already uses, so a lucky rep cannot lower a floor that
    the next night has to clear. Rows with ``ok`` false are kept in ``samples``
    but excluded from the floor; a board/engine with no successful rep records
    ``floor: None`` rather than being dropped, so the lane can tell "not run"
    from "ran and failed".
    """
    out: dict[str, dict] = {}
    for r in rows:
        eng, board = r.get("engine"), r.get("board") or r.get("design")
        if not eng or not board:
            continue
        out.setdefault(board, {}).setdefault(eng, []).append(r)
    res: dict[str, dict] = {}
    for board, engines in out.items():
        for eng, reps in engines.items():
            good = [s for s in reps if s.get("ok")]
            res.setdefault(board, {})[eng] = {
                "n": len(reps),
                "samples": [{k: s.get(k) for k in
                             ("ok", "unconnected", "drc_errors", "floor", "vias",
                              "track_mm", "secs", "route_secs", "reason", "stage")}
                            for s in reps],
                "floor": (max(s["floor"] for s in good
                              if s.get("floor") is not None) if
                          any(s.get("floor") is not None for s in good) else None),
                "vias": (max(s["vias"] for s in good
                             if s.get("vias") is not None) if
                         any(s.get("vias") is not None for s in good) else None),
                "secs_max": (max(s.get("route_secs") or s.get("secs") or 0
                                 for s in good) if good else None),
            }
    return res


def _merge_bench(path: Path, ledger: dict) -> int:
    rows = [json.loads(ln) for ln in path.read_text().splitlines() if ln.strip()]
    per_board = bench_rows_to_routers(rows)
    for board, engines in per_board.items():
        row = ledger["boards"].setdefault(board, {})
        merged = dict(row.get("routers") or {})
        merged.update(engines)
        row["routers"] = merged
        row["rev"] = row.get("rev") or _git_rev()
    ledger["schema"] = SCHEMA
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    LEDGER.write_text(json.dumps(ledger, indent=2, sort_keys=True) + "\n")
    print(f"merged {sum(len(v) for v in per_board.values())} engine row(s) "
          f"across {len(per_board)} board(s) into {LEDGER}")
    return 0


def ratchet_bench_rows(rows: list[dict], ledger: dict) -> tuple[int, list[str]]:
    """``(rc, lines)`` for a night's ``router_bench`` rows against the ledger.

    Red (rc 1) on any of:

    * a ledgered engine's floor (or via count) rising on a board — the
      per-engine rule :func:`toys.compare_routers` applies;
    * a **rule canary** (SR-1455): the router said ``failed: 0`` and KiCad's DRC
      found net-new errors — that is a lane failure, not a pass;
    * a board that failed to **build** (``build_error``): a broken pre-route
      build would otherwise read as "not run" and the lane would go green
      having graded nothing.

    A board with no ledger row is a *candidate* (bless it with
    ``--merge-bench``); an engine not run tonight is silent. Improvements are
    reported as raise candidates and never written — the bless is a commit.
    """
    lines: list[str] = []
    rc = 0
    for r in rows:
        if r.get("build_error"):
            rc = 1
            lines.append(f"  {r.get('board')}: BUILD FAILED — {r['build_error']}")
    for r in rows:
        if r.get("rule_canary"):
            rc = 1
            lines.append(f"  {r.get('board')} / {r.get('engine')}: RULE CANARY — "
                         f"{r['rule_canary']}")
    per_board = bench_rows_to_routers(rows)
    for board in sorted(per_board):
        fresh = per_board[board]
        fl = ledger["boards"].get(board)
        if not fl:
            lines.append(f"  {board}: no ledger row (candidate — bless with --merge-bench)")
            continue
        floor_r = toys.routers_of(fl)
        regs = toys.compare_routers(fresh, floor_r)
        # An engine that RAN and produced no successful rep, on a board where
        # it holds a numeric floor, is a regression — a crash is worse than a
        # floor rising, and `compare_routers` deliberately skips `floor: None`
        # (that rule exists so an engine NOT run tonight stays silent; here
        # the samples prove it ran).
        for eng, res in sorted(fresh.items()):
            r0 = floor_r.get(eng)
            if res.get("n") and res.get("floor") is None and r0 \
                    and r0.get("floor") is not None:
                regs.append(f"{eng}: no successful rep ({res['n']} ran; floor was {r0['floor']})")
        ups = toys.router_improvements(fresh, floor_r)
        unledgered = sorted(e for e in fresh if e not in floor_r)
        if regs:
            rc = 1
            lines.append(f"  {board}: REGRESSION — " + "; ".join(regs))
        elif ups:
            lines.append(f"  {board}: improved (raise candidate) — " + "; ".join(ups))
        else:
            lines.append(f"  {board}: ok")
        if unledgered:
            lines.append(f"  {board}: engine(s) with no ledger floor yet: "
                         + ", ".join(unledgered) + " (candidate)")
    return rc, lines


def _ratchet_bench(path: Path, ledger: dict) -> int:
    rows = [json.loads(ln) for ln in path.read_text().splitlines() if ln.strip()]
    rc, lines = ratchet_bench_rows(rows, ledger)
    print("== ratchet (router_bench rows) vs", LEDGER.relative_to(PKG_ROOT))
    print("\n".join(lines))
    print("RESULT:", "REGRESSION" if rc else "ok")
    return rc


def _ratchet(entries: dict, ledger: dict) -> int:
    rc = 0
    print("\n== ratchet vs", LEDGER.relative_to(PKG_ROOT))
    for n, e in entries.items():
        fl = ledger["boards"].get(n)
        if not fl:
            print(f"  {n}: no ledger row (candidate — run --write)")
            continue
        regs = compare(e, fl)
        ups = improvements(e, fl)
        if regs:
            rc = 1
            print(f"  {n}: REGRESSION — " + "; ".join(regs))
        elif ups:
            print(f"  {n}: improved (raise candidate) — " + "; ".join(ups))
        else:
            print(f"  {n}: ok")
    return rc


def _write(entries: dict, ledger: dict) -> None:
    for n, e in entries.items():
        old = ledger["boards"].get(n, {})
        # keep the FR / KRT rows when this run didn't measure them
        if "fr" not in e and "fr" in old:
            e["fr"] = old["fr"]
        if "krt" not in e and "krt" in old:
            e["krt"] = old["krt"]
        # SR-1530: the engine column merges PER ENGINE. A run that measured only
        # `fr` must not drop a ledgered `krt_pin` row — wholesale replacement
        # would silently delete the very axis the ratchet was given, and every
        # test would still pass because the ratchet cannot regress against a
        # floor that is no longer there.
        merged = dict(old.get("routers") or {})
        merged.update(e.get("routers") or {})
        if merged:
            e["routers"] = merged
        ledger["boards"][n] = e
    ledger["schema"] = SCHEMA
    ledger["note"] = NOTE
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    LEDGER.write_text(json.dumps(ledger, indent=2, sort_keys=True) + "\n")
    print("\nwrote", LEDGER.relative_to(PKG_ROOT))


if __name__ == "__main__":
    sys.exit(main())

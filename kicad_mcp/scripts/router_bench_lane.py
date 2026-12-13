#!/usr/bin/env python3
"""SR-1530 item 3 — the router bench as a NIGHTLY lane.

Drives ``scripts/router_bench.py`` the way the nightly-heavy workflow does, so
"what did the engines do last night" is a file, not a memory, and an engine
that regresses a board turns the lane red through the toy ledger's ratchet
(``pcb_bench.py --ratchet-bench``, SR-1568's ``routers.<engine>`` axis).

What runs when (``--scope``):

* ``nightly`` — the fast golds + bq25622 (:data:`NIGHTLY_BOARDS`), every
  engine in ``--engines`` (default ``fr,krt_pin``, 5–40 s a route). Build
  cost is the pre-route board (8 s – 6.5 min each, measured 2026-09-06), paid
  once per cache key (below).
* ``weekly`` — the nightly set **plus** the frontier boards
  (:data:`WEEKLY_BOARDS`: tps546c23 / adp5052 / tps65263). tps546c23's first
  build is a ~60 min sch_gd lever sweep, which is why it is weekly and why the
  pre-route cache exists.
* ``auto`` — ``weekly`` on :data:`WEEKLY_ISOWEEKDAY` (Sunday), ``nightly``
  otherwise. The cron is one schedule; the split is decided here so the
  workflow file carries no day-of-week arithmetic.

Outputs, under ``--records`` (``design/router_bench/`` by default):

* ``<date>-<scope>.jsonl`` — router_bench's rows, verbatim (one per
  board/engine/rep, plus the ``built`` events with each board's ``pre_sha``).
* ``<date>-<scope>.md`` — the record: what ran, on which commit, which boards
  were rebuilt vs reused from the cache (and their ``pre_sha``), then the
  ``router_bench.py report`` table. The workflow uploads both as artifacts and
  prints the table into the job summary; **committing a record, or blessing a
  floor with ``pcb_bench.py --merge-bench``, is a human's commit** — the same
  rule as every other ledger in this repo (a run never edits floors by itself).

The pre-route cache (``--cache``): ``<cache>/<board>-<key>/`` holds the board's
``pre.kicad_pcb`` and router_bench's ``--reuse-pre`` picks it up. ``<key>`` is
:func:`pre_cache_key` — a hash of the fixture's **spec** and its **layout
recipe**, so an edit to either rebuilds, while an unrelated emitter change does
not (the nightly grades the ROUTERS; the board they route is pinned by its
``pre_sha`` in every row, so a stale board is visible, never silent). ``weekly``
runs pass ``--rebuild`` and take a fresh build of everything, which bounds a
cache entry's age at seven days. The cache is a runner-local directory, not
``actions/cache``: the boards are tens of MB, the self-hosted workspace
persists, and a cache miss on a hosted runner would cost the 60 min sweep the
cache exists to avoid.

Exit status is the ratchet's: 0 clean (or candidates only), 1 on a regression,
a rule canary, or a board that failed to build; 3 when router_bench refused
because another Freerouting process was running (shared resource, see the
``silkroute-machine`` skill).

Usage (from ``kicad_mcp/``)::

    FREEROUTING_JAVA=~/.local/opt/jdk25/bin/java .venv/bin/python \\
        scripts/router_bench_lane.py --scope nightly \\
        --cache ~/.runner-cache/router_bench --records ../design/router_bench
    .venv/bin/python scripts/router_bench_lane.py --scope nightly --boards ams1117 \\
        --engines fr --cache /tmp/rbc --records /tmp/rbr      # smallest proof
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import io
import json
import os
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
for p in (str(PKG), str(HERE), str(PKG / "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

#: Fast golds + bq25622: every board builds in under 7 min and routes in
#: under 40 s per engine (design/router_bench/2026-09-06/rows.jsonl).
NIGHTLY_BOARDS: tuple[str, ...] = (
    "ams1117", "lm2662", "lmr33630", "max38641", "tps25810", "tps61235",
    "bq25622",
)
#: The frontier boards — minutes to an hour each (tps546c23's pre-route build
#: is a ~60 min sch_gd lever sweep). Weekly, on top of the nightly set.
#: SR-1724 adds solar_charger (115 parts, 4 copper layers, hierarchical): every
#: other verdict came from boards under ~40 parts. It is benched from the
#: committed board with its routing stripped (``router_bench.FIXTURE_BOARDS``).
WEEKLY_BOARDS: tuple[str, ...] = ("tps546c23", "adp5052", "tps65263", "solar_charger")
#: Per-board route timeout floor, in seconds. Measured 2026-09-27 on the stripped
#: solar board: FR 2.2.4 takes ~2–2.5 min a pass at ``-mt 1`` and was still at 89
#: unrouted after 13 passes (1200 s); KRT 0.22 took 1184 s. The lane default
#: (1200 s) would record a timeout, not a verdict.
BOARD_TIMEOUT_S: dict[str, float] = {"solar_charger": 3600.0}
#: ISO weekday on which ``--scope auto`` runs the weekly set (7 = Sunday).
WEEKLY_ISOWEEKDAY = 7
DEFAULT_ENGINES = "fr,krt_pin"
SCOPES = ("nightly", "weekly", "auto")


def resolve_scope(scope: str, today: _dt.date) -> str:
    """``auto`` → ``weekly`` on :data:`WEEKLY_ISOWEEKDAY`, else ``nightly``."""
    if scope not in SCOPES:
        raise ValueError(f"scope must be one of {SCOPES}, got {scope!r}")
    if scope != "auto":
        return scope
    return "weekly" if today.isoweekday() == WEEKLY_ISOWEEKDAY else "nightly"


def boards_for(scope: str) -> tuple[str, ...]:
    """The board set a resolved scope runs (``auto`` must be resolved first)."""
    if scope == "nightly":
        return NIGHTLY_BOARDS
    if scope == "weekly":
        return NIGHTLY_BOARDS + WEEKLY_BOARDS
    raise ValueError(f"unresolved scope {scope!r}")


def record_paths(records: Path, date: _dt.date, scope: str) -> tuple[Path, Path]:
    """``(md, jsonl)`` — ``<records>/<YYYY-MM-DD>-<scope>.{md,jsonl}``; the date
    prefix is what makes "the latest record" an ``ls``, not a search."""
    stem = f"{date.isoformat()}-{scope}"
    return records / f"{stem}.md", records / f"{stem}.jsonl"


def pre_cache_key(name: str) -> str:
    """16 hex chars over the fixture's spec + its layout recipe.

    Same inputs router_bench's ``build_pre`` reads (``resolve`` → ``_load`` →
    the recipe library json), so an edit to what the board is BUILT FROM
    misses the cache; an edit elsewhere in the emitter does not — that is the
    documented trade (module docstring), and the row's ``pre_sha`` makes the
    board that was graded visible either way.
    """
    from render_nogold_placements import _load
    from router_bench import FIXTURE_BOARDS, LIB, resolve

    if name in FIXTURE_BOARDS:               # SR-1724: the committed board IS the input
        src = FIXTURE_BOARDS[name]
        h = hashlib.sha256(src.read_bytes())
        for ext in (".kicad_pro", ".kicad_dru"):
            if src.with_suffix(ext).exists():
                h.update(b"\0" + src.with_suffix(ext).read_bytes())
        return h.hexdigest()[:16]
    stem, module = resolve(name)
    spec, _recipe, _bound, _lib = _load(name, stem, module)
    h = hashlib.sha256()
    h.update(json.dumps(spec, sort_keys=True, default=str).encode())
    h.update(b"\0")
    h.update((LIB / f"{stem}.json").read_bytes())
    return h.hexdigest()[:16]


def _git(*args: str) -> str:
    try:
        return subprocess.run(["git", *args], capture_output=True, text=True,
                              cwd=PKG, check=True).stdout.strip()
    except Exception:  # noqa: BLE001 — a record outside a checkout is still a record
        return "?"


def write_record(md: Path, jsonl: Path, *, scope: str, date: _dt.date, boards,
                 engines: list[str], reps: int, cache: Path, keys: dict[str, str],
                 rebuild: bool, ratchet_lines: list[str], ratchet_rc: int) -> None:
    import router_bench

    rows = [json.loads(ln) for ln in jsonl.read_text().splitlines() if ln.strip()]
    built = {r["board"]: r for r in rows if r.get("event") == "built"}
    errors = {r["board"]: r["build_error"] for r in rows if r.get("build_error")}
    versions = {r["engine"]: r.get("engine_version") for r in rows if r.get("engine_version")}
    buf = io.StringIO()
    with redirect_stdout(buf):
        router_bench.report([jsonl])
    lines = [
        f"# Router bench record — {date.isoformat()} ({scope})",
        "",
        f"**Commit:** `{_git('rev-parse', '--short', 'HEAD')}` "
        f"(`{_git('rev-parse', '--abbrev-ref', 'HEAD')}`). "
        f"**Scope:** `{scope}` — {len(boards)} board(s), engines "
        + ", ".join(f"`{e}`" for e in engines) + f", reps {reps}. "
        f"**Rows:** `{jsonl.name}` (router_bench schema; regenerate the table with "
        f"`.venv/bin/python scripts/router_bench.py report ../design/router_bench/{jsonl.name}`). "
        f"**Produced by:** `scripts/router_bench_lane.py` on the nightly-heavy lane (SR-1530).",
        "",
        "Graded by `kicad-cli pcb drc` in place after a zone refill, against the ORIGINAL "
        "`.kicad_pro`, baseline-subtracted (`router_bench.grade`). The pre-route boards "
        f"come from `{cache}` keyed on spec+recipe (`--reuse-pre`; "
        + ("this run REBUILT every board" if rebuild else "reused when present")
        + "); each row's `pre_sha` names the board it graded.",
        "",
        "## Boards",
        "",
        "| board | cache key | pre_sha | build | route nets | baseline DRC errors |",
        "|---|---|---|---|---|---|",
    ]
    for b in boards:
        r = built.get(b)
        if r:
            build = ("reused" if r.get("reused_pre") else f"built {r.get('build_secs')} s")
            lines.append(f"| {b} | `{keys.get(b, '?')}` | `{r.get('pre_sha')}` | {build} | "
                         f"{len(r.get('route_nets') or []) or '-'} | "
                         f"{(r.get('baseline') or {}).get('drc_errors', '?')} |")
        else:
            lines.append(f"| {b} | `{keys.get(b, '?')}` | — | **BUILD FAILED** "
                         f"{errors.get(b, '')[:80]} | — | — |")
    lines += ["", "## Engines", ""]
    lines += [f"- `{k}` = {v}" for k, v in versions.items()] or ["- (no engine reported a version)"]
    lines += ["", "## Results", "", buf.getvalue().rstrip(), "",
              "## Ratchet (`pcb_bench.py --ratchet-bench`)", "",
              "```", *ratchet_lines, f"RESULT: {'REGRESSION' if ratchet_rc else 'ok'}", "```", ""]
    md.write_text("\n".join(lines))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scope", choices=SCOPES, default="auto")
    ap.add_argument("--boards", nargs="*", default=None,
                    help="override the scope's board set (proof runs)")
    ap.add_argument("--engines", default=DEFAULT_ENGINES)
    ap.add_argument("--reps", type=int, default=1)
    ap.add_argument("--timeout", type=float, default=1200.0)
    ap.add_argument("--cache", type=Path, required=True,
                    help="runner-local pre-route board cache root")
    ap.add_argument("--records", type=Path, default=PKG.parent / "design" / "router_bench")
    ap.add_argument("--date", default=None, help="YYYY-MM-DD (default: today)")
    ap.add_argument("--rebuild", action="store_true",
                    help="ignore the cache and rebuild every pre-route board "
                         "(the weekly scope always does)")
    ap.add_argument("--no-ratchet", action="store_true")
    ap.add_argument("--krt-dir", type=Path, default=None)
    ap.add_argument("--fr-jar", type=Path, default=None)
    a = ap.parse_args(argv)
    # Absolute, because KRT runs with cwd=<its checkout> and opens the pcb path
    # it is handed (measured: a relative --cache failed every krt_pin rep with
    # FileNotFoundError while `fr` routed fine).
    a.cache, a.records = a.cache.resolve(), a.records.resolve()

    import router_bench

    today = _dt.date.fromisoformat(a.date) if a.date else _dt.date.today()
    scope = resolve_scope(a.scope, today)
    boards = tuple(a.boards) if a.boards else boards_for(scope)
    engines = [e.strip() for e in a.engines.split(",") if e.strip()]
    rebuild = a.rebuild or scope == "weekly"
    a.records.mkdir(parents=True, exist_ok=True)
    a.cache.mkdir(parents=True, exist_ok=True)
    md, jsonl = record_paths(a.records, today, scope)
    if jsonl.exists():
        jsonl.unlink()
    print(f"router_bench_lane: scope={scope} date={today} boards={list(boards)} "
          f"engines={engines} rebuild={rebuild} cache={a.cache}", flush=True)

    keys: dict[str, str] = {}
    for b in boards:
        try:
            keys[b] = pre_cache_key(b)
        except Exception as exc:  # noqa: BLE001 — recorded as a build error below
            keys[b] = f"unkeyed:{type(exc).__name__}"
        work = a.cache / f"{b}-{keys[b]}"
        if rebuild and (work / b / "pre.kicad_pcb").exists():
            (work / b / "pre.kicad_pcb").unlink()
        argv_b = ["run", b, "--engines", ",".join(engines), "--reps", str(a.reps),
                  "--out", str(jsonl), "--work", str(work),
                  "--timeout", str(max(a.timeout, BOARD_TIMEOUT_S.get(b, 0.0))),
                  "--reuse-pre"]
        if a.krt_dir:
            argv_b += ["--krt-dir", str(a.krt_dir)]
        if a.fr_jar:
            argv_b += ["--fr-jar", str(a.fr_jar)]
        rc = router_bench.main(argv_b)
        if rc == 3:
            print("router_bench_lane: Freerouting is busy — aborting the lane "
                  "rather than confound the run", file=sys.stderr)
            return 3
        if rc:
            return rc

    ratchet_rc, ratchet_lines = 0, ["(ratchet skipped: --no-ratchet)"]
    if not a.no_ratchet:
        import pcb_bench
        rows = [json.loads(ln) for ln in jsonl.read_text().splitlines() if ln.strip()]
        ratchet_rc, ratchet_lines = pcb_bench.ratchet_bench_rows(rows, pcb_bench.load_ledger())
    write_record(md, jsonl, scope=scope, date=today, boards=boards, engines=engines,
                 reps=a.reps, cache=a.cache, keys=keys, rebuild=rebuild,
                 ratchet_lines=ratchet_lines, ratchet_rc=ratchet_rc)
    print(f"router_bench_lane: record {md} rows {jsonl}", flush=True)
    print("\n".join(ratchet_lines))
    print("RESULT:", "REGRESSION" if ratchet_rc else "ok", flush=True)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as fh:
            fh.write(md.read_text() + "\n")
    return ratchet_rc


if __name__ == "__main__":
    sys.exit(main())

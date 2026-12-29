#!/usr/bin/env python3
"""Shard plan for the hosted test lanes (ci.yml's per-PR suite, heavy.yml).

A GitHub-hosted job is capped at 6 h, so a lane is split into named shards,
and a shard into ``parts`` jobs that run side by side. This file is the one
place that says which tests each job runs; the workflow reads its matrix back
out of ``matrix`` and checks the plan with ``check``.

    ci_shards.py matrix LANE              # GitHub matrix JSON: {"include": [...]}
    ci_shards.py markers LANE             # the lane's -m expression
    ci_shards.py select LANE SHARD PART   # write the job's node ids to stdout
    ci_shards.py check LANE               # every test in one job, every job in budget
    ci_shards.py plan LANE                # each job's estimated minutes (markdown)
    ci_shards.py gha LANE OUTPUT SUMMARY  # check, then append LANE=<matrix> to
                                          # OUTPUT and the plan to SUMMARY (one
                                          # process, so each collection runs once)
    ci_shards.py durations JUNIT.xml...   # fold measured times into ci_durations.json

Run from ``kicad_mcp/`` with the project venv's python. ``select``, ``check``
and ``plan`` collect with pytest, so they see exactly what pytest would run;
so does ``matrix`` for a lane with an ``AUTO``-sized shard. ``matrix default``
stays stdlib-only (ci.yml's plan job installs nothing).

Shards are either a list of files, or the ``REMAINDER`` of the lane (every
file no other shard names). A file entry may be a node id. A shard's tests are
dealt round-robin over its parts, in node-id order, so a part's content is
stable run to run; a ``balance`` shard instead packs them by time (longest
first, onto the least loaded worker), which is just as stable for a given
table. Under ``--dist=loadfile`` a whole file is one unit, because that is how
xdist schedules it: a file is never split across jobs, so module-level state
(the ``_run_once`` memo the selection tests share) behaves as it does locally.

Times come from ``ci_durations.json`` (hosted, folded from junit) and, for a
test the hosted table has not seen yet, from ``ci_durations_seed.json``:
per-test times measured on the old 24-thread CI box, scaled by
``SEED_FACTOR``. A hosted time always wins, so the seed retires itself test by
test as nightly junit is folded in.

A pull request runs the ``default`` lane cut down to the test files in
``$CI_ONLY_FILES`` (``ci_pr_scope.py`` picks them, #306), in as few jobs as fit
``PR_TARGET_MIN``. Unset or empty means the whole lane.

The budget: every job is planned to finish in ``TARGET_MIN`` (a shard can ask
for less) and ``check``
fails if one is estimated past ``BUDGET_MIN`` (the cap is 360). A test that
alone is estimated past the budget cannot be fixed by sharding; it goes in
``OVER_CAP`` with its measurement, which keeps it out of every hosted lane
until it is made cheaper.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, replace
from pathlib import Path

import tomllib

REMAINDER = "<remainder>"
AUTO = 0                    # ``parts=AUTO``: fewest jobs that fit TARGET_MIN
MAX_MINUTES = 350           # the jobs' timeout-minutes; the hosted cap is 360
BUDGET_MIN = 300            # a job planned past this fails ``check`` (5 h)
TARGET_MIN = 180            # AUTO packs to this: two hours of headroom under BUDGET_MIN
DURATIONS = Path(__file__).resolve().with_name("ci_durations.json")
SEED = Path(__file__).resolve().with_name("ci_durations_seed.json")
# Hosted seconds per old-box second. Measured 2026-12-11: ten default-tier
# tests the hosted table times at 85-200 s each (4 workers on a 4-vCPU job),
# run one at a time on the old box: 1305 s hosted against 588 s there, 2.2x
# (per test 1.2x-2.9x, plus two that were 8x and 32x). The seed times were
# taken under -n 4 on that box, so this is the conservative side. openEMS is
# memory-bound and threaded, and may scale worse; the first hosted night's
# junit replaces the guess.
SEED_FACTOR = 2.2
UNTIMED_S = 0.5             # a test no table has a time for (most take < 2 s)
PR_TARGET_MIN = 30          # a scoped PR run packs its jobs to this
FILE_S = 10.0               # a file's untimed tests and fixtures, for a scoped plan
ONLY_ENV = "CI_ONLY_FILES"  # space-separated test files; see ``lane_named``
WORKERS_PER_JOB = 4         # a public repo's hosted runner has 4 vCPU

# Tests that run over an hour each on a hosted runner (run 48593188373,
# 2026-12-10): flag-on / flag-off pairs of the cluster resnap builds. One of
# them alone would hold a per-PR job for up to 3 h, so they run nightly, one
# per job, in heavy.yml's ``hosted-slow`` lane.
HOSTED_SLOW: dict[str, str] = {
    "tests/test_output_cap_anchor.py::test_output_cap_min_anchor_grades_to_the_inductor_when_nearer":
        "> 165 min (cancelled at the job cap)",
    "tests/test_output_cap_anchor.py::test_output_caps_resnap_to_settled_inductor_on_integrated_buck":
        "115 min",
    "tests/test_input_cap_cluster.py::test_input_cap_resnap_off_without_cluster_flag":
        "> 150 min (cancelled at the job cap)",
    "tests/test_input_cap_cluster.py::test_input_cap_resnap_is_drc_clean_no_cap_shorts":
        "> 60 min (its worker died)",
    "tests/test_side_hint_reliability_gate.py::test_default_off_never_strips": "141 min",
    "tests/test_side_hint_reliability_gate.py::test_flag_on_gate_fires_and_companions_reach_their_pins":
        "> 60 min (its worker died)",
    "tests/test_gate_escape.py::test_gate_escape_flag_false_disables_the_stamp": "94 min",
    "tests/test_gate_escape.py::test_external_fet_board_stamps_gate_escapes_under_hdi":
        "> 120 min (its worker died)",
    "tests/test_config_pullups.py::test_pullup_resnap_is_drc_clean_no_pullup_shorts": "93 min",
    "tests/test_config_pullups.py::test_pullup_resnap_off_without_cluster_flag": "92 min",
}

# The tps546c25 auto-select tests (SR-3573), three of the sch_gd_heavy rows. Each
# runs the whole lever search, 1.4-2.6 h on one core of the old box (3-5.6 h hosted).
# Each now builds the search's recorded candidates on every core first
# (tests/_warm_selection.py: the selector is unchanged, and a stale record costs
# time, never the answer), so each gets a job of its own: ONE pytest worker,
# which the warm-up spreads over the runner's 4 vCPU. Seed times are their wall
# on the old box measured that way: 25-42 min, against 86 min cold (the PR's table).
WARM_SWEEPS: tuple[str, ...] = (
    "tests/test_sch_gd_registry.py::test_registry_selects_recorded_combo[tps546c25]",
    "tests/test_netlist_equivalence.py::test_netlist_equiv_kicadcli_autoselect[tps546c25]",
    "tests/test_golden_harness.py::test_selection_golden_slow[tps546c25]",
)

# The hierarchical solar_charger netlist check (#524) runs 198 min on a hosted
# runner (run 50632103930). Its file sorts last, so xdist started it 170-180 min
# into the ``sweeps`` job, and the job hit its cap on 3 of 4 nights. It has a job
# of its own.
SOLO_SWEEP = ("tests/test_solar_charger_regression.py"
              "::test_solar_charger_hier_sch_gd_netlist_matches_spec")

# Tests that hold a build to a wall-clock budget (#567). In the ``files`` job three
# other heavy builds share the runner's four cores, and a 100 s budget that takes
# 71-82 s alone took 133 s there (run 50949352341). They run first in SOLO_SWEEP's
# one-worker job: nothing beside them, and no job of their own.
WALL_CLOCK = ("tests/test_build_budget_498.py",)

# Single tests estimated past BUDGET_MIN on a hosted runner. No split of a lane
# can fit one, so every hosted lane deselects them; each needs to be made
# cheaper (or split into tests) before it can run here. Old-box medians over
# the nights 2026-11-01..12-09, times SEED_FACTOR. Empty since SR-3573, which made
# the four that were here cheaper (see WARM_SWEEPS and the meander's three stages).
OVER_CAP: dict[str, str] = {}

# What the ``routing-pr`` job of ci.yml runs with the real Freerouting and KRT on a pull
# request that touches routing (``ci_routing_pr.py`` decides, #1008): what each routing
# tool promises, then the KRT tests that are quick and closest to its interface. The rest
# wait for the nightly ``routing`` lane, where one test alone takes 16 min.
ROUTING_PR: tuple[str, ...] = (
    "tests/test_routing_contract_1008.py",
    "tests/test_krt_dials_632.py",
    "tests/test_krt_finish_locks_2106.py",
    "tests/test_krt_regrade_908.py",
    "tests/test_krt_rule_widths_2860.py",
    "tests/test_krt_tools_boards_908.py",
    "tests/test_pour_confirm_2802.py",
    "tests/test_route_engines_live.py",
    "tests/test_router_backends.py",
)

PYPROJECT = Path(__file__).resolve().parents[1] / "kicad_mcp" / "pyproject.toml"


def default_markers() -> str:
    """The ``-m`` of pyproject's ``addopts``: what a bare ``pytest`` runs."""
    addopts = tomllib.loads(PYPROJECT.read_text())["tool"]["pytest"]["ini_options"]["addopts"]
    m = re.search(r"-m\s+'([^']*)'", addopts)
    if not m:
        raise SystemExit(f"no -m '...' in {PYPROJECT} addopts: {addopts!r}")
    return m.group(1)


@dataclass(frozen=True)
class Shard:
    name: str
    files: tuple[str, ...] | str   # files or REMAINDER
    parts: int = 1                  # or AUTO (needs balance)
    dist: str = "loadfile"
    workers: str = "auto"
    balance: bool = False           # pack by measured time, not round-robin
    target_min: int = TARGET_MIN    # what an AUTO shard packs each job to

    def plan_workers(self) -> int:
        return int(self.workers) if self.workers.isdigit() else WORKERS_PER_JOB


@dataclass(frozen=True)
class Lane:
    markers: str
    shards: tuple[Shard, ...]
    needs: tuple[str, ...] = ()     # extra tools: "freerouting", "openems"
    deselect: tuple[str, ...] = ()  # node ids another lane runs instead
    scope: tuple[str, ...] = ()     # if set, the lane is only these paths / ids


LANES: dict[str, Lane] = {
    # The per-PR suite (ci.yml): pyproject's default markers. ~24,500 tests,
    # ~62 test-hours on 4-vCPU hosted runners (2026-12-10). Single tests run
    # up to ~50 min, so whole files cannot be balanced: tests are packed by
    # measured time and --dist=load spreads them over the job's workers. A
    # module fixture is therefore built once per worker that gets one of its
    # tests, up to 27 times: a corpus fixture must build only the case a test
    # reads (tests/_lazy_cases.py). Doing that for the three costliest files cut
    # the run from 37 worker-hours to an estimated 27, so 20 jobs became 14 (#306).
    "default": Lane(
        markers=default_markers(),
        needs=("freerouting",),
        deselect=tuple(HOSTED_SLOW),
        shards=(Shard("default", REMAINDER, parts=14, dist="load", balance=True),),
    ),
    # Nightly: the per-PR tier's tests that take over an hour on a hosted runner.
    "hosted-slow": Lane(
        markers=default_markers(),
        needs=("freerouting",),
        scope=tuple(HOSTED_SLOW),
        shards=(Shard("hosted-slow", tuple(HOSTED_SLOW), parts=len(HOSTED_SLOW),
                      workers="1"),),
    ),
    # Freerouting + bbox routing tests (17-42 min on the old box), plus the
    # ``krt`` ones: the default lane, which also collects them, has no KRT, so
    # there they only skip (#356). A test that needs KRT and has none of these
    # marks fails wherever it runs (``require_krt``, #1008).
    "routing": Lane(
        markers="(freerouting or bbox or krt) and not openems",
        needs=("freerouting",),
        shards=(Shard("routing", REMAINDER),),
    ),
    # Pull requests that touch routing: one job, see ``ROUTING_PR``.
    "routing-pr": Lane(
        markers="(freerouting or krt) and not (slow or bbox or openems)",
        needs=("freerouting",),
        scope=ROUTING_PR,
        shards=(Shard("routing-pr", ROUTING_PR, dist="load"),),
    ),
    # The slow tier, ~7.3 test-hours on the old box (~18 hosted). Two shards,
    # because the files differ in what may be split. The selection sweeps are
    # one independent test per fixture (the recorded-combo tests bypass the
    # ``_run_once`` memo), so their tests are packed one by one under
    # --dist=load. Everything else keeps --dist=loadfile and is packed a whole
    # file at a time: selection-invariant and the rescue ladder share the memo
    # within a file, and the rest were never audited for splitting.
    "slow": Lane(
        markers="slow and not freerouting and not bbox and not openems and not sch_gd_heavy",
        deselect=tuple(OVER_CAP),
        shards=(
            Shard("solo-sweep", (*WALL_CLOCK, SOLO_SWEEP), workers="1"),
            Shard("sweeps", ("tests/test_sch_gd_registry.py",
                             "tests/test_netlist_equivalence.py",
                             "tests/test_golden_harness.py",
                             "tests/test_legibility_floor.py",
                             "tests/test_solar_charger_regression.py"),
                  parts=AUTO, dist="load", balance=True),
            Shard("files", REMAINDER, parts=AUTO, balance=True),
        ),
    ),
    # openEMS FDTD solves. One solve per job at a time: the engine threads
    # over every core, and the old box's times were taken that way (serial).
    # SEED_FACTOR is a CPU-bound number and FDTD is memory-bound, so these
    # jobs pack to half the usual target until hosted junit has timed them.
    "openems": Lane(
        markers="openems",
        needs=("openems",),
        deselect=tuple(OVER_CAP),
        shards=(Shard("openems", REMAINDER, parts=AUTO, dist="load", workers="1",
                      balance=True, target_min=TARGET_MIN // 2),),
    ),
    # Weekly: the sch_gd_heavy rows (tests/_sch_gd_heavy.py), 2-3 h each on
    # the old box. Independent fixtures, packed one by one.
    "sch-gd-heavy": Lane(
        markers="sch_gd_heavy and slow and not freerouting and not bbox and not openems",
        deselect=tuple(OVER_CAP),
        shards=(
            Shard("warm-sweeps", WARM_SWEEPS, parts=len(WARM_SWEEPS), dist="load",
                  workers="1"),
            Shard("sch-gd-heavy", REMAINDER, parts=AUTO, dist="load", balance=True),
        ),
    ),
}


def only_files() -> tuple[str, ...]:
    return tuple(os.environ.get(ONLY_ENV, "").split())


def scoped_parts(lane: Lane, shard: Shard, files: tuple[str, ...]) -> int:
    """How many jobs ``files`` need, never more than the whole lane gets. From
    the time tables alone: the plan job that asks has no pytest to collect with."""
    wanted = set(files)
    times = {n: t for n, t in load_durations().items()
             if n.split("::", 1)[0] in wanted and n not in lane.deselect}
    times.update(dict.fromkeys(files, FILE_S))
    return min(shard.parts, auto_parts(sorted(times), times, shard.plan_workers(),
                                       shard.dist, PR_TARGET_MIN))


def lane_named(name: str) -> Lane:
    """The lane, with ``default`` cut to ``$CI_ONLY_FILES`` when that is set.
    The plan job and every shard resolve it to the same jobs."""
    lane, files = LANES[name], only_files()
    if name != "default" or not files:
        return lane
    (shard,) = lane.shards
    return replace(lane, shards=(replace(shard, files=files,
                                         parts=scoped_parts(lane, shard, files)),))


_COLLECTED: dict[tuple, list[str]] = {}


def collect(markers: str, paths: list[str] | None = None,
            ignores: list[str] | None = None,
            deselects: tuple[str, ...] = ()) -> list[str]:
    key = (markers, tuple(paths or ()), tuple(ignores or ()), deselects)
    if key not in _COLLECTED:
        _COLLECTED[key] = _collect(markers, paths, ignores, deselects)
    return _COLLECTED[key]


def _collect(markers: str, paths: list[str] | None,
             ignores: list[str] | None, deselects: tuple[str, ...]) -> list[str]:
    cmd = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "--collect-only",
           "-q", "-m", markers, *(paths or []), *(f"--ignore={p}" for p in ignores or []),
           *(f"--deselect={n}" for n in deselects)]
    out = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if out.returncode not in (0, 5):   # 5 = nothing collected
        sys.stderr.write(out.stdout[-4000:] + out.stderr[-4000:])
        raise SystemExit(f"collection failed ({out.returncode}): {' '.join(cmd)}")
    return sorted(line for line in out.stdout.splitlines() if "::" in line)


def named_files(lane: Lane) -> list[str]:
    return [f for s in lane.shards if isinstance(s.files, tuple) for f in s.files]


def lane_nodeids(lane: Lane) -> list[str]:
    """Every test the lane owns."""
    return collect(lane.markers, list(lane.scope) or None, deselects=lane.deselect)


def shard_nodeids(lane: Lane, shard: Shard) -> list[str]:
    named = named_files(lane)
    if shard.files == REMAINDER:
        return collect(lane.markers, ignores=[f for f in named if "::" not in f],
                       deselects=lane.deselect + tuple(f for f in named if "::" in f))
    # A node id another shard names is that shard's, even inside a file this one names.
    elsewhere = tuple(f for f in named if "::" in f and f not in shard.files)
    return collect(lane.markers, list(shard.files), deselects=lane.deselect + elsewhere)


def load_durations() -> dict[str, float]:
    """Hosted seconds per node id: the hosted table over the scaled seed."""
    seed = json.loads(SEED.read_text()) if SEED.exists() else {}
    hosted = json.loads(DURATIONS.read_text()) if DURATIONS.exists() else {}
    return {**{n: round(t * SEED_FACTOR, 1) for n, t in seed.items()}, **hosted}


def units(ids: list[str], dist: str) -> list[list[str]]:
    """What xdist schedules as one piece: a test, or under loadfile a file."""
    if dist != "loadfile":
        return [[n] for n in ids]
    files: dict[str, list[str]] = {}
    for n in ids:
        files.setdefault(n.split("::", 1)[0], []).append(n)
    return list(files.values())


def pack(ids: list[str], parts: int, times: dict[str, float], workers: int = WORKERS_PER_JOB,
         dist: str = "load") -> tuple[list[list[str]], list[float]]:
    """``ids`` packed into ``parts`` jobs of ``workers`` workers each: longest
    unit first onto the least-loaded worker. Returns each job's ids and its
    busiest worker's seconds (the job's estimated wall). Deterministic."""
    load = [0.0] * (parts * workers)
    jobs: list[list[str]] = [[] for _ in range(parts)]
    cost = [(sum(times.get(n, UNTIMED_S) for n in u), u) for u in units(ids, dist)]
    for t, u in sorted(cost, key=lambda c: (-c[0], c[1][0])):
        w = min(range(len(load)), key=lambda i: (load[i], i))
        load[w] += t
        jobs[w // workers].extend(u)
    walls = [max(load[j * workers:(j + 1) * workers]) for j in range(parts)]
    return [sorted(j) for j in jobs], walls


def balanced(ids: list[str], parts: int, times: dict[str, float],
             workers: int = WORKERS_PER_JOB, dist: str = "load") -> list[list[str]]:
    return pack(ids, parts, times, workers, dist)[0]


def auto_parts(ids: list[str], times: dict[str, float], workers: int, dist: str,
               target_min: int = TARGET_MIN) -> int:
    """The fewest jobs whose busiest worker fits ``target_min``; when one unit
    is longer than that on its own, the fewest that reach the unit floor."""
    n_units = len(units(ids, dist))
    if n_units == 0:
        return 1
    floor = max(sum(times.get(n, UNTIMED_S) for n in u) for u in units(ids, dist))
    goal = max(target_min * 60, floor)
    for p in range(1, n_units + 1):
        if max(pack(ids, p, times, workers, dist)[1]) <= goal:
            return p
    return n_units


def resolved_parts(lane: Lane, shard: Shard, ids: list[str] | None = None,
                   times: dict[str, float] | None = None) -> int:
    if shard.parts != AUTO:
        return shard.parts
    ids = shard_nodeids(lane, shard) if ids is None else ids
    times = load_durations() if times is None else times
    return auto_parts(ids, times, shard.plan_workers(), shard.dist, shard.target_min)


def shard_plan(lane: Lane, shard: Shard, ids: list[str] | None = None,
               times: dict[str, float] | None = None) -> tuple[list[list[str]], list[float]]:
    """Each job's ids and estimated wall seconds, as ``select`` will run them."""
    ids = shard_nodeids(lane, shard) if ids is None else ids
    times = load_durations() if times is None else times
    parts = resolved_parts(lane, shard, ids, times)
    if shard.balance:
        return pack(ids, parts, times, shard.plan_workers(), shard.dist)
    jobs = [ids[p::parts] for p in range(parts)]
    return jobs, [pack(j, 1, times, shard.plan_workers(), shard.dist)[1][0] for j in jobs]


def part_nodeids(lane: Lane, shard: Shard, part: int) -> list[str]:
    return shard_plan(lane, shard)[0][part - 1]


def fold_durations(junit_paths: list[str]) -> dict[str, float]:
    """``ci_durations.json`` with each test's time from these junit reports
    (the per-job ``junit-*`` artifacts) replacing the old one. Tests under 2 s
    are left out: they cost ``UNTIMED_S`` each in the plan."""
    import xml.etree.ElementTree as ET
    pkg = PYPROJECT.parent
    times = json.loads(DURATIONS.read_text()) if DURATIONS.exists() else {}
    for path in junit_paths:
        for tc in ET.parse(path).iter("testcase"):
            parts = (tc.get("classname") or "").split(".")
            for k in range(len(parts), 0, -1):
                f = "/".join(parts[:k]) + ".py"
                if (pkg / f).exists():
                    n = "::".join([f, *parts[k:], tc.get("name") or ""])
                    t = float(tc.get("time") or 0)
                    if t >= 2.0:
                        times[n] = round(t, 1)
                    else:
                        times.pop(n, None)
                    break
    return dict(sorted(times.items()))


def matrix(lane_name: str) -> dict:
    lane = lane_named(lane_name)
    return {"include": [
        {"shard": s.name, "part": p, "parts": parts, "dist": s.dist, "workers": s.workers}
        for s in lane.shards
        for parts in (resolved_parts(lane, s),)
        for p in range(1, parts + 1)]}


def check(lane_name: str) -> list[str]:
    lane = LANES[lane_name]
    bad = []
    names = [s.name for s in lane.shards]
    if len(set(names)) != len(names):
        bad.append(f"duplicate shard names: {names}")
    if sum(s.files == REMAINDER for s in lane.shards) > 1:
        bad.append("more than one REMAINDER shard")
    files = named_files(lane)
    if len(set(files)) != len(files):
        bad.append(f"a file is named by more than one shard: {files}")
    times = load_durations()
    seen: dict[str, str] = {}
    for s in lane.shards:
        if s.parts == AUTO and not s.balance:
            bad.append(f"shard {s.name!r}: parts=AUTO needs balance=True")
        ids = shard_nodeids(lane, s)
        if not ids:
            bad.append(f"shard {s.name!r} selects no tests")
            continue
        if s.parts > len(ids):
            bad.append(f"shard {s.name!r} has {s.parts} parts but {len(ids)} tests")
        for n in ids:
            if n in seen:
                bad.append(f"{n} is in shard {seen[n]!r} and {s.name!r}")
            seen[n] = s.name
            if times.get(n, 0) > BUDGET_MIN * 60 and n not in OVER_CAP:
                bad.append(f"{n} alone is estimated at {times[n] / 60:.0f} min, past "
                           f"the {BUDGET_MIN}-min budget: make it cheaper or list it "
                           "in OVER_CAP")
        for p, wall in enumerate(shard_plan(lane, s, ids, times)[1], 1):
            if wall > BUDGET_MIN * 60:
                bad.append(f"shard {s.name!r} part {p} is estimated at {wall / 60:.0f} "
                           f"min, past the {BUDGET_MIN}-min budget: add parts")
    everything = set(lane_nodeids(lane))
    missing = sorted(everything - set(seen))
    if missing:
        bad.append(f"{len(missing)} tests are in no shard, e.g. {missing[:5]}")
    print(f"{lane_name}: {len(everything)} tests in "
          f"{len(matrix(lane_name)['include'])} jobs", file=sys.stderr)
    return bad


def plan(lane_name: str) -> str:
    """A markdown table of the lane's jobs and their estimated minutes."""
    lane = LANES[lane_name]
    times = load_durations()
    hosted = json.loads(DURATIONS.read_text()) if DURATIONS.exists() else {}
    rows = [f"| `{lane_name}` job | tests | est. min | timed on hosted |",
            "|---|---:|---:|---:|"]
    for s in lane.shards:
        jobs, walls = shard_plan(lane, s, times=times)
        for p, (ids, wall) in enumerate(zip(jobs, walls, strict=True), 1):
            rows.append(f"| {s.name} {p}/{len(jobs)} | {len(ids)} | {wall / 60:.0f} | "
                        f"{sum(n in hosted for n in ids)} |")
    over = [n for n in OVER_CAP if n in set(lane_nodeids(Lane(lane.markers, ())))]
    if over:
        rows.append("")
        rows.append(f"Not run here, over the {BUDGET_MIN}-min budget alone (`OVER_CAP`):")
        rows += [f"- `{n}` ({OVER_CAP[n]})" for n in over]
    return "\n".join(rows)


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[0] == "markers":
        print(LANES[argv[1]].markers)
        return 0
    if len(argv) >= 2 and argv[0] == "matrix":
        print(json.dumps(matrix(argv[1])))
        return 0
    if len(argv) == 2 and argv[0] == "plan":
        print(plan(argv[1]))
        return 0
    if len(argv) == 4 and argv[0] == "select":
        lane = lane_named(argv[1])
        shard = next(s for s in lane.shards if s.name == argv[2])
        ids = part_nodeids(lane, shard, int(argv[3]))
        if not ids and only_files():    # e.g. every test in the file is ``slow``
            return 0
        if not ids:
            print(f"::error::{argv[1]}/{argv[2]} part {argv[3]} selects no tests",
                  file=sys.stderr)
            return 1
        print("\n".join(ids))
        return 0
    if len(argv) >= 2 and argv[0] == "durations":
        DURATIONS.write_text(json.dumps(fold_durations(argv[1:]), indent=0) + "\n")
        return 0
    if len(argv) in (2, 4) and argv[0] in ("check", "gha"):
        bad = check(argv[1])
        for b in bad:
            print(f"::error::{argv[1]} shard plan: {b}", file=sys.stderr)
        if bad or argv[0] == "check":
            return 1 if bad else 0
        with open(argv[2], "a") as out:
            out.write(f"{argv[1]}={json.dumps(matrix(argv[1]))}\n")
        with open(argv[3], "a") as summary:
            summary.write(plan(argv[1]) + "\n\n")
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

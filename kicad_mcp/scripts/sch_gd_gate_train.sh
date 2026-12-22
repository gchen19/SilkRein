#!/usr/bin/env bash
# sch_gd canonical gate train — THE pre-commit battery for schematic-writer work.
#
# Usage (from kicad_mcp/, venv active or .venv present):
#   scripts/sch_gd_gate_train.sh          # full train   (registry-bound; see wall times below)
#   scripts/sch_gd_gate_train.sh fast     # no registry/scaffold (~35-45 min wall)
#   scripts/sch_gd_gate_train.sh smoke    # low-risk tier: canaries + diff-affected files
#   scripts/sch_gd_gate_train.sh floor    # ONLY the L6 legibility floor (lever-flip gate)
#
# Wall times (SR-1484). The old "~70-80 min, scaffold-bound" for `full` was wrong
# for months: measured 2026-09/10, `full` took 340-478 min, the registry group
# ALONE 5h40m-7h58m, because it ran the SR-940 heavy fixtures (tps546c25's one
# registry row is c 7900-11600 s). `full` is registry-bound, not scaffold-bound.
# With the heavy rows excluded (below), measured 2026-10-04 at load ~3-8:
# `full` 59 min wall — registry 58m49s (104 tests; tps546c23 alone 21 min),
# scaffold 18m05s, main 17m03s, floor 10m15s, all concurrent.
#
# sch_gd_heavy (SR-1484, decided 2026-10-03): EVERY tier now excludes the
# `sch_gd_heavy` rows (tests/_sch_gd_heavy.py — the SR-940 ledger) by default.
# Their coverage is the weekly CI lane, .github/workflows/weekly-heavy.yml.
# Only the registry group ever selected one (5 of its 109 rows); main/smoke/
# scaffold inherit pyproject's `not slow` and every heavy row is also `slow`
# (tests/test_sch_gd_heavy_lane_940.py pins that), and the floor file has none
# — it carries the same exclusion anyway so the rule is one expression.
# GATE_TRAIN_INCLUDE_HEAVY=1 restores the pre-SR-1484 selection (hours more).
#
# Layout (2026-07-02 rework; was 5 one-process serial groups — lever_invariants
# alone ran ~95 min serial on a quiet box and set the wall time):
#   main      the 13 scorecard/floor/golden/port-label/lever files in ONE
#             pytest under -n $GATE_TRAIN_NX --dist=loadfile. loadfile keeps
#             each FILE's tests on one worker (in-file ordering preserved) and
#             is the exact config the CI fast gate runs green (-n 8).
#   scaffold  (full only) own process, SERIAL by default — the seed-determinism
#             tests spawn fresh interpreters off the live tree; per-test
#             distribution (--dist=load) is NOT CI-validated. Opt in with
#             GATE_TRAIN_SCAFFOLD_NX=4 once you've compared a run vs serial.
#   registry  (full only) own process — needs the -m "slow or not slow"
#             override for the recorded-combo + order-independence sweeps
#             (narrowed to "(slow or not slow) and not sch_gd_heavy" unless
#             GATE_TRAIN_INCLUDE_HEAVY=1 — see above).
#   floor     (full + fast) own process — tests/test_legibility_floor.py, the L6
#             legibility floor. Own group for TWO reasons, both load-bearing:
#             (a) the file is module-level @pytest.mark.slow, so pyproject's
#                 default addopts (-m 'not ... and not slow') deselect all 66 of
#                 its tests. Folding it into MAIN_FILES would collect ZERO and
#                 read green — the same "a deselected marker with no CI lane is
#                 not a test" shape SR-786 filed. It needs the registry group's
#                 -m "slow or not slow" override, which is per-process.
#             (b) it is SERIAL by nature: --dist=loadfile pins a file to one
#                 xdist worker anyway, and its no_regression/ratchet pair per
#                 fixture shares the in-process emit_cache, so keeping both on
#                 one worker is 33 cold buck emits instead of 66.
#             Measured 2026-08-05 on this box: 66 tests, 7m43s serial at load
#             ~28 (adp5052 120s + tps65263 99s + tps546c25 65s are half of it).
#             The groups run CONCURRENTLY, so it costs ~0 wall against full's
#             registry-bound wall and rides well under fast's ~35-45 min.
#             Before SR-786 this file was in NO tier (not MAIN_FILES, not
#             scaffold/registry) — only nightly-heavy's slow-regression
#             `remainder` shard ran it, and that lane was red/timeout-killed for
#             weeks (SR-459/SR-643/SR-809). `floor` mode runs it alone, which is what
#             a default-ON lever flip needs (feedback: validate_levers_over_
#             full_floor_set).
#
# smoke mode = port_labels + golden_harness canaries (fast byte-emission gate)
# plus whatever ../.github/ci_affected.py maps the diff to (GATE_TRAIN_BASE ..
# working tree; default base = merge-base with origin/main). A BROAD diff
# escalates to the fast-train file set. For LOW-RISK changes only — fast/full
# remain the bar before committing lever/engine work.
#
# Known-red deselection: ../.github/ci_deselect.py output is applied by default
# so GREEN means green. Its golden-gap half is computed from THIS tree's
# goldens, so dev worktrees with local baselines deselect less automatically.
# GATE_TRAIN_NO_DESELECT=1 runs unscoped (nightly parity).
#
# Box etiquette: a /tmp flock serializes trains across agents/worktrees — two
# trains back-to-back finish sooner than two interleaved (the 2026-07-02
# contended run took 2x the quiet baseline). Waits for the holder by default;
# GATE_TRAIN_NOWAIT=1 exits 3 instead. GATE_TRAIN_DRYRUN=1 prints the composed
# commands and exits without running or locking. It also waits while the
# nightly openems-solver CI job runs on this box (SR-2377);
# GATE_TRAIN_SOLVER_NOWAIT=1 warns and runs anyway.
#
# Rules (each bitten at least once — see design/_archive/sch_gd_writer_improvement_kickoff_2026-06-12.md):
# - Do NOT edit product files while this runs: the scaffold seed-determinism
#   test spawns fresh interpreters off the live tree mid-suite.
# - Do NOT wrap in `timeout`: orient ~10 min+, faithfulness params ~20 min.
# - Don't pipe suite output through `tail` when debugging a failure — rerun the
#   single test for the assertion text.
# - test_golden_harness + test_sch_gd_port_labels are train members as of
#   2026-06-12: both caught regressions the previous train composition missed
#   (crystal_rotated stale emit golden; opamp port-labels silent drop).
# - Keep this file BASH 3.2 clean (SR-908). A real train is Linux-only, but
#   tests/test_legibility_floor_sentinel.py executes the DRYRUN path above on
#   every runner, and macOS's /bin/bash is 3.2.57 — no associative arrays, no
#   mapfile, no ${var^^}. That sentinel's static guard fails the build if one
#   creeps back in.
set -u

# SR-2376: yield the CPU to the self-hosted CI runner, which shares this box.
# On 11-01 six trains plus ad-hoc xdist runs took load 6 -> 25-48 on 24 cores
# and stretched the nightly openems-solver job 5h41m -> 6h40m of its 7h limit.
# Re-exec once under nice 10; CI (GITHUB_ACTIONS) keeps full priority, and
# SILKREIN_NO_NICE=1 opts out. tests/conftest.py does the same for -n runs.
_NO_NICE=${SILKREIN_NO_NICE:-${SILKROUTE_NO_NICE:-0}}  # legacy-name: the old variable still works
if [ -z "${GITHUB_ACTIONS:-}" ] && [ "$_NO_NICE" != 1 ] \
   && [ -z "${_GATE_TRAIN_NICED:-}" ] && command -v nice >/dev/null 2>&1; then
  _GATE_TRAIN_NICED=1 exec nice -n 10 bash "$0" "$@"
fi

cd "$(dirname "$0")/.." || exit 1
# Worktrees borrow the main checkout's venv; PYTHONPATH pins imports to THIS tree.
export PYTHONPATH=$PWD${PYTHONPATH:+:$PYTHONPATH}
# pytest resolution (SR-788). A PROJECT VENV WINS OVER $PATH — the old order was
# `${PYTEST:-pytest}` and only fell back to a venv when PATH had no pytest at
# all. On a box with a user-level pytest (~/.local/bin) that meant:
#   * the train ran on the wrong interpreter, which cannot import the project;
#   * so `ci_deselect.py` died with ModuleNotFoundError, which `2>/dev/null ||
#     DESELECT=""` swallowed whole;
#   * so the run applied 0 deselects instead of 37 and reported the entire
#     declared known-red ledger as fresh failures.
# "GREEN means green" is the one property this train exists to provide, and it
# stopped holding with no warning. An explicit PYTEST= still wins over both.
PY=${PYTEST:-}
if [ -z "$PY" ]; then
  for cand in .venv/bin/pytest /home/user/SilkRoute/kicad_mcp/.venv/bin/pytest; do
    if [ -x "$cand" ]; then PY=$cand; break; fi
  done
fi
[ -n "$PY" ] || PY=pytest
if ! command -v "$PY" >/dev/null 2>&1 && [ ! -x "$PY" ]; then
  echo "no pytest found (set PYTEST=...)" >&2
  exit 1
fi
# Matching python for the .github helper scripts (they import kicad_mcp).
PYDIR=$(dirname "$(command -v "$PY" 2>/dev/null || echo "$PY")")
PYBIN=$PYDIR/python
[ -x "$PYBIN" ] || PYBIN=python3
echo ">> pytest: $PY"
echo ">> python: $PYBIN"

# Preflight (SR-862): the main group runs under `-n $NX --dist=loadfile`. Without
# pytest-xdist that group dies in ~1 s with `unrecognized arguments: -n`, and
# because the groups run in parallel and are only reported at the end, a full
# train can burn 12 h on the registry group before anyone learns the 13-file
# bulk of it never collected a test. Fail here instead, in one second.
if ! "$PYBIN" -c "import xdist" >/dev/null 2>&1; then
  echo "FATAL: pytest-xdist is not importable by $PYBIN." >&2
  echo "       The train's main group needs it (-n N --dist=loadfile)." >&2
  echo "       Fix: pip install -e \".[dev]\"   (xdist is a [dev] dep as of SR-862)" >&2
  exit 1
fi

MODE=${1:-full}
case $MODE in full|fast|smoke|floor) ;; *) echo "unknown mode: $MODE (full|fast|smoke|floor)" >&2; exit 2 ;; esac

NX=${GATE_TRAIN_NX:-8}
# --durations feeds group rebalancing; no:cacheprovider keeps the parallel
# invocations from racing on .pytest_cache (same reason CI passes it).
COMMON="-p no:cacheprovider --durations=25"

DESELECT=""
if [ "${GATE_TRAIN_NO_DESELECT:-0}" != 1 ] && [ -f ../.github/ci_deselect.py ]; then
  # SR-788: this used to be `2>/dev/null || DESELECT=""`, which turned a crashed
  # helper into a silent zero-deselect run. The ONLY tell was the absence of the
  # ">> applying N" line in a long log. A ledger that fails to load is not the
  # same as an empty ledger — refuse rather than run a train whose GREEN cannot
  # mean green.
  if ! DESELECT=$("$PYBIN" ../.github/ci_deselect.py 2>&1); then
    echo "FATAL: ci_deselect.py failed under $PYBIN — refusing to run with 0 deselects." >&2
    echo "       Its output was:" >&2
    printf '%s\n' "$DESELECT" | sed 's/^/         /' >&2
    echo "       A train run without the known-red ledger reports every declared" >&2
    echo "       red as a fresh failure. Set PYTEST= to the project venv's pytest," >&2
    echo "       or GATE_TRAIN_NO_DESELECT=1 to run unscoped ON PURPOSE." >&2
    exit 1
  fi
  # SR-1116: a --deselect naming an id that no longer collects is a SILENT no-op,
  # so a stale entry means a test the train believes is muted is actually
  # running (or, in SR-1086's case, hanging). ~2 s of `--collect-only` over just
  # the ledger's own files. Refuse rather than run a train whose ledger lies.
  if ! VERIFY=$("$PYBIN" ../.github/ci_deselect.py --verify 2>&1); then
    echo "FATAL: the ci_deselect ledger has entries that no longer collect:" >&2
    printf '%s\n' "$VERIFY" | sed 's/^/         /' >&2
    echo "       Fix or delete them (a stale deselect silently does nothing)," >&2
    echo "       or GATE_TRAIN_NO_DESELECT=1 to run unscoped ON PURPOSE." >&2
    exit 1
  fi
  printf '%s\n' "$VERIFY" | sed 's/^/>> /'
  n=$(printf '%s\n' "$DESELECT" | grep -o -- --deselect | wc -l)
  if [ "$n" -eq 0 ]; then
    echo ">> NOTE: ci_deselect.py returned an EMPTY ledger. Expected when" >&2
    echo "   STATIC_DESELECT/FLAKY_DESELECT are empty and every golden is" >&2
    echo "   committed (SR-2161: known reds are strict xfails now); suspicious if" >&2
    echo "   the ledger file still lists entries." >&2
  else
    echo ">> applying $n known-red deselects from ci_deselect.py (GATE_TRAIN_NO_DESELECT=1 to disable)"
  fi
fi

# SR-1484: the sch_gd_heavy rows (SR-940 ledger) run WEEKLY in CI, not here, unless
# opted in. SLOW_ALL is the slow-marker override every -m group carries; the
# parentheses are load-bearing (`and` binds tighter than `or` in pytest -m).
# Ledger size is informational only — the marker itself does the selecting, so
# a helper failure here cannot change what runs.
N_HEAVY=$("$PYBIN" -m tests._sch_gd_heavy --all 2>/dev/null | grep -c '::') || N_HEAVY="?"
if [ "${GATE_TRAIN_INCLUDE_HEAVY:-0}" = 1 ]; then
  SLOW_ALL="slow or not slow"
  echo ">> INCLUDING the $N_HEAVY sch_gd_heavy rows (GATE_TRAIN_INCLUDE_HEAVY=1) — the registry group runs hours longer"
else
  SLOW_ALL="(slow or not slow) and not sch_gd_heavy"
  echo ">> excluding the $N_HEAVY sch_gd_heavy rows — weekly-heavy.yml owns them (GATE_TRAIN_INCLUDE_HEAVY=1 to include)"
fi

# Longest files first so xdist's loadfile scheduler doesn't leave a heavy file
# for last (refine the order from the --durations=25 output as data lands).
# tests/test_legibility_floor_sentinel.py is last on purpose: it is seconds, and it
# holds the SR-786 guards that the FLOOR group below exists and keeps its slow-marker
# override — the floor's meta-gate rides here because the floor itself is too slow to.
# tests/test_1742_symbol_field_justify.py (SR-2035): its own-body caption ceiling reads
# every committed golden, so a golden re-record can trip it — and before SR-2035 no
# group ran it, so a full train went green on a PR whose CI then went red on it.
MAIN_FILES="tests/test_sch_gd_scorecard.py tests/test_connection_aware_orient.py tests/test_netlist_equivalence.py tests/test_coupled_mirror.py tests/test_sch_gd_determinism.py tests/test_sch_gd_corpus_lethal_floor.py tests/test_golden_harness.py tests/test_gap_corpus_decoys.py tests/test_sch_gd_lane_arbiter.py tests/test_pin_anchor_bus_override.py tests/test_sch_gd_input_order.py tests/test_sch_gd_foreign_wire.py tests/test_sch_gd_port_labels.py tests/test_1742_symbol_field_justify.py tests/test_legibility_floor_sentinel.py"

# The L6 legibility floor. Needs the slow-marker override (see the layout note
# above) — without it pytest collects 0 of its 66 tests and exits green.
FLOOR_CMD="$PY $COMMON $DESELECT tests/test_legibility_floor.py -m \"$SLOW_ALL\""

# (The `legacy` group — 27 files driving the legacy sch_writer emitter's SR-709 flags —
# was removed with that emitter in SR-1732. Its audit files that survive read the frozen
# toy corpus, tests/fixtures/frozen_legacy/, and run in the default suite.)

# Group table. Deliberately NOT a bash-4 associative array (SR-908): macOS ships
# bash 3.2.57 as /bin/bash, `declare -A` is a runtime error there, and
# tests/test_legibility_floor_sentinel.py executes the DRYRUN path below on
# EVERY runner — so this file has to parse and run under 3.2 even though a real
# train (flock, the silkroute-local runner) is Linux-only. Ordered name list +
# one CMD_<name> variable each; group names are plain identifiers by contract.
TRAIN_GROUPS=""
add_group() {                      # add_group <name> <command>
  TRAIN_GROUPS="${TRAIN_GROUPS:+$TRAIN_GROUPS }$1"
  eval "CMD_$1=\$2"
}
group_cmd() { eval "printf '%s' \"\$CMD_$1\""; }

if [ "$MODE" = floor ]; then
  add_group floor "$FLOOR_CMD"
elif [ "$MODE" = smoke ]; then
  BASE=${GATE_TRAIN_BASE:-}
  if [ -z "$BASE" ]; then
    BASE=$(git merge-base HEAD origin/main 2>/dev/null || git merge-base HEAD main 2>/dev/null || echo "")
  fi
  AFFECTED=""
  if [ -n "$BASE" ] && [ -f ../.github/ci_affected.py ]; then
    # stderr to a FILE rather than /dev/null (SR-1357): the selector now reports
    # which expensive files it cost-DEFERRED, and swallowing that would make the
    # train's smoke tier quietly narrower than its log claims. Genuine selector
    # errors were the reason for /dev/null and are still not fatal — the `||`
    # below still handles them — they are just visible now.
    # mktemp, NOT $LOGDIR: this runs ~55 lines before LOGDIR is assigned, so
    # "$LOGDIR/affected.err" would expand to "/affected.err" and the redirect
    # would die on permissions.
    AFF_ERR=$(mktemp)
    AFFECTED=$("$PYBIN" ../.github/ci_affected.py "$BASE" WORKTREE 2>"$AFF_ERR") || AFFECTED=""
    [ -s "$AFF_ERR" ] && cat "$AFF_ERR" >&2
    rm -f "$AFF_ERR"
  else
    echo ">> smoke: no diff base resolvable — running canaries only" >&2
  fi
  if [ "$AFFECTED" = FULL ]; then
    echo ">> smoke: BROAD diff — escalating selection to the fast-train file set"
    SMOKE_FILES=$MAIN_FILES
  else
    SMOKE_FILES="tests/test_sch_gd_port_labels.py tests/test_golden_harness.py"
    for t in $AFFECTED; do
      case " $SMOKE_FILES " in *" $t "*) ;; *) SMOKE_FILES="$SMOKE_FILES $t" ;; esac
    done
    echo ">> smoke: diff base $BASE -> $(echo "$SMOKE_FILES" | wc -w) files (2 canaries + affected)"
  fi
  add_group smoke "$PY -n $NX --dist=loadfile $COMMON $DESELECT $SMOKE_FILES"
else
  add_group main "$PY -n $NX --dist=loadfile $COMMON $DESELECT $MAIN_FILES"
  add_group floor "$FLOOR_CMD"
  if [ "$MODE" = full ]; then
    SCF_NX=${GATE_TRAIN_SCAFFOLD_NX:-0}
    SCF_OPTS=""
    [ "$SCF_NX" -gt 0 ] 2>/dev/null && SCF_OPTS="-n $SCF_NX --dist=load"
    add_group scaffold "$PY $SCF_OPTS $COMMON $DESELECT tests/test_sch_gd_scaffold.py"
    add_group registry "$PY $COMMON $DESELECT tests/test_sch_gd_registry.py -m \"$SLOW_ALL\""
  fi
fi

# SR-2377 probe for the nightly openems-solver job (stdlib-only, run by path).
SOLVER_PROBE=kicad_mcp/ci_solver_job.py
SOLVER_PY=$(dirname "$PY")/python
[ -x "$SOLVER_PY" ] || SOLVER_PY=python3
solver_probe() { "$SOLVER_PY" "$SOLVER_PROBE" 2>/dev/null; }

if [ "${GATE_TRAIN_DRYRUN:-0}" = 1 ]; then
  echo "DRYRUN ($MODE) — would run:"
  if [ -z "${GITHUB_ACTIONS:-}" ]; then
    dry_busy=$(solver_probe)
    [ -n "$dry_busy" ] && echo "(a real run would first wait for the nightly openems-solver job, SR-2377: $dry_busy)" >&2
  fi
  for name in $TRAIN_GROUPS; do echo ">> $name: $(group_cmd "$name")"; done
  exit 0
fi

# One train at a time, box-wide (across worktrees/agents).
LOCK=/tmp/kicad_mcp_gate_train.lock
exec 9>>"$LOCK"
if ! flock -n 9; then
  holder=$(cat "$LOCK" 2>/dev/null | tail -1)
  if [ "${GATE_TRAIN_NOWAIT:-0}" = 1 ]; then
    echo "another gate train is running (${holder:-unknown}) — GATE_TRAIN_NOWAIT=1, exiting" >&2
    exit 3
  fi
  echo ">> another gate train holds $LOCK (${holder:-unknown}) — waiting..."
  flock 9
fi
printf 'pid %s mode %s cwd %s started %s\n' $$ "$MODE" "$PWD" "$(date -Is)" >"$LOCK"

# SR-2377: wait while the nightly openems-solver CI job runs on this box. nice 10
# (SR-2376) gives the runner the CPU first, but a train still takes the cores it
# leaves idle and their memory bandwidth (11-01: the job ran 6h40m of its 7h
# cap, 5h41m on a quiet night). The probe is local (the job's flock, then its
# processes; kicad_mcp/ci_solver_job.py), and the wait happens while this train
# holds the train lock, so queued trains run back-to-back once the job ends.
# GATE_TRAIN_SOLVER_NOWAIT=1 warns and runs anyway; CI never waits.
if [ -z "${GITHUB_ACTIONS:-}" ]; then
  solver_busy=$(solver_probe)
  if [ -n "$solver_busy" ]; then
    if [ "${GATE_TRAIN_SOLVER_NOWAIT:-0}" = 1 ]; then
      echo ">> WARNING: the nightly openems-solver job is running on this box (SR-2377); GATE_TRAIN_SOLVER_NOWAIT=1, running anyway:" >&2
      echo "$solver_busy" | sed 's/^/     /' >&2
    else
      printf 'pid %s mode %s cwd %s waiting-for-openems-solver since %s\n' $$ "$MODE" "$PWD" "$(date -Is)" >"$LOCK"
      echo ">> the nightly openems-solver job is running on this box (SR-2377) — waiting (GATE_TRAIN_SOLVER_NOWAIT=1 runs anyway):"
      echo "$solver_busy" | sed 's/^/     /'
      "$SOLVER_PY" "$SOLVER_PROBE" --wait --poll "${GATE_TRAIN_SOLVER_POLL:-60}"
      echo ">> openems-solver job gone — starting the train ($(date -Is))"
      printf 'pid %s mode %s cwd %s started %s\n' $$ "$MODE" "$PWD" "$(date -Is)" >"$LOCK"
    fi
  fi
fi

STAMP=$(date +%Y%m%d-%H%M%S)
LOGDIR=logs/gate_train/$STAMP-$MODE
mkdir -p "$LOGDIR"

for name in $TRAIN_GROUPS; do
  echo ">> $name: $(group_cmd "$name")"
  bash -c "$(group_cmd "$name")" >"$LOGDIR/$name.log" 2>&1 &
  eval "PID_$name=\$!"                      # bash 3.2: no associative array
done

FAIL=0
echo
for name in $TRAIN_GROUPS; do
  eval "pid=\$PID_$name"
  if wait "$pid"; then
    status=PASS
  else
    status=FAIL
    FAIL=1
  fi
  summary=$(grep -E "^=+ .*(passed|failed|error)" "$LOGDIR/$name.log" | tail -1)
  printf "%-26s %s  %s\n" "$name" "$status" "${summary:-<no pytest summary — see log>}"
done

echo
echo "logs: $LOGDIR"
if [ "$FAIL" -ne 0 ]; then
  echo "GATE TRAIN RED — rerun the failing test alone for assertion detail."
  exit 1
fi
echo "GATE TRAIN GREEN ($MODE)."

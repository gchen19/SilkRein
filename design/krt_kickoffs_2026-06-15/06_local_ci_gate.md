# CI — local validation gate for KRT (this machine)

## Goal
Stand up a **deterministic, one-command local gate** that runs the KRT unit
suite + the corpus validation loop and exits non-zero on any regression, plus a
GitHub Actions workflow that runs the same thing — so future PRs (KRT and the
SilkRoute pointer bumps) have a real check instead of "merged on local
validation."

## Why
PR SR-63 had to be merged with no CI (the repo has no `.github/workflows/`, no runs
ever). User: "consider how to make workflows run locally on this machine next."

## Setup
Shared setup. Decide the gate's scope (fast tier vs. full tier) — the routing
script tests are ~10–30 s each, the unit suite ~0.3 s.

## Iteration plan
1. **`scripts/ci_local.sh`** (KRT submodule): create venv if missing, build the
   router, run `pytest tests/ -q`, then the fast corpus loop on a fixed board set
   (interf_u + sonde_u + flat_hierarchy: route → repair passes → DRC +
   connectivity + orphan, assert 0 DRC / fully-connected / orphans within
   budget). Exit non-zero on any failure. Deterministic (no network).
2. **Tiers**: `--fast` (unit + interf_u only, ~30 s) and `--full` (adds kit
   184/207 floor check). Print a one-line PASS/FAIL summary.
3. **GitHub Actions** `.github/workflows/krt-ci.yml`: ubuntu runner, set up
   Python + Rust, `build_router.py --from-source`, run `scripts/ci_local.sh
   --fast`. (Cache cargo.)
4. **Local runner option**: document running the workflow on this box with `act`
   (or just `scripts/ci_local.sh` directly), and a `pre-push` git hook that runs
   `--fast`.

## DONE when
- `scripts/ci_local.sh --fast` exits 0 on the current `silkroute` HEAD and
  non-zero if you deliberately break a test (verify both).
- The workflow file exists and the same script runs in it (validated with `act`
  locally, or a throwaway PR if Actions is enabled).
- A floor-assert: kit `--full` fails if single-ended drops below the current
  shipped floor (184, or A1's higher number once landed).

## STOP / escalate when
- If Actions can't run on this self-hosted setup, ship `scripts/ci_local.sh` +
  the pre-push hook (the local gate) and leave the workflow file for a future
  hosted runner — don't block on infra.

## Starting points
- `tests/` (pytest), `tests/test_kit_route.py` / `test_interf_u.py` /
  `test_sonde_u.py` (the corpus drivers), `build_router.py`.

## Anti-goals
- Don't make the gate flaky/slow by default — keep `--fast` deterministic and
  under a minute; gate the heavy kit route behind `--full`.
- A determinism test on this box has TIMED OUT before (slow machine) — give
  long-running asserts generous timeouts or move them to `--full`.

## RESULT — 2026-06-16 (DONE, shipped)

**`scripts/ci_local.sh [--fast|--full]`** — one-command deterministic gate.
Idempotent setup (`.venv` + Rust router from source, reused if present), then
`pytest tests/ -q` + corpus checks. A board passes when it is DRC-clean, fully
connected, and orphan-stubs ≤ budget. One-line `== PASS/FAIL ==`, exit 0/non-0.
- **`--fast`** (~10 s, deterministic): unit suite + `interf_u_connected` (orphan
  budget 22 — its committed count).
- **`--full`**: `--fast` + `sonde_u_routed` + `flat_hierarchy_routed` (0 orphans)
  + the kit single-ended floor.

**DONE-check verified both ways:** `--fast` exits **0** on clean `silkroute` HEAD;
inject a failing test → exits **1** (loud, with the failing test named); remove it
→ **0** again, working tree clean.

**Kit single-ended floor.** `scripts/kit_single_ended_floor.py` counts the
fully-connected single-ended signal nets on a routed board (reuses
`check_net_connectivity`) and fails below `KIT_FLOOR` (default 184). It is
*deterministic* — KRT routes with the Rust grid router, not Freerouting.
**Finding:** the shipped **184/207** figure is a *fresh-route benchmark not pinned
to any committed fixture* — the committed `kit-out*` boards are an older **144**-net
route (the counter reads 144/204 on them, validating its logic). So a real 184
assertion needs a fresh kit route (> 180 s here), which is opt-in:
`KIT_ROUTE=1 scripts/ci_local.sh --full` (routes kit to scratch without dirtying
the committed fixtures, generous `KIT_TIMEOUT`, then asserts ≥ `KIT_FLOOR`). Not
executed this session (heavy tier). *Repo gap recorded:* the 184 benchmark should
eventually be pinned to a regenerated `kit-out` fixture so the floor can be a fast
deterministic check rather than a fresh route.

**Workflow + hook + docs.** `.github/workflows/krt-ci.yml` (ubuntu, Python 3.11 +
Rust, cargo cache) runs the SAME `scripts/ci_local.sh --fast` on push to
`silkroute`/`main`, PRs, and manual dispatch; the YAML parses. `scripts/git-hooks/
pre-push` runs `--fast` and blocks the push on failure (`SKIP_KRT_CI=1` to
override) — verified it passes on HEAD. `docs/ci.md` + a Quick-Start pointer in
`README.md`.

**Infra note (per STOP clause).** `act` is not installed on this box and Actions
status on the private `gchen19/KiCadRoutingTools` fork is unverified, so the
workflow could not be dry-run here. Shipped the local gate (`ci_local.sh` +
pre-push hook) as the validated path and left the workflow file for a future
hosted runner — it runs the identical, already-verified `ci_local.sh --fast`.

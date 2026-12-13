# PROGRESS — SR-307 nightly-heavy freerouting lane persistently red

Branch: `fix/307-freerouting-nightly` (create off `origin/main`).
Repo layout: product code `kicad_mcp/kicad_mcp/`, tests `kicad_mcp/tests/`,
pytest CWD = `~/SilkRoute/kicad_mcp`.

> **Prep session 2026-07-19 did the investigation below — read it before
> touching anything.** It changes the issue's framing: the lane is measuring
> two *different* machines on different nights, and the most recent run routed
> nothing at all. Milestones start at "make the lane trustworthy", not "fix the
> router".

## Milestone status
- [ ] 1. Make the lane deterministic + honest (pin the runner; unavailable ⇒ hard fail in CI)
- [ ] 2. Re-measure on a quiet, routing-capable box (the issue's disambiguation ask)
- [ ] 3. Fix per the measured cause (load / timeout / drift)
- [ ] 4. Close the loop (issue update, deselect list, PR)

---

## ⚠️ HEADLINE FINDING — the lane runs on TWO different runners

Two self-hosted runners both carry the `silkroute-local` label, so
`runs-on: [self-hosted, silkroute-local]` in `.github/workflows/nightly-heavy.yml`
is **non-deterministic**:

| Runner name | Machine | Workspace | Java 25? |
|---|---|---|---|
| `silkroute-local` | the Linux box (`linux-box`) | `/home/ci/actions-runner` | **yes** (`~/.local/opt/jdk25/bin/java`) |
| `wsl-runner` | `windows-box` (WSL) | `/home/ci/actions-runner` | **no** (distro Java 21) |

`gh api repos/gchen19/SilkRoute/actions/runners` confirms both are online with
the `silkroute-local` label.

### What each runner produced

| Run | Date | Runner | Outcome |
|---|---|---|---|
| 29571812621 | 07-17 | `silkroute-local` | Java present ⇒ routes really ran ⇒ **the symptoms the issue describes** (300 s solar timeout, bq25622 unconnected, tps61235 strategic) |
| 29682335923 | 07-19 | `wsl-runner` | Java 25 absent ⇒ **Freerouting unavailable ⇒ 18/23 freerouting tests silently SKIPPED**; nothing was routed |

**So the issue's evidence (07-08 … 07-17) is from `silkroute-local`, and the
newest run measured nothing.** Any "is it still red?" question must first pin
the runner.

### Why 07-19 skipped (exact chain)
1. `nightly-heavy.yml` hardcodes `FREEROUTING_JAVA: ~/.local/opt/jdk25/bin/java`.
   On `wsl-runner` that path does not exist.
2. `autorouter/freerouting.py::_find_java` (line ~154) does
   `if env and Path(env).exists()` — a **non-existent** env path falls through
   to auto-discovery (added by PR SR-355, merged 07-19 05:57, i.e. hours before
   this run). Good: a stale env var does not defeat discovery.
3. Auto-discovery finds `wsl-runner`'s distro Java **21**.
4. `FreeroutingJarBackend.available()` (line ~198) rejects it: Freerouting
   2.2.x requires Java **25** (`_min_java_major`), returning
   `"needs Java 25+ but … is Java 21"`.
5. Tests that guard on `available()` call `pytest.skip("Freerouting not
   available: …")`; the handful that don't guard fail with `autoroute failed`.

Verified on the box: `~/.local/opt/jdk25/bin/java` exists on
`linux-box`; its JVM dir listing shows only Java 21 in `/usr/lib/jvm`.

---

## The 07-19 run, decomposed (42 failed / 153 passed / 43 skipped / 3:47:40)

**None of the issue's named tests appear in the log at all** (0 mentions of
`test_bq25622_genuine`, `test_autoroute_end_to_end`,
`test_strategic_copper_generalizes`) — they were among the 43 skips (`-q` does
not name skips).

Of the 42 failures, the ONLY freerouting-lane ones are:
```
tests/test_tps61235_2layer.py::test_2layer_datasheet_routes_floor_one
tests/test_tps61235_2layer.py::test_2layer_datasheet_routes_floor_zero
```
(both fail `assert out.get("ok")` — no availability guard, see audit below).

### NOT SR-307 — do not chase these
The other ~40 failures are the sch_gd slow lane and belong to **SR-306 / SR-305 /
SR-194**, not this issue:
- `test_sch_gd_registry.py::test_registry_selects_recorded_combo[…]` ×15 —
  `FileNotFoundError: …/tests/goldens/sch_gd_emit/<fx>.combo.json` (missing
  committed goldens).
- `test_golden_harness.py::test_selection_golden_slow[…]` ×7 (SR-306 stale canon).
- `test_legibility_floor.py::…` ×6 (SR-305).
- `test_netlist_equivalence.py::test_netlist_equiv_kicadcli_autoselect[…]` ×4 (SR-306).

---

## Freerouting test inventory + availability-guard audit

23 `@pytest.mark.freerouting` tests across 15 files. **5 tests in 4 files have
no availability guard**, so an unavailable backend turns into a confusing
route-failure instead of a skip:

| File | tests | guard |
|---|---|---|
| test_board_autoroute.py | 2 | yes |
| **test_board_routability.py** | 1 | **NO** |
| test_bq25622_genuine.py | 6 | yes |
| test_dsn_si_roundtrip.py | 1 | yes |
| test_force_path_return_vias.py | 1 | yes |
| test_hot_loop_fixed_wiring.py | 1 | yes |
| test_phase_6b_autoroute.py | 2 | yes |
| **test_phase_8_end_to_end.py** | 1 | **NO** |
| **test_placement_suite.py** | 1 | **NO** |
| test_route_grader.py | 1 | yes |
| test_solar_charger.py | 1 | yes |
| test_strategic_copper_generalizes.py | 1 | yes |
| **test_tps61235_2layer.py** | 2 | **NO** |
| test_waypoint_steer.py | 1 | yes |
| test_wide_traces.py | 1 | yes |

Guard phrasing is inconsistent (`"Freerouting not available"` vs
`"Freerouting unavailable"`) — worth unifying behind one helper.

⚠️ Only `test_tps61235_2layer`'s 2 actually failed on 07-19; the other three
unguarded ones did not appear in the failure list. **Verify** whether they
genuinely invoke the router before assuming they're guard-less in practice.

---

## Code map (verified)

- `.github/workflows/nightly-heavy.yml`
  - `runs-on: [self-hosted, silkroute-local]` ← the ambiguity.
  - `env: FREEROUTING_JAVA: ~/.local/opt/jdk25/bin/java` ← machine-specific.
  - `timeout-minutes: 360`; runs `-m "freerouting or bbox or slow" -n 4 --dist=loadfile -q`.
  - Runs **unscoped** (no `ci_deselect`) — it is the source-of-truth run.
  - Has the SR-304 collision guard (matches by executable, not bare cmdline).
- `kicad_mcp/autorouter/freerouting.py`
  - `_find_java()` ~L152 — env → plugin JRE globs → highest-major discovery.
  - `FreeroutingJarBackend.available()` ~L198 — jar check, java check, **Java-major gate**.
  - `_min_java_major(version)` — 25 for Freerouting 2.2.x.
- `kicad_mcp/tests/test_solar_charger.py:590` — `timeout_s=300.0` (the solar route budget).
- `.github/ci_deselect.py` — known-red deselect list (NOT applied to nightly-heavy).

## Useful commands

```bash
# which runner took a given run + its failure list
gh run view <run-id> --log | grep -m1 "Runner name:"
gh run view <run-id> --log | awk '/short test summary info/,0' | grep -oE "FAILED [^ ]+" | sort -u

gh run list --workflow=nightly-heavy.yml --limit 8 \
  --json conclusion,createdAt,databaseId --jq '.[]|"\(.createdAt[0:16]) \(.conclusion) \(.databaseId)"'

# the issue's disambiguation run, on an IDLE routing-capable box:
cd kicad_mcp && .venv/bin/python -m pytest -m freerouting -p no:xdist -q \
  -k 'bq25622_genuine or autoroute_end_to_end or tps61235'

# is the backend even usable here?
.venv/bin/python -c "from kicad_mcp.autorouter.freerouting import FreeroutingJarBackend as B; b=B(); print(b.available(), b.version)"
```

## Decision tree for milestone 3
- **Route succeeds cleanly on a quiet pinned box** ⇒ hypothesis 1 (shared-runner
  starvation) holds. Give the freerouting subset its own serial phase (`-n 1` /
  `-p no:xdist`) while the slow sch_gd sweep keeps `-n 4`, and/or raise solar's
  300 s budget for CI. The 0.1490 vs 0.1500 mm clearance near-miss is an FR
  local-minimum artifact, consistent with this.
- **Same failures on a quiet box** ⇒ hypothesis 2 (genuine drift). Bisect, but
  note the window is older than 07-08 — find the FIRST red heavy nightly on
  `silkroute-local` (runner-filtered!) before bisecting.

## Log
- 2026-07-19 (prep session): investigation only, no code changed. Established
  the two-runner split, the Java-25 skip chain, the freerouting/sch_gd failure
  split, and the guard audit. Nothing about the router itself has been
  disproved or confirmed yet — the original symptoms remain **unmeasured since
  07-17**.

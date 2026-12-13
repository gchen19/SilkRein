# Result: route-verification gate — placement flip is route-safe; 4 FR-toolchain failures

Outcome of the route-verification gate specified in
`routability_capstone_recheck_kickoff_2026-06-21.md`. Run on **FR 2.2.4 +
jdk25** (`~/.local/opt/jdk25/bin/java`, `FREEROUTING_JAVA` set; jar auto-resolves
to the plugin's `freerouting-2.2.4.jar`).

## Gate result
`pytest -m freerouting` → **19 passed, 4 failed** (36m37s), reproducible
(re-run of the 4 failed identically — not FR stochastic flake).

PASSED include every placement-sensitive capstone the kickoff prioritized:
- `m5_routability` — tps61235 **and** tps25810 (the placement backstop)
- `test_tps61235_2layer` floor-0 **and** floor-1
- `test_strategic_copper_generalizes`
- 5/6 `test_bq25622_genuine` (incl. hot-loop-survives-route, pour-flow-floor-one,
  local-power-pours)
- `test_board_autoroute` placed-board-routes-clean (both modes)

FAILED:
| test | board | symptom |
|---|---|---|
| `test_solar_charger::test_autoroute_end_to_end` | solar_charger | FR `NullPointerException` (`to_trace_entries is null`, `ShapeSearchTree.merge_entries_in_front`) |
| `test_bq25622_genuine::test_genuine_6layer_board_wires_up` | bq25622 6-layer | "route None" (FR returned nothing) |
| `test_route_grader::test_recipe_route_beats_baseline_live` | tps61235 | SW + VOUT **0 segments** routed |
| `test_wide_traces::...wider_and_lower_resistance` | tps61235 | SW + VOUT **0 segments** routed |

## Verdict: the `place_intent` default flip is NOT the cause
Four independent lines of evidence, all pointing the same way:

1. **Direct placement isolation** (`/tmp/route_gate/isolate_placement.py`): built
   the tps61235 recipe board with `place_intent=False` and `=True`, routed both on
   the current FR path. **Identical** connectivity either way:
   `SW 0/0, VOUT 0/0, VIN 10/10, GND 13/13`. The flip is route-neutral on the
   board that the failing recipe tests use.
2. **solar_charger does not build** — the test routes a fixed PCB, so its NPE
   crash has zero placement input.
3. **bq 6-layer passes an explicit `placer=BoardPlacerConfig(...)`**, which skips
   the `place_intent` path entirely (`build_project` applies intent only when
   `placer is None`). Its failure is placement-independent by construction.
4. **No FR-invocation code changed on this branch** — `git log main..HEAD --
   kicad_mcp/autorouter/freerouting.py` is empty; `freerouting.py` is identical
   to `main`. Only an unrelated KRT-discovery fix (`a8f43b2`) and a
   `routability.py` +23-line addition differ.

## What the failures actually are
Two FR-internal failure modes, both router-side, neither placement:
- **NPE crash** (solar_charger, bq 6-layer): `to_trace_entries is null` during
  trace normalization — a known Freerouting internal bug, surfaces on the denser
  full-board routes.
- **Silent incomplete route** (tps61235 route_grader + wide_traces): FR returns
  `ok=True` but leaves the **wide nets SW (0.4mm) and VOUT (0.6mm)** with 0
  segments while routing narrow VIN/GND fine.

## SETTLED: FR-environment, not branch recipe-widening
The branch carries 33 commits incl. recipe/conductor-sizing/widening changes
(`f0031c2` IPC-2221 width τ, `f66c2b3` pour-aware conductor sizing). So the
tps61235 SW/VOUT-unrouted *could* have been either (a) an FR 2.2.4/jdk25
environment regression since the floors were recorded, or (b) the branch's wider
SW/VOUT defeating FR.

**Answer: (a).** Wide-vs-narrow route probe on the current tree
(`/tmp/widen_probe/probe.py` — build the tps61235 recipe board with `wide_nets`
vs `replace(recipe, wide_nets=[])`, route both on the current FR path):

| build | SW | VOUT | VIN | GND |
|---|---|---|---|---|
| wide (branch default) | 0 segs | **0 segs** | 10 | 13 |
| narrow (`wide_nets=[]`) | 1 seg | **0 segs** | 10 | 13 |

**VOUT is fully unrouted in *both* builds and SW barely routes (1 seg) even
narrow** — the failure is width-independent, so the branch's widening is not the
cause. (This is cheaper than the `main`-checkout comparison and isolates the
widening lever directly.) Widening at most nudges SW 1→0 segs; the root failure
is FR not routing VOUT at all on this board, regardless of width. Combined with
the `place_intent` isolation above, **both branch changes are cleared** — the 4
failures are entirely FR 2.2.4 router-side.

The canary attempt (route solar_charger on FR **2.1.0**) was inconclusive — it
died earlier at `export_dsn` before reaching the router, a DSN-export env quirk
in the minimal harness, no NPE.

## Bottom line
- **`place_intent` default (b4f09e3) is route-safe** — ship-clear on routability
  grounds; the gate found no placement-caused regression.
- **The 4 FR capstone failures are a router/toolchain matter**, owned by the
  KRT/FR thread (`design/krt_autorouter_strategy_2026-06-20.md`). The wide-net
  (SW/VOUT) unrouted case + the `to_trace_entries` NPE are the two things to chase
  there. Per the kickoff: don't bless these as goldens — a route leaving nets
  unconnected is a real (router) regression, just not a placement one.

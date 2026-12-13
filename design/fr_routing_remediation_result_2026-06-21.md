# FR routing remediation — session result (2026-06-21)

Continues `design/pcb_pipeline_next_session_scope_2026-06-21.md` on
`pcb-pipeline-dev`. Covers P2 (gate baseline), P1 (mode-A FR-version triage),
and P3 (generalize the mode-B wide-net-escape fix). Toolchain per the
silkroute-machine skill (`kicad_mcp/.venv`, `FREEROUTING_JAVA=jdk25`).

## P2 — gate baseline (the honest "where are we")

`pytest -m freerouting -n 8 --dist=loadfile` over the combined shipping config
(mode-B fix `f1710ce` + P0 loop + current KRT):

**21 passed / 2 failed in 26 min.** Exactly the expected 21/23. The 2 failures
are **both mode A**, and both are **FR-engine ROUTE failures, not AssertionError
on our metrics, not our code**:

- `test_solar_charger.py::test_autoroute_end_to_end` — backend `ok=False`,
  `stage=route`; FR log shows an internal `ERROR …
  InteractiveActionThread.run(InteractiveActionThread.java:274)`.
- `test_bq25622_genuine.py::test_genuine_6layer_board_wires_up` — backend
  `ok=False`, `stage=route` ("autoroute failed: route None"); FR log dies right
  after `Starting routing of 'bq' on 1 thread…` with no SES produced.

Neither is a placement regression: the 21 passing tests include every
placement-sensitive capstone (m5_routability ×2, tps61235_2layer floors, the
bq genuine fidelity/strategic/hot-loop routes, route_grader, strategic_copper).

## P1 — mode-A FR-version triage: **version-pinning is dead**

Goal was to confirm whether FR 2.2.4 regressed vs an older jar and pin a
known-good one. **Refuted for both boards.** Jars available on this box:
`freerouting-{1.9.0,2.1.0}.jar` (`~/.local/opt/freerouting`) and the plugin's
`2.2.4.jar`. The scope's premise that "2.1.0 dies at `export_dsn`" was a red
herring — `export_dsn` is **KiCad's** pcbnew export, jar-independent; FR 2.1.0
routes our DSN fine. The right A/B is to export one DSN and feed it to both
jars (or route the same board through `autoroute()` with each backend).

### solar_charger — version-independent timeout
Routed the exported solar DSN directly, 3× FR 2.2.4 + 1× FR 2.1.0, `-mp 5`,
320 s cap (mirrors the test's `passes=5`, `timeout_s=300`). **All four TIMED
OUT at 320 s, no SES.** So 2.1.0 does not rescue solar — FR simply cannot route
the 115-part full board in budget regardless of version (the test comment
itself calls this "the freerouting tail, research-grade"). Sometimes 2.2.4
crashes (`InteractiveActionThread`) instead of timing out — i.e. unstable, not
a clean regression.

### bq25622 6-layer — 2.2.4 intermittently crashes; 2.1.0 survives but misses the floor
Built the exact 6-layer test board (strip F.Cu zones → wide-net vias → return
vias → inner links), then:

| route path | FR 2.2.4 | FR 2.1.0 |
|---|---|---|
| **direct jar on UNpadded DSN** (`-mp 25`) | ok, SES, 12 FR-unrouted → **5** post-refill, 0 err | ok, SES, 9 FR-unrouted → **5** post-refill, 0 err |
| **`autoroute()` pipeline** (5 µm clearance pad, `passes=25`) | **ok=False — died mid-route, no SES** (reproduces the gate + a serial rerun) | **ok=True, no crash → 5 unconnected, 0 err** |

Two facts kill the version-pin idea for bq6:
1. **The 2.2.4 crash is DETERMINISTIC and triggered by our 5 µm clearance pad**
   (`clearance_margin_um`, autoroute's default). Routing the same built board
   through `autoroute()` on 2.2.4 with the pad off vs on:
   - `clearance_margin_um=0` → **ok, routes, 5 unconnected, 0 errors** (no crash)
   - `clearance_margin_um=5` → **ok=False, dies mid-route, no SES** (crash)

   This is 3-for-3 crash at margin 5 (gate, serial rerun, this probe) and
   2-for-2 clean at margin 0 (direct unpadded probe, this probe). My earlier
   "direct probe routed, pipeline crashed" was exactly this margin difference,
   not nondeterminism: bumping every `(clearance N)` in the DSN up by 5 µm tips
   FR 2.2.4's shape tree over. **That is the clean upstream repro** (same board,
   one knob).
2. **2.1.0 does not crash but leaves 5 unconnected** — over the test's `≤3`
   floor. So pinning 2.1.0 would merely trade a crash for a floor miss; the
   board still fails. The historical `≤3` was achieved on neither current jar.

The clearance pad is **not** a fix to remove: at margin 0 bq6 still leaves 5
unconnected (> the `≤3` floor), and the pad exists to make `routed ⇒ DRC-clean`
hold (it fixed TPS25810's 4 sub-clearance errors — freerouting skill). Dropping
it would trade a crash for a floor miss *and* reintroduce DRC-clearance risk on
other boards. Its value here is the deterministic upstream repro — **and** the
robustness mitigation below.

### Shipped mitigation — adaptive clearance margin (`f4e243d`)
`autoroute(margin_fallback=True, default on)`: when the clearance-padded route
fails to produce an SES and the pad was non-zero, retry ONCE at margin 0 (the
FR-safe geometry) instead of hard-failing. The fallback fires **only on failure**,
so a successful padded route is **byte-identical** to before (zero golden risk on
the happy path). This keeps the DRC-clean pad as the default while turning the
FR 2.2.4 hang into a graceful degraded route. Proven on real FR: the bq6 board
that hangs at margin 5 now routes via the fallback (`ok=True`,
`margin_fallback_used=True`, `clearance_margin_um_used=0.0`). Note this does NOT
flip bq6's test green — at margin 0 it still leaves 5 > the `≤3` floor — but it
replaces a 540 s hang / "route None" with an honest routed-but-incomplete board,
and protects every other board's route from the same shape-tree trap. `result`
records `clearance_margin_um_used` + `margin_fallback_used`.

### Decision
An older FR is **not** a clean fallback (solar times out on both; bq6 misses
the floor on 2.1.0 and crashes intermittently on 2.2.4). Per the scope's
decision tree this lands on **file-upstream + document**, NOT pin-a-jar.
Cooperative routing does not help mode A (FR fails in its own stage-1 route;
measured last session).

**Decision (user, 2026-06-21): leave the two mode-A tests as honest red — do
NOT `xfail`.** Although the scope's stated action was `xfail`-with-reason, the
repo's anti-masking culture won out: `xfail` would green the gate but risk
masking a *future* failure of those two specific tests, whereas honest red keeps
any regression visible at the cost of a permanently 21/23 gate. The default
`pytest` suite skips `@freerouting` either way, so this only affects the
explicit `-m freerouting` run. No test-state change made this session.

### Upstream report material (mode A) — see `design/fr_upstream_issue_bq6_DRAFT.md`
- **bq25622 6-layer** — deterministic, and the **real signature is a HANG, not an
  NPE**. Captured FR's own `freerouting.log` (under `--user_data_path`) on the
  +5 µm DSN: FR never completes auto-router pass #1; it enters a **non-terminating
  `PolylineTrace.normalize` loop on net 4** — 86,240 / 86,353 log lines are
  `max normalization depth (16) reached … on net 4`, trace ids climbing SR-200 →
  ~#2.93 M over 300 s, preceded by 8 `ShapeSearchTree45Degree.complete_shape:
  non-IntOctagon contained shape, using bounding octagon approximation`. So the
  prior "to_trace_entries NPE" framing (older memory) is superseded by THIS
  session's evidence: it's a clearance-triggered normalization runaway. Minimal
  repro = the bq6 DSN ±5 µm clearance bump (`pad_dsn_clearances`); unbumped
  routes in ~10 s, bumped hangs. 2.1.0 routes both variants. (Earlier this
  session I loosely called it "dies mid-route, no SES" — accurate as the
  host-visible symptom through `autoroute()`'s timeout, but the FR-log root cause
  is the normalization hang.)
- **solar_charger** — 115-part full board; 2.2.4 either times out (>320 s) or
  throws `InteractiveActionThread.run(InteractiveActionThread.java:274)`; 2.1.0
  times out. Reduce before filing (DSN bisection, `scratch/stall_diag_20260609`
  method) — the full board is too large for a clean upstream repro.

## P3 — generalize the mode-B wide-net-escape fix (SHIPPED, `4a51e14`)

`wide_net_escapes` (mode-B, `f1710ce`) was opt-in and exercised by only the two
tps fixtures. Validating it across the corpus surfaced a **generalization
crash**: `generate_wide_net_escapes` emitted an F.Cu escape for *every* recipe
`wide_net`, including the inner-link / current-derived power rails of bq25622
and adp5052 — which carry `width_mm=None` (they route DOWN to inner copper via
`generate_inner_links` / `generate_wide_net_vias`, not out across F.Cu). Two
defects:

1. `float(None)` **crashed the stamp** — `build_project(wide_net_escapes=True)`
   raised `TypeError` on bq25622 and adp5052 (never hit because the two tps
   fixtures all carry explicit widths).
2. An F.Cu dogleg for an inner-layer rail lays unwanted top-side copper.

**Fix:** skip wide nets with `width_mm is None`. The escape now fires only for
top-side power rails with an explicit width (tps25810 IN1/OUT, tps61235 SW/VOUT
— **unchanged**, both still generate) and is a **clean no-op** (0 stamped) on
the inner-link corpus boards. Per-board resolution measured:

| recipe | wide_nets | escapes (before → after) |
|---|---|---|
| tps25810 | IN1, OUT (F.Cu, width 0.6) | 2 → **2** |
| tps61235 | SW 0.4 (inner_layer), VOUT 0.6 | 2 → **2** |
| adp5052 | 6× PVINx/SWx (inner_link, width None) | 6 (crash) → **0** |
| bq25622 | 5× VBUS/PMID/SW/BAT/SYS (inner_link, width None) | 5 (crash) → **0** |

Regression test `test_wide_net_escapes_noop_on_inner_link_rails` on adp5052 (an
inner-link board that builds without a vendored symbol) locks in the
no-op + no-crash. Non-FR regression green (wide_traces + route_grader +
tps25810_genuine + layout_recipe_compiler + solar_charger_regression = 39
passed; adp5052 = 4 passed).

### Default-on decision
With the crash fixed, `wide_net_escapes` is now corpus-safe (clean no-op where
it shouldn't fire). But **defaulting it on is not yet justified**: it only fires
on F.Cu-rail recipes (tps25810/tps61235), and on those the bare build's escape
is the proven mode-B win. Flipping the default would need the freerouting gate
re-run + any golden regen for those two, for a benefit limited to the F.Cu-rail
subset. Kept opt-in. The VPULL seam with the `pcb-route-feedback` thread is
unchanged: their loop hands fine-pitch IC-pad escapes to a fanout/router job;
`wide_net_escapes` covers recipe-`wide_nets` F.Cu rails only — the two do not
overlap.

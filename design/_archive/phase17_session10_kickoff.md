# Phase 17 session 10 kickoff — strategic ground-truth copper (E2 via field → E4 multi-via)

**Status: kickoff.** Branch `phase17-session8-placement`, pushed to
`origin` (HEAD `fa2471a`, 2026-06-08). Read this, then
`design/strategic_layout_ground_truth_plan_2026-06-08.md` (the plan) +
`design/strategic_layout_ground_truth_KICKOFF_2026-06-08.md` (the rubric/runner
handoff, with my review-fix banner) + `design/bq25622_wireup_and_golden_layout.md`
(what shipped on the board).

---

## 0. The mission (one line)

Move the **strategic copper** (PGND planes, the **under-IC via field**, the
hot-loop wiring, the SW inner drop) from the *reactive* router's job to
*proactive* **ground truth** the router only fills the remainder around. We have
the placement, the wire-up, and a **ground-truth grader that already red-flags the
gaps** — now generate the copper to turn the red tests green.

## 1. Where session 9 left it (all shipped + pushed)

- **Grader depth:** T2b enclosed loop-AREA, Tier B package-intrinsic proximity
  FLOOR, T2c cap-ordering (by capacitance) + `inductor_to_output_mm`. (`grader.py`)
- **BQ25622 WIRES UP fully** — 0 unconnected / 0 DRC errors on **4 layers**
  (return vias + Freerouting jdk25 + refill). The "needs 6 layers / routing wall"
  was a *measurement artifact* — see §4.
- **Datasheet fidelity:** `bq25622_golden` recipe = inductor-with-SYS (§11 pt5,
  9.17→2.50 mm) + **E1 faithful 4-layer pour stack** (PGND on **In1.Cu**+B.Cu, SW
  on In2.Cu, no SYS flood) + **BTST cap on the back** (§11 pt6, opt-in
  `BoardPlacerConfig.backside_opposite`). Capstone test
  `test_fidelity_board_wires_up` (4-layer) is green.
- **Ground-truth grading arc** (another agent + my 3 review fixes): per-part
  rubrics calibrated against TI EVM layouts; a runner promoted to
  `kicad_mcp/authoring/recipes/ground_truth_runner.py` + `test_ground_truth_runner.py`.
  The rubric is now datasheet-correct (In1+B). **Two gates are RED on purpose:**
  `under_ic_via_field` (0 vias under the IC) and `per_cap_return_vias` (1 via/cap,
  wants ≥2). **Those are E2 and E4.**

## 2. ⭐ The next experiments — test-driven, in order

> **✅ E2 + E4 DONE (2026-06-08)** — see `design/phase17_session10_e2_e4_findings_2026-06-08.md`.
> Both RED gates are GREEN; the full strategic-copper board routes 0 unconnected /
> 0 error (`test_ground_truth_strategic_copper_wires_up`). Headline finding: the
> switcher keep-out was voiding the GND return plane under the IC (so the field
> dangled) — fixed by `copperpour allowed` on the keep-out zone. E2 count is
> honestly package-limited to 3 (gate is the DC return-R drop, 3.0×); E4 gives ≥2
> return vias/cap. Pre-existing inline-`wide_net_vias` SW-via short (3 DRC errors)
> + 2 solar_charger label tests remain (both pre-existing) — see findings §3.
> **Next: E3 → E5 (fold the inline wide-net-via DRC filter in here) → E6 → E8.**

### E2 — under-IC PGND via field (`generate_thermal_via_field`) — START HERE
The datasheet's primary return + thermal path; the runner already FAILs it.
- Build: a new `generate_thermal_via_field(bound, circuit, pcb, *, cli=…)` in
  `recipes/hot_loop.py` (sibling to `generate_return_vias`): drop a via grid under
  the IC's GND/thermal pad → the inner PGND plane(s), DRC-filtered
  (`_drc_filter_return_vias` is the oracle). On the WQFN-HR-18 there is **no big
  exposed pad** (largest GND pad 0.20 mm²) — put the field under the IC
  **courtyard near the GND pin(s)**, on a pitch the package allows; report the
  count honestly (EVM shows ~12–20; the gate is DC return R, count is diagnostic).
- Wire it into the build (a `thermal_via_field=True` flag, like `return_vias=`).
- Turn `test_ground_truth_runner.py::test_via_stitch_…` green for `under_ic_via_field`.
- Grade: DC return resistance pad→plane via `analysis.pdn` (lower = better).

### E4 — multi-via cap returns
- Schema: `Companion.gnd_stitch_vias: int = 1`; `generate_return_vias` stamps that
  many (small array at the ground pad), DRC-filtered. EVM shows 4–20/power-cap.
- Flip `per_cap_return_vias` (gate ≥2) green; measure mounting-loop L drop
  (`mounting_loop_inductance(n_return_vias=…)`).

### Then (plan §5): E3 hot-loop as `(type fix)` ground truth (the D4 force path,
`generate_hot_loop_wiring` + `augment_dsn_file`, already built — just wire it into
the default flow) → E5 SW small-island + wide inner drop → E6 ground-truth
completeness grader/gate → E8 generalise to TPS25810/TPS61235.

## 3. Key files / entry points

- Recipes: `kicad_mcp/authoring/recipes/library/{bq25622,bq25622_golden,tps25810,tps61235,tps61235_split}.json`
- Via/wiring generators: `recipes/hot_loop.py` (`generate_return_vias`,
  `generate_wide_net_vias`, `generate_hot_loop_wiring`); inject fixed copper:
  `autorouter/dsn.augment_dsn_file` (`(type fix)`); stamp: `autorouter/fixed_wiring.py`.
- Grader: `recipes/grader.py`; route grader: `recipes/route_grader.py`.
- Ground-truth runner: `recipes/ground_truth_runner.py` (`grade_board`) +
  rubrics in `design/ground_truth_rubrics_2026-06-08/*.json` (machine-readable
  `pour_layers`; EVM thresholds, some `evm_pending_gerber`).
- Backside emit: `pcb_writer.py` (`_emit_pad`/`_emit_footprint` back layers);
  placer flag: `pcb/board_placer.py` `BoardPlacerConfig.backside_opposite`.

## 4. ⛔ Measurement discipline (this cost me two wrong conclusions — don't repeat)

- **Connectivity / unrouted-count ⇒ `kicad-cli pcb drc` (`unconnected_items`).**
  NEVER pcbnew `GetConnectivity().GetUnconnectedCount()` — it does **not** credit
  pads tied through a *filled plane*, so it over-counts a planed GND net by ~18 and
  invents a "routing wall" that isn't there.
- **Counting board objects (segments/vias):** pcbnew `GetTracks()`, or regex
  `\(segment\b` — **not** `\(segment ` (KiCad 10 writes `(segment\n`).
- Refill zones (`cli.refill_zones`) before any connectivity/DRC read.
- Anti-Goodhart: grade the **electrical** ground truth (loop area, via-field return
  R, Z_t, continuity) — never pixel similarity to the datasheet figure.

## 5. Environment & commands

- Worktree `~/SilkRoute-e3` (pkg nests `kicad_mcp/kicad_mcp/`, tests
  `kicad_mcp/tests/`). Venv `~/SilkRoute/kicad_mcp/.venv`; run with
  `PYTHONPATH=~/SilkRoute-e3/kicad_mcp`.
- Build/refill/pcbnew: `KICAD_BUNDLED_PYTHON=$HOME/.local/opt/AppDir/bin/python3.11`.
- Live route (freerouting-marked tests, ~30 s each):
  `FREEROUTING_JAVA=$HOME/.local/opt/jdk25/bin/java`, run `-m freerouting`.
- Ground-truth runner standalone: `cd design/ground_truth_rubrics_2026-06-08 &&
  python3 grade_against_ground_truth.py bq25622.json bq_board/recipe/bq.kicad_pcb`.
- The TI EVM PDFs are gitignored (local-only, under `evm_user_guides/`); the
  durable record is `evm_measured_findings_2026-06-08.md`.

## 6. Open residuals (not blocking E2/E4)

- **Under-IC *backside*** (BTST cap directly under the IC, not beside it) needs
  **layer-aware legalization** — the 2-D legalizer keeps it clear of the IC's front
  courtyard. Deferred.
- 2 `isolated_copper` warnings on the wired board (floating GND-pour fragments) —
  cosmetic cleanup.
- Pre-existing flaky `test_audit_placement_optimization[branching_signal]`
  (schematic optimizer; unrelated to the PCB/grader arc).
- Other rubrics (`tps25810.json`, `tps61235p.json`) not re-checked for the same
  layer-mapping class of bug fixed in `bq25622.json` — verify before E8.

## 7. Acceptance for the session

A board is "datasheet-routed" (not just connected) when, on the *emitted/routed*
file: `kicad-cli` 0-unconnected/0-error; the under-IC via field + multi-via cap
returns present (E2/E4 gates green) with the electrical metric (DC return R /
mounting L) beating baseline; layer count = **4**. Turn the runner's red gates
green, one at a time, each with a generator + a passing test.

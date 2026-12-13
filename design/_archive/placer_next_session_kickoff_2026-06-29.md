# Next-session kickoff — after the input-cap clustering + cooperative-route thread

> **2026-06-28 UPDATE — see `design/cooperative_main_pipeline_2026-06-28.md`.**
> (1) The **VIN via-escape (START HERE below) is a DEAD END** — VIN is already a
> poured plane (In2.Cu), so the gate-escape analogue doesn't transfer; reclassified
> VIN but count 4→4, reverted. (2) **SMB_ALERT + part of VIN = one root cause: R8**
> (the SMB_ALERT↔VIN pull-up stranded in the overcrowded W-edge resistor column) —
> the genuine `needs_placement` residual, now the top placement item. (3) **SHIPPED
> the "Then" payoff: cooperative router wired into the MAIN `autoroute` path**
> (`orchestrator.autoroute(cooperative=…)` + MCP tool default-on) — tps546c23 16→3
> through the main pipeline. NEXT = R8/SMB_ALERT placement, or VIN plane
> fragmentation (In2 split by the all-layer keep-out).

**Branch:** pcb-pipeline-dev (PUSHED, HEAD `6e4bbbd3`). **Read first:** this doc +
`design/tps546c23_input_cap_clustering_2026-06-27.md` (the active part + the
metric-vs-routability finding) + the `placer_fine_arrangement_20260626` memory tail.

## What shipped last session (git-verified, all PUSHED)

| commit | what | result |
|---|---|---|
| `d985ad65` | VIN input-cap re-snap — `_place_input_cap_cluster` re-seats hot-loop input caps as a side-hint-aware row at the settled IC VIN pin | tps546c23 placement **0.684→0.728**, max38641 0.957→0.971 |
| `d4aa3e2f` | cooperative FR+KRT finish wired into the no-gold wiring gallery (`_route_best` best-of) | tps546c23 route **12→4**, tps59124 11→2 |
| `6e4bbbd3` | gate the input re-snap to **single-rail** converters (one inductor) | removes the adp5052 quad-buck routability regression |

**Full-gallery regression check (10 parts, BEFORE HEAD~2 vs AFTER) — no regressions,
all hold/improve:** tps546c23 12→**4**, tps59124 11→**2**, tps65263 15→**8**,
adp5052 8→**7**, max38641 0, lt7826 0, non-bucks (tlv70033/lt3045/stm32l451/tps22917)
identical. (adp5052/tps65263 improve *past* baseline because the cooperative wiring
helps their un-re-snapped placements.)

**The standing-lesson moment of the session:** the input re-snap is a proximity-SCORE
lever that *fights* FR routability. On the single-rail target (tps546c23) the
cooperative router fully recovers it (12→4); on the quad-buck adp5052 it does NOT
(re-snap +7 FR at every seed; cooperative only to +2 net) → gated to single-rail.
Validating took the **full before/after gallery + a per-seed deconfound**
(`scratch/deconfound_adp5052.py`) to separate geometry from best-of-N seed noise.

## ▶ START HERE — tps546c23 VIN + SMB_ALERT input escape (the genuine residual)

With the cooperative router routing tps546c23 to **4 unrouted**, KRT classifies the
remaining nets: **VIN + SMB_ALERT are `needs_placement`** (the router genuinely can't
close them; GND/VOUT/BOOT are "routable" tail). This is the real placement residual,
the analogue of the tps59124 gate-escape (`1e23085`):

- **VIN** = the input-cap node itself. The tight cluster has no F.Cu escape past the
  dense 40-pin PVIN/PGND ring. The likely lever is a **via-in-pad / inner-layer input
  escape** — stamp a DRC-filtered via at the input-cap VIN pads (and/or the IC PVIN
  pins) so FR/KRT dives VIN onto a free inner layer instead of fighting the F.Cu ring.
  Mirror `recipes.hot_loop.generate_gate_escape_vias` + the
  `authoring/__init__._stamp_recipe_*` plumbing; auto-enable on the recognized
  single-rail integrated buck so golds stay byte-identical.
- **SMB_ALERT** = an open-drain PMBus line with a pull-up; it's `needs_placement` in
  BOTH the loose and tight placements (it was in the residual before the re-snap too),
  so it's a *separate, pre-existing* placement miss — the PMBus pull-up bank lands far
  from its pin. Check the SW-corner pull-up cluster placement.
- **Validate the way this session taught:** full build → cooperative route → count;
  and watch the via size (the gate-escape lesson: 0.3 mm not 0.25 — only the full
  route exposes a half-connected dangling via). Don't trust an isolated PoC.

## Then — wire the cooperative router into the MAIN route/fab pipeline

The cooperative FR+KRT flow is currently only auto-selected in the **gallery**
(`render_nogold_wiring`). The MCP `autoroute` tool and `export_fab_package` still run
FR-alone. Now that cooperative is proven a strict best-of win (tps59124 11→2,
tps546c23 12→4, never worse — KRT only adds locked copper), promote it: make the
buck/plane-backed route path in the authoring/export pipeline try the cooperative
finish (degrade to FR-only when the KRT submodule isn't built). This is the payoff —
real fab bundles route to the cooperative residual, not FR's. (`cooperative_route` is
already an MCP tool in `server.py`; the gap is the *default* route path.)

## Deferred / research-grade

- **Multi-rail input-cap clustering (adp5052/tps65263).** Currently gated OFF
  (single-rail only). A real gap, but the blind per-rail tighten regresses routability
  (adp5052 +7 FR) — it must be **coupled with inter-rail routing room** (cluster each
  rail's input caps AND keep an escape channel between rails), not a pure proximity
  tighten. Bigger; needs the routability-in-the-loop treatment.
- **tps59124 routability** — was the deferred "residual 11" item; the cooperative
  wiring now routes it to **2** in the gallery. Re-scope: is the lever-B gate escape
  (`1e23085`) still needed, or does cooperative subsume it? Check what the residual 2
  are before doing more placement work here.
- **tps546c23 NW 10k resistor column** — the FB/divider 10k resistors column far NW.
  Only pursue if it improves proximity/compactness (side is N/A here — don't chase the
  side metric, redirect #1).
- **lmr33630 frozen-cascade** — `node_cluster` refine can't fire (movable==[] under
  `tight_decaps`); fix is at the cascade / gold-replay layer. Lower priority.

## Standing lessons (reinforced hard this session)

1. **A placement lever that lifts the SCORER can REGRESS routability** — the input
   re-snap did exactly this (adp5052 +7 FR while score +0.08). The proximity gain on
   multi-rail was a misaligned proxy. ALWAYS measure routability on the real route
   stack, and prefer the cooperative router as the honest yardstick.
2. **Separate geometry from seed-selection.** A best-of-N gallery picks the
   score-best seed; a lever that shifts which seed wins can look like a routability
   change that's really seed noise. A **per-seed before/after deconfound** is the only
   way to know (it proved adp5052 was real geometry, +7 at every seed).
3. **Gate per board-class.** Single-rail vs multi-rail was the clean envelope here, as
   `not bridges` was for the output-cap re-snap. Find the structural gate, don't
   blanket-apply.

## Harnesses (gitignored, `kicad_mcp/scratch/`)
- `diag_vin_caps.py` — input-cap distance to VIN pin at each placement stage.
- `diag_tps546c23.py <part>` — intent breakdown by score-drag.
- `diag_multirail.py <part>` — build + real-FR route + KRT classify.
- `eval_krt_incap.py <part>` — build + cooperative FR+KRT route + `needs_placement` classify.
- `deconfound_adp5052.py` / `deconfound_run.sh` — per-seed (score, FR-unrouted) with
  vs without a lever (the geometry-vs-seed-noise test).
- `gallery_regression_check.sh` — full gallery BEFORE (HEAD~N) vs AFTER, per-part diff.
- Gate: `pytest tests/test_corpus_pipeline.py tests/test_placement_suite.py
  tests/test_layout_considerations.py tests/test_output_cap_anchor.py
  tests/test_input_cap_cluster.py tests/test_gate_escape.py`.

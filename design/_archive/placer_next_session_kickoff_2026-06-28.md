# Next-session kickoff — multi-rail placement, after the output-cap thread

**Branch:** pcb-pipeline-dev (PUSHED, HEAD `6a88bea`). **Read first:** this doc +
`design/tps546c23_placement_scoping_2026-06-27.md` (the active part) +
`design/powerstage_routability_scoping_2026-06-27.md` (the tps59124 routability side).

## What shipped last session (git-verified, all PUSHED)

| commit | what | result |
|---|---|---|
| `1e23085` | gate-net inner escape (redirect #2 lever B) — via-in-pad both terminals of each half-bridge gate/PGND net, FR dives them to a free layer | tps59124 routability **13→11** (real FR) |
| `8f925f1` | output caps graded to the **inductor** (min of {IC pin, inductor}) not the IC sense pin | tps546c23 intent **0.653→0.669** |
| `a2cfc3d` | output-cap **re-snap** to the settled inductor after refine (un-strand) | tps546c23 **0.669→0.684** |

(`6a88bea` "Bump KRT submodule" is a parallel KRT co-dev commit, not part of this thread.)
All gold-safe (golds byte-identical), tested, eyeball-confirmed.

## ▶ START HERE — tps546c23 VIN input-cap clustering (the new dominant offender)

With the output caps fixed, tps546c23's residual proximity/compactness drag is the
**VIN input caps**: C1 **8.2 mm**, C2 **6.7 mm** from the VIN pin (pin 21), target
**2.5 mm** (`scratch/diag_tps546c23.py`). C8 (AVIN, pin 29) 5.6 mm also loose. They
should hug the VIN pin — the input-side analogue of the output-cap strand just fixed.

- **The hot-loop term is already satisfied (margin 0.97)** — this is *placement
  proximity*, not a commutation-loop problem. The input caps are simply columned/
  drifted off the VIN pin by the cascade + the 40-pin edge-ring crowding.
- **Likely the same mechanism as the output caps** (placed near the pin, then drifted
  by legalize/refine, OR never seated tight because the VIN-pin edge is crowded by the
  other N-edge companions). FIRST diagnose which: instrument the input-cap position at
  bind → cascade → post-legalize → post-refine (mirror `scratch/diag_pass.py`). If it's
  drift, a VIN-cap re-snap analogous to `_place_output_cap_row` (cluster the input caps
  at the VIN pin, post-settle) is the fix. If it's crowding (no room at the pin), it's a
  packer/edge-allocation problem — harder.
- **Gate it** like the output-cap work: only the cluster/no-gold path, so golds stay
  byte-identical. Validate against `test_corpus_pipeline` stage3 (m3 + DRC), not the
  intent score alone (standing lesson).
- Expected ceiling: C1/C2 8→~2.5 mm would lift proximity/compactness materially
  (they're 2 of the ~4 remaining offenders) — plausibly 0.684 → ~0.71+.

## Then — tps546c23 NW 10k resistor column

The FB/divider 10k resistors column far NW of the IC (eyeball
`renders/pcb/2026-06-27/tps546c23-resnap/`). tps546c23 has NO external half-bridge, so
the FB/TRIP cohesion lever (`_place_fb_trip_dividers`, gated on `bridges`) doesn't fire.
A divider-cohesion pass for the integrated case may help — but check it's not just a
side-metric chase (side is **N/A** here, footprint mismatch), i.e. only pursue if it
improves proximity/compactness, not a phantom metric.

## Deferred / research-grade (unchanged from last session)

- **tps59124 routability residual 11** (`design/powerstage_routability_scoping_2026-06-27.md`):
  wide LL1/GND/VIN_PWR = pour/via (dogbone class, not placement); EN1/EN2 = KRT
  congestion; rail-1 gates still cross. Needs a **keepout-opened gate channel** OR
  **coordinated multi-part route_feedback** (it stalls after 2 single-part moves). Both
  bigger; FR-validated loops are ~4 min each.
- **lmr33630 frozen-cascade** (item #1 of the 06-27 kickoff): the validated `node_cluster`
  refine can't fire (movable==[] under `tight_decaps`); the fix is at the cascade/
  gold-replay layer (`_place_output_cap_row` cascade or selective un-freeze) and must
  not regress bq/tps61235. Lower priority.
- **Floorplan rep (lever C)** stays deferred until a real-footprint multi-rail part
  needs reliable `side`.

## Standing lessons (bit us this session, keep them)

1. **Validate on the real artifact, not the isolated PoC / scorer alone.** The gate-net
   via-in-pad read 11 in an isolated stamp but **regressed to 14** on the full
   build→route (a dangling half-route); only via 0.3 mm (not 0.25) + the full route
   surfaced it. Output-cap "freeze the inductor" looked right but was net-negative on
   best-of-6. Always: full build → route/score → m3/DRC.
2. **A scorer-only change is suspect unless it's a genuine *metric correctness* fix.**
   The output-cap re-anchor (grade to the inductor) was OK because the anchor was
   literally wrong + it's monotonic (min ⇒ no part regresses); it does NOT improve the
   board (the re-snap does).
3. **Couple placement and scoring, and gate per board-class.** Every multi-rail lever is
   gated (`cluster_output_caps`, `not bridges`, recognized half-bridge) so the gold
   corpus stays byte-identical — the `not bridges` guard on the re-snap was load-bearing
   (without it tps59124 0.839→0.693).

## Harnesses (gitignored, `kicad_mcp/scratch/`)
- `diag_tps546c23.py <part>` — intent breakdown sorted by score-drag (the canonical view).
- `diag_seeds.py` — per-seed scores (catch best-of-N noise vs real change).
- `diag_pass.py` / `diag_tps_caps.py` / `diag_anchor.py` — placement + grader-anchor instruments.
- `diag_multirail.py <part>` — build + real-FR route + KRT classify (the routability side).
- Gate: `pytest tests/test_corpus_pipeline.py tests/test_placement_suite.py
  tests/test_layout_considerations.py tests/test_output_cap_anchor.py tests/test_gate_escape.py`.

# A1 — recover the skipped dogbones (kit 184 → ~200+)

## Goal
Raise kit single-ended completion past **184/207** by getting more of the **45
skipped** fine-pitch dogbones placed cleanly — without per-region design rules
(stay at the global 0.2 mm bar) and without any DRC/connectivity regression.

## Why (grounded)
19 of the 23 nets still failing after `qfp_dogbone_fanout.py` are nets whose
dogbone was **skipped for via-collision** (`plan_dogbones` → `_Obstacles.via_ok`
returns False, single attempt, then skip). Each recovered dogbone is a candidate
recovered net. Inner layers are wide open at U102/U301, so the bottleneck is
*via placement geometry at 0.5 mm pitch*, not routing room.

## Setup / baseline
Shared setup (see README). Baseline numbers to beat:
```bash
.venv/bin/python tests/test_kit_route.py            # full pipeline (~30s)
# baseline: 184/207 single-ended, 45 dogbones skipped, DRC-clean, orphans<=2
.venv/bin/python tests/test_kit_route.py --no-dogbone   # control: 121/207
```
Fast inner loop (route only, ~11s) — count skips + routed:
```bash
.venv/bin/python qfp_dogbone_fanout.py kicad_files/kit-dev-coldfire-xilinx_5213.kicad_pcb \
   /tmp/kd.kicad_pcb --exclude-nets GND +3.3V GNDA /VDDPLL /VCCA -v 2>&1 | grep -E "placed|skipped"
# then route /tmp/kd.kicad_pcb with the test's route.py command; grep "Single-ended:"
```

## Iteration plan (try in order; keep what raises routed_single with no regression)
1. **Alternate target inner layer by along-edge parity** (In1.Cu / In2.Cu). Today
   all dogbones go to In1.Cu and collisions are dodged by staggering *radial
   depth*. If even pads → In1.Cu and odd pads → In2.Cu, adjacent vias may sit at
   the SAME shallow depth without colliding (they only share a hole, which is
   net-agnostic hole-to-hole — still must clear, but copper no longer overlaps).
   This is the highest-leverage change: shorter stubs, fewer skips, load split
   across In1/In2. Hook: `plan_dogbones` (per-pad `inner_layer` by parity) +
   `emit` (per-dogbone layer).
2. **Retry-before-skip.** `plan_dogbones` currently makes ONE placement attempt
   per pad. On `via_ok` failure, try: a deeper offset (+1 more stagger row), a
   shallower offset, then a small angular nudge of the escape direction (±15°),
   accepting the first clean spot. Only skip if all retries collide.
3. **3-row stagger** for the densest edges (parity → trit by index%3) if 2 rows
   still collide after (1)+(2).
4. **Smaller escape via only where needed** (0.35/0.2) as a *local* fallback for
   a pad that won't fit at 0.4 — note the thinner annular ring in the log; do
   NOT make 0.35 the global default (fab-marginal 0.075 mm ring).

## DONE when
- `tests/test_kit_route.py` reports single-ended **> 184/207** (target ≥ ~195),
  AND final `check_drc` = 0 violations, AND `check_connected` no worse, AND
  `check_orphan_stubs` ≤ baseline, AND `--no-dogbone` still == 121 (control),
  AND `pytest tests/ -q` green (add a `test_dogbone_fanout.py` case for the
  alternating-layer placement).

## STOP / escalate when
- Two consecutive iterations add zero net routed_single gain → declare the
  remaining skips geometry-bound at 0.2 mm and hand off to `03_escape_scoped_rules.md`
  (#5). Record the final number honestly; do not chase < +1 nets.
- Any change regresses DRC/connectivity on another corpus board → revert it.

## Starting points
- `qfp_dogbone_fanout.py`: `plan_dogbones` (parity/stagger), `_Obstacles.via_ok`
  (collision gate), `emit` (via/stub blocks), `_pad_edge` (escape dir).
- `tests/test_kit_route.py` (Step 0 wiring), `tests/test_dogbone_fanout.py`.

## Anti-goals / dead-ends (do not redo)
- Do NOT relax the global DRC clearance below 0.2 here — that's #5 (needs
  per-region rules or the board fails real DRC).
- Do NOT escape power/plane nets (GND/+3.3V/GNDA/VDDPLL/VCCA) — they tap planes.
- Surface-only fan-out at 0.5 mm pitch is impossible (~0.2 mm gap) — proven; the
  via-to-inner escape is the mechanism.

## RESULT — 2026-06-15 (ralph loop): **NO-GO at 0.2 mm. Honest floor = 184/207.**

Reverted; KRT tree clean at `597d424`. The rect-model + retry work is preserved as
`loops/A1_rect_model_and_retry.patch` (see "salvage" below). On-box baseline
confirmed (full pipeline, slow box): **184/207 single-ended, DRC-clean, 2 orphans,
142 dogbones / 46 skipped.**

**Why NO-GO — the premise was refuted by direct measurement:**
1. **Skip cause is foreign POWER copper, not via-crowding.** All 46 skips are
   foreign-copper collisions vs `net91=GND` / `net104=+3.3V` — the chips' own long
   power pads + nearby decap pads in the escape annulus. (⇒ **lever 1, alternate
   inner layer by parity, is irrelevant**: it changes the via's *inner* layer, not
   its F.Cu footprint, so it can't clear an F.Cu power-copper collision.)
2. **The skips are STUB-geometry-bound, not via-spot-bound.** Of 46 skips, all 46
   have a clean via *spot* (deeper row / angular nudge), but only **2** have a clean
   straight *stub* — for 44, power copper sits directly on the radial escape path.
   This is **not clearance-bound**: a probe at **clearance 0.15 + via 0.3/stub 0.1**
   still placed only **146** (vs 144). ⇒ **#5's 0.15 mm lever will NOT recover these
   either** — the handoff in the original STOP text is wrong for this board.
3. **Adding dogbones is net-negative via router displacement.** Retry-before-skip
   (with a stub-clearance gate so angled stubs can't clip a neighbour) placed
   **144** (+2). Full route: **184/207 — ZERO gain** (the 23-net failing *set*
   merely shuffled by 3: gained /DTIN0,/DTIN2,/XIL_D20, lost /XIL_D36,/URTS2,/DTIN3)
   **and regressed DRC 0→6** (VIA-SEGMENT: a routing via displaced into the +3.3V
   plane) **and orphans 2→5**. More vias ⇒ more displacement, not more routed nets.
4. **Bent (L-shaped) stubs** were probed: recover ~+9–16 dogbones (→~153) but leave
   **35 hard-skipped**, and would only amplify the displacement in (3). Not pursued.

**Correct handoff (supersedes "hand off to #5"):** the residual failing nets
(`/QSPI_CS3 /DDAT3 /DDAT2 /PST0 /DTIN1 /PWM3 /AN0 /QSPI_DIN …`) are bound by
(a) power copper on the straight escape path and (b) **inner-layer routing +
post-route plane displacement** — i.e. **item C / Tier-3 doc-05A** territory
(global congestion / per-pin layer assignment / displacement-aware plane routing),
**not #5's clearance scope**. A placement-only lever at 0.2 mm cannot move 184.

**Salvageable (handoff to item V):** the **rect obstacle model** (`_Obstacles` →
`point_to_rect_distance`, mirroring `check_drc`) is a genuine latent correctness fix
— the old `max(sx,sy)/2` circle over-rejects laterally-adjacent vias near long
pads, inconsistent with the real DRC. It gives no kit routed gain (so it's out of
A1's scope), but V's "help-or-noop, no corruption" bar may accept it on other
fine-pitch boards. Patch + the retry/stub-clearance machinery are in
`loops/A1_rect_model_and_retry.patch`.

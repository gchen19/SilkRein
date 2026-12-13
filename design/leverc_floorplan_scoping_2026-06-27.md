# Lever C (floorplan rep) — scoping → REDIRECTED

**Date:** 2026-06-27 · **Branch:** pcb-pipeline-dev · Scopes the "highest-ceiling"
item from `design/multirail_placement_frontier_2026-06-27.md` /
`design/placer_next_session_kickoff_2026-06-27.md`: a sequence-pair / B\*-tree
floorplan representation to lift the residual multi-rail `side` misses past the
adjacent-octant (0.5) ceiling.

## TL;DR — do NOT build the floorplan rep for this

The premise was: "the recipe pins sit on the package's W/E edges but the datasheet
hints want N/NE/NW/S corners, so the edge-ring packer can only reach an adjacent
octant; a floorplan rep makes 'which IC edge' a native move." **The diagnosis below
shows that's the wrong fix.** The residual `side` misses on the no-gold multi-rail
parts are a **side-hint ↔ synthetic-footprint-pinout DATA mismatch**, not a placement-
arrangement limitation. A floorplan rep that satisfied the hints would drag companions
**≥2 octants away from their pins** — worse proximity, worse routing — to chase hints
that don't correspond to where the pins physically are. It would optimize a metric that
is (a) misaligned with the footprint and (b) uncorrelated with real routability.

## The evidence

### 1. For GOLD recipes the side hints match the pin octants; for the no-gold
multi-rail parts they do NOT (`scratch/diag_leverc.py`):

| part | gold? | hint==pin exact | adjacent | **far (≥2 oct)** |
|---|---|---|---|---|
| bq25622 | gold | 7/10 | 2/10 | 1/10 |
| tps25810 | gold | 2/7 | 5/7 | 0/7 |
| tps61235 | gold | 0/10 | 9/10 | 1/10 |
| **tps59124** | no-gold | 0/11 | 2/11 | **9/11** |
| **tps546c23** | no-gold | 0/21 | 6/21 | **15/21** |

A gold recipe was tuned against a real hand layout, so a companion placed at its pin
naturally lands on/near its hinted side (proximity and side AGREE — that's why golds
score high on both). On the no-gold parts, the hint is ≥2 octants from the pin for
most companions — a companion at its pin **cannot** be on the hinted side.

### 2. The mismatch is INCONSISTENT, so it isn't an IC-orientation problem either.
On tps59124 (IC rot 0): SW pins want +90° (pin N→hint W), TRIP pins want −90° (pin
E→hint S), VFB pins want −45/−135° (pin W→hint NW/NE). No single IC rotation/mirror
aligns them — ruling out the cheap "orientation search" lever too. The hints read like
they were transcribed from a datasheet LAYOUT FIGURE whose IC orientation / pin
geometry does not correspond to the synthetic catalog footprint's generic CCW pinout
(pins 1-6 W, 7-12 S, 13-18 E, 19-24 N — standard, but not the real part's map).

### 3. The side misses are NOT the routability problem (KRT 0.16.2 oracle).
`score_placement_routability` on the current (proximity-satisfying) placements:
- tps59124: placement-bound = **VBST2, DRVH1, DRVH2, PGND1, VIN_PWR, TRIP1** — the
  dense external-FET gate/boot/PGND commutation cluster. NOT the FB/TRIP companion
  sides.
- tps546c23: placement-bound = **SMB_ALERT** (one pullup). NOT the side misses.

The FB/TRIP `side` misses never surface as routability problems. Optimising them
(lever C) wouldn't touch the real placement-bound nets and could worsen them by
pulling companions off their pins into the routing channels.

## What this means

The `side` term in `score_datasheet_intent` is a faithful design-intent check **when
the footprint reproduces the datasheet pinout** (the gold corpus). On the no-gold
synthetic-footprint parts the hints are unreliable, so the residual `side` misses are
**measuring against a phantom** — not a placement defect. Chasing them is a Goodhart
trap (the standing lesson: validate against legality/DRC/routability, not the scorer).

## Recommended redirect (in priority order)

1. **Make the side term robust to hint↔pin misalignment.** Detect it (hint ≥2 octants
   from the companion's own pin octant, which is `geom`-derivable) and, for those
   companions, either grade `side` against the PIN octant or drop them from the side
   term — so the rubric stops rewarding physically-worse placements on synthetic
   footprints. Small, principled, gold-safe (golds are 7/10..9/10 at/adjacent, so the
   detector almost never fires there). This "fixes" the residual side misses correctly
   — by recognising they aren't real.
2. **Attack the REAL frontier the oracle named: power-stage cluster routability.** The
   placement-bound nets (VBST/DRVH/PGND/VIN_PWR on tps59124) are the external-FET
   commutation cluster — exactly what the `route_feedback` loop + the newly-pinned KRT
   0.16.2 (exact-capsule blame) target. This is where placement work actually buys
   routability.
3. **(If side fidelity on synthetic parts is genuinely wanted)** the correct fix is
   FOOTPRINT PINOUT FIDELITY — emit these parts on land patterns whose pin→pad map
   matches the real datasheet pinout, so a companion at its pin lands on the figure's
   side. That's a data/footprint task, not a placer-algorithm one. A floorplan rep is
   neither necessary nor sufficient.

## Status — redirect #1 SHIPPED; floorplan rep DEFERRED

**Floorplan rep (sequence-pair / B\*-tree) DEFERRED** — not the right lever for the
observed misses (diagnosis harness `scratch/diag_leverc.py`).

**Redirect #1 (side-term robustness) SHIPPED.** `score_datasheet_intent` now measures,
per part, how far each side_hint sits from its companion's own anchor-pin octant. When
a MAJORITY of a part's hints are ≥2 octants off (the footprint doesn't reproduce the
datasheet pinout — a synthetic catalog stand-in), the side term is marked
**NOT-APPLICABLE** (excluded from the score, like the copper tier on a placement-only
board) and the score leans on the physically-reliable loop / proximity / compactness /
isolation terms. Gold-safe by construction (golds are <50% misaligned — the guard never
engages): **all golds byte-identical** (147 placer/corpus tests pass; topology corpus
unchanged). Only the two systematically-mismatched parts move, and they RISE as the
phantom side misses stop dragging them down: **tps59124 0.755→0.834, tps546c23
0.532→0.603**.

**Follow-on — the FB/TRIP hint-lean was Goodhart.** With the side term correctly
ungraded for tps59124, the `_FB_HINT_BIAS_MM` lean (shipped `d6ec5a3` to push dividers
onto their hinted sides) was revealed as pure phantom-chasing: it REGRESSED every
physical term (proximity 0.962→0.925, compactness 0.84→0.79, isolation 0.571→0.442).
Set to **0.0** — the FB pass still freezes each divider as a cohesive 1-D stack
(pair-cohesion: R4↔R6 7.1 mm→3.5 mm, proximity 0.944→0.962), it just no longer leans
toward the phantom hint. Net tps59124 0.755→0.834.

**Lesson (the standing one, again):** a placement lever that only moves the scorer —
not legality/DRC/routability — is suspect. The side term was a misaligned proxy on
synthetic footprints; both the metric (now N/A-guarded) and the lever it induced (now
0) are corrected. Redirect #2 (power-stage cluster routability, the real frontier the
KRT oracle named) remains open.

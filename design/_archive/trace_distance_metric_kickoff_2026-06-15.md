# Kickoff — how trace distance should be measured (edge, not center) + the placement/solver boundary

**Written 2026-06-15.** Entry point for the next session. Came out of reviewing
**L1 (the inductor) orientation** on the now-shipped intent placement
(`tps61235_2layer`, SR-65). Two things our trace-distance handling gets wrong surfaced,
and both are worth settling *before* we tune orientation/placement further — because
every orientation and trace-length decision downstream depends on the metric being
right and on knowing whose job the last micron is.

---

## The finding that motivates this (L1, tps61235)

L1 connects **SW** (pad 2 → IC SW pin U1.2) and **VIN** (pad 1 → IC VIN pin U1.3).
Measured trace distances **center-of-pad → center-of-pin** (what we use today):

| placement | L1 rot | SW | VIN | total |
|---|---|---|---|---|
| GOOD reference | 90 | 2.96 | 2.98 | **5.94** (balanced) |
| shipped intent | 0 | 3.63 | **5.38** | **9.00** (VIN-heavy) |

Two observations:
1. The orientation pass (`_orient_min_trace`) only minimizes the **active pad** (SW)
   → its pin; it never weighs VIN. At the intent's L1 position rot 0 is SW-optimal
   (3.63 vs rot-90's 5.03), so it picks rot 0 and leaves VIN at 5.38 unseen.
2. The gold's rot 90 isn't trace-*minimal* even at its own spot (rot 0 there = 5.36
   total, but imbalanced 1.94/3.41). The hand author chose 90 to **balance** SW≈VIN
   and keep L1 off the ground copper / fit the body — a trade of a little trace for
   a better hot loop, **not** a min-total choice.

Repro: `scratch/_L1_trace_20260615.py`.

---

## Problem 1 — center-of-pad is the wrong distance; use the pad EDGE

The connecting copper runs **edge to edge** — from the boundary of one pad to the
boundary of the other — not center to center. Center-to-center:
- **overstates** the trace by ~half each pad's span, and
- **mis-ranks orientations**: a large pad (the wide SW pad is ~3 mm) has a far
  *center* but a near *edge*. For "which way should this pad face / which rotation,"
  the **edge gap** is the right objective; the center is an artifact of pad size.

**Decision (user):** trace distance is measured from the **edge of pad**, not the
center. The session implements this and re-measures.

Where it's used today (all to be moved to edge-based for the trace/orientation
purpose): `_orient_min_trace` (the orientation choice), `_orient_toward`, the suite's
`active_gap` / `nearest_gap`, **M3** (`m3_orient`), and the L1 analysis above. (Coarse
*direction/angle* off the IC can stay center-based — that's a 1-DOF layout signal, not
a trace length.)

**Proposed metric:** minimum distance between the two pad **rectangles** in world
coords (rotation-aware; 0 if they overlap). Our pads sit at 0/90/180/270, so the
world rects are axis-aligned (dimensions swap at 90/270) — a clean rect-to-rect min
distance. A later refinement could project along the connection axis, but
nearest-point rect-to-rect is the honest first cut.

---

## Problem 2 — the placement / EMS-PDN-solver boundary

The L1 twist is the giveaway: **L1 could be moved to cut total trace, but the cost is
overlapping the ground copper.** That trade — a little more trace vs. cutting the GND
pour — is an **optimization decision best left to a later EMS/PDN solver**, once
component placement is highly optimized; the solver makes small position/rotation
adjustments with the full electromagnetic + PDN picture to get it even better.

So the division of labor:

| layer | optimizes | does NOT |
|---|---|---|
| **placement** (this work) | datasheet-faithful direction; **balanced** short connections (both critical-net pads, e.g. inductor SW+VIN); routable to floor-0 | chase the global trace-length minimum, or shave microns against the ground pour |
| **EMS/PDN solver** (later, GLOBAL tier) | final SI/PDN: small nudges to trace length / hot-loop / return path, *with* EM sim; the "more trace vs overlap GND" call | change topology / datasheet direction (placement froze those) |

This is the GLOBAL SI/PDN authority tier from
`layout_design_architecture_si_pdn_scope_2026-06-13.md` (datasheet = LOCAL authority,
SI/PDN = GLOBAL authority, composed via locked envelopes). The lesson: **don't
over-optimize trace in placement** — get it datasheet-right + balanced + routable, and
hand the last fraction to the solver. (openEMS is provisioned — Phase 7c — as the EM
engine that solver would use.)

---

## How to measure the work — the session's gates

1. **Edge-based trace-distance fn** (rotation-aware rect-to-rect), unit-tested on hand
   cases: the wide SW pad (where center vs edge diverges most), a rotated 1206.
2. **Re-measure L1 + the corpus, center vs edge.** Does the orientation decision
   change? Does the edge metric, once it weighs VIN too, rank the gold's balanced 90°
   above the intent's 0°? (Hypothesis: yes — center-to-center hid the VIN cost.)
3. **Balanced, multi-pad orientation.** `_orient_min_trace` should weigh ALL a
   component's critical-net pads (the inductor's SW + VIN), edge-based, and prefer
   **balance** (decide: minimize the SUM of edge gaps, the MAX single gap, or the
   imbalance — the gold balances, which argues min-max or balance-weighted).
4. **M3 re-expressed edge-based**; confirm the suite still ranks GOOD ≻ each BAD
   (anti-Goodhart contract holds under the new metric).
5. **Write the placement↔solver contract**: what placement freezes (direction,
   balanced orientation, routability) vs what the EMS/PDN solver may nudge. The solver
   never changes topology/direction.

---

## Open decisions for the session

- **Edge metric shape** — nearest-point rect-to-rect, or pad-boundary projected along
  the connection line? (the trace usually runs roughly straight between the pads).
- **Balance objective** — sum of edge gaps, max single gap, or imbalance penalty? The
  gold balancing SW≈VIN argues for min-max or a balance term, not pure sum.
- **Inductor seed** — the bigger gap to the gold is *position* (L1 too far at the
  no-overlap floor), not rotation. Does placement seed the inductor tighter (closer,
  like the gold), or is that the solver's nudge? Decide where the line is.
- **Does the solver get to push L1 onto the ground pour** to shave trace (the gold
  avoids it)? User's framing: yes, that's the solver's call, later — placement should
  not.

---

## Pointers
- Finding + data: `scratch/_L1_trace_20260615.py` (center-to-center, all 4 rotations).
- Orientation: `_orient_min_trace`, `_orient_toward` — `authoring/pcb/board_placer.py`.
- Distance / metric: `authoring/recipes/placement_suite.py` (`active_gap`,
  `nearest_gap`, `m3_orient`), and `_parse_pads` (pad world centers; sizes from the
  footprint catalog `FOOTPRINT_CATALOG`).
- Architecture: `design/layout_design_architecture_si_pdn_scope_2026-06-13.md`
  (layered datasheet/SI-PDN authority — the EMS/PDN solver is the GLOBAL tier).
- Shipped placement context: PR SR-59, issue SR-65 (the selective tightness knob), and
  `design/phase19_intent_renders_2026-06-15/` (the result renders).

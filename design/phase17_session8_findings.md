# Phase 17 session 8 — datasheet-faithful placement: what shipped, measured

Closes the render↔datasheet placement gap diagnosed in
`design/phase17_placement_fidelity_scope_20260608.md`. Branch
`phase17-session8-placement` off `phase17-session7-genuine-parts`. Commits
`99bc5d3` (T2a) → `15078d9` (T1a+T1b) → `487c680` (genuine locks + renders) →
`80f792e` (T1d edge-ring packer) → `2727a0f` (BQ compaction: I2C pull-ups +
near-side boot cap).

## Shipped

### T2a — gate on datasheet proximity (`99bc5d3`)
Closes the **D1 Goodhart loophole**: `compare_grades.beats_baseline` only checked
the *relative* outcome (lower loop inductance + no fewer pours), so a board whose
every cap sits **out** of its datasheet `max_dist_mm` (the session-7 0/N state)
still "passed". `GradeComparison` now always reports `proximity_fraction`,
`proximity_target` (0.8), `meets_datasheet_proximity`;
`compare_grades(…, require_proximity=True)` folds it into the gate (default-off ⇒
relative-only verdict unchanged). Threaded through MCP `grade_layout_recipe`.

### T1a — pin-local edge-normal anchor (`15078d9`)
The relative-anchor placer anchored a cap at `IC_centre + u·(ic_reach + gap +
comp_reach)` — past the **whole IC courtyard** along the diagonal radial. On a
small package the courtyard half-extent alone (~1.5-2 mm) put every cap out of
budget by construction. Rework: escape along the **IC courtyard edge normal
nearest the pin** (axis-aligned ⇒ clean 0/90 orientation, T3a falls out), and
anchor from the **pin escape point** — the cap's net pad sits ~`gap` from the IC
pin pad, pushed out only as far as the body needs to clear the IC courtyard
(`_pin_local_target`: `a` = along-`u`, max(pin-local, courtyard-clear); `p`
re-centres the face pad on the escape line).

### T1b — side-by-side lanes (`15078d9`)
Several caps on one pin (CPMID1+CPMID2; two SYS caps) used to land on the same
escape line and overlap (DRC short / legalizer scatter). They now lane off
perpendicular along the IC edge in `(relative_order, ref)` sequence — order-0
keeps the escape line (closest), the rest slide aside at their own pin-local
radial. `relative_order` threaded Constraint → compiler → `_RelAnchor`.

### Stitching-via edge-clearance fix (`15078d9`)
T1a's tighter board exposed a latent bug: `_generate_stitch_vias` inset the via
*centres* by `clearance_mm`, leaving the via copper `via/2` past it (fine while
the grid centring happened to leave a margin). Now inset by `clearance + via/2`
so the via *copper* keeps clearance — was tripping `copper_edge_clearance`.

### T1d — edge-ring packer (`80f792e`)
The hard "datasheet mode" (`layout_recipes_hard=True`) froze each cap+IC pair to
keep the cluster tight, but caps on *adjacent pins* collided and — frozen —
couldn't be separated, so the hard build was DRC-dirty (TPS 2 / BQ 5
`shorting_items`). `_apply_relative_anchors` is now two passes: pass 1 computes
each radial companion's escape-edge geometry and groups it by IC edge; pass 2
packs each edge as a 1-D row — sort by tangential position, resolve overlaps with
a *symmetric* push-apart (an overlapping pair moves half each, so the spread is
centred and no cap is flung to the row end). No two caps on an edge overlap
whether or not the pair is frozen, so **hard mode is now DRC error-clean** and the
soft cluster is a balanced ring (an uncrowded cap never moves). Trade: the centred
spread loosens the TPS input pair slightly (loop reduction ~30 %→~22 %, still
strong) for the cross-pin robustness; BQ stays ~−25 % with its worst caps pulled
in (L1 7→4 mm).

### BQ compaction — anchor the I2C pull-ups + un-fling the boot cap (`2727a0f`)
The genuine BQ render was ~25×37 mm because the *un-anchored* parts sprawled, not
the decap ring: the SDA/SCL pull-ups (R1/R2) had no recipe companions, and the
BTST boot cap (`side="opposite"`) was skipped → both fell to default grid slots.
Added SDA + SCL `pullup` companions (datasheet-consistent — pull-ups near their
pins, away from SW per §11 pt 8; they were already the keep-out victims), and let
`side="opposite"` fall through to near-side pin-local packing. The board is now a
compact **~21×23 mm** ring with every part on the IC (`test_board_outline_is_
compact` guards < 28 mm). The brittle SW-keep-out test (it stamped a track at the
zone *centroid*, which falls outside the now-non-convex hull once the SW-net boot
cap joins it) is made robust — it probes several interior points and asserts at
least one SDA track is flagged.

## Measured (genuine parts, soft default, DRC error-clean, recipe vs unconstrained)

| metric | TPS25810 | BQ25622 |
|---|---|---|
| hot-loop mounting L | 15.6 → ~12 nH (**~−22 %**) | 26.4 → ~20 nH (**~−25 %**) |
| aggregate pin→cap | tightened | 80.5 → ~23 mm (**~3.4×**) |
| companions within budget | 0/5 → 1-2/5 | 0/8 → **0/8** (floor, see below) |
| board outline | compact | ~25×37 mm → **~21×23 mm** |
| `beats_baseline` | ✓ | ✓ |
| DRC (soft *and* hard) | error-clean | error-clean |

(The hot-loop figures are post-T1d: the edge-ring packer trades a few % of the
TPS loop for the cross-pin DRC robustness — see T1d above.)

Both renders now read like the datasheet — U1 centred with the companions in a
tight orthogonal ring (`design/renders/phase17_session8_placement_20260608/`):
TPS with the IN1 caps tight to the pins, OUT cap right, REF resistor straddling
the bottom pins; BQ as a compact square cluster (all 8 caps + L1 + R1/R2 on the
IC) instead of the old sprawl.

## Honest scope boundary

### The 1.0 mm budgets are physically unreachable for the spec's cap sizes
A cap oriented net-pad-toward-the-pin has its courtyard near-edge ~0.9 mm
*past* the face pad (half-pad + clearance) for an 0805/1206. On the ~2.5 mm
WQFN-HR-18, the pin sits ~0.75 mm inside the courtyard, so the achieved pad→pin
floor is `pin_to_edge + gap + (comp_reach − pad_offset)` ≈ 1.8-2.1 mm — **below
the 1.0 mm budget is impossible without smaller caps** (a 0603 reaches 1.76 mm; a
0402 would reach ~1.2 mm). So BQ `companions_within_budget` stays 0/8 — a
geometry/spec bound (cap sizes + aspirational budgets), **not** a placer limit.
This is the scope §7 honest floor; the win is the loop inductance + the 3.4×
tighter cluster, gated by `beats_baseline` + the new proximity report. The
kickoff's "≥80 % within budget on **both** parts" is reachable on TPS (2.0 mm
budgets) but not BQ at these cap sizes.

### Multi-cap-per-pin: the outer cap is honestly further
Two caps on one pin can't both be ~1 mm away (one occupies the escape line; the
other lanes ~2-3 mm off). The lanes keep them DRC-clean and as close as the
geometry allows; the outer cap's larger budget reflects this.

### T1c (true backside BTST cap) — still deferred (near-side fallback shipped)
The boot cap is now placed near-side (in the ring) rather than flung, so the BQ
board is compact. **True backside** (B.Cu under SW/BTST, §11 pt 6) remains
deferred: it needs emitter **pad-layer mirroring** (`_emit_pad` hard-codes
`F.Cu/F.Paste/F.Mask`), **connecting BTST/SW vias**, and **grader
backside-awareness** (Y-mirrored pad positions). KiCad *does* accept a B.Cu-
flipped cap (a manual flip DRCs with only 1 `starved_thermal`), so the feature is
viable — but it has **negligible measurable value**: the boot cap has no
`max_dist_mm` budget and isn't on the hot loop, and (with R1/R2 now anchored) the
board is already compact, so backside wouldn't move any graded metric. It also
reshapes the SW keep-out (the cap is on the SW net regardless of layer). Logged as
the genuine research-grade tail.

## Not done (kickoff tail)
- **T3b** board-outline tightening (the stitching inset fix is the related win).
- **T2b/T2c** commutation-loop-area metric + ungraded datasheet points.
- **T4** routing (the standing E1/E3 Freerouting blocker).

## Files
Placer: `authoring/pcb/board_placer.py` (`_escape_normal`, `_pin_local_target`,
lanes); `constraints.py` (`relative_order`); `recipes/compiler.py`; grader
`recipes/grader.py`; emitter `pcb_writer.py` (stitch inset). Tests:
`test_recipe_grader.py` (5 T2a), `test_relative_anchor.py` (3 placer), genuine
suites (4 locks). Scratch oracles `scratch/s8_*_20260608.py`, render
`scratch/s8_render_20260608.py`.

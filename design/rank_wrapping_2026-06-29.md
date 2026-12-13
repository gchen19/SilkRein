# Per-channel spoke placement — rank-wrapping SHIPPED (item #1, 2026-06-29)

**Branch:** pcb-pipeline-dev. **Implements:** the "tractable first lever" from
`design/spoke_placement_design_2026-06-28.md`. **Supersedes that doc's
DESIGN-ONLY status for the rank-wrap lever.**

## What shipped

`_apply_relative_anchors` per-edge packing pass (`board_placer.py`). When a
`side_hint` row genuinely cannot fit between the IC courtyard corners
(`need > span`), the old path **relaxed** the corner window and crammed the
overflow PAST the corners onto the adjacent octant (a 1-D row, one outboard
rank, unlimited lateral → the tps65263 knot). The new path **wraps** the
overflow into deeper radial **ranks**:

- `num_ranks = max(2, ceil(need / span))` — enough ranks that each sub-row fits
  between the true corners.
- Hinted caps are **interleaved by tangential order** into ranks
  (`rank = position_among_hinted % num_ranks`). Interleaving (not contiguous
  blocks) keeps each rank spread across the full edge so caps stay near their
  own pins, and splits tangentially-adjacent caps to different ranks (radially
  apart ⇒ no overlap).
- Each rank is packed **independently** with `_pack_row_bounded` within the
  **true** `[t_lo, t_hi]` span (no relax).
- Per-cap radial depth `rank_gap = gap + rank·rank_depth` is threaded into
  `_pin_local_target` (its `gap` arg already drives the along-`u` offset).
  `rank_depth = 2·max(u_half) + gap` — conservative (max body full-extent +
  channel) so a deeper rank always clears the one inboard of it.

New cap-dict field `u_half` (body half-extent along the escape normal `u`).
The channel now grows in **depth** (a real spoke) instead of length.

## Why it is OPT-IN (the gating decision)

The lever is gated by `BoardPlacerConfig.rank_wrap_overflow` (default **False**),
enabled only for the multi-rail recipe — `_route_plan` sets it when the recipe
carries `_multi_rail_note` (today: tps65263). The default-OFF branch is the
verbatim legacy relax-and-cram path, so every other board is byte-identical.

This is NOT gratuitous scoping. The first cut fired on **all** overflow boards;
ratchet tests caught two **real** regressions from the rank-wrap's non-local
legalizer reflow + board growth:

- **bq25622 side-fidelity 0.9375 → 0.875** — C2/C4 drift to the adjacent corner
  octant (`want N got NE`, `want E got SE`). The deep ranks + grown Edge.Cuts
  reflow the *other* edges' caps off-side.
- **tps59124 new pad short** `('U1','R4')` — the W-edge wrap pushed R4 into U1.

tps65263 (uniform small caps, no tightly-tuned neighbours) takes the spoke
cleanly; the single-rail bucks don't. Gating keeps the win without the
collateral. The "better version" (role-aware ranking, per-rank depth) in
*Next* would let it widen safely later.

## Gold-safety — PROVEN by corpus hash

With the gate, only the wrap-enabled board changes. Verified by hashing every
placed-board `(at x y rot)` tuple across the 10-part no-gold corpus + the 3
golds, default-off vs flag-on:

- **Changed: tps65263 only.**
- **Byte-identical:** the other 4 overflow boards (adp5052, tps546c23, tps59124,
  lt3045 — now take the legacy relax path), all 5 non-overflow boards, and all 3
  golds.

(The pre-gate run showed exactly the 5 overflow boards changing — tps65263 all 4
edges, adp5052 all 4, tps546c23 N+W, tps59124 W, lt3045 S. The 2026-06-28
kickoff's "only tps65263 and adp5052 overflow" undercounted; 5 boards overflow
on ≥1 edge.)

## Measured (placed-board DRC + eyeball) — tps65263

- cramming **GONE** — clean symmetric cross/spoke (eyeball).
- silk_overlap 0, DRC 7 `via_dangling` (unchanged; the pre-existing
  strategic-via residue, kickoff item #4 — orthogonal to placement).
- gated build hashes identical to the ungated wrap (`b893ef0f`) ⇒ the gate
  did not perturb the spoke.

## Tests
- `tests/test_rank_wrap.py` (4) — default-off; default relaxes; flag wraps;
  wrap introduces no hinted-cap courtyard overlap. ~0.24 s.
- Ratchet suites green post-gate (`test_side_fidelity`, `test_pad_short_guard`,
  `test_switcher_keepout`, `test_board_placer`, `test_relative_anchor`,
  `test_ref_silk_deoverlap`). 3 pre-existing failures remain, all confirmed on
  baseline: 2 `test_relative_anchor` courtyard asserts + `bq25622 …
  routability_floor` (KRT-submodule drift makes PMID route now — `assert "PMID"
  in r.failed` stale; routability is *better*, n_failed 5 < floor 8).

**Nondeterminism note (for the deferred widening):** tps59124 (half-bridge) has
run-to-run DRC variance — the `_resolve_pad_shorts` / `_resolve_cluster_clearances`
guards iterate PYTHONHASHSEED-randomized `set`s of refs. Both baseline and a
flag-on build sample clean `tot=50` 5/5; a single early sample read
`shorts=2`. When A/B-ing a half-bridge board, sample ≥3× — one sample is noise.

## Eyeball evidence
- `renders/pcb/2026-06-29/tps65263_rankwrap_2026-06-29/` (after — clean spoke).
- `renders/pcb/2026-06-29/tps65263_baseline_2026-06-29/` (before — crammed knot).

## Per-rank cumulative depth — SHIPPED (tighter spoke)

`rank_depth` is no longer a uniform global `2·max(u_half)+gap`. Each rank's
radial offset is **cumulative**: `rank_off[k] = rank_off[k-1] + maxhalf[k-1] +
gap + maxhalf[k]`, where `maxhalf[k]` is the largest `u_half` in rank `k`. So a
lone inductor in one rank only deepens its two neighbours, not every rank — the
spoke pulls in toward the IC (less Edge.Cuts growth, shorter hot loops). tps65263
DRC unchanged (7 `via_dangling`), placement hash `b893ef0f`→`d882edeb`, eyeball
`renders/pcb/2026-06-29/tps65263_perrank_2026-06-29/` (visibly more compact than
the uniform-depth render). Still gated; still tps65263-only.

## Un-gating experiment — REFUTED (the gate is fundamental, not a tuning artefact)

Tested whether the tighter depth lets the lever widen to the single-rail bucks:
built bq25622 (golden recipe) with `rank_wrap_overflow=True` and graded
side-fidelity. **Still regresses** — agreement 1.000→0.833, the SAME `C2:N→NE` /
`C4:E→SE` corner drift. The cause is not board growth: wrapping pushes a
corner-adjacent cap *radially* outboard, and at a tangential position near the
corner that radial push crosses the octant boundary (N→NE). The corner-clamp
bounds the tangential coordinate but not the octant of the deep-rank centre.
tps65263 has no side-fidelity ratchet so this drift is un-graded there; the
single-rail bucks do, and they don't want the spoke anyway. **Keep the gate.**

## Role-aware ranking — SHIPPED (fixes the interleave's FB regression)

(KRT-measured here; the FR ground-truth verdict is below — role-aware ties the
cram, the interleave would have lost.) The blind tangential interleave was a
**routability regression**, caught by
`diagnose_routability` (KRT, read-only ~1–2 s placement score — not Freerouting,
so immune to box contention; the skill's sanctioned way to *score a placement*).
Measured on tps65263 (`route_nets=["*","!GND"]`), failed-net count:

| placement | KRT failed nets |
|---|---|
| RELAX (1-D cram, the old default) | **1** (stable ×4) |
| SPOKE, blind interleave | **2** (FB1, FB2 — stable ×2) |
| SPOKE, **role-aware first-fit** | **0** (stable ×7) |

The interleave scattered the FB/COMP divider resistors into outer ranks, away
from their signal pins, and FB1/FB2 stopped routing. Fix = fill inner ranks by
ROLE priority (`_RANK_ROLE_PRIORITY`): resistor 0 (FB/COMP, innermost on the
signal pin), decouple/boot 1 (hot loop), pullup 2, inductor 3, output/bulk 4
(outermost — their nodes are the inductor output / a wide SW track, far less
pin-local). Each cap drops into the lowest rank with body room (first-fit in the
true corner span). The role-aware spoke routes **everything** — strictly better
than the cram. Eyeball `renders/pcb/2026-06-29/tps65263_roleaware_2026-06-29/`:
resistors hug the IC, output caps + inductors outboard. Cost: +1 `silk_overlap`
(cosmetic designator text at the new placement; routability win dominates).

**This is the load-bearing lesson:** the eyeball + DRC both said the *interleave*
spoke was good (clean cross, 0 shorts) while it silently broke FB routing. Only
the routability score caught it. A placement lever MUST be judged by
`diagnose_routability` (or FR), never by eyeball/DRC alone.

## Freerouting ground truth — routability-NEUTRAL (the honest verdict)

Ran the FR A/B on a genuinely quiet box (load 0.5, no other FR — sequential,
`autoroute` FR 2.2.4, `route_nets=["*","!GND"]`, post-refill `unconnected_items`):

| placement | FR unrouted | routed DRC |
|---|---|---|
| RELAX (cram) | **13** | clean |
| SPOKE (role-aware) | **13** | clean |

**They tie.** FR routes both placements to the *same* 13-unconnected residual —
the package-bound fine-pitch IC-pad escapes (PVIN/PGND inner pads needing
pours/inner-links, placement-independent). So by the GROUND-TRUTH signal the
spoke is routability-**neutral**, NOT the win the KRT diagnose (0 vs 1) implied.
The skill's caveat held: "KRT routes worse than FR; 0 KRT-failed is a strong
*signal*, not proof — FR is ground truth."

Net assessment of the shipped lever (role-aware spoke, gated to tps65263):
- routability: **neutral** by FR (13=13, both DRC-clean) — no regression.
- the role-aware fix was still **essential**: the blind interleave broke FB1/FB2
  (KRT) and would have FR-routed *worse*; role-aware brings the spoke level with
  the cram.
- eyeball / manufacturability: **win** (decramming, on-side channels — item #1's
  actual stated goal, the "manufacturability floor").
- cost: +1 cosmetic `silk_overlap`.

It clears the bar it was built for (legibility / over-stuffing) without a
routability regression. It is NOT a routability improvement — the 13-residual is
package-bound (pours / `inner_links`), the real next lever for tps65263 routing.

## Next (deferred)
- **`generate_inner_links` / pours for the 13-residual** — the package-bound
  fine-pitch escapes are the actual tps65263 routing frontier (skill §"inner
  link"), independent of companion placement.
- The +1 `silk_overlap` residual (placement-bound; stop at the floor per the
  ref-silk lesson).

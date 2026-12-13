# U3 R1 rakes — CLOSED by the block-RELOCATOR (2026-06-28)

**Result:** U3 oracle **(0, 2, 5, 7) → (0, 0, 5, 7)** — the two `wire_through_body` RAKES of R1
(flagged HARD by last session's detector fix) are **cleared by placement**, netlist-whole, eyeball
confirmed. Corpus totals stay `lethal=0 hard=0`. This is the "relocator block-slot search" the
kickoff scoped — and the first lever this session that moves real geometry/legality, not the scorer.

## What the rakes were (placement-bound, confirmed)

The detector now flags two rakes where the divider's **TS_BIAS top-tap leg** (U3.5 → R2.1) hugs the
**R1 ILIM pull**'s body edge. Geometry (geom frame):

- R1 (ILIM pull, 1K) fanned to **slot y=33.02** — i.e. fanned **DOWN** from its own pin4 (y=30.48)
  **into the divider's top-tap corridor**. Body `x∈[118.36,120.40] y∈[30.48,35.56]`.
- The TS_BIAS leg must travel from pin5 (y=33.02) out to R2.1 at (106.68, **27.94**), threading past
  R1. The corridor **above** R1 (y≈29.21) is occupied by **R1's own ILIM leg**, so the only path the
  2-D router finds runs **along R1's bottom edge at y=30.48** — the rake.

So R1's body AND its own leg sandwich the pin5→R2 passage. No orthogonal route avoids it; lane-order
can't fix it (the prior `route_vconf=relocate` LEG relocator only moves *legs*, not blocks). It needs
the **block** to move — exactly the bigger build the kickoff deferred.

## The fix — a block-RELOCATOR (auto-discovered offset, oracle-gated)

Two new pieces, **experiment-layer only** (no product files touched):

1. **Actuator** — `fanout_place` gains a `block_offsets` knob (`motif_blocks.py`): a per-REF
   `(dslot, dlane)` nudge applied AFTER the fan's slot/lane assignment, BEFORE bodies are placed, so
   a relocated block's own leg re-routes through the normal machinery. Empty default ⇒ **byte-identical**.

2. **Search** — `_relocate_raked_build` (`_eval_corpus.py`), driven by the new strategy
   `relocate_raked=True`: build the base, find single-body blocks a FOREIGN wire RAKES
   (`_raked_block_refs` mirrors `boundary_score._wire_rakes_compact_body_edge`), then sweep candidate
   nudges (`dslot ∈ {±2.5..-10.2}`, `dlane ∈ {0, 6.35}`) scored by the SAME
   `_oracle.score_placement` `(netlist_broken, lex, clutter)` the oracle uses. Keeps a nudge only when
   it lowers the production lex netlist-whole (**improvement-or-no-op**), greedy per culprit.

For U3 the search lands **R1 `(dslot=-10.16, dlane=0)`** → R1 lifts to y=22.86, well above pin4 and
clear of the divider corridor; its ILIM leg drops straight down. lex `(0,2,5,7) → (0,0,5,7)`.

## Validation

- **U3 oracle**: winner is now
  `divider_lane=deepest, route_vconf=relocate, lane_order=conflict_outer, route_legs=True, relocate_raked=True`
  → **(0,0,5,7)**, netlist-whole (kicad-cli backstop passes). Render
  `kicad_mcp/renders/schematic/2026-06-27/u3-relocator-rakes-cleared/` (0 annotation marks).
- **Corpus eval (oracle)**: toy/U2/U3/U5 netlist-whole, `lethal=0 hard=0`. U4 `netlist_ok=False` is
  **PRE-EXISTING** (the L3.2/U4.5 output-node motif-coverage gap — present on the DEFAULT build my
  changes never touch; the oracle falls back to default there as before).
- **Byte-identity**: every default-path build (U2/U3/U5 × `{deepest}` and the prior
  `relocate,conflict_outer,route_legs` winner) is **SHA-identical to HEAD** (stash-verified). The
  relocator only fires under the new `relocate_raked` strategy, which only nudges a block that a
  foreign wire actually rakes — a no-op on every other cluster.
- **Floor gates**: `oracle_floor` SEMANTIC FLOOR OK; `erc_floor` OK (clusters broken 0/4). Both
  measure the production `auto_build_best`, which the experiment-layer relocator doesn't touch.

## Residual U3 oracle items (for review)

- **5 soft + 7 cosmetic** — legibility (value/label clutter), not connection defects.
- **C2/C3 → PMID decap fanout** — the user's "decap motifs still don't work" item: PMID decaps render
  as a fan-out, not a parallel bank. NEXT.

# Pad-short guard — different-net pad overlaps slid apart after placement (2026-06-28)

**Branch:** pcb-pipeline-dev. **Change:** `board_placer._resolve_pad_shorts` +
call at the end of `place_board` + `tests/test_pad_short_guard.py`.

## The bug (measured)

The multi-rail recipes (`tps65263` triple buck, `tps59124` external-FET buck) fan
a whole channel's parts onto **one IC edge** via per-channel `side_hint`. When the
row overflows the IC's courtyard corners — the placer already warns
`side_hint row [...] on U1 W edge overflows the courtyard corners by 3.72 mm — row
relaxed toward the pins` — the edge packer **relaxes the overflow onto the pins**,
landing a companion pad on an adjacent different-net IC pad, or on another
overflowed companion. That is a hard DRC short the courtyard legalizer doesn't
catch:

- the legalizer pushes **courtyard AABBs** apart, but a *frozen* output-cap row /
  hard anchor pair is skipped (`if a_fix and b_fix: continue`), and the final
  0.5 mm **grid snap** can re-collide a part it had just cleared;
- the recipe deliberately freezes hot-loop tucks, so "just don't freeze" isn't an
  option.

Placed-board DRC (kicad-cli), before:

| board | shorting_items | clearance | solder_mask_bridge |
|---|---|---|---|
| tps65263 | 2 (`L2.1/U1.11`, `C12.1/C2.1`) | 2 | 2 |
| tps59124 | 1 (`C5.2/R8.2`) | 3 | 1 |

A corpus-wide scan (catalog-pad AABB) found different-net pad overlaps on **only**
these two boards; the other 8 corpus parts (incl. all gold boards
ams1117/lm2662/lmr33630 and tps546c23/adp5052/…) have **zero**.

## The fix

`_resolve_pad_shorts(parts, by_ref, positions, rotations, nets, *, pinned)` runs
**last** in `place_board` (after legalize, grid-snap, refine, and every re-snap —
the truly-final geometry). For each pair of parts whose pads overlap (AABB, area
> 0) on **different nets**, it slides the **movable** part — the one *not* in
`pinned` (anchor ICs, frozen rows, connectors, region-clamped, backside) — to the
nearest axis-aligned pose that clears **every** other part's different-net pads by
`COURTYARD_CLEARANCE_MM`. Same-net pads (both GND) may abut.

Key design points:

- **Global avoid, not just the partner.** The slide candidate is checked against
  *all* parts, so a move never trades one short for another and a boxed-in part
  doesn't oscillate (tps59124 C5/R8 was boxed between C5 and R6 under a
  partner-only check; the global check finds the one genuinely-clear direction).
- **Pair-wise by net, not by net set.** A cap's `SS` pad must clear a neighbour's
  `GND` pad even though the cap *also* owns a GND pad — the first cut used a net
  *set* test and slid C12 off C2's VOUT pad straight onto C2's GND pad.
- **No-op contract = gold safety.** With no different-net pad overlap the pass
  returns early and mutates nothing, so every short-free board is **byte-identical**
  (8/10 corpus parts + all golds). Proven: `validate_placer_vs_golds` scores
  unchanged; the placement suite is green except one **pre-existing** failure
  (`test_between_pins_beats_single_pin_on_bridge_span`, fails on the stashed
  pre-change tree too).
- **Honest residuals.** A movable-but-boxed-in pair surfaces an `UNRESOLVED`
  note → a user warning. A **both-pinned** pair (two frozen parts whose
  catalog-pad AABBs graze — often a sub-clearance touch DRC sees as *clearance*,
  not a short) is recorded as `pinned pad-overlaps (review)` but does **not** warn:
  the recipe froze the pair on purpose and the AABB is conservative vs true pad
  copper.

After (kicad-cli DRC):

| board | shorting_items | clearance | solder_mask_bridge |
|---|---|---|---|
| tps65263 | **0** | **0** | **0** (28→22 viols; only cosmetic silk/via-dangling left) |
| tps59124 | **0** | 3 (pre-existing FET-tuck clearances, unchanged) | **0** |

## Why AABB (not true pad shape)

The guard's overlap test uses the catalog pad **AABB**, which is conservative vs
KiCad's true rounded-rect copper: it can flag a frozen tight-tuck (e.g.
`C5.1[VBST1]`/`U1.21[DRVH1]` on tps59124) that DRC reports only as *clearance*.
That's fine — those land in the unactioned both-pinned bucket — and the
conservatism is **safe**: it never misses a real short, and it never fires on a
board with no AABB overlap (so golds stay byte-identical). True-shape resolution
would be the refinement if a both-pinned false positive ever needed actioning.

## Not solved here (still the multi-cluster frontier)

This is the **manufacturability floor** (no pad shorts), not the full multi-rail
*aesthetic* placement. tps65263 still over-stuffs each IC edge (the recipe's own
`_multi_rail_note` calls per-channel spoke placement "the gold board's job"); the
guard just guarantees the overflow can't short. Per-channel spoke placement
remains the deferred research-grade item.

## Harnesses (gitignored, `kicad_mcp/scratch/`)

- `_padshort_scan_all.py` — every corpus part's different-net pad overlaps (the
  trigger/no-op proof; run before trusting "only these boards change").
- `_padshort_geom.py <part>` — exact overlapping pad rects for one board.
- `diag_resnap_drc.py <part>` — placed-board DRC by violation type (ground truth).

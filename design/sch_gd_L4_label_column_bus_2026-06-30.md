# sch_gd L4 — same-net label-column → bus consolidation (2026-06-30)

Successor work to the L3 crossing-trunk actor (`5ae24386`/`ae38b759`). Drains the
top slice of the L4 annotation tier from the remaining-floor sweep
(`sch_gd_remaining_floor_sweep_kickoff_2026-06-29.md` §13).

## Phase A — L4 diagnosis (9 holders, render-first)

Floor at session start = **83** (lethal 5 / hard 61 / soft 17). The L4 annotation
tier = **19**: `dense_anchor_cluster` 10 + `annotation_over_foreign_body` 5 +
`label_over_annotation` 4. **None of the holders is a committed golden** (every one
is a heavy multi-rail switcher: adp5052, tps546c25, tps59124, tps65263, tps61088,
tps7h4012, tps546c23, lt8640s, max38641) → L4 is golden-free and far safer than L5.

Rendering the holders (`renders/schematic/2026-06-30/L4-diag-baseline/`) resolved the
one genuine judgment call: **`dense_anchor_cluster` is a REAL defect, not exempt-able.**
On tps7h4012 (45-pin) the SW net has 12 pins on one edge, each given its own net
label → "SW SW SW …" glyphs at 2.54 mm pitch that overlap into an unreadable smear
(same for PVIN ×5, and VIN/VOUT/SW columns on the other switchers). 8 of the 10
`dense_anchor_cluster` are these per-pin LABEL columns; 2 are redundant GND
POWER-SYMBOL stacks (tps546c25 — a separate, deferred lever).

## The lever — `collinear_label_runs` + a gated bus actor

A wide multi-pin net labelled per-pin is the connect-by-name idiom over-applied. The
fix is the canonical schematic form: **one vertical bus wire down the pin column,
labelled once.** Netlist-equivalent (connect-by-name → connect-by-wire, same
partition). This is the exact REVERSE of the L3 crossing-trunk actor (wire→labels);
the two target disjoint cases — L3 fires when a trunk CROSSES, this fires when a
same-net column does NOT — and the gate reverts any bus that re-adds a crossing, so
they don't oscillate.

- **Detector** (`wire_cleanup.collinear_label_runs`, pure geometry, unit-tested):
  ≥3 contiguous collinear same-net non-port labels sharing one axis. A gap > 5.1 mm
  (2 grid pitches) splits the run — a wider gap means a foreign pin sits between the
  tips, so a bus bridging it would short. Splitting per-run means one un-consolidatable
  outlier can't block a clean run (tps65263 VIN: 7 tips down the whole edge, only a
  sub-run is contiguous, and even that has a foreign pin in a 5.08 mm gap → reverts).
- **Actor** (`glue`, final geometry pass after L3, gated on `wire_hygiene`): replace a
  run with CONSECUTIVE `WireSeg`s between adjacent tips (segmented, not one span) +
  one label. Segmenting makes every tip a shared endpoint so the in-process netlist —
  which unions pins only at wire ENDPOINTS, not interiors — connects all of them; a
  single span would strand the middle pins (the U5 input-cap-bank lesson).

### §3 universal acceptance contract (accept iff ALL, else revert)
1. faithful `dense_anchor_cluster` count STRICTLY drops, AND
2. no short (`net_merge` / `inter_net_wire_overlap`) or new `inter_net_wire_crossing`, AND
3. `(lethal,hard,soft)` tier tuple does not rise, AND
4. the in-process netlist partition is **unchanged vs before** (a stranded/merged pin
   shows as a partition change).

**Byte-safe:** a fixture with no ≥3 collinear same-net column yields no candidate, and
any candidate that does not drop `dense_anchor_cluster` (every committed golden carries
none) reverts → the geometry is untouched. Holds during selection candidate scoring
too (the actor is inert on goldens, so no pick drift).

## Result (per-fixture floor)

| fixture   | dense B→A | tier before | tier after | Δ |
|-----------|----------:|-------------|------------|---|
| tps546c25 | 3→2 | (3,8,0) | (3,7,0) | hard −1 (SW; 2 GND power-symbol stacks remain) |
| tps61088  | 2→0 | (0,6,0) | (0,4,0) | hard −2 (SW + VOUT) |
| tps7h4012 | 2→0 | (1,6,0) | (1,4,0) | hard −2 (SW ×12, PVIN ×5) |
| tps546c23 | 1→0 | (1,2,0) | (1,1,0) | hard −1 (SW) |
| lt8640s   | 1→0 | (0,1,0) | (0,0,0) | hard −1 → **fully clean** |
| tps65263  | 1→1 | (0,3,0) | (0,3,0) | VIN interleaved w/ foreign pins → correctly reverts |

**dense_anchor_cluster 10 → 3, hard 61 → 54, corpus floor 83 → 76. Zero soft/lethal
rise in the floor.** (The internal 4-tuple showed a cosmetic `sub_threshold_graze`
rise on tps7h4012, but those are non-legibility kinds — the floor's `tier_lex` only
counts the 8 LEGIBILITY_KINDS, soft stays 0.)

## Residual / next
- 2 GND power-symbol stacks (tps546c25) — the redundant-flag case the detector was
  originally built for; a separate consolidation lever (merge redundant GND flags).
- tps65263 VIN 1 — genuinely placement-bound (same-net pins interleaved with foreign
  pins on the edge; no clean contiguous bus exists).
- Remaining L4: `annotation_over_foreign_body` 5 (3 small component-caption misses +
  2 subsystem-title-over-connector) and `label_over_annotation` 4 — caption/title
  placement levers, diagnose next.

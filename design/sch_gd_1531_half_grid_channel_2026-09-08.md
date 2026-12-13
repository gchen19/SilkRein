# SR-1531 — the half-grid mid channel: measured, and NOT replaced (2026-09-08)

Filed out of SR-1513: the wire-hygiene reroute on `i2c_pullup_pair` left an SDA
run at `y = 109.855 = 86.5 × 1.27`, the serializer's banker's `round()` put it
on the `+3V3` stub row, and the terminal fuse model then predicted a short
kicad-cli never reported. This note records what the fix attempt measured and
why the router is left as it is. Everything below is on `main @ 00d2c93c`
(control = `wt1513`, byte-identical corpus), with the command that produced it.

## 1. Where the half-grid corner comes from

`routing._candidates` (used by the initial router, `route_off_foreign_tracks`,
and every wire-hygiene reroute through `_escape_candidates` /
`_crossing_candidates`) builds its 2-bend detours at

    mx = (a[0] + b[0]) / 2.0      # HALF-grid when a, b are an odd number of steps apart
    a[0] ± 15.0, b[0] ± 15.0      # 11.81 grid steps: 0.24 mm off the row

Corpus census of the PRE-serialize geometry at the recorded combos
(`scratchpad/offgrid_1531.py`, endpoints not glued to a pin tip):

| class | fixtures | example |
|---|---|---|
| half-grid corner (odd × 0.635) | **8 / 101** | tps61088 `SS` x = 163.195, tps59124 `VBST2` x = 142.875 |
| 0.24 mm off (the ±15 fan) | ~20 / 101 | mosfet_gate_drive x = 176.29 → shipped 176.53 |

The serializer's `_snap_endpoint` moves both classes at emit; the 0.24 mm class
lands deterministically in its own row's basin, the half-grid class is a coin
toss (`round(86.5)` = 86, but `round(87.5)` = 88).

## 2. What replacing the channel does — three arms, whole corpus

Every arm: emit all 101 fixtures at the recorded combo, ship frame
(`SERIALIZE_KW`), score with `score_schematic_report` on BOTH lenses, join per
fixture against control (`scratchpad/lex_census.py`, `arm3_census.py`,
`join_lex.py`).

| arm | movers | corpus production L/H/S/C | corpus eyeball L/H/S/C |
|---|---|---|---|
| control | — | 0 / 4 / 430 / 609 | 0 / 8 / 140 / 647 |
| **mid snapped** to the serializer's row (banker's), detours untouched, no ban | 8 | 0 / **5** / 432 / 603 | **2 / 10** / 141 / 640 |
| mid snapped **+ the other adjacent row** as a second channel | 7 | 0 / 4 / 433 / 606 | **2 / 10** / 140 / 643 |
| everything (both rows + 15.24 mm detours + a T-touch ban in `_polyline_clean`) | 16 | **8** / 4 / 439 / 610 | **10 / 12** / 146 / 645 |

Per fixture, the two honest arms:

| fixture | mid snapped | both rows |
|---|---|---|
| adp5052 | WIN cosmetic 33 → 31 | WIN 33 → 31 |
| tps61235 | WIN cosmetic 14 → 13 | WIN |
| tps65263 | WIN cosmetic 29 → 26 | — |
| tps7h4012 | WIN 19 → 18 | WIN eyeball soft 5 → 3 |
| **tps61088** | **LOSS eyeball L 0 → 2** (`wire_over_power_glyph` ×2) | same |
| **lt3045** | **LOSS H 0 → 1** (`wire_through_body`) | — |
| **tps546c23** | **LOSS eyeball H 0 → 1** (`label_over_label`) | LOSS H 0 → 2 |
| tps546c25 | LOSS soft 9 → 10 | same |
| mosfet_gate_drive | — | LOSS cosmetic 4 → 6 |

Cosmetic goes down, the never-declinable tiers go up. Under the repo's own
rule (a per-tier ceiling is the wrong ruler, the LEX tuple is the ruler —
`feedback_a_per_tier_ceiling_fails_on_a_tier_trade`) both arms are regressions.

## 3. Why: the half-grid channel is a free lunch two models disagree about

On tps61088 the route already differs BEFORE any hygiene pass (diag: pre-hygiene
lex control (0,3,5,17) vs mid-snap (0,2,4,18)). The router's clearance model
(`_is_clear` with a 0.3 mm body inset, `_polyline_clean`'s pin tolerance) calls
the SNAPPED row dirty where it called the half-grid row clean — and then takes
a far detour that the scorer likes less than the row the serializer would have
shipped anyway. So the accidental channel lets a "router-dirty, scorer-fine"
row through. Snapping in the router does not make the model honest; it makes
the router refuse the row and pick worse.

Not floating-point noise: on all 8 carriers `q = c / 1.27` is exactly `.5`
and `_snap_grid`, `_snap_grid(round(c, 3))` and the serializer's `_snap` agree
(`scratchpad` probe, §2 of the issue thread).

## 4. Two findings worth more than the fix

* **kicad-cli 10.0.0 does NOT connect a dot-less T.** Hand-built sheets
  (`test_pin_on_wire_interior_oracle_1513` machinery): a foreign wire ENDING on
  a wire's interior leaves R1.1 on `NETA`; only an explicit `(junction …)` at
  the T fuses it; a split X (two collinear segments meeting on the foreign
  wire) does not fuse either. So a different-net T-touch in the geometry is
  NOT a netlist short. The SR-249 `segments_touch_foreign` ban and the
  track-touch toy's "zero touches" invariant are a **legibility** policy (it
  looks connected and is not — the `wire_through_foreign_pin` argument), not
  a fuse guard. A T-touch ban added to `_polyline_clean` re-routes 9 fixtures
  by itself and manufactures 6 LETHAL `wire_over_pin_stub` on lm2662; it is
  the wrong tool and was dropped.
* **The 15 mm detour class is a separate, smaller discrepancy** (0.24 mm,
  deterministic basin). Changing the fan to 15.24 mm on its own was not
  isolated in these arms; it rides inside the "everything" row.

## 5. What ships, and what the decision is

* `tests/test_half_grid_corner_ledger_1531.py` — the 8 carriers pinned
  two-sided (a rise is a regression, a drop must be re-recorded). The class
  cannot grow silently and a real fix announces itself.
* **Decision (needs the owner):** leave `_candidates` alone until the router's
  clearance model and the scorer are reconciled — either the router evaluates
  candidates on the SHIPPED (snapped) geometry with the scorer as its ruler
  (the way `route_off_foreign_tracks` already does with `snap=`), or the
  score-gated hygiene passes get the mid-row choice as a LEVER priced on the
  corpus. The measured arms above are the price list for that decision.

## Traps this paid for

* 🚨 A ban that runs FIRST in a cleanliness check claims every rejection; a
  probe that counts "rejected by the ban" over-attributes. Count decisions
  that FLIP (clean under the old check, dirty under the new), not rejections.
* 🚨 Two censuses launched from one `cd … && … &` line: the `cd` in a
  backgrounded list runs in a subshell, so the second process keeps the
  parent's cwd. Assert the tree inside the script (`kicad_mcp.__path__`).
* ⚠ A pre-serialize "touch" is not a shipped touch — lt3045's geometry T does
  not survive `serialize()`. Ask kicad-cli on the emitted file.

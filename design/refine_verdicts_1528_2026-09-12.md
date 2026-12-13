# SR-1528 — why tps61235's refine accepts zero moves (measured)

Parent SR-1457; follow-up to SR-1453 / PR SR-1507, which sidestepped this case with the
portfolio. Measured on the branch off `main@4184e6ec` (2026-09-12), PCB-only arm
(`build_pcb` at `build_project` parity — `extra_constraints` + `recipe_keepouts`
+ `pour_specs`, intent objective, `intent_anchor_w=0.2`, `intent_loop_gate`,
`refine_seed=0`; the SR-1404 recipe). Probes: `kicad_mcp/scratchpad/probe_1528_*.py`.

## 0. The instrument

`_refine_once` now tallies every proposal it judges into a `Counter` keyed
`"<move kind>:<verdict>"`; `_refine` folds the restarts and the placement report
carries it as `refine.reject_reasons` (by verdict), `refine.verdicts` (by move
kind) and `refine.proposed`, beside the existing `accepted_moves`. Verdicts, in
gate order — only the FIRST failing check is charged:

| verdict | meaning |
|---|---|
| `empty` | the generator produced no move |
| `lex_worse` | a HARD lex tier rose (new overlap / off-board / keepout / constraint) |
| `obj_not_lower` | lex held, the continuous objective did not strictly fall |
| `gap_floor` | objective fell, but the tightest cross-net pad gap dropped below the seed's |
| `overlap_ceil` | objective fell, but total courtyard overlap grew past the seed's |
| `loop_ceil` | objective fell, but hot-loop inductance rose (intent gate) |
| `accepted` | committed |

Reading it is free of side effects: the tally is outside the RNG stream and the
acceptance rule, and all 21 library recipes build **byte-identical** `.kicad_pcb`
files with and without it (`probe_1528_identity.py`, sha256 per fixture).

## 1. The histogram — the guards are NOT what pins tps61235

12 restarts → 600 proposals (every restart stalls at `refine_stall=150`), 0 accepted:

| verdict | n | share |
|---|---|---|
| `lex_worse` | 339 | 56 % |
| `obj_not_lower` | 254 | 42 % |
| `gap_floor` | 7 | 1 % |
| `overlap_ceil` | 0 | |
| `loop_ceil` | 0 | |
| `empty` | 0 | |

by move kind: `shift_toward` 177 lex / 85 obj · `shift_random` 78 / 94 · `rotate`
26 / 49 · `swap` 58 / 26 / 7 gap. The issue named three suspects — the gap floor,
the overlap ceiling, or a flat objective. The first two together reject **7 of
600**. The refine is pinned by the acceptance key itself.

### 1a. `lex_worse` (56 %): the seed is packed against U1 at the step scale

Every `lex_worse` is a **courtyard overlap** (76 of 81 in restart 0; the other 5
are `swap`s that land a part off the tight seed outline). `shift_toward` walks a
companion toward its partner pad — the IC — and the companions sit 0.43–0.70 mm
from U1's courtyard, so a 0.5 mm step (`refine_step_mm`) lands inside it:

```
L1 -> U1 (8x)   C4 -> U1 (6x)   C3 -> U1 (4x)   U1 -> R5/C2/C3/C4 (13x)
R6 -> R1 (5x)   C5 -> R7 (5x)   R1 -> R5/R6 (6x)  ...
```

Half the move set is spent proposing the one thing the cascade already did as
tightly as the step allows.

### 1b. `obj_not_lower` (42 %): the objective is flat and the anchor prices every step uphill

The intent objective is `intent_cost + 0.2 × mean_seed_drift`. A single 0.5 mm
shift of one of 11 movable parts costs exactly `0.2 × 0.5 / 11 = 0.00909` in the
regulariser, and that is the **mode** of the objective deltas — i.e. for most
legal steps `intent_cost` does not move at all (its terms are budget-tiered and
plateau between thresholds). The smallest positive delta, `+0.00398` (C1), is an
intent gain of ~0.005 swallowed by the 0.009 anchor charge. Nothing strictly
lowers the key, so the strict hill-climb sits still.

### 1c. The seed's HARD tier cannot improve: 4 of its 7 anchor violations are unreachable

The seed's lex tuple is **(7, 0, 0, 0)** — seven `relative_anchor_violation`s,
one per recipe companion, all against U1. A move that cleared one would be
accepted regardless of the objective; none does, because:

| companion | pin | `max_dist` | now | courtyard-contact floor (est.) | |
|---|---|---|---|---|---|
| C1 | U1.3 | 1.00 | 2.27 | ~1.32 | **unreachable** |
| C2 | U1.9 | 1.50 | 2.63 | ~1.78 | **unreachable** |
| C3 | U1.9 | 1.50 | 2.45 | ~1.78 | **unreachable** |
| C4 | U1.9 | 1.50 | 4.01 | ~1.78 | **unreachable** |
| C5 | U1.4 | 1.50 | 4.98 | ~0.59 | reachable, but shares the pin with R1 |
| L1 | U1.2 | 2.00 | 3.06 | ~1.64 | reachable |
| R1 | U1.4 | 1.50 | 2.44 | ~0.59 | reachable, but shares the pin with C5 |

(`max_dist` is pad-centre to pad-centre; the floor is the IC pin's inset from its
own courtyard edge plus the companion pad's inset from its courtyard edge — the
closest two non-overlapping courtyards can bring the pads. Estimated along the
easier axis, so the true floors are no lower.) The recipe's budgets for C1–C4
are tighter than the two land patterns allow, so those four HARDs are permanent
and the tier-0 count is stuck at ≥ 4 on every board the placer can emit.

The two `gap_floor` rejections in restart 0 are the interesting ones: both are
`swap`s whose key is **better** — lex `(6, 1, 0, 0)` beats `(7, 0, 0, 0)` because
tier 0 (constraints) outranks tier 1 (overlaps) — i.e. the key would trade an
anchor violation for a courtyard collision. The gap floor (0.86 / 0.41 mm vs the
seed's 1.37 mm) is what stops that. So the one guard that fires is doing its
job; it is not the pin.

## 2. What the A/B says the accepted moves would buy

Relaxing either half of §1b/§1a on this board (same fixture, same seeds):

| arm | accepted | proposed | Lnh (hot loop) | perimeter mm | hot area mm² | within budget | DRC errors (unrouted) |
|---|---|---|---|---|---|---|---|
| shipped | 0 | 600 | 167.91 | 38.25 | 9.288 | 0/7 | 2 clearance |
| `intent_anchor_w=0` | 19 | 1144 | 164.71 | 37.62 | 8.407 | 0/7 | 2 |
| `refine_step_mm=0.25` | 22 | 1152 | 161.87 | 37.30 | 9.288 | 0/7 | 2 |
| both | 61 | 1708 | 156.10 | 36.30 | 8.407 | 0/7 | 2 |
| `hpwl` objective | 48 | 1600 | 185.24 | 40.91 | 9.288 | 1/7 | 2 |

The two DRC errors are U1's own pad-to-pad clearance (pins 1–2, 2–9 at 0.16 mm
against a 0.20 mm rule) — the land pattern, not the placement; every arm carries
them. So a finer step and no anchor buy a 7 % hot-loop-inductance gain and
nothing in legality; the anchor budgets stay unmet in every arm because four of
them cannot be met (§1c).

## 3. Corpus-wide: this is the general shape, not a tps61235 wall

Shipped path, all 21 library recipes (`probe_1528_census.py`):

| recipe | accepted | proposed | movable | lex_worse | obj_not_lower | gap | overlap |
|---|---|---|---|---|---|---|---|
| adp5052 | 26 | 1165 | 34 | 594 | 515 | 30 | 0 |
| ams1117 | 0 | 0 | 0 | – | – | – | – |
| bq25622 | 25 | 1308 | 12 | 576 | 578 | 104 | 25 |
| lm2662 | 0 | 600 | 1 | 457 | 143 | 0 | 0 |
| lmr33630 | 0 | 0 | 0 | – | – | – | – |
| lt3045 | 30 | 1192 | 9 | 755 | 275 | 103 | 29 |
| lt8640 | 4 | 812 | 13 | 495 | 281 | 32 | 0 |
| lt8640s | 26 | 1326 | 13 | 916 | 365 | 19 | 0 |
| ltm4644 | 6 | 830 | 14 | 464 | 351 | 7 | 2 |
| max38641 | 8 | 781 | 7 | 467 | 264 | 42 | 0 |
| mcu_decoupling_congestion | 10 | 830 | 17 | 386 | 397 | 37 | 0 |
| tlv70033 | 0 | 600 | 4 | 512 | 88 | 0 | 0 |
| tps25810 | 4 | 661 | 6 | 455 | 147 | 55 | 0 |
| tps546c23 | 16 | 1219 | 18 | 624 | 540 | 39 | 0 |
| tps546c25 | 60 | 2171 | 23 | 1132 | 952 | 26 | 1 |
| tps56a37 | 18 | 1537 | 12 | 752 | 710 | 53 | 4 |
| tps59124 | 0 | 600 | 9 | 200 | 400 | 0 | 0 |
| tps61088 | 20 | 1168 | 14 | 826 | 296 | 20 | 6 |
| **tps61235** | **0** | 600 | 11 | 339 | 254 | 7 | 0 |
| tps65263 | 89 | 2112 | 31 | 1080 | 896 | 36 | 11 |
| tps7h4012 | 32 | 1407 | 15 | 834 | 521 | 15 | 5 |

`loop_ceil` and `empty` are zero everywhere. Six recipes accept nothing: two have
no move set (ams1117, lmr33630 — the SR-1453 "empty" case), and four (lm2662,
tlv70033, tps59124, tps61235) stall the same way tps61235 does — `lex_worse` +
`obj_not_lower` ≥ 98 % of proposals, guards ≤ 2 %. On the boards that do accept,
the guards reject 1–8 % and the key rejects the rest. Nowhere is a guard the
majority reason.

## 4. Decision

**Not a gate bug; documented, not tuned.** The three guards are correct and
nearly idle. What pins tps61235 is (a) a 0.5 mm step against 0.4–0.7 mm of
courtyard clearance to the IC, and (b) a plateau objective whose seed-anchor
regulariser is the only term that responds to a single step — with (c) a HARD
tier that can never improve because the recipe's pad-distance budgets for C1–C4
are below the courtyard-contact floor.

Changing (a) or (b) is a corpus-wide default change (every recipe's refine
would move) for a 7 % gain on one board and no legality change, and it would not
touch (c). That is the SR-1404 "anchor budget" trade again, a decision for its own
lane, not this one. The portfolio (SR-1453) is the right tool for exactly this
board: it perturbs at 1 mm, re-legalises, and lets DRC and the router judge —
which is how it found the 4 → 0 DRC placement the refine could never propose.

Two things the histogram now makes visible for later lanes:

- the recipe budgets that no land pattern can meet (§1c) — a calibration defect
  in `tps61235.json`'s `max_dist`s, worth its own check across the library;
- a lex key that ranks an anchor violation above a courtyard collision, so a
  swap that trades one for the other reads as an improvement and only the gap
  floor stands in the way (§1c, the two `gap_floor` swaps).

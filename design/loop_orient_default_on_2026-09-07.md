# SR-1511 — should `loop_orient_trial` ship default-ON?

Measured on `feat/1511-…` (= `main@c160c170` + SR-1404's PR SR-1510). Every number
carries the command that produced it. This is the decision SR-1404 deliberately
did **not** take: it shipped the trial opt-in because default-on is a
corpus-wide placement change, and said the flip needs the gold corpus,
routability and cost before anyone takes it.

## 0. What the trial does, in one paragraph

For each hot-loop decoupler in turn, force each of its three other grid
rotations, **re-place the whole board**, and keep the rotation only when the
finished hot loop is strictly better (area down, perimeter not up, pin→cap run
within 1 %). SR-1404 established that no seed-time rule can do this — the row
packer, `rank_wrap_overflow`, the legalizer and the intent refine all move the
cap after the angle is chosen, and three seed-time objectives each made the
board worse.

## 1. It is a TRADE, not a free win

```bash
cd kicad_mcp
PYTHONPATH=. .venv/bin/python scripts/probe_1511_default_on.py
# 21 graded, 0 failed, 9 moved.
```

Both arms of every library recipe, scored on the metrics the **gold corpus**
grades, not just the trial's own objective:

| recipe | hot-loop area | side agreement | mean slack | cost |
|---|---|---|---|---|
| `tps546c25` ⚠ | +48.4 % | 0.525 → 0.475 (-0.0500) | -2.0 % | 11.0x |
| `tps65263` ⚠ | +33.4 % | 0.6111 → 0.5185 (-0.0926) | -2.8 % | 10.0x |
| `lt8640s` | +32.0 % | 0.4375 → 0.5625 (+0.1250) | -3.8 % | 11.7x |
| `lt8640` | +25.6 % | 0.55 → 0.55 (+0.0000) | -0.9 % | 13.8x |
| `mcu_decoupling_congestion` | +24.9 % | 0.5 → 0.5 (+0.0000) | -9.1 % | 47.0x |
| `tps56a37` | +11.6 % | 0.7143 → 0.7143 (+0.0000) | +0.2 % | 8.1x |
| `tps7h4012` ⚠ | +9.6 % | 0.3889 → 0.3333 (-0.0556) | -8.3 % | 8.9x |
| `tps25810` ⚠ | +2.6 % | 1.0 → 0.9 (-0.1000) | -9.0 % | 6.9x |
| `adp5052` ⚠ | +0.2 % | 0.7576 → 0.7273 (-0.0303) | +17.9 % | 13.9x |

⚠ = side agreement falls.

* **Side agreement drops on 5 of the 9 boards that move** — `tps25810` −0.100,
  `tps65263` −0.093, `tps7h4012` −0.056, `tps546c25` −0.050, `adp5052` −0.030.
  That is the failure mode SR-1404's earlier attempt hit (companions walking off
  their datasheet edge) and it has NOT gone away; the trial merely pays it more
  cheaply, and buys much more with it.
* **Proximity slack mostly IMPROVES** — tighter on 7 of 9, up to −9.1 %. The one
  bad outlier is `adp5052`, +17.9 % looser.
* `lt8640s` is the counter-example that stops this being a simple story: it
  gains 32.0 % area **and** +0.125 side agreement **and** 3.8 % tighter slack.

### `adp5052` is the board that should not take it

+0.2 % area — nothing — for −0.030 side agreement and **+17.9 % slack**, at
13.9x cost. It is the clearest argument for a per-board opt-in over a global
default.

## 2. Cost: 10.9x

Total placement wall clock across the 21 recipes: **18.5 s → 202.7 s
(10.94x)**. The trial is `1 + 3N` placements for `N` eligible
companions, so it lands entirely on the boards with the most hot-loop
decouplers: `mcu_decoupling_congestion` is **47x** (12 loop caps), `adp5052`
13.9x, `lt8640` 13.8x. A board with no hot-loop companions pays nothing.

## 3. Method notes that changed the numbers

* **`SideFidelity.score` is a raw count, not a ratio.** The figure the gold
  gates pin as a floor is `agreement` (= `score / max_score`) — the 0.93 → 0.875
  in SR-1404's record. `PlacementFidelity` has no `.score` at all; its reducible
  looseness is `mean_slack_mm`. Reporting the wrong field makes the whole table
  meaningless, and the first version of this probe did exactly that.
* **A materiality floor is mandatory here.** The first run flagged `tps56a37` as
  a fidelity regression on a **0.0041 mm** slack delta (0.2 % of a 1.95 mm base).
  The comparison now carries explicit floors — side > 1e-4, slack > 2 % — and
  reports the raw deltas so the reader can judge.
* ⚠ **These absolute side numbers are not the gates' numbers.** The gold tests
  pass an explicit `side_map`; this harness does not, so e.g. `bq25622` reads
  0.8125 here against 0.93 in SR-1404's record. **The deltas are the evidence; the
  absolute values are not comparable to a pinned floor.** Whether a floor
  actually breaks is §4's job.

## 4. Routability: net-neutral, but not free

```bash
PYTHONPATH=. .venv/bin/python scripts/probe_1511_routability.py
# 9 graded with KRT, 0 failed.
```

`design/side_hint_reliability_gate_2026-07-17.md` and SR-65 are the standing
warning that a placement-score win can be **FR-negative**. KRT
`diagnose_routability` answers it directly on the 9 boards the trial moves:
`n_placement_bound` counts nets whose pad is boxed in by its neighbours — the
failures only the placer can fix. Probed at 0.20 mm, the FR-equivalent
clearance (KRT under-blocks fine-pitch corridors at the board Default and
disagrees with FR — Phase 19 S1).

| recipe | area | side Δ | placement-bound | failed |
|---|---|---|---|---|
| `tps546c25` | +48.4 % | -0.0500 | 7 → 6 ✓ | 9 → 9 |
| `tps65263` | +33.4 % | -0.0926 | 1 → 2 ⚠ | 6 → 7 |
| `lt8640s` | +32.0 % | +0.1250 | 0 → 0 | 2 → 2 |
| `lt8640` | +25.6 % | +0.0000 | 0 → 0 | 1 → 0 |
| `mcu_decoupling_congestion` | +24.9 % | +0.0000 | 0 → 0 | 1 → 1 |
| `tps56a37` | +11.6 % | +0.0000 | 0 → 0 | 1 → 1 |
| `tps7h4012` | +9.6 % | -0.0556 | 0 → 0 | 0 → 0 |
| `tps25810` | +2.6 % | -0.1000 | 0 → 0 | 0 → 0 |
| `adp5052` | +0.2 % | -0.0303 | 1 → 1 | 5 → 6 |

**Seven unchanged, one better, one worse.** So the SR-65 fear does not generalise
— but `tps65263` does pick up a placement-bound net (and a broader failure),
which makes it the clearest trade board: +33.4 % area paid for with side
fidelity **and** routability.

### The two proxies disagree, and that matters for the decision

`tps546c25` is the biggest area win in the corpus (+48.4 %). Its **side
agreement falls** (−0.050) while its **actual routability improves** (7 → 6
placement-bound). Side agreement grades conformance to the datasheet *figure*;
`placement_bound` grades whether a net can escape at all. On this board they
point opposite ways, so side agreement alone is not a sound veto — a board can
drift off the figure and route better for it.

⚠ KRT 0.15.11 (`~/.local/opt/KiCadRoutingTools`). KRT gates are
version-dependent, so the absolute counts would move on another install; both
arms here run on the same one, so the **deltas** are the evidence.

## 4b. A pinned floor DOES break — `tps25810`

`tests/test_side_fidelity.py` pins exactly three side-fidelity floors. Scored
with the tests' own golden side maps (which is what makes these numbers
comparable to the pinned values — §1's probe passes no `side_map`, so its
absolutes are not):

```bash
PYTHONPATH=. .venv/bin/python scripts/probe_1511_floor_check.py
```

| board | floor | trial OFF | trial ON | |
|---|---|---|---|---|
| `bq25622` | ≥ 0.93 | 0.8125 | 0.8125 | board does not move |
| `tps61235` | ≥ 0.92 | 0.8571 | 0.8571 | board does not move |
| **`tps25810`** | **≥ 1.0** | **1.0** (5.0/5.0) | **0.9** (4.5/5.0) | **BREAKS** |

**`tps25810`'s floor is the strictest in the corpus (100 % — every group on its
figure side) and it is one of the 9 boards the trial moves.** Turned on, a
companion slides to an adjacent octant and the gate fails.

Two honesty notes on this table:

* For `tps25810` the comparison is sound: the OFF arm reproduces the pinned
  value **exactly** (1.0 = 5.0/5.0), so the harness is measuring the same thing
  the gate does on that board.
* For `bq25622` and `tps61235` it is **not** — this harness's `build_pcb` path
  reads 0.8125 / 0.8571 against pinned floors of 0.93 / 0.92, i.e. it does not
  reproduce the gate's board (the gate builds through `build_project`). Nothing
  can be concluded from those two rows about the gate's verdict. What *can* be
  concluded is that **neither board moves**, so the trial cannot change it
  either way.

This is the decisive result for the decision: default-ON is not merely "worse on
some soft metric", it **fails a committed gate**.


## 5. Recommendation

**Do not flip the global default** — it breaks `tps25810`'s pinned
side-fidelity floor (§4b). Ship it as a **per-recipe opt-in** instead
— the same shape SR-1372's `rank_wrap` already uses, where a recipe asks for the
behaviour it wants and cannot change how another IC's board is placed.

Reading the three axes together:

| verdict | recipes | why |
|---|---|---|
| **take it** | `lt8640s`, `lt8640`, `mcu_decoupling_congestion`, `tps56a37` | 11.6–32.0 % area, side agreement flat or better, routability flat |
| **take it** | `tps546c25` | +48.4 % area and routability *better*; only the side proxy dissents |
| **judgement** | `tps65263`, `tps7h4012` | real area (+33.4 / +9.6 %) paid for in side fidelity, and `tps65263` in routability too |
| **do not** | `tps25810`, `adp5052` | `adp5052` gains **0.2 %** area for −0.030 side, +17.9 % slack and 13.9x cost; `tps25810` pays −0.100 side for +2.6 % |

A global default would take `adp5052`'s trade to get `lt8640s`'s win. A
per-recipe flag takes the five clean wins, leaves the two judgement calls to
whoever owns those recipes, and costs the other 12 boards nothing at all.

The **10.9x** cost is a second, independent reason: it is paid per board with
hot-loop companions whether or not the trial finds anything, and 12 of 21
recipes gain nothing from paying it.

---

## 6. What shipped

A **per-recipe** opt-in, the same shape SR-1372's `rank_wrap` already uses:

    LayoutRecipe.loop_orient_trial  ->  Constraint.loop_orient
                                    ->  _RelAnchor.loop_orient
                                    ->  _loop_orient_requested(cfg, constraints, …)

`BoardPlacerConfig.loop_orient_trial` remains as the board-wide switch for a
caller who wants it everywhere; the placer engages when **either** asks.
`constraints` is per-IC, so a recipe's choice cannot change how another IC's
board is placed.

Enabled on the five clean wins, each with its measured reason recorded in the
recipe's own `_loop_orient_trial` note:

| recipe | why it opts in |
|---|---|
| `lt8640s` | +32.0 % area **and** +0.125 side agreement **and** tighter slack |
| `tps546c25` | +48.4 % area, placement-bound 7 → 6 (**routability better**) |
| `lt8640` | +25.6 % area, side flat, KRT residue 1 → 0 |
| `mcu_decoupling_congestion` | +24.9 % area, side flat, 9.1 % tighter slack |
| `tps56a37` | +11.6 % area, −2.1 % perimeter, side flat — SR-1404's own fixture |

Left **off**: `tps25810` and `adp5052` (lose on every axis; `tps25810` breaks its
floor), `tps65263` and `tps7h4012` (real area bought with side fidelity, and
`tps65263` with routability too — a judgement for whoever owns those recipes).

### Verified

```bash
PYTHONPATH=. .venv/bin/python scripts/probe_1511_per_recipe_check.py  # 21/21 OK
PYTHONPATH=. .venv/bin/python scripts/probe_1511_floor_check.py      # tps25810 OFF 1.0 PASS
```

* **21 of 21** recipes match expectation: the five opted-in reproduce the
  trial's numbers exactly, the other sixteen are byte-identical to no-trial.
* `tps25810`'s pinned `>= 1.0` floor is **PASS** under the shipped config —
  the board is not opted in, so it is untouched.

### A bug the per-recipe path exposed

`_loop_orient_search` takes its own baseline placement by re-entering
`place_board` with `loop_orient_trial` cleared. That was a sufficient recursion
guard while the flag was the only way in; it is **not** once a per-recipe
opt-in lives on the ANCHORS, which the inner call re-reads — the baseline
recursed until `RecursionError`. The guard is now `loop_orient_force is None`:
the search sets it to `{}` for its baseline and to the forced rotations for a
candidate, so not-None means "already inside a trial". The `None` / `{}`
distinction is load-bearing and is commented as such at both ends.

## 7. Traps this lane paid for

* **`SideFidelity.score` is a raw count.** The pinned floor is `agreement`
  (`score / max_score`); `PlacementFidelity` has no `.score` at all. The first
  version of the probe reported the wrong field on both and the table was
  meaningless — it read `5.0` and `nan`.
* **A near-tie needs a materiality floor.** The first run called `tps56a37` a
  fidelity regression on a **0.0041 mm** slack delta (0.2 %). Floors are now
  explicit (side > 1e-4, slack > 2 %) and the raw deltas are printed.
* **A harness that does not reproduce the gate's board cannot judge its floor.**
  This probe's `build_pcb` path reads `bq25622` 0.8125 against a pinned 0.93 —
  it is not the gate's board. It happens to reproduce `tps25810`'s OFF arm
  exactly (1.0 = 5.0/5.0), which is the only reason §4b's verdict is sound.
  Deltas are portable; absolutes are not.
* **The two fidelity proxies can disagree.** On `tps546c25` side agreement falls
  while `placement_bound` improves. Side agreement grades conformance to the
  datasheet *figure*; `placement_bound` grades whether a net can escape. Neither
  is a sufficient veto alone.
* ⚠ **`pkill -f <test file>` kills every run that lists that file.** Stopping a
  standalone `test_side_fidelity.py` run also killed the 4-hour default-ON gate
  run, whose argv named the same file — three failure names lost. Target a
  process group, not a filename.

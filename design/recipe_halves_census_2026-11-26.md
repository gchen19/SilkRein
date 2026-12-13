# A recipe's two levers, scored apart and against the nuisance spread — 2026-11-26

**Issue:** SR-1488 item 2 (item 1 = SR-1489, `recipes/halves.py`). **Measured on**
`main@b05c2287`. **Raw data:** `design/recipe_halves_census_2026-11-26.json`
(every board's three metrics, per arm, per member). To re-print the table, run this from `kicad_mcp/`:

    PYTHONPATH=$PWD .venv/bin/python scripts/recipe_margin_census.py --report \
        --out-dir ../design/recipe_halves_census_2026-11-26.json

## Why the method changed

SR-1362's census (`recipe_margin_census_2026-08-31.md`) built one board per arm.
SR-1720 then showed that spacing knobs a designer would call equivalent move a board
by more than any placement lever. The SR-1488 triage comment asked for each half to be
scored over a `nuisance_members(k=8)` ensemble, with a null control. This census does that.

* **Four arms** per recipe: `bare` (no recipe, the shipped `infer_decouples`
  default), `placement` and `copper` (`split_recipe`), and `full`. `both` fields
  (`hot_loop`, `wide_nets`, `electricals`, …) ride in both split arms, so the two
  margins overlap and **do not sum** to the full margin.
* **k = 8 nuisance members** per arm (`place_nuisance.nuisance_members(8)`).
  Member 0 is the shipped config. The arms are paired on the member.
* Every board is graded against the **same bound full recipe**
  (`grade_recipe_compliance`). Three axes: placement inductance (common
  return), raw inductance (real return), and loop area. Δ is the % reduction vs the
  reference arm, so **+ means the scored arm is better**.
* **Null control, per arm.** The arm against itself at the next member. The band
  for a comparison is the wider of its two arms' max |Δ|. One measured detail forced this.
  On lt8640, the bare board is **identical under every nuisance member** while the
  recipe arms move, so a bare-only null would be 0 and would certify any consistent
  0.1 % delta.
* **Verdict.** `W`/`L` only when **all 8 paired members agree on the sign AND the
  median clears the band**. Otherwise `~`.
* 672 builds (`schematic=False`), 6 processes, about 85 min on a box at load ~90.

## Result — 18 measured (4 of them N/A), 3 harness failures, 1 row meets the demotion bar

Each cell is median Δ % [lo, hi] ±band verdict.

**placement half vs bare (the placement lever against inference)**

```
recipe                     placement                     raw                          area
adp5052                    +46.2 [+41.6,+47.9] ±10.6 W   +39.0 [+37.2,+41.8] ±11.3 W   +25.9 [ +23.4, +28.5] ±  9.1 W
lm2662                     +54.9 [+49.4,+59.8] ±15.9 W   +54.9 [+49.4,+59.8] ±15.9 W   -
lmr33630                   +43.5 [+38.0,+49.3] ±18.6 W   +22.6 [+15.6,+29.6] ±16.5 W    -4.6 [ -10.9,  +4.4] ± 15.8 ~
lt8640                     +17.3 [ +6.7,+19.4] ±14.1 W    +6.5 [ -4.4,+12.7] ±20.9 ~   +68.8 [ +62.7, +72.3] ± 23.5 W
lt8640s                    +51.2 [+38.9,+57.1] ±36.8 W   +35.2 [+30.8,+42.8] ±15.3 W   +53.3 [ +50.7, +63.8] ± 30.7 W
max38641                   +47.8 [+47.3,+54.1] ±14.8 W   +23.2 [+22.9,+29.7] ± 9.7 W   +86.9 [ +81.0, +92.8] ±163.6 ~
mcu_decoupling_congestion  +40.7 [+31.6,+48.9] ±25.2 W   +20.3 [ +8.6,+30.6] ±23.8 ~   +16.6 [  +3.2, +29.3] ± 27.0 ~
tps546c23                  -29.4 [-119, -19.3] ±56.7 ~   +12.7 [-58.0,+16.1] ±70.8 ~   +38.2 [-140.3, +41.0] ±273.3 ~
tps546c25                  +31.2 [+23.4,+34.4] ±13.2 W   +14.1 [ +6.8,+20.0] ±15.0 ~   +52.8 [ +45.2, +57.1] ± 29.8 W
tps56a37                   +34.5 [+28.5,+48.5] ±47.6 ~   +18.8 [ +8.6,+25.0] ±22.4 ~   +27.7 [  -3.3, +50.8] ± 80.0 ~
tps59124                   +35.1 [+11.7,+40.3] ±25.6 W   +35.1 [+11.7,+40.3] ±25.6 W   -
tps61088                   +11.5 [+10.0,+12.4] ± 3.4 W   +19.1 [+17.6,+19.4] ± 4.2 W   +62.8 [ +60.6, +63.1] ±  6.8 W
tps65263                   -24.9 [-27.1,-18.8] ± 8.2 L   -52.3 [-54.9,-45.3] ± 8.8 L   -23.3 [ -27.5, -16.0] ±  8.7 L
tps7h4012                  +38.7 [+34.3,+41.4] ±10.9 W    +5.1 [ -0.4, +8.7] ± 9.0 ~   -41.5 [ -47.0, -36.3] ±  7.0 L
```

**copper half vs bare:** `+0.0 [+0.0, +0.0]` on **every axis of every row**, with
the copper arm equal to bare to 1e-9 on all 8 members of all 18 rows. See finding 1.

**full vs placement half (what the copper earns on top of the placement half; raw only, since placement and area are 0 by construction)**

```
tps7h4012 +63.9 ±12.7 W   mcu_decoupling_congestion +56.3 ±27.9 W   tps61088 +53.7 ±4.2 W
tps65263  +50.7 ± 8.8 W   lmr33630 +35.3 ±31.9 W                    adp5052  -33.4 [-51.4,-3.2] ±25.7 L
within noise: tps56a37 +26.5, max38641 +24.4, lt8640s +6.0, tps546c23 -0.4,
              tps546c25 -12.2, lt8640 -16.1; lm2662 / tps59124 0.0 (both arms on the fallback return)
```

**full vs bare** is in the JSON / `--report`. Standouts: tps7h4012 raw +65.5 W,
mcu_decoupling_congestion raw +65.2 W, tps61088 raw +62.4 W, tps65263 raw +24.9 W
but placement −24.9 L / area −23.3 L.

**N/A, not zero-margin:** `ams1117`, `lt3045`, `tlv70033` and **`ltm4644`** all
declare no `hot_loop`, so all three axes are structurally 0 on every arm. The tool
prints `n/a — hot_loop: null (not zero-margin)` for these rows (SR-1362's footnote, now
in the output). ltm4644 is new. It raised `MultiUnitEmissionError` in SR-1362 and
builds now with `schematic=False`.

**Harness failures (unchanged from SR-1362):** `bq25622`, `tps25810` and `tps61235`
need land patterns that their own test modules seed. None of them is a recipe defect.

## Findings

### 1. On its own, the copper half is inert. The levers are not separable (SR-2991)

The copper arm builds **the bare board**: same footprint positions, one zone, **0
vias** (tps61088 member 0: full has 2 zones and 5 vias). The recipe's return and
stitching vias are stamped per **bound companion**, and `companions` is placement. A
lone pour does not move any of the three axes. The copper lever exists only
conditioned on the placement half. So "copper vs bare" is a measured 0, and the
comparison that sees what copper earns is **full vs placement**.

### 2. Most of SR-1362's single-build verdicts do not survive the spread

* **tps546c23** (SR-1362: placement −27.6 %): still −29.4 % median, but member spread
  is [−119, −19] and the band ±56.7. **Within noise.** SR-1362 had read this as a bug hunt.
* **tps56a37** (SR-1362: −24.0 %): now **+34.5 %** median, within its ±47.6 band.
  The SR-1362 loss did not reproduce.
* **adp5052** (SR-1362: placement −8.9 %, raw +16.5 %, the motivating case for this
  issue): the opposite now. Placement half +46.2 % W on every axis, and the copper on
  top of it **costs** raw −33.4 % L. SR-1362's "its whole advantage is the pours and stitching" is not
  what the ensemble says on today's main.
* **tps65263** (SR-1362: placement +5.8 %): now the one consistent loser, see 3.

### 3. One row meets item 3's bar, and auto-dropping it would be wrong (SR-2990)

`tps65263`'s placement half loses on all three axes, with all 8 members agreeing and
every median outside its band: −24.9 ±8.2, −52.3 ±8.8, −23.3 ±8.7. That is the only
`demote_placement=True` row. However, demoting it leaves the copper arm, which is the
bare board (finding 1). Doing that would throw away the full recipe's raw-loop win: full beats
copper-only by +24.9 % ±8.7 W on raw, and all of it is copper conditioned on the placement
half (+50.7 % ±8.8). This is filed as a bug hunt (SR-2990), as SR-1362's note prescribed for
recipes losing to inference.

**So item 3 (auto-drop a losing placement half) is NOT built.** The census reports
`demote_placement` per row, which is the flag item 3 asked for. An automatic drop
needs SR-2991's decision first, because under the current split the half it would keep does nothing.

### 4. Where placement wins, it is mostly beyond noise

Of the 14 loop-bearing rows, 11 have the placement half winning beyond noise on the
placement axis. The exceptions are tps546c23 and tps56a37, whose bands are 47-57 %, and
tps65263, which loses. tps7h4012's placement half packs the pin→cap run (+38.7 W) but
**enlarges** the loop area (−41.5 L). That is SR-1319's stretch pattern, recorded here rather
than filed.

## Honest limits

* The ensemble is the SR-1720 recipe-path knobs (`cluster_gap_mm`,
  `rel_anchor_gap_mm`, `grid_mm`). The bare path barely responds to them (lt8640
  bare is identical across members), so the band is mostly the recipe arms'
  own spread. That is why the per-arm null exists.
* The three axes are hot-loop metrics. A recipe's pours are not otherwise scored.
  That is SR-1362 limit 3, and it is also why "copper vs bare = 0" means "inert on the
  loop", not "inert".
* The verdict is deliberately conservative: unanimous sign plus a median beyond the max
  null |Δ|. A `~` means "not shown". It does not mean "no effect".

## Follow-up, 2026-11-27: SR-2990 was a binding bug, not a lost lever

The tps65263 loss in finding 3 came from the binding. The placer and
`infer_decouples` were not at fault. All three `PVINn` input-decouple roles
resolve to the one VIN net. The binder anchored every one of them to the net's
first pin (29, the top edge), and each fanned out to all three caps. The compiler
keeps the first spec per part, so C4/C5/C6 were all CH1's caps, hinted `E`, and
the grader measured all three against pin 29. The recipe data was also wrong:
PVIN1 was hinted `E` and PVIN2 `W`, but their pins sit on the N and S edges.
On member 0 the input caps landed 8.8 / 6.9 / 5.2 mm from a 1.0 mm budget.

The fix gives each `PVINn` spec its own cap, anchored at its own `pin_map` pin
(`binder._shared_net_slots` / `preferred=`). PVIN1 is now hinted `N` and PVIN2
`S`. A re-run of this census on that branch (k=8, `--jobs 1`):

```
placement_vs_bare  plac +41.0 [+39.0,+43.2] ±9.6 W  raw +22.6 [+20.9,+26.3] ±9.9 W   area +50.6 [+48.1,+53.0] ±9.5 W
full_vs_bare       plac +41.0 [+39.0,+43.2] ±9.6 W  raw +66.5 [+65.4,+68.4] ±11.3 W  area +50.6 [+48.1,+53.0] ±9.5 W
full_vs_placement  raw  +57.0 [+55.7,+57.1] ±11.3 W                     demote_placement=False
```

The bound recipe is the grading ruler, so the bare arm is re-graded too: CH2's
and CH3's caps are now measured to pins 12 and 13. The JSON above is left as
measured on `b05c2287`.

**Why 2026-08-31 read +5.8 %.** That single build used the same broken binding.
A bisect of the full arm's member-0 placement inductance (129.0 → 146.4 nH)
lands on `35ed830e` (SR-2062, the post-snap courtyard step-back). That commit is a
correct DRC fix: it moved the mis-hinted caps out by one grid step. Over the same
window the bare arm drifted 136.9 → 117.3 nH. Neither change is a regression to
undo. The input caps were never near their pins.

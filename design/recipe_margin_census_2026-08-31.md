# What the hand-written layout recipes still buy — corpus census, 2026-08-31

**Issue:** SR-1362. **Measured on** `main@49e2e241` (i.e. after SR-1351, so the return
path is priced honestly). Raw data: `scratchpad/probe_1362_corpus.{py,json}`.

SR-1362 asked whether the part-specific recipes still earn ~100 lines of
transcribed datasheet each, now that `infer_decouples` (SR-1230, default on) snaps
bypass caps generically. It was filed off **one** part. This is the corpus.

## Method

Every library recipe with a same-name spec fixture (21 of 32) is built twice —
`layout_recipes=[name]` vs no recipe at all, both on the **shipped** default —
and the two boards are graded against the same bound recipe. Three axes, chosen
because each is like-for-like:

| axis | what it isolates |
|---|---|
| `hot_loop_placement_inductance_nh` | both arms normalised at one common return ⇒ **placement only** |
| `hot_loop_inductance_nh` | since SR-1351 prices the real return ⇒ placement **+ copper** |
| `hot_loop_area_mm2` | return-free by construction |

Read the raw axis against the placement axis: the gap between them is what the
recipe's **pours and stitching** buy, as distinct from where it puts parts.

## Result — 17 measured, 3 N/A, 4 harness failures

```
recipe                      placement      raw      area  hot  beats
tps546c23                       -27.6    -16.2     +39.8    2  False
tps56a37                        -24.0    -11.9    -122.2    2  False
adp5052                          -8.9    +16.5     -14.0    6  False
tps65263                         +5.8    +17.7     +13.2    3   True
tps546c25                       +21.4     +5.8      -3.6    4  False
tps61088                        +22.5    +35.0     +69.7    2   True
lt8640s                         +28.6    +18.0     +22.8    3   True
tps7h4012                       +32.7    +20.1     -46.3    3  False
tps59124                        +36.6    +36.6      +0.0    1  False
lt8640                          +41.5    +36.3     +73.2    3   True
lmr33630                        +41.9    +45.6     -20.0    2  False
max38641                        +47.3    +49.0     +81.0    1   True
lm2662                          +56.2    +56.2      +0.0    1  False
mcu_decoupling_congestion       +61.3    +57.4     +53.0   12   True
```

## Three findings, in order of how much they change the question

### 1. The zero rows are N/A, not "buys nothing"

`ams1117`, `lt3045` and `tlv70033` score **+0.0 % on every axis** and have
`hot_companions = 0`. That is not a verdict on the recipe: all three declare
**`hot_loop: null`** in their JSON. They are LDOs — no commutation loop to grade
— so `hot_loop_inductance_nh` is structurally 0 on *both* arms and the comparison
is vacuous. They still carry 2, 5 and 3 companions respectively, plus pours and
proximity budgets that these three axes do not measure.

**So a third of the "no margin" rows are a measurement gap, not a redundant
recipe.** Any deletion pass that reads the table without this footnote deletes
three LDO recipes for scoring 0 on a metric that does not apply to them.

### 2. Six of seventeen do not beat the generic default on placement — and two lose badly

`tps546c23` (**−27.6 %**) and `tps56a37` (**−24.0 %**) place their hot-loop caps
*worse* than netlist inference does, on the recipe's own headline quantity.
`tps56a37` is also −122 % on loop area. These are not close calls, and they are
the direct corpus-scale confirmation of what SR-1319 found on one part.

This is the real answer to SR-1362 as filed: it is not that every recipe's margin
halved, it is that **the distribution is wide and its bottom is negative**.
Eleven recipes still win clearly (up to +61 %); a handful are actively harmful on
placement.

### 3. Placement and copper earn very differently — `adp5052` is the clean case

`adp5052`: placement **−8.9 %**, area **−14.0 %**, raw **+16.5 %**. Its part
positions are worse than generic inference and its enclosed loop is larger, yet
it still wins the raw loop — because the raw axis prices the return path and the
recipe declares pours and stitching that the bare board has none of.

`tps546c25` shows the mirror image (placement +21.4 %, raw only +5.8 %): good
placement, copper contributing little.

A recipe is therefore not one lever. It is at least two — **where parts go** and
**what copper is declared** — and they are not earning together. "Which levers
still earn their complexity?" has a sharper answer than the issue assumed: for
several parts, the copper half does and the placement half does not.

## Honest limits of this census

* **4 of 21 did not build**, and none of it is a recipe defect:
  `bq25622` (`WQFN-HR18__RYK_TEX`), `tps25810` (`RVC0020A`) and `tps61235`
  (`RWL0009A`) need land patterns their own test modules seed but which do not
  live in the fixture's `footprints/` dir; `ltm4644` raises
  `MultiUnitEmissionError`. The probe seeds each fixture's own `*.kicad_mod`,
  which recovered 5 of the original 9 failures. The remaining 4 want either a
  shared seeding helper or a per-fixture map.
* `tps59124` and `lm2662` grade `assumed/assumed` — both arms fall through to the
  last-resort constant, so only their **placement** column is meaningful.
* `beats_baseline` also requires `pours_improved`, so a `False` there is not the
  same as "loses on the loop" — read the columns, not the flag.
* One fixture per recipe, one build each. This ranks; it does not establish
  significance for any single row.

## What this does NOT decide

Whether to delete anything. The census says where to look:

1. `tps546c23` and `tps56a37` — a recipe losing 20-28 % to generic inference on
   its own headline metric is a **bug hunt**, not a deletion candidate, until
   somebody reads the two boards. (SR-1319's version of this turned out to be the
   generic build *stretching*, not packing — check that first.)
2. `adp5052` and `tps546c25` — measure the halves separately before judging
   either. The tools exist: the raw-minus-placement gap already isolates copper.
3. The three LDOs — grade them on something that applies (companion proximity,
   pour presence) before concluding anything.

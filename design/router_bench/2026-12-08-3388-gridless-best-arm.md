# SR-3388: GridLess as a `best` arm, the all-arms-errored order, and a Trouting plane-layers ask (2026-12-08)

**Questions.**

1. Does adding GridLess to `best` change any pick on the 10-board corpus or solar_charger, under the current `select_best` (the SR-3323 plane veto, the SR-3324 headroom)? Is any change for the worse?
2. When every arm has DRC errors, `best` ranks by unconnected count first. Should shorts, or the error count, outrank it?
3. Does upstream Trouting now have a plane-layer or keep-off option past our pin `f8c9a95`? What would we ask for?

**Answers.**

- **GridLess changes two corpus picks, both on tie-breakers, and neither is worse under the key.**
  - lm2662: FR → GridLess. Both are 0u/0e with 2 vias; GridLess has 20.29 mm of track against 23.00.
  - tps25810: Trouting → GridLess. Both are 0u/0e; GridLess has 5 vias against 6, but 36.76 mm of track against 21.05 (+75 %). The key ranks vias above track, so this counts as a win. Whether it is one is debatable.
  - No pick changes on unconnected count or DRC errors on any board.
- **solar_charger keeps Trouting.** Every arm there is vetoed: Trouting by its 7 plane segments, the others by DRC errors. In that tier Trouting's 0u beats GridLess's 5u.
- **One pick is worse: solar_charger when Trouting is missing.** That covers a box without Trouting installed, or a run that timed out (it did at 900 s on 12-06, before the shim). Then GridLess's 5u / 288e, with **10 shorts**, beats KRT's 14u / 81e, which has none.
- **Decision 1: GridLess stays out of `DEFAULT_BEST_ARMS`.** Callers can still opt in with `best_arms`.
  - What it would add is two tie-breaks on 5- and 6-via boards.
  - What it would cost:
    - wall time: 0-104 s on the corpus, 469 s on solar_charger (loaded box);
    - the one measured bad pick above.
  - It clears the bar `known_engines` documents (a winning board with zero net-new errors). That bar is necessary, not sufficient, and the comment on `DEFAULT_BEST_ARMS` now says so.
- **Decision 2: the order in the all-errored tier stays `(unconnected, errors, …)`. No code change.**
  - **Errors first is wrong by the data.** On solar_charger without Trouting it picks FR's 121u / 16e: a board with 121 open connections.
  - **Shorts first fixes the one measured bad case** (it picks KRT) and changes no other pick. It is still not clearly right.
    - It is lexicographic, so one short would lose to any number of opens. A board with 1 short and 0 opens would lose to one with 40 opens and 0 shorts, and that is the wrong call.
    - It rests on one case, and that case only arises with an arm that is not in the defaults.
    - With GridLess out of the defaults, no default arm has ever produced a short on these boards (FR, KRT, Trouting: 0 in every row), so the tier order has no default consequence to fix.
  - Revisit it if an arm that shorts joins the defaults. Weighing shorts against opens is the open question.
- **Upstream Trouting has not moved.** `main` is `f8c9a95` (tag v0.4.9, 2026-12-05), which is our pin. The other two branches (`pour-fixes`, `windows`) are older. There is still no option that names the plane layers or keeps tracks off a layer.
  - The only knob is `--plane-cost`, and `find_planes` still picks the layers it applies to.
  - A KiCad "no tracks" rule area is not a workaround (see below).
  - The draft issue text is below. **Nothing was filed.**

Replay script and output: `2026-12-08-3388-gridless-best-arm/` (`replay.py`, `replay.txt`).

## Method

- **No new routing.** Every grade is a row an earlier record committed, all graded the bench's way: recipe pours, refill, KiCad DRC in place, pre-route violations subtracted. `u` = unconnected items, `e` = net-new error violations.
  - **FR and KRT:** the 12-06 nightly, `2026-12-06-3283-external-routers/rows_nightly_fr_krt.jsonl`. FR is deterministic (SR-3296: 3 reps identical).
  - **Trouting as shipped** (planes shim, 900 s): `2026-12-07-3323-trouting-plane-layers/w900c.jsonl`. It is deterministic (SR-3296). On solar_charger, the 600 s shim run (SR-3324, `rows_shim600_on_3338.jsonl`) gave the same board.
  - **GridLess 0.2.0** (`22e9a10`): `2026-12-07-3298-gridless-topola-rebench/rows.jsonl`. It is deterministic (SR-3298: same copper in both reps).
- **Selection:** the real `engines.select_best`, imported from this branch. The script asserts that its own ranking agrees with `select_best` on every scenario. The two alternative orders are applied in the script only.
- **`krt_then_fr` has no row on these inputs.** On the 10-30 bench (SR-2117, different pre-route boards) it was 0u/0e with 23.34 mm on lm2662 and 8 vias on tps25810, so it would not take either board from GridLess. On solar_charger without Trouting it is unmeasured, but KRT's 81 errors come from KRT's own copper and would remain, so it stays in the vetoed tier.

## Result

Each arm's row (`u/e`, shorts, vias, track mm, `pl` = signal segments on a plane layer):

| board | FR | KRT | Trouting (shim) | GridLess |
|---|---|---|---|---|
| ams1117 | 0u/0e 2v 14.21 | 0u/0e 2v 14.23 | 0u/0e 3v 13.32 | 0u/0e 2v 15.8 |
| lm2662 | 0u/0e 2v 23 | 0u/0e 2v 23.24 | 0u/0e 4v 17.39 | 0u/0e 2v **20.29** |
| lmr33630 | 0u/0e 15v 39.54 | 0u/0e 15v 44.6 | 0u/0e 15v 40.1 | 0u/0e 23v 39.22 |
| max38641 | 0u/0e 6v 21.7 | 0u/0e 7v 36.41 | 0u/0e 9v 13.99 | 0u/0e 13v 11.8 |
| tps25810 | 0u/0e 6v 28.62 | 0u/0e 8v 25.08 | 0u/0e 6v 21.05 | 0u/0e **5v** 36.76 |
| tps61235 | 2u/0e 8v 52.77 | 0u/0e 10v 53.07 | 0u/0e 12v 39.86 | 0u/2e 15v 74.72 |
| bq25622 | 2u/0e 12v 59.5 | 1u/0e 16v 41.86 | 2u/0e 16v 30.94 | 1u/5e 24v 45.68 |
| adp5052 | 3u/0e 54v 172.56 | 2u/16e 63v 161.27 | 0u/0e 61v 169.13 | 0u/1e 72v 153.03 |
| tps65263 | 2u/0e 60v 275.21 | 4u/3e 60v 255.57 | 1u/0e 66v 213.08 | 0u/32e (1 short) 83v 317.13 |
| tps546c23 | 2u/0e 24v 143.25 | 0u/8e 25v 166.44 | 2u/0e 31v 113.58 | 0u/29e (2 shorts) 36v 116.2 |
| solar_charger | 121u/16e 1v 406.22 | 14u/81e 316v 2364.03 | 0u/0e 242v 1935.52 pl 7 | 5u/288e (10 shorts) 236v 1863.71 |

Picks under the current `select_best`:

| board | shipped (FR, KRT, Trouting) | + GridLess | no Trouting | no Trouting + GridLess |
|---|---|---|---|---|
| ams1117 | FR | FR | FR | FR |
| lm2662 | FR | **GridLess** | FR | **GridLess** |
| lmr33630 | FR | FR | FR | FR |
| max38641 | FR | FR | FR | FR |
| tps25810 | Trouting | **GridLess** | FR | **GridLess** |
| tps61235 | KRT | KRT | KRT | KRT |
| bq25622 | KRT | KRT | KRT | KRT |
| adp5052 | Trouting | Trouting | FR | FR |
| tps65263 | Trouting | Trouting | FR | FR |
| tps546c23 | FR | FR | FR | FR |
| solar_charger | Trouting (vetoed tier) | Trouting (vetoed tier) | KRT (vetoed tier) | **GridLess (10 shorts)** |

**The alternative orders, all-errored tier only.** They differ from the current order on solar_charger without Trouting, and nowhere else:

| order | no Trouting | no Trouting + GridLess |
|---|---|---|
| current `(unconnected, errors, …)` | KRT 14u/81e | GridLess 5u/288e, 10 shorts |
| shorts, then unconnected | KRT | KRT |
| errors, then unconnected | **FR 121u/16e** | **FR 121u/16e** |

**The error kinds on solar_charger:**

- FR: 16 `starved_thermal`.
- KRT: 65 `hole_clearance`, 1 `hole_to_hole`, 15 `starved_thermal`.
- GridLess: 200 `hole_clearance`, 69 `clearance`, 10 `shorting_items`, 9 `starved_thermal`.

## Trouting upstream

Read from a depth-50 clone of `github.com/TommyHolt/trouting` on 2026-12-08:

- **HEAD is our pin.** `main` = `f8c9a95` = tag v0.4.9. The upstream tracker has two issues and two PRs, all closed; #3 is the PR that added `--plane-cost`.
- **The plane layers are still Trouting's guess.**
  - `Board.find_planes` (`trouting/board.py`) gives each net whose pour covers ≥ 25 % of the board one plane layer: the lowest layer within 10 % of its biggest pour.
  - `router.py` reads `plane_layers` once, for the per-layer cost.
  - `trouting_kicad.py` dumps no layer type, so KiCad's `power` layers are not seen either.
- **A "no tracks" rule area does not work as a keep-off.** KiCad's rule areas set tracks and vias separately, and Trouting reads both flags (`trouting_kicad.py` dump). But `Board` adds a no-tracks keepout as a fixed `NO_NET` obstacle to the static distance field (`board.py`, `collect_items` → `build_static`). The via check reads that same field on every layer (`router.py`: `ok &= b.static_d(n, sl) >= p["vthr"]`). So a no-tracks area covering a whole inner layer would also forbid every through via. This is from reading the code; it was not run.
- **So the shim stays.** It replaces `find_planes`'s layer choice and exits 3 if the hook goes away. Its fragility is what the upstream ask would remove.

### Draft upstream issue (not filed — the user decides)

> **Title:** Name the plane layers: `--plane-layers` (or read KiCad's `power` layer type)
>
> `--plane-cost` (thanks for #3) prices the layers `Board.find_planes` picks: for each net whose pour covers ≥ 25 % of the board, the lowest layer within 10 % of its biggest pour. On a common 4-layer stack-up (F.Cu signal, In1.Cu GND plane, In2.Cu power plane, B.Cu signal, with GND also poured on both outer layers), GND's pour is about the same size on all four layers. So its plane layer is **B.Cu**, and `--plane-cost 1000` prices the bottom routing layer while In1/In2 are routed as ordinary signal layers.
>
> On one such board (115 parts, v0.4.9, `--plane-cost 1000`), about 950 mm of signal track from 46 nets ran through In1/In2, about half the board's track. KiCad's DRC is clean on it, because the pours refill around the tracks, but both planes end up slotted. When we override `plane_layers` to In1/In2 (by wrapping `Board.find_planes`), the same board routes fully connected, DRC-clean, with 242 vias instead of 323. Only 7 short segments (10 mm) are left on In1, which the cost allows.
>
> Would you take one of these?
>
> 1. **`--plane-layers In1.Cu,In2.Cu`**: use these as `plane_layers` instead of the guess (an empty value prices none). Behaviour is otherwise unchanged; the planes stay priced, not forbidden.
> 2. **Read the layer type**: treat copper layers KiCad marks `power` (`board.GetLayerType(l) == pcbnew.LT_POWER`) as plane layers, before falling back to the guess.
> 3. **Optionally, a hard keep-off**: e.g. `--plane-layers-only-vias`, so other nets' tracks may not use the plane layers at all but through vias may still span them. A KiCad "no tracks, vias allowed" rule area over the whole layer would be the natural way to say this today. As far as we can read `board.py` / `router.py`, though, a no-tracks keepout goes into the same static distance field the via check reads on every layer, so it also blocks vias there. Is that intended?
>
> We currently do (1) from outside, by wrapping `Board.find_planes`, which breaks if that method changes. An option would let us drop the wrapper.

## Next

- **If GridLess is proposed for the defaults again,** settle how shorts weigh against opens in the all-errored tier first (a short-aware key, not plain lexicographic order), then re-run `replay.py` with GridLess's newer rows.
- **Re-read upstream Trouting** when it tags past v0.4.9. If it gains option 1 or 2, retire `trouting_planes_shim.py` and bump `PINNED_TROUTING_COMMIT` with a re-bench.

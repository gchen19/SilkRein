# SR-3323: Trouting's signal copper on solar_charger's planes (2026-12-07)

**Question.** In all three SR-3297 Trouting boards for solar_charger (900 / 1800 / 3600 s), the adapter's `plane_layers` report counted 374-413 signal segments on In1/In2. That was despite `--plane-cost 1000`. KiCad's DRC is clean on those boards, so `best` would have picked them. What are the segments, and what stops them?

**Answer.**

- **They are real signal through-runs, not stubs and not the plane's own net.** On the 1800 s board, 46 nets carry ~950 mm on the two planes, about half of the board's 1756 mm of track. 39 of the 87 connected runs are 10 mm or longer, and the longest is 40 mm.
- **Cause: Trouting priced the wrong layer.** Its plane layers are its own guess. `Board.find_planes` (f8c9a95) gives each net whose pour covers ≥ 25 % of the board ONE plane layer: the lowest layer within 10 % of the net's biggest pour. GND pours 82-95 % of all four solar_charger layers, so its plane is **B.Cu**. In1 and In2 were ordinary routing layers to Trouting, and `--plane-cost 1000` priced the bottom routing layer instead.
  - 8 of the 11 bench boards had B.Cu priced the same way, including every 2-layer board.
  - Trouting has no option to name the planes.
- **Fix:**
  - The adapter now launches Trouting through `trouting_planes_shim.py`, which replaces that guess with `detect_plane_layers` (the SR-1824 rule Freerouting and KRT are held to).
  - `best` now vetoes an arm with signal tracks on a plane layer, unless `allow_plane_layer_routing` is set.
- **Result on solar_charger:** **0u / 0e, 7 plane segments (10 mm, 3 nets, all In1, all ≤ 5 mm), 242 vias** (was 323), at both 900 s and 1800 s, in 444-645 s. It was 0u / 1e at 900 s before the fix.
- **Corpus:** no `best` pick moves. adp5052's 7 plane segments go to 0, and tps25810 starts using B.Cu.

## What the segments were (before)

These were measured off the routed boards from SR-3297. Each board's segments were joined end to end into connected runs, per net and per layer. Plane nets were taken from `detect_plane_layers` on the pre-route board:

- **In1:** GND, zone coverage 95 %.
- **In2:** declared `power`, with pours for GND, VBUS, +5V, +VSYS, +VDC, +BATT and BQ25622_SW.

| board | signal nets | runs | run < 1 mm | 1-3 mm | 3-10 mm | ≥ 10 mm | signal mm on planes |
|---|---|---|---|---|---|---|---|
| `--tries 4`, 900 s | 45 | 94 | 1 | 19 | 37 | 37 | 908 |
| `--tries 4`, 1800 s | 46 | 87 | 0 | 11 | 37 | 39 | 949 |
| 10 tries, 3600 s | 42 | 77 | 1 | 10 | 29 | 37 | 927 |

- **Which nets:** foreign signal nets, such as DISPLAY_SPI_CLK/CS/DATA, the BQ25622 I²C pair, BQ25622_PG/STAT, TPS25810_FAULT_N and FT6336U_RST.
- **Other nets' rails on the wrong layer:** VBUS and +5V on In1, and +3V0 on both planes.
- **The plane's own net:** only 8 mm of GND on In1, about 1 % of the copper there.

The In1/In2 renders show long slots cut through both pours:

- **before:** `kicad_mcp/renders/pcb/2026-12-07/solar-trouting-1800-before-3323/`
- **after:** `…/solar-trouting-1800-after-3323/`, where both planes are whole apart from three short +3V0 / LD_DET / INACT jogs on In1.

**Trouting's plane layers against the SR-1824 rule:**

| board | layers | SR-1824 plane layers | Trouting's (`find_planes`) |
|---|---|---|---|
| ams1117, lm2662, tps25810 | 2 | — | **B.Cu** |
| tps61235, tps65263 | 4 | — | **B.Cu** |
| lmr33630, adp5052 | 4 | In1 | **B.Cu** |
| bq25622 | 4 | In1, In2 | B.Cu, In2 |
| max38641, tps546c23 | 4 | In1, In2 | In1, In2 |
| **solar_charger** | 4 | In1, In2 | **B.Cu** |

## Levers considered

- **A higher `--plane-cost`:** no effect. The cost lands on Trouting's own plane layers, which on this board are B.Cu.
- **An upstream keep-off option:** none at f8c9a95. The CLI's only plane knob is `--plane-cost`, and `router.py` reads it once, as `plane_layer_cost if l in b.plane_layers else 1.0`. `plane_layers` is read nowhere else.
- **Adapter side (taken):** `trouting_planes_shim.py` wraps `Board.find_planes`. Trouting's `planes` (which net taps which pour) are left alone; `plane_layers` becomes the layers SilkRoute names.
  - The install is not patched.
  - The pinned `--plane-cost 1000` stays, so the planes are priced, not forbidden: "a net goes there only when it has no other way".
  - An empty list prices no layer. This covers a 2-layer board and `allow_plane_layer_routing`.
  - Fork workers inherit the patch. Spawn workers (macOS, Windows) re-import the shim as `__mp_main__` and re-apply it from `$SILKROUTE_TROUTING_PLANE_LAYERS`.
  - A Trouting without the hook exits 3 rather than route with its own guess.
- **`best` (taken):**
  - `engines.plane_veto` / `selection_key` widen SR-1721's veto tier. An arm whose board carries signal tracks on a plane layer, with `allow_plane_layer_routing` off, loses to any arm with neither DRC errors nor plane cuts.
  - Vetoed arms still compete on the M5 key, as error arms do when every arm has errors.
  - `fab_key` itself is unchanged; the census row gains `plane_veto`.
  - FR and KRT are hard-restricted, so for them this is 0 unless the caller opted in.

## Result: solar_charger

Bench grade, unchanged from SR-3297: recipe pours, refill, KiCad DRC in place, pre-route violations subtracted. One rep. The box was at load 21-27 from other sessions.

| arm | budget | result | plane signal segs | vias | track mm | wall |
|---|---|---|---|---|---|---|
| Trouting `--tries 4` (SR-3297) | 900 s | 0u / 1e (`starved_thermal`) | 374+ (908 mm) | 350 | 1852 | 810 s |
| Trouting `--tries 4` (SR-3297) | 1800 s | 0u / 0e | 413 (949 mm) | 323 | 1756 | 1427 s |
| **Trouting + planes shim** | 900 s | **0u / 0e** | **7 (10 mm)** | **242** | 1936 | 444 s |
| **Trouting + planes shim** | 1800 s | **0u / 0e** | **7 (10 mm)** | **242** | 1936 | 645 s |
| FR 2.5.0 (nightly, 12-06) | — | 121u / 16e | 0 | 1 | 406 | — |
| KRT (nightly, 12-06) | — | 14u / 81e | 0 | 316 | 2364 | — |

**The board:**

- With the planes taken away, Trouting routes on F.Cu and B.Cu with 81 fewer vias and 180 mm more track.
- It finishes well inside the budget. The 900 s and 1800 s boards are identical; Trouting's setups converge.
- The 7 segments left are on In1: +3V0 (6.5 mm in two runs), TPS25810_LD_DET_N (2.2 mm) and TPS61235P_INACT (1.8 mm).

**Under `best`:**

- These 7 segments now veto Trouting.
- Every other arm is vetoed too, by DRC errors, so the arms compete on M5, and Trouting's 0 unconnected still wins.
- Before this change `best` picked the 413-segment board as fab-clean.

## Result: the corpus (900 s)

| board | Trouting `--tries 4` (SR-3297) | **+ planes shim** | FR | KRT | `best` pick |
|---|---|---|---|---|---|
| ams1117 | 0u/0e 3v 13.3 | 0u/0e 3v 13.3 | 0u/0e 2v 14.2 | 0u/0e 2v 14.2 | FR (same) |
| lm2662 | 0u/0e 4v | 0u/0e 4v | 0u/0e 2v | 0u/0e 2v | FR (same) |
| lmr33630 | 0u/0e 15v 40.1 | 0u/0e 15v 40.1 | 0u/0e 15v 39.5 | 0u/0e 15v 44.6 | FR (same) |
| max38641 | 0u/0e 9v | 0u/0e 9v | 0u/0e 6v | 0u/0e 7v | FR (same) |
| **tps25810** | 0u/0e 4v 27.2 | 0u/0e **6v 21.1** | 0u/0e 6v 28.6 | 0u/0e 8v | Trouting (kept, on track length) |
| tps61235 | 0u/0e 12v 39.9 | 0u/0e 12v 39.9 | 2u/0e 8v | 0u/0e 10v 53.1 | KRT (same) |
| bq25622 | 2u/0e 16v | 2u/0e 16v 30.9 | 2u/0e | 1u/0e | KRT (same) |
| **adp5052** | 0u/0e 62v, **7 plane segs** | 0u/0e 61v, **0 plane segs** | 3u/0e | 2u/16e | Trouting (kept; the old board would now be vetoed) |
| tps65263 | 1u/0e 67v 215.8 · 401 s | 1u/0e 66v 213.1 · 674 s | 2u/0e | 4u/3e | Trouting (same) |
| tps546c23 | 2u/0e 31v · 536 s | 2u/0e 31v 113.6 · 332 s | 2u/0e 24v | 0u/8e | FR (same) |

- **Identical boards:** six. Trouting never put copper on B.Cu there, so pricing it at 1 instead of 1000 changed nothing. ams1117, for example, routes all 19 segments on F.Cu either way.
- **tps25810:** now puts 2 of its 43 segments on B.Cu (it had 52, all on F.Cu), trading 2 more vias for 6 mm less track.
- **Wall times** moved with box load (21-31); one rep each.

## Method

- **Inputs:** `~/silkroute-eval-data/router_bench_3283_pre/<board>/`, the same pre-route boards as SR-3283 and SR-3297.
- **Command:** `scripts/router_bench.py run <boards> --engines ext:trouting --reuse-pre --timeout <T>`, run from this branch while holding `/tmp/silkroute-router-bench-3283.lock`. Raw rows: `2026-12-07-3323-trouting-plane-layers/` (`w1800.jsonl`, `w900c.jsonl`).
- **Trouting:** `f8c9a95` from `.github/provision_trouting.py`. Its plane layers come from its own `trouting_kicad.py dump` plus `Board(...)`, read in its Python.
- **Run breakdown:** the board's `(segment …)` items on the `detect_plane_layers` layers, minus each layer's own plane nets, joined into runs by shared endpoints per net and layer.
- **FR / KRT columns:** the 12-06 rows (`2026-12-06-3283-external-routers/`).

## Next

1. **The last 7 segments.** They are short, but they are signal on a GND plane. Options:
   - a hard keep-off upstream. A `--plane-layers` option, or honouring KiCad's `power` layer type, would make the shim unnecessary and worth asking Trouting for.
   - a per-net reroute of the three nets with the planes forbidden.
2. **SR-3324's budget measurements** for Trouting on solar_charger were taken without the shim. Here the run converged in 444 s at 900 s, so the budget it needs may now be smaller.

# SR-3016: KRT's BGA escape no longer depends on where the board sits

**2026-11-27.** Branch `fix/3016-routing-krt-bga-fanout-escape-count`, off `origin/main` @ `ad879ad5`. KRT moves from pin `2c56cd5f` to `80fd2c15`, on fork branch `silkroute-0.22.1-3016`. The run is fanout only, with no Freerouting.

**Short version.** On `bga216_stm32f429_sdram`, KRT escaped 55 of 57 nets in place and 48–49 when the whole board moved by +0.2 mm. Two exact geometric ties were being broken by the last ULP of **absolute** board coordinates:

1. **`underpad._Occ` (this is the one that cost the escapes).** A ball centre sits exactly on a lattice point:
   - the window starts at `grid.min_x - margin`;
   - the margin (1.5 mm) and the half-pitch (0.4 mm) are both whole multiples of `res = pitch/32 = 0.025`.

   So `int((x - x0) / res)` came out as 31.999… or 32.000… depending on the float noise of `x` and `x0`. That put a ball in cell k or k-1, and every disk and capsule raster around it shifted with it. The under-pad engine is the one the run keeps ("Under-pad escape wins: 34 -> 2"), so this tie decides the count.
2. **`escape.find_escape_channel` (the channel engine).** Two ties:
   - a middle-column ball is exactly as far from the left edge as from the right;
   - every ball is exactly half-way between the channel above and the channel below.

   The escape-direction census was `left 29 / right 19 / up 18 / down 34` in place and `32 / 21 / 16 / 31` at +0.2. On this fixture the channel engine loses to under-pad either way, so the count did not move. It is fixed for the boards where the channel engine wins.

**Fix (KRT `80fd2c15`):**
- `_lat(d, res) = round(d / res, 6)` is now used for the lattice offset in `cell()`, the grid size and the disk and capsule rasters.
- `_q(v) = round(v, 6)` is applied to the distances that `find_escape_channel` sorts and takes the `min` of.

A real tie is now an exact tie, and the fixed option order breaks it the same way anywhere on the board. 1e-6 of a cell is 25 pm at 0.8 mm pitch. That is far below anything physical and far above the float noise (~1e-12 cell).

The SR-3001 record's hypothesis was "ties on the `_Occ` lattice", and it was right. The lattice point is the ball centre itself, not some other feature.

## bga216: KRT escaped / 57, per x offset (`krt_direct_3016.py`, same KRT arguments both arms)

| dx (mm) | before (`2c56cd5f`) | after (`80fd2c15`) |
|---|---|---|
| −2.35 | – | 55 |
| −0.5 | 55 | 55 |
| −0.45 | – | 55 |
| −0.4 | 55 | 55 |
| −0.35 | – | 55 |
| −0.3 | **48** | 55 |
| −0.25 | – | 55 |
| −0.2 | **49** | 55 |
| −0.15 | – | 55 |
| −0.1 | **54** | 55 |
| −0.05 | **48** | 55 |
| −0.037 | – | 55 |
| 0 | 55 | 55 |
| +0.0123 | – | 55 |
| +0.05 | **49** | 55 |
| +0.1 | 55 | 55 |
| +0.123 | – | 55 |
| +0.15 | – | 55 |
| +0.2 | **48** | 55 |
| +0.25 | – | 55 |
| +0.3 | **49** | 55 |
| +0.35 | – | 55 |
| +0.4 | **54** | 55 |
| +0.45 | – | 55 |
| +0.5 | 55 | 55 |
| +0.6 | – | 55 |
| +0.8 | **49** | 55 |
| +1.7 | – | 55 |

- **Before:** main's 55 is reached at 6 of 14 offsets. Every other offset loses 1, 6 or 7 of `SD_A10 SD_BA0 SD_DQ0 SD_DQ2 SD_NCAS SD_DQ6/SD_DQ8 PA5`.
- **After:** 55 at all 28 offsets, with the same two failures every time (`PA1`, `SD_A11`). That is main's best, at every position.
- **The copper is identical too, not only the count.** At +0.2 and +0.8, all 248 segments and 77 vias of the after arm match the in-place ones exactly once shifted back. At +0.123 and −2.35 the vias match and 40–60 segment end points differ. Those are channel exits, which KRT snaps to its absolute 0.1 mm `--grid-step` for the downstream router, so a shift that is not a multiple of 0.1 mm moves them by design.
- **Attribution.** With only the `underpad.py` half applied, the count is already 55 at 0, +0.2, −0.3 and +0.3. The `escape.py` half changes no count here.

## The other fixtures: no worse

| fixture (fab profile) | before | after |
|---|---|---|
| bga100_stm32f103 (jlcpcb_4layer), dx −0.5 … +0.8 (10 offsets) | 19/21 every offset | 19/21 every offset |
| ufbga81_stm32u073_hdi (jlcpcb_hdi_6layer), same offsets | 27/27 every offset | 27/27 every offset |

Neither fixture's KRT count was translation-sensitive before, and neither moves after.

End to end through `fanout_board` with SilkRoute's judge (`shift_fanout_3001.py`, after arm):

| fixture | dx | fanout escaped | KRT | vias |
|---|---|---|---|---|
| bga216 | 0, +0.2, +0.3, −0.3, +0.8 | 93/100 every offset | 55/57 | 74 |
| bga100 | 0, +0.1, +0.2, +0.3, +0.8 | 32/35 every offset | 19/21 | 20 |

Before the fix, the SR-3001 record had bga216's judged count move between 86 and 94, and bga100's between 32 and 33 (33 at +0.3 and +0.8). bga100's one ball therefore also came from KRT's own copper: KRT's count held while the copper underneath it changed.

## Gates

- KRT: `tests/test_3016_translation_invariant_lattice.py` (new). It fails 3/3 on `2c56cd5f` and passes 3/3 on `80fd2c15`. It runs 16 absolute origins × 4 y origins, checking ball cells, disk and capsule spans, grid size and channel choice.
- KRT fanout scripts, all rc 0 on `80fd2c15`: `test_bga_fanout_underpad`, `_864_underpad_carve`, `_bga_escape_priority`, `_835_escape_side_aware`, `_847_escape_band`, `_bga_fanout_escape288`, `_via_in_pad_escape`, `_underpad_per_pad_keepout`, `_619_underpad_stub_vs_erased_copper`, `_bga_fanout_underpad_dense_rail`, `_bga_underpad_diff`, `_escape_ledger`, `_bga_fanout_plane_drop`, `_diff_multipoint_escape_dir`, `_fanout_clearance`, `_652_fanout_dropped_ball_hint`. Some sub-cases skip because their corpus boards are not on this box.
- SilkRoute: `tests/test_krt_escape_translation_3016.py`. It fans the built bga216 board at 0, +0.2 and −0.3 through `fanout_board`. It asserts the same (requested, escaped, unescaped set) at each offset and escaped ≥ 55. A `slow` sibling covers nine more offsets.

## What this changes for earlier records

- Any fanout-only or routed A/B between builds whose array lands at different absolute x was measuring this noise. That covers SR-2949's `pitch_first` against `ref_order`, and SR-3001's whole §3–§4. On `80fd2c15` the comparison can be made at the builds' own positions again.
- SR-3001 found that at matched x, `pitch_first` escapes 1–2 more balls than `ref_order`. That finding is the one to re-measure first; it is now a real comparison.

Raw rows: `2026-11-27-3016-krt-translation-invariant/sweeps.jsonl`. Its `krt` field names the arm.

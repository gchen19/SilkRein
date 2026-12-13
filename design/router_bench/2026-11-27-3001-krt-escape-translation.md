# SR-3001: bga216's 6 lost KRT escapes under `pitch_first` come from where the board puts the array, not from the caps

**2026-11-27.** Branch `feat/3001-pcb-escape-aware-pitch-first-still`, off `origin/main` @ `65555ead`. The control is a detached `origin/main` worktree at the same sha (`ctl-3001-main`, with its own KRT provision). KRT v0.22.1 at pin `2c56cd5f`; Freerouting 2.5.0 on JDK 25; `SILKROUTE_FR_PASS_CAPS=off`.

**Short version.** SR-3001 asked for the planner to model KRT's soft keep-outs for movable caps (`underpad.py`, SR-278), or for a guard on the fanout. Neither is needed. The cause is not the caps:
- The `pitch_first` build places the whole board 0.3 mm further right in x. The board placer runs on every part, and the caps' new extents move it.
- KRT's `bga_fanout` escape count on this fixture depends on the array's absolute x. Translate **main's own board** by +0.2 or +0.3 mm and it loses the same 6 SD nets.
- At matched x the `pitch_first` caps escape **more** balls than main, at every offset tried (+1 or +2).
- Routed, the open count follows the translation, not the plan.

**No product code changes.** The default plan is untouched, and boards a, b and c are byte-identical to main (`cmp`). The opt-in plan is untouched too. KRT's translation sensitivity is filed as SR-3016, and the lane-jog item as SR-3017.

## 1. Reproduce (fanout only, `fanout_board`, consent, 1200 s)

| board | fanout escaped / 100 | KRT escaped / 57 | KRT unescaped |
|---|---|---|---|
| main default (`ref_order`) | 93 | 55 | PA1, SD_A11 |
| `pitch_first` | 89 | 49 | PA1, SD_A11 + **SD_A10, SD_BA0, SD_DQ0, SD_DQ2, SD_DQ8, SD_NCAS** |

This is SR-2949's finding, reproduced exactly. Each run took ~25 s at load 17.

## 2. Isolate: swap parts of the board between the two builds

The two builds differ in more than cap poses:
- U1 sits at (165.31, 85.51) on `pitch_first` against (165.01, 83.51) on main.
- Every other part moves +0.3 mm in x.
- The outline is 0.6 mm narrower.

Cap poses *relative to U1* were transplanted by text edit, keeping each base board's header, outline and zones. Rows are in `2026-11-27-3001-krt-escape-translation/fanout_variants.jsonl`.

| variant | KRT / 57 | escaped / 100 |
|---|---|---|
| v1: main board + every pf cap pose (relative to U1) | **55** | **95** |
| v3: pf board + every main cap pose | 49 | 87 |
| v4: main, U1 and its caps moved +2.0 y | 55 | 93 |
| v5: pf, U1 and its caps moved −2.0 y | 49 | 89 |
| v6: pf with main's outline and zone outlines | 49 | 89 |
| v7: main with pf's outline | 55 | 93 |
| v8 / v9: the three F.Cu caps nearest U1 swapped | 55 / 49 | 93 / 89 |
| v10: main + **every** pf footprint, relative to U1 | 55 | 95 |
| v11: pf + every main footprint, relative to U1 | 49 | 87 |
| v13: pf footprints under main's whole header (uuids, zones) | 49 | 89 |
| **v12: pf, every footprint moved (−0.3, −2.0)** | **55** | **95** |
| **v15: pf, every footprint moved −0.3 x** | **55** | **95** |
| **v14: main, every footprint moved +0.3 x** | **49** | **87** |

The caps (v1, v3), U1's y (v4, v5), the outline (v6, v7), the nearby top-side caps (v8, v9) and the file header (v13) each change nothing about which mode KRT lands in. Only the **absolute x of the whole layout** does (v12, v14, v15).

## 3. Sweep: the same board at several x offsets

Offsets are U1's x relative to main's 165.01. A `pitch_first` copy is shifted so its U1 lands at the same x. Script: `experiments/backside_caps_2925/shift_fanout_3001.py`.

| U1 x offset (mm) | main: escaped / KRT | `pitch_first`: escaped / KRT |
|---|---|---|
| −0.3 | 86 / 48 | **88** / 48 |
| −0.1 | 92 / 54 | **94** / 54 |
| 0 (main's build) | 93 / 55 | **95** / 55 |
| +0.1 | 94 / 55 | **95** / 55 |
| +0.2 | 86 / 48 | **88** / 48 |
| +0.3 (pf's build) | 87 / 49 | **89** / 49 |
| +0.5 | 93 / 55 | **95** / 55 |
| +0.8 | 87 / 49 | **89** / 49 |

- KRT's mode (55 against 48–49) flips with the offset in the same way for both cap plans.
- Within a mode, `pitch_first` escapes 1–2 more balls, at every offset.
- The flip is not periodic in the ball pitch (a full 0.8 mm shift flips it), and every shift is a multiple of KRT's 0.1 mm `--grid-step`. The likely cause is exact ties on the under-pad engine's `_Occ` lattice (res = pitch/32), which float rounding breaks differently at different absolute coordinates. That is a hypothesis; SR-3016 asks for the fix.
- Shifts in y (+0.3, +1.0) did not flip it on main.

Fixture a (bga100), main default, at dx 0 / 0.1 / 0.2 / 0.3 / 0.8: 32, 32, 32, 33, 33 of 35, with KRT at 19/21 every time. On a the effect is one ball, not six.

## 4. Routed A/B on b

Setup:
- `autoroute(engine="best", fanout="bga", fanout_options={allow_via_in_pad: True, fab_profile: "jlcpcb_6layer", timeout_s: 1200})`, 900 s, Freerouting 2.5.0, pass-cap memo off (`experiments/backside_caps_2925/route.py`).
- One Freerouting job at a time; every start waited until `pgrep -af freerouting` was empty.
- Interleaved main / pf / main / pf, then the two translated boards.

| run | tree | board | load | engine (all FR timed out partial) | KRT escaped / 57 | fanout escaped / 100 | unconnected | DRC errors | vias | track mm |
|---|---|---|---|---|---|---|---|---|---|---|
| A1 | ctl (main) | main default | 17.5 | freerouting | 55 | 93 | **4** | 0 | 181 | 2380.5 |
| B1 | head | `pitch_first` | 23.5 | freerouting | 49 | 89 | 8 | 0 | 171 | 2155.5 |
| A2 | ctl (main) | main default | 20.4 | freerouting | 55 | 93 | **3** | 0 | 181 | 2431.6 |
| B2 | head | `pitch_first` | 22.1 | freerouting | 49 | 89 | 8 | 0 | 171 | 2155.5 |
| T1 | head | `pitch_first`, moved −0.3 x (at main's x) | 17.6 | freerouting | **55** | **95** | **5** | 0 | 175 | 2349.7 |
| T2 | ctl (main) | main default, moved +0.3 x (at pf's x) | 27.5 | freerouting | 49 | 87 | **8** | 0 | 168 | 2177.7 |

- At this load, main's default board routes 4 and 3 open, and `pitch_first` 8 and 8. B1 and B2 are the same board, byte for byte.
- **The gap follows the translation.** Main's board moved to pf's x routes 8 open, like pf. pf's board moved to main's x routes 5, close to main's 3–4. T1 and T2 are one run each, so the 5-against-3/4 difference is within Freerouting's run-to-run spread on b (SR-2949 saw 19 and 6 on one control).
- Every run has 0 DRC errors. A1, A2, B1, B2 and T2 connect a via to every cap. T1's census has 23/24 supply pads and 20/24 ground pads with a via, though no routed board here has a cap pad among its open items. T1's track is therefore not a drop-in for B's.
- SR-3001's item 3 asked for b's control at low load. This is load 17–27, not low, but it is the lowest since SR-2947's load 8: main gives 3 / 0 and 4 / 0 here, against SR-2947's 3 / 0.

## Verdict

Head is **not better**, so this ships the diagnosis only. Nothing in the planner can buy back these 6 escapes by modelling caps: at matched x, the escape-aware `pitch_first` caps already beat main's. What costs it the escapes is the 0.3 mm the board placer moves the whole layout, and that move only matters because KRT is translation-sensitive (SR-3016). The default stays `ref_order`. A default flip should wait until SR-3016 is fixed, or be measured at matched x.

A planner-side "keep the board where ref order put it" would win here (T1). But it would only be choosing KRT's lucky phase on this one fixture, so it is not proposed.

## Corrections to the SR-2949 record

`2026-11-26-2949-escape-aware-pitch-first.md` attributes the residual to KRT's soft keep-outs for movable caps shifting its global layer choices. Section 2 above rules that out: on main's board and layout, the pf cap poses escape 55/57 (v1). The SR-2949 record's own checks (caps near the lost balls unchanged, C18 moved off changes nothing) are consistent with this, because the caps were never the cause.

## Not done
- SR-3001 item 2, the lane model's missing 45° jog: SR-3017.
- Why the placer moves the whole layout by 0.3 mm when the cap plan changes. That is expected (`place_board` runs on every part); it matters only because of SR-3016.

Raw rows: `2026-11-27-3001-krt-escape-translation/rows_routed.jsonl` (the routed runs) and `fanout_variants.jsonl` (every fanout-only variant and sweep point, tagged as in the tables).

**Update (SR-3016, same day).** The translation sensitivity is fixed in KRT `80fd2c15`. The `_Occ` hypothesis above was right: a ball centre is itself a lattice point, and `int()` put it in either of two cells depending on float noise. A second tie, in `find_escape_channel`, is fixed alongside it. bga216 now escapes 55/57 at all 28 x offsets tried. See `2026-11-27-3016-krt-translation-invariant.md`.

**Re-measured (SR-3021, same day).** On the fixed pin (`c52f53b6`), each build at its own position, b's routed A/B no longer follows x. Both plans escape 55/57 in KRT, and the fanout gives 95 (ref_order) against 97 (pitch_first) at every offset tried. Routed at 900 s, `ref_order` gives 1 / 0 on both runs and `pitch_first` 4 / 0 on both. So section 4's "8 open against 3–4" was mostly x noise, but `pitch_first` still loses routed: it leaves C2/C3 GND and SD_DQ10 open, and still does at 1800 s. See `2026-11-27-3021-pitch-first-remeasure.md`.

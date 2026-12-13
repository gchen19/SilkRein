# SR-2955: `report_bga_escape`'s signal-layers estimate against routed BGA boards

**2026-11-26.** Branch `feat/2955-pcb-validate-report-bga-escape-s-signal`, off `origin/main` @ `b05c2287`. Split from SR-2550 (leftover d). The ruler is `2026-11-09-2549-bga-baseline.md`.

**Short version.** The `null` on UFBGA-81 was a real answer reported badly. Ring 3 of that 9x9 field is the ring of eight balls round the centre ball. Every one of its sites carries a through via-in-pad, and no track fits between two of those vias. A through via stands on every copper layer, so the centre signal (E5, PC8) is shut in on all of them, and no number of layers lets it out. The estimate now says `estimate: "walled"` and `fits: False`. It names the ring, its plane vias and the trapped ball, gives `signal_layers_needed_for_the_rest: 2`, and adds a located warning. KiCad DRC confirms the wall on a coupon: the nine vias alone are clean, and a PC8 track through the widest gap measures 0.05 mm against the 0.10 mm rule. The routed boards agree too. The only board that closed PC8 (KRT, unbudgeted) took it out on B.Cu through the site of D5 (PD3). D5 got no via, and PD3 was left open. No board closes E5 together with all of ring 3.

On the two 0.8 mm fixtures the estimate is 2 signal layers. The routed boards do not refute it. Field-boundary crossings are 10–17 signal nets per layer, against a cut capacity of 36–112 tracks per layer. But no router has closed every field net yet, so it is not proven either.

## Setup

- Fixtures: `kicad_mcp/tests/datasets/bga_2549/`, board-only builds with `generate_pours=True, pour_power_planes=True, pour_thermal=False` (GND plane on In1, +3V3 on In2), as in the SR-2549 bench.
- Routers: Freerouting 2.5.0 on JDK 25 (with the cooperative KRT finish, MCP defaults); KRT v0.22.1 at the pin `2c56cd5f`; KiCad 10.0 `kicad-cli`.
- Driver: `experiments/bga_baseline_2549/bench.py route` (the SR-2549 driver), queued by its `run_queue.sh`; one router at a time, FR arms waited on `freerouting_busy()`. The per-layer field census is `experiments/bga_layers_2955/field_layers.py`. Raw rows: `2026-11-26-2955-bga-layers-estimate/rows.jsonl`, census: `…/field_layers.json`.
- Verdict of every row is the driver's: copy the routed board, refill, `kicad-cli pcb drc` in place against the pre-route board's project file.
- **The field census.** The field is the ball lattice's bounding box grown by half a pitch. A track segment *crosses* the field when it has a part inside it and a part outside (a Liang–Barsky clip). Per copper layer, the count is the signal nets (ball nets that are not poured) with at least one crossing segment. *Signal layers used* means the layers with at least one such net. A ball net is *open* when KiCad DRC names one of its U1 pads in `unconnected_items`.
- **The box.** The first five arms (`krt`, `fr`) ran at `nice 10` with the 1-minute load at 73–89 from other sessions. Each got 76–428 CPU-s in a 730–1190 s wall. All five hit the budget and returned the router's partial board. The `*_long` arms ran at normal priority once the load fell to 21–55. All four finished inside the budget (`partial: false`). The partial rows are kept but carry no weight below.

## Estimate vs routed

Estimate = `report_bga_escape(pre-route board, spec)["parts"][0]["layers"]`. Signal layers available = copper layers minus the two plane layers.

| fixture | estimate (needed / available) | arm | wall s (CPU s, load) | unconnected | DRC errors | signal nets crossing the field, per layer | signal layers used | open signal ball nets | verdict |
|---|---|---|---|---|---|---|---|---|---|
| bga100_stm32f103 (LFBGA-100, 0.8 mm, 4 layers) | **2** / 2, `formed`, fits | `krt_long` | 144 (175, 49) | 1 | 0 | F.Cu 10, B.Cu 11 | 2 (no signal on In1/In2) | PA5 (H3, ring 3) | consistent; 1 net open, not at a full cut |
| | | `fr_long` | 1011 (1062, 50) | 7 | 0 | F.Cu 12, B.Cu 7 | 2 | PA0, PA1, PA2, PA4 | consistent; 4 open (ring 2–3 congestion) |
| | | 2026-11-09 `krt` | 191 (227, 74) | 3 | 2 (`hole_clearance` at the USB-C NPTH, not the BGA) | not recomputable (board not kept); segments F.Cu 490 / B.Cu 212 / In1 5 / In2 6 (all plane net) | 2 | PA0, PA4, PA5 | consistent |
| | | 2026-11-09 `fr` | 739 | 5 | 0 | as above: F.Cu 283 / B.Cu 105 / In1 1 / In2 1 | 2 | PA0, PA2, PA4, PA5, PA6 | consistent |
| bga216_stm32f429_sdram (TFBGA-216, 0.8 mm, 6 layers) | **2** / 4, `formed`, fits | `krt_long` | 1115 (1031, 21) | 8 | 1 (`hole_clearance`, outside the field) | F.Cu 17, In3 11, In4 13, B.Cu 12 | 4 | PA4, SD_A7, SD_A9, SD_BA0, SD_DQ14, SD_DQ3, SD_DQ6 (7 of 57) | not refuted, not proven: the router spread over all 4 layers and left 7 |
| ufbga81_stm32u073_hdi (UFBGA-81, 0.5 mm, 6 layers) | was **null**; now **walled** at ring 3, trapped E5 (PC8); rest **2** / 4 | `krt_long` | 212 (283, 55) | 10 | 36 `hole_clearance` (18 with an item in the field) | F.Cu 6, In3 7, In4 3, B.Cu 2 | 4 | PA1, PA5, PB0, PB9, PC5, PC7, PD3, PE8, USB_DP | **wall confirmed**: PC8 closed only through D5's site, D5 (PD3) unvia'd and open |
| | | 2026-11-09 `krt` | 437 (445, 116), partial | 12 | 33 `hole_clearance` | not recomputable | F.Cu / In3 / In4 / B.Cu by segments | 12, incl. ring 4 (= est. ring 3) 6 of 8 | E5 reported escaped, 6 of the 8 wall balls open: consistent |

Partial (starved) rows, for the record only: `bga100 krt` 26 unconnected, `bga100 fr` 26, `bga216 krt` 152, `ufbga81 krt` 15 / 38 errors, `ufbga81 fr` 17 / 7 `track_width`. In every ufbga81 row, PC8 is open or ring 3 is not fully via'd.

The cut capacities the estimate used (Default class), for scale. bga100 has 72 / 40 / 36 tracks per layer at rings 0 / 1 / 2. bga216 has 112 / 54 / 60 / 54 at rings 0–3. ufbga81 has 64 / 30 / 16 at rings 0–2 and **0 at ring 3**. The most signal nets any routed board took across the field on one layer is 17 (bga216, F.Cu).

## Reading it against the issue's miss criterion

"A board that closes all field nets on fewer layers than estimated, or fails on as many, is a miss."

- **ufbga81.** The old estimate (`null`, `fits: None`) was not a number, so nothing could be compared with it. The new one says no layer count closes E5 with through vias. A miss would be a DRC-clean board that closes E5 and every ring-3 signal together. None of the routed boards does that, and the coupon DRC (below) shows why: the gap is 0.05 mm against 0.10. **The direction pinned:** the estimate used to understate a hard wall as "unknown". `tests/test_bga_layers_estimate_2955.py` pins `walled`, the trapped ball, the rest-estimate of 2 and the warning.
- **bga100.** Both complete boards use exactly the two signal layers there are, and both leave nets open (1 and 4). Read literally, that is "fails on as many". The open nets are not at a saturated cut, though: the most crossings on one layer is 12, against a capacity of 36–72. Each router also leaves a *different* set (PA5; PA0–PA4; the 11-09 runs another), so the failure looks like routing and not field capacity. **Unresolved.** It needs a route that closes all 21 field signals on F.Cu + B.Cu, or a reason none can. Follow-up below.
- **bga216.** KRT used all four signal layers and left 7 of 57 field signals open. A router that spreads over every free layer says nothing about the minimum, so this neither confirms 2 nor refutes it. It is the first complete board for this fixture (SR-2566, SR-2569 got none in 900 s on 11-09).

## The wall, measured

- Arithmetic, on the HDI profile's classes (track 0.10, clearance 0.10, via 0.30 / 0.15, hole clearance 0.25): between two vias a pitch apart, `pitch − via = 0.2 mm` against `track + 2 x clearance = 0.3`, so 0 tracks. Hole to hole: `pitch − drill = 0.35` against `track + 2 x hole_clearance = 0.6`. Diagonally, between two orthogonal neighbours: copper `0.707 − 0.3 = 0.407` passes, but hole `0.707 − 0.15 = 0.557 < 0.6` does not, and the path leads straight to the corner via anyway (the corners are GND balls with their own via).
- KiCad DRC coupon (`test_kicad_drc_agrees_the_wall_has_no_gap_on_an_inner_layer`): the bench board plus the nine via-in-pads (ring 3 and E5) has 0 errors on the vias. Adding one PC8 track on In3.Cu out between D4 (GND) and D5 (PD3) gives `clearance` errors against both vias. On the straight run, the gap is 0.05 mm (half a pitch − via/2 − track/2) against 0.10.
- Routed (`ufbga81 krt_long`): the vias on ring 3 are D4, D6 and F4 (GND), and none on D5, E4, E6 (signals), F5 or F6. PC8 leaves E5's via on B.Cu straight up (`149.5, 99.325 → 149.5, 97.675`) through D5's site, and D5 (PD3) is open. The only DRC error item on PC8 is a PE3 track 0.225 mm from its barrel.

What would open the wall (in `walled.would_open`): a blind or micro via on a plane ball of the ring (not modelled: `BLIND_SPOTS[0]`), rules that leave one track between two vias, or moving the signal to a ball outside the ring.

## The change

`bga_escape._layers_estimate` (product code):

- `estimate`: `"formed"` | `"walled"` | `"blocked"`.
- On a wall, `fits` is `False` (was `None`) and `signal_layers_needed` stays `null`. A wall is a ring of cut capacity 0: every site is a via and `tracks_between_vias == 0`. The outermost such ring is the one reported. `walled` carries `{ring, sites, vias, plane_vias, trapped, trapped_nets, tracks_between_vias, binding, would_open}`, `signal_layers_needed_for_the_rest` is the estimate without the trapped balls, and `reason` says all of it in one sentence.
- `_warnings` emits a `method: "layers"` warning on a wall, with `pads` = the trapped balls. This is new on the ufbga81 build's `bga_escape` warnings. `summarize` carries `estimate` and `signal_layers_needed_for_the_rest`.
- The cut loop moved into `_via_wall_cuts` (unchanged arithmetic; each cut now also records `plane_vias`). On a board with no wall, the estimate's numbers are unchanged: the SR-2550 suite passes as it was (36 tests), and so do the six other suites that read the report (78 passed, 3 xfailed).

## Follow-ups

- bga100: no routed board yet closes all field signals on its two signal layers; best is 1 open (PA5, KRT). Find a closing route or the reason, so "2 suffice" is proven or the estimate is corrected (SR-2995).
- The estimate is a minimum the routers do not try to meet. A cap on the layers the router may use (KRT/FR layer restriction) would turn bga216's "2 of 4" into a test. That is part of SR-2995.

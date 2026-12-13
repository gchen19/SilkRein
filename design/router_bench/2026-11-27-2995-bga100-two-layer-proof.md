# SR-2995: LFBGA-100 closes on the 2 signal layers `report_bga_escape` estimates

**2026-11-27.** Branch `feat/2995-pcb-prove-or-correct-report-bga-escape`, off `origin/main` @ `65555ead`. Follow-up to SR-2955 (`2026-11-26-2955-bga-layers-estimate.md`).

**Short version.** The estimate is right, and now it is proven. A board of `bga100_stm32f103` closes with 0 unconnected items and 0 DRC errors. All 21 signal ball nets leave the field on F.Cu and B.Cu: 10 nets cross the field boundary on F.Cu and 11 on B.Cu, no net crosses on both, and none crosses on the In1/In2 planes. `report_bga_escape` says `signal_layers_needed: 2` of 2. The board is committed (`kicad_mcp/tests/datasets/bga_2549/routed_2995/`) and `tests/test_bga_layers_routed_2995.py` pins the estimate to it. The test re-runs KiCad DRC after a refill and re-counts the crossings. So no estimate correction is needed.

Why no router closed it before: the field has a 3 x 2 block of signal vias, G2 G3 H2 H3 J2 J3 (PA0 PA4 PA1 PA5 PA2 PA6). Their escapes compete for the few free sites round the block. Every unaided route leaves one of them boxed in: PA5 in KRT, PA2 / PA4 / PA1 under other KRT orders, PA0 in Freerouting. A different one is left each time, and it is always a cluster net. Laying those six escapes by hand (below) gives a board KRT routes to 1 off-field open, and two per-net finishes close it. So this was an ordering failure at the cluster, not a shortage of field capacity or of layers.

## Setup

- Fixture: `kicad_mcp/tests/datasets/bga_2549/bga100_stm32f103.spec.json`, board-only build, `generate_pours=True, pour_power_planes=True, pour_thermal=False` (GND plane on In1, +3V3 on In2), as in SR-2549 / SR-2955 (`bench.py build --board-only`). The rules are the build's: Default class track 0.2, clearance 0.15, via 0.6 / 0.3. Every graded board below used the build's `.kicad_pro` / `.kicad_dru` (byte-identical copies).
- Routers: KRT v0.22.1 at the pin `2c56cd5f` (`provision_krt.py`). Freerouting 2.5.0 on JDK 25 (`FREEROUTING_JAR=…/freerouting-2.5.0.jar`), MCP defaults (cooperative KRT finish), `SILKROUTE_FR_PASS_CAPS=off`, started only after `pgrep -af freerouting` was empty. KiCad 10.0 `kicad-cli`.
- Box: 1-minute load 14–28 from other sessions for the whole run, at normal priority.
- Verdict of every row is the bench's: copy the board, refill, `kicad-cli pcb drc` in place against the pre-route board's rules (`bench.grade`). The field census is SR-2955's `experiments/bga_layers_2955/field_layers.py`, plus a distinct-net count (the test's `_signal_nets_crossing`).
- New drivers (`experiments/bga_layers_2995/`): `finish_net.py` does per-net KRT on a routed board with all other copper locked and plane layers forbidden. It supports rip-up (`-NET`), groups (`A+B`), a guide corridor (`NET@x:y;…`) and an obstacle step. `hand_escape.py` re-plans the cluster's escape on a fanned board. `plot_field.py` draws the field on F.Cu / B.Cu.
- Raw rows: `2026-11-27-2995-bga100-two-layer-proof/rows.jsonl`. Census: `…/field_layers.json`. Fanout report: `…/fanout_vip.json`.

## Estimate

`report_bga_escape(pre-route board, spec)["parts"][0]["layers"]`: `formed`, `signal_layers_needed: 2`, available 2, `fits: true`. Tracks per channel 0 (pitch − land = 0.3 mm < track + 2 x clearance = 0.5), so only ring 0 leaves on F.Cu (15 balls). The other 20 netted balls take a via-in-pad. Tracks between two vias: 0. Tracks through a free site: 2. Cuts: ring 0 72 / ring 1 40 / ring 2 36 tracks per layer, against 9 / 4 / 2 signals behind. Every cut needs one via layer, so the estimate is 1 + 1 = 2.

## Routes

`budget_spent` was `null` on every autoroute result (no stage stopped by its budget). `partial: false` and `timed_out: false` on every autoroute. The per-net steps (`finish_net.py`) are single KRT runs of 7–98 s with a 600 s cap, and none timed out.

| arm | how | wall s (CPU s) | unconnected | DRC errors | signal nets crossing the field, F.Cu / B.Cu (distinct) | open signal ball nets |
|---|---|---|---|---|---|---|
| `krt_a` | `autoroute(engine="krt")`, 2400 s budget | 138 (194) | 1 | 0 | 10 / 11 (20; NRST on both) | PA5 (H3): no copper at all, KRT `boxed_in_static` by PA4 PA1 PA6 PA0 PA2 PA10 |
| `krt_a_pa5` | per-net PA5 on `krt_a` | 23 | 1 | 0 | — | PA5 (same verdict) |
| `krt_a_rip` | rip the six blockers, PA5 first, then each | 142 | 2 | 0 | — | PA1, PA2 |
| `krt_a_rip_grp` | rip the six, route all seven as one KRT group | 44 | 1 | 0 | — | PA0 |
| `krt_a_rip9_r32` | rip 9 left-side nets, one group, `max_ripup` 32 | 98 | 2 | 0 | — | PA0, PA5 |
| `krt_a_ord1` / `ord2` / `ord3` | rip the six, three other orders | 126–199 | 1 / 2 / 1 | 0 | 10 / 11 (20) | PA2 / PA1 + PA2 / PA2 |
| `krt_a_g1` | as `ord`, with a KRT guide corridor sending PA5 east | 183 | 2 | 0 | — | PA1, PA2 (KRT ignored the guide; PA5 went SW through J2's site) |
| `krt_a_ord4` | rip the six, five as a group, PA4 last | 35 | 1 | 0 | 10 / 11 (20) | PA4 (via-in-pad laid, no track; DRC names the via, so SR-2955's census lists no open ball net) |
| `ord4_b1` / `b2` | then rip BOOT1, PA4 before / with BOOT1 | 82 / 65 | 1 / 1 | **7** / 0 | — | BOOT1 / PA4. In `b1`, PA4 made it only through KRT's sub-rule rescue (clearance 0.127 against 0.15), between PA5 and BOOT1 |
| `ord4_blk1` | a no-net obstacle over that channel, then PA4 | 85 | 1 | **6** | — | BOOT1. PA4 went through again at 0.127. KRT rewrites the obstacle's uuid, so `UNBLOCK` did not remove it |
| `fr_on_krt_ripped` | Freerouting 2.5.0 (+ cooperative KRT finish, closed 6 of FR's 7) on `krt_a` with the six ripped, 900 s | 375 (533) | 1 | **7** (5 `annular_width`, 2 `clearance`, all VBUS vias at the USB-C) | 10 / 11 (20) | PA0 |
| `fanout(allow_via_in_pad=True)` | the SR-2551 fanout tool alone on the build | — | 84 (nothing routed yet) | 0 | — | 33 of 35 balls escaped. PA0 (G2) and PA1 (H2) dropped: KRT `bga_fanout` placed no escape |
| **`hand`** | the fanned board, cluster escape re-planned by `hand_escape.py` | — | 84 (nothing routed) | **0** | — | **all 35 balls escaped**, DRC-clean |
| `hand_krt` | `autoroute(engine="krt")` on `hand`, 2400 s | 138 (194) | 1 | 0 | 10 / 11 (**21**) | none. The open is LED_A (D1 to R8, off the field) |
| `hand_led1`–`led8` | per-net LED_A / CC1 / USB_CONN_DM / PA7 / BOOT0 finishes in various orders, some `escalation: off` | 40–130 | 0–1 | 0–1 | 10 / 11 (21) | none. `led2` closed at 0 unconnected but 1 clearance error (0.145 vs 0.15). Nudging that via 10 µm hit a GND track (0.143), so the gap was 0.298 against 0.30 needed |
| **`hand_led9`** | `hand_led5` (LED_A closed) + rip CC1, CC2, route CC1 then CC2, `escalation: off` | 29 | **0** | **0** | **10 / 11 (21, none on both, none on In1/In2)** | **none** |

`hand_led9` DRC warnings: 9 `silk_overlap`, 3 `track_dangling` and 2 `via_dangling` (leftover rip-up stubs), all warnings. The board has 110 vias, all F.Cu–B.Cu. Renders: `kicad_mcp/renders/pcb/2026-11-27/2995-bga100-closing/` (composite + per-layer, eyeballed: no signal copper on In1/In2, the cluster's escapes leave as planned).

## The cluster, and the plan that closes it

Field coordinates: columns 1–3 at x = 147.20 / 148.00 / 148.80, rows E–J at y = 80.36 / 81.16 / 81.96 / 82.76 / 83.56, pitch 0.8. The six signal vias form a 3 x 2 block. Its free neighbours on B.Cu are the sites with no via: F2, F3 (north), G4, H4, J4 (east), J1 (south-west; J1 and K1 are VDDA balls that leave on F.Cu), and the K row (ring 0, F.Cu escapes). G1 and H1 (GND, ring 0) carry plane vias in the fanout. Each ball's free sides:

- H3 (PA5) has vias on five of its eight neighbours (G2 G3 H2 J2 J3), so it can leave only east, through G4 / H4 / J4.
- G3 (PA4) leaves north (F2, F3) or east. BOOT1's via at G5 and its B.Cu track south down x ≈ 149.9 leave one track's room in the east channel. That is why every PA4-east attempt laid 0.127 mm clearance.
- H2 (PA1) is enclosed by G1, H1, G3, H3 and J2 (all vias) and by G2 once PA0 has its via. Its one exit is the diagonal to J1's site, between the H1 and J2 vias (copper 0.566 − 0.3 − 0.1 = 0.166 ≥ 0.15).

The routers spend those exits in the wrong order. KRT's PA5 takes J2's site diagonally, so PA2 gets no via. Its PA4 takes the east channel, which boxes PA5. The fanout's PA4 takes the row F/G channel west, so PA0 and PA1 get none.

The hand plan (B.Cu, 0.2 mm, every stub ending 0.5 mm outside the field, x = 146.30):

- PA0: G2 → F2 → west along row F.
- PA4: G3 → north to E3 → west along row E.
- PA1: H2 → diagonal to J1's site → west along row J.
- PA2: J2 → straight down out of the bottom edge.
- PA5, PA6: the fanout's escapes, kept (PA5 east then south at x ≈ 149.4, PA6 down x = 148.80).

KiCad DRC on that board: 0 errors.

## Against the issue

- **To do 1, a closing route on F.Cu + B.Cu**: done, `hand_led9`. 0 unconnected, 0 errors, all 21 field signals across the field boundary on the two signal layers. **The estimate of 2 is proven** for this fixture.
- **To do 2, correct the estimate if none closes**: not needed. One observation for the model, not a correction: the cut arithmetic counts ring-0 balls as `top_layer` and gives them no via, but the fanout drops a plane via on ring-0 GND balls (G1, H1). On this board that costs nothing: those vias sit on the left edge, and PA1's exit between H1 and J2 still clears. On a field whose ring 0 is mostly plane balls, it would cut ring 0's capacity below what the estimate assumes.
- **To do 3 (optional), bga216 restricted to 2 signal layers**: not run, filed as SR-3014.

The binding constraint on this board was never the ring cuts (they have 8–18x headroom). It is the local exits of a block of adjacent signal vias. That decides the ORDER a router must lay them in, not the number of layers. The estimate is a layer count and is right not to model it. A router that escapes the block first in a fixed plan (the fanout stage) would close it. Today's fanout drops PA0 and PA1, so that is the follow-up (SR-3013).

## Follow-ups

- The fanout tool (`fanout(allow_via_in_pad=True)`, KRT `bga_fanout`) escapes 33 of 35 balls on bga100 and drops PA0 / PA1, while a DRC-clean plan for all 35 exists (`hand`): SR-3013.
- bga216 with routing restricted to 2 of its 4 signal layers, to test its estimate of 2 (SR-2995 to-do 3): SR-3014.
- SR-2955's census (`field_layers.py`) misses an open ball net when KiCad names the ball's via-in-pad rather than the pad (`krt_a_ord4`: PA4 open, `open_signal_ball_nets: []`). The distinct-net count in the new test does not depend on it.

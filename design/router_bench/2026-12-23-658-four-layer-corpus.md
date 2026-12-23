# #658: the first 4-layer and BGA baseline (2026-12-23)

**Question.** The bench's real-board corpus (D3) is two-layer. How do the routers an agent can call today do on
real 4-layer boards, and on boards with a BGA?

**Answer.**

- **Trouting wins, by more than on two layers.** It routes 7 of the 15 four-layer boards clean (nothing open, no
  net-new DRC error). Freerouting, the default of `autoroute`, routes 2. KRT routes 2.
- **They win different boards.** The best of the three is clean on 9 of 15.
- **No router finishes a BGA board.** KRT comes closest on all three
  (1, 10 and 8 open). Freerouting leaves 3, 13 and 54, Trouting 12, 26 and 38.
- **Each router misses for its own reason,** and two of the reasons are known defects (below).

| tier | boards | Freerouting | KRT | Trouting | any | human |
|---|---|---|---|---|---|---|
| A (82-202 connections) | 5 | 1 | 1 | 3 | 3 | 2 |
| B (205-301) | 5 | 1 | 1 | 1 | 3 | 1 |
| C (307-418) | 5 | 0 | 0 | 3 | 3 | 1 |
| **4-layer** | **15** | **2 (13 %)** | **2 (13 %)** | **7 (47 %)** | **9 (60 %)** | **4 (27 %)** |
| BGA | 3 | 0 | 0 | 0 | 0 | - |
| *D3 `pr50`, 2 layers (#141)* | *50* | *66 %* | *68 %* | *78 %* | *86 %* | *64 %* |

The D3 row is from `2026-12-14-141-pcbworld-d3-pr50.md`. It is a comparison of level, not of like with like: other
arms (`fr`, `krt_pin`, `ext:trouting`), older versions, 86 % counts a fourth arm, and its baseline did not fill pours.

## Per board

`open / net-new errors · vias · wall s`. **Bold** is a clean pass. The human column is the original routing under
the same grade.

| board | tier | connections | human | Freerouting | KRT | Trouting |
|---|---|---|---|---|---|---|
| radio_antenna-iridium | A | 82 | **0 / 0** | **0 / 0** · 3v · 36 | **0 / 0** · 8v · 21 | **0 / 0** · 39v · 13 |
| headstage-adapter_headstage adapter | A | 110 | 0 / 35 | 0 / 6 · 54v · 186 | 12 / 37 · 35v · 345 | 2 / 0 · 70v · 391 · P6 |
| kitspace_USBee32-S2 | A | 159 | 0 / 8 | 0 / 27 · 85v · 76 | 1 / 277 · 93v · 166 | **0 / 0** · 96v · 22 |
| a123-battery-integration_BCM | A | 165 | **0 / 0** | 0 / 4 · 68v · 80 | 0 / 2 · 89v · 81 | **0 / 0** · 103v · 44 |
| PocketBone_pocketbone-kicad | A | 202 | 0 / 178 | 1 / 13 · 138v · 456 | 1 / 219 · 172v · 254 | 0 / 2 · 145v · 48 |
| kitspace_dropbot-front-panel | B | 205 | 0 / 31 | 60 / 1 · 160v · 634 | 147 / 0 · 47v · 426 | no board · 601 s |
| Aria_Aria | B | 239 | 0 / 12 | 0 / 1 · 123v · 349 | 1 / 34 · 120v · 167 | **0 / 0** · 136v · 51 |
| S1G-Mod_S1G_Mod_868 | B | 253 | 0 / 75 | 0 / 8 · 60v · 433 | **0 / 0** · 75v · 98 | 0 / 7 · 113v · 41 |
| 96boards-robomezzi_96boards-robomezzi | B | 282 | **0 / 0** | **0 / 0** · 132v · 103 | 0 / 270 · 139v · 294 | 7 / 0 · 148v · 329 |
| Ttl_wlan_radar | B | 301 | 0 / 157 | 6 / 31 · 120v · 538 | 15 / 19 · 148v · 314 | 8 / 17 · 158v · 171 |
| kitspace_dropbot_control_board | C | 307 | 0 / 108 | 1 / 12 · 119v · 151 | 23 / 4 · 145v · 464 | **0 / 0** · 203v · 214 |
| eeg_brainboardv1 | C | 331 | 0 / 1 | 23 / 5 · 172v · 384 | 64 / 384 · 237v · 430 | **0 / 0** · 273v · 137 |
| FaradayRF-Hardware_Faraday | C | 348 | 0 / 9 | 3 / 4 · 176v · 587 | 101 / 3 · 151v · 444 | 2 / 1 · 261v · 495 |
| HamShield09_HamShield09 | C | 390 | 0 / 6 | 12 / 25 · 135v · 616 | 27 / 25 · 131v · 436 | 1 / 1 · 215v · 519 · P9 |
| draco_draco | C | 418 | **0 / 0** | 1 / 3 · 243v · 197 | 2 / 13 · 246v · 162 | **0 / 0** · 245v · 78 |
| bga100_stm32f103 | bga | 97 | - | 3 / 0 · 84v · 511 | 1 / 0 · 100v · 139 | 12 / 0 · 73v · 380 |
| ufbga81_stm32u073_hdi | bga | 86 | - | 13 / 0 · 61v · 489 | 10 / 4 · 56v · 202 | 26 / 0 · 50v · 484 |
| bga216_stm32f429_sdram | bga | 209 | - | 54 / 1 · 136v · 587 | 8 / 1 · 155v · 470 | 38 / 0 · 142v · 543 |

`P<n>`: signal segments on a plane layer (none unless shown).

## Why each router misses

Net-new errors by kind over the 15 four-layer boards (boards in brackets):

| kind | Freerouting | KRT | Trouting |
|---|---|---|---|
| `clearance` | 8 (2) | 1080 (8) | - |
| `hole_clearance` | - | 102 (6) | 12 (2) |
| `copper_edge_clearance` | 66 (7) | - | - |
| `starved_thermal` | 41 (9) | 48 (6) | 2 (1) |
| `solder_mask_bridge` | 25 (2) | 18 (3) | 14 (3) |
| `annular_width`, `via_diameter`, `drill_out_of_range` | - | 39 (4) | - |
| boards fully connected | 7 | 4 | 9 |

- **Freerouting: the board edge.** Two of its five connected-but-not-clean boards miss only on
  `copper_edge_clearance` (headstage-adapter 6, USBee32-S2 27). This is the open item in #491.
- **Freerouting and KRT: starved thermals.** Tracks and vias cut the pour's spokes to a pad. Aria (1) and
  a123-battery (4) miss for nothing else on Freerouting; a123 (2) misses for nothing else on KRT.
- **KRT: the net rescue.** Its clearance errors sit on one to three nets a board. With the rescue off
  (`KICAD_NET_RESCUE=0`, `rows_krt_no_rescue.jsonl`, one route each):

  | board | clearance errors, on → off | open, on → off |
  |---|---|---|
  | USBee32-S2 | 268 → 0 | 1 → 5 |
  | 96boards-robomezzi | 262 → 0 | 0 → 7 |
  | eeg_brainboard | 332 → 5 | 64 → 10 |

  So #491's finding holds here, but its remedy does not carry over. On two D3 boards the later stages closed the net
  legally without the rescue. On two of these three they do not, and on eeg_brainboard 8 `shorting_items` appear
  instead. The rescue has to hold the class clearance, not be switched off.
- **Trouting** leaves one board with nothing at all: it ran out of the 600 s on dropbot-front-panel, where
  Freerouting left 60 open and KRT 147. It also uses the most vias: 2205 against 1628 for Freerouting on the 14 boards both finished.

## What the numbers do not say

- **One route per board and arm.** Nothing here measures the spread. A one-board difference is not a result; 7
  against 2 is five boards, and is the only router difference claimed.
- **Shared processor.** Up to three routes ran at once on 4 cores (Freerouting and two KRT lanes, then Freerouting
  and Trouting). All arms had a 600 s limit under similar load, but wall times are indicative, and a board that ran to
  its limit might do better alone: Freerouting on dropbot-front-panel, HamShield09, FaradayRF and bga216.
- **The human routing is not clean either** (4 of 15). KiCad 10 fills in limits the old files never stated
  (0.5 mm copper to edge, 0.25 mm hole clearance, 0.1 mm annular ring), and the originals break them. Compare the
  arms with one another.
- **The human column moves by 2 errors** between runs on Aria, Ttl_wlan_radar and FaradayRF. The refill or the DRC
  is not fully repeatable there. The pre-route boards were identical for all arms (`pre_sha`), and their baselines
  did not move.
- **`engine_version` in the rows** is from before its fix: read `tool:krt` as KRT 0.22.1 alone and `tool:freerouting`
  as Freerouting 2.6.0 with a KRT 0.22.1 finish. Trouting is the pinned f9c630f; its backend reports `unknown`.

## Method

- **Boards:** `scripts/corpora/pcbench_4l.json`, picked from PCBench's 130 boards with 4 or more layers by the rules in
  `2026-12-23-658-four-layer-corpus/select_boards.py` (facts in `facts.jsonl`). No router result was read for the
  pick. The BGA boards are the repository's own fixtures; they have no human routing.
- **Arms:** `tool:<engine>`, the MCP tool `autoroute(engine=…)` as an agent calls it, its DRC check and repairs on.
  Only the time limit and the placement check (a warning) differ from its defaults. `best`, `krt_then_fr` and the
  pipelines were not run.
- **Grade:** pours refilled, KiCad's DRC on the project's own rules, the pre-route board's errors subtracted **per
  kind**. New here: the pre-route board is graded with its pours filled too. **Rows of boards with pours are therefore
  not comparable with older records**: solar_charger's baseline goes from 0 errors and 293 open to 13 (all
  `starved_thermal`) and 179.
- **Command:**

      cd kicad_mcp
      .venv/bin/python scripts/router_bench.py run --corpus pcbench-4l --engines tool:trouting \
          --timeout 600 --out rows.jsonl --work <dir>
      .venv/bin/python scripts/router_bench.py report rows.jsonl

- **Versions:** KiCad 10.0.9, Freerouting 2.6.0 (`SILKREIN_FR_PASS_CAPS=off`: no memory of earlier runs, as on a
  first route), KRT 0.22.1, Trouting f9c630f.

## Next

1. Decision 1 of `design/router_gap_review_2026-12-22.md`: whether `freerouting` stays the default engine of
   `autoroute`. This record and D3 both put Trouting first; `best` already runs all of them. Needs repeats first, and a look at via count and plane use.
2. #491: the rescue at the class clearance, and Freerouting's edge clearance. Together they are what stands between the
   two routers and most of their connected boards.
3. Escape routing for the BGA boards (step 5 of the review).

# SR-2389 — can the blind judge gate a multi-sheet project? Measured 2026-11-04/05

**Yes, sheet by sheet, at the same noise floor and price as a single sheet. The whole-project stack
of rounds 1–6 cannot.** Protocol, numbers and the one open question (the partition itself) below.
Ballots, sealed keys, reports and the arm build logs: `judging/multisheet_2389/`.

## What was missing

Multi-sheet mechanics ship (`build_multi_sheet_project`, one sch_gd run per sub-sheet, SR-706 / SR-1863 /
SR-972) and are gated only on netlist parity (`test_solar_charger_hier_sch_gd_netlist_matches_spec`,
nightly). The 101 emit goldens are single sheets; `harness/render_sheets.py` copied ONE `.kicad_sch`
into a temp dir, so a hierarchical root lost its sub-sheets; rounds 1–6 judged the hierarchical arms
(rp2040_min arm C, 4 authored sheets) as `compose.sch_panel` vertical stacks of every page in one
vision-limit frame. The round-4 confabulation (`b1_pair_19`, a 108 × 90 px connector sub-sheet,
`RESULTS_JUDGE_DESIGNS.md`) is that stimulus.

## Arms and fixtures

| arm | tree | build |
|---|---|---|
| `head` | main d1836262 (2026-11-04) | `build_project(engine="sch_gd")`, defaults |
| `old` | main fa33a6eb (2026-10-05, a month earlier) | same call, same venv |
| `nosplit` | main d1836262 | `auto_split=False` |

Fixtures: `runs/rp2040_min/C/rp2040_min.spec.json` (40 parts, authored sheets mcu 17 / flash_debug 10 /
usb_power 11 / gpio_headers 2) and the four `kicad_mcp/tests/datasets/cross_sheet/*.spec.json` (3–6
parts, 2–3 sheets). The asset_tag specs (`experiments/asset_tag_ble_2026-07-25`) no longer build (a
`decouples` target missing from the spec; the `AssetTag` symbol library is gone) and were dropped.

The real-estate planner auto-splits rp2040_min's 4 authored sheets into 9 pages on `head` and `old`
alike (mcu → 2, flash_debug → 3 incl. a page holding one 3-pin header, usb_power → 3); the `nosplit`
build keeps 4 pages and took 15.3 h against 94 min (lever sweep on each ≤ 30-part sheet, box at load
60). Filed as SR-2407. Netlist partition exact and ERC clean on every build.

## Stimulus

`render_sheets.py --project` (this PR): one PNG per sub-sheet, `<project>__<sheet>.png`, each raised
to the 1400 px long edge; `compose_pairs.py` pairs by stem, so two arms with the same partition pair
sheet by sheet. `--group-splits` stacks an authored sheet's `X_p1, X_p2 …` pages into one `X.png` for
arms that split differently; `--stack` writes the old whole-project stack.

Pairs sent to the API (after the vision-limit downscale): per sheet 1070 × 629 – 2576 × 1398 px;
whole-project stack of the 9-page design 872 × 2576 px, i.e. about 400 px per page.

## Protocol

The per-PR guard unchanged: `claude-opus-5-5`, both orders (image and its mirror), disagreement =
TIE, 4 pixel-identical controls per batch, holistic LEFT / RIGHT / TIE at effort high, `--max-usd 3`.

## Results

| set | pairs | head wins / ties / losses | controls | replicate | cost (both orders) |
|---|---|---|---|---|---|
| A. per sub-sheet, head vs old | 18 (+4) | **3 / 13 / 2** | 0 false preferences (×2 runs) | 21/22 agree, **0 flips**, 1 verdict → TIE | $0.72 for 44 ballots = $0.016 / pair |
| B. per authored sheet, head (split pages stacked) vs nosplit | 13 (+4) | **2 / 11 / 0** | 0 | — | $0.30, $0.017 / pair |
| C. whole-project stack, head vs old | 5 (+4) | 1 / 4 / 0 | 0 panel; one control LR in one order (the single-order floor) | — | $0.15 |

What the judge resolved in A, on a real month of main:

- **head wins** mcu_p1, cs_power_rail sheet_aa (the rail name now sits above its arrow — SR-2310) and
  gpio_headers ("LEFT stacks every GPIO label directly on top of the connector bodies and pin numbers").
- **old wins** flash_debug_p1: "the QSPI_SS wire from pin 1 runs vertically through the stack of
  QSPI_SCLK–SD3 labels" — a regression on a hierarchical sub-sheet that no single-sheet golden carries.
- 13 TIEs, 11 of them "identical" sheets the judge describes with the same flaw on both sides (a wire
  through the SIG label on three cross_sheet fixtures, XTAL_R over R1) — the per-sheet lens reads a
  sub-sheet's defects as well as it reads a golden.

B says the split is not what hurts: the unsplit 10- and 11-part pages are "crammed into a tiny area
with many overlapping labels" and lose to their own split pages 2–0; mcu ties (split side runs wires
through decoupling bodies, unsplit side crams). SR-2407 is re-scoped on this.

C agrees with A's headline (rp2040_min: head, on the gpio block) and sees nothing else: the
flash_debug_p1 regression, the two cross_sheet rail-name wins and the mcu_p1 win are all invisible at
400 px per page. The stack is a one-defect instrument.

## Protocol for multi-sheet work (written into the judge-schematic skill)

1. Render both arms with `render_sheets.py --project`; never pair the root sheet (sheet boxes, no
   circuit — the SR-1422 vacuous-gate shape).
2. Pair per sub-sheet when the partitions match; `--group-splits` when only the auto-split differs;
   if the authored partitions differ there is no pair — the partition question is not a legibility
   pair and is still unmeasured.
3. Same judge, orders, controls and reading rules as the single-sheet guard. Fewer than 8 sheets →
   evidence, not a gate.
4. Do not use the whole-project stack.

## Noise floor against the single-sheet calibration

| | single sheet (SR-2108, 44 pairs) | per sub-sheet (this, 22 pairs) |
|---|---|---|
| replicate agreement | 41/44, 0 flips | 21/22, 0 flips |
| control false preferences (both orders) | 0 | 0 |
| cost per pair, both orders | $0.025 | $0.016 |

## Per-pair ballots

### A. Per sub-sheet, head vs old (18 sheets + 4 controls)

| sheet | sides | panel | ballots (std, mir) | judge's reason |
|---|---|---|---|---|
| rp2040_min__usb_power_p2 | head vs old | TIE | TT | The two drawings are identical in layout, connectivity and label placement, so neither communicates the circuit better. |
| rp2040_min__usb_power_p1 | head vs old | TIE | TT | The two drawings look identical: same placement, wiring and label positions, including the same overlaps (CC1 over R2, the hierarchical labe |
| cs_mixed__sheet_a | head vs old | TIE | TT | Both drawings are identical, including the same green wire running down through the SIG_AB label to pin 2, so neither communicates the circu |
| cs_two_sheet__sheet_a | old vs head | TIE | TT | The two drawings look identical, with the same placement, wiring and labels. Both share the same flaw: the vertical wire runs through the SI |
| cs_power_rail__sheet_bb | old vs head | TIE | RT | The two drawings are nearly identical. RIGHT places the +3V3 label above its arrow in the conventional position. In LEFT the label sits besi |
| rp2040_min__flash_debug_p1 | old vs head | old | LL | In RIGHT, the QSPI_SS wire from pin 1 runs vertically through the stack of QSPI_SCLK–SD3 labels, which suggests false connections and obscur |
| rp2040_min__mcu_p1 | head vs old | head | LL | The two drawings are nearly identical, but LEFT puts each +3V3 name directly above its arrow. In RIGHT the names sit beside the arrows, and |
| cs_mixed__sheet_b | old vs head | TIE | TT | The two drawings are identical. Both route the pin-2 wire up through the SIG_AB label body, so they share the same connectivity flaw and nei |
| cs_mixed__sheet_a | control | TIE | TT |  |
| cs_local_routing__sheet_a | old vs head | TIE | TT | The two drawings look identical: same placement, same wiring and the same label positions. Both share the same flaws, a wire running past R1 |
| cs_local_routing__sheet_b | old vs head | TIE | TT | The two drawings look identical: same placement, wiring and labels. The wire runs over SIG_BUS and past R3 the same way in both, so neither |
| rp2040_min__flash_debug_p3 | control | TIE | TT |  |
| cs_power_rail__sheet_bb | control | TIE | TT |  |
| rp2040_min__usb_power_p3 | head vs old | TIE | TT | The two drawings are effectively identical: the same placement, wiring and labels, with no meaningful difference in connectivity, legibility |
| rp2040_min__flash_debug_p2 | head vs old | TIE | TT | The two drawings look the same: identical placement, wiring and label positions, including the same flaws. In both, the 10k value overlaps t |
| cs_power_rail__sheet_aa | old vs head | head | RR | The two drawings are nearly identical, but in RIGHT the +3V3 label sits clear above its arrow, whereas in LEFT it crowds against the junctio |
| cs_two_sheet__sheet_b | head vs old | TIE | TT | The two drawings are essentially identical: the same layout and the same flaw, a vertical wire running through the SIG label near its tip. N |
| rp2040_min__mcu_p2 | old vs head | TIE | TT | The two drawings look identical: the same XTAL_R label overlapping R1, the same loose label placement, and the same wire routing. Neither on |
| rp2040_min__gpio_headers | old vs head | head | RR | LEFT stacks every GPIO label directly on top of the connector bodies and pin numbers, leaving the text unreadable and the connections unclea |
| rp2040_min__flash_debug_p3 | head vs old | TIE | TT | Both drawings are effectively identical: the same 3-pin connector, the same labels, ground symbol and text placement, with no meaningful dif |
| cs_power_rail__sheet_cc | head vs old | old | RR | The drawings are nearly identical. In LEFT the +3V3 text sits against its own arrow tip, a minor flaw, while RIGHT's label is clear beside t |
| cs_two_sheet__sheet_b | control | TIE | TT |  |

### B. Per authored sheet, head (auto-split pages stacked) vs nosplit (13 + 4 controls)

| sheet | sides | panel | ballots (std, mir) | judge's reason |
|---|---|---|---|---|
| rp2040_min__mcu | head vs nosplit | TIE | RL | LEFT runs long vertical wires through several decoupling capacitor bodies, which misleads about connectivity, and its xtal sheet has large o |
| rp2040_min__flash_debug | head vs nosplit | head | LL | RIGHT is crammed into a tiny area with many overlapping labels: LED_STAT over R9, QSPI_SS over 330, and GREEN over +3V3. Its wires also run |
| rp2040_min__gpio_headers | head vs nosplit | TIE | TT | The two drawings look identical. They share the same flaws: the GPIO15 and RUN labels overlap pin numbers and the connector bodies, and the |
| rp2040_min__usb_power | head vs nosplit | head | LL | RIGHT is cramped, with many text collisions (AMS1117-3.3 over the 10uF value, USB_DM over a USB_CONN_DP label, USBLC6-2SC6 over the VBUS lab |
| cs_power_rail__sheet_aa | control | TIE | TT |  |
| cs_two_sheet__sheet_b | nosplit vs head | TIE | TT | The two drawings are identical. In both, the LOAD_B wire runs vertically through the SIG label body, so neither has an advantage. |
| cs_mixed__sheet_b | nosplit vs head | TIE | TT | The two drawings are effectively identical. Both route the pin-2 wire up through the end of the SIG_AB label to reach SIG_LOCAL_B, so they s |
| cs_local_routing__sheet_a | nosplit vs head | TIE | TT | The two drawings are identical in layout, wiring and label placement, so neither communicates the circuit better. |
| cs_local_routing__sheet_b | head vs nosplit | TIE | TT | The two drawings are essentially identical: same placement, same wiring, and the same flaws (the SIG_BUS label overlapping R3's lead, and a |
| cs_power_rail__sheet_bb | control | TIE | TT |  |
| cs_mixed__sheet_a | nosplit vs head | TIE | TT | The two drawings look identical. Both share the same flaw: the green wire from pin 2 runs up through the end of the SIG_AB label's outline, |
| cs_power_rail__sheet_aa | nosplit vs head | TIE | TT | Both drawings appear identical, with the same symbol placement, wiring, power and ground symbols, no-connect markers and text positions, so |
| cs_two_sheet__sheet_a | nosplit vs head | TIE | TT | The two drawings are effectively identical: the same layout, the same routing (including the wire crossing the SIG label) and the same text |
| cs_mixed__sheet_a | control | TIE | TT |  |
| cs_power_rail__sheet_bb | head vs nosplit | TIE | TT | The two drawings look identical: the same +3V3 and ground connections, the same no-connect markers, and the same label placement, so neither |
| cs_power_rail__sheet_cc | head vs nosplit | TIE | TT | Both drawings are identical: the same connector with the +3V3 symbol at the top pin, the ground symbol at the bottom pin, no-connect marks o |
| rp2040_min__usb_power | control | TIE | TT |  |

### C. Whole-project stack, head vs old (5 + 4 controls)

| sheet | sides | panel | ballots (std, mir) | judge's reason |
|---|---|---|---|---|
| cs_local_routing | head vs old | TIE | TT | Both drawings have the same layout, labels and connections; the only difference is how the short resistor-to-ground segments are rendered, w |
| cs_two_sheet | control | TIE | TT |  |
| rp2040_min | head vs old | head | LL | In RIGHT's gpio block, the GPIO net labels sit on top of the J3/J4 connector bodies and pin numbers, making them illegible and their pin att |
| cs_mixed | head vs old | TIE | RT | The two drawings are nearly identical. RIGHT has a slight edge because its SIG_AB labels and power flag sit on short wires clearly tied to t |
| cs_power_rail | old vs head | TIE | RT | Connectivity and text are clean in both drawings, but RIGHT draws the ground symbols pointing down and places the +3V3 labels neatly above t |
| cs_mixed | control | TIE | LR |  |
| cs_local_routing | control | TIE | TT |  |
| cs_power_rail | control | TIE | TT |  |
| cs_two_sheet | head vs old | TIE | TT | Both drawings have the same layout, with the same routing and label placement. In each, the feedback wire passes through the SIG label in th |

# #130 phase 1: redundant-name detector, ballot-3 check and corpus census

Detector: `packages/silkroute-schematic/src/silkroute/schematic/authoring/sch/redundant_names.py`
(report-only: nothing in the product imports it, and `test_nothing_in_the_product_reads_the_detector`
enforces that). Tests: `kicad_mcp/tests/test_redundant_names_130.py`.

A *naming item* is a local label or a rail power glyph (PWR_FLAG excluded). The detector flags a
naming item whose wire run already carries a same-text naming item within `MAX_PATH_MM` along the
wire:

| sub-type | what | issue clause |
|---|---|---|
| `label_dup` | a local label repeated on its own run | (a) |
| `power_dup` | a second glyph of the same rail on one run | (b) |
| `rail_label` | a local label naming a rail whose glyph is on the run (e.g. a GND label by a GND symbol) | (b) |

A run follows KiCad's bonding rules. Wires bond at shared endpoints and at junction dots, not at a
dotless T. Labels and pins bond anywhere along a wire. Two same-text labels on different runs are
a join and are never grouped. Global and hierarchical labels are never naming items. With n
same-text items on one run, n - 1 instances are reported: the edges of a minimum spanning tree over
wire-path distance, rooted at a glyph when there is one.

Reproduce (repo root, `PY=kicad_mcp/.venv/bin/python`, `PYTHONPATH=kicad_mcp`):

```
$PY experiments/redundant_names_130/ballot3_check.py      # needs ballot 3's built sheets (local store)
$PY experiments/redundant_names_130/census.py <out_dir>    # the committed goldens only
$PY experiments/redundant_names_130/eyeball.py <label> <sheet.kicad_sch>[:x,y[:x2,y2]] ...
```

## 1. Ballot 3 (`experiments/human_anchor_sch3_3598`)

Each defect sheet was rebuilt from its clean sheet with `inject.apply_ops`, and all 39 rebuilds
matched the stored ballot sheet byte for byte. Instances are counted on the defect side and minus
any already on the clean side. No clean sheet has any instance.

The human's free-text reason names redundancy on **6 pairs**: "unnecessary", "duplicate",
"redundant" or "not needed". The issue says 7. The seventh is probably p13 / d19 ("weird 3V3
netlabel on A"), which does not use one of those words. The detector fires on it too.

| pair | injected as | human vote | human reason | instance (path / euclid mm) |
|---|---|---|---|---|
| d10_debug_header_cortex10 | inter_net_power_symbol_overlap | clean | duplicate 3V3 label on P1 | power_dup +3V3 27.94 / 12.70 |
| d18_mcu_quad_decoupling | label_over_label | clean | redundant GND netlabel on A | rail_label GND 12.70 / 12.70 |
| d21_ldo_3v3_board | label_inside_body | clean | duplicate VIN on B | label_dup VIN 35.56 / 26.15 |
| d24_usb_front_end_c | label_over_annotation | clean | GND netlabel on U2 not needed | rail_label GND 0.00 / 0.00 |
| d29_usb_front_end_c | label_over_pin_text | clean | unnecessary GND netlabel | rail_label GND 2.54 / 2.54 |
| d30_ldo_3v3_board | label_over_pin_text | clean | GND netlabel is unnecesssary | rail_label GND 2.54 / 2.54 |
| d19_usb_front_end_c | label_inside_body | clean | weird 3V3 netlabel on A | rail_label +3V3 10.16 / 6.48 |
| d22_common_source_amp | label_over_annotation | clean | weird OUT netlabel on B | label_dup OUT 7.62 / 7.62 |
| d23_flasher_astable | label_over_annotation | clean | GND label overlap on A | rail_label GND 1.27 / 1.27 |
| d17_i2c_bidir_ports | label_over_label | clean | SCL SDA overlap | label_dup SCL 7.62 / 7.62 |
| d11_mcu_quad_decoupling | inter_net_power_symbol_overlap | TIE | | power_dup GND 6.35 / 6.35 |
| d12_ldo_3v3_board | inter_net_power_symbol_overlap | TIE | | power_dup GND 5.08 / 3.59 |
| d16_debug_header_bdm26 | label_over_label | TIE | | label_dup DSO 6.35 / 6.35 |
| d20_debug_header_cortex10 | label_inside_body | TIE | | rail_label +3V3 25.40 / 11.36 |
| d28_flasher_astable | label_over_pin_text | TIE | | rail_label GND 6.35 / 5.24 |

The other 24 defect pairs (reroutes, field moves, glyph rotations) have **no instance**.

- **Hit rate on the pairs the human named: 6 of 6** at the chosen cap (38.1 mm). At 12.7 mm it would
  be 4 of 6: d10 and d21 sit at 27.94 and 35.56 mm along the wire. The cap was chosen *from* these
  pairs (section 3), so 6 of 6 is a fit, not a prediction.
- **The detector fires on all 15 `add_label` / `add_power` injections.** That follows from how they
  were made: `inject.py` adds "a same-net label on a wire of net T" or "a second glyph of the same
  rail". The human preferred the clean side on 10 of the 15 and tied on 5. The ties sit at
  5.08-25.40 mm, inside the range of the objections, so **distance does not separate the noticed
  repeats from the unnoticed ones.** The data does not show what separates them; n = 15.
- Eyeballed: all 15 rendered and circled (red = redundant item, blue = the item it repeats). All 15
  are true positives: the item is on the same drawn run as the item it repeats, and dropping it would
  leave the net named and connected. The renders are under
  `kicad_mcp/renders/schematic/2026-12-16/redundant-names-130-ballot3/` (gitignored, not in the PR).

## 2. Corpus census (the committed goldens)

Every `kicad_mcp/tests/goldens/sch_gd_emit/{,hier/}*.canon.sch`: **122 sheets**, 101 flat and 21
hierarchical. These are the shipped sheets with their uuids set to placeholders. The census gives
each placeholder a fresh uuid so the parser can key items apart. Geometry is untouched. The detector
ran with no distance cap.

| sub-type | instances | sheets |
|---|---|---|
| label_dup | 0 | 0 |
| power_dup | 0 | 0 |
| rail_label | 0 | 0 |
| **all** | **0** | **0** |

**The shipped corpus never draws one name twice on one wire run, at any distance.** This was
cross-checked with the scorer's existing `wire_detour.wire_runs`, which bonds at endpoints only. It
also finds 0 runs with a repeated name on the 122 sheets, and it finds 6 on the ballot defect sheets.
The other 9 ballot labels sit on a wire's interior, which `wire_runs` does not attach. That gap is
why this detector builds its own graph.

So the distance distribution of *redundant* instances is empty. Every ballot-3 redundancy was
injected. The emitter does not produce any.

### The negative class: the same name on separate runs (joins)

That is how labelled nets connect, and the detector never flags it. For each naming item, the
census measured the straight-line distance to its nearest same-text item on another run. This is
the population that a proximity-only rule, one that ignored the run, would flag by mistake:

| nearest same name on another run, within | items | sheets | label-label / glyph-glyph |
|---|---|---|---|
| 2.54 mm | 106 | 14 | 94 / 12 |
| 12.7 mm | 484 | 46 | 238 / 246 |
| 38.1 mm | 967 | 103 | 414 / 553 |
| any | 1197 | 107 | |

Eyeballed: the 6 closest (2.54 mm), rendered under
`kicad_mcp/renders/schematic/2026-12-16/redundant-names-130-corpus-joins/`. They are tps7h4012
SW x12 and PVIN x5, lt3045 VIN x3, adp5052 GND glyphs, tps65263 VOUT1, usb_front_end_c D-/D+ (USB-C
A/B pins), and timer_555_pwm TIMING on THRES/TRIG. Every one is a column of per-pin labels on
adjacent pins of one multi-pin net. Each label is its pin's **only** connection, so none is
redundant under the issue's definition, and the detector correctly leaves them alone: 6 of 6 true
negatives.

A reader may still find a column of eight `SW` labels repetitive. That is a different defect
("bridge the pins, keep one name") and a different repair: it adds wire. #130 does not cover it.

## 3. The distance threshold

`MAX_PATH_MM = 38.1` (30 grid pitches), measured along the wire.

- The corpus has no instance to calibrate on. Every value of the cap gives the same corpus result (0).
- In ballot 3 the human objected to repeats from 0 to 35.56 mm along the wire, and objected to none
  further out (none existed). 38.1 mm is the first grid multiple past 35.56 mm, plus two pitches.
- The issue's exemption, "one name on a long run where a reader needs it twice", is **not observed
  anywhere**: no corpus sheet and no ballot sheet shows it. 38.1 mm is therefore an upper estimate
  that one ballot sets, not a measured boundary. Instances beyond it are still reported, with
  `flagged: false`.
- Path, not straight-line distance: the issue asks for a "short wire distance". On the ballot the
  two differ only on d10 (27.94 / 12.70) and d21 (35.56 / 26.15), and the cap covers both.

## 4. Unverified

- Large fixtures (`solar_charger_full`, `solar_charger_pd`, `solar_mcu_display`) have no committed
  golden and were not emitted. Their emits take hours each.
- The census reads the committed canon goldens and does not re-emit them. They are what the golden
  gate holds the emitter to, but a fresh `build_project` with non-default levers was not censused.
- The detector *assumes* that a pin on a wire's interior bonds to the wire, as a label does. This was
  not checked against KiCad's netlister. No case in the corpus or the ballot depends on it. If KiCad
  disagrees, only `run_graph`'s `extra_points` changes.

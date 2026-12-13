# SR-2004 — arm E on a fresh circuit (rs485_node), after the round-4 fixes

One example run, not a round: one circuit, one caller (Opus 5.5, authoring directly), no judges. Code under test:
`origin/main` @ ab7832d0 (round 4 ran at 1d6feb43; SR-1965–SR-1976 and SR-1991–SR-1995 merged since). Run 2026-10-09.

## Circuit and why
`specs/rs485_node.spec.json` (generator: `make_circuit.py`): ATmega328P (TQFP-32) + MAX485E, 12 V → NCP1117-5.0 →
MCP1700-3.3, AVCC through a ferrite bead, 16 MHz crystal, 2x3 ISP header, 6-pin sensor header, 5-pin analog header,
4-way terminal block, reset switch, three LEDs. **45 parts, 30 nets, 2 layers**, stock KiCad 10 libraries.

Chosen because none of its ICs, connectors or nets appear in rp2040_min / afe4ch / daq_node, no fix was developed
against it, and it puts the fixed mechanisms under load without contrivance:
- three headers and a terminal block with **power and signal pins adjacent** (+12V/GND/A/B; +3V3/SDA/SCL/INT/GND/+5V;
  +5V/AIN0..2/GND; a two-sided 2x3 with +5V above MOSI) — SR-1991;
- an MCU symbol with **stacked VCC pins 2.54 mm from AVCC**, and AVCC a wired (non-rail) net — SR-1970;
- six rail-side caps on two LDOs and a bead-filtered supply — SR-1967, SR-1853, SR-1976;
- 0.8 mm TQFP instead of the 0.4 mm QFN whose escape decided every round-4 rp2040/daq board, so routing completion
  measures the placement and not that one escape.

## Arms
| dir | what |
|---|---|
| `E_opus/` | arm E: 39 `draw` entries (16 `place`, 23 chains) + 45 locked footprints; `subsystem` tags and `label_outward_justify` pinned, as the round-4 Opus arms did |
| `BASE_same_kwargs/` | control: the shipped E spec with **only `draw` removed**, same kwargs (lever pinned in both arms) |
| `BASE_default/` | the pristine spec, no tags, no lever, `auto_split=False` — and `strict_wire_on_pin=False`, because the default call is refused (D1) |

No hand-authored arm A and no earlier E exist for this circuit.

## Measured
`harness/evaluate.py` (`eval_summary.json`), `score_lenses.py` (`score_lenses.json`), `result.json`, `erc.json`,
`drc.json`. Lex = (lethal, hard, soft, cosmetic). The board is the same locked placement in E and the control
(the control's unrouted board is byte-identical to E's), so board numbers are given once.

| | E_opus | BASE_same_kwargs | BASE_default |
|---|---|---|---|
| build | ok, 32.6 s | ok, 127.6 s | default call **refused** (D1); ok with `strict_wire_on_pin=False`, 350.9 s |
| paper | A4 | **A2** | A3 |
| `netlist_partition` ok / merged / split / renamed / `names_checked` | ok / 0 / 0 / 0 / true | ok / 0 / 0 / 0 / true | ok / 0 / 0 / 0 / true |
| netlist exact (kicad-cli vs spec) | yes | yes | yes |
| ERC errors / warnings | 0 / 1 | 0 / 2 | 0 / 2 |
| `draw` entries / posed / declined / drifted / anomalies | 39 / 39 / 0 / 0 / 0 | — | — |
| build lethal scans: wire_on_pin / visual_short / wire_on_body | 0 / 0 / 0 | 0 / 5 / 9 | 2 / 7 / 9 |
| lex, production lens, no spec (= `evaluate.py`) | **(0, 2, 44, 37)** | (9, 16, 47, 78) | (12, 22, 43, 57) |
| lex, eyeball lens, no spec | **(0, 4, 11, 39)** | (8, 20, 20, 83) | (12, 39, 19, 53) |
| lex, production lens, with spec | (0, 11, 47, 37) | (9, 24, 48, 78) | (12, 31, 44, 57) |
| lex, eyeball lens, with spec | (0, 13, 14, 39) | (8, 28, 21, 83) | (12, 48, 20, 53) |
| wires / labels / global labels / power symbols | 100 / 20 / 26 / 56 | 100 / 38 / 26 / 56 | 94 / 36 / 26 / 57 |

Board (E): 45/45 locked anchors honoured (0 position mismatches against the routed file), `placement.legal` true,
score (0,0,0,0), `outline_fit.ok`; route through `route_serial.py`: 1 attempt, Freerouting, 19.1 s, 0 s queue;
**DRC 0 errors, 20 `silk_overlap` warnings, 0 unconnected, parity 0**; 241 segments, 35 vias, 663.6 mm.
**Fab-clean** in round 4's sense (exact netlist, 0 DRC errors, 0 unconnected).

Reading the "with spec" rows: 9 of E's HARDs are `critical_attach_far`; 2 are real (the crystal block is 48–56 mm
from U1) and 7 are D9. The baselines carry 8 and 9 `critical_attach_far`, mostly the same misreading.

## What the renders show
Committed copies in `renders/`; the same files are under
`kicad_mcp/renders/{schematic,pcb}/2026-10-09/arm-e-r5-rs485_node/` in the worktree (git-ignored).

- `E_opus_sch.png` — one A4 sheet, five titled frames that do not overlap, power row left-to-right, each block
  wired locally and joined by labels. Ugly: the MCU is a label farm (3 of 23 connected pins have a wire); the
  crystal is a labelled block 50 mm from its pins; vertical label flags on short nets (STAT, STAT_LED, TX_LED,
  PWR_LED, AVCC over L1's value); at J4 a flag lies across two other nets' wires
  (`E_opus_zoom_J4_added_global_label_over_wires.png`); J3's GND glyph is drawn inside the connector
  (`E_opus_zoom_J3_gnd_glyph_in_mirrored_connector.png`); U4's value sits on its +5V symbol
  (`E_opus_zoom_power_row.png`); two +5V symbols 10 mm apart on one drawn run; C4 parked at U1's lower-left corner.
- `BASE_same_kwargs_sch.png` — A2, the headers frame covers the MCU and clock frames, RS-485 parts scattered in a
  column, wires through U1's body. `BASE_default_sch.png` — A3, two frames named `subsystem_0/1`, labels inside
  connector bodies, a GND glyph on the RS485_A label (`BASE_default_zoom_J1_gnd_glyph_on_RS485_A_label.png`), a +5V
  wire through two pin stubs of the ISP header (`BASE_default_zoom_J2_wire_rakes_pin_stub.png`).
- `E_opus_pcb.png`, `E_opus_pcb_F_Cu.png`, `E_opus_pcb_B_Cu.png` — parts where the constraints put them, all copper on
  F.Cu over a solid GND pour on B.Cu. Ugly: an empty band right of the MCU (the board could be about 15 mm narrower),
  +5V crossing the board as two long diagonals, reference + value silk on every part overlapping its neighbours.
- `E_opus_iter_v2s_frame_swallows_MCU.png` (D2), `E_opus_iter_v1_first_build.png`, `probe_p1_place_follows_chain.png`.

## Do the fixes hold here?
| issue | exercised by | result (measured) |
|---|---|---|
| SR-1965 chain anchored on a follower | P1: `R10.2: series D6` with R10 placed below chain-posed D3 | holds — D6 ships 10.16 mm right of R10 at its followed position, netlist exact |
| SR-1966 place listed before its reference | P6: the 16 `place` entries reversed | holds — sheet byte-identical to the shipped one |
| SR-1967 `label` on a rail | shipped: `U3.2 … label` (+5V), `U4.2 … label` (+3V3) | holds — runs kept, end on rail symbols, `renamed` [], parity 0 |
| SR-1968 / SR-1994 / SR-1995 locked collisions, off-board, labels | P2: C7 on U2, J3 over the edge; v3: 8 spacing-only pairs | holds — `legal` false, both named, KiCad verdict per pair; spacing-only stays legal (but see D12) |
| SR-1969 `schematic=False` board | P3 | holds — byte-identical to the full build's board, `schematic_sync.source == "spec"` |
| SR-1970 rail vs posed wire | shipped: AVCC wire 2.54 mm from the stacked VCC pins | no rail drawn across a posed wire; a PWR_FLAG landed on the +5V glyph in v1–v3 (D6) |
| SR-1971 / SR-1993 `route_serial` | one route, JDK exported inside `route.sh` | no wait, no deadlock — the ceiling and the old false positive were **not** exercised |
| SR-1974 `renamed` / `names_checked` | every build | `names_checked` true, `renamed` [] — never contradicted by `--schematic-parity` (0) |
| SR-1858 / SR-1976 place follows a moved reference | P1 (chain-posed leaders), P7 (recognizer-posed C7) | holds — `followed`, 0 drift, R10 ships centred above C7; the `reference` / held records are not in `result["draw"]`, so the hold itself was not observed |
| SR-1991 GND glyph on the next pin's label | E; both no-draw builds | **does not hold on the no-draw path** (D3, cf. open SR-2002); E has none |
| SR-1992 synthetic `Subsystem` field | v2 (no tags) | holds — 0 `Subsystem` properties in sheet and board; the `subsystem_0/1` frames remain (D14) |

## Defects
None fixed, none filed. "New" = not one of SR-1965–SR-1976 / SR-1991–SR-1995. All paths are under `E_opus/` unless noted;
`./run.sh <script>` sets this worktree's `PYTHONPATH`.

**D1 — the default build of this spec is refused. New.**
`./run.sh probes/p4_default_call.py` (`build_project(spec, out, "rs485_node")`, no kwargs) → `ValueError: 2 LETHAL
wire-on-pin … wire '' rakes pin stub 'J2.4'` after 117 s (`probes/p4.log`); same with `auto_split=False`
(`../BASE_default/build_default_strict_REFUSED.log`). The +5V wire from J2.2 runs down through the stubs of J2.4
(MOSI) and J2.6 (GND) (`renders/BASE_default_zoom_J2_wire_rakes_pin_stub.png`). The refusal is right; the defect is
that the default pipeline draws it. The refused sheet and board are left in `out_dir`. Does not reproduce on 2- and
3-part specs with the same header (`probes/p5.log` — below the 30-part gate the selector turns on
`label_outward_justify`), nor with tags + the lever pinned (`../BASE_same_kwargs`). Expected: a default call on a
45-part spec returns a sheet.

**D2 — a subsystem frame is lifted over a neighbouring block. New. In E iterations and in the no-draw control.**
Repro: `probes/repro_frame_lift_v2s.spec.json` with `build.py`'s kwargs. Observed: frame "Sensor + analog headers"
y 54.96…188.86 mm while its nine parts span y 162.56…172.72; its title bar is drawn across U1
(`renders/E_opus_iter_v2s_frame_swallows_MCU.png`). Same in `renders/BASE_same_kwargs_sch.png`. Expected: a frame
around its own parts. Mechanism — read from `sch_gd/serialize_frame.py`, consistent with the workaround, **not**
isolated by a single-change build: `_expanded_subsystem_boxes` unions each power glyph into the subsystem of the
nearest body *centre*; U1 is 76 mm tall, so the GND glyph under it is nearer to R2 than to U1's centre and the
headers box grows up to U1's foot; `_lift_title_strips_clear_of_bodies` (SR-820) then finds U1's body in the title
strip and lifts the box top above U1. Workaround used: an MCU-tagged part (C4) near U1's lower-left corner.

**D3 — SR-1991's class still ships when nothing is posed. Looks like SR-1991 not generalising; open issue SR-2002 (filed by another session) describes the same residue — these are two more instances for it.**
`../BASE_default`: lethal `power_glyph_on_label`, GND glyph of J1.2 on J1.3's `RS485_A` label at (143.51, 137.82)
(`renders/BASE_default_zoom_J1_gnd_glyph_on_RS485_A_label.png`). `../BASE_same_kwargs` (lever on): two — J1.2 on
`RS485_A` at (196.85, 325.78) and J3.5 on `SENS_INT` at (262.89, 314.38). Both are `ok: true` builds; items in each
dir's `score_lenses.json`. Same shape as SR-1991 (a header's GND pin beside a signal pin, 2.54 mm pitch). Expected:
`refine_glyph_off_label` (SR-2001) moves the glyph or the build says it could not. Not seen in E (lethal 0).

**D4 — a power glyph on a `mirror: "y"` placed connector points into the part. New.**
Shipped spec: `{"place": "J3", …, "mirror": "y"}`. `power:GND` for J3.5 is at the pin tip (44.45, 173.99) rot 270,
drawn over the pin stub and the pin numbers 5/6 (`renders/E_opus_zoom_J3_gnd_glyph_in_mirrored_connector.png`); on
the unmirrored J1 the same rotation points away from the part. Neither lens nor any build scan reports it.
Expected: the glyph outside the part. Cause not looked for.

**D5 — a `gap` ending exactly on a pin of its own net is declined as a foreign pin. New.**
Repro: `probes/repro_gap_onto_same_net_pin_tip_v7.spec.json`; the entry is `{"anchor": "U3.2", "chain": [gap 5.08,
shunt_down C9, gap 7.62, shunt_down C10, gap 22.86, label]}` and U4.3 (+5V, the chain's net) sits at the end point.
Observed: `draw[20] declined: posed wire (236.22, 6.35)->(259.08, 6.35) crosses foreign pin tip U4.3`
(`probes/repro_gap_onto_same_net_pin_tip_v7.log`). Loud, as declines should be. Expected: a connection, or a message
that does not call a same-net pin foreign.

**D6 — a PWR_FLAG is put on a posed wire on top of the next pin's rail glyph. New (neighbour of SR-1970).**
Repro: `probes/repro_pwr_flag_on_rail_glyph_v3.spec.json`. Observed: `lethal_visual_short` overlay
`inter_net_power_symbol_overlap` "'+5V' glyph overlaps power_symbol 'AVCC'" at U1's VCC (pins 4/6) and AVCC (pin 18)
columns, with `ok: true`; the same item is listed twice when `subsystem` tags are present (v2s, v3) and once
without (v1, v2). Gone in v4–v8 after C4 moved, so placement-sensitive; the shipped sheet does not have it.

**D7 — `one_global_label` adds flags onto foreign wires and captions. Known class (round 4, "the finish"), still there.**
Shipped sheet: the added `AIN1` flag at J4.3 hangs across the AIN2 wire and the GND wire of pins 4 and 5 — not
priced by either lens (`renders/E_opus_zoom_J4_added_global_label_over_wires.png`); `AVCC` over L1's value and a wire
through R13's reference are priced HARD by the eyeball lens and ship. `result.json` → `one_global_label.added`:
AIN0, AIN1, AREF, PWR_LED, STAT, STAT_LED, TX_LED — every one a net the chains had fully wired.

**D8 — a `to` onto a rail pin is recorded `posed` and draws nothing. New (possibly intended; then under-reported).**
Repro: `probes/repro_to_on_rail_draws_nothing_v6.spec.json`, entry `U3.2: gap, shunt_down C9, gap, shunt_down C10,
to U4.3`. Observed: `decision: posed`, `adopted []`, `left to the router ['+5V', 'GND']`; no wire of the run is on
the sheet, C9, C10, U3.2 and U4.3 each get a +5V symbol. Ending the same run on `label` keeps the wires (shipped).
Expected: the run drawn, or a record that says it was dropped.

**D9 — `critical_attach_far` misreads roles. New (scorer; with-spec lenses, all three sheets).**
`score_schematic(sch, spec, lens="eyeball")` on the shipped sheet: "oscillator L1 is 22.5 mm from U1", "load_cap C9
is 129.6 mm from L1", likewise C3, C4, C7, C10 — L1 is a `Device:FerriteBead` on AVCC and those are +5V decoupling
caps. 7 phantom HARDs in E; the baselines list the same L1 / decap pairs among their 8 and 9 (`score_lenses.json`).

**D10 — ERC `lib_symbol_mismatch` on `Interface_UART:MAX485E` in every build. Not classified.** `erc.json` in all
three dirs. Whether the stock symbol or the emitter's copy is off was not checked.

**D11 — no-draw builds ship a 0.0254 mm wire. New.** ERC `unconnected_wire_endpoint`, "Vertical Wire, length
0.0254 mm", in `../BASE_default/erc.json` and `../BASE_same_kwargs/erc.json`; not in E.

**D12 — the placer's "courtyards overlap" for through-hole connectors is not the footprint's courtyard. New, minor.**
v3 constraints (D2 at x = 11.0): `locked_overlap J1/D2 … courtyards overlap 1.213 mm²`, `kicad: spacing_only`, where
the two `F.CrtYd` boxes are 1.6 mm apart (J1 x ≤ 7.8, D2 x ≥ 9.4). P2: J3 at (69.6, 4.5) reported as courtyard
(67.55, 0.92)–(71.64, 19.25); its `F.CrtYd` is (67.83, 2.73)–(71.37, 18.97). `legal` stays true and the KiCad label
is right (SR-1995 holds); the sentence and the non-zero score are what mislead.

**D13 — a placed part's value is drawn on its own power glyph. Known class.** U4 `MCP1700-3302E` on the +5V symbol
at U4.3 (`renders/E_opus_zoom_power_row.png`).

**D14 — with no `subsystem` in the spec the sheet still carries frames titled `subsystem_0` / `subsystem_1`, and on
a posed sheet they overlap. Pre-existing; not what SR-1992 fixed; open issue SR-2003 covers the title.** `renders/E_opus_iter_v1_first_build.png`.

**D15 — above the 30-part gate nothing turns on `label_outward_justify`. Known (SR-1866).** Without it (v2): TXD
rotated onto U2's edge, MISO's flag vertical through J2; with it both are clean.

**D16 — the power pass's GND bus "rides" U3's body. Minor.** `lethal_wire_on_body` 1 with `ok: true` in v4–v6 ("wire
rides body 'NCP1117-5.0_SOT223' edge 1.91mm"); gone once the +5V run was drawn; also in the control.

## Not verified
- Run-to-run variance: one run, one caller, no blind judging — "better than the baselines" rests on the lex and on my
  own reading of the renders.
- No comparison against a hand-authored sheet, which is what round 4's gate was about.
- D2's mechanism (code reading + one multi-change workaround); the causes of D4, D6, D10, D11, D12, D16.
- Whether D1, D3 and D11 reproduce at other sizes or on other headers; D1 was not minimised.
- SR-1976's hold record and SR-1853's `held` records (not visible in `result`), SR-1993's ceiling, SR-1971's old false positive.
- The route was run once; whether the placement routes clean on every attempt was not tested.
- Nothing was opened in the KiCad GUI; nothing was fabricated-rule-checked beyond kicad-cli DRC with the project's rules.
- Token cost was not measured.

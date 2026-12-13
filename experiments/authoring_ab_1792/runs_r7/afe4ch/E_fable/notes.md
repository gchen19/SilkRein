# afe4ch — arm E ("agent layout, MCP mechanics"), round 7 (SR-2378)

Model: claude-fable-5-1. Code under test: `~/SilkRoute` (main @ 16aeaf4c).
Work dir: this directory. Live MCP server not used; tool functions called from Python on the checkout.

## Final numbers

| signal | value |
|---|---|
| ERC (`kicad-cli sch erc --severity-all`) | **0 violations** (0 errors, 0 warnings) — `erc.json` |
| DRC (`kicad-cli pcb drc --schematic-parity --refill-zones --severity-all`) | **0 errors**, 24 warnings (all `silk_overlap`: reference text on a compact board), 0 unconnected, 0 parity — `drc.json` |
| unconnected items | **0** |
| schematic parity | **0** items (`--schematic-parity`) |
| router | `autoroute(engine="best")` via `route_serial.py`: all three arms finished DRC-clean with 0 unconnected; **freerouting** kept (29 vias / 587.9 mm vs KRT 42 vias / 586.7 mm); 54.8 s wall, no foreign-FR wait |
| `build_project` netlist_partition | checked, ok, 0 merged / 0 split / 0 renamed, 115 pins compared |
| sch_gd lethal families | wire_on_pin 0, visual_short 0, wire_on_body 0, other 0 |
| `draw` entries | 32 / 32 posed, drift {} (final build v4) |
| board placement | `legal: true`, board_score total 0 (0 locked overlaps, 0 keep-out notes), 42/42 refs locked |

## Files

* `afe4ch.spec.json` — the given spec with U1 expanded to the per-unit form (units 1–5), `board.size_mm = [64, 38]`, and 32 `draw` entries (my schematic layout). Parts/nets verbatim.
* `afe4ch.constraints.json` — one `fixed` entry (x, y, rotation, `lock: true`) for every one of the 42 footprints (my board layout).
* `make_spec.py` — generates both files from the given spec (the layout is expressed as code: channel block + mirror per quadrant). `build.py` — the build/render driver.
* `afe4ch.kicad_pro / .kicad_sch / .kicad_pcb` — final project, routed (single sheet, A4). `afe4ch_unrouted.kicad_pcb` — the pre-route board as built.
* `erc.json`, `drc.json`, `afe4ch_routed.kicad_pcb.route.json` (router record).
* Renders looked at: `sch_v1.png … sch_v4.png`, `pcb_v1.png … pcb_v4.png`, `pcb_routed*.png`.
* `build_v1..v4.json/.log` — every `build_project` result, including the declines that drove the iteration.

## How the layout was expressed

**Schematic (all 46 bodies placed by me, through `draw`):**

* Four op-amp gates in one column: `place U1#u2 below U1#u1 gap 22.86`, …, supply unit `U1#u5` below `U1#u4`, `C9` right of it.
* Per channel, three chains anchored on the gate's pins:
  * `+` pin → 12.7 mm run → `branch`: [`shunt_down` C_in, `series` R_in, `label` AINk_RAW] and [`to` D_clamp.3] — so AINk_F is fully drawn and *claimed* (cap down, clamp COM up, series R left, input label).
  * out pin → 5.08 → `branch`: [`series` R_out, `shunt_down` C_out, 5.08, `label` ADCk] and [`shunt_down` R_fb] — AMPk claimed.
  * `−` pin → 2.54 → `branch`: [`to` R_fb.2, corner `vh`] (the feedback loop drawn under the body) and [5.08, `shunt_down` R_gnd] — FBk claimed.
  * clamp: `place Dk above U1#uk, align pin:U1.+=Dk.3` (COM over the `+` pin column).
* J1 `place left of U1#u2, mirror y` (pins face the channels); U2 `right of U1#u2, align pin:U1.7=U2.5`; pull-ups as a staircase of three `shunt_up` chains off U2.2/.10/.9 with gaps 2.54/12.7/22.86 so no column crosses an upper row; C10 `left of U2`; J2 `right of U2`; U3 `below U2` with VI ← C11 ← `+5V` and VO → C12 → [R17 → D1 placed below it] → `+3V3` chains.
* `override: true` on every entry (the `opamp_noninverting` and `rc_lowpass` recognizers fire on this circuit and otherwise win).

**Board (every footprint locked):** U1 at the centre rotated 90° so pins 1–7 are the bottom row and 8–14 the top row — each channel's out/−/+ pins are then three consecutive pads on one edge and the four channel blocks sit in the four quadrants around U1 (one block defined, mirrored per quadrant with pad-direction-derived rotations). J1 on the left edge, J2 on the right edge, U2 (rot 90) right of U1 with the anti-alias RCs at its input rows (top row for AIN2/3, bottom for AIN0/1), U3 + C11/C12 in the top-right corner, LED beside the host header, C9 under U1's V+ pin, C10 above U2's VDD. 64 × 38 mm, 2 layers, GND pour (`generate_pours=True, pour_thermal=False`).

## Where the tools did NOT do what the layout said (and what it took)

1. **Recognizers outrank poses unless told otherwise.** v1: 12 of 27 entries declined — `opamp_noninverting` and `rc_lowpass` had already drawn the gates/RCs, including the unit stacking (`place U1#u2 below …` declined because the recognizer "already draws U1#u2"). One `override: true` per entry fixes it; it is loud and documented, but on this circuit it means *every* entry needs the flag, so "override" is effectively the arm-E default.
2. **A `place` relative to a part the same chain reads is measured from the pre-chain position.** v1 placed each clamp `above C_in, align pin:C_in.1=D.3`; the chain that poses C_in also ends `to D.3`, so D stood off C_in's *provisional* spot (record: "leader C1 is posed by draw[5], but draw[5] reads D2 first"). Re-anchored the clamps on the gate (`above U1#uk, align pin:U1.+=D.3`) — a part no chain moves — and let the `to` leg run up the cap's column and over.
3. **A shunt never advances the node.** v1/v2's feedback divider as `shunt_down R_fb` → `shunt_down R_gnd` declined ("R3 has no pin on net AMP1") and so did the LED as `shunt_down R17` → `shunt_down D1` ("D1 has no pin on +3V3"). Nothing in the grammar table says that in so many words. Fix: feedback as a second chain anchored on the `−` pin that runs `to R_fb.2`; LED as R17 shunt + `place D1 below R17, rotation 90` (its 2.54 mm LED_PWR wire is then the router's).
4. **A posed cap on the `+` row gets hit by the `−` row's stub.** With a 7.62 mm input gap the (recognizer/router) `−` wire ran through C_in's body and the whole input chain declined; 12.7 mm cleared it. Channel 2's output chain still only posed on the ORDER-BOUND retry and re-ran the feedback chain (SR-2150) — it worked, but it is a reminder that chain order and neighbouring geometry interact.
5. **Things I could not express:** a feedback divider as a vertical two-resistor stack off one node (no vertical frame; solved with `to`); a label's text direction/offset (the label lands on the node — a trailing `gap_mm` is the workaround); the paper size (sch_gd chose A2 for the v1 sprawl, A4 once the layout was compact). Per-pin labels at J1 and the `FBk` global labels that `one_global_label` adds for parity are the tool's, not mine.
6. **Board:** the placer honoured every lock exactly (0 drift, `locked_anchors` = my coordinates) but *judges* them — 8 courtyard collisions and 9 spacing-margin notes in v1 were all my arithmetic (0603 pitch 2.7 < 2.96 courtyard + margins), plus "connector not within 1 mm of an edge" for J1/J2. Three rounds of nudging coordinates got `legal: true`, score 0. It never moved a locked part, which is the contract I wanted.
7. **Routing** did exactly what the layout asked: every locked position was respected, Freerouting closed all 27 nets on 2 layers without touching placement. The B.Cu pour is cut by a few short runs (two AIN_RAW crossings, the SDA/SCL run to J2) — the price of a 2-layer board with the input header on the far side of U1 from channels 2/3's input blocks; that is a layout choice of mine, not a tool fault.

## Time

~55 min of agent time (16:56 → 17:51 local): ~35 min reading grammar/geometry and designing both layouts, 4 build iterations (~25–80 s each; the declines were the slow part, not the builds), route 55 s, the rest reviewing renders and writing notes.

## Honest assessment

It worked, and the split held: every one of the 46 schematic bodies and 42 footprints is where I put it (0 drift, `locked_anchors` identical to my file), the mechanics layer produced an ERC-clean, parity-exact, DRC-clean routed project, and nothing was hand-edited. The honest costs:

* **The vocabulary is the bottleneck, not the mechanics.** Four build iterations, and every one was a grammar lesson rather than a layout decision: recognizers must be overridden per entry; a shunt does not advance the node (so a two-resistor divider is two chains + `to`); a `place` that a chain reads is measured before the chain runs; a cap posed on the `+` row is hit by the `−` row's stub. Each decline was loud and precise, which is what made the iteration short (~80 s per round), but an agent writing this cold spends most of its time learning what the surface can say.
* **What I decided vs what the tool decided.** Positions and orientations: mine. Wires: the chains drew the claimed nets (AINk_F, AMPk, FBk, the regulator runs); the router drew AINk_RAW to the J1 labels, GND/+3V3 glyphs, the ADCk per-pin labels at U2, the pull-ups' +3V3 and the LED_PWR stub. Labels/glyph orientation and the `FBk` parity labels are the tool's and are the main remaining visual blemishes (J1's pin-2 label crowds the pin text; `R1`/`AIN1_F` captions overlap).
* **Board side was the easy half.** A locked-everything constraints file is honoured exactly and *graded* (courtyard, spacing margin, connector-to-edge) with reasons, so I could fix my own arithmetic in two rounds without ever reading the PCB file. `best` then needed one call.
* **Quality of the result:** the schematic reads as four identical channel strips with signal flow left→right, power at the bottom-right, I2C to the right — legible, but not as tidy as a human sheet (per-pin labels at J1/U2, glyph clutter at the feedback dividers). The board is compact (64 × 38 mm) and fab-clean; the only engineering wart is the pour cuts under the long input traces.
* **Cost:** ~55 min agent time, four builds, one route; no searches, no `refine_region`, no lever budget. If the grammar gotchas above were in the draw-grammar doc as a short checklist, this would be a ~40-minute task.

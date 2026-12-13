# SR-1642 — tscircuit's schematic-trace-solver vs the sch_gd router, placement held fixed

**Verdict: REJECT adoption, whether as a dependency or as a port of the pipeline.** Port three
ideas into the SR-1638 wire stage (§4). Measured 2026-09-15 on `7bb620d6`.
Refs SR-1642, SR-1640, SR-1636, SR-1638.

## 1. What was compared

- **Solver:** `tscircuit/schematic-trace-solver` @ `77c271b` (v0.0.197, 2026-09-14, MIT). Its
  README describes three stages; the code has grown to **~25 sequential solver stages, ~30 k
  lines**. That includes a stage literally named `Example28Solver` (a fixture-named fix-up that
  reroutes traces and moves labels), which is the same patch-pipeline shape as our
  `glue._run_once` (root cause 5 in SR-1640).
- **Prior art in this repo:** `kicad_mcp/authoring/trace_solver/` is an April-2026 Python port
  of the *older* three-stage solver (MST pairs, 5 elbow variants, overlap shift, label policy).
  It is still wired into the legacy writer behind `use_trace_solver`. Our port has **no
  wire-vs-label distance cap**. When that path was enabled on the charger (May 2026), LETHAL fell
  57→6, but the render was worse: 6,974 mm of wires, including 513 mm full-sheet horizontals.
- **Placement held fixed:** 101 control sheets from the SR-1636 census, each emitted at its
  recorded lever combo on `7bb620d6`. The harness (`experiments/tscircuit_trace_ab_1642/`)
  works as follows:
  1. It keeps every symbol, field and no-connect.
  2. It strips every wire, junction, label and power symbol.
  3. It passes body boxes (∪ pin tips), pin facing directions, Ref/Value/annotation text boxes
     and the control's KiCad netlist to the solver as `netConnections`. Ground nets are held to
     downward labels (`y-`) and positive rails to upward labels (`y+`).
  4. It writes the solver's traces and labels back. A net that had a power glyph in the control
     stays a glyph (it is a global name). Interior bends snap to 1.27 mm, pin coordinates stay
     exact, and junctions are added at T's.
- **Units:** tscircuit's same-edge pin pitch is 0.2 units in 3,008 pin gaps across its 174 fixture problems, so
  **1 unit = 12.7 mm**. Its default `maxMspPairDistance = 1` means *two pins farther apart than
  12.7 mm Manhattan are labelled, not wired.*
- **Arms:** cap 12.7 mm (tscircuit default), cap 25.4 mm, and cap ∞ ("wire everything", what our
  April port did).
- **Scoring:** production and eyeball lenses from `score_schematic_report`, the SR-1636 wire
  statistics, and netlist parity (`kicad-cli` netlist of each arm, compared both ways).

## 2. Results

### Corpus (only sheets whose netlist matches the control)

| arm | parity ok | production L/H/S/C ctl → ts | eyeball L/H ctl → ts | eyeball better / worse / same | wire mm | labels | crossings |
|---|---|---|---|---|---|---|---|
| cap 12.7 mm | 73/101 | 7/14/235/321 → **37/66**/242/388 | 7/15 → 28/109 | 8 / 58 / 7 | 8,522 → 8,179 | 394 → 525 | 1 → 15 |
| cap 25.4 mm | 66/101 | 2/12/219/196 → 28/54/210/237 | 2/13 → 26/77 | 9 / 46 / 11 | 6,711 → 7,368 | 205 → 309 | 0 → 21 |
| cap ∞ | 63/101 | 3/7/148/212 → **144**/58/165/219 | 3/8 → 142/81 | 9 / 43 / 11 | 6,420 → **14,478** | 193 → 221 | 0 → **118** |

Split by the SR-1637 catalog gap at cap 12.7 mm: **connector-strip ICs** are worse on 18 of 23
sheets; **real symbols** are worse on 33 of 50 (production lens). tscircuit does not win on
either class.

### Netlist parity failures are mostly the solver's, not the adapter's

Each failing sheet was attributed. An island of a control net that received **no** label and no
trace in the solver's own output counts against the solver.

| arm | solver opens | solver error (`ran out of iterations`) | shorts | adapter opens | mixed |
|---|---|---|---|---|---|
| cap 12.7 mm | 21 | 1 (tps59124) | 1 | 4 | 1 |
| cap 25.4 mm | 21 | 1 | 5 | 3 | 5 |
| cap ∞ | 28 | 2 | 8 | 0 | 0 |

A typical solver open is `bias_string`: net {R1.2, R2.1, U1.1}. The solver draws R1.2–R2.1 and
labels U1.1, but the wired island never gets a label.

### Where the added defects come from (eyeball lens, cap 12.7 mm, parity-ok sheets)

| kind | ctl → ts | whose |
|---|---|---|
| `wire_through_own_power_body` (H) | 1 → 41 | mostly **adapter**: the solver reserves a small net-label box and we put a larger power glyph there |
| `label_over_annotation` (H) | 0 → 24 | mostly **adapter**: annotation boxes are only approximated as text boxes |
| `label_inside_body` (H) | 4 → 23 | mixed: label width estimate vs the solver's body model |
| `inter_net_wire_crossing` (L) | 0 → 15 | **solver**: it routes each pair on its own and does not treat other nets' wires as obstacles |
| `label_over_label` (H) | 1 → 13 | **solver** label placer |
| `label_on_connector_strip` (H) | 6 → 0 | solver win |

Even after discounting every adapter-attributable HARD, the solver adds 15 LETHAL crossings
and leaves roughly 1 in 5 sheets electrically open. That alone rules out adopting it.

### Where it wins, and why that matters

- **21 production-lens wins**, almost all small sheets: boot_strap_*, mcu_reset_*, mcu_vcap,
  i2c_pullup_pair, vref_caps, por_rc, transimpedance_amp. On 11 of them, SOFT
  `wire_over_pin_text` drops **40 → 18**. Its wires leave each pin *along the pin's facing
  direction* before bending. Ours come out of `routing._candidates` as HV/VH shapes that ignore
  which way the pin points, so they slide along the pin's own text.
- Render `boot_strap_pullup`: the GND glyph sits directly on the MCU's GND pin, where we draw a
  wire loop out to a PWR_FLAG.
- Render `opamp_inverting` (cap 12.7 mm): the **feedback loop Rf is replaced by two labels**.
  Wire drops 110→39 mm and the score barely moves, but the sheet no longer reads as an inverting
  amplifier.
- Render `tps61235`: auto-named labels (`Net-(U1-VOUT)`) appear on every wire, and wires leave
  the subsystem frame.

### The long-wire question the cap was supposed to answer

On today's control sheets, **75 % of all drawn wire (10,266 of 13,697 mm) lies in the 27 %
(280 of 1,036) of wire trees spanning more than 12.7 mm**; 58 % lies in trees spanning more
than 25.4 mm. Yet **only 1 of the 57 LETHAL+HARD** defects is located (within 0.6 mm) on those runs. Long wires
are a readability cost the production scorer does not price (root cause 1, SR-1634). A distance
cap cannot be validated through today's ruler, only through renders or SR-1548's judges.

## 3. Why not port the solver

1. It is ~30 k lines of sequential patch stages. Porting it imports root cause 5, the exact
   thing SR-1638 exists to remove.
2. With a distance cap it opens ~21 % of sheets and hides signal topology (feedback loops).
   Without a cap it is the April failure again: wire ×2.25, crossings 0 → 118.
3. Other nets' wires are not obstacles when a pair is routed. That produces the LETHAL crossings,
   and it is root cause 3, which the SR-1636 maze already fixes.

## 4. What to take (ranked by evidence)

1. **Pin-facing escape leg** (`calculate-elbow`). The first and last segment leave along the
   pin's outward direction for an overshoot, currently 0.2 u = 2.54 mm, before the first bend;
   routes are ranked by (collisions, length, preference). Evidence: `wire_over_pin_text` 40 → 18
   on 11 fixtures, and SR-1636 found independently that the maze "needs strict pin-stub bands +
   escape legs or it manufactures lethals". **Cheapest lever**: our `_candidates` would drop HV/VH
   shapes whose first leg points into the pin's own body or text. Belongs in the SR-1638 wire
   stage.
2. **Detour coordinates taken from the obstacles** (`mid.ts`). Instead of fixed ±15 mm
   channels, shift the colliding segment to the midpoint of the gap between the pin and the
   obstacle, or between the obstacle and its nearest collided neighbour. When there is no
   neighbour, go just past the obstacle edge (0.2 u clearance). The search is breadth-first over
   collisions, and a route that stays outside the pins' bounding box wins ties but never beats a
   shorter route. This removes the "first blocked HV/VH falls through to a ±15 mm detour" defect
   named in SR-1636. It is cheaper than a grid A* and gives the maze a good seed. *Not isolated by
   this census; recommended from the code plus SR-1636's defect list.*
3. **Wire-vs-label as an explicit per-net decision, decided by the net's ROLE, not by
   distance.** tscircuit makes the decision explicit (MST edges longer than the cap become
   labels). That is right, but its rule is wrong in both directions, as this census shows. What
   the evidence supports:
   - ground and rails become a glyph at the pin (boot_strap win);
   - signal loops (feedback, timing RC) stay drawn wires (opamp loss);
   - long point-to-point signals become labels only past a per-sheet threshold, and only when
     *every* island of the net receives one. tscircuit's 21 opens are islands that were never
     labelled.

   The completeness rule ("every island labelled or wired") should be an invariant of the wire
   stage, checked like netlist parity.
4. **Minor:**
   - *Reserve label room while routing:* before routing a pair, pad text obstacles by that net's
     own label footprint in every allowed orientation.
   - *Ground islands:* `isGround`/`shouldSeparateGroundNetRows` forbids MST edges that would
     tie separate ground rows together; they join through glyphs instead. Relevant to
     `dual_ic_star_ground`-style sheets.
   - MST pairing itself adds nothing new; SR-1636 already has `wire_mst_order`.

**Do not take:** the stage pipeline, fixture-named solvers, or the plain distance cap.

## 5. Caveats

- **Home advantage for sch_gd:** each control placement was *selected* by sch_gd's lever
  selector under sch_gd's router and scored by a ruler calibrated on sch_gd output. The solver
  was run on a placement it did not choose.
- **Adapter fidelity:** power glyphs stand in where the solver reserved small labels. PWR_FLAGs
  were dropped from the tscircuit arm (they account for 2 of the control's 7 LETHAL, a small
  advantage to tscircuit). Label widths are estimated. Unnamed nets carry KiCad auto-names on
  labels, which tscircuit core would name differently.
- **Coverage:** the adapter-attributable rows in §2 are an upper bound on translation noise.
  They do not change the verdict: solver-attributable LETHAL crossings and opens alone exceed
  the control.

## Appendix — per-fixture (production lens unless noted; parity column attributes failures)

See `experiments/tscircuit_trace_ab_1642/results/` for the raw per-fixture JSONL of all three arms.

| fixture | IC strip | ctl prod L/H/S/C | ts@12.7 prod | ts@12.7 eyeball (ctl → ts) | wire mm ctl → ts@12.7 | ts@∞ prod | ts@12.7 parity |
|---|---|---|---|---|---|---|---|
| adp5052 | yes | 0/1/3/31 | 3/6/6/41 | 0/1/5/32 → 3/7/8/42 | 502 → 469 | 61/6/8/56 (solver_open) | ok |
| ams1117 | yes | 0/0/0/4 | 0/0/0/2 | 0/0/0/4 → 0/0/0/2 | 38 → 42 | 2/0/0/2 (short) | ok |
| back_to_back_fet |  | 0/0/0/7 | 0/0/3/6 | 0/0/0/7 → 0/0/3/6 | 110 → 52 | 3/1/1/6 | ok |
| bias_string | yes | 0/1/0/1 | 0/0/0/0 | 0/1/0/1 → 0/0/0/0 | 84 → 5 | 0/0/0/0 | solver_open |
| bjt_current_mirror |  | 0/0/0/3 | 0/0/2/0 | 0/0/0/3 → 0/0/2/0 | 41 → 48 | 0/0/0/2 | ok |
| boot_strap_button |  | 0/0/3/0 | 0/0/1/3 | 0/0/0/0 → 0/0/0/3 | 44 → 20 | 0/0/3/0 | ok |
| boot_strap_pulldown |  | 0/0/3/1 | 0/0/1/1 | 0/0/0/1 → 0/0/0/1 | 24 → 11 | 0/0/2/1 | ok |
| boot_strap_pullup |  | 0/0/3/1 | 0/0/1/1 | 0/0/0/1 → 0/0/0/1 | 33 → 11 | 0/0/2/1 | ok |
| bq25622 |  | 0/0/10/11 | 5/4/11/15 | 0/0/0/11 → 1/8/2/15 | 259 → 286 | 8/4/12/21 (solver_open) | ok |
| bq25622_charger |  | 3/1/8/11 | 1/0/8/9 | 3/1/0/11 → 1/0/0/9 | 215 → 172 | 12/0/8/8 (solver_open) | solver_open |
| bus_with_third_consumer | yes | 0/0/0/4 | 0/2/0/8 | 0/0/0/6 → 0/2/0/10 | 166 → 171 | 24/8/0/1 (solver_open) | solver_open |
| common_source_amp |  | 0/0/0/1 | 0/0/1/0 | 0/0/0/1 → 0/0/1/0 | 78 → 55 | 0/0/1/2 | ok |
| compensation_network | yes | 0/0/0/1 | 0/0/0/6 | 0/0/0/1 → 0/0/0/6 | 151 → 84 | 1/0/0/5 | ok |
| crystal_damping_r | yes | 0/0/0/1 | 0/7/7/7 | 0/0/1/1 → 0/7/8/7 | 48 → 18 | 0/7/7/7 (solver_open) | solver_open |
| crystal_load_caps | yes | 0/0/0/1 | 0/3/4/5 | 0/0/0/1 → 0/5/4/5 | 70 → 57 | 0/3/4/7 (solver_open) | solver_open |
| crystal_lse_32k |  | 0/0/4/2 | 0/4/5/4 | 0/0/0/2 → 0/4/3/4 | 118 → 44 | 0/4/6/4 | ok |
| crystal_rotated | yes | 0/0/0/6 | 1/5/7/12 | 0/0/0/6 → 1/5/7/12 | 108 → 39 | 0/5/5/13 | ok |
| current_source |  | 0/0/0/3 | 0/0/1/3 | 0/0/0/3 → 0/0/1/3 | 69 → 29 | 0/0/0/1 | ok |
| debug_header_bdm26 |  | 0/0/13/6 | 1/0/14/7 | 0/0/3/6 → 1/0/3/7 | 82 → 254 | 14/2/15/6 (short) | ok |
| debug_header_cortex10 |  | 0/0/14/3 | 3/1/13/1 | 0/0/0/3 → 1/3/1/1 | 194 → 89 | 0/0/13/5 | ok |
| debug_header_updi3 |  | 0/0/6/3 | 1/0/5/0 | 0/0/0/3 → 1/0/1/0 | 25 → 19 | 2/0/6/1 | ok |
| diff_pair_mirror | yes | 0/0/0/6 | 0/1/0/7 | 0/0/1/6 → 0/4/1/7 | 196 → 119 | 4/2/0/3 | ok |
| dual_ic_star_ground | yes | 0/0/0/0 | 0/0/0/1 | 0/0/0/0 → 0/0/0/1 | 71 → 55 | 1/3/0/0 | ok |
| dual_ldo_power_tree | yes | 0/2/0/7 | 2/3/1/7 | 0/2/0/7 → 2/6/1/7 | 72 → 172 | 9/5/1/8 (solver_open) | solver_open |
| ferrite_bead_pi | yes | 0/0/0/6 | 0/2/0/2 | 0/0/0/6 → 0/3/0/2 | 57 → 69 | 0/2/0/2 | ok |
| flasher_astable |  | 0/0/0/5 | 0/1/5/5 | 0/0/0/5 → 0/1/5/5 | 259 → 208 | 1/0/1/4 (solver_open) | solver_open |
| four_sided_chip |  | 0/0/0/3 | 4/0/1/3 | 0/0/0/3 → 3/17/1/3 | 194 → 199 | 10/0/0/3 | solver_open |
| hysteresis_comparator |  | 0/0/4/2 | 0/0/3/2 | 0/0/0/4 → 0/0/1/4 | 141 → 76 | 0/0/3/1 | ok |
| i2c_bidir_ports | yes | 0/0/0/6 | 0/0/0/4 | 0/0/0/6 → 0/0/0/4 | 116 → 75 | 6/0/0/1 | ok |
| i2c_pullup_pair |  | 0/0/4/0 | 0/0/3/3 | 0/0/0/0 → 0/0/0/3 | 98 → 117 | 2/1/6/6 | ok |
| indicator_not_anchored | yes | 0/0/0/2 | 0/0/0/2 | 0/0/0/2 → 0/0/0/2 | 112 → 37 | 2/0/0/1 (solver_open) | adapter_open |
| instrumentation_amp |  | 0/1/12/7 | 2/1/15/13 | 0/1/3/16 → 2/1/1/19 | 415 → 310 | 3/1/17/8 (solver_open) | solver_open |
| lc_output_filter | yes | 0/0/0/3 | 0/1/0/2 | 0/0/0/3 → 0/1/0/2 | 27 → 159 | 0/1/0/2 | ok |
| ldo_3v3_board |  | 0/0/3/4 | 2/0/3/3 | 0/0/3/4 → 2/0/0/3 | 121 → 231 | 4/2/3/8 (solver_open) | solver_open |
| led_bank4 |  | 0/0/6/10 | 0/6/12/4 | 0/0/1/10 → 0/6/9/4 | 193 → 208 | 0/6/13/4 (solver_open) | solver_open |
| led_single_sink |  | 0/1/3/0 | 0/0/1/3 | 0/1/0/0 → 0/0/0/3 | 42 → 1 | 0/0/2/0 (solver_open) | ok |
| led_single_source |  | 0/1/3/1 | 0/1/1/1 | 0/1/0/1 → 0/1/0/1 | 76 → 56 | 0/2/2/1 (solver_open) | adapter_open |
| level_shifter |  | 0/0/0/1 | 0/1/0/1 | 0/0/0/1 → 0/3/0/1 | 56 → 69 | 2/0/0/2 | ok |
| lm2662 | yes | 0/2/1/4 | 2/0/0/4 | 0/2/1/4 → 2/2/0/4 | 183 → 95 | 9/0/0/2 (short) | ok |
| lmr33630 | yes | 1/4/1/7 | 2/1/0/15 | 1/4/1/7 → 2/2/0/15 | 199 → 207 | 16/1/0/9 (short) | solver_open |
| lt3045 | yes | 1/1/2/14 | 0/1/0/13 | 1/1/2/14 → 0/1/0/13 | 172 → 105 | 12/6/0/10 | solver_open |
| lt8640 | yes | 1/1/1/9 | 1/1/0/4 | 1/1/1/9 → 1/1/0/4 | 102 → 310 | 19/0/0/6 (solver_open) | solver_open |
| lt8640s | yes | 1/0/0/16 | 1/0/1/11 | 1/0/0/16 → 1/0/1/11 | 173 → 216 | 30/0/0/11 (solver_open) | ok |
| ltm4644 |  | 2/2/80/12 | 7/1/60/13 | 2/2/7/12 → 7/3/0/14 | 323 → 438 | 43/0/54/19 (solver_open) | mixed |
| max38641 | yes | 0/0/2/9 | 1/2/1/10 | 0/0/2/9 → 1/2/1/10 | 82 → 70 | 11/4/2/14 | ok |
| mcu_dec_bank |  | 0/0/6/6 | 0/0/5/3 | 0/0/0/6 → 0/0/1/3 | 183 → 138 | 0/0/5/4 | ok |
| mcu_decoupling_congestion | yes | 0/0/0/18 | 3/0/0/19 | 0/0/0/18 → 2/9/0/19 | 144 → 412 | 14/0/0/15 | ok |
| mcu_quad_decoupling | yes | 0/0/0/1 | 5/2/2/4 | 0/0/0/1 → 5/2/2/4 | 409 → 204 | 11/1/2/5 (short) | short |
| mcu_reset_button |  | 0/0/3/0 | 0/2/1/1 | 0/0/0/0 → 0/2/0/1 | 100 → 147 | 0/0/3/0 | ok |
| mcu_reset_cap_only |  | 0/0/3/1 | 0/0/1/1 | 0/0/0/1 → 0/0/0/1 | 55 → 37 | 0/0/2/1 | ok |
| mcu_reset_pullup |  | 0/0/3/1 | 0/0/1/1 | 0/0/0/1 → 0/0/0/1 | 64 → 30 | 0/0/3/1 | ok |
| mcu_reset_supervisor |  | 0/0/6/1 | 0/0/5/1 | 0/0/0/1 → 0/0/0/1 | 33 → 140 | 0/1/6/1 | ok |
| mcu_vcap |  | 0/0/4/0 | 0/0/2/0 | 0/0/0/0 → 0/0/0/0 | 89 → 76 | 0/0/3/0 | ok |
| mosfet_gate_drive | yes | 0/1/1/2 | 3/0/0/11 | 0/1/1/2 → 3/1/0/11 | 190 → 146 | 6/6/0/3 (solver_open) | ok |
| mosfet_high_side_switch |  | 0/0/0/5 | 0/0/2/4 | 0/0/0/5 → 0/0/2/4 | 46 → 8 | 0/0/1/2 | ok |
| mosfet_low_side_switch |  | 0/0/0/0 | 0/0/0/3 | 0/0/0/0 → 0/0/0/3 | 60 → 183 | 0/0/0/2 | ok |
| opamp_buffer |  | 0/0/4/2 | 0/0/4/1 | 0/0/0/4 → 0/0/0/3 | 107 → 28 | 1/0/4/0 | ok |
| opamp_difference |  | 0/2/5/5 | 0/6/10/10 | 0/2/0/7 → 0/6/6/12 | 122 → 37 | 0/7/8/12 | ok |
| opamp_differentiator |  | 0/0/4/4 | 0/0/4/3 | 0/0/0/6 → 0/1/0/5 | 147 → 119 | 1/0/4/2 (solver_open) | ok |
| opamp_integrator |  | 0/0/4/3 | 1/0/4/1 | 0/0/1/5 → 1/0/1/3 | 131 → 39 | 3/0/4/1 | ok |
| opamp_inverter | yes | 0/0/0/2 | 0/0/0/4 | 0/0/0/2 → 0/0/0/4 | 137 → 55 | 0/0/0/7 | ok |
| opamp_inverting |  | 0/0/4/3 | 1/0/4/4 | 0/0/1/5 → 1/0/1/6 | 110 → 39 | 3/0/4/1 | ok |
| opamp_noninverting |  | 0/0/4/3 | 0/3/6/4 | 0/0/1/5 → 0/3/3/6 | 196 → 105 | 1/2/7/4 | ok |
| opamp_sallen_key |  | 0/0/4/4 | 0/1/6/2 | 0/0/0/6 → 0/1/2/4 | 190 → 100 | 0/1/6/3 | ok |
| opamp_summing |  | 0/0/4/7 | 1/0/5/8 | 0/0/1/9 → 1/0/2/10 | 128 → 51 | 3/0/5/6 (solver_open) | ok |
| pi_filter | yes | 0/0/0/5 | 0/0/1/4 | 0/0/0/5 → 0/1/1/4 | 34 → 28 | 0/0/0/4 | solver_open |
| por_rc | yes | 0/0/0/3 | 0/0/0/1 | 0/0/0/3 → 0/0/0/1 | 51 → 43 | 0/0/0/1 | ok |
| push_pull_output |  | 0/0/0/1 | 0/1/1/0 | 0/0/0/1 → 0/1/1/0 | 58 → 5 | 0/1/1/0 | ok |
| qspi_flash_bootsel |  | 0/0/16/1 | 0/3/15/3 | 0/0/2/1 → 0/3/3/3 | 56 → 194 | 34/0/17/11 (short) | ok |
| qspi_flash_quad |  | 0/0/17/1 | 0/5/14/1 | 0/0/3/1 → 0/6/2/1 | 81 → 155 | 8/0/16/2 (solver_open) | ok |
| rc_highpass | yes | 0/0/0/1 | 0/0/0/2 | 0/0/0/1 → 0/0/0/2 | 51 → 24 | 0/0/0/0 | ok |
| rc_lowpass | yes | 0/0/0/2 | 0/0/0/2 | 0/0/0/2 → 0/0/0/2 | 27 → 29 | 0/0/0/2 | ok |
| rc_snubber |  | 0/0/0/2 | 1/0/0/5 | 0/0/0/2 → 1/0/0/5 | 118 → 55 | 0/3/0/3 | ok |
| regulator_with_fb_and_indicator | yes | 1/1/1/2 | 3/0/1/4 | 1/1/1/2 → 2/1/1/4 | 201 → 211 | 3/0/0/6 (solver_open) | solver_open |
| same_net_doubled_wire | yes | 0/0/0/4 | 0/0/1/4 | 0/0/0/4 → 0/0/1/4 | 135 → 43 | 0/0/0/4 | ok |
| series_vref |  | 0/0/3/1 | 0/1/5/2 | 0/0/4/2 → 0/1/6/3 | 88 → 114 | 0/3/5/1 | ok |
| signal_bus_crossing | yes | 0/0/0/6 | 1/0/3/9 | 0/0/0/6 → 0/1/3/9 | 340 → 62 | 1/3/3/5 (solver_open) | solver_open |
| signal_chain_3block | yes | 0/2/0/3 | 1/1/0/5 | 0/2/0/3 → 1/1/0/5 | 99 → 109 | 8/0/0/4 | ok |
| source_follower |  | 0/0/0/2 | 0/0/1/1 | 0/0/0/2 → 0/0/1/1 | 34 → 8 | 0/0/1/1 | ok |
| t_filter | yes | 0/0/0/2 | 0/0/0/3 | 0/0/0/2 → 0/0/0/3 | 27 → 19 | 0/0/0/3 | ok |
| timer_555_pwm |  | 1/0/8/9 | 1/0/7/9 | 1/0/4/10 → 1/3/2/9 | 377 → 320 | 16/0/11/10 | ok |
| tl431_shunt_ref |  | 0/0/0/3 | 0/0/1/2 | 0/0/0/3 → 0/0/1/2 | 74 → 13 | 0/0/0/2 | ok |
| tlv70033 | yes | 0/0/0/2 | 0/1/1/4 | 0/0/0/2 → 0/2/1/4 | 72 → 104 | 6/1/1/7 | solver_open |
| tps25810 |  | 0/0/13/2 | 0/0/13/4 | 0/0/1/2 → 0/0/3/4 | 194 → 95 | 5/0/11/5 | ok |
| tps546c23 | yes | 2/1/3/30 | 1/1/0/15 | 2/1/4/30 → 1/3/1/15 | 227 → 504 | 60/4/0/25 (solver_open) | ok |
| tps546c25 | yes | 0/4/4/14 | 3/2/1/34 | 0/4/4/14 → 1/5/1/34 | 390 → 546 | 26/2/1/49 (short) | ok |
| tps56a37 |  | 2/0/9/13 | 3/3/13/27 | 2/0/0/13 → 3/7/3/27 | 178 → 222 | 13/3/16/26 (solver_open) | ok |
| tps59124 | yes | 0/2/14/39 | 0/0/0/0 | 0/2/16/40 → 0/0/2/1 | 325 → 0 | 0/0/0/0 (solver_error) | solver_error |
| tps61088 | yes | 0/0/2/11 | 1/1/1/15 | 0/0/2/12 → 1/3/1/16 | 260 → 268 | 30/1/2/22 (short) | adapter_open |
| tps61235 |  | 1/0/9/14 | 0/6/12/20 | 1/1/2/14 → 0/9/4/20 | 292 → 302 | 13/5/11/18 | ok |
| tps65263 | yes | 0/2/9/20 | 5/7/6/44 | 0/2/9/20 → 5/8/6/44 | 166 → 681 | 0/0/0/0 (solver_error) | solver_open |
| tps7h4012 | yes | 0/1/3/15 | 8/2/2/9 | 0/1/5/16 → 7/8/4/10 | 147 → 394 | 17/3/2/10 | adapter_open |
| transimpedance_amp |  | 0/0/4/5 | 0/0/4/2 | 0/0/0/7 → 0/1/0/4 | 128 → 165 | 0/0/3/1 (solver_open) | ok |
| usb_front_end_c |  | 0/6/31/14 | 1/0/16/7 | 0/6/14/14 → 1/0/16/7 | 173 → 235 | 7/2/19/7 (solver_open) | solver_open |
| usb_front_end_micro |  | 0/0/8/4 | 0/0/9/6 | 0/0/1/4 → 0/0/2/7 | 75 → 86 | 2/0/8/3 | ok |
| vdda_0r_filter |  | 0/0/3/0 | 0/2/2/1 | 0/0/0/0 → 0/2/1/1 | 79 → 147 | 0/0/3/0 | ok |
| vdda_bead_filter |  | 0/0/3/0 | 0/2/2/1 | 0/0/0/0 → 0/2/1/1 | 79 → 150 | 0/0/3/0 | ok |
| vref_caps |  | 0/0/3/1 | 0/0/1/0 | 0/0/0/1 → 0/0/0/0 | 58 → 51 | 0/0/2/0 | ok |
| wheatstone_bridge |  | 0/0/0/0 | 0/0/0/2 | 0/0/0/0 → 0/0/0/2 | 66 → 109 | 0/0/0/0 | ok |
| wheatstone_bridge_rail |  | 0/0/0/0 | 0/0/0/3 | 0/0/0/0 → 0/0/0/3 | 131 → 104 | 1/2/0/2 | ok |
| window_comparator |  | 0/1/8/0 | 0/0/4/0 | 0/1/0/4 → 0/0/0/4 | 226 → 88 | 3/0/8/0 (solver_open) | solver_open |

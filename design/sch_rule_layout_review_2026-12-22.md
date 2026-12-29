# Schematic drawing from rules instead of templates: review and plan (2026-12-22)

Question from the owner: is there a set of formal rules that can structure a schematic from the JSON net list, in place
of hand-drawn templates; what in the process should improve; and how should each step be verified?

Evidence: [`experiments/rule_layout/RESULTS.md`](../experiments/rule_layout/RESULTS.md) (layout experiments),
[`experiments/schematic_checker/RESULTS.md`](../experiments/schematic_checker/RESULTS.md) (vision checker), the owner's
rules in [`OWNER_RULES.md`](../experiments/rule_layout/OWNER_RULES.md). The audits read commit `a9152d6e`. No product code
was changed.

## 1. Answer

1. **Yes, for small sheets.** A prototype that knows only general rules won 32, lost 3 and tied 1 against today's
   sheets on 36 circuits it had never seen, judged blind. No sheet over 15 parts was good enough to sign (0 of 3).
2. **Text placement is the cheapest repair.** Moving only the reference and value text on today's sheets beat them
   19-0 with one tie. The rule layout then beat those repaired sheets 17-3, so arrangement matters as well.
3. **The JSON withholds facts a drafter needs.** The worst new sheets came from guessing that a net named `VOUT` or
   `VDDA` is a supply. Renaming that one net repaired two of three.
4. **Today's checks prove connectivity, not composition.** No step between placement and file says what a good
   arrangement is, so none can fail for a bad one. The tests also check a cleaner sheet than the one delivered.
5. **Five shapes still need their own rule**: oscillator, cross-coupled pair, bridge, instrumentation amplifier, window
   comparator. Sheets placed
   by an agent beat the first version of the prototype on 5 of 6, so there is room above it.

## 2. What the motif solver does today

- 49 motifs are registered. 12 follow from a basic grammar (classify nets as ground, rail or signal; hang two-pin parts
  by the nets they touch; signal left to right, voltage top to bottom). 31 more follow with about nine named extra
  rules. Five need their own art, and one (`user_pose`) is the drawing language itself.
- On board-like sheets the library is close to irrelevant: removing 47 of 49 motifs changed 1 of 28 sheets.
- A naive replacement failed. Chains written by a 40-line planner did worse than the library on 12 of 23 board-like
  sheets, because it ran out of room. The rules need space reserved for part, text and power symbol **before** placement.
- Motifs run after the spring placement, the last writer wins, and about 14 repair passes follow. One of them,
  `legibility_refine`, moved parts on 29 of 82 sheets after routing.
- The internal score agrees with blind judges at chance (53 to 54 % on 74 archived pairs). All 101 goldens score zero
  errors in the frame that picks the drawing.

Advice: write no more circuit templates for boards, and do not delete the library yet.

## 3. What the JSON lacks

- No spec in 220 declares a pin role. 48 % of chips (147 of 304) are drawn as nameless connector strips, some while
  the pin names sit in a `_comment`.
- `placement_hint`, `criticality`, part `purpose`, `direction`, `consumers` and `length_class` changed nothing in the
  layout of the fixture tested. `spec_model.py` says the first two do.
- Unknown keys are accepted in silence: `"diretcion"` and `"vlaue"` parse without a warning.
- Signal direction cannot be derived on 86 % of nets.

Proposed keys, all optional and ignored by today's parser:

| key | value | why |
|---|---|---|
| `nets[].class` | `ground` / `rail` / `signal` | ends the guess by name; the cause of two bad sheets |
| `parts[].pins` | `{pad: {name, role}}`, role one of `ground, supply_in, supply_out, switch, boot, feedback, enable, status, in, out, bidir, bus, clock, strap, set, nc` | box symbols with pins on the right side |
| `nets[].voltage` | volts | order of rails on the page |
| `nets[].flow` | `source` / `sink` | which nets enter or leave the sheet |

Also warn on unknown keys (except those starting with `_`). Part roles are not needed: they follow from net class and pin role.
Schema and layout have to land together. Giving today's engine better information did not improve its drawing by itself.

## 4. The rules

Order when rules conflict: meaning, then the owner's rules, then a circuit's familiar form, then upright chips and rail
direction, then signal direction, then alignment, then compactness.
**must** = never emit. **prefer** = a cost. Sources: HH = Horowitz & Hill, KLC = KiCad library convention,
IEC = IEC 61082-1, O*n* = owner. IEC was read through extracts only. "Human" = 92 sheets of KiCad's demo projects.

| # | Rule | Strength | Source or measurement |
|---|---|---|---|
| **Meaning** | | | |
| A1 | the drawn netlist equals the spec | must | `netlist_partition` |
| A2 | joined wires carry a dot; crossing wires never do | must | HH |
| A3 | no four-way junction; use two offset T junctions | must | HH; 2 % of human dots |
| A4 | no wire over a body or a foreign pin | must | KLC, O5 |
| A5 | no text on text, wire or body, and each caption nearest its own part | must | HH; 35 collisions on 20 of today's sheets |
| A6 | supply and ground connections visible | must | KLC |
| **Symbols** | | | |
| B1 | a chip is a box with named pins, never a strip | must | O1, KLC |
| B2 | supply pins on top, ground at the bottom | prefer | KLC |
| B3 | inputs and controls left, outputs right | prefer | KLC |
| B4 | power converter: input left, output right (overrides B2) | prefer | KLC |
| B5 | pins of one bus adjacent and in order | prefer | KLC |
| B6 | equal circuits are drawn alike | prefer | HH |
| B7 | chips stay upright; mirroring is allowed | must | schematizer |
| **Orientation** | | | |
| C1 | higher voltage higher on the page; ground always lowest | prefer | HH |
| C2 | ground symbols never point up, supply symbols never down | must | human 1 % upward, ours 18 %. Negative supplies are the exception: they point down |
| C3 | a part from signal or rail to ground stands with ground lowest | prefer | human 99 % |
| C4 | a pull-up has its rail end on top, and is wired to its pin | must / prefer | human: rail end up 302, level 76, down 4; O6 |
| C5 | a series part lies along the signal | prefer | human 88 to 97 %, ours 65 % |
| C6 | a part joining two pins of one chip follows those pins | prefer | derived |
| C7 | a power inductor, bead or series diode lies along the power path | prefer | human 20 of 20, ours 3 of 23 |
| C8 | transistor: the more positive terminal on top | prefer | HH |
| **Flow and grouping** | | | |
| D1 | source left, load right | prefer | HH, IEC |
| D2 | feedback runs backwards, is always wired, and never crosses at an op-amp | must | O3, O5 |
| D3 | the main path is one straight line | prefer | IEC |
| D4 | related parts grouped, space between groups, outline and title per region | prefer | HH, O8 |
| D5 | a known circuit keeps its familiar shape | prefer, strong | HH |
| D6 | a decoupling capacitor is wired at its pin, or grouped with a note naming the pin | must | O4 |
| D7 | capacitors on one rail stand in a row | prefer | human 89 %, ours 31 % |
| **Wires and names** | | | |
| E1 | wires horizontal or vertical | must | HH |
| E2 | few bends and crossings | prefer | IEC |
| E3 | wire short nets; name long ones (humans wire nearly all under 25 mm, almost none over 100 mm) | prefer | measured |
| E4 | small sheet: supply and ground as drawn rails. Large sheet: a symbol at each point of use | prefer | O2; HH for large sheets |
| E5 | labels read horizontally | must | human 0.3 % vertical, ours 9 % |
| E6 | about eight or more like signals leaving together form a bus; a QSPI-sized group stays plain wires | prefer | O7, page 2 |
| E7 | name a signal once | prefer | HH |
| E8 | only a net that leaves the sheet carries a tag | must | O12 |
| E9 | an analog circuit is wired; connections between chips may be named | prefer | O10 |
| E10 | VOUT is a rail only on a regulator's output; a variable output states its range | must | O11 |
| **Sheet** | | | |
| F1 | nothing over the title or frame | must | HH |
| F2 | room around every part for its text | prefer | HH |
| F3 | large designs split into titled blocks | must above about 15 parts (our number) | IEC; the three large sheets that failed |

This reopens two rules the repo refuted on 2026-05-31: **C2** and **D7**. That test used eight drawings derived from the
generator's own output. D6 and E4 can pull apart at an op-amp, where a capacitor at the pin and one drawn ground rail do
not fit together; the owner has been asked.

## 5. Verification, step by step

Every check returns `{checked, ok, findings}`. `checked: false` never counts as clean, and the last checks run on the
file that is delivered.

| Step | Check to add | If it fails |
|---|---|---|
| JSON in | run `check_spec` inside `build_project` (it is never called there); unknown keys; diode and LED polarity; chips without pin names | refuse on structure, warn on the rest |
| Net and part classes | one class per net with the reason it was chosen; list every guess | warn, ask for `nets[].class` |
| Placement | supporting part near its pin; ground down; input left of output; boxes that include text do not overlap | next candidate, then report |
| Wires | no name used for a short net that could be wired; no detour; nothing outside the frame | one placement retry, then a name |
| Symbols and text | C2, A5, E5 | rotate or move, else report |
| Each repair pass | connectivity unchanged and composition no worse than before the pass | roll that pass back |
| Delivered file | parses; netlist equals the spec; ERC; owner rules (`owner_rules.py`); **the same file the tests compare** | refuse on connectivity, report the rest |
| Picture | vision checker on sheets up to about 15 parts; findings shown to the person | report only |
| Rule change | blind pairs with identical controls against the previous version | do not ship on a loss |

Holes found in today's checks:

- Five scans report a corrupt, unparseable sheet as clean (`except Exception: continue`, `emit_scans.py:75,121,166,194,245,528`).
- `build_project` runs neither `check_spec`, ERC nor a render.
- The delivered sheet carries a tag on every net that the goldens do not have. Tags land on titles and parts, and no
  test sees it (four sheets compared).
- 21 of 101 golden specs are refused by a full build with default settings (19 unregistered footprint names, 2
  unresolved library footprints that may be local to the test machine). The schematic tests skip that step.

## 6. Faults in the example data (not changed; the owner decides)

- LED reversed in `bq25622_charger`, `mosfet_gate_drive` and `regulator_with_fb_and_indicator`. In the last two the
  part's own `purpose` text describes the working direction.
- `dual_ldo_power_tree`: MCP1700 pins 1 and 2 are swapped against the SOT-23 pinout (1 GND, 2 VOUT, 3 VIN).
- `opamp_inverter`: the + input is left open.
- `solar_charger_full` has 18 board nets split, `solar_charger_pd` 12 and `solar_mcu_display` 4, because
  `sch_extractor.extract_nets` ignores mirrored parts and labels in the middle of a wire.
- Five of the 18 hand-drawn references do not match their own spec: `crystal_load_caps`, `crystal_rotated`,
  `four_sided_chip`, `mcu_quad_decoupling`, `mosfet_gate_drive`.

## 7. Suggested order

1. **Checks first**: `checked` flags, `check_spec` in the build, unknown keys, LED polarity, and tests on the delivered file.
2. **Text placement** as a pass after the sheet is final. It moves nothing else and showed the clearest gain for its cost.
3. **`nets[].class` and `parts[].pins`** in the schema, with a warning for each guess.
4. **Rule layout as an opt-in engine** for sheets up to about 15 parts, with today's engine as fallback when any
   *must* rule fails. Needs unit tests, a split of the 150 kB prototype into modules, and a rule for shunt regulators.
5. **Blocks for larger sheets** (F3) before the rule layout is offered above 15 parts.

Steps 1 to 3 help whichever layout engine is used.

## 8. Prior work, and limits of this review

- The idea is published. Weave (arXiv 2607.03835) sorts nets the same way and draws signal nets with a layered engine.
  A competing paper's blinded study gave it 1.15 out of 5 for readability, blaming missing grouping, symmetry and flow.
  `schematizer` 0.3.0 (MIT) and tscircuit take a similar route; tscircuit had to add special solvers back.
- Cadence patent US 7,917,877 covers recursive series and parallel clustering with levels from the power net. Get legal
  advice before shipping something close to it. The papers and patents were read through search extracts only, because
  arXiv and Google Patents are blocked in this environment.
- No person has judged the new sheets. Judges and layout author are models of one family.
- 30 of the 36 unused circuits have fewer than 10 parts.
- The audits were read-only. The gate train was not run, as no product code changed.

# The registered run of #1006

Both arms drawn on 2026-12-29 at commit `f7e9b8568` (the freeze), one after the other on an idle machine
with 4 cores, 3 circuits at a time. "Drawn" and "Measure 1" were written before the locked pairs were judged.

## Drawn

| | 16-25 parts, rule | 16-25, search | 26-40, rule | 26-40, search |
|---|---|---|---|---|
| circuits | 40 | 40 | 40 | 40 |
| drawn, netlist equal to the spec | 38 | 38 | 37 | 37 |
| declined | 2 | - | 2 | - |
| no sheet, the build refused it | 0 | 2 | 1 | 3 |
| seconds, median | 29 | 335 | 40 | 296 |
| crossings, median | 2 | 0 | 8 | 0 |
| LETHAL / HARD of `score_schematic`, sum | 47 / 9 | 38 / 168 | 40 / 21 | 58 / 242 |
| ERC errors, sum | 4 | 4 | 7 | 16 |

Both arms draw 71 circuits: 36 and 35 pairs. Without a rule sheet, and so ties: `lock028`, `lock038`,
`lock041`, `lock067`. Without a search sheet, and so left out: `lock005`, `lock006`, `lock048`, `lock052`.
`lock045` has neither.

`lock006` (24 parts: six displays, six resistor networks, six latches) has 3226 crossings on its rule
sheet. Its netlist is right and nobody can read it. It is in no pair, for the search engine delivers no
sheet of it, so the judging does not show it. All other rule sheets have 99 crossings or fewer.

## Measure 1, correct

- Netlist: holds on all 75 rule sheets.
- **ERC: does not hold as written, in either band.** "No kind of ERC error occurs more often than on the
  search engine's sheet of the same circuit": `power_pin_not_driven` occurs more often on the rule sheet of
  `lock009` (1 to 0), `lock070` (1 to 0) and `lock072` (2 to 0).
- What it is: a plain output pin of the circuit feeds a supply net. KiCad reports that on every drawing:
  as `pin_to_pin` (output against power output) when the net has a PWR_FLAG, which the search engine sets,
  and as `power_pin_not_driven` when it has none. On each of the three circuits the search engine's sheet
  has as many ERC errors in all, or more (4 to 4, 1 to 2, 2 to 2).
- The measure did not foresee that one fault can have two names. It is not reworded after the fact: by
  the protocol both bands fail on it. Whether that decides is the owner's call.

## Measure 2, easier to read

Judged on 2026-12-29 by `claude-opus-5-6`, each pair and its mirror, effort `high`, with tiles; $4.52 in all.
The counts were made again from the raw answers with the sealed key.

| | pairs | rule | search | ties | controls preferred |
|---|---|---|---|---|---|
| pilot again, the calibration of the new judge | 31 | 31 | 0 | 0 | 0 of 4 |
| locked, 16-25 parts | 36 | 36 | 0 | 0 | 0 of 4 |
| locked, 26-40 parts | 35 | 35 | 0 | 0 | 0 of 4 |

- Calibration: the same answer as `claude-opus-5-5` on 30 of the 31 pilot pairs, the opposite on one
  (`big029`, the switch matrix); 3 were allowed. So `claude-opus-5-6` judged the locked pairs.
- No pair got two different answers, and no answer is missing.
- **Measure 2 holds in both bands**: two thirds were asked for, and the sign test gives 2^-36 and 2^-35.
- The batches ran partly side by side and not one after the other. Each pair is a request of its own.
- What the judge says of the search engine's sheets: parts scattered and joined by automatic net names, names
  printed over pins and bodies. Of the rule sheets, now and then: long detours. On `lock049` it sees a supply
  wire that runs over the pin of a switch.
- One model judged. The result is that model's preference, not the agreement of several judges or of people.

## Measure 3, would the owner accept it

The owner rated 20 rule sheets drawn by lot, after the judging. The protocol gives this measure no vote.

| | accept | small edits | redraw |
|---|---|---|---|
| 16-25 parts | 6 | 2 | 2 |
| 26-40 parts | 1 | 2 | 7 |

| sheet | parts | rating | the owner's words |
|---|---|---|---|
| lock003, 005, 017, 019, 020, 035 | 17-23 | accept | |
| lock066 | 33 | accept | |
| lock011 | 18 | small edits | "cascade is OK, but in this construct, it would be advisable the the wire can be bent so that all component form a straight line, or can be in x rows and y columns with the wires connecting to the appropriate DIN and DOUT" |
| lock040 | 23 | small edits | "can be accepted as 1 power cascade, but can be simplified to LDO motifs with pwr flags describing their input and output power." |
| lock074 | 27 | small edits | "D3 seems to be placed out of nowhere - good to express where is should be in proximity to. the switches + transistor motifs should be simplified down to reduce wiring overlap" |
| lock080 | 28 | small edits | "fanout usage is acceptable - SW_IN pin should express that the capacitor + inductors are important power components that are needed to be close to it." |
| lock022 | 17 | redraw | "the wire crossings make it a bit difficult to quickly identify what connects to where - it may be preferred to put C1 closer to the pins it should be connected to, for the connector pins J4-J6 to be net-labelled with annotation, etc." |
| lock031 | 24 | redraw | "5V rail chain cascade to is too complicated of an expression to show that a GPIO flips a transistor, turns on an LED, and delivers power to a pump port. Best to copy a motif structure of the LED and transistor and use for each pump actuator." |
| lock052 | 33 | redraw | "on the use of wires, it does get complicated to follow along - netlabels + annotations may be used instead for digital connections." |
| lock057 | 26 | redraw | "if wiring is this complicated for digital traces between chips, it is preferred to use net labels. the wires to the sensors and the optical relay are help to express the actuation." |
| lock058 | 32 | redraw | "circuit on the first seems to have no connection association to anything at all - worthwhile is to explain its use" |
| lock069 | 32 | redraw | "USB_D+/- wiring is too long - this could be potentially express with netlabel if needed - same with USART pins, and I2C pins. This should allow be better management of the components so they aren't so scattered." |
| lock070 | 31 | redraw | "digital connections don't need long wires to connect; they can be connected via use of net label to simplify things. Wiring helps in the context of analog components." |
| lock071 | 31 | redraw | "if this is an R2R cascade, it would be worthwhile to follow a motif" |
| lock078 | 33 | redraw | "digital connections need not use wires to express connections if the wiring is going to become complicated." |

The judge and the owner answered two questions. The judge said which of two sheets is the better one: always the
rule sheet. The owner said whether the rule sheet is good enough: above 25 parts mostly not. So the limit is **not**
raised to 40 on measure 2 alone, whatever is decided on measure 1.

What the ratings have in common, measured on the drawn sheets: the seven accepted ones have 0 to 8 crossings and at
most 3 wires over 100 mm between chips or connectors. The six where the owner wants names for digital signals
(022, 052, 057, 069, 070, 078) have 11 to 58 crossings and 4 to 9 such wires.

The 20 rated circuits are open from here on: rules are made from them. The other 60 have had their one registered
run. They are not used to tune, and a new claim about the limit needs circuits that nobody has seen.

## The rules made from the ratings

`experiments/rule_layout/OWNER_RULES.md` ("Sheets of 17 to 33 parts") has the rules. Crossings on the 20 sheets, as
rated and with the rules:

| sheet | rating | as rated | now | signals by name |
|---|---|---|---|---|
| lock003, 005, 017, 019, 020, 035, 066 | accept | 3, 0, 3, 2, 8, 0, 1 | the same | 0 |
| lock011 | small edits | 0 | 0 | 0 |
| lock040 | small edits | 0 | 0 | 0 |
| lock074 | small edits | 13 | 1 | 3 |
| lock080 | small edits | 9 | 0 | 0 |
| lock022 | redraw | 58 | 0 | 19 |
| lock031 | redraw | 5 | 0 | 4 |
| lock052 | redraw | 18 | 4 | 66 |
| lock057 | redraw | 38 | 5 | 9 |
| lock058 | redraw | 4 | 4 | 0 |
| lock069 | redraw | 11 | 0 | 7 |
| lock070 | redraw | 19 | 1 | 9 |
| lock071 | redraw | 2 | 0 | 10 |
| lock078 | redraw | 32 | 2 | 20 |

These are the sheets the rules were made from, so the table says that the wishes are met, not that other circuits
gain as much. No rule was made for lock058: the comment asks for an explanation of a part of the circuit, and the
layout has nothing in the spec to take one from.

On circuits the rules were not made from, all of them open, before and with the rules:

| circuits | drawn before | drawn now | crossings before | crossings now | sheets with more crossings |
|---|---|---|---|---|---|
| 150 of up to 15 parts | 150 | 150 | 664 | 309 | dev010 (20 to 21), dev121 (17 to 18) |
| 38 of 16 to 40 parts, built with ERC and the netlist check | 36 | 36 | 412 | 164 | big001 (12 to 28) |

123 of the 150 sheets are the same file as before. Every drawn sheet gives the nets of its spec, and no circuit has a new
ERC error. dev121 now runs into the time limit of 120 s and is finished from what the search had. More search does not
help big001: it has 28 crossings with a third, a half and two thirds of the effort.

## The second look

The owner looked at the 13 sheets that were not accepted at first, as the rules above draw them: 7 accept,
6 small edits, no redraw. With the seven accepted at first:

| | accept | small edits | redraw |
|---|---|---|---|
| 16-25 parts | 9 | 1 | 0 |
| 26-40 parts | 5 | 5 | 0 |

This is no measure 3: the rules were made from these very sheets, and the owner saw them a second time.

| sheet | parts | first | second | the owner's words |
|---|---|---|---|---|
| lock011 | 18 | small edits | accept | "better than previous; the algorithm should consider the real estate of the drawing area and consider making an additional row if necessary, so instead of a 1x9, it would be 1 row of 5 and 1 row of 4" |
| lock040 | 23 | small edits | accept | "acceptable as well" |
| lock074 | 27 | small edits | accept |  |
| lock080 | 28 | small edits | accept |  |
| lock022 | 17 | redraw | small edits | "arrange connectors in 1 area so a review can know of all connectors by viewing 1 section. the 3.3v pwr flag on J3 and J4 need not be connected by wire." |
| lock031 | 24 | redraw | accept |  |
| lock052 | 33 | redraw | accept | "cleaner than before - helpful adds are to add annotations to express what each component is for." |
| lock057 | 26 | redraw | small edits | "wiring of digital pins to the optocoupler can be removed and replaced with netlabel, and the actuation element block can be its own motif. Annotations are helpful to express what flipping each digital IO would do - consider adding a look up table." |
| lock058 | 32 | redraw | small edits | "add notes - otherwise the viewer is asked why the circuit exists" |
| lock069 | 32 | redraw | small edits | "cleaner, though connectors can be in their own space, and don't need to be wired together -e.g. the gnd and 3.3v. The same goes for SWDIO/CLK - those can be reduced to netlabels" |
| lock070 | 31 | redraw | small edits | "better. connector blocks can be expressed by connections to net labels to reduce the amount of wire as well." |
| lock071 | 31 | redraw | accept | "much cleaner and more understandable of a motif. You may even consider exposing Vout as a netlabel instead of a direct wire to the connector; schematic writers often copy the motif and connect with netlabel." |
| lock078 | 33 | redraw | small edits | "button motif is ok - the nice polish would be to group those together. The USB digital wires need not to use wire to connect - netlabel connections are acceptable." |

### The rules made from the second look

Connectors in one area and never joined to each other on a sheet that goes by name, their digital signals by name, an
optocoupler driven by name, buttons together, the output of a ladder by name, a chain in rows where one row needs a
larger page, and the notes and purposes of the spec drawn on the sheet. "Before" is the version of the second look.

| circuits | drawn before | drawn now | same sheet | crossings before | crossings now | sheets with more crossings |
|---|---|---|---|---|---|---|
| 150 of up to 15 parts | 150 | 150 | 128 | 309 | 308 | dev094 (3 to 4), dev104 (5 to 7), dev118 (9 to 13), dev129 (8 to 16) |
| the 20 rated ones | 20 | 20 | 12 | 34 | 26 | none |
| 38 of 16 to 40 parts | 36 | 36 | 19 | 164 | 156 | big001 (28 to 31), big009 and big036 (3 to 6), big020 (0 to 2), five with one more |

Every netlist is right and no sheet has a new ERC error. big006 and big037 are declined as before. The seven sheets
accepted at first are unchanged. The owner has not rated the eight that changed yet.

A long rail is no longer split where a wire would run through the new name: a text with something on it counts as three
crossings there too. That changed 3 of the 150 sheets. Wires through a name and through a supply symbol went from 3 each
to none, for 9 crossings more (299 to 308).

Known and left: big009 is a sheet of wires, so its fan connectors still share +12v and PWM by wire. big036 has its +5V
as a long wire, because the first drawing with clean texts is taken. The pass that places captions last may put one
right beside a name (16MHz at HSE_OUT on lock069).

## The third look

The owner looked at nine sheets: the eight that the rules of the second look had changed, and lock058, the same sheet as
in the second look. 8 accept, 1 small edits. With the eleven that had not changed since they were accepted:

| | accept | small edits | redraw |
|---|---|---|---|
| 16-25 parts | 10 | 0 | 0 |
| 26-40 parts | 9 | 1 | 0 |

| sheet | parts | second | third | the owner's words |
|---|---|---|---|---|
| lock022, 057, 058, 078 | 17-33 | small edits | accept | |
| lock011, 052, 071 | 18-33 | accept | accept | |
| lock069 | 32 | small edits | small edits | "can be made more compact now - no need for long wire to R3, or long I2C2 wires" |
| lock070 | 31 | small edits | accept | "can also be made more compact now; connectors can be grouped together" |

Like the second look this is no measure 3: the rules were made from these sheets.

**The decision:** "Raise limit to 25" (the owner, 2026-12-29). `sheet_layout="auto"` now gives a sheet of up to 25 parts to
the rule layout, and `"rule"` still draws a larger one. The registered run stands as it is above: the
judge preferred the rule sheet on all 71 pairs, and the owner accepted 6 of the 10 rated at 16-25 parts, before the rules
made from them. The ERC part of measure 1 did not hold as written; the limit is the owner's decision, not the outcome
of the protocol.

### The rules made from the third look

On a sheet that goes by name the bare middle of a long wire is cut out, and the header of another board stands with the
connectors. "Before" is the version the owner saw in the third look.

| circuits | drawn before | drawn now | same sheet | crossings before | crossings now | sheets with more crossings | wire in the changed sheets |
|---|---|---|---|---|---|---|---|
| the 20 rated ones | 20 | 20 | 15 | 26 | 26 | none | 6.5 m to 6.0 m |
| 38 of 16 to 40 parts | 36 | 36 | 22 | 156 | 156 | none | 20.3 m to 18.7 m |
| 150 of up to 15 parts | 150 | 150 | 135 | 308 | 308 | none | 13.0 m to 12.0 m |

Every netlist is right, no sheet has a new ERC error, and no count of faults rose. The changed rated sheets are lock022,
057, 069, 070 and 078; lock069 has 17 % less wire on 29 % less paper, lock070 12 % less wire on 23 % less. The owner has
not seen them yet. Of the 15 small sheets that changed, dev049 did so because of main, not of these rules: it writes the
names of a differential pair that KiCad named on their wires.

### The repository's own circuits (2026-12-30)

Another branch had measured the sheets of 16 to 24 parts in this repository and set the limit to 18, for two faults at 19 and
20 parts: on 5 of 24 sheets a wire ran over the name of a supply symbol, and `esp32c3` was declined. The owner's limit of 25
stands, and both faults are fixed:

- Three or more supplies side by side on a chip had their capacitors one row over the other, and the lead of a pin ran through
  the name beside it. The outer ones now hang low to both sides, the inner ones stand higher between them.
- The capacitor of a supply between two pins of another stood on a lead of the other. That supply now goes over the other one.
- A lone supply symbol steps aside from the lead of the supply beside it.
- The marks that tell the halves of a net apart counted as drawn letters, so a name could stand under a symbol.

"Before" is the version right before these four, with main merged in.

| circuits | drawn before | drawn now | same sheet | crossings before | crossings now | sheets with more crossings |
|---|---|---|---|---|---|---|
| 53 of this repository, 15 to 24 parts | 48 | 49 | 37 | 147 | 150 | `fe1_1s` 4 to 5; `esp32c3`, drawn now, has 2 |
| the 20 rated ones | 20 | 20 | 11 | 26 | 25 | none |
| 38 of 16 to 40 parts | 38 | 38 | 23 | 200 | 200 | none |
| 150 of up to 15 parts | 150 | 150 | 135 | 311 | 313 | dev093 0 to 5 |

On the 53, wires over the name of a supply symbol went from 6 to 0. The four not drawn lack a symbol library (3) or a value (1).
dev093 went by name and is wired now: with the right width of its names it is just under the measure for "hard to follow".
Two of the 38 (big006, big037) are declined later, by the checks of a build, and count here as drawn. The owner has not seen
the changed sheets.

## The fourth look

The owner looked at the same nine sheets as redrawn after the third look (2026-12-30). 8 accept, 1 small edits. With the
eleven that were accepted before:

| | accept | small edits | redraw |
|---|---|---|---|
| 16-25 parts | 10 | 0 | 0 |
| 26-40 parts | 9 | 1 | 0 |

| sheet | parts | third | fourth | the owner's words |
|---|---|---|---|---|
| lock011, 022, 057, 058, 070, 071, 078 | 17-33 | accept | accept | |
| lock069 | 32 | small edits | accept | |
| lock052 | 33 | accept | small edits | "strange decap cascade for U9 U10 wherein GND is oddly shared between the two components" |

Again no measure 3: the rules were made from these sheets. The fault on lock052 was there in the third look too.

### The rules made from the fourth look

The bypass capacitors of two chips share no wire, neither ground nor supply, unless one drawn supply leads to both chips, and
each stands at the supply pins of its own chip (#1190). "Before" is main as of the fourth look. Ground shared: sheets on which
one ground wire joins capacitors that no supply wire and no chip has in common, as far as the wires tell.

| circuits | drawn, before and now | same sheet | crossings, before and now | ground shared before | now | wire in the changed sheets |
|---|---|---|---|---|---|---|
| the 20 rated ones | 20 | 17 | 25 | 2 | 0 | 3.2 m to 3.0 m |
| 38 of 16 to 40 parts | 38 | 28 | 200 | 1 | 0 | 9.3 m to 9.2 m |
| 150 of up to 15 parts | 150 | 140 | 296 | 3 | 1 | 4.5 m to 4.5 m |
| 53 of this repository, 15 to 24 parts | 49 | 47 | 150 | 3 | 1 | 0.9 m to 0.8 m |

Every net is right and no count of faults rose on any sheet. Of the nine sheets of this look only lock052 changed: U9, U10
and U8 each have their capacitor at their own +3V3 pins with a ground of its own, on 6 % less paper. lock005 and lock066,
accepted earlier, changed too. Of the two that still share a ground one is a chain of regulators on a small sheet, where the
drawn ground runs under all of them (O2), and on the other they are the battery and the system capacitors of one charger.

big018 takes 45 % less paper. One sheet is worse in one point: on `dev_17_timer_amp` the capacitor of the op-amp was wired to
its supply pin and stands off to its right now, with symbols of its own. The arrangement before costs less by the new rules
too, and the search does not find it.

A review of the first version found that it held only on sheets like these: with the supply pins on the left, with a supply
called VCC, or with chips one over the other, two chips still shared a wire or the capacitors stood in one row at the first
chip. `test_rule_layout_own_ground_1190.py` has each of these.

Chips one over the other are not solved for every sheet. Of six made-up ones, four have every capacitor wired to its own chip
now, one of them with three crossings where it had none. On the other two some capacitors still stand nearer to another chip
than to their own: the search weighs this and does not always avoid it. The owner has not seen the changed sheets.

## The fifth look

The owner looked at the 25 sheets of all sets that the fourth look's rules had changed, each beside the one before
(2026-12-31). 21 accept, 4 small edits, no redraw. Accepted: lock005, 052, 066; big011, 017, 021, 026, 033, 037, 039, 040;
dev010, 043, 057, 085, 101, 117, 127, 132, 142; `dev_17_power_tree`. With lock052 all twenty rated sheets are accepted.

| sheet | parts | the owner's words |
|---|---|---|
| `dev_17_timer_amp` | 17 | "R5 should be horizontal like before, and C7 should be the decap for U3. C5 having a different ground is find and more preferred" |
| big018 | 19 | "if V_BATT is and output, the net label should be placed outward of the voltage follower" |
| big012 | 40 | "feedback of 5V is preferred, though this could be acceptable" |
| dev148 | 12 | "both are extremely awkward placement (for both) - C59,C61,C71 could be a separate decap structure" |

Again no measure 3: the rules are made from these sheets.

### The rules made from the fifth look

What each remark became is in `experiments/rule_layout/OWNER_RULES.md` (#1217). "Before" is main as of the fifth look.

| circuits | drawn, before and now | same sheet | crossings before | now | wire in the changed sheets |
|---|---|---|---|---|---|
| the 20 rated ones | 20 | 15 | 25 | 25 | 6.1 m to 6.0 m |
| 38 of 16 to 40 parts | 38 | 28 | 200 | 199 | 12.9 m to 12.7 m |
| 150 of up to 15 parts | 150 | 102 | 296 | 294 | 25.1 m to 23.9 m |
| 53 of this repository, 15 to 24 parts | 49 | 38 | 150 | 150 | 10.6 m to 10.1 m |

Every net is right, no count of faults rose on any sheet, and none misses a rule that it kept before. On most of the 74
changed sheets no part moved: the ground or supply wire of a small group is shorter. The parts moved on big001, big002,
big012, big018, dev090, dev132, dev148 and `dev_17_timer_amp`.

The counts do not show everything. Agents looked at the 82 sheets that an earlier version had changed, before and after:
raised bars lay on the numbers of chip pins, three new symbols stood in a tight spot, and the power input of
`dev_17_timer_amp` had gone behind its output. No check had a word for any of these. They are rules now.

Two reviews with made-up circuits found that the first versions held only on sheets like the four. A chip with a negative
supply that is no amplifier was declined; an amplifier with its shutdown pin on the supply had the capacitor at that pin; the
price for the names of outputs led the search into dearer sheets; the group of loose capacitors ran a wire from one block of
the spec to the next, and fell apart over a capacitor between two supplies; a fixed regulator lost the common ground of its
two capacitors; an output lost its name when the search was stopped early. `test_rule_layout_at_home_1217.py` has these.

Some made-up circuits are worse in one respect and stay so. With an LM358 behind a regulator, the regulator stands apart from
its input connector or capacitor; one comparator sheet has two crossings and had none. These arrangements cost less by the
prices the engine had already. The owner has not seen the changed sheets.

# #719 — hierarchical sheets made of blocks: a prototype and its numbers

Can an agent divide a large design into small blocks, and can the rule layout (#366) then draw the
whole multi-sheet project? Four DEV projects of `hier_corpus_157`, KiCad 10.0.9, 2026-12-24. The plan
that rests on this: [`design/hierarchical_schematic_tool_plan_719.md`](../../design/hierarchical_schematic_tool_plan_719.md).

**The prototype is now the product** (2026-12-29): the tools `check_sheets` and `compose_sheets`, their library
`silkrein.authoring.sheets`, the drawing code `silkrein.schematic.authoring.block_sheets`, and the skill
`hierarchical-schematic`. The prototype's own files (`compose.py`, `tidy.py`, `together.py` and the others named
below) were deleted after the product had drawn 37 of 38 divided projects byte for byte the same; commit `488e4006` has them. The
numbers below are the prototype's, unless a section says otherwise.

## Results

In every run of the four tuning projects with blocks each part was drawn, every pin the spec wires was joined as the spec says (KiCad's
netlist, no short and no open among them), and KiCad's ERC gave no error.
**This is a development result**: the prototype was repaired on these four projects until they passed.
Earlier versions lost parts and gave ERC errors. It is not a success rate.

| Project (parts) | Plan | Blocks (drawn) | Time | Crossings | Blocks over 3 | Nets cut | Unnamed labels | Other faults |
|---|---|---|---|---|---|---|---|---|
| complex_hierarchy (68) | large | 7 (4) | 8 s | 0 | 0 | 18 | 0 | 1 |
| complex_hierarchy (68) | small | 7 (4) | 8 s | 0 | 0 | 18 | 0 | 1 |
| complex_hierarchy (68) | rule | 5 (3) | 9 s | 8 | 0 | 54 | 44 | 1 |
| pic_programmer (63) | large | 8 (8) | 11 s | 7 | 1 | 12 | 0 | 1 |
| pic_programmer (63) | small | 8 (8) | 12 s | 8 | 1 | 12 | 0 | 1 |
| pic_programmer (63) | rule | 7 (7) | 10 s | 7 | 1 | 30 | 20 | 1 |
| multichannel (114) | large | 13 (4) | 9 s | 81 | 4 | 28 | 0 | 0 |
| multichannel (114) | small | 17 (5) | 11 s | 5 | 0 | 40 | 0 | 24 |
| multichannel (114) | rule | 13 (6) | 13 s | 8 | 0 | 92 | 92 | 6 |
| coldfire (160) | large | 17 (16) | 28 s | 50 | 5 | 152 | 0 | 6 |
| coldfire (160) | small | 18 (17) | 28 s | 54 | 5 | 161 | 0 | 6 |
| coldfire (160) | rule | 27 (22) | 27 s | 9 | 0 | 237 | 38 | 6 |

*Plan*: `large` and `small` are one agent answer each from two model tiers; `rule` is `no_agent_plan.py`,
with no model. *Drawn*: blocks left after equal ones are drawn once. *Time*: whole run on 4 cores (blocks,
root, netlist, ERC), one run, on a machine that did light other work. *Crossings*: on the sheets, a repeated
block counted each time. *Nets cut*: local names that join
blocks of one sheet, summed over the blocks, without supplies and without the one hierarchical label of each port. *Unnamed
labels*: drawn with KiCad's own name, such as `Net-(C9-Pad1)`. *Other faults*: found by the layout's own
check, and not fixed. All rows are at 2,000 evaluations for each group; 14,000 is the layout's default.

How hard the layout tries, with the `large` plans (time, crossings):

| Effort (evaluations) | complex_hierarchy | pic_programmer | multichannel | coldfire |
|---|---|---|---|---|
| 500 | 4 s, 0 | 8 s, 7 | 5 s, 97 | 21 s, 52 |
| 2,000 | 8 s, 0 | 11 s, 7 | 9 s, 81 | 28 s, 50 |
| 6,000 | 16 s, 0 | 18 s, 8 | 23 s, 40 | 48 s, 35 |
| 14,000 | 24 s, 0 | 28 s, 8 | 39 s, 12 | 66 s, 39 |

At full effort, for every way to divide (time, crossings):

| Division | complex_hierarchy | pic_programmer | multichannel | coldfire |
|---|---|---|---|---|
| large | 24 s, 0 | 28 s, 8 | 39 s, 12 | 66 s, 39 |
| small | 32 s, 0 | 43 s, 8 | 41 s, 4 | 75 s, 39 |
| rule | 28 s, 6 | 35 s, 9 | 47 s, 8 | 53 s, 6 |
| whole | 23 s, 4 | 61 s, 18 | 33 s, 36 | **139 parts not drawn** |

*Whole*: each human sheet drawn in one piece by the same code, with 60 s for each sheet.

What this says:

- **Blocks help most on the large sheets.** The 66- and 73-part coldfire sheets are declined in one piece. The 56-part
  pic_programmer sheet comes out as a sprawl on A1, and in blocks as a readable A3 page in half the time. At 26 to 29 parts
  a whole sheet is drawn well enough to compete, so the size from which blocks pay is not known.
- **Fewer crossings do not mean a better division.** Cutting a circuit hides its crossings behind names. The rule without a
  model cuts 1.6 to 3.3 times as many nets as the `large` plan. On multichannel it takes feedback parts away from their
  op-amp. Its many labels like `Net-(C9-Pad1)` are no fault of its division: it was given no way to name nets.
- **30 joined pins is a warning level, not a law.** A joined pin is a pin on a signal net with two or more pins in the
  block (`joined_pins.py`, runs at 2,000 evaluations, equal blocks once):

  | joined pins | blocks | with more than 3 crossings |
  |---|---|---|
  | 0–10 | 48 | 0 |
  | 11–20 | 42 | 7 |
  | 21–30 | 9 | 0 |
  | 31–40 | 5 | 5 |

  The plans overlap: the 5 are 3 different circuits, and so are the 7. No block lies between 24 and 30, and the level was read off
  this table. In `hybrid_backtest_719`, 60 of 64 sheets up to 30 had 3 crossings or fewer, and 39 of 71 at 31 to 60.
- **The two model tiers divided alike.** One answer each does not rank them.
- **The root page fails beyond a few nets**: 0 to 4 crossings on three projects, 259 on coldfire (53 nets).
- **Two of the four projects have a fault that the product refuses today**, under every plan and in one piece too: a ground
  symbol on a capacitor's body (complex_hierarchy) and a power symbol on a socket (pic_programmer).

## Eight projects it was not tuned on (stage B, before the owner's look)

Rules and draw: [`STAGE_B.md`](STAGE_B.md). Eight projects of 36 to 149 parts, human sheets, each divided by an agent and by the rule, full
effort. Every part was drawn in all 16 runs. **The first pass joined pins wrongly on 2 of the 8 projects**, each in both ways:

| Project | Fault in the first pass | Cause |
|---|---|---|
| `hdev011` | +3V3 in two or three pieces | fed by an ordinary output pin, so a signal to the layout: a label in some blocks, a power symbol in others |
| `hdev010`, agent | three motor phases cut off from their connectors | a net called `inverter stage/A`: its last part alone was written at a lone pin |
| `hdev010`, rule | an unnamed ground **shorted** to GND | a block without GND called its own unnamed ground GND |

All three are in this prototype's naming of nets that cross blocks, not in the layout and not in how the circuit was divided. KiCad's netlist check
found each one. They are repaired in `compose.py`. **So the honest rate on unseen projects is 6 of 8,**
against 4 of 4 on the projects it was tuned on; the plan's stage A would have stopped here for repair (more than 10 % fail). The
second pass is again a development result.

Second pass, after the repair: 16 of 16 runs with every pin joined as the spec says, 14 to 68 s for a project. The ERC errors left are all
`pin_to_pin`, between pins that the original design ties together as well. The four tuning projects were run again: no change in
netlist, ERC or crossings.

The numbers for each way, first and second pass, were sealed until the owner had written the critiques. They are in
`stage_b_results.json` now, with the plans and the key to the sides.

## After the owner's critique

The owner wrote notes on the 12 sheets in place of a vote. [`STAGE_B.md`](STAGE_B.md) sorts them by cause. Most were repaired by two
programs that use no model, so a drawing costs nothing more:

**`together.py` repairs a division**, an agent's or the rule's. It moves parts between blocks by the engine's own reading of
the circuit:
- a crystal and its capacitors go to the chip they clock, **also from another sheet**;
- the pull-ups of a bus go to its main device;
- buttons and joysticks stand together, a protection part stands at its connector;
- a capacitor, resistor, LED or transistor whose wired nets all lead to one other block goes there;
- chips that share many named signals get a block each, so names join them and not a bundle of wires.

It also lists named nets that reach only one pin, or a crystal that reaches no chip (`open_nets`). On `hdev010` that found an
unfinished design: only the ground pins of its microcontroller are joined to anything.

**`tidy.py` goes over each finished block**: a long wire to a supply or ground becomes a second symbol; a supply is named by its symbol, not
by a label on the wire; a pull resistor is wired straight to its row; names at the pins replace buses; a wire that passes close to a net
name moves away; a divider says what it gives; texts that run into one another are reported. `compose.py` keeps one symbol for
a part used more than once, and a block is never narrower than its title.

The eight divisions the owner saw, drawn again at full effort. Every pin is joined as the spec says, and the ERC errors and warnings are the
same as before:

| Project | Way | Time | Parts moved by `together.py`, times | Crossings on the function sheets, before → after | On the root page |
|---|---|---|---|---|---|
| `hdev010` | agent | 49 s | 0 | 9 → 6 | 51 |
| `hdev011` | rule | 26 s | 5 | 1 → 1 | 0 |
| `hdev015` | agent | 43 s | 1 | 13 → 2 | 0 |
| `hdev023` | rule | 31 s | 1 | 3 → 0 | 0 |
| `hdev024` | rule | 22 s | 0 | 1 → 1 | 0 |
| `hdev025` | rule | 12 s | 0 | 0 → 0 | **306** |
| `hdev028` | agent | 36 s | 0 | 3 → 3 | 0 |
| `hdev030` | agent | 31 s | 2 | 1 → 1 | 0 |

The other eight divisions and the four tuning projects were drawn at 300 evaluations only: every netlist right. **The root page was as bad as
before** where it has many nets; the next section repairs it.

Of the 25 points that ask for a change, 23 are fixed and 2 are not (the author's look, one time):
- a protection part is still joined to its connector by names, because a wire would run through two resistors;
- a diode pair is not turned so that its supply points up.

Both need another placement; the next section does it. Also open: on `hdev015` one name runs into another, on a
sheet the owner did not see, and on `hdev023` three ports of a header stand on their wire.

## The second round: parts that move

The owner looked at the twelve sheets again. Seven need nothing more, and the other five had eight points left. Most of those
are about where a part stands, which `tidy.py` could not change. `motifs.py` can. It runs after the engine, without a model:

| The owner's note | The rule now |
|---|---|
| decoupling capacitors should be wired to the chip | a capacitor that stands alone hangs on the row of a supply pin of a chip |
| a resistor from a supply to ground "looks like just a short" | it is wired to the gate it holds, and `together.py` brings it into the block of that transistor |
| wire the protection diode to the connector | it stands below the rows it guards, wired to them; the parts beside it make room |
| mirror the diode; pin 3 up | a diode pair is turned until its supply points up and its wired side looks at its chip |
| mirror the oscillator | it is turned over, with its capacitor, when that makes its wires shorter |
| `IRQ2` should run like `IRQ0` and `IRQ1` | a wire with three bends or more is drawn again, with its name on the row of the pin |
| say who uses `VDIV` | the note of a divider names the chip and the pin that read it, when they are on another block |

The wires are drawn by a small router on the grid that pays for bends and crossings. **A change is kept only when nothing got worse** by the
engine's own counts, and by three checks of ours: no text or symbol on a port, no pin that lost its net, no piece of wire without one. A pass that
fails leaves the drawing as it was and is counted (`given up`).

One fault was found on the way: KiCad draws the bar of an active-low name exactly where the wire of the next pin row runs, so
`~{IRQ1}` reads as `IRQ1`. Such a name moves along its wire to a place where the bar shows. At the end of a short stub it cannot, so the owner decided
(2026-12-25) that these names are **staggered**: from the top row down, a stub grows until its name is past the end of the wire above. 17 names on `hdev024` were moved
so, in both divisions. Three stay hidden and are counted (`bars still hidden`): a gate or a crossing wire beside them leaves no room.

All eight points are mended, and **the owner accepted all six redrawn sheets** (2026-12-26), the staggered names included. The seven sheets that needed nothing more stay as they were: five are the same to
the pixel, on one (`hdev024`, peripherals) two names are staggered, and the blocks of one (`7seg_led`) stand closer, on A4 in place of A3, by the packing of the section below. All 20 divisions were drawn
again: every netlist right, ERC as before, no pass given up. A project at full effort takes 15 to 51 s (before: 12 to 49 s). On the 20
divisions the passes drew 22 wires again, hung 7 parts at a pin, turned 5 parts, wired 2 protection parts, moved 3 names along their wire and staggered 17. Numbers: `second_round` in
`stage_b_results.json`.

**Known limits:** the protection part is wired only to a connector whose rows leave to the right. The wire from its supply pin crosses one other
wire. A row of equal parts that stand alike is never turned, so that it stays alike.

**The rules were written for these notes and tried on the same circuits.** Whether they help elsewhere needs projects that were
not used here, and the owner's eyes.

## Further sheets, and a root joined by names

The owner decided on 2026-12-25: titled blocks on one page, and further sheets of the same function when they do not fit. `pages.py` does it,
without a model:

- **When:** the blocks of a function do not fit on A3 (`--page`). The number of blocks is no limit.
- **How:** the fewest sheets, and of those divisions the one with the fewest nets between the sheets. Up to 9 blocks every division is
  looked at. A net between two sheets of a function gets a port, and only the blocks it changes are drawn again.
- **Names:** `main_p1`, `main_p2`, as `build_project` names such pages; the title says `main (1 of 2)`.
- **The root** is wired up to 3 crossings (`--wired`). Above that every pin has the name of its net, and each box lists its blocks.

| What | Before | Now |
|---|---|---|
| coldfire, its two large functions | one A2 page each | two A3 pages each, 52 → 55 ports |
| root of coldfire | A2, 248 crossings | A3, no wires between the boxes |
| root of `hdev025` | A1, 306 | A3, none |
| root of `hdev010` | A2, 51 | A4, none |

All 20 divisions were drawn again at 300 evaluations: every netlist right, ERC as before. As a harder test they were drawn with A4 as the
limit, which makes 39 more sheets: again 20 of 20. A page stays larger than the limit only when one block alone does not fit.
Numbers: `pages_results.json`. coldfire at full effort takes 84 s.

**Known limits:** only one of these projects needs further sheets on A3, so how well the division reads is seen on two functions. A name on
the root does not say where the net goes. When a project is drawn again into the same folder and has fewer sheets now, the old files stay;
the result names them (`left_over`).

### The owner's look, and names or wires (2026-12-26)

The owner accepted all seven pages: the root by names is "likely the preferred approach". One fault was mended: pin 1 of the coldfire
processor had a supply symbol of its own beside ten pins that share one. `tidy.py` had cut it off; it no longer parts pins that stand side by side.

The owner proposed a rule to test: **names in place of wires for more than two connections**. It can be read in two ways:

| Root of | connections | wired | `net`: only nets on more than two sheets by name | `page`: all by name |
|---|---|---|---|---|
| `hdev010` | 13 | A2, 51 crossings | A2, 11 | A4 |
| `hdev025` | 31 | A1, 306 | A1, 264 | A3 |
| coldfire | 55 | 509 crossings | A0, 39 | A3 |
| `hdev015` | 49 | A2, 0 | A2, 0 | A4 |
| `hdev024` | 40 | A3, 0 | not drawn: no net is on more than two sheets | A4 |

By `page` no root of the 20 divisions would be wired, for the smallest has one net on three sheets and the next three nets.

**The owner's answer (2026-12-26):** names are good, wires are good and "strongly convey connections", the mixture `net` is "a bit messy". So the rule
stays: **wires up to 3 crossings, names above that**. Both other readings are taken out of the code again; their numbers are in `pages_results.json`.
The comments the engine writes on a wired root did not help the owner. A wired root now lists the blocks of each sheet, as a root by names does.

**Pull-ups at the processor**, which the owner named as another way: with the six resistors in the block of the processor the engine draws long
wires in steps around them. The owner finds that acceptable but messier than the block of pull-ups, so the block stays.

## Twenty projects no rule was written for (2026-12-26)

Everything above was repaired on circuits the author had looked at. These are the other development projects of the corpus, 34 to 280 parts, none
opened before; `hdev008` is left out, as no sheet of it has more than 15 parts. The first six in the order fixed in `STAGE_B.md` were divided by an agent and drawn at full effort; the other 14 were divided by the free rule
and drawn at 300 evaluations. **The first pass drew 16 of 20 whole and right.** The four others:

| Project | Fault | Cause | Repair |
|---|---|---|---|
| `hdev020` | two LED colours **shorted** | a tidying step moved a wire onto the point where another net has its name | the engine's own net check runs after every step; a step that changes a net is taken back |
| `hdev027`, `hdev005` | four and two blocks refused | the engine takes `SW_Push_45deg`, whose pins are not in one line, for a part that lies in a wire | such a part is drawn as a chip is |
| `hdev007` | the engine stopped | `likeness._grown` fails on a part that belongs to two groups | taken as "not alike" |

The last two are faults of the engine, worked around in `compose.py` (`_mend_engine`). KiCad's netlist check or the engine's refusal showed all four; none was silent.
A ground with a name like `GND_L` was drawn as a supply too, which is mended.

**After the repair all 20 are whole and right.** The six at full effort take 13 to 168 s. This second pass is a development result again; the rate to quote for new
circuits is 16 of 20. The 20 divisions the owner had accepted were drawn again as well: all 117 sheets came out byte for byte the same. What is left:

- 6 ERC errors on four projects, all `pin_to_pin`. Five are a supply flag on a net that an ordinary output pin feeds. The sixth joins two power outputs of one chip, as the circuit does.
- 8 pairs of texts that lie on each other, in five of the 14 projects divided by the rule.
- A processor of five units was drawn in one row, which took an A1 page (`hdev006`). It is A3 since the rules below.
- Taking a block apart lost the title the agent gave it: "Clock select jumper" became `J2 Conn_02x05_Odd_Even`. A plan can now give `titles` for the new blocks,
  and `together.py` lists the ones that are missing. For `hdev003` and `hdev007` the author wrote them after the first drawing.

Numbers: `unseen_results.json`.

### The owner's look at them, and the rules that came of it (2026-12-26)

Twenty sheets of the six projects at full effort. Four were called good or acceptable as they were; the notes on the others:

| The owner's note | The rule now | Where |
|---|---|---|
| a cascade of LED wires is hard to follow; "maintain the same rail motif" | four or more parts of one kind that share two or more signals stand in one column, with an upright wire for each signal | `shapes.arrays` |
| the pi filter should read from left to right; a resistor with a "strange wire loop" around it | a group between two names is turned over when its wires get shorter, and a part at the end of a detour goes onto the straight wire | `mirrored_groups`, `off_detours` |
| connect the two parts of the shield to pin S1 | parts that a name alone joins to a pin nearby are wired to it | `brought_near` |
| a lengthy wire to a name | the name comes back to the pin | `short_tails` |
| supply and ground symbols lie on wires | they move off, or their wire gets a bend | `symbols_off_wires` |
| which capacitor is for what, and which is closest to the pin | capacitors side by side on one supply share its wire, the smallest stands next to the pin and a comment says so; a bank away from its chip says where its supply comes from and which pins it feeds; `decouples` in the circuit is written out when it is there | `banked`, `small_first`, `told`, `says.feeds` |
| optional resistors in a series belong at the chip when nothing else is on their net | a block holds up to 24 parts when the repair adds small parts to a chip, so they fit | `together.MOST` |
| two rows and a title for each section of a large processor; the smallest paper that is enough | the units of a chip are folded into rows on the smallest paper, each with the title the plan gives it (`"titles": {"U1E": "..."}`); one without a title is reported | `folded` |
| a power map on the first page | a text on the top page: each supply, its source, the sheets that use it, set in under the supply it is made from | `says.power_map` |

- The page of the S3 processor went from A1 to A3. The paper is now chosen after the last rule, not before the first.
- A capacitor whose chip has no room below its supply pin hangs on a wire above that row, so it is still wired to its chip (`motifs._over_the_row`).
- A wire that ran on past its name is cut back to it, which KiCad warned of twice on `hdev006`.
- The map and the comments are read off the circuit: pin types, then the pin names `IN` and `OUT`, then the plug a supply comes in on. A supply whose
  source the circuit does not show is listed without one. They are only as good as the symbols.
- Found on the way: the repair of a division broke a tie by the order of a set, so three of the rule's divisions came out differently from run to run. It no
  longer does; two hash seeds give the same answer on all 73 stored divisions.
- Also mended: a port's name with its own wire running through it, a net's name written twice side by side, and a name that ran into the port above it.
- A part's words, or a comment, that touch a name or a symbol move a little (`captions_apart`, `notes_apart`).
- Drawn again with all of it: the twenty projects and the twenty divisions accepted before. Every netlist is still the circuit's. The accepted
  divisions have the same ERC errors and warnings as before. Of the twenty projects, `hdev006` lost its wire-end warning and `hdev019` gained one: a
  wire that runs on only to underline its name (`after_the_critique` in `unseen_results.json`).
- Still open: one resistor on the `hdev007` Config sheet has a wire around its chip, because no straight row beside it is free.
- **These rules were written on the very sheets they are shown on.** How often they help or harm on other circuits is not measured.

### The second look, and the motifs without an agent (2026-12-27)

The redrawn sheets were called good, one acceptable, with four spots left:

| The owner's note | The rule now | Where |
|---|---|---|
| a wire runs through the mark at `IRQ` | the mark of a net that nothing drives gets a clear millimetre; the engine places it after the passes here, so no check had seen it | `shapes.sources_off_wires` |
| a ground symbol is "a bit close" to the crystal | a supply symbol that points sideways keeps 1.2 mm from a part (it was 0.64 mm); this also moved the grounds of the key switches | `symbols_apart` |
| a cross that is "rather small" | KiCad's own mark on a pin that the symbol calls "not connected"; such a pin gets the ordinary cross too, unless the symbol hides it | `compose._plain_crosses` |

**Can the rules make the two motifs by themselves?** Both sheets had been divided by an agent, and drawn by rule. So both circuits were
divided by the free rule (`no_agent_plan.py`) instead. At first the answer was no: the rule cut a group of parts in the order of
their references, so 15 LEDs made one strip in the order 0, 7, 6, 5 and the 16th stayed with the chip, and the Wi-Fi chip lost its capacitors. These rules were
missing; `arrays` to `words` are in `together.py`:

- `arrays`: parts of one kind on shared signals leave the chip's block and stand in even columns of eight at most, in the order of their own signal.
- `pieces`: small parts that hang together in a block without a chip go to the chip they are wired to; a group with a part of its own kind, such as an
  antenna and its filter, gets a block.
- `banks`: capacitors left over go to the one chip on the sheet that their supply feeds.
- `words`: a block is called by its chip, and a net that KiCad numbered by the name of its pin (`SW_IN` for `Net-(U7-SW_IN)`).
- In a column, what drives the first rail stands first (`shapes._column`).
- `chained`: a block that is one chain, such as an antenna filter, stands on one straight wire with its parts to ground below (`shapes.chained`).
  Before that the engine drew this filter straight or doubled back depending on nothing but the name of its net.

No agent's plan among the stored ones is changed by them.

What came of it, drawn whole, with every netlist equal to the circuit's:

| Circuit, divided by the rule | Result |
|---|---|
| the LED controller | the two columns of eight with their transistors, and the driver with its four capacitors: the division the agent had made, but for three of those capacitors |
| the single-board computer, Wi-Fi sheet | the same two blocks, part for part, as the agent's; the filter on one straight wire |
| three shuffled copies: parts renumbered, listed in another order; every net still joins the same pins of the same symbols | the motifs hold in all three |
| two smaller copies: 10 LEDs, 5 LEDs | the motif holds in both, with five LEDs to a column |
| 14 other projects divided by the rule | no new ERC error; `hdev016` lost a warning and has two names that touch; on `hdev009` two loose capacitors now stand on the supply wire of their chip |

- The twenty divisions accepted before, drawn again: netlists, ERC, crossings and touching texts are all as they were.
- **The owner looked (2026-12-27): the two sheets drawn without an agent are good.** Of the sheets redrawn beside them two are good and three acceptable.
- A sixth copy, "two colours", is withdrawn. The script cut the blue pin off all 16 LEDs and left the blue transistor and its enable signal in place, so the copy
  was a broken circuit and not a smaller one; the owner saw it at once. The drawing showed the circuit as given, and the repair had listed `BLUE` under
  `open_nets`, but nobody had read that list. A changed copy is now compared with its original, net by net, before it counts.
- An agent's words are still better: "Antenna matching" against "AE1 KH-5220-A56_U.FL".
- On the main sheet of the LED controller a plug stands so near the chip that the names `SWIM` and `PWCLK` touch.
- The keys of a keyboard matrix (`hdev013`) are still cut into groups by their references: a motif that is missing.
- The rules were written while looking at these two circuits, and a changed copy is not a new circuit. The 14 projects show that the rules do no harm there, not
  that a reader would call their sheets good.

## The outside baseline: `schematizer` 0.3.0

An open-source tool (MIT, 2026-12-05) that turns a hierarchical netlist in JSON into KiCad files. Run on the same four projects
and human sheets by `schematizer_arm.py`, seed 42. Both tools are counted here by one ruler that reads only the wires in the
files; for our pages it gives the same crossings as our own count. All numbers: `schematizer_results.json`.

| Way | complex_hierarchy | pic_programmer | multichannel | coldfire |
|---|---|---|---|---|
| ours, agent's blocks, full effort | 24 s, 0 crossings, 22 labels | 28 s, 8, 27 | 39 s, 12, 40 | 66 s, 39, 340 |
| `schematizer`, wired, best of 3 | 1 s, 28, 6 | 5 s, 39, 16 | 2 s, 64, 20 | **routing fails** |
| `schematizer`, nets over 6 pins as labels | 1 s, 0, 42 | 1 s, 0, 52 | 2 s, 12, 110 | 2 s, 18, 454 |
| `schematizer`, a sheet for each of the agent's blocks | 1 s, 10, 41 | 1 s, 18, 48 | 0.5 s, 28, 86 | 1 s, 82, 652 |

- **It is 6 to 40 times faster, and correct on these four.** Whenever it drew, every part was there and the netlist was right, on the 66- and
  73-part coldfire sheets too, which our layout declines in one piece.
- **Its pages read worse** (the author's look, not blind). With labels it cuts circuits into pieces: names such as
  `Net-(C201-Pad2)` stand on end, run over each other and over parts, and one leaves the page. Wired, a 56-part sheet is readable but
  sprawls over A2, with no groups and no titles.
- **On the eight unseen projects it does less well.** Wired, it gives up on 4 of 8. With labels it draws all 8, but joins nets wrongly on 2:
  it puts the labels of two different nets on one point (six shorts on `hdev010`; on `hdev030` RTS is joined to GND, cause not traced).
- On the four, 2 or 3 ERC errors a project, all `power_pin_not_driven`: it writes no power flags. That is easy to add.
- **Use for us:** not in place of the blocks. At most a preview in a second, and only behind the netlist check.
- Its input took two repairs in the adapter: KiCad refused the sheets at first, and **the netlist check still said "ok"**, because it passes
  over pins it cannot find. The adapter now fails such a file. This is the gap that phase 0 of the plan closes.

## The agent's part

The prompt is in [`PROMPT.md`](PROMPT.md), the answers in `plans/`. **The human sheets were given; the agent
only divided them.** All 8 plans were valid at the first try in this prototype's format: each part once, on its
sheet, no block over 15 parts. Repeated sheets have blocks of equal names, which the product's `clusters`
key would refuse today.

| Project | Tier | Seconds | Output tokens | Input written to cache | Input read from cache | Price | Price without a cache |
|---|---|---|---|---|---|---|---|
| complex_hierarchy | large | 18 | 2,050 | 81,361 | 76,235 | $0.48 | $0.67 |
| pic_programmer | large | 22 | 2,563 | 28,925 | 128,381 | $0.25 | $0.68 |
| multichannel | large | 26 | 3,185 | 34,010 | 128,379 | $0.29 | $0.71 |
| coldfire | large | 49 | 6,076 | 43,503 | 218,638 | $0.43 | $1.17 |
| complex_hierarchy | small | 16 | 2,404 | 81,367 | 76,241 | $0.24 | $0.34 |
| pic_programmer | small | 17 | 2,581 | 28,931 | 128,387 | $0.12 | $0.34 |
| multichannel | small | 20 | 3,226 | 34,016 | 128,385 | $0.14 | $0.36 |
| coldfire | small | 37 | 6,108 | 38,103 | 128,399 | $0.18 | $0.39 |

Prices are computed, not billed: $4 in and $20 out for each million tokens for the large tier, $2 and $10 for the small one (the list in
`authoring_ab_1792/harness/judge_api.py`, for the generation before the one used here), cache write at 1.25 times and cache read at 0.1
times the input price. Nearly all input is the start-up context of this session's agents. The circuits are 3,000 to 16,000 characters.

## Reading the pages

Looked at by the author of this file, at page size, one time, knowing which was which:

- `pic_programmer` main sheet (`large`): seven titled blocks on one A3 page, each readable by itself.
- `coldfire` MCU sheet: the 100-pin MCU has its decoupling, its crystal and a name at each pin.
- `multichannel` channel sheet: amplifier and output blocks read well, the tone-control block is hard to follow.
  The `rule` page is worse: overlapping labels, parts away from their op-amp. Drawn whole, the 26 parts are dense but whole.
- `pic_programmer` main sheet in one piece: long wires around the page and loose parts at the side. Hard to follow.
- Everywhere: pages are packed loosely, and a supply named `pic_sockets/VCC_PIC` keeps its path.

No one else has looked at them, and no blind comparison was run. The pages are not committed, because the
circuits belong to others. Rebuild them with the command below.

## Limits

- Four public KiCad examples; a model may know them. One run per cell, one plan per tier.
- The shipping checks of a rule-drawn sheet are not run, nor board, captions, locks, hand edits. Nets inside a
  sheet carry local labels, so KiCad calls them `/sheet/NAME` where a board would say `NAME`.
- One declined block leaves its whole sheet out. That did not happen in the committed runs.
- `ERC errors` are errors only. Warnings are in `results.json` (`pin_to_pin`, `multiple_net_names`).
- TEST projects of the corpus were not used. The plan's last section reports a slip that opened four of
  their files for counts.

## The product against the prototype (2026-12-29)

Both on the drawing engine that PR #771 brought to `main`, 38 divisions of the DEV projects.

- 37 pairs are byte-identical. In the last one both were wrong: LED rings that differ in one footprint counted as one
  circuit, so the copies got the footprint of another ring. Now everything written about a part counts.
- The merged engine drew some blocks worse than the one the owner had judged. Three passes were added for that: a name at each pin in place of
  a named wire that loops round its own part (`hdev023`, 18 crossings to none), room for names that run up or down
  (`hdev006`), and neighbouring name wires that end at one line.
- With these passes every netlist is still the spec's and ERC finds nothing new.
- Then two agents, one after the other, divided two each of the four tuning projects (the sheets were given) with nothing but the
  two tool descriptions. Each project took 2 or 3 calls of `compose_sheets` and ended with the netlist of the spec
  and no ERC error. They found faults that the unit tests had missed, all corrected: a kept block took longer net names without
  room for them, a declared block of pull-ups was dissolved, `VPP/MCLR` was drawn as `MCLR`, the power map named a
  connector as the source of a filtered supply, and a frame reached into the title block of an A4 page.
- Still open from their list: a connector or a jack that stands on the far side of what it feeds, long part values that
  stand close above each other, and pages that are more than half empty.

## Run it

From the root of a checkout, with KiCad 10.0.9. `SPEC` is a spec with `parts[].sheet` and `clusters`
([the skill](../../.claude/skills/hierarchical-schematic/SKILL.md) shows how to write them):

```bash
silkrein check_sheets SPEC
```

```bash
silkrein compose_sheets SPEC OUT_DIR PROJECT_NAME
```

| File | What |
|---|---|
| `plans/` | the divisions of the first test, `<project>.<large, small or rule>.json` |
| `summary.py`, `results.json` | the first numbers, from the runs of the prototype |
| `schematizer_arm.py`, `schematizer_results.json` | the outside baseline, and the check that counts both tools alike |
| `pages_results.json` | further sheets for a large function, the root joined by names; the numbers |
| `unseen_results.json` | the twenty projects no rule was written for, first pass and after the repair |
| `STAGE_B.md`, `stage_b_results.json` | the rules of the owner's look, fixed before its circuits were opened, and its result; the numbers, plans and key |
| `joined_pins.py` | joined pins and parts against crossings, for each block |

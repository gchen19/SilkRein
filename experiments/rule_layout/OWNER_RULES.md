# Drafting rules set by the repository owner (2026-12-22)

Answers from the "Schematic drafting choices" page, and from the page that followed it (marked "page 2"). Where a literature rule, an audit or a judge disagrees with one of
these, this file wins. **Quoted text is the owner's; the "Test" column is our reading of it.**

| # | Rule | Owner's words | Test on a drawing |
|---|---|---|---|
| O1 | A chip is a box, never a connector strip | "The strip should not be used to express a chip, because the strip is suggestive of a header pin connection." | no part with a U reference uses a `Connector_*` symbol |
| O2 | Supply and ground rails are drawn as wires on a small sheet | picked "Drawn rails" | parts of one group hang from one straight wire. Each group may have its own symbol (2026-12-24, below). Not at an op-amp: there the capacitor sits at the supply pin with its own ground symbol (page 2) |
| O3 | Feedback does not cross: put it on the side of the − input, or flip the op-amp and put it above | "What should not happen is the feedback wire crossing over." | no crossing on a feedback net around an op-amp |
| O4 | A decoupling capacitor shows which part it serves: wired beside the pin, or grouped **with a written note naming the part** | "either by wire, or using clear annotation" | each bypass capacitor is wired to its pin, or lies in a group whose note names the part |
| O5 | A feedback tap is always wired, as long as needed. Change the arrangement rather than use a label. It may cross wires (no dot), never a component | "a reviewer would glance at B and say 'that's your power defect there, it has no feedback'" | feedback net is one wired piece, no label joins it, no wire passes over a body |
| O6 | Pull-ups and pull-downs are wired, not joined by label | "try your best to ensure pullup/pulldown resistors are connected by wire, not with net labels" | the resistor's signal pin shares a wired piece with the pin it pulls |
| O7 | Several GPIOs leaving together are drawn as a bus | "multiple GPIO's going out should be expressed as a bus" | eight or more like signals that somebody named have their names at their pins, and no bus (2026-12-25, below). Signals that nobody named are wires, but five or more of them that more than two connectors share make a bus (2026-12-24, below) |
| O8 | The sheet states board intent: notes for rules, shapes round parts of the board that are to be kept apart | "use comments and annotations as needed to express rules, and shapes to express isolation of different parts of the board" | placement-critical parts carry a note; each declared region has an outline and a title |

O3 and O5 fit together: around an op-amp there is always a side with no crossing, so none is accepted. A long regulator
feedback wire may cross other wires if it must.

Notes (O4, O8) must come from the spec (`decouples`, `purpose`, regions) or from a rule that names its source. The
layout never invents a design rule.

## Page 2 (2026-12-22)

| # | Rule | Owner's words | Test, or what it changes |
|---|---|---|---|
| O2/O4 | At an op-amp the capacitor at the pin wins over one drawn ground wire | picked "Capacitor at the pin, own ground symbol" | `amp_bypass_grounds` in `owner_rules.py` |
| O7 | A bus starts at about eight like signals | "QSPI wires or fewer often don't need a bus. It's usually something like 8,16 wires (LCD wires, for example) or drawing multiple gpio pins out to wires." | `BUS_MIN = 8` (it was 3) |
| O9 | How a filtered supply reaches its pin depends on the side the pin is on | "B works because VDDA is on the top, and it looks cleaner to not have a wire crosss. A works because VDDA is on the left." | wire it when the pin faces the filter; use a supply symbol when the wire would have to cross |
| O10 | An analog circuit is wired; connections between chips are named; a block is titled when it is a module of its own | "wires are often used so a viewer can have a good grasp of the current/voltage going through nodes [...] If it's digital/analog input connections on chip packages, net labels to the other components often works better, wherein the analog circuit is sectioned off." | no test yet: it needs a spec key that says which parts form a module (`subsystem` is the nearest) |
| O11 | VOUT is a signal, not a supply | "VOUT of a power component, like an LDO or DCDC could be a supply rail, but then designers often specify the voltage output if it's fixed, VOUT in this context is reserved for variable voltage output, and an annotation presents the voltage output range." | VOUT is a rail only on a regulator's output (`View.is_rail`); a variable output carries a note with its range, a fixed one is named by its voltage |
| O12 | Only a net that leaves the sheet carries a tag | "tags are useful only in the context in which a wire on a different circuit is also connected to it." | no global label on a net whose pins are all on this sheet. `build_project(single_sheet_global_labels="follow")` draws it so; the default does not |

Also decided there: the rule layout becomes the default for small sheets, and the three solar example files are to be
regenerated from a corrected reader (GitHub issue 571 has a pull request for it).

The sheets in `results/` were drawn and judged with a bus from three signals, before these answers. Every signal group
in them that uses a bus would now be drawn as plain wires.

## Symbols and kinds (2026-12-22, from the review of the rule-layout sheets)

The owner's words, whole: "the rule layout is definitely the way to go - we should have some concept of rule violations in
the case of which a symbol does not match properly - so LDO's and transistors + other components use the appropriate
symbol so the algorithm does not get confused. OR some mechanism of identify the symbol and driving a deterministic layout
given those constrains (i.e. if the male header strip symbols are used, they should follow along with typical conventions
of connections)"

| # | Rule | Owner's words | Test on a spec or a drawing |
|---|---|---|---|
| O13 | A symbol must express the part it stands for | "LDO's and transistors + other components use the appropriate symbol so the algorithm does not get confused" | `identify_parts(spec).violations` is empty. The spec check reports each as `parts.*`, with a replacement only when its pin numbers are proven to fit |
| O14 | A part follows the drawing convention of its kind, and a header is a header only when it is one | "if the male header strip symbols are used, they should follow along with typical conventions of connections" | each pin leaves on the side `part_identity.CONVENTIONS` gives its role; a connector keeps its pins in physical order and faces its circuit (`CONNECTOR`); the connector power comes in through stands left of the parts on its nets, the one it leaves through right of them; transistor blocks that repeat are drawn alike |

O13 is the first half of the quote and O14 the second; both are built, not one of the two. The sides in `CONVENTIONS` are
common drafting practice, not the owner's words. A part or pin nobody can identify is `unknown` and gets no convention:
a transistor's pins are never guessed from their numbers.
A connector faces its circuit when at least half of the pins it is wired to stand in front of it. A resistor in the line
is not the circuit: the chip behind it is. Last of all, the search tries each connector that misses this on both sides of
its circuit, for a price of up to eight crossings.
Which way a header faces is read from its symbol: KiCad draws the pins of `Conn_01x04` and its `Socket` on the left and
those of `Conn_01x04_Pin` on the right (#918). For a connector that carries nothing but power the search pays when it
faces the wrong way, and when it stands over or under a part it feeds instead of beside it.
The price of a connector with its back to the circuit is added last. So the search also keeps the arrangement that was the
best with that price all along, and goes on from it at the end.
Many header symbols draw no box, only the ends of their pins. A wire close along those ends looks as if it joined them,
so an upright wire there keeps more than 7 mm off, and no wire takes the place of names round the back of such a header
(#952). That is our reading; the people who drew the 150 `dev` circuits left 7.6 mm or more where they passed three pins
or more.
Where a wire still goes round its own header at the end of the search, the part it leads to is tried in front of the
header, with the pins in their order and upended (#952). It stays there when that leaves fewer such wires and the sheet
is cheaper.

## Pin order of plain chip symbols (2026-12-23)

The question: should plain chip rectangles with pins in package order be redrawn with their pins sorted by function?

| # | Rule | Owner's words | Test, or what it changes |
|---|---|---|---|
| O15 | A plain chip rectangle may be drawn with its pins sorted by function | "Keep sorted pins", and right after it "either or is seen in designs" | our reading: both orders occur in real designs. Sorted is what the layout does; package order is acceptable too and never a fault. O14 therefore judges no pin side on a plain rectangle that keeps its own symbol |

The limits are ours, not the owner's words. KiCad's own symbols, recognised amplifiers, regulators and transistors,
two-pin parts and symbols that draw more than a plain rectangle keep their symbol. A rectangle is redrawn only where its
pins stand against the flow of the drawing. In a sorted box, a signal that nothing says the function of and that runs to
connectors alone keeps the side and the order the part's own symbol gives it.

## Small parts and the part they serve (2026-12-23, #673)

Source: the owner's comments in the blind ballot of #645, given on 2026-12-23 before the owner knew which tool drew which sheet. O20 rests only on
a remark about the eighth pair, made afterwards. The owner allowed the comments to be quoted. `owner_rules_support.py` holds the checks.

| # | The owner's words |
|---|---|
| O16 | "U4, the antiesd diode is not directly connected to the USB-C connector, which is needed to express that it is to protect the input." Of another pair: "both still have the same problem of the antiESD motif" |
| O17 | "A has a crystal motif that should be connected to the microcontroller (proximity dictates importances of connections on a circuit board)." "A has the problem of having a weird crystal motif [...] B has the crystall oscillator not connected". Asked for a longest wire: it is not a matter of wire length but of the style of the motif. The usual form in the row below was put to the owner with a picture of the "weird" one, and confirmed |
| O18 | "for B, GND net label is used instead of GND flag. and power is expressed with netlabels instead of power flags." |
| O19 | "should connect the analog LPF filters to the header to express intent better" |
| O20 | "there's wonkiness on the button filter and analog filter placement." |
| O21 | "typically duplicate circuits are expressed on a hierarchy level first and then duplicated in different sheets." |

| # | What the owner asked for | Check (our reading) | Key |
|---|---|---|---|
| O16 | A protection part is seen at the connector it protects | a wire joins the clamp to a connector pin on each signal line they share. The chip side may go by name. A single two-pin clamp may sit at the chip pin instead (ours) | `protection` |
| O17 | A crystal is wired to its chip and drawn in the usual form | a wire joins each crystal pin to the chip, straight or through one part in series. The usual form: a matching capacitor on each side of the crystal, across its line and at the same height (within 2.54 mm, ours), and the wires of the chip arriving opposite the grounds. Not judged without one load capacitor on each side. The length of the longer side is reported in mm for information; it is no measure of this rule | `crystal` |
| O18 | Ground and supplies are symbols, not text | no text label carries a ground, or a supply KiCad has a symbol for, unless its wired piece has the symbol too. Left out on purpose: a net made by a chip's plain output | `symbols` |
| O19 | An input filter is seen at its connector | a wire joins the resistor of an RC filter to its connector, and (ours) another joins it to its capacitor. The chip side may go by name | `filter` |
| O20 | No odd placement at the button filter and the analog filters | **our reading of what was seen there, not the owner's words:** two parts side by side whose opposite ends are joined, so the wire doubles back; and a sideways step of 0.3 to 2 mm in a wire that goes on in the same direction | `wires` |
| O21 | Repeated channels are drawn once, as a sub-sheet used several times | no check | |

A sheet that lacks a part or a pin of the spec, or has child sheets, is "not checked" unless a fault was found. It is never a pass.

What the checks do not see is in [`OWNER_RULES_SUPPORT.md`](OWNER_RULES_SUPPORT.md).

## A rail in several pieces, and signals without a name (2026-12-24)

Two questions went to the owner, 1 and 2, and one line came back: "1 symbol at each group is fine. 2 probably separate wires
in that case".

| # | The question | Owner's words | Test, or what it changes |
|---|---|---|---|
| O2 | 1. "The ground or a supply is often drawn as several separate symbols instead of one connected wire. We count that as missing your 'drawn rails' rule, on 123 of 149 sheets. Is a symbol at each group of parts fine on sheets with several chips?" | "1 symbol at each group is fine." | a rail in several pieces is met when each piece is a group of parts with the rail's own symbol on it. Symbols inside one group are a miss, and so is a piece that only a text joins |
| O7 | 2. "When a bus carries signals you gave no name, KiCad makes up names like Net-(U1-SW1). Would you still want the bus there, or separate wires?" | "2 probably separate wires in that case" | such a signal is on no bus and does not count towards the eight; it is a wire. In a mixed bundle the named signals alone counted for the bus; since 2026-12-25 they have names at their pins instead (below) |

The rest of this section is our reading, not the owner's words.

"Probably" is soft: a sheet that cannot be read with wires alone was a reason to ask again. That was a sheet of eight headers
in two sets of four, sixteen signals in each set: two buses before, 224 crossings as separate wires. Asked whether unnamed
signals that run between more than two connectors want a bus or separate wires, the owner said "Sure go for bus"
(2026-12-24). A second sheet, a charger with twelve headers, had no bundle above six signals and 200 crossings. Shown it with
a bus from eight, from six (78 crossings) and from five (29), the owner agreed to "Start a bus at five signals instead of
eight, only where more than two connectors share unnamed signals". Everywhere else a signal that nobody named stays a wire.

The owner did not say what a group is. We take what the drawing shows. Two pieces of a rail are **one group**, and want one
drawn rail, when one straight level wire would join a pin of each: below them for a ground, above them for a supply, with a
straight lead of at most 15.24 mm from each pin, over no part and nothing of another net. The arrows of an LED are no part
of its body here: they reach past its pins. One of these must hold as well:

* a drawn wire of another net joins the two parts, and the pins are at most 50.8 mm apart;
* wires join both parts to one third part, and the pins are at most 25.4 mm apart, as with the two capacitors of a regulator;
* the pins stand in one row at one height, at most 25.4 mm apart, as in a bank of capacitors;
* one part is a capacitor, the other a chip, and their pins are at most 12.7 mm apart.

Two pins next to each other on one part are one group when a wire fits along their ends. Two chips or connectors are two
groups, however they are joined, and so are parts of two subsystems. A capacitor above a chip whose ground pin is at its foot
is a group of its own: a rail would have to run down past the chip. An op-amp, the capacitor at its supply pin and a crystal
with its load capacitors keep their own symbols (page 2). The distances are ours.

The layout joins what hangs from one rail, and a short rail stays one wire. A rail that runs 25.4 mm or more from one group
to the next is taken out there and each group gets its own symbol (#785), unless that breaks a rule, adds a fault, or leaves
a capacitor with no wire to the chip it is there for. The
length is ours. It was measured on 44 open test circuits of eight parts or more, summed over their sheets:

| cut from (mm) | never | 50.8 | 38.1 | 30.5 | **25.4** | 20.3 | 15.2 |
|---|---|---|---|---|---|---|---|
| symbols | 400 | 445 | 458 | 473 | **486** | 493 | 497 |
| supply and ground wire (mm) | 9559 | 6139 | 5516 | 4999 | **4600** | 4386 | 4315 |
| wires that cross | 282 | 277 | 276 | 275 | **275** | 274 | 273 |

Two symbols a sheet halve the wire at 25.4 mm. Below that little is won.

## A bundle of named signals (2026-12-25)

The owner saw two sheets, each drawn with a bus and with a name at every pin, and chose "Names at the pins", between chips and
between connectors alike. This replaces the bus from eight signals on for every signal that somebody named; the quotes on O7
above are older. Signals without a name are as they were.

Our reading, not the owner's words:

- The eight are counted as for the bus: like names between the same two parts. Fewer stay wires.
- Other named signals between the same parts as such a bundle have names too when all of them together are eight or more: a
  header with half of its rows by name and half by wire is harder to read.
- Eight or more signals with unlike names stay wires while the wires can be followed, and get names once they are a tangle.
- The names on one side of a part begin in one column, 0.3 mm or more from the pin numbers.
- A part that protects a connector stays wired to it (O16). Only what lies behind it goes on by name.

Later that day the owner saw two more pairs of sheets and chose "1B and 2B":

- A clamp on the lines between two connectors is wired to the one it protects. The other one has names at its pins.
- The names stay at every pin when a part is moved by hand, also where two rows of pins then face each other.

Which connector a clamp protects is our reading: the one that the purpose of the clamp names. Where the spec does not say it,
the socket for a cable or a card, then the connector with most of the lines, then the one with the lowest number.

## Sheets of 17 to 33 parts (2026-12-29, #1006)

The owner rated 20 rule-drawn sheets. All 20 ratings are in `experiments/part_limit_1006/RESULTS.md`. These are the
wishes that hold for more than the sheet they were said about, and the rule each one became.

| the owner's words | the rule |
|---|---|
| "if wiring is this complicated for digital traces between chips, it is preferred to use net labels. the wires to the sensors and the optical relay are help to express the actuation." "Wiring helps in the context of analog components." | Digital signals go by name once a sheet is hard to follow (`digital.py`, `signal_names.py`) |
| "Best to copy a motif structure of the LED and transistor and use for each pump actuator." | Three or more equal stages round a transistor are copies (`copies.py`) |
| "the wire can be bent so that all component form a straight line, or can be in x rows and y columns" | The chips of a chain stand level (`copies.py`) |
| "can be simplified to LDO motifs with pwr flags describing their input and output power" | The regulators of a cascade are blocks, with supply symbols at input and output (`copies.py`) |
| "if this is an R2R cascade, it would be worthwhile to follow a motif" | A resistor ladder has its spine in one line and its rungs under it (`ladder.py`) |
| "it may be preferred to put C1 closer to the pins it should be connected to"; "the capacitor + inductors are important power components that are needed to be close to it" | A part between two pins of a chip stands beside them (`pin_parts.py`, `sides.py`) |

Our reading, not the owner's words:

- **Hard to follow** is 10 crossings, or 4 wires of more than 100 mm between chips and connectors. The seven accepted sheets
  have at most 8 and 3. Below that every signal stays the wire it was, so the accepted sheets did not change.
- Past it, the long signals and those that three others cross get names, and so does the rest of a bundle of which half would.
  The sheet is searched again, and names that do not make it easier are not kept.
- A signal on a pin that stands closer to its neighbour than one line of text stays a wire: two names would lie on each other.
- A search of one or two seconds comes first. Where it leaves 40 crossings or more, the names are there from the start. Of 111
  open circuits 12 were so, all 12 were hard to follow after the whole search as well (13 to 66 crossings), and the next one
  had 21. It saves the long search for a sheet of wires that nobody could follow: 121 s became 19 s and 30 s on two of them.
  The search with names then gets a third of the effort, as every later try does: on 14 circuits the crossings stayed the same or
  fell on all but one (3 to 5).
- **Digital** is a signal between chips and connectors, a controller or another chip of more than four pins among them. A signal
  on a transistor, a relay, an amplifier, a regulator, a crystal or a sensor of a few pins stays wired. (An optocoupler was in
  this list until the second look, below.)
- A signal nobody named gets the name of the pin it is there for, with its part: `U2_RESET`. That is the one kind of name the
  layout makes up. It does not write notes of its own.
- A stage is the transistor with every two-pin part and connector that hangs on it. A copy has its own supply symbols, and the
  signal that a controller drives it with goes by name. Two equal stages, two linked chips, two regulators or a ladder of
  three taps are drawn as before.
- A capacitor counts as between two pins only when nothing else is on either signal. Behind the inductor of a converter there
  may be capacitors; both pins then face the inductor.

Two faults were found on the same sheets and are now refused: a wire that runs over the drawn line of a pin of another net,
because it looks joined to it, and a sheet with more than 150 crossings, which goes back to the search engine.

Supplies side by side on the top of a chip (O4, our reading of "wired beside the pin", 2026-12-30): the capacitors of the
outer supplies hang to the left and to the right on the lower level, those of the inner ones stand higher, between them.
One over the other, the lead of a pin ran through the name of the supply symbol beside it. A supply whose pins stand between
two pins of another goes over that one (`chip_element.py`).

### The second look (2026-12-29, #1006)

The owner looked again at the 13 sheets not accepted at first, as the rules above draw them: 7 accept, 6 small edits. Where
the two looks differ, this one counts.

| the owner's words | the rule |
|---|---|
| "arrange connectors in 1 area so a review can know of all connectors by viewing 1 section"; "connectors can be in their own space, and don't need to be wired together -e.g. the gnd and 3.3v" | On a sheet that goes by name the connectors stand in one area on the left, each with its own supply symbols, and no wire joins two of them (`by_name.py`) |
| "The same goes for SWDIO/CLK - those can be reduced to netlabels"; "The USB digital wires need not to use wire to connect"; "connector blocks can be expressed by connections to net labels" | On such a sheet every digital signal of a connector goes by name, also through a series resistor (`by_name.py`, `digital.py`) |
| "wiring of digital pins to the optocoupler can be removed and replaced with netlabel, and the actuation element block can be its own motif" | So does a signal between a controller and an optocoupler or a relay (`signal_names.py`) |
| "the nice polish would be to group those together" (buttons) | The switches of such a sheet stand in one area (`by_name.py`) |
| "instead of a 1x9, it would be 1 row of 5 and 1 row of 4" | A chain that is wider than an A3 page stands in the fewest rows that fit, the first ones the longer (`folds.py`) |
| "You may even consider exposing Vout as a netlabel instead of a direct wire to the connector" | The output of a ladder reaches its connector by name; the ladder itself stays wired (`copies.py`, `pulls.py`) |
| "Annotations are helpful to express what flipping each digital IO would do - consider adding a look up table"; "add notes - otherwise the viewer is asked why the circuit exists" | What the spec says is drawn: a table "Signals" of the nets with `purpose` and `show_purpose`, and `annotations` that stand beside the parts they are `about` or under the drawing (`legend.py`) |

Our reading, not the owner's words:

- **A sheet that goes by name** is one that is hard to follow as defined above. A sheet that is easy to follow keeps its wires
  between connectors and to optocouplers, so no accepted sheet changed.
- On such a sheet a wire between a chip and a connector is long from 50 mm on, not 100.
- The groups of an area stand below or beside each other, whichever takes the smaller page.
- The layout never makes up a note. The texts have to come from whoever writes the spec: a circuit without them is drawn
  without them.

### The third look (2026-12-29, #1006)

Nine sheets, eight of them changed: 8 accept, 1 small edits. With it came "Raise limit to 25": the rule layout is now the
default for a sheet of up to 25 parts (`MAX_PARTS`).

| the owner's words | the rule |
|---|---|
| "can be made more compact now - no need for long wire to R3, or long I2C2 wires" | On a sheet that goes by name the bare middle of a long wire is cut out, and what is behind it moves up (`compact.py`) |
| "can also be made more compact now; connectors can be grouped together" | The header of another board stands with the connectors, whatever its reference says (`reading.py`) |

Our reading, not the owner's words:

- A wire is long from 24 grid steps (30 mm) on. At least 8 steps stay of it, and 4 between two things that come side by side.
- The cut is a strip as high as the page. It may step aside between two rows, and it passes through no part, text, symbol,
  upright wire, wire of less than 14 steps, group of copied stages, or column of like parts. So the order of things in every
  row stays, and no wire crosses a new one. A cut that adds a fault, or a miss of one of the rules above, is taken back.
- A supply or a ground that ran far between two groups gets its two symbols before the cut, so the groups stay apart.
- The header of another board is a "chip" with all its pins on one side and two or more of them grounds by name. A sensor module
  with one ground pin is not one. It is a connector only on a sheet that goes by name, and only when no wire ties it to the
  circuit: one with a transformer or a filter on its pins stays wired.

### The fourth look (2026-12-30, #1190)

The nine sheets as redrawn after the third look: 8 accept, 1 small edits (lock052, 33 parts).

| the owner's words | the rule |
|---|---|
| "strange decap cascade for U9 U10 wherein GND is oddly shared between the two components" | The bypass capacitors of two chips share no wire, neither the ground nor the supply (`own_ground.py`) unless one drawn supply leads to both chips, and each stands at the supply pins of its own chip (`cost.py`) |

Our reading, not the owner's words:

- Two capacitors belong together where one supply wire leads to both, where one chip has both (the input and the output of a
  regulator), or where no chip is known for either (on one supply only, until the fifth look). A supply that leads to one chip only has the
  capacitors of that chip. A third capacitor between two others joins them.
- Which chip a capacitor serves is partly a guess (`m.serves`). The guess places it and keeps its wires apart. The note beside
  it still says only what is known.
- A ground wire that joins two groups in the end is cut between them, however short it is. The check of O4 names any that stays.
- A capacitor that takes its supply by symbol stands on the side of the chip where the pins of that supply are, not in the
  column of the chip, and level with it where chips stand one over the other. With the pin on top, or pins on both sides,
  either side will do. It takes no wire to the supply of the chip next door.
- On a sheet that goes by name the ground wire of a chip with its capacitor leads to no pin of another chip either. On a
  smaller sheet the drawn ground still runs under all of them (O2).

### The fifth look (2026-12-31, #1217)

The 25 sheets that #1190 changed: 21 accept, 4 small edits.

| the owner's words | the rule |
|---|---|
| "C7 should be the decap for U3", "R5 should be horizontal like before" (dev_17_timer_amp) | The smallest capacitor of an amplifier lies at its supply pin with its own ground also where the sheet draws that supply, positive or negative, as a wire (`graph.py`). It was a loose part beside the amplifier there |
| "C5 having a different ground is find and more preferred" (the same sheet) | Kept as it is |
| "if V_BATT is and output, the net label should be placed outward of the voltage follower" (big018) | The name at the open end of an output stands behind the part that gives it; anywhere else costs more than a crossing (`cost.py`). A sheet that is found with it elsewhere is searched on from there at that price (`search.py`) |
| "feedback of 5V is preferred, though this could be acceptable" (big012) | A feedback pin watches its supply and is no load of it: it may share the wire of the capacitors there (`own_ground.py`), and no long wire to it is cut (`long_rails.py`). Where no wire fits, the symbol stays |
| "both are extremely awkward placement (for both) - C59,C61,C71 could be a separate decap structure" (dev148) | Capacitors that no wire joins to anything stand close together as one group: one symbol for each supply, one ground, no wire to the other circuits (`paint.py`, `own_ground.py`). Each block of the spec has its own group |

Our reading, not the owner's words:

- A bar that lay low for the sake of a group further off comes up to its own parts once the wire between the two is cut
  (`long_rails.py`). It was the other awkward thing on dev148: the ground of C24 hung ten steps below it.
  It stays 0.6 mm off the numbers of the pins, and off the next level wire of its own net.
- The symbol that a cut leaves on a piece goes first to a place with room: not at the cross of an open pin, not inside a
  bracket of its own wire, no name against another wire. The nearest place is taken where the sheet gets worse with that one.
- Power comes in on the left (O14): a connector with only supply parts behind it, a regulator for instance, stands left of the
  main circuit (`layout.py`). With C7 at U3 the amplifier was the largest group on dev_17_timer_amp, and the 5 V input went
  behind its output.
- Beside an amplifier with a capacitor at its supply pin no other part hangs more than 12 steps from the raised symbol
  (`rails.py`); it has a symbol of its own.
- On dev132 the owner asked whether C23 belongs to U2C. Nothing in the circuit says so. The layout gives each chip on a supply
  one of its small capacitors, in order (`serves.py`), and so C23 went to U2. `decouples` in the spec settles it.
- None of the four is a check that a sheet can fail: a miss would hand the sheet to the older layout, and the owner calls one of
  them acceptable.

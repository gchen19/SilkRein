# Draft rows O16 to O21: small parts and the part they serve (#673)

Source: the owner's comments in the blind ballot of #645, given on 2026-12-23 before the owner knew which tool drew which sheet. O20 rests only on
a remark about the eighth pair, made afterwards. The owner allowed the comments to be quoted. `owner_rules_support.py` holds the checks.

| Draft | The owner's words |
|---|---|
| O16 | "U4, the antiesd diode is not directly connected to the USB-C connector, which is needed to express that it is to protect the input." Of another pair: "both still have the same problem of the antiESD motif" |
| O17 | "A has a crystal motif that should be connected to the microcontroller (proximity dictates importances of connections on a circuit board)." "A has the problem of having a weird crystal motif [...] B has the crystall oscillator not connected". Asked for a longest wire: it is not a matter of wire length but of the style of the motif. The usual form in the row below was put to the owner with a picture of the "weird" one, and confirmed |
| O18 | "for B, GND net label is used instead of GND flag. and power is expressed with netlabels instead of power flags." |
| O19 | "should connect the analog LPF filters to the header to express intent better" |
| O20 | "there's wonkiness on the button filter and analog filter placement." |
| O21 | "typically duplicate circuits are expressed on a hierarchy level first and then duplicated in different sheets." |

| Draft | What the owner asked for | Check (our reading) | Key |
|---|---|---|---|
| O16 | A protection part is seen at the connector it protects | a wire joins the clamp to a connector pin on each signal line they share. The chip side may go by name. A single two-pin clamp may sit at the chip pin instead (ours) | `protection` |
| O17 | A crystal is wired to its chip and drawn in the usual form | a wire joins each crystal pin to the chip, straight or through one part in series. The usual form: a matching capacitor on each side of the crystal, across its line and at the same height (within 2.54 mm, ours), and the wires of the chip arriving opposite the grounds. Not judged without one load capacitor on each side. The length of the longer side is reported in mm for information; it is no measure of this rule | `crystal` |
| O18 | Ground and supplies are symbols, not text | no text label carries a ground, or a supply KiCad has a symbol for, unless its wired piece has the symbol too. Left out on purpose: a net made by a chip's plain output | `symbols` |
| O19 | An input filter is seen at its connector | a wire joins the resistor of an RC filter to its connector, and (ours) another joins it to its capacitor. The chip side may go by name | `filter` |
| O20 | No odd placement at the button filter and the analog filters | **our reading of what was seen there, not the owner's words:** two parts side by side whose opposite ends are joined, so the wire doubles back; and a sideways step of 0.3 to 2 mm in a wire that goes on in the same direction | `wires` |
| O21 | Repeated channels are drawn once, as a sub-sheet used several times | no check | |

A sheet that lacks a part or a pin of the spec, or has child sheets, is "not checked" unless a fault was found. It is never a pass.

## What the checks do not see

- `protection`: a clamp on a supply line is listed (`on_a_supply`), not judged. Parts are recognised by
  value and symbol name from a fixed list, a diode by its purpose text too.
- `crystal`: which way a wire of the chip goes is read where it leaves the figure. A wire that leaves sideways and then runs round the capacitors passes.
- `symbols`: that a symbol is really connected is for ERC. the exemption goes by pin type, so it also spares the +3V0 of a converter whose output pin is a plain output (all four sheets of
  that circuit). `0V` is not known as a ground.
- `filter`: one resistor and one capacitor. A filter with a ferrite or of two stages is not judged at all.
- `wires`: from pin to pin at resistors, capacitors, inductors and ferrites. A kink in a wire that ends at a name, a step of 2.54 mm, a step right at a
  pin, and a wire that goes round and comes back to the same level pass. Fans to chip pins closer than parts can
  stand (3.81 mm, ours) and branches set off from each other are no kink. A single part that slipped inside such a fan is not told either.
- A regulator's switch node: O5 judges the feedback only. On two of the eight sheets of #645 with a switching regulator the chip and the inductor are joined there
  by name (the agent-written `daq_node` and `solar_charger` of Sonnet). Both fail O5, for their feedback.

## Sheets that fail

| Check | Placed by the agent, drawn by the tool (12) | File written by the agent (12) | Hand-drawn references (18) | Golden sheets (102) |
|---|---|---|---|---|
| `protection` | 4 of 6 | 5 of 6 | none apply | 1 of 1 |
| `crystal` | 4 of 6 | 4 of 6 | 0 of 2 | 1 of 4 |
| `symbols` | 1 of 12 | 3 of 12 | 1 of 18 | 4 of 101 |
| `filter` | 3 of 6 | 4 of 6 | none apply | none apply |
| `wires` | 5 of 12 | 0 of 12 | 0 of 18 | 1 of 99 |

All four agent-written crystal failures are crystals joined by name. All four of the other column are wired and fail for their form, the "weird" one among them. The
golden sheet is `crystal_load_caps`: its capacitors stand 7.6 mm out of line. The rule layout at c220f542 draws the same six crystal circuits (four golden, two
hand-drawn) without a finding.

"Of" counts the sheets a rule applies to. The first two columns are the sheets of #645, published there. So few reference sheets have a protection part, a
crystal or an input filter that the false alarms of those three checks are hardly measured. The learning circuits of #366 are still to be run.

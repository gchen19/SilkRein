# The checks of O16 to O20: small parts and the part they serve (#673)

The rows O16 to O21, with the owner's words, are in [`OWNER_RULES.md`](OWNER_RULES.md). `owner_rules_support.py` holds the checks.

## What the checks do not see

- `protection`: a clamp on a supply line is listed (`on_a_supply`), not judged. Parts are recognised by
  value and symbol name from a fixed list, a diode by its purpose text too. A drawn bus from the
  connector to the part counts as wires, two buses that share only a name do not. A line with a supply symbol of its
  name at both ends is a supply (the 5 V that an HDMI protection chip makes for its connector).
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

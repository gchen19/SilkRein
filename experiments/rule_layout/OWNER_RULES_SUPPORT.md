# Draft rows O16 to O21: small parts and the part they serve (#673)

Source: the owner's comments in the blind ballot of #645, given on 2026-12-23 before the owner knew which tool drew which sheet, and one
remark about the eighth pair afterwards. The comments are summarised here, not quoted. `owner_rules_support.py` holds the checks.

| Draft | What the owner asked for | Check (our reading) | Key |
|---|---|---|---|
| O16 | A protection part is seen at the connector it protects | a wire joins the clamp to a connector pin on each line they share. The chip side may go by name. A single diode may sit at the chip pin instead (ours) | `protection` |
| O17 | A crystal is near its chip and wired to it | a wire joins each crystal pin to the chip, straight or through the series resistor. The wire length is reported in mm and never a fault: no limit was named | `crystal` |
| O18 | Ground and supplies are symbols, not text | no text label carries a ground, or a supply KiCad has a symbol for, unless its wired piece has the symbol too. Left out on purpose: a net made by a chip's plain output | `symbols` |
| O19 | An input filter is seen at its connector | a wire joins the resistor of an RC filter to its connector. The other side may go by name | `filter` |
| O20 | No odd placement at the button filter and the analog filters | **our reading of what was seen there:** two parts side by side whose opposite ends are joined, so the wire doubles back; and a sideways step of 0.3 to 2 mm in a wire that goes on in the same direction | `wires` |
| O21 | Repeated channels are drawn once, as a sub-sheet used several times | no check | |

The switching loop of a regulator, also named, is O5 as far as its feedback goes; the switch node itself has no check.

## Sheets that fail

| Check | Placed by the agent, drawn by the tool (12) | File written by the agent (12) | Hand-drawn references (18) |
|---|---|---|---|
| `protection` | 4 of 6 | 5 of 6 | none apply |
| `crystal` | 0 of 6 | 4 of 6 | 0 of 2 |
| `symbols` | 1 of 12 | 3 of 12 | 1 of 18 |
| `filter` | 3 of 6 | 3 of 6 | none apply |
| `wires` | 5 of 12 | 1 of 12 | 0 of 18 |

"Of" counts the sheets a rule applies to. The first two columns are the sheets of #645, published there. The one hand-drawn sheet names VBUS in
text once. No hand-drawn sheet has a protection part or an input filter, so the false alarms of those two checks are not measured.
The sheets of the rule layout are not measured here; the learning circuits of #366 are for that.

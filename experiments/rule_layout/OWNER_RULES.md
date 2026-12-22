# Drafting rules set by the repository owner (2026-12-22)

Answers from the "Schematic drafting choices" page. Where a literature rule, an audit or a judge disagrees with one of
these, this file wins. **Quoted text is the owner's; the "Test" column is our reading of it.**

| # | Rule | Owner's words | Test on a drawing |
|---|---|---|---|
| O1 | A chip is a box, never a connector strip | "The strip should not be used to express a chip, because the strip is suggestive of a header pin connection." | no part with a U reference uses a `Connector_*` symbol |
| O2 | Supply and ground rails are drawn as wires on a small sheet | picked "Drawn rails" | parts sharing a rail inside one block hang from one straight wire |
| O3 | Feedback does not cross: put it on the side of the − input, or flip the op-amp and put it above | "What should not happen is the feedback wire crossing over." | no crossing on a feedback net around an op-amp |
| O4 | A decoupling capacitor shows which part it serves: wired beside the pin, or grouped **with a written note naming the part** | "either by wire, or using clear annotation" | each bypass capacitor is wired to its pin, or lies in a group whose note names the part |
| O5 | A feedback tap is always wired, as long as needed. Change the arrangement rather than use a label. It may cross wires (no dot), never a component | "a reviewer would glance at B and say 'that's your power defect there, it has no feedback'" | feedback net is one wired piece, no label joins it, no wire passes over a body |
| O6 | Pull-ups and pull-downs are wired, not joined by label | "try your best to ensure pullup/pulldown resistors are connected by wire, not with net labels" | the resistor's signal pin shares a wired piece with the pin it pulls |
| O7 | Several GPIOs leaving together are drawn as a bus | "multiple GPIO's going out should be expressed as a bus" | three or more like signals to one destination use a bus (three is our number) |
| O8 | The sheet states board intent: notes for rules, shapes round parts of the board that are to be kept apart | "use comments and annotations as needed to express rules, and shapes to express isolation of different parts of the board" | placement-critical parts carry a note; each declared region has an outline and a title |

O3 and O5 fit together: around an op-amp there is always a side with no crossing, so none is accepted. A long regulator
feedback wire may cross other wires if it must.

Notes (O4, O8) must come from the spec (`decouples`, `purpose`, regions) or from a rule that names its source. The
layout never invents a design rule.

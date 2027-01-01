# Printing references where they can be read (#1153)

A library footprint brings its reference at a fixed place. On a filled board that is often a neighbour's pad
or outline. `board.silk_references` says what a build does about it: `"auto"` (the default), `"arrange"`,
`"none"`, or `"library"` for nothing.
It works on the finished board and never moves a part.

```
PYTHONPATH=<checkout>/kicad_mcp python measure.py OUT             # the 19 boards, KiCad counts what is left
PYTHONPATH=<checkout>/kicad_mcp python measure.py --shrunk        # how many fit on fuller and fuller boards
<KiCad's python> random_boards.py R <KiCad's footprint folder>    # 24 boards of random footprints
PYTHONPATH=<checkout>/kicad_mcp python measure.py OUT --boards R
```

| | |
|---|---|
| `boards/` | the 19 boards of `../placement_tune_1192` (PR #1201), placed, not routed, references as the library has them |
| `shrunk/` | eight of the circuits placed on smaller and smaller boards (31 were possible) |
| `votes.json` | the blind readers' votes, with every label they named |

## Result

KiCad's silkscreen rows, `silk_overlap` / `silk_over_copper` / `silk_edge_clearance`. A built project switches the
second one off (#1154); here it is on.

| 19 boards, 595 references | rows | not printed |
|---|---|---|
| as the library has them | 321 / 355 / 25 | 0 |
| `silk_ladder`, the pass there was | 4 / 164 / 25 | 14 |
| `"arrange"` | 4 / 1 / 0 | 28, by name |

None of the five rows left has a reference in it: they are outlines of parts, over each other or over a pad.

Other boards, `"arrange"`, rows with a reference in them:

| | before | after | not printed |
|---|---|---|---|
| 24 random boards, 811 references, any angle, both sides | 191 | 0 | 0 |
| `solar_charger`, 115 parts, 0.8 mm smallest text | 21 | 0 | 6 |
| 20 third-party boards that come with KiCadRoutingTools, 591 references | 34 | 0 | 56 |

**Readers.** Two (one Opus, one Sonnet) saw eight boards before and after as unnamed pictures, sides swapped
between them, with two pairs of equal pictures among them. "After" won 16 votes of 16, and the equal pairs were
called equal. They named 151 labels before and none after that cannot be read, and 81 before and 7 after that seem
to belong to another part. The pictures were made before the last fixes to the pass. Those moved the references of
the eight boards by at most 0.07 mm, but for one (`L2` of `h1_dualbuck`, 0.5 mm).

## When a board is too full

The share of the references that find a place, by how much of the board the parts and their pads cover:

| covered | boards | 1.0 mm text | 0.8 mm text |
|---|---|---|---|
| under 25 % | 9 | 98 % | 98 % |
| 25–40 % | 19 | 95 % | 98 % |
| 40–55 % | 12 | 88 % | 91 % |
| 55–70 % | 6 | 44 % | 60 % |
| over 70 % | 4 | 24 % | 41 % |

Between 55 and 70 % it turns from "nearly all" to "less than half". `"auto"` prints none where fewer than half fit,
as many dense boards do, and `"arrange"` prints those that fit.

## What this does not show

- The 19 boards were also the ones the pass was tuned on. The random boards and `solar_charger` were not.
- The boards are not routed. Text over a via is allowed.
- Only references are placed. Pin labels (#1155) stay where they are.
- Two readers of the same model family are not a panel. The rows are KiCad's count.

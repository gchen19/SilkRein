# Tuning component placement against boards an agent placed directly (#1192)

The question: a KiCad board placed by an agent that writes the files itself was preferred over SilkRein's in
every blind comparison of #1137. How much of that gap can the floorplan placer (`"placement": {}`) close?
Placement only. Silkscreen is left out of every picture and every ruler.

```
PYTHONPATH=<checkout>/kicad_mcp python measure.py OUT          # all boards, the placer of that checkout
PYTHONPATH=<checkout>/kicad_mcp python measure.py OUT b1 h5    # some of them
```

| folder | |
|---|---|
| `briefs/` | what was asked, one page per board |
| `specs/` | the circuit as SilkRein gets it; no positions but those the brief gives |
| `reference/` | the board made without SilkRein, by an agent with KiCad's command line |
| `rules/` | what a good placement of that board does, written from the brief and the circuit |
| `votes.json` | each vote of the last blind round, with its reason and the defects it names |

`b1`–`b8` are the boards of #1137. `h1`–`h6` were made to be held out and were then used for tuning too.
`t1`–`t6` were made last, and only the figures under "Boards it had not seen" are from before they were opened.

## Result

Nineteen boards, one seed, both placers with the same specs. `t6` is refused by both, see below.

| | before | after | direct board |
|---|---|---|---|
| written rules missed (of 364) | 115 | 39 | 21 |
| by how much, in all | 1493 mm | 168 mm | 55 mm |
| connections without ground | 6597 mm | 5497 mm | 6276 mm |
| crossings of those connections | 362 | 196 | 258 |
| boards that are legal | 17 | 19 | |
| time for a board built alone, five boards | 4–14 s | 12–62 s | |

KiCad's DRC finds no error on any board after, except `malformed_courtyard` on `t2`: that is KiCad's own
battery holder and is on all three boards.

**Blind votes.** Opus and Sonnet each saw every pair once, with the sides swapped between them. A board counts for
a side when both agree. All 26 votes on identical pairs were ties.

| | wins | ties | losses |
|---|---|---|---|
| after against before | 18 | 1 (`h4`) | 0 |
| after against the direct board | 0 | 2 (`t1`, `t3`) | 17 |

Against the direct boards 24 of 38 votes were "clear", 7 "slight" and 5 "overwhelming"; two, both "slight", were for the placer.
In #1137 the default placer lost by "overwhelming" on most boards. **The gap is smaller. It is not closed.**

The votes come from several rounds. After the first, rules were added or corrected, and the shapes of #1196 (courtyards,
pads and holes as drawn) took the place of a simpler version made here. Each time every board that came out differently
was built, measured and judged again; `round` in `votes.json` says when. The others are the same boards as before.
**Not judged again:** `b8` and `h3` changed once more after the last round, when the placer learned to keep parts off the
pins a relay or an isolator has for the other side. The figures above are of the new boards, the votes of the old ones.

**One seed is one draw.** The eight boards that #1196 changed, on four seeds each: 100 crossings on average with the
simpler shapes (89 to 105 by seed) and 110 with those of #1196 (100 to 116); rules missed 14.8 and 15.0, length 2920 and
2926 mm. So a difference of 10 % in crossings between two versions says little.

## Boards it had not seen

Tuning on a board flatters the board. The first run on `t1`–`t4`, before anybody had looked at them:

| | before | after | direct board |
|---|---|---|---|
| rules missed | 22 | 15 | 6 |
| by how much | 318 mm | 165 mm | |

So expect about a third fewer misses on a new board, not the two thirds of the table above.

## What the placer lacks

What the judges still hold against it, counted over both comparisons where the severity was major or worse:
long or crossed connections (32), hot loops and supply paths (18), noise and heat (11), connector edge or facing
(11), crowding (10), a part far from its pin (7), mounting holes (4, a matter of the spec).

- **The seed matters.** On `h5` the cost of the kept board varies by 30 % between seeds, and the cost does say which is
  better. Eight starts instead of four, or many short ones with the best continued, gave within 3 % of the same
  result for the same work.
- **Order along the board.** It shortens connections but has no notion of input on the left and output on the
  right, which is what the judges praise most in the direct boards.
- **A module's antenna.** `t6` puts an ESP32 module on a 65 x 40 mm board. The module's courtyard takes in the area
  its antenna wants clear, so it "does not fit". Whether that area may hang over the edge is #1178.

## What these figures do not show

- Nothing was routed. A short ratsnest with few crossings is a good start, not a routed board.
- The rules for `h` and `t` were written by the agents that made the direct boards, so they lean towards those
  boards. The rules for `b` were written by the agent that did the tuning.
- The judges are language models looking at pictures. They find the same board a tie, and agree with each other on
  35 of 38 pairs. Nobody who lays out boards for a living has looked.
- The direct boards are one try each.

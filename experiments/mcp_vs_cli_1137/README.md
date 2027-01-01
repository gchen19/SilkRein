# SilkRein against an agent that writes KiCad files itself (#1137)

Eight briefs, each built twice: once by an agent that used the SilkRein MCP server (built from `main` at 5d52647f, not
the 0.0.3 release), once by an agent of the same model that wrote the KiCad files itself and had only `kicad-cli` and
KiCad's Python. Opus built b1, b3, b5 and b7; Sonnet built b2, b4, b6 and b8. No board was routed. Date: 2026-12-29.

## Result

**The hand-written drawing was preferred in 39 of 40 blind pairs.** The other pair, the finished schematic of b6, went to
SilkRein in the first vote. It was judged again because the pictures were not alike (note 2), and is counted as a tie.
("Hand-written" means written by the agent without SilkRein, not drawn by a person.)

| SilkRein's drawing | compared on | hand-written wins | tie | SilkRein wins |
|---|---|---|---|---|
| board, default placer | same circuit | 8 | 0 | 0 |
| board, floorplan placer (`"placement": {}`) | same circuit | 8 | 0 | 0 |
| board, as the MCP agent finished it | same brief | 8 | 0 | 0 |
| schematic, default `build_project` | same circuit | 8 (1) | 0 | 0 |
| schematic, as the MCP agent finished it | same brief | 7 | 1 (2) | 0 (first vote: 1) |

1. For b3 the default build was refused: it cut one of its own nets. The judges saw the refused sheet.
2. b6. The hand-written project set no wire width, so its wires were drawn as hairlines, and both judges first preferred
   SilkRein's sheet. Judged again with normal wires on both sides, three of four votes went to the hand-written sheet
   and one to SilkRein's. Opus changed its mind with the order, so the pair counts as a tie. No other pair was judged
   again. `python tally.py data/ballots.json` counts the first votes (7, 0, 1 for that row); the second votes are in
   `data/ballots_fair6.json`, and no script joins the two.

The automatic boards lost by "overwhelming" in 31 of 32 votes, the boards the MCP agents finished in none of 16 ("clear"
13, "slight" 3): the agents repaired much of it by posing parts themselves.

Every finished project in both arms has 0 ERC errors and 0 DRC errors, so those numbers do not see the difference.

| placement, 8 boards, same circuits | hand-written | default placer | floorplan placer |
|---|---|---|---|
| wire length against hand-written, median (worst) | 1 | 2.05 (2.98) | 1.08 (1.65) |
| small parts over 10 mm from what they serve | 11 | 63 | 13 |
| boards with a decoupler over 3 mm from its pin | 1 | 7 | 2 |
| silkscreen warnings, all of KiCad's silkscreen checks on (3) | 2 | 162 | 233 |

3. SilkRein's projects switch off the check for text on pads (#1154). Under each project's own settings the counts are 2,
   76 and 115. The boards the MCP agents finished have 98 with all checks on, 50 under their own settings.

Short wires are not the whole of it: the floorplan nearly matches the length and lost all eight pairs. On b2 its wires
are 35 % shorter, and it puts the sensors next to the regulator the brief wants them away from.

Time from start to finish, median: 17.7 min with SilkRein, 10.5 min without. SilkRein was slower on all eight.
Measured from the first to the last entry of each agent's own log, which is not kept here. `minutes_estimate` in
`data/builders_*.json` is what the agents guessed: 15.5 and 8 min.

### The boards again, without any silkscreen

Silkscreen was never something the placers optimised, and some boards ship without it, so the 24 board pairs were judged
a second time on placement alone: no silkscreen on either side, each part's reference drawn by the same script in the
middle of the part (`compose_nosilk.py`; votes in `data/ballots_nosilk.json`). The hand-written placement won all 24.

| SilkRein's board | overwhelming | clear | slight | (votes, 16 per row) |
|---|---|---|---|---|
| default placer | 16 | 0 | 0 | |
| floorplan placer | 10 | 6 | 0 | |
| as the MCP agent finished it | 0 | 4 | 12 | |

All 8 votes on the 4 control pairs were ties. So the silkscreen is not why the boards lost: placement comes first (#1192),
and silkscreen is an optimisation of its own after that.

## What this cannot show

- One build per cell, one agent each. Eight briefs are examples, not a sample.
- The hand-written boards are one agent's work each, not an optimum.
- The judges are models, not engineers. Each saw 5 or 6 pairs in one context, which is noisier than the protocol of the
  `judge-schematic` skill. All 8 votes on 4 pairs of identical pictures were ties. A pair counts only if both judges agree.
- The judges were not told the arms, but the hand-written drawings share a style (titles, notes, labelled terminals), so
  they may have been recognisable. Readable references and labels are named in many of the reasons.
- Replays use the circuit of the hand-written arm, with only what the brief states about the board: size, holes, edges.
  A spec with roles and subsystems gives the default placer more to work with. It still came out 1.4 to 2.5 times as long
  on the five circuits where that was tried.
- Times were taken on a shared, busy machine.

## Backtest: is a finding still there?

No model runs. From this folder, with the environment of `CONTRIBUTING.md`. Off macOS also set `KICAD_BUNDLED_PYTHON` (or
`KICAD_PY`) to the Python that has KiCad's `pcbnew`, on Linux usually `/usr/bin/python3`; without it the checks that need it say
`NOT RUN` and why, and the exit code is 2:

    python backtest.py                                every finding on this checkout; exit 0 when all are fixed
    python backtest.py edge-terminal-faces-inward     one finding
    python backtest.py --control                      the same judgements on inputs without the fault: all must say "fixed"

Each `findings/<name>/check.py` judges what a user sees, says `STILL THERE` on 5d52647f and on 79e233e6, and has a control that says
`fixed`. `findings/INDEX.md` lists the issue of each, and whether a trial repair turned the check green.

The boards as a whole, about a minute:

    python replay.py OUT specs/*.json --board-only --jobs 4      add --floorplan for the other placer
    python compare.py OUT data/baseline/cascade                  against the hand-written boards, and what got worse

The schematics: `python replay.py OUT specs/*.json --jobs 2`, up to 8 minutes for a sheet, then look at them. ERC does not
tell these sheets apart; use the `judge-schematic` skill.

## What is here

| | |
|---|---|
| `briefs/`, `brief_edges.json` | the eight tasks as the agents got them |
| `specs/`, `netlists/` | the hand-written arm's circuits as SilkRein specs, each checked to give the same netlist |
| `data/projects/<brief>/{cli,mcp}/` | the finished KiCad files of both arms, and the first and last spec of the MCP arm |
| `data/pictures/` | the drawings that were judged, reduced |
| `data/measurements.json`, `data/baseline/` | ERC, DRC, parity and geometry of every project |
| `data/ballots.json`, `data/ballots_fair6.json`, `data/ballots_nosilk.json` | every vote with its reason and the defects named |
| `data/builders_*.json` | the agents' own reports: what got in the way, known defects |
| `measure.py`, `geom.py` | measure any KiCad project the same way |
| `make_specs.py`, `replay.py`, `compare.py`, `compose_blind.py`, `compose_nosilk.py`, `tally.py` | the steps, to run it again |

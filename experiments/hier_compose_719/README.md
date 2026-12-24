# #719 — hierarchical sheets made of blocks: a prototype and its numbers

Can an agent divide a large design into small blocks, and can the rule layout (#366) then draw the
whole multi-sheet project? Four DEV projects of `hier_corpus_157`, KiCad 10.0.9, 2026-12-24. The plan
that rests on this: [`design/hierarchical_schematic_tool_plan_719.md`](../../design/hierarchical_schematic_tool_plan_719.md).

**This is a prototype, not product code.** `compose.py` patches the rule layout from outside. It runs only
in a checkout of the #366 branch (`a3916fff` here; since then opened as PR #771).

## Results

In every run with blocks each part was drawn, every pin the spec wires was joined as the spec says (KiCad's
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

## Run it

From `kicad_mcp/` in a checkout of the #366 branch, with KiCad 10.0.9 (`SPEC` is a DEV project's
`spec.json`, `PLAN` a file of `plans/`):

```bash
.venv/bin/python ../experiments/hier_compose_719/compose.py SPEC OUT_DIR --plan PLAN --jobs 4 --seconds 60 --evals 2000 --variant D > RUN.json
```

| File | What |
|---|---|
| `compose.py` | the prototype: ports, one classification, flags, equal blocks once, packing, root, checks |
| `no_agent_plan.py` | the baseline that divides without a model |
| `plans/` | `<project>.<large, small or rule>.json` |
| `summary.py`, `results.json` | the numbers above, from the runs |
| `joined_pins.py` | joined pins and parts against crossings, for each block |

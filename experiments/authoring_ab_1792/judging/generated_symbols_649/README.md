# Generated symbols before and after #623: the blind pairs (#649)

**Question.** Does a sheet read better or worse with the symbols `build_symbol_from_extraction` draws since
#623? The PR changed no emit golden, so the per-PR recipe of the `judge-schematic` skill had nothing to
compare. These pairs are made for the purpose.

**Status: prepared, not judged.** `report.txt`, the ballots and `key.json` are added here by the run that buys them.

| | |
|---|---|
| base | `829c4329`, `main` before #623 |
| head | `bca17305`, the merge of #623 |
| circuits | the 14 hand-checked `phase_11` application circuits, and 4 small ones around saved `phase_10b` extractions (LM358, NE555, SN74LVC245, LM7805) |
| what differs | the primary part's generated symbol. Same pin table, same netlist, same default build, no time limit |
| pairs | 17, one per circuit whose two sheets differ, plus 4 identical controls, seed 649. `build_log.json` has each build's time, ERC and netlist result |

## Run it

```bash
./prepare.sh <base_tree> <head_tree> <work_dir>        # builds, renders, composes; no API call
DRY=1 ./judge.sh <work_dir>/pairs <key_file>           # the estimate; no API call
./judge.sh <work_dir>/pairs <key_file>                 # paid, about $0.025 a pair, capped at $3 per order and batch; this set is one batch
```

## Reading it (fixed before any ballot was bought)

The skill's per-PR rule, unchanged:

- a control that draws a preference fails the batch;
- `base wins > head wins + 2` is a regression: read the losing pairs' reasons and file an issue;
- otherwise #623 stands. A tally inside ±3 is "no difference resolved", not a win.

The tally covers the part of the change a reader sees. Pin types and missing pads are checked by tests and ERC.

## What these sheets cannot show

- **The extractor.** Both sides get the same pins and function words, in the vocabulary from before #623
  (`FUNCTIONS` in `build_sheets.py`, assigned by hand: `phase_11` records names and numbers only). The finer
  words #623 asks the model for could change the layout again.
- **A missing exposed pad.** Both sides are given it as a ground pin; before #623 the symbol could lack it.
- **Large or banked parts.** The largest here has 33 pins, and most are power converters.

Two inputs were adjusted, the same way for both sides:

- TPS61088 grounds its two NC pins. Both sides refuse a net on a `no_connect` pin, so those pins are left open.
- The saved LM7805 extraction read the TO-263 drawing. The circuit is the TO-220, so its tab land is dropped.

## Found on the way

- **LMR33630, head: 2 ERC errors** (`pin_not_connected`, `power_pin_not_driven`). The sheet writer leaves GND's
  PWR_FLAG 1.27 mm off its wire. The generated symbol is sound and the netlist matches the spec; this is #60.
  That issue says no shipped pick is affected. This one ships, with default settings, and `main` at `7f207dbd`
  still draws it. The pair stays in, since it is what a user would get.
- **SN74LVC245: identical on both sides**, so it is not a pair.

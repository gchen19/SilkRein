# May the rule layout draw sheets of more than 15 parts? (#1006)

Written before any circuit of the locked set was drawn, looked at or scored. A later change goes under
"Amendments", with its reason and with what was known by then.

## Question

With `sheet_layout="auto"` a sheet of 16 parts or more goes to the search engine (`sch_gd`). Is a sheet
that the rule layout draws at that size at least as good to read, and as correct?

Two decisions, each on its own: raise `MAX_PARTS` to **25**, and then to **40**. The second is only taken
when the first passes.

## Circuits

| set | from | 16-25 parts | 26-40 parts | use |
|---|---|---|---|---|
| open | `../hybrid_backtest_719/scaleup_manifest.json` | 20 | 20 | work: look, tune, repair |
| locked | `manifest.json`, made by `circuits.py` | 40 | 40 | one registered run |

Two circuits of the open set (`big003`, `big030`) no longer read exactly: the importer now refuses a chip
that has one pin number on two nets. 38 are left. No project owner is in two sets, nor in the #366 corpus.

## The two arms

Both through `build_project`, by `draw.py`, on an idle machine, at one commit named in the result:

- `rule`: `sheet_layout="rule"`. A circuit it declines counts as **no change** (a tie), for the user then
  gets the search engine's sheet. The number of declines is reported.
- `search`: `sheet_layout="search"`, what `auto` does today. It gets 600 s and ships its best sheet.
  One that delivers no sheet at all is reported and is left out of the judging.

## Measures

1. **Correct** (must hold on every rule sheet, else the band fails): KiCad's netlist equals the spec, and
   no kind of ERC error occurs more often than on the search engine's sheet of the same circuit.
2. **Easier to read** (decides): blind pairs by the `judge-schematic` protocol, Opus on each pair and on its
   mirror; two different answers are a tie. At least 4 pixel-identical controls in each batch; a preference on
   a control voids the batch.
3. **Good enough by itself** (reported, does not decide): the owner looks at 10 rule sheets of each band,
   drawn by lot, and says accept, small edits or redraw.
4. Reported only: crossings, seconds, LETHAL and HARD of `score_schematic`, declines.

## Pass mark, for each band

- measure 1 holds, and
- of the decided pairs the rule layout wins at least two thirds, with a one-sided sign test p < 0.05.

A band that fails keeps today's limit, and the locked circuits of that band become open ones. There is no
second run on them.

## Order of work

1. Both arms on the open set. Repair what it shows, by general rules only.
2. A pilot judging on the open set, to try the tools and see how far off the mark is.
3. Freeze: the commit goes under "Amendments".
4. `circuits.py fetch`, both arms, one judging. Every result is reported, whatever it is.

## Amendments

**2026-12-28, after both arms ran on the open set; no locked circuit had been drawn or looked at.**

- `draw.py` builds a circuit whose spec wires a pin that has no pad on its footprint again with
  `strict_net_merge=False` (`pins_without_pad` in the row): only the board minds it. A sheet of such a
  build whose netlist is not the spec's counts as no sheet, for the product would have refused it.
- A circuit without a rule sheet, for whatever reason, is a tie. One without a search sheet is left out.
- The pairs are composed with `compose_pairs.py --panel-width 4000` and judged with `judge_api.py
  --tiles`: reduced to the usual 1500 px a side, the texts of a sheet of this size cannot be read.
- What the open set showed was repaired by general rules: groups of parts stand in rows where that needs
  a smaller page, pins of one net on one side carry one string of parts, a symbol at a short pin is
  led out, load capacitors clear a crystal with case pins, and stacked pads that are wired to nothing
  else are an ERC error of the circuit and not of its drawing.
- The open set after that: the rule layout draws 36 of 38, all with the spec's netlist, in 36 s
  (median); the search engine 33, in 434 s. No kind of ERC error occurs more often on a rule sheet than
  on the search engine's sheet of the same circuit.

**2026-12-29, after the pilot judging; no locked circuit had been drawn or looked at.**

- The pilot, 31 pairs of the open set and 4 identical controls, by `claude-opus-5-5`: rule 30, search 1,
  ties 0. 16-25 parts: 17 to 1; 26-40 parts: 13 to 0. All 4 controls were ties, and every pair got the same
  answer on its mirror.
- The one loss is `big029`, a switch matrix: long crossing wires, dense junctions, labels on wires. It is
  left as it is. A matrix needs a drawing rule of its own, not a repair fitted to one sheet.
- The judge of the registered run is `claude-opus-5-6`, at the owner's wish: the newer model at the same
  price. Measure 2 is otherwise as written, effort `high` included.
- First the new judge sees the pilot pairs again, as its calibration. That result is reported and decides
  only who judges: if it prefers a side of an identical control, or gives the opposite answer to
  `claude-opus-5-5` on more than 3 of the 31 pairs, the registered run is judged by `claude-opus-5-5`.
  This is settled before the locked pairs are sent to either.
- Freeze: the commit that adds this paragraph. Both arms of the locked set are drawn at it.

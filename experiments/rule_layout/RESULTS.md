# Rule-structured layout: results (2026-12-22)

Protocol, arms, amendments and file hashes: [`PREREGISTRATION.md`](PREREGISTRATION.md). The owner's rules:
[`OWNER_RULES.md`](OWNER_RULES.md). What to do about it: [`design/sch_rule_layout_review_2026-12-22.md`](../../design/sch_rule_layout_review_2026-12-22.md).
Raw verdicts: `results/`. Before-and-after examples, good and bad: `results/fresh_examples.png`.

## Answer

Drawing small sheets from general rules, with no circuit templates, beats today's committed sheets clearly in blind
judging. **Tidy reference and value text is a large part of that gain, and layout adds to it.** Sheets of 16 or more
parts are not good enough yet: three were tried, none would be signed.

## Blind pairs

A win needs both image orders to agree; a split is a tie. p is a two-sided sign test on wins against losses.

| Comparison | Pairs | Opus (primary): win / loss / tie | Fable (secondary) |
|---|---|---|---|
| A vs today, held-out | 20 | 19 / 1 / 0 | 19 / 1 / 0 |
| B vs today, held-out | 20 | 19 / 1 / 0; **18 / 2 after the ERC gate**, p = 0.0004 | 19 / 1 / 0 |
| today with only its text moved vs today | 20 | 19 / 0 / 1, p = 4e-6 | 20 / 0 / 0 |
| B vs today with its text moved | 20 | 17 / 3 / 0; 16 / 4 after the ERC gate, p = 0.012 | 17 / 2 / 1 |
| agent-placed vs B | 6 | 5 / 1 / 0 (direction only) | 4 / 1 / 1 |
| **B2 vs today, unused circuits** | 36 | **32 / 3 / 1**, p = 4e-7 | 34 / 2 / 0 |

- All identical-pair controls came back as ties: 4 pairs in round one and 6 in round two, both judges, both orders.
- Every judge in round two opened all 44 of its images and nothing else (checked in the transcripts).
- One Opus verdict in round two (`qspi_flash_quad`, text-only vs today) carries the reason "placeholder". Its two orders
  disagree, so it counts as a tie.
- Some of the 36 are near-copies of each other or of circuits used earlier. Merging those and dropping four near-repeats
  leaves 27 families: Opus 24-3, Fable 25-2.
- Where today's sheet draws a chip as a connector strip, B2 wins 16-0. Where it does not, Opus says 16-3-1.

## Would an engineer sign it? (Opus, one sheet at a time, blind)

| Set | Sheets | would sign | minor edits | redraw |
|---|---|---|---|---|
| held-out: today | 20 | 0 | 6 | 14 |
| held-out: B | 20 | 13 | 6 | 1 |
| unused circuits: today | 36 | 0 | 10 | 26 |
| unused circuits: B2 | 36 | 22 | 10 | 4 |

B2 by size: under 10 parts 21 of 30 signed; 10 to 15 parts 1 of 3; 16 or more **0 of 3**.

## Gates and owner rules

All 56 B and B2 sheets are netlist-exact. One has an ERC error (B, `qspi_flash_quad`, bus end on a foreign wire); B2 has none.

Owner rules, pass / applies (`owner_rules.py`):

| | O1 box | O2 rails | O3 feedback | O4 decaps | O5 feedback wired | O6 pulls wired | O7 bus | O8 intent |
|---|---|---|---|---|---|---|---|---|
| held-out: today | 10/18 | 0/19 | 5/5 | 7/15 | 9/10 | 8/9 | 0/1 | 3/4 |
| held-out: B | 18/18 | 9/19 | 5/5 | 14/15 | 10/10 | 9/9 | 0/1 | 4/4 |
| unused: today | 14/30 | 3/32 | 3/3 | 11/22 | 4/9 | 4/11 | 0/1 | 0/3 |
| unused: B2 | 30/30 | 19/32 | 3/3 | 21/22 | 7/9 | 11/11 | 0/1 | 2/3 |

## Where B2 still fails

| Sheet | What goes wrong | Cause |
|---|---|---|
| `source_follower` (lost) | transistor upside down, `+5V` at the bottom | net `VOUT` taken for a supply because of its name |
| `vdda_bead_filter` (lost), `vdda_0r_filter` (tie) | filter cut off from the pin it feeds | net `VDDA` taken for a supply because of its name |
| `tl431_shunt_ref` (lost) | shunt reference lying on its side, label on the part name | no rule for a three-terminal shunt |
| `ltm4644` (redraw) | multi-unit part, ground symbols on top of each other | several units of one package; a fallback sheet shipped without a composition check |
| `tps59124` (redraw), `tps546c23`, `tps546c25` | 14, 5 and 2 crossings, long loops | wires everything; no split into blocks |

**Check of the name cause.** Renaming that one net, and nothing else, repaired two of the three: `source_follower` came
out in textbook form and the bead filter reached its pin by one wire. `tl431_shunt_ref` did not change. This was done
after the judging, on three sheets, by eye; it is not a judged result. It is the best argument for an explicit net class
in the JSON.

## Limits

- The judges are models of the same family as the layout's author. **No person has judged these sheets yet.** They ran
  as subagents, not through `judge_api.py`, so the numbers do not compare with earlier ballots.
- "Today" is the committed golden. On the four sheets compared, the real build output has the same or nearly the same
  placement plus a tag on every net, so the goldens flatter today's tool slightly.
- Pin roles (`enrich.py`) were partly tuned on all specs, including these. The layout code was not.
- 30 of the 36 unused circuits have fewer than 10 parts. Nothing here speaks for boards or multi-sheet designs.
- `alg_b.py` is a 150 kB prototype with no unit tests of its own. It is evidence, not product code.
- Text placement alone took 10 to 90 s a sheet; the layout took 0.2 to 42 s a sheet on this set.

## Judge prompt

"You are an electrical engineer comparing schematic drawings. [...] which of the two sheets would an engineer rather
review and work from? Judge only how the drawing reads: is the circuit recognisable, does signal and power flow make
sense, are wires easy to follow, are parts beside what they serve, does text stay clear of wires and parts. Diamond
shapes are KiCad power flags and are harmless. A frame, a title box or the sheet's size is not itself a merit. Both
sheets are electrically checked; do not grade the circuit. If they are the same or equally good, answer TIE."
The judges were not told the owner's rules.

## Run it

From the repo root, with the project's Python: `alg_b.py` (B2; see its `main`), `alg_a.py` (A), `ship.py OUT fixture...`
(today), `retext.py` (text-only), `owner_rules.py`, and `pytest experiments/rule_layout/test_owner_rules.py`. The first
commit of this folder holds B exactly as judged; the second holds B2.

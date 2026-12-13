# SR-2559 — the PCB panel stack on 4-layer boards: which layout reaches the judge legibly (2026-11-16)

The planted-defect set (SR-2542, `experiments/judge_planted_defects_2542/RESULTS.md`) found that on
the `pcb_stack_v1` stimulus the judges name an inner-layer defect on 17 of 18 ballots and an
outer-layer defect of the same 4-layer board on 7 of 36. This file is the measurement that picks
the replacement layout. **Sections 1–3 were committed before any ballot was bought** (the
pre-registration); section 4 onward is the result.

**Outcome.** Neither denser one-image layout met the pre-registered bar, the stimulus stays
`pcb_stack_v1`, and the full planted re-judge was not run. Full-resolution crops (`--tiles`) do
resolve the outer-layer defects — Opus names 10 of 12 against 4 of 12 — at 4.5 times the price
of a pair (sections 4–6).

## 1. The limit, and what each layout delivers

Anthropic's vision docs (`build-with-claude/vision` and `vision-coordinates`, read 2026-11-16):
every judge model here is on the high-resolution tier — **2576 px on the long edge and 4784 visual
tokens**, one token per 28 x 28 px patch (`ceil(w/28) x ceil(h/28)`), about 3.75 MP. An image over
either limit is resized server-side to the largest aspect-preserving size that fits both. Cost is
the token count, so it is the same whether the pixels arrive as one image or several: a request
may carry up to 600 images (each must stay under 3000 px once there are more than 20), and each
image has its own 4784-token ceiling. More images is more pixels at proportionally more money;
one image is an **area budget**.

`judge_api.py` reduced client-side to 2576 px / 3.75 MP, which is not quite that rule: a
2534 x 2004 pair went out at 2177 x 1722 = 78 x 62 = 4836 patches, so the server resized it again
(about 1 %) and the size recorded as sent was not the size judged. `judge_api.resized_size` is now
the docs' reference implementation; the sent sizes below are what the model reads.

`planted.py scale` on the three planted bases (400 dpi render = 15.75 px/mm; a side is first
capped at 1500 px wide by `compose.pair_image`, then the pair is reduced to the limit):

| board | kind | stack px | pair px | sent px | visual tokens | scale of the render | px/mm, full panels | px/mm, half-scale panels |
|---|---|---|---|---|---|---|---|---|
| afe4ch (2L, 76 x 35 mm) | any | 1237 x 1944 | 2534 x 2004 | 2160 x 1708 | 4758 | 0.85 | 13.4 | - |
| rp2040_min (2L, 70 x 38 mm) | any | 1115 x 2028 | 2290 x 2088 | 2016 x 1838 | 4752 | 0.88 | 13.9 | - |
| daq_node (4L, 90 x 70 mm) | `pcb_stack_v1` | 1454 x 6082 | 2968 x 6142 | 1245 x 2576 | 4140 | **0.42** | **6.6** | - |
| daq_node | `pcb_stack_v2a` | 1459 x 4299 | 2978 x 4359 | 1588 x 2324 | 4731 | **0.53** | **8.4** | 4.2 (In1, In2) |
| daq_node | `pcb_stack_v2b` | 1459 x 2516 | 2978 x 2576 | 2072 x 1792 | 4736 | **0.70** | **11.0** (FRONT VIEW only) | 5.5 (F.Cu, In1, In2, B.Cu) |
| daq_node | `pcb_stack_v1` + `--tiles` | as v1 | as v1 | overview + 6 crops of 1454 x 2048 | 27 228 | 1.00 in the crops | 15.75 | - |

The v1 stack of a 4-layer board is edge-limited (it uses 4140 of the 4784 tokens), but the edge is
not the real problem: ten 90 x 70 mm panels in 3.75 MP cannot exceed 7.7 px/mm however they are
packed. To go higher on one image some panels have to be smaller.

## 2. Candidates

All three use the same rendered panels (`planted.py restack` re-composes a stack from the PNGs of
one render), the same `judge_pcb.md` (sha256 `27472b91…`, unchanged — the layout is stated in each
half-scale panel's label and in the per-pair message that already names each side's panels), and
the same protocol. A board without inner layers is **pixel-identical** under every kind.

| kind | layout of a board with inner layers | why |
|---|---|---|
| `pcb_stack_v1` | FRONT VIEW / F.Cu / In1 / In2 / B.Cu, all full scale | the baseline (SR-2560); ballots committed |
| `pcb_stack_v2a` | FRONT VIEW / F.Cu / **In1 + In2 at half scale in one row** / B.Cu | SR-2559's own proposal. An inner layer is planes and a few tracks; its pixels go to the outer layers. |
| `pcb_stack_v2b` | FRONT VIEW / **F.Cu + In1** / **In2 + B.Cu**, every copper layer at half scale | The placement defects (decap, crystal, connector) are read in FRONT VIEW, which shows every copper layer under the parts; this gives it 11 px/mm and leaves the copper panels as an index of which layer a thing is on. |

Not candidates for the full re-judge, with the reason:

- **`--tiles`** (overview + full-resolution crops; SR-2559 to-do 1): 27 228 image tokens per ballot
  against 4140, about **$0.51 per 4-layer pair** at the round gate against $0.16. The planted set
  has 21 daq_node pairs (17 + 4 controls): $10.7 for that board alone, over the whole budget of
  the re-judge ($10 for 59 pairs). It is also six crops that cut panels where the band ends and
  never show LEFT and RIGHT of one panel in one image. If Part 1 money is left after the two
  candidates it is measured with Opus alone, as a ceiling for resolution, not as a choice.
- **Several images per ballot** (one image per layer, LEFT | RIGHT): the same arithmetic. Each
  extra full image is 4784 tokens, +$0.077 per pair at the round gate; reaching the 2-layer
  boards' 13–14 px/mm on a 4-layer pair takes four to five images ($0.35–0.45 per pair).

## 3. Pre-registration (written before buying)

**Subset.** `subset_stack.json`'s daq_node list, i.e. exactly the 13 pairs judged on v1 — 9 planted
+ 4 pixel-identical controls, `compose_pairs.py --seed 2542`, so pair ids and sides are the same
as the committed v1 run (`judging/stack_v1/daq_node/key.json` is byte-identical):

- 6 outer-layer defects (the 7/36 cell): `open_net` long and short, `decap_far` 10 mm and 20 mm,
  `xtal_far`, `extra_vias` 12;
- 3 inner-layer defects (17/18 on v1), as a guard: `gnd_pour_removed` (In1 plane),
  `gnd_cut_usb` (slot in In1), `signal_on_plane` (tracks on In1);
- 4 identical controls.

**Protocol.** The round gate, unchanged: Opus / Sonnet / Fable, each in both orders (STD + MIR),
effort high, one pass, `judge_api.py` through `planted.py judge`. 78 ballots per candidate.

**Metric.** Detected ballots = the ballot prefers the clean side and its reason names the planted
change (`planted.py report`: the keyword rule, then every reason read; corrections go in
`reason_overrides.json` as in SR-2542). v1: 7/36 outer, 17/18 inner.

**A candidate is eligible when** its 4 controls draw no panel preference, no panel verdict
prefers a defect, and the inner-layer guard holds at 15/18 or more.

**It improves outer-layer detection when** it is eligible and scores **11/36 or more** (v1 + 4;
the old three-panel stimulus scored 13/36 on these six variants at 9.7 px/mm).

**Choice.** The eligible, improving candidate with more detected outer-layer ballots. Within 2
ballots of each other: `pcb_stack_v2a` (it changes less, and keeps both outer copper panels above
the v1 scale). The winner becomes `DEFAULT_KIND` under the name it was judged under, is frozen,
and the full planted set (47 + 12 controls) is re-judged on it once. If neither candidate
improves: stop, report, no full re-judge.

**Also reported, not part of the choice:** per judge, on how many of the 9 planted pairs its two
orders give the same answer (the order consistency SR-2559 asks about), v1 against each candidate;
panel verdicts moved from v1.

**Budget.** Part 1 at most $5: two candidates at about $2.1 each (13 pairs x about $0.16). Every
`judge_api.py` run carries `--max-usd`. Full re-judge at most $10.

## 4. Result: neither one-image layout meets the bar; the stack stays `pcb_stack_v1`

Bought 2026-11-16, after commit c24730fa (sections 1–3). 78 ballots per candidate, none failed,
none truncated. Reasons read: 2 of 108 keyword codings corrected
(`judging/stack_v2{a,b}/reason_overrides.json`); neither correction changes which side of a
threshold a candidate falls.

| | `pcb_stack_v1` (committed) | `pcb_stack_v2a` inner at half | `pcb_stack_v2b` copper at half | bar |
|---|---|---|---|---|
| px/mm: FRONT VIEW / outer copper / inner | 6.6 / 6.6 / 6.6 | 8.4 / 8.4 / 4.2 | 11.0 / 5.5 / 5.5 | |
| **outer-layer defects named** (6 pairs, 36 ballots) | **7** | **12** | **10** | >= 11 |
| — Opus / Sonnet / Fable (12 each) | 4 / 1 / 2 | 7 / 3 / 2 | 5 / 1 / 4 | |
| **inner-layer defects named** (3 pairs, 18 ballots) | **17** | **14** | **15** | >= 15 |
| — Opus / Sonnet / Fable (6 each) | 5 / 6 / 6 | 5 / 3 / 6 | 6 / 3 / 6 | |
| all nine pairs (54 ballots) | 24 | 26 | 25 | |
| panel verdicts: clean / tie / defect | 3 / 6 / 0 | 3 / 6 / 0 | 4 / 5 / 0 | no defect |
| panel verdicts moved from v1 | | 0 of 9 | 1 of 9 (crystal: tie -> clean) | |
| controls: panel false preferences | 0 of 4 | 0 of 4 | 0 of 4 | 0 |
| controls: single ballots off TIE | 0 of 24 | 0 of 24 | 1 of 24 (Fable) | |
| order consistency, 9 planted pairs: Opus / Sonnet / Fable | 8 / 8 / 7 | 6 / 3 / 7 | 8 / 5 / 7 | |
| — the 6 outer-layer pairs | 5 / 5 / 4 | 3 / 3 / 4 | 5 / 5 / 4 | |
| — the 3 inner-layer pairs | 3 / 3 / 3 | 3 / 0 / 3 | 3 / 0 / 3 | |
| spend, 13 pairs | (2.02) | $1.86 | $2.25 | |
| **pre-registered verdict** | | outer improves, **guard fails by 1** | guard holds, **outer short by 1** | |

Detected ballots of 6 (panel verdict), per variant:

| variant | v1 | v2a | v2b |
|---|---|---|---|
| open_net long (76 mm) | 2 (tie) | 3 (tie) | 1 (tie) |
| open_net short (3.3 mm) | 0 (tie) | 0 (tie) | 0 (tie) |
| decap_far 10 mm | 0 (tie) | 1 (tie) | 1 (tie) |
| decap_far 20 mm | 0 (tie) | 1 (tie) | 0 (tie) |
| xtal_far 7 -> 15 mm | 2 (tie) | 4 (tie) | 5 (**clean**) |
| extra_vias 12 | 3 (tie) | 3 (tie) | 3 (tie) |
| gnd_pour_removed (In1) | 6 (clean) | 5 (clean) | 5 (clean) |
| gnd_cut_usb (slot in In1) | 6 (clean) | 5 (clean) | 5 (clean) |
| signal_on_plane (In1) | 5 (clean) | 4 (clean) | 5 (clean) |

Reading it:

- **A denser single image buys a little outer-layer detail and pays for it on the inner layers.**
  Both layouts raise the outer-layer count (7 -> 12 and 10 of 36) and both lower the inner-layer
  one (17 -> 14 and 15 of 18). Over the nine pairs the total moves 24 -> 26 / 25 of 54, one panel
  verdict changes in one layout, and the six outer-layer pairs are still 5–6 panel TIEs. One pass
  per cell: this is inside what a replicate can move.
- **The inner-layer loss is one judge and it is not a resolution loss.** Sonnet named the plane
  defect and preferred the clean board on 6 of 6 ballots under v1 and on 3 of 6 under each
  half-scale layout — one order of every pair. In 5 of those 6 lost ballots it *describes* the
  defect and calls it nothing: "a small white gap in the In1.Cu pour ... a minor void", "RIGHT
  shows it unfilled, which is probably a display difference". The side it shrugs on is the
  opposite one in the two layouts, so it is not its left-side bias. A plane drawn small is read
  as unimportant. Sonnet's order consistency on the inner-layer pairs went 3 -> 0 of 3 in both.
- **Where the pixels went shows.** v2b gives FRONT VIEW 11 px/mm and the crystal move becomes a
  panel verdict (2 -> 5 of 6); it gives the copper panels 5.5 px/mm and the long open, which is
  read on F.Cu, drops to 1 of 6. v2a keeps F.Cu and B.Cu at 8.4 px/mm and the open is 3 of 6.
  Neither sees a 3 mm open (0 of 12) and the decap moves stay at 0–1 of 6.
- **Order consistency (SR-2559's question).** It does not improve with either layout: Opus 8 -> 6
  and 8 of 9, Sonnet 8 -> 3 and 5, Fable 7 -> 7 and 7. The falls are a judge seeing the defect in
  one order and not in the other, i.e. a defect that moved from invisible to marginal.

By the rule in section 3 neither candidate is chosen. `DEFAULT_KIND` stays `pcb_stack_v1`, both
layouts stay registered (`SILKROUTE_PCB_STIMULUS_KIND`) so the measurement can be repeated, and
**the full planted re-judge was not run**: there is no new stimulus to run it on.

## 5. The ceiling: `--tiles`, Opus alone

With what was left of the $5: the six outer-layer pairs on the v1 stack with `--tiles` (overview +
six full-resolution crops per pair, 15.75 px/mm), Opus in both orders, 12 ballots, **no controls**
(four would not fit the budget) — a detection measurement, not a verdict run: a ballot counts
only if its reason names the planted change, which a spurious preference cannot do.

| variant | Opus, v1 | Opus, v2a | Opus, v2b | **Opus, v1 + tiles** |
|---|---|---|---|---|
| open_net long | 1 of 2 | 2 | 0 | **2** |
| open_net short | 0 | 0 | 0 | 0 |
| decap_far 10 mm | 0 | 1 | 1 | **2** (names C5) |
| decap_far 20 mm | 0 | 1 | 0 | **2** (names C5) |
| xtal_far | 2 | 2 | 2 | 2 |
| extra_vias 12 | 1 | 1 | 2 | **2** |
| total of 12 | 4 | 7 | 5 | **10** |
| both orders agree, of 6 | 5 | 3 | 5 | **6** |
| $ per pair, Opus both orders | 0.027 | 0.027 | 0.027 | 0.121 |

- **Resolution is the limit, and pixels are the only thing that buys it.** At full resolution
  Opus names five of the six outer-layer defects in both orders, including both decoupling moves
  that drew 0 of 12 ballots from the whole panel on v1, and identifies the part by reference.
  The 3 mm open stays invisible: there is no ratsnest in the render, and 3 mm of missing track
  among 40 nets is not something a reader finds without one. That one is a render question,
  not a scale question; the layout rulers find an open net without a judge (SR-2543).
- **What it costs.** 28 837 input tokens per ballot against 5 714. Opus in both orders: $0.121
  per 4-layer pair ($0.73 for these 12 ballots). At the round gate the same seven images are
  about $0.53 per pair (input alone $0.46), so the planted set's 21 daq_node pairs would be
  $11 and the whole 59-pair re-judge about $17 — not $10.
- **What it does not show.** Sonnet and Fable were not run on tiles; there is no control pair
  under tiles; six pairs, one board. SR-2082 found crops did not change agreement on 3-panel
  stacks at a milder reduction, and this does not contradict it: those pairs were not at
  6.6 px/mm.

## 6. Decision and rule (also in the judge-schematic skill)

1. The PCB stimulus stays `pcb_stack_v1`. Re-arranging one image does not fix the 4-layer
   downscale; do not re-open that without a new idea for where the pixels come from.
2. Tiles are **not** added to the round gate on this evidence (one judge, no controls). They are
   the measured way to resolve a 4-layer pair: when a PR's or a round's claim rests on a 4-layer
   pair the stack tied, re-judge that pair with `--tiles`, Opus in both orders, identical controls
   in the batch, and report it beside the stack verdict — never pooled with it.
3. A TIE on a board with inner layers is not evidence that the outer layers are the same. On
   this set the stack misses a decoupling cap moved 10–20 mm on every ballot.
4. Next measurement, if the owner wants tiles at the gate: the same 9 + 4 daq_node pairs with
   `--tiles` at the full panel, about $7 (13 pairs x $0.53), which gives the controls and the two
   missing judges; then the full planted set, about $17.
   **Done in SR-2803** (`RESULTS_TILES_CONTROLS_2803.md`): the pre-registered rule passes — 24 of 36
   outer-layer and 18 of 18 inner-layer ballots, 0 of 42 control ballots off TIE, no panel verdict
   for a defect, $0.52 per 4-layer pair. The full set under tiles prices at about $20 from
   nothing ($13 left to buy), not $17: a 2-layer pair is also reduced, so it gets crops too.

## 7. Spend

| run | ballots | $ |
|---|---|---|
| `pcb_stack_v2a`, 13 pairs, round gate | 78 | 1.8606 |
| `pcb_stack_v2b`, 13 pairs, round gate | 78 | 2.2461 |
| `pcb_stack_v1` + tiles, 6 pairs, Opus both orders | 12 | 0.7255 |
| **Part 1 total** | 168 | **4.83** (cap 5) |
| Part 2 (full planted re-judge) | 0 | 0.00 (not started) |

Every run carried `--max-usd` (5 per round-gate run against a printed worst case of $4.81; 1 per
tiles run against $0.90). Ballots, keys, reasons and `api_run.json`:
`experiments/judge_planted_defects_2542/judging/{stack_v2a,stack_v2b,stack_v1_tiles_opus}/`.

## 8. Reproduce

```bash
PY=kicad_mcp/.venv/bin/python; PL=experiments/judge_planted_defects_2542/planted.py
export PYTHONPATH=$PWD/kicad_mcp
OUT=kicad_mcp/renders/pcb/$(date +%F)/planted_2559
$PY $PL build --out $OUT && $PY $PL render --out $OUT          # v1 stacks, 50 boards
$PY $PL scale --out $OUT                                       # section 1's table
export SILKROUTE_PCB_STIMULUS_KIND=pcb_stack_v2a               # or pcb_stack_v2b
$PY $PL restack --out $OUT --boards daq_node                   # same panels, other layout
$PY $PL compose --out $OUT --boards daq_node --subset experiments/judge_planted_defects_2542/subset_stack.json
$PY $PL judge   --out $OUT --boards daq_node --max-usd 5 --key-file ~/.secrets/anthropic_key
$PY $PL report  --out $OUT --boards daq_node
# committed ballots, no API:
$PY $PL report --ballots experiments/judge_planted_defects_2542/judging/stack_v2a
```

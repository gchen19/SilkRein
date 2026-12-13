# SR-2803 — PCB judge `--tiles` with controls, three judges, both orders (2026-11-16)

SR-2559 / PR SR-2782 measured the v1 panel stack plus full-resolution crops (`--tiles`) with Opus
alone, on the six outer-layer daq_node planted pairs, with no control pair: 10 of 12 ballots named
the defect against 4 of 12 on the stack (`RESULTS_STACK_SCALE_2559.md`, section 5). This is the
measurement that section's item 4 asked for: the same 13 planted pairs the v1 stack was judged on
(SR-2542), under tiles, with identical controls and all three judges. It decides whether tiles are
sound enough to buy the full 47-pair planted set under them. It does not change the default
stimulus and does not add tiles to the round gate.

**Sections 1–4 were committed before any ballot was bought** (the pre-registration); section 5
onward is the result.

## 1. What is judged

Stimulus `pcb_stack_v1`, prompt `judge_pcb.md` (system sha256 `27472b91…`), `judge_api.py --tiles`
(overview reduced to the vision limit, then full-resolution crops of each side, then
`ASK_TILES`), effort `high`, `--max-tokens 8000`, one pass, one pair per request. Pairs are
composed by `planted.py compose --subset subset_stack.json` with `--seed 2542`; both boards'
`key.json` are byte-identical to the committed `judging/stack_v1/<board>/key.json`, so pair ids
and sides are those of the v1 run.

| board | pairs | as sent under tiles |
|---|---|---|
| daq_node (4L, 90 x 70 mm) | 9 planted + 4 identical controls | overview 1245 x 2576 (0.42 of the render, 6.6 px/mm) + 3 crops per side of 1483 x 2048 (15.75 px/mm): 7 images |
| rp2040_min (2L, 70 x 38 mm) | 4 planted + 4 identical controls | overview 2016 x 1838 (0.88, 13.9 px/mm) + 1 crop per side of 1144 x 2088 (15.75 px/mm): 3 images. Tiles do apply: `judge_api.py` sends crops whenever the overview had to be reduced. |

- daq_node planted, outer layer (6): `open_net` long and short, `decap_far` 10 mm and 20 mm,
  `xtal_far`, `extra_vias` 12. v1: 7 of 36 ballots name the defect.
- daq_node planted, inner layer (3): `gnd_pour_removed` (In1 plane), `gnd_cut_usb` (slot in In1),
  `signal_on_plane` (tracks on In1). v1: 17 of 18.
- daq_node controls (4): the four pixel-identical pairs of the v1 run and of SR-2782's Part 1
  (`b1_pair_01`, `05`, `06`, `10`).
- rp2040_min planted (4): `open_net` long and short, `decap_far` 10 mm, `gnd_pour_removed`.
  v1: 15 of 24.
- rp2040_min controls (4): `b1_pair_01`, `04`, `05`, `07`.

Judges: `claude-opus-5-5` (j1), `claude-sonnet-5-5` (j2), `claude-fable-5-1` (j3), each on the
image and on its mirror (the skill's STD and MIR panels). A judge whose two orders disagree is a
TIE; the panel is at least two judges agreeing, else TIE.

**Reused, not re-bought:** the 12 Opus ballots of `judging/stack_v1_tiles_opus/` (the six
outer-layer daq_node pairs, both orders). Same stimulus kind, prompt hash, ask, effort,
`max_tokens`, seed, key and crop boxes; the harness and prompt files have no commit since they
were bought (34e40dbc). The pair PNGs are not committed, so pixel identity of the re-rendered
pairs is by construction (same code, same boards, same KiCad), not by a stored hash. Their
committed reason coding is kept.

## 2. Budget and the order things are bought in

Hard cap **$7.00** of actual spend. Every `judge_api.py` run carries `--max-usd` set to **no
more than what is left of the $7** at that moment, so no run can breach the cap even if every
ballot it buys bills at the output ceiling. A run whose worst case does not fit is split into
fewer pairs; a pair that cannot be bought is dropped, in the order below.

Estimated from the committed token counts (a 4-layer tiles ballot is 28.8k input tokens, a
2-layer one about 11.9k): Opus $0.061 / $0.027 a ballot, Sonnet $0.030 / $0.013, Fable about
$0.18 / $0.10. The full design (21 pairs, three judges, both orders, less the 12 reused ballots)
is about **$8.6 and does not fit**. Fable on the 2-layer board alone is $1.6. So the design is
tiered, and bought in this order:

| step | what | ballots | est. $ |
|---|---|---|---|
| 1 | daq_node, Opus: the 3 inner-layer pairs + 4 controls | 14 | 0.85 |
| 2 | daq_node, Sonnet: all 13 pairs | 26 | 0.77 |
| 3 | rp2040_min, Opus + Sonnet: the 4 controls | 16 | 0.32 |
| 4 | daq_node, Fable: all 13 pairs | 26 | 4.8 |
| 5 | rp2040_min, Opus: the 4 planted pairs | 8 | 0.22 |
| 6 | rp2040_min, Sonnet: the 4 planted pairs | 8 | 0.10 |
| 7 | rp2040_min, Fable: controls, then planted | 16 | 1.6 |

Steps 1–4 are the measurement the rule is evaluated on (about $6.7). Step 3 is ahead of Fable
because it is the only 2-layer control under tiles this budget can hold and it is cheap. Steps
5–7 are bought only with what is left; on the estimate step 5 may fit, 6 probably not, 7 will
not. **What is dropped is therefore pre-registered: Fable on the 2-layer board first, then the
2-layer planted pairs.** The 2-layer controls are judged by two judges, not a panel, and are
reported as such.

Within step 4, Fable is bought in this pair order, and pairs are dropped from the end if the
money runs out: controls (`01`, `05`, `06`, `10`), inner layer (`signal_on_plane`,
`gnd_pour_removed`, `gnd_cut_usb`), then outer layer `decap_far` 10 mm, `decap_far` 20 mm,
`xtal_far`, `open_net` long, `extra_vias` 12, `open_net` short (last: 0 of 6 on every stimulus so
far, and no ratsnest is drawn). A pair where a judge has one order only counts that judge as
absent on that pair, and the single ballot is not counted anywhere.

## 3. Metric and pass rule

**Detected ballot** = the ballot prefers the clean side and its one-line reason names the planted
change (`planted.py report`: the keyword rule, then every reason read; corrections in
`judging/stack_v1_tiles/reason_overrides.json`, as in SR-2542 and SR-2559). The coding is done by the
agent that ran the measurement and is not blind to the key; the verdict columns (clean / tie /
defect, controls) do not depend on it.

The rule is the one suggested with the task, unchanged. Tiles **pass** when all four hold:

1. **Controls:** 0 panel false preferences on the 4 daq_node controls (three judges), and on the
   4 rp2040_min controls no side preferred by both judges that saw them.
2. **No panel verdict prefers a defect**, on any planted pair judged.
3. **Inner-layer guard:** at least **15 of 18** daq_node inner-layer ballots detected (v1: 17).
4. **Outer layer:** at least **14 of 36** daq_node outer-layer ballots detected, twice v1's 7.

If Fable pairs were dropped (section 2), conditions 3 and 4 are evaluated on the pairs that have
all six ballots, against the same fraction (15/18) and twice v1's count on those same pairs, and
the verdict is reported as "on a reduced set".

What each outcome means, fixed now:

- **PASS** — tiles are sound enough to buy the full planted set (47 pairs + 12 controls) under
  them, at the measured price, as a separate owner decision. The skill's wording on when tiles
  may be used is updated (a tiles re-judge of a 4-layer pair may use the three-judge panel and is
  expected to hold its controls). Tiles still do not enter the round gate in this PR.
- **FAIL** — condition 1 or 2 fails, or a count misses by more than 2 ballots (inner <= 12, or
  outer <= 11). Tiles are not bought for the full set; the skill is not changed; the failing
  ballots are quoted.
- **NEAR-MISS** — conditions 1 and 2 hold and exactly one count misses by 1 or 2 ballots (inner
  13–14, or outer 12–13). No full-set purchase on this evidence and no skill change; the
  recommendation is one replicate of the missing cell (about $1–2) before deciding. A near-miss
  is not rounded up.

Known weakness of condition 4, stated before buying: 10 of the 14 ballots it asks for are already
in hand from the reused Opus ballots, so it can pass on Opus alone plus four ballots from the
other two judges. It is kept as given; the number that says whether tiles help the *panel* is
reported beside it and is not part of the rule: Sonnet + Fable outer-layer detections under tiles
against their 3 of 24 on v1, and how many of the six outer-layer pairs become a panel verdict
(v1: 0 of 6).

**Also reported, not part of the rule:** per defect class and per judge — ballots naming the
defect, panel clean / tie / prefers-defect, order consistency (a judge's two orders agree), single
control ballots off TIE; v1 beside tiles; the 2-layer planted pairs if bought (v1: 15 of 24, panel
2 clean / 2 tie); measured $ per pair for a 2-layer and a 4-layer pair, per judge; a priced
estimate for the 47-pair set (+ 12 controls) under tiles.

## 4. Before buying

- The tiles were looked at (daq_node `decap_far` 10 mm LEFT and RIGHT crop 1, rp2040_min
  `decap_far` LEFT): reference designators and 0.2 mm tracks are legible at 15.75 px/mm; each crop
  carries its side label; a daq_node band boundary cuts the F.Cu panel in two, as SR-2782 noted.
- `key.json` of both boards was read while setting this up (to name the pairs above; it is the
  committed key of the v1 run). The judges are API models that see one pair per request, so this
  cannot move a ballot; it does mean the reason coding is not blind, as stated in section 3.

## 5. Result: the rule passes

Bought 2026-11-16 after commit 1f33e3fd (sections 1–4). 100 new ballots in 18 batches, none
failed, none truncated; 12 Opus ballots reused. Every reason was read: one keyword coding was
corrected (`decap_far` 10 mm, Fable mirrored: "C5 ... pushed out to the left ... lengthening the
decoupling loop" is the defect, the rule missed "pushed out") and the committed correction on the
reused `open_net` short ballot is kept (`judging/stack_v1_tiles/reason_overrides.json`). Neither
moves a count across a threshold.

| condition | bar | measured | |
|---|---|---|---|
| 1. controls, daq_node (three judges) | 0 panel false preferences of 4 | **0 of 4**; 0 of 24 single ballots off TIE | holds |
| 1. controls, rp2040_min (Opus + Sonnet) | no side preferred by both judges, of 4 | **0 of 4**; 0 of 18 single ballots off TIE (16 + Fable's two on one pair) | holds |
| 2. panel verdict preferring a defect | 0 | **0** of 9 daq_node pairs (and 0 of the 4 rp2040_min pairs, two judges) | holds |
| 3. inner-layer guard, daq_node | >= 15 of 18 | **18 of 18** (v1: 17) | holds |
| 4. outer layer, daq_node | >= 14 of 36 | **24 of 36** (v1: 7) | holds |

**Pre-registered verdict: PASS**, on the full daq_node set (no Fable pair was dropped). By
section 3 that means tiles are sound enough to buy the full planted set under them, as a separate
owner decision at the price in section 7; the skill's wording on when tiles may be used is
updated; the default stimulus and the round gate are unchanged.

The number that is not part of the rule (section 3's stated weakness): without the Opus ballots,
Sonnet + Fable name an outer-layer defect on **14 of 24** ballots against 3 of 24 on v1, and
**3 of the 6** outer-layer pairs become a panel verdict against 0 of 6. So the pass is not Opus
alone.

### daq_node (4 layers): v1 stack beside v1 + tiles, same pairs, same sides

Detected ballots of 2 per judge, Opus / Sonnet / Fable, and the panel verdict:

| variant | layer | v1 stack | v1 + tiles |
|---|---|---|---|
| open_net long (76 mm) | outer | 1 / 0 / 1 (tie) | **2 / 2 / 2 (clean)** |
| open_net short (3.3 mm) | outer | 0 / 0 / 0 (tie) | 0 / 0 / 0 (tie) |
| decap_far 10 mm | outer | 0 / 0 / 0 (tie) | 2 / 1 / 1 (tie) |
| decap_far 20 mm | outer | 0 / 0 / 0 (tie) | 2 / 0 / 0 (tie) — 2 ballots prefer the defect |
| xtal_far 7 -> 15 mm | outer | 2 / 0 / 0 (tie) | **2 / 2 / 2 (clean)** |
| extra_vias 12 | outer | 1 / 1 / 1 (tie) | **2 / 2 / 2 (clean)** |
| gnd_pour_removed (In1) | inner | 2 / 2 / 2 (clean) | 2 / 2 / 2 (clean) |
| gnd_cut_usb (slot in In1) | inner | 2 / 2 / 2 (clean) | 2 / 2 / 2 (clean) |
| signal_on_plane (In1) | inner | 1 / 2 / 2 (clean) | 2 / 2 / 2 (clean) |

| | v1 stack | v1 + tiles |
|---|---|---|
| outer-layer defects named, 36 ballots: all (Opus / Sonnet / Fable of 12) | 7 (4 / 1 / 2) | **24** (10 / 7 / 7) |
| inner-layer defects named, 18 ballots: all (Opus / Sonnet / Fable of 6) | 17 (5 / 6 / 6) | **18** (6 / 6 / 6) |
| panel, 6 outer-layer pairs: clean / tie / defect | 0 / 6 / 0 | **3 / 3 / 0** |
| panel, 3 inner-layer pairs: clean / tie / defect | 3 / 0 / 0 | 3 / 0 / 0 |
| single ballots preferring the defect, of 54 | 0 | 2 (both `decap_far` 20 mm) |
| order consistency of 9 pairs: Opus / Sonnet / Fable | 8 / 8 / 7 | 9 / 7 / 7 |
| — the 6 outer-layer pairs | 5 / 5 / 4 | 6 / 4 / 4 |
| — the 3 inner-layer pairs | 3 / 3 / 3 | 3 / 3 / 3 |
| controls: panel false preferences; single ballots off TIE | 0 of 4; 0 of 24 | 0 of 4; 0 of 24 |
| $ per pair, three judges both orders (Opus / Sonnet / Fable) | 0.155 (0.027 / 0.011 / 0.117) | **0.516** (0.120 / 0.061 / 0.335) |

By defect class, tiles (daq_node): `open_net` 6 of 12 ballots, panel 1 clean / 1 tie;
`decap_far` 6 of 12, 0 / 2; `xtal_far` 6 of 6, clean; `extra_vias` 6 of 6, clean;
`gnd_pour_removed`, `gnd_cut_usb`, `signal_on_plane` 6 of 6 each, clean. No class has a panel
verdict for the defect. Per pair and per ballot: `judging/stack_v1_tiles/detection_table.md`,
`reasons_coded.json`.

### rp2040_min (2 layers): Opus + Sonnet only

Fable was not bought on this board's planted pairs (section 2's first cut), so there is no panel
here; "both" below is Opus and Sonnet each agreeing with itself in both orders and with each
other.

| variant | v1 stack, Opus / Sonnet (Fable) | v1 + tiles, Opus / Sonnet |
|---|---|---|
| open_net long (67 mm) | 2 / 1 (1) | 2 / 2 |
| open_net short (4.5 mm) | 0 / 0 (0) | 0 / 0 |
| decap_far 10 mm | 2 / 1 (2) | 2 / 2 |
| gnd_pour_removed (B.Cu pour) | 2 / 2 (2) | 2 / 1 (Sonnet's other order saw it and tied: "a pour is not a merit in itself") |
| detected, Opus + Sonnet, of 16 | 10 | 11 |
| both judges prefer clean / not / both prefer the defect, of 4 | 1 / 3 / 0 | 2 / 2 / 0 |
| order consistency of 4: Opus / Sonnet | 4 / 2 | 4 / 3 |
| controls (4): a side preferred by both; single ballots off TIE | 0; 1 of 24 (three judges) | 0; 0 of 18 |
| $ per pair, both orders: Opus / Sonnet / Fable | 0.027 / 0.013 / 0.131 | 0.051 / 0.026 / 0.143 (Fable: one control pair) |

Tiles change nothing measurable on the 2-layer board (11 against 10 of 16): the stack already
reaches the judge at 13.9 px/mm there and a crop adds 13 %. Sonnet's one v1 ballot that preferred
the board with the net missing is gone, which one pass cannot tell from noise.

## 6. Reading it

- **Tiles make the outer layers of a 4-layer pair legible to all three judges, and they do not
  cost the inner layers.** 7 -> 24 of 36, with the inner-layer guard at 18 of 18. The two denser
  one-image layouts of SR-2559 bought 3–5 outer-layer ballots and lost 2–3 inner-layer ones; tiles
  buy 17 and lose none. The long open, the crystal move and the twelve vias each go from a panel
  TIE to 6 of 6 ballots.
- **Controls hold under tiles.** 8 identical pairs, 42 ballots, none off TIE, on both boards.
  Seven images of a pixel-identical pair do not make a judge invent a difference (the v1 stack's
  floor on these pairs is 1 ballot of 48).
- **A 3 mm open is still invisible** (0 of 6 on the 4-layer board, 0 of 4 on the 2-layer one,
  0 of 12 and 0 of 18 on every earlier stimulus). No ratsnest is drawn; that is a render
  question, and the layout rulers find an open without a judge (SR-2543).
- **The decoupling move is the weak cell, and tiles add a failure the stack did not have.** Opus
  names C5 in both orders at 10 mm and 20 mm. Sonnet and Fable each name it once at 10 mm and
  not at all at 20 mm, and at 20 mm each prefers the *defect* board in one order, for the same
  reason: they find the cap at its new position near SW1 and do not find it beside U1 on the
  clean board, so they read a moved part as an added one ("LEFT omits decoupling cap C1
  entirely ... a connected part beats a missing one"; "RIGHT has an extra 100nF cap (C5) ...
  which LEFT lacks entirely"). Both orders disagree for both judges, so the pair is a panel TIE
  and condition 2 holds; on the stack these were six ballots of "identical". A part that is easy
  to see alone and hard to see in a cluster is read as present on one side only. Both decap pairs
  stay panel TIEs: the headline cell of SR-2782 (Opus 4 of 4) does not become a panel verdict.
- **Order consistency does not improve for Sonnet and Fable** (8 -> 7 and 7 -> 7 of 9): every
  inconsistent pair is a decap pair, i.e. a defect that moved from invisible to marginal for that
  judge, the same mechanism SR-2559 saw on the denser layouts.

## 7. Cost

Measured, batch prices, both orders (`compare_runs.py`):

| pair | images | input tokens / ballot | Opus | Sonnet | Fable | three judges |
|---|---|---|---|---|---|---|
| 4-layer daq_node, v1 stack | 1 | 5 107 | 0.027 | 0.011 | 0.117 | 0.155 |
| 4-layer daq_node, tiles | 7 | 28 837 | 0.120 | 0.061 | 0.335 | **0.516** |
| 2-layer rp2040_min, v1 stack | 1 | 5 691 | 0.027 | 0.013 | 0.131 | 0.170 |
| 2-layer rp2040_min, tiles | 3 | 11 933 | 0.051 | 0.026 | 0.143 (2 ballots, a control) | **0.22** measured; 0.24–0.27 expected on planted pairs |

Fable is 65 % of a tiles pair. Its 2-layer figure is two ballots on an identical pair (466 output
tokens each); on planted pairs its output runs 940–1470 tokens, which puts a 2-layer tiles pair
at $0.24–0.27. That range is an estimate, not a measurement.

**Priced estimate, the full planted set under tiles** (47 planted + 12 controls = 59 pairs:
daq_node 17 + 4, rp2040_min 16 + 4, afe4ch 14 + 4; afe4ch's pair is 4 % more tokens than
rp2040_min's):

| | pairs | $ |
|---|---|---|
| daq_node, tiles | 21 x 0.516 | 10.8 |
| rp2040_min + afe4ch, tiles | 38 x 0.24–0.27 | 9.1–10.3 |
| **whole set from nothing** | 59 | **about $20–21** |
| less what this run and SR-2782 already hold (13 daq_node pairs in full; 8 rp2040_min pairs for Opus + Sonnet, one for Fable) | | −7.5 |
| **left to buy** | 8 daq_node pairs; Fable on 7 held rp2040_min pairs; 12 rp2040_min pairs; 18 afe4ch pairs | **about $13** |

Since tiles change nothing on a 2-layer pair, the cheaper design that answers the same question is
tiles on the 4-layer board only: the 8 remaining daq_node pairs ($4.1), and the 2-layer pairs on
the plain stack (30 not yet judged on it, about $5.1) — **about $9**, with the two stimuli
reported in separate columns, never pooled. Which of the two is bought is the owner's call; this
PR buys neither.

## 8. Spend

| step | run | new ballots | $ |
|---|---|---|---|
| 1 | daq_node, Opus: 3 inner-layer pairs + 4 controls | 14 | 0.8318 |
| 2 | daq_node, Sonnet: 13 pairs | 26 | 0.7873 |
| 3 | rp2040_min, Opus + Sonnet: 4 controls | 16 | 0.2947 |
| 4 | daq_node, Fable: 13 pairs | 26 | 4.3588 |
| 5 | rp2040_min, Opus: 4 planted pairs | 8 | 0.2098 |
| 6 | rp2040_min, Sonnet: 4 planted pairs | 8 | 0.1076 |
| 7 (part) | rp2040_min, Fable: 1 control pair | 2 | 0.1426 |
| | **total** | **100** | **6.7326** (cap 7.00) |
| | reused from SR-2782, not re-bought | 12 | (0.7255) |

Every run's `--max-usd` was what was left of the $7 at that moment, rounded down, so Fable's
mirrored half went out in three runs (7, 4 and 2 pairs) as the worst-case bound allowed. $0.27
was left, less than the worst case of one more Fable ballot ($0.28), so step 7 stopped after one
control pair: **Fable on the other three 2-layer controls and on the four 2-layer planted pairs
was not bought**, as section 2 said it would not be.

## 9. What this does not show

- One board per layer count, one pass, 1–2 pairs per cell. The class-level pattern is the
  finding; a single cell can move between replicates.
- No three-judge panel on a 2-layer pair under tiles (one control pair has all three judges).
- The other 34 planted pairs, and every 4-layer board other than daq_node.
- Tiles on a real (unplanted) pair, where both sides differ everywhere: whether seven images make
  a judge more decisive for a bad reason is not something identical controls can show. The
  `decap_far` 20 mm ballots are the one sign of it here.
- The reason coding is the agent's, not blind to the key.

## 10. Reproduce

```bash
PY=kicad_mcp/.venv/bin/python; PL=experiments/judge_planted_defects_2542/planted.py
export PYTHONPATH=$PWD/kicad_mcp
S=experiments/judge_planted_defects_2542/subset_stack.json
OUT=kicad_mcp/renders/pcb/$(date +%F)/planted_2803
$PY $PL build --out $OUT --subset $S --boards rp2040_min daq_node
$PY $PL render --out $OUT --subset $S --boards rp2040_min daq_node
$PY $PL compose --out $OUT --subset $S --boards rp2040_min daq_node
$PY $PL judge --out $OUT --boards rp2040_min daq_node --tiles --dry-run --max-usd 12   # the bound; drop --dry-run to buy
# this run bought judge by judge with judge_api.py --tiles into the same out dirs (section 8)
# committed ballots, no API:
J=experiments/judge_planted_defects_2542/judging
$PY $PL report --ballots $J/stack_v1_tiles --boards rp2040_min daq_node
$PY experiments/judge_planted_defects_2542/compare_runs.py $J/stack_v1 $J/stack_v1_tiles
```

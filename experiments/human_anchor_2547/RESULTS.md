# SR-2547 — second engineer ballot on PCB pairs: results (2026-11-30, SR-3113)

Pre-registration: `PREREGISTRATION.md` (PR SR-2781, committed before any answer existed). The ballot
was answered on 2026-11-29: 22 of 22 pairs, one pass, 45 minutes. No judge was run and no API call
was made for this write-up; every judge verdict is a committed ballot.

## How the numbers were made

```
kicad_mcp/.venv/bin/python experiments/human_anchor_2547/score_ballot.py     # needs the answers file
kicad_mcp/.venv/bin/python experiments/human_anchor_2547/criteria_table.py   # runs from the repo alone
```

`score_ballot.py` reads the answers file the ballot page downloaded
(`~/silkroute-eval-data/pcb_anchor2_2547/answers/pcb_anchor2_answers.json`). The pre-registration
does not say that file is committed, so it is not. What is committed is `reasons_coded.json`: the
engineer's answer per pair in the pair's side names, the one-line reason verbatim, and the
criterion codes; no times. `criteria_table.py` rebuilds the per-criterion tables from that file
and the committed judge ballots.

The scorer was run for this file on 2026-11-30 at `origin/main` faa6e8e0. Its output is the same
as the table posted on SR-2547 on 2026-11-29 in every cell (class rows, the per-judge counts, the
planted counts, the controls, 45 minutes). One sentence of that comment is narrower than it reads;
see "Numbers instead of artwork" below.

## Pairs

Sides are the pair's own arm names; `clean` / `defect` on a planted pair. "vs panel" is agree (same
answer of three), tie-move (one says TIE, the other names a side) or flip (opposite sides). The
reasons are in the coding table further down.

| pair | class | layers | what | A | B | human | panel | opus | sonnet | fable | vs panel |
|---|---|---|---|---|---|---|---|---|---|---|---|
| p01 | fabclean_2L | 2 | afe4ch__E6_fable~E7_fable | E6 | E7 | **E6** | TIE | E6 | E7 | TIE | tie-move |
| p02 | fabclean_2L | 2 | rp2040_min__A_fable~A_opus | x | y | **y** | TIE | x | TIE | TIE | tie-move |
| p03 | fabclean_2L | 2 | rp2040_min__A_fable~E7_fable | E7 | A | **E7** | A | A | A | A | flip |
| p04 | planted_missed | 2 | rp2040_min__planted__open_net__long | clean | defect | **clean** | TIE | clean | TIE | TIE | tie-move |
| p05 | planted_seen | 4 | daq_node__planted__signal_on_plane__4_tracks | clean | defect | **clean** | clean | clean | clean | clean | agree |
| p06 | nearclean_4L | 4 | daq_node__E6_fable~E5_fable | E6_fable | ref | **ref** | TIE | TIE | TIE | ref | tie-move |
| p07 | nearclean_4L | 4 | daq_node__E6_opus~E7_opus | E7 | E6 | **TIE** | TIE | E7 | E6 | TIE | agree |
| p08 | fabclean_4L | 4 | daq_node__A~E7_opus | A | E7 | **E7** | E7 | E7 | E7 | E7 | agree |
| p09 | fabclean_2L | 2 | afe4ch__A_opus~E7_opus | E7 | A | **A** | A | A | A | A | agree |
| p10 | fabclean_4L | 4 | daq_node__E5_fable~E7_opus | E7_opus | E5_fable | **E5_fable** | E5_fable | TIE | E5_fable | E5_fable | agree (judged 2026-12-10, SR-3115) |
| p11 | planted_seen | 2 | rp2040_min__planted__gnd_pour_removed__all | clean | defect | **clean** | clean | clean | clean | clean | agree |
| p12 | planted_missed | 4 | daq_node__planted__extra_vias__12 | defect | clean | **clean** | TIE | clean | TIE | TIE | tie-move |
| p13 | control | 2 | rp2040_min__identical | clean | clean | **TIE** | — | — | — | — |  |
| p14 | planted_seen | 4 | daq_node__planted__gnd_cut_usb__slot | defect | clean | **clean** | clean | clean | clean | clean | agree |
| p15 | planted_missed | 4 | daq_node__planted__decap_far__20mm | defect | clean | **TIE** | TIE | TIE | TIE | TIE | agree |
| p16 | planted_seen | 2 | rp2040_min__planted__decap_far__10mm | clean | defect | **clean** | clean | clean | TIE | clean | agree |
| p17 | fabclean_2L | 2 | rp2040_min__A_fable~A_sonnet | y | x | **TIE** | TIE | TIE | x | TIE | agree |
| p18 | nearclean_4L | 4 | daq_node__E6_fable~E7_fable | E7 | E6 | **TIE** | E6 | E6 | E6 | TIE | tie-move |
| p19 | fabclean_2L | 2 | afe4ch__A_opus~A_sonnet | y | x | **x** | x | x | TIE | x | agree |
| p20 | planted_missed | 4 | daq_node__planted__open_net__short | defect | clean | **TIE** | TIE | TIE | TIE | TIE | agree |
| p21 | control | 4 | daq_node__identical | clean | clean | **TIE** | — | — | — | — |  |
| p22 | nearclean_4L | 4 | daq_node__E7_fable~E7_opus | y | x | **x** | y | y | y | y | flip |

p10 (daq_node, round 5 Fable build vs round 7 Opus build, both fab-clean, 4-layer) had no judge
ballot when this was written. The engineer preferred the round 5 Fable build. It was judged on
2026-12-10 (SR-3115) and the panel agrees; its row above is filled in. The tables below are the
scorer's output of 2026-11-30 and do not count it: the rows with p10 are in "Addendum: p10 judged".

p13 and p21 are the two pixel-identical controls. The engineer answered TIE on both (0 preferences
of 2); the panel has 0 of 24 on the panel stack.

## Agreement, human vs judge

The pre-registered table (analysis items 1 and 2), as printed: both orders per judge; agree /
tie-move / flip; then the panel's "agree" with its exact (Clopper–Pearson) 95 % interval.

| pairs | n | panel | opus | sonnet | fable | panel agree |
|---|---|---|---|---|---|---|
| fab-clean, 2-layer | 6 | 3 / 2 / 1 | 4 / 0 / 2 | 1 / 3 / 2 | 3 / 2 / 1 | 3/6 = 0.50 [0.12, 0.88] |
| fab-clean, 4-layer | 1 | 1 / 0 / 0 | 1 / 0 / 0 | 1 / 0 / 0 | 1 / 0 / 0 | 1/1 = 1.00 [0.02, 1.00] |
| near-clean, 4-layer | 4 | 1 / 2 / 1 | 0 / 3 / 1 | 0 / 3 / 1 | 3 / 0 / 1 | 1/4 = 0.25 [0.01, 0.81] |
| planted, panel saw it | 4 | 4 / 0 / 0 | 4 / 0 / 0 | 3 / 1 / 0 | 4 / 0 / 0 | 4/4 = 1.00 [0.40, 1.00] |
| planted, panel tied | 4 | 2 / 2 / 0 | 4 / 0 / 0 | 2 / 2 / 0 | 2 / 2 / 0 | 2/4 = 0.50 [0.07, 0.93] |
| all fab-clean arm pairs | 7 | 4 / 2 / 1 | 5 / 0 / 2 | 2 / 3 / 2 | 4 / 2 / 1 | 4/7 = 0.57 [0.18, 0.90] |
| all arm pairs | 11 | 5 / 4 / 2 | 5 / 3 / 3 | 2 / 6 / 3 | 7 / 2 / 2 | 5/11 = 0.45 [0.17, 0.77] |
| all planted pairs | 8 | 6 / 2 / 0 | 8 / 0 / 0 | 5 / 3 / 0 | 6 / 2 / 0 | 6/8 = 0.75 [0.35, 0.97] |
| ALL (controls excluded) | 19 | 11 / 6 / 2 | 13 / 3 / 3 | 7 / 9 / 3 | 13 / 4 / 2 | 11/19 = 0.58 [0.33, 0.80] |
| first anchor (SR-2139), 13 PCB pairs | 13 | 6 / 6 / 1 | 5 / 7 / 1 | 6 / 6 / 1 | 7 / 5 / 1 | 6/13 = 0.46 [0.19, 0.75] |
| pooled, first + ALL | 32 | 17 / 12 / 3 | 18 / 10 / 4 | 13 / 15 / 4 | 20 / 9 / 3 | 17/32 = 0.53 [0.35, 0.71] |

The pooled row adds two instruments (round-4 boards on the three-panel image under the pre-SR-2145
prompt; these pairs on the panel stack). It is a count, not one agreement rate.

Read against the first anchor (13 PCB pairs, panel 6 / 6 / 1):

- The panel gives the engineer's answer on 11 of 19 here against 6 of 13 there. The two intervals
  ([0.33, 0.80] and [0.19, 0.75]) overlap almost entirely; the ballot does not show a change.
- The 11 are 6 of 8 planted pairs and 5 of 11 arm pairs. On arm pairs alone (5 of 11, 0.45) the
  count is the first anchor's (6 of 13, 0.46).
- Flips: 2 of 19 here (p03, p22), 1 of 13 there. On both flips all three judges are opposite the
  engineer in both orders (6 of 6 ballots each).
- Who ties has reversed. In the first anchor the engineer said TIE on 6 of 13 PCB pairs. Here the
  engineer says TIE on 5 of the 19 judged pairs and the panel on 9. Of the 6 tie-moves, 5 are the
  panel tying a pair the engineer decided (p01, p02, p04, p06, p12) and 1 is the reverse (p18).
- Per judge on the 19: Opus 13 / 3 / 3, Fable 13 / 4 / 2, Sonnet 7 / 9 / 3. In the first anchor:
  Fable 7 / 5 / 1, Sonnet 6 / 6 / 1, Opus 5 / 7 / 1. Opus agrees on 8 of 8 planted pairs and 5 of
  11 arm pairs; Fable on 6 of 8 and 7 of 11; Sonnet on 5 of 8 and 2 of 11.

Arm pairs the engineer decided: 8 of 11. The panel is on the same side on 3 (0.38 [0.09, 0.76]),
ties 3, and is on the opposite side on 2.

### The two flips

- **p03** (rp2040_min, 2-layer, both boards fab-clean: the A build vs the round 7 build, Fable
  caller). The engineer prefers the round 7 build: "better usage of trace sizing to match current
  usages". All six judge ballots prefer the A build, for a USB connector on the board edge, orderly
  placement and ground pours, and call the other board's routing chaotic. The prompt has words for
  both readings (priority 2 "power paths wide"; priority 3 "compact, orderly placement",
  "connectors on the board edge"). The disagreement is which one decides the pair.
- **p22** (daq_node, 4-layer, round 7 Fable build vs round 7 Opus build). The engineer prefers the
  Fable build: "compact layouts are preferred if no mechanical constraints. EMS/PDN data should be
  used in this decision instead of artwork". All six judge ballots prefer the Opus build, for solid
  ground and power planes on the inner layers; the Fable build routes signals on In2. The Fable
  build has 2 unconnected items and the Opus build none, so in a round the fab veto (SR-2577) gives
  this pair to the Opus build before the panel is asked. The stimulus draws no ratsnest, and the
  engineer's reason does not mention the open nets.

### Near-clean 4-layer pairs and the fab veto

Three of the four near-clean pairs have exactly one fab-clean side, so the fab veto decides them in
a round. The engineer chose the fab-clean side on 1 (p06), tied 1 (p07) and chose the side with
open nets on 1 (p22). The panel tied 2 (p06, p07) and chose the fab-clean side on 1 (p22). n = 3;
neither the engineer nor the panel reads unconnected items off the drawing reliably, which is why
the veto is computed and not judged.

## Planted defects

Pre-registered analysis item 3, as printed. The panel column is the stack (`stack_v1`), the
instrument the pairs were selected on.

| pairs | n | human: unchanged / TIE / the planted board | human detection | panel on the same pairs |
|---|---|---|---|---|
| panel saw it (stack_v1) | 4 | 4 / 0 / 0 | 4/4 = 1.00 [0.40, 1.00] | 4/4 = 1.00 [0.40, 1.00] |
| panel tied (stack_v1) | 4 | 2 / 2 / 0 | 2/4 = 0.50 [0.07, 0.93] | 0/4 = 0.00 [0.00, 0.60] |
| all planted | 8 | 6 / 2 / 0 | 6/8 = 0.75 [0.35, 0.97] | 4/8 = 0.50 [0.16, 0.84] |

`names it?` is the scorer's keyword rule, a first pass; the hand reading is below the table.

| pair | layers | planted | priority | human | names it? | panel (ballots of 6 preferring the unchanged board, at registration) | human's reason |
|---|---|---|---|---|---|---|---|
| p04 | 2 | open_net long | 1 | clean | yes | TIE (4) | SW2 connections are missing in B |
| p05 | 4 | signal_on_plane 4_tracks | 2 | clean | yes | clean (6) | minor usage of In1.Cu as a trace path is fine, BUT preferable to not be. |
| p11 | 2 | gnd_pour_removed all | 2 | clean | no | clean (6) | ideal to have ground pour to potentially reduce emissions and noise - though EMS numbers are needed to confirm. The need for thieving should be considered with designs that have limited copper. |
| p12 | 4 | extra_vias 12 | 3 | clean | yes | TIE (4) | unnecessary usage of via traces to the SWD header pad. |
| p14 | 4 | gnd_cut_usb slot | 2 | clean | yes | clean (6) | In1.Cu gap in A might be a concern - what's needed are EMS numbers to justify why that copper was not poured in. |
| p15 | 4 | decap_far 20mm | 2 | TIE | no | TIE (0) | near visually indistinguishable to human eye - this should require EMS results to determine if better. |
| p16 | 2 | decap_far 10mm | 2 | clean | no | clean (5) | jagged connection on B.Cu to connect C15 decoupling cap on B is not good design |
| p20 | 4 | open_net short | 1 | TIE | no | TIE (0) | artwork is near visually indistinguishable. |

- The engineer prefers the unchanged board on 6 of 8 and never the planted one. The panel on the
  stack: 4 of 8, never the planted one.
- Read by hand against what was planted, all 6 of the engineer's preferences name the change. The
  keyword rule misses two: p11 (pour removed; the reason is about the ground pour) and p16 (decap
  moved 10 mm; the reason names C15, the moved cap, and the track that now reaches it). Detection
  by reason is 6 of 8.
- The engineer sees two defects the stack panel tied: the 67 mm open net (p04, "SW2 connections
  are missing") and the 12 extra vias (p12). Opus saw both in both orders; Sonnet and Fable tied.
- Engineer and panel both tie the 3.3 mm open (p20) and the decap moved 20 mm on the 4-layer board
  (p15). The engineer calls both "near visually indistinguishable". The 3.3 mm open is a priority 1
  defect that neither the engineer at 400 dpi nor the panel sees.
- Position: the pre-registration warned that later planted pairs would be easier for the engineer
  because the base boards recur. The two misses are the 6th and 8th planted pairs shown; detection
  does not rise with position on these 8.

**With `--tiles` on the 4-layer planted pairs** (the SR-2803 re-judge; a different instrument, not
added to the table above; `score_ballot.py --planted-ballots
../judge_planted_defects_2542/judging/stack_v1_tiles`): the panel gives the engineer's answer on 5
of the 5 four-layer planted pairs (stack: 4 of 5). The change is p12, the 12 extra vias, which the
panel prefers the unchanged board on with tiles. p15 and p20 stay TIE for both.

## The engineer's reasons, coded

Pre-registered analysis item 5. **The coding is not blind**: it was done after the ballot with the
key open, by the author of this file. A pair carries every code its reason touches, so the
per-code rows overlap and do not add to 19. 20 of 22 pairs have a reason; the two without are the
controls.

"Prompt has words for" is against `experiments/authoring_ab_1792/prompts/judge_pcb.md` as it
stands (with the SR-2145 trace-geometry line): **yes** = the prompt names the criterion; **partly**
= it names a neighbouring one; **against** = the prompt says the opposite; **no** = nothing.

| pair | class | engineer | panel | vs panel | codes | prompt has words for | engineer's reason (verbatim) |
|---|---|---|---|---|---|---|---|
| p01 | fabclean_2L | E6 | TIE | tie-move | ORDER | ORDER: yes | compact and more organized layout |
| p02 | fabclean_2L | y | TIE | tie-move | TRACE ORDER POUR | TRACE: yes, ORDER: yes, POUR: against | better use of 45 degree angling to reduce impedance inconsistency and more compact. BUT would be good to have more ground fill. |
| p03 | fabclean_2L | E7 | A | flip | WIDTH | WIDTH: yes | better usage of trace sizing to match current usages |
| p04 | planted_missed | clean | TIE | tie-move | OPEN | OPEN: yes | SW2 connections are missing in B |
| p05 | planted_seen | clean | clean | agree | PLANE | PLANE: yes | minor usage of In1.Cu as a trace path is fine, BUT preferable to not be. |
| p06 | nearclean_4L | ref | TIE | tie-move | ACCESS NUM | ACCESS: partly, NUM: no | human placement could result in same output, but SWD header pin is exposed on side for possible better access. HOWEVER, it would be preferred to have EMS numbers to identify which board performs better. |
| p07 | nearclean_4L | TIE | TIE | agree | ACCESS ORDER NUM | ACCESS: partly, ORDER: yes, NUM: no | placement of SWD pins on side of board is preferred (so A would be better). BUT it would be ideal to have the board be compact (so B would be better). it would be better to have EMS data to identify which board behaves better instead of the aesthetics. |
| p08 | fabclean_4L | E7 | E7 | agree | ORDER POUR NUM | ORDER: yes, POUR: against, NUM: no | more compact, and enough ground pour. Typically, ground pour helps in reducing emissions and noise, but would be preferred to have an EMS assessment first before coming up with a conclusion |
| p09 | fabclean_2L | A | A | agree | ORDER TRACE | ORDER: yes, TRACE: yes | looks cleaner, though it would be preferred to use 45 degree angle or rounded traces for impedance consistency. |
| p10 | fabclean_4L | E5_fable | — | not judged | ORDER MECH | ORDER: yes, MECH: no | compact is more preferred IF there isn't a mechanical housing constraint. |
| p11 | planted_seen | clean | clean | agree | POUR NUM THIEV | POUR: against, NUM: no, THIEV: no | ideal to have ground pour to potentially reduce emissions and noise - though EMS numbers are needed to confirm. The need for thieving should be considered with designs that have limited copper. |
| p12 | planted_missed | clean | TIE | tie-move | VIAS | VIAS: yes | unnecessary usage of via traces to the SWD header pad. |
| p14 | planted_seen | clean | clean | agree | PLANE NUM | PLANE: yes, NUM: no | In1.Cu gap in A might be a concern - what's needed are EMS numbers to justify why that copper was not poured in. |
| p15 | planted_missed | TIE | TIE | agree | SAME NUM | SAME: yes, NUM: no | near visually indistinguishable to human eye - this should require EMS results to determine if better. |
| p16 | planted_seen | clean | clean | agree | ROUTE | ROUTE: yes | jagged connection on B.Cu to connect C15 decoupling cap on B is not good design |
| p17 | fabclean_2L | TIE | TIE | agree | DSIDE NUM | DSIDE: no, NUM: no | decoupling caps placed on bottom or top is relative - what should be considered in EMS results on which performs better electrically. |
| p18 | nearclean_4L | TIE | E6 | tie-move | DSIDE NUM | DSIDE: no, NUM: no | styling is fine; artwork looks OK, whether decaps are put on bottom or top is irrelevant - what is important is an EMS PDN analysis determining which one behaves better. |
| p19 | fabclean_2L | x | x | agree | ORDER MECH | ORDER: yes, MECH: no | compact design is preferred if no mechanical constraints are put in . |
| p20 | planted_missed | TIE | TIE | agree | SAME | SAME: yes | artwork is near visually indistinguishable. |
| p22 | nearclean_4L | x | y | flip | ORDER MECH NUM | ORDER: yes, MECH: no, NUM: no | compact layouts are preferred if no mechanical constraints. EMS/PDN data should be used in this decision instead of artwork |

| code | the engineer's reason says | prompt has words | pairs | judged | agree / tie-move / flip | engineer TIE | pairs |
|---|---|---|---|---|---|---|---|
| ORDER | compact / organised / cleaner layout | yes — 3: compact, orderly placement | 8 | 7 | 4 / 2 / 1 | 1 | p01 p02 p07 p08 p09 p10 p19 p22 |
| TRACE | 45-degree or rounded bends | yes — 3: bend at 45° or in curves rather than orthogonal jogs | 2 | 2 | 1 / 1 / 0 | 0 | p02 p09 |
| WIDTH | track width sized to the current | yes — 2: power paths wide | 1 | 1 | 0 / 0 / 1 | 0 | p03 |
| OPEN | a connection is missing | yes — 1: anything that looks unrouted | 1 | 1 | 0 / 1 / 0 | 0 | p04 |
| PLANE | signal track or gap in an inner plane | yes — 2: a solid ground return | 2 | 2 | 2 / 0 / 0 | 0 | p05 p14 |
| VIAS | unnecessary vias | yes — 3: few unnecessary vias | 1 | 1 | 0 / 1 / 0 | 0 | p12 |
| ROUTE | jagged connection to a part | yes — 3: short direct tracks | 1 | 1 | 1 / 0 / 0 | 0 | p16 |
| SAME | the two boards cannot be told apart by eye | yes — If there is no real difference, answer TIE | 2 | 2 | 2 / 0 / 0 | 2 | p15 p20 |
| POUR | ground pour as an emissions / noise measure | against — 3: A ground pour is not a merit in itself | 3 | 3 | 2 / 1 / 0 | 0 | p02 p08 p11 |
| ACCESS | debug header reachable at the board side | partly — 3: connectors on the board edge | 2 | 2 | 1 / 1 / 0 | 1 | p06 p07 |
| MECH | compact only if the housing allows it | no | 3 | 2 | 1 / 0 / 1 | 0 | p10 p19 p22 |
| DSIDE | decoupling caps on top or bottom makes no difference | no | 2 | 2 | 1 / 1 / 0 | 2 | p17 p18 |
| THIEV | copper thieving where copper is sparse | no | 1 | 1 | 1 / 0 / 0 | 0 | p11 |
| NUM | asks for EM / PDN numbers instead of, or to confirm, the artwork | no | 9 | 9 | 6 / 2 / 1 | 4 | p06 p07 p08 p11 p14 p15 p17 p18 p22 |
| pairs with every code the prompt has words for (yes) | | | | 8 | 4 / 3 / 1 | 1 | p01 p03 p04 p05 p09 p12 p16 p20 |
| pairs with at least one code the prompt lacks, or words against | | | | 11 | 7 / 3 / 1 | 4 | p02 p06 p07 p08 p11 p14 p15 p17 p18 p19 p22 |

What the per-code table shows, and does not:

- **The prompt has words for what decided most pairs.** 8 of the 19 judged pairs carry only codes
  the prompt names; the panel gives the engineer's answer on 4 of them, with the p03 flip among
  them. 11 carry at least one code the prompt lacks or contradicts; the panel gives the engineer's
  answer on 7 of them, with the p22 flip among them. Agreement is not lower where the prompt lacks
  the engineer's words (7 of 11 against 4 of 8). On this ballot the missing criteria do not explain
  the disagreement. SR-2180 found the same for the trace-geometry line: the judges used it, and
  agreement with the engineer did not move.
- **ORDER** (compact, orderly) is the engineer's most frequent deciding reason: 8 pairs, 7 judged,
  4 / 2 / 1. On 3 of the 8 (p10, p19, p22) it is conditional on the enclosure (**MECH**), which
  the stimulus does not show and the prompt does not mention.
- **POUR**: the engineer treats a ground pour as an emissions and noise measure on 3 pairs and
  asks for more fill on a board he prefers (p02). The prompt says "A ground pour is not a merit in
  itself". The panel still agrees on 2 of the 3; both are pairs with another difference (p08
  compactness, p11 the whole B.Cu pour removed).
- **DSIDE**: on 2 pairs the engineer ties because a decap on the back is as good as one on the
  front. The panel ties one (p17) and decides the other (p18).
- **TRACE**, **WIDTH**, **OPEN**, **VIAS**, **ROUTE**, **THIEV**: one or two pairs each. A row
  with n = 1 or 2 is a pair, not a rate.

### Numbers instead of artwork

Nine reasons ask for EM or PDN numbers (the engineer writes "EMS"): p06, p07, p08, p11, p14, p15,
p17, p18, p22. The count in the SR-2547 comment is right. Its wording, "say the artwork cannot settle
the pair", fits fewer than nine:

- On 4 of the 9 the engineer answers TIE and gives the missing numbers as the reason or part of it
  (p07, p15, p17, p18).
- On 5 of the 9 the engineer names a side and asks for numbers to confirm it (p06, p08, p11, p14)
  or says the numbers should decide instead of the artwork (p22).

Against the panel the 9 pairs are 6 / 2 / 1. They are every one of the 5 judged 4-layer arm pairs
(p06, p07, p08, p18, p22), 1 of the 6 two-layer arm pairs (p17) and 3 of the 8 planted pairs (p11,
p14, p15). On the 4-layer arm pairs the engineer's own position is that the drawing is not the
evidence he would decide on.

## Is the panel usable as a PCB quality oracle on fab-clean pairs, and at what density

The pre-registration answers this from the "all fab-clean arm pairs" row (8 pairs, 7 judged) and
the flips in it, not from the pooled count.

> **Not established, and not refuted, as an oracle on fab-clean pairs.** On the 7 judged fab-clean
> pairs the panel gives the engineer's answer on 4, ties 2 that the engineer decides and takes the
> opposite side on 1 (4/7 = 0.57, exact 95 % interval 0.18 to 0.90). Where the panel names a side on a
> fab-clean pair it is the engineer's side on 3 of 4; the fourth (p03) is opposite on all six
> ballots. Where the panel says TIE the engineer decides 2 of 3, so a panel TIE on a fab-clean
> pair is not evidence that the boards are equal.
>
> **By density.** Two-layer boards of about 40 footprints (rp2040_min, afe4ch): 3 agree, 2 tie-moves,
> 1 flip of 6. Four-layer, about 90 footprints (daq_node): one judged fab-clean pair (agree) and one
> unjudged (p10), so there is no answer at that density. The four near-clean 4-layer pairs are 1
> agree, 2 tie-moves, 1 flip, and on all five judged 4-layer arm pairs the engineer asks for EM or
> PDN numbers. Nothing denser than daq_node (QFN-56, 4 layers, 90 × 70 mm) was shown.
>
> **What the data supports using it for.** On pairs with a known single defect the panel never
> prefers the planted board (0 of 8; the engineer 0 of 8) and gives the engineer's answer on 6 of
> 8. With one engineer, one pass and 7 pairs, the panel's verdict on a fab-clean pair is a reading
> of craft and plane integrity that agrees with one engineer about as often as not; it is not a
> measurement of board quality at either density.

This is consistent with the decision on SR-2543 (2026-11-30): no per-PR PCB judge guard; the PCB
judge stays in use for pre-registered eval rounds, after the legality checks. Nothing here argues
for changing that decision in either direction.

## Limits

- One engineer, one pass, one orientation. The engineer's own repeat agreement is unmeasured, so
  "agrees with the engineer" has no noise floor on the human side.
- The engineer saw the views at 400 dpi with zoom; the judge saw the whole pair reduced to the
  vision limit (0.89 of that for an rp2040_min pair, 0.42 for a daq_node pair). A disagreement on a
  4-layer pair can be resolution and not judgment.
- Class rows are 1 to 7 pairs. Every interval above spans most of the unit range.
- The criterion coding is one coder, not blind.
- The first anchor was a different stimulus and prompt; the comparison is two counts side by side.

## Proposed prompt wording (a proposal; not applied)

**Measured on 2026-12-10 (SR-3115): the pre-registered adoption rule failed and the wording is not
adopted.** Tables: `experiments/authoring_ab_1792/RESULTS_PROMPT3_3115.md`. The text below is the
proposal as it was measured.

`prompts/judge_pcb.md` is unchanged by this PR. A prompt change alters the instrument: the skill
makes it a pre-registration amendment that is measured on a paid run before it is used
("When to recalibrate"). The per-criterion table above also says what to expect: agreement was no
lower on the pairs where the prompt lacks the engineer's words, so this wording is proposed to
make the prompt say what the engineer says, not on evidence that it raises agreement.

Proposed text. Each line replaces or follows the named sentence of the current prompt.

1. **EMC-driven pour** (replaces "A ground pour is not a merit in itself." in priority 3; add to
   priority 2 after "a solid ground return"):
   > a ground pour counts for what it does — an unbroken return path under the signals and less
   > radiated noise — not for its area

2. **Mechanical connector placement** (replaces "connectors on the board edge" in priority 3):
   > connectors and debug headers reachable at a board edge; which edge, and how large the board
   > is, are set by an enclosure you are not shown, so do not prefer a board for those alone

3. **Decap side** (add to priority 2 after "short returns"):
   > a decoupling cap on the back of the board under its IC is as good as one beside it on the front

4. **Legibility as a TIE reason, and numbers instead of artwork** (replaces "If there is no real
   difference, answer TIE."):
   > Answer TIE if there is no real difference, if you cannot tell the two boards apart at this
   > scale, if both are too hard to read to compare, or if the only difference is one that a
   > measurement (emissions, power-network impedance) would have to settle and the drawing cannot.
   > Say which in the reason.

Risks to measure, not assume: line 4 widens TIE, and the panel already ties 9 of these 19 pairs
against the engineer's 5; it could turn a seen defect (p11, p14, where the engineer asks for
numbers and still votes) into a TIE. Line 2 could cost the connector-off-the-edge detection in
SR-3031. Nothing in the wording addresses either flip: p03 is a weighting between two criteria the
prompt already names, and p22 is decided by the fab veto.

### What measuring it costs

At the skill's rates for a PCB pair at the round gate (three judges, both orders): about $0.17 on
the stack, about $0.52 for a 4-layer pair with `--tiles`. These are estimates from those rates,
not quotes; every run carries `--max-usd`.

| step | pairs × judges × orders | ballots | about |
|---|---|---|---|
| p10 under the current prompt (closes the unjudged pair) | 1 × 3 × 2 | 6 | $0.17 |
| this ballot's 20 real pairs + 4 identical controls under the proposed prompt, stack | 24 × 3 × 2 | 144 | $4.08 |
| minimum | | 150 | **$4.25** |
| optional: the 47 planted pairs under the proposed prompt (30 two-layer on the stack, 17 four-layer with tiles), to check that no detection in SR-3031 is lost | 30 × 3 × 2 + 17 × 3 × 2 | 282 | $5.10 + $8.84 = $13.94 |

The current-prompt ballots for 19 of the 20 real pairs are committed, so the comparison is new
against old on the same pairs, scored by `score_ballot.py --natural-ballots / --planted-ballots`.
A rule for "adopt" has to be written before the run (for example: no control off TIE, no planted
pair lost, agree not lower than 11 of 19, flips not above 2). Follow-up: SR-3115.

## Addendum: p10 judged (SR-3115, 2026-12-10)

p10 was bought under the current prompt (sha256 `27472b91…`, the one on every ballot above) on the
panel stack: three judges, both orders, 6 ballots, $0.17. Ballots:
`experiments/authoring_ab_1792/judging/prompt3_3115/ballots/p10_current/`. The pair was composed
for this purchase (`compose_pairs.py --seed 3115`) and, as SR-3115 specified, judged alone, without
identical controls of its own. `pairs.json` is the pre-registered list and still records p10 as
unjudged, so `score_ballot.py` and `criteria_table.py` still leave it out; the rows here come from
`judging/prompt3_3115/score_3115.py`.

The panel prefers the round 5 Fable build, the engineer's answer: Sonnet and Fable in both orders,
Opus split by order (5 of 6 ballots). All three judges give compactness as the reason where they
prefer it, which is the engineer's reason too ("compact is more preferred IF there isn't a
mechanical housing constraint").

The rows that change, with p10 counted (agree / tie-move / flip):

| pairs | n | panel | opus | sonnet | fable | panel agree |
|---|---|---|---|---|---|---|
| fab-clean, 4-layer | 2 | 2 / 0 / 0 | 1 / 1 / 0 | 2 / 0 / 0 | 2 / 0 / 0 | 2/2 = 1.00 [0.16, 1.00] |
| all fab-clean arm pairs | 8 | 5 / 2 / 1 | 5 / 1 / 2 | 3 / 3 / 2 | 5 / 2 / 1 | 5/8 = 0.62 [0.24, 0.91] |
| all arm pairs | 12 | 6 / 4 / 2 | 5 / 4 / 3 | 3 / 6 / 3 | 8 / 2 / 2 | 6/12 = 0.50 [0.21, 0.79] |
| ALL (controls excluded) | 20 | 12 / 6 / 2 | 13 / 4 / 3 | 8 / 9 / 3 | 14 / 4 / 2 | 12/20 = 0.60 [0.36, 0.81] |
| pooled, first + ALL | 33 | 18 / 12 / 3 | 18 / 11 / 4 | 14 / 15 / 4 | 21 / 9 / 3 | 18/33 = 0.55 [0.36, 0.72] |

The fab-clean row is now 8 of 8 judged: the panel gives the engineer's answer on 5, ties 2 the
engineer decides, and is opposite on 1. Where the panel names a side on a fab-clean pair it is the
engineer's side on 4 of 5. At daq_node's density there are two judged fab-clean pairs and both
agree; two pairs are not an answer at that density. The oracle paragraph above stands as written.

## Files

| | |
|---|---|
| `reasons_coded.json` | the engineer's answer and reason per pair, with criterion codes (no times) |
| `criteria_table.py` | the coding table and the per-criterion agreement, from the repo alone |
| `score_ballot.py` | the pre-registered scorer; needs the answers file outside the repo |

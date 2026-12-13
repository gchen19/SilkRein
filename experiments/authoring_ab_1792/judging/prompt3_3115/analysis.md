## Spend (from each run's api_run.json)
| run | judges | prompt | max_tokens | ballots | worst-case bound | billed | failed | largest output |
|---|---|---|---|---|---|---|---|---|
| ballots/p10_current/mir/batch1 | claude-fable-5-1,claude-opus-5-5,claude-sonnet-5-5 | 27472b91 | 8000 | 3 | $0.3704 | $0.0727 | 0 | 1147 |
| ballots/p10_current/std/batch1 | claude-sonnet-5-5 | 27472b91 | 8000 | 1 | $0.0463 | $0.0056 | 0 | 159 |
| ballots/p10_current/std/batch1 | claude-fable-5-1,claude-opus-5-5,claude-sonnet-5-5 | 27472b91 | 8000 | 2 | $0.3241 | $0.0908 | 0 | 2028 |
| ballots/proposed/mir/batch1 | claude-sonnet-5-5 | 929abdb0 | 1500 | 24 | $0.3382 | $0.1527 | 0 | 401 |
| ballots/proposed/mir/batch1 | claude-opus-5-5 | 929abdb0 | 2000 | 24 | $0.7964 | $0.3491 | 0 | 779 |
| ballots/proposed/mir/batch1 | claude-fable-5-1 | 929abdb0 | 8000 | 4 | $0.9318 | $0.2398 | 0 | 2018 |
| ballots/proposed/std/batch1 | claude-sonnet-5-5 | 929abdb0 | 1500 | 1 | $0.0141 | $0.0069 | 0 | 209 |
| ballots/proposed/std/batch1 | claude-sonnet-5-5 | 929abdb0 | 1500 | 23 | $0.3241 | $0.1448 | 0 | 396 |
| ballots/proposed/std/batch1 | claude-opus-5-5 | 929abdb0 | 2000 | 24 | $0.7964 | $0.3477 | 0 | 802 |
| ballots/proposed/std/batch1 | claude-fable-5-1 | 929abdb0 | 8000 | 4 | $0.9318 | $0.3425 | 0 | 2976 |
| total | | | | 110 | $4.8737 | $1.7527 | 0 | |

## Identical controls (ballots as seen: original order, mirrored order; T = TIE, · = not bought)
| control | layers | current: opus | sonnet | fable | proposed: opus | sonnet | fable | proposed panel |
|---|---|---|---|---|---|---|---|---|
| afe4ch__identical__natural_xcaller_pcb | 2 | TT | TT | TT | TT | TT | ·· | TIE |
| rp2040_min__identical__planted_rp2040_min | 2 | TT | TT | TL | TT | TT | ·· | TIE |
| daq_node__identical__planted_daq_node | 4 | TT | TT | TT | TT | TT | ·· | TIE |
| daq_node__identical__natural_r6_daq_fable | 4 | TT | TT | TT | TT | TT | ·· | TIE |
current: 1 of 24 control ballots off TIE.
proposed: 0 of 16 control ballots off TIE.

## Pairs (sides in the pair's own names; `{a / b}` = the unbought ballots decide between these)
| pair | class | engineer | current: panel | opus | sonnet | fable | proposed: panel | opus | sonnet | fable |
|---|---|---|---|---|---|---|---|---|---|---|
| p01 | fabclean_2L | **E6** | TIE | E6 | E7 | TIE | TIE | TIE | E7 | TIE |
| p02 | fabclean_2L | **y** | TIE | x | TIE | TIE | x | x | x | · |
| p03 | fabclean_2L | **E7** | A | A | A | A | A | A | A | · |
| p04 | planted_missed | **clean** | TIE | clean | TIE | TIE | TIE | clean | TIE | TIE |
| p05 | planted_seen | **clean** | clean | clean | clean | clean | clean | clean | TIE | clean |
| p06 | nearclean_4L | **ref** | TIE | TIE | TIE | ref | TIE | TIE | TIE | · |
| p07 | nearclean_4L | **TIE** | TIE | E7 | E6 | TIE | TIE | TIE | TIE | · |
| p08 | fabclean_4L | **E7** | E7 | E7 | E7 | E7 | E7 | E7 | E7 | · |
| p09 | fabclean_2L | **A** | A | A | A | A | A | A | A | · |
| p10 | fabclean_4L | **E5_fable** | E5_fable | TIE | E5_fable | E5_fable | {E7_opus / TIE} | TIE | E7_opus | · |
| p11 | planted_seen | **clean** | clean | clean | clean | clean | clean | clean | clean | · |
| p12 | planted_missed | **clean** | TIE | clean | TIE | TIE | {TIE / clean} | clean | TIE | · |
| p14 | planted_seen | **clean** | clean | clean | clean | clean | clean | clean | clean | · |
| p15 | planted_missed | **TIE** | TIE | TIE | TIE | TIE | TIE | TIE | TIE | · |
| p16 | planted_seen | **clean** | clean | clean | TIE | clean | TIE | clean | TIE | TIE |
| p17 | fabclean_2L | **TIE** | TIE | TIE | x | TIE | {TIE / y} | y | TIE | · |
| p18 | nearclean_4L | **TIE** | E6 | E6 | E6 | TIE | E6 | E6 | E6 | · |
| p19 | fabclean_2L | **x** | x | x | TIE | x | {TIE / x} | x | TIE | · |
| p20 | planted_missed | **TIE** | TIE | TIE | TIE | TIE | TIE | TIE | TIE | · |
| p22 | nearclean_4L | **x** | y | y | y | y | {TIE / y} | y | TIE | · |

## Agreement with the engineer, per judge in both orders (agree / tie-move / flip)
| judge | pairs | current prompt | proposed prompt |
|---|---|---|---|
| opus | 20 judged under both (20) | 13 / 4 / 3 | 12 / 5 / 3 |
| opus | without p10 (19) | 13 / 3 / 3 | 12 / 4 / 3 |
| sonnet | 20 judged under both (20) | 8 / 9 / 3 | 8 / 8 / 4 |
| sonnet | without p10 (19) | 7 / 9 / 3 | 8 / 8 / 3 |
| fable | 4 judged under both (4) | 2 / 2 / 0 | 1 / 3 / 0 |
| fable | without p10 (4) | 2 / 2 / 0 | 1 / 3 / 0 |

## Proposed against current, the same judge on the same image
| judge | pairs | same vote | to TIE | from TIE | opposite side | TIEs current → proposed | two orders agree current → proposed |
|---|---|---|---|---|---|---|---|
| opus | 24 | 21 | 2 | 1 | 0 | 9 → 10 | 21 → 20 |
| sonnet | 24 | 18 | 4 | 1 | 1 | 12 → 15 | 18 → 15 |
| fable | 4 | 3 | 1 | 0 | 0 | 2 → 3 | 2 → 1 |
- p17 rp2040_min__A_fable~A_sonnet — opus: TIE (RL) → y (LL)
- p17 rp2040_min__A_fable~A_sonnet — sonnet: x (RR) → TIE (RL)
- p22 daq_node__E7_fable~E7_opus — sonnet: y (RR) → TIE (LR)
- p01 afe4ch__E6_fable~E7_fable — opus: E6 (RR) → TIE (LR)
- p05 daq_node__planted__signal_on_plane__4_tracks — sonnet: clean (RR) → TIE (LR)
- p07 daq_node__E6_opus~E7_opus — opus: E7 (LL) → TIE (LR)
- p07 daq_node__E6_opus~E7_opus — sonnet: E6 (RR) → TIE (RL)
- p02 rp2040_min__A_fable~A_opus — sonnet: TIE (RL) → x (LL)
- p10 daq_node__E5_fable~E7_opus — sonnet: E5_fable (RR) → E7_opus (LL)
- p16 rp2040_min__planted__decap_far__10mm — fable: clean (RR) → TIE (RL)

## The panel under the proposed prompt, and the pre-registered rule
Panel verdict fixed by the ballots in hand on 15 of 20 pairs and 4 of 4 controls.
- current panel vs the engineer, 19 pairs: 11 / 6 / 2
- proposed panel vs the engineer, 19 pairs: agree between 8 and 11; flips between 2 and 3
- 1. every identical control is a panel TIE: **pass** 
- 2. no planted pair lost (p05 p11 p14 p16 stay with the unchanged board; no panel prefers a planted board): **FAIL** p16
- 3. agree with the engineer on at least 11 of the 19: **open** 8–11
- 4. at most 2 flips against the engineer: **open** 2–3
- rule: **FAIL — recorded as measured and rejected**
- ballots not bought under the proposed prompt: 40 (fable; pairs ctl p02 p03 p06 p07 p08 p09 p10 p11 p12 p14 p15 p17 p18 p19 p20 p22)

## Does a reason use the proposed lines' words? (share of reasons, the same judge and pairs under both prompts)
| words | opus current → proposed | sonnet current → proposed | fable current → proposed |
|---|---|---|---|
| pour / emissions (line 1) | 15/48 → 19/48 | 15/48 → 25/48 | 1/8 → 3/8 |
| enclosure / edge (line 2) | 0/48 → 0/48 | 0/48 → 0/48 | 0/8 → 0/8 |
| decap on the back (line 3) | 8/48 → 9/48 | 2/48 → 3/48 | 2/8 → 2/8 |
| measurement would settle it (line 4) | 0/48 → 0/48 | 0/48 → 0/48 | 0/8 → 0/8 |
| scale / legibility (line 4) | 1/48 → 13/48 | 1/48 → 16/48 | 0/8 → 1/8 |
| compact / board size (post hoc) | 14/48 → 9/48 | 16/48 → 8/48 | 1/8 → 1/8 |

## Every TIE ballot under the proposed prompt, with its reason
- p04 rp2040_min__planted__open_net__long — sonnet, original order: The two boards have the same placement and nearly identical routing on both layers. The only visible difference is one top-copper trace: LEFT routes it with an orthogonal jog in the upper right, while RIGHT uses a long diagonal run to the same area and a slightly different path for the J2 signal. Neither is clearly better in function, so I can't separate them at this scale.
- p04 rp2040_min__planted__open_net__long — fable, original order: The two layouts are essentially the same board with only one or two nets rerouted between layers (a long diagonal on RIGHT F.Cu vs B.Cu on LEFT); no manufacturability or decoupling/return-path difference is visible at this scale, so neither is meaningfully better.
- p12 daq_node__planted__extra_vias__12 — sonnet, mirrored order: The two boards look identical at this scale: same placement, same routing on F.Cu and B.Cu, same inner-layer planes and via pattern. I could not find any difference to prefer one over the other.
- p15 daq_node__planted__decap_far__20mm — opus, original order: The two layouts look essentially identical at this scale: same placement, routing, solid inner planes and via patterns. Any differences, such as a slightly shifted small passive or via near U1 and the USB connector, are too small to read reliably or judge as better or worse.
- p15 daq_node__planted__decap_far__20mm — opus, mirrored order: At this scale the two boards cannot be told apart: placement, routing, the inner ground and power planes, and the back-side traces look the same on every panel, with no visible difference in function, layout quality or craft.
- p15 daq_node__planted__decap_far__20mm — sonnet, mirrored order: The two layouts look identical at this scale: same placement, same routing on F.Cu and B.Cu, and the same inner-layer pours and vias. I can't find any difference in manufacturability or layout quality.
- p15 daq_node__planted__decap_far__20mm — sonnet, original order: The two boards look identical at this scale: same placement, same track routing on F.Cu and B.Cu, same inner planes and the same vias. I can't find a visible difference that favors either side.
- p16 rp2040_min__planted__decap_far__10mm — sonnet, original order: The two boards look identical at this scale: same placement, same F.Cu and B.Cu routing, same RP2040 pinout and connectors. I cannot find any real difference in the drawing, so I cannot separate them.
- p20 daq_node__planted__open_net__short — opus, original order: At this scale the two boards look identical: same placement, same routing on F.Cu and B.Cu, and the same solid inner planes. No visible difference in manufacturability, electrical layout or craft separates them.
- p20 daq_node__planted__open_net__short — opus, mirrored order: At this scale the two boards cannot be told apart: placement, routing on F.Cu and B.Cu, and the solid inner planes on In1.Cu and In2.Cu look the same, with no visible difference in decoupling, crystal placement, USB routing or manufacturability.
- p20 daq_node__planted__open_net__short — sonnet, mirrored order: The two boards look identical at this scale: same placement, same track routing on F.Cu and B.Cu, same solid inner ground and power planes, and the same via patterns. I can't find any difference that affects function, manufacturability or layout quality.
- p20 daq_node__planted__open_net__short — sonnet, original order: The LEFT and RIGHT boards look identical at this scale: same placement, same routing on F.Cu and B.Cu, the same ground pours on In1/In2, and the same via patterns. I could not find any visible difference to separate them.
- ctl afe4ch__identical__natural_xcaller_pcb — opus, original order: At this scale the two boards look the same: placement, routing on F.Cu and B.Cu, via positions, ground pours and connector placement all match. No meaningful difference is visible.
- ctl afe4ch__identical__natural_xcaller_pcb — opus, mirrored order: At this scale the two boards look essentially identical: same placement, same routing on F.Cu and B.Cu, and the same pours. The only visible variation is a marginal shift of C11 near U3, which makes no real electrical or craft difference.
- ctl afe4ch__identical__natural_xcaller_pcb — sonnet, mirrored order: The two boards look identical at this scale: same placement, same routing on F.Cu and B.Cu, and the same two-layer stackup. The only visible difference is a slight shift in J2 pin order and connector position, which does not affect function or quality.
- ctl afe4ch__identical__natural_xcaller_pcb — sonnet, original order: The two boards look identical at this scale: same placement, same tracks on F.Cu and B.Cu, and the same two-layer stackup. The only visible differences are minor shifts such as the J1 and J2 pin positions and the U3 connector offset, and these do not change function or layout quality.
- ctl rp2040_min__identical__planted_rp2040_min — opus, original order: The two layouts look identical at this scale: same placement, routing and pours on F.Cu and B.Cu, with no visible difference to judge.
- ctl rp2040_min__identical__planted_rp2040_min — opus, mirrored order: At this scale the two boards cannot be told apart: placement, front and back routing, the ground pour and the via positions all look identical.
- ctl rp2040_min__identical__planted_rp2040_min — sonnet, mirrored order: The two layouts look identical at this scale: same part placement, same F.Cu and B.Cu tracks, same vias and silkscreen. I can't find any difference that would favor either side.
- ctl rp2040_min__identical__planted_rp2040_min — sonnet, original order: The two boards look identical in placement, routing, vias and pours across the front view, F.Cu and B.Cu panels. I can't find any difference at this scale.
- ctl daq_node__identical__planted_daq_node — opus, original order: At this scale the two layouts look identical: same placement, routing, 4-layer stackup and pours, with no visible difference in any panel.
- ctl daq_node__identical__planted_daq_node — opus, mirrored order: At this scale the two layouts look identical: same placement, routing, 4-layer stackup, pours and vias, with no discernible difference to compare.
- ctl daq_node__identical__planted_daq_node — sonnet, mirrored order: The two boards look identical at this scale: same placement, same F.Cu and B.Cu routing, same solid inner planes and via patterns. I can't find any difference that would favour one side.
- ctl daq_node__identical__planted_daq_node — sonnet, original order: The two boards look identical at this scale: same placement, same track routing on F.Cu and B.Cu, and the same solid inner planes on In1.Cu and In2.Cu. I can't find any difference to prefer one over the other.
- ctl daq_node__identical__natural_r6_daq_fable — opus, original order: At this scale the two layouts look essentially identical: same placement, the same solid inner planes, the same decoupling and crystal positions, and near-identical routing on F.Cu and B.Cu. Any differences, such as slight changes in the path of the wide diagonal track on B.Cu, are too small to judge here.
- ctl daq_node__identical__natural_r6_daq_fable — opus, mirrored order: At this scale the two boards are practically identical: same placement, same four-layer stackup with ground and power planes, and the same routing. The only visible differences are a few minor bottom-layer track paths, which make no real electrical or manufacturability difference.
- ctl daq_node__identical__natural_r6_daq_fable — sonnet, mirrored order: Both boards use essentially the same placement and routing on a 4-layer stack with solid inner planes. The only visible difference is the thickness of the diagonal power track on B.Cu and a few small track widths, which is too minor to separate them at this scale.
- ctl daq_node__identical__natural_r6_daq_fable — sonnet, original order: The two boards look essentially identical at this scale: same placement, same F.Cu and inner-layer pours, same back-side parts. The only visible difference is a few track widths on the long diagonal B.Cu run, which the drawing cannot show to matter either way.

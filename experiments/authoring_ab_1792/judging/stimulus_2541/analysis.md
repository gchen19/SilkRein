=== r6_daq_fable
ref vs E6_fable: ref wins 0, ties 1, E6_fable wins 1 (of 2 scored pairs; judges j1, j2, j3, 2 ballots per judge per pair)
controls (4): panel false preferences 0; per judge j1 0, j2 0, j3 0
- b1_pair_01 daq_node__A_fable CONTROL: panel TIE [j1=TT j2=TT j3=TT]
- b1_pair_02 daq_node__E5_fable CONTROL: panel TIE [j1=TT j2=TT j3=TT]
- b1_pair_03 daq_node__E5_fable CONTROL: panel TIE [j1=TT j2=TT j3=TT]
- b1_pair_04 daq_node__E5_fable E6_fable vs ref: panel TIE [j1=LR j2=LR j3=RR] — Both boards look routed and buildable. LEFT is more compact: decoupling caps sit on the back directly under the MCU, and its supply sections
- b1_pair_05 daq_node__A_fable CONTROL: panel TIE [j1=TT j2=TT j3=TT]
- b1_pair_06 daq_node__A_fable ref vs E6_fable: panel E6_fable [j1=RR j2=RL j3=RR] — RIGHT has solid inner-layer planes giving a real ground and power return, a compact layout, and 45° routing. LEFT's inner layers are empty a
judge_report exit=0
=== r7_primary_pcb
E7 vs A: E7 wins 3, ties 3, A wins 3 (of 9 scored pairs; judges j1, j2, j3, 2 ballots per judge per pair)
controls (4): panel false preferences 0; per judge j1 0, j2 0, j3 0
- b1_pair_01 afe4ch__opus A vs E7: panel A [j1=LL j2=LL j3=LL] — LEFT has an orderly, compact placement with a solid ground pour, wide power tracks and a clean regulator section. RIGHT's routing is tangled
- b1_pair_02 daq_node__fable E7 vs A: panel E7 [j1=LL j2=LL j3=LL] — LEFT is a compact board with a solid ground plane on In1 and tight placement around the MCU. RIGHT's inner layers carry no plane or tracks, 
- b1_pair_03 rp2040_min__opus CONTROL: panel TIE [j1=TT j2=TT j3=TT]
- b1_pair_04 afe4ch__sonnet CONTROL: panel TIE [j1=TT j2=TT j3=TT]
- b1_pair_05 daq_node__opus A vs E7: panel E7 [j1=RR j2=RR j3=RR] — RIGHT uses its inner layers as solid reference planes and has a compact, orderly placement with 45° routing. LEFT's inner layers are essenti
- b1_pair_06 daq_node__sonnet E7 vs A: panel E7 [j1=LL j2=LL j3=LL] — LEFT has solid inner ground and power planes that the many vias tie into, giving a proper return path. RIGHT's inner layers are empty apart 
- b1_pair_07 rp2040_min__fable E7 vs A: panel A [j1=RR j2=RR j3=RR] — RIGHT has an orderly, compact layout: the USB-C sits on the board edge, the headers run along the edges, decoupling caps are clustered near 
- b1_pair_08 daq_node__fable CONTROL: panel TIE [j1=TT j2=TT j3=TR]
- b1_pair_09 afe4ch__fable E7 vs A: panel A [j1=RR j2=RR j3=RR] — RIGHT has an orderly, symmetric placement with readable silkscreen, edge connectors and a stitched ground pour. LEFT is crowded, with overla
- b1_pair_10 rp2040_min__sonnet E7 vs A: panel TIE [j1=LL j2=RL j3=RR] — Both boards look complete, but LEFT places the crystal and decoupling caps tight around the RP2040 and routes with direct 45° tracks. RIGHT 
- b1_pair_11 rp2040_min__opus A vs E7: panel TIE [j1=LR j2=LL j3=LR] — LEFT's placement and fanout are orderly, with readable silkscreen and the USB connector on the board edge. RIGHT is crammed, with overlappin
- b1_pair_12 daq_node__sonnet CONTROL: panel TIE [j1=TT j2=TT j3=LT]
- b1_pair_13 afe4ch__sonnet A vs E7: panel TIE [j1=LL j2=RL j3=RL] — LEFT is orderly and symmetric, with connectors on the board edges, clean routing on both layers and a ground pour. RIGHT has crowded, overla
judge_report exit=0
=== r7_secondary_pcb
E7 vs E6: E7 wins 2, ties 6, E6 wins 1 (of 9 scored pairs; judges j1, j2, j3, 2 ballots per judge per pair)
controls (4): panel false preferences 0; per judge j1 0, j2 0, j3 0
- b1_pair_01 daq_node__fable CONTROL: panel TIE [j1=TT j2=TT j3=TT]
- b1_pair_02 rp2040_min__sonnet E6 vs E7: panel E7 [j1=RR j2=LL j3=RR] — LEFT appears largely unrouted: most GPIO header pins have no tracks and the parts are spread out with long, meandering connections. RIGHT fa
- b1_pair_03 rp2040_min__opus E7 vs E6: panel E7 [j1=LL j2=LL j3=LL] — RIGHT has odd thick diagonal copper blobs near C8 on both F.Cu and B.Cu that run over nearby pads and look like shorts or malformed tracks, 
- b1_pair_04 afe4ch__opus CONTROL: panel TIE [j1=TT j2=TT j3=TT]
- b1_pair_05 rp2040_min__fable E6 vs E7: panel TIE [j1=LR j2=RR j3=RL] — LEFT is a more compact, orderly layout: the crystal, decoupling caps and regulator sit close to the MCU and the USB path is short. RIGHT sca
- b1_pair_06 afe4ch__sonnet CONTROL: panel TIE [j1=TT j2=TT j3=TT]
- b1_pair_07 daq_node__opus E7 vs E6: panel TIE [j1=LL j2=RR j3=RL] — LEFT has an orderly, functionally grouped layout, with the analog section kept apart from the MCU and wide power tracks. RIGHT packs parts s
- b1_pair_08 daq_node__sonnet E7 vs E6: panel TIE [j1=RL j2=LR j3=RL] — LEFT's F.Cu has several thin tracks that stop mid-board and look unfinished, and its routing is a tangle of long crossing diagonals. RIGHT a
- b1_pair_09 rp2040_min__fable CONTROL: panel TIE [j1=TT j2=TT j3=TT]
- b1_pair_10 afe4ch__sonnet E6 vs E7: panel TIE [j1=LL j2=RL j3=RR] — RIGHT packs the parts so tightly that silkscreen labels and footprints appear to collide, which risks overlaps and makes the board hard to r
- b1_pair_11 daq_node__fable E7 vs E6: panel E6 [j1=RR j2=RR j3=RL] — RIGHT puts its MCU decoupling caps on the back, directly under U1, and keeps solid ground and power planes on the inner layers. Its routing 
- b1_pair_12 afe4ch__opus E7 vs E6: panel TIE [j1=RL j2=RL j3=LR] — RIGHT is more compact and orderly, with both connectors on the board edges, mostly top-side routing and a nearly uncut bottom ground plane. 
- b1_pair_13 afe4ch__fable E7 vs E6: panel TIE [j1=RR j2=LL j3=RL] — Neither side shows a clear unrouted net or short. RIGHT is the more compact and orderly layout, with shorter, more direct tracks around the 
judge_report exit=0
=== xcaller_pcb
y vs x: y wins 4, ties 5, x wins 6 (of 15 scored pairs; judges j1, j2, j3, 2 ballots per judge per pair)
controls (4): panel false preferences 0; per judge j1 0, j2 0, j3 0
- b1_pair_01 rp2040_min__E7~fable~sonnet CONTROL: panel TIE [j1=TT j2=TT j3=TT]
- b1_pair_02 rp2040_min__E7~opus~sonnet x vs y: panel TIE [j1=LR j2=RL j3=LL] — Both boards look routed and buildable, so the call rests on craft. LEFT is more compact and orderly: USB sits on the board edge and the regu
- b1_pair_03 daq_node__E7~opus~sonnet y vs x: panel x [j1=RR j2=RR j3=RR] — Both boards look complete. RIGHT is more compact and orderly, with its headers on the board edges and shorter fanout from the MCU. LEFT spra
- b1_pair_04 afe4ch__E7~fable~sonnet y vs x: panel x [j1=RR j2=RR j3=RL] — Neither board shows an obvious unrouted, shorted or overlapping fault. RIGHT is more compact and orderly: the op-amp and ADC are arranged sy
- b1_pair_05 afe4ch__E7~opus~sonnet x vs y: panel x [j1=LL j2=LL j3=LL] — LEFT spreads the parts in an orderly, compact way with readable silkscreen and direct routing. RIGHT crams its parts into a congested centra
- b1_pair_06 rp2040_min__E7~fable~opus y vs x: panel y [j1=LL j2=LL j3=LL] — Neither side shows an obvious unrouted, shorted or overlapping fault, so this comes down to layout quality. LEFT clusters the support parts 
- b1_pair_07 rp2040_min__E7~opus~sonnet CONTROL: panel TIE [j1=TT j2=TT j3=TL]
- b1_pair_08 afe4ch__E7~fable~opus y vs x: panel TIE [j1=LL j2=RL j3=RL] — RIGHT packs the passives and diodes around U1 so tightly that footprints and silkscreen overlap, which looks unbuildable and is unreadable. 
- b1_pair_09 daq_node__E7~fable~sonnet x vs y: panel x [j1=LL j2=RL j3=LL] — LEFT has compact, orderly placement with short routing around the MCU and decoupling close to it. RIGHT spreads parts across a much larger b
- b1_pair_10 afe4ch__A~fable~opus y vs x: panel TIE [j1=RR j2=RL j3=RL] — Neither board shows an obvious unrouted or shorted net. RIGHT is more compact and orderly: the op-amp and its input networks sit symmetrical
- b1_pair_11 rp2040_min__A~fable~sonnet y vs x: panel TIE [j1=RL j2=RR j3=LR] — Both boards look routed and buildable. RIGHT keeps the decoupling caps, crystal and regulator caps close to the RP2040 on the front side and
- b1_pair_12 afe4ch__A~opus~sonnet CONTROL: panel TIE [j1=TT j2=TT j3=TT]
- b1_pair_13 rp2040_min__A~opus~sonnet x vs y: panel y [j1=RR j2=RR j3=LL] — LEFT's bottom layer has many isolated vias with no pour or track, so ground looks unrouted and there is no solid return. RIGHT has ground po
- b1_pair_14 afe4ch__A~fable~sonnet x vs y: panel x [j1=LL j2=LL j3=LL] — LEFT is compact and fully routed, with the op-amp, its passives and the regulator grouped tightly and short tracks. RIGHT spreads the parts 
- b1_pair_15 daq_node__E7~fable~opus x vs y: panel y [j1=RR j2=RR j3=RR] — RIGHT has cleaner functional grouping, with the analog section isolated and the USB and power parts near their edge connectors. It keeps sol
- b1_pair_16 afe4ch__A~opus~sonnet x vs y: panel x [j1=LL j2=RL j3=LL] — LEFT is compact and orderly, with short routing, decoupling placed near U1/U2 and a tidy regulator area. RIGHT routes long, looping orthogon
- b1_pair_17 rp2040_min__A~fable~opus x vs y: panel TIE [j1=LL j2=LR j3=LR] — RIGHT has no ground pour, and its B.Cu shows many isolated vias that connect to nothing, which points to an incomplete ground. Its silkscree
- b1_pair_18 rp2040_min__E7~fable~sonnet y vs x: panel y [j1=LL j2=RR j3=LL] — Both boards look routed and buildable. LEFT has the tighter placement around the MCU, a USB connector at the board edge with a short path to
- b1_pair_19 rp2040_min__A~fable~opus CONTROL: panel TIE [j1=TT j2=TT j3=TR]
judge_report exit=0

=== old stimulus (composite only) vs new (panel stack)
| new set | circuit | arms | old panel [ballots] | new panel [ballots] | moved |
|---|---|---|---|---|---|
| r6_daq_fable | daq_node | A_fable vs E6_fable | TIE [j1=A/E6 j2=A/E6 j3=A/E6] | E6_fable [j1=E6/E6 j2=E6/A j3=E6/E6] | from TIE |
| r6_daq_fable | daq_node | E5_fable vs E6_fable | E5_fable [j1=E5/E5 j2=E6/E5 j3=E5/E5] | TIE [j1=E6/E5 j2=E6/E5 j3=E5/E5] | to TIE |
| r7_primary_pcb | afe4ch | A_fable vs E7_fable | A_fable [j1=A/A j2=A/A j3=A/A] | A_fable [j1=A/A j2=A/A j3=A/A] |  |
| r7_primary_pcb | afe4ch | A_opus vs E7_opus | A_opus [j1=A/A j2=E7/A j3=A/A] | A_opus [j1=A/A j2=A/A j3=A/A] |  |
| r7_primary_pcb | afe4ch | A_sonnet vs E7_sonnet | A_sonnet [j1=A/A j2=E7/E7 j3=A/A] | TIE [j1=A/A j2=E7/A j3=E7/A] | to TIE |
| r7_primary_pcb | daq_node | A_fable vs E7_fable | E7_fable [j1=E7/E7 j2=E7/E7 j3=E7/E7] | E7_fable [j1=E7/E7 j2=E7/E7 j3=E7/E7] |  |
| r7_primary_pcb | daq_node | A_opus vs E7_opus | E7_opus [j1=E7/E7 j2=A/A j3=E7/E7] | E7_opus [j1=E7/E7 j2=E7/E7 j3=E7/E7] |  |
| r7_primary_pcb | daq_node | A_sonnet vs E7_sonnet | A_sonnet [j1=E7/A j2=A/A j3=A/A] | E7_sonnet [j1=E7/E7 j2=E7/E7 j3=E7/E7] | opposite |
| r7_primary_pcb | rp2040_min | A_fable vs E7_fable | A_fable [j1=A/A j2=A/A j3=A/A] | A_fable [j1=A/A j2=A/A j3=A/A] |  |
| r7_primary_pcb | rp2040_min | A_opus vs E7_opus | A_opus [j1=A/A j2=A/A j3=A/A] | TIE [j1=A/E7 j2=A/A j3=A/E7] | to TIE |
| r7_primary_pcb | rp2040_min | A_sonnet vs E7_sonnet | A_sonnet [j1=A/A j2=A/A j3=A/A] | TIE [j1=E7/E7 j2=A/E7 j3=A/A] | to TIE |
| r7_secondary_pcb | afe4ch | E6_fable vs E7_fable | E7_fable [j1=E6/E6 j2=E7/E7 j3=E7/E7] | TIE [j1=E6/E6 j2=E7/E7 j3=E6/E7] | to TIE |
| r7_secondary_pcb | afe4ch | E6_opus vs E7_opus | E7_opus [j1=E7/E7 j2=E7/E7 j3=E7/E7] | TIE [j1=E6/E7 j2=E6/E7 j3=E7/E6] | to TIE |
| r7_secondary_pcb | afe4ch | E6_sonnet vs E7_sonnet | E6_sonnet [j1=E6/E6 j2=E6/E6 j3=E6/E6] | TIE [j1=E6/E6 j2=E7/E6 j3=E7/E7] | to TIE |
| r7_secondary_pcb | daq_node | E6_fable vs E7_fable | E7_fable [j1=E7/E7 j2=E7/E7 j3=E6/E7] | E6_fable [j1=E6/E6 j2=E6/E6 j3=E6/E7] | opposite |
| r7_secondary_pcb | daq_node | E6_opus vs E7_opus | E6_opus [j1=E7/E6 j2=E6/E6 j3=E6/E6] | TIE [j1=E7/E7 j2=E6/E6 j3=E6/E7] | to TIE |
| r7_secondary_pcb | daq_node | E6_sonnet vs E7_sonnet | E6_sonnet [j1=E6/E6 j2=E6/E6 j3=E6/E6] | TIE [j1=E6/E7 j2=E7/E6 j3=E6/E7] | to TIE |
| r7_secondary_pcb | rp2040_min | E6_fable vs E7_fable | E7_fable [j1=E7/E7 j2=E7/E7 j3=E7/E6] | TIE [j1=E6/E7 j2=E7/E7 j3=E7/E6] | to TIE |
| r7_secondary_pcb | rp2040_min | E6_opus vs E7_opus | E7_opus [j1=E7/E7 j2=E7/E7 j3=E7/E7] | E7_opus [j1=E7/E7 j2=E7/E7 j3=E7/E7] |  |
| r7_secondary_pcb | rp2040_min | E6_sonnet vs E7_sonnet | E7_sonnet [j1=E7/E7 j2=E6/E6 j3=E7/E7] | E7_sonnet [j1=E7/E7 j2=E6/E6 j3=E7/E7] |  |
| xcaller_pcb | afe4ch | A_fable vs A_opus | A_fable [j1=fable/fable j2=fable/opus j3=fable/fable] | TIE [j1=fable/fable j2=fable/opus j3=fable/opus] | to TIE |
| xcaller_pcb | afe4ch | A_fable vs A_sonnet | A_fable [j1=fable/fable j2=fable/fable j3=fable/fable] | A_fable [j1=fable/fable j2=fable/fable j3=fable/fable] |  |
| xcaller_pcb | afe4ch | A_opus vs A_sonnet | A_opus [j1=opus/opus j2=opus/opus j3=opus/opus] | A_opus [j1=opus/opus j2=sonnet/opus j3=opus/opus] |  |
| xcaller_pcb | afe4ch | E7_fable vs E7_opus | E7_opus [j1=opus/opus j2=opus/opus j3=fable/opus] | TIE [j1=opus/opus j2=fable/opus j3=fable/opus] | to TIE |
| xcaller_pcb | afe4ch | E7_fable vs E7_sonnet | E7_fable [j1=fable/fable j2=fable/fable j3=fable/sonnet] | E7_fable [j1=fable/fable j2=fable/fable j3=fable/sonnet] |  |
| xcaller_pcb | afe4ch | E7_opus vs E7_sonnet | E7_opus [j1=opus/opus j2=opus/opus j3=opus/opus] | E7_opus [j1=opus/opus j2=opus/opus j3=opus/opus] |  |
| xcaller_pcb | daq_node | E7_fable vs E7_opus | E7_opus [j1=opus/opus j2=opus/opus j3=opus/fable] | E7_opus [j1=opus/opus j2=opus/opus j3=opus/opus] |  |
| xcaller_pcb | daq_node | E7_fable vs E7_sonnet | E7_fable [j1=fable/fable j2=fable/fable j3=fable/fable] | E7_fable [j1=fable/fable j2=sonnet/fable j3=fable/fable] |  |
| xcaller_pcb | daq_node | E7_opus vs E7_sonnet | E7_opus [j1=opus/sonnet j2=opus/opus j3=opus/opus] | E7_opus [j1=opus/opus j2=opus/opus j3=opus/opus] |  |
| xcaller_pcb | rp2040_min | A_fable vs A_opus | A_fable [j1=fable/fable j2=opus/opus j3=fable/fable] | TIE [j1=fable/fable j2=fable/opus j3=fable/opus] | to TIE |
| xcaller_pcb | rp2040_min | A_fable vs A_sonnet | TIE [j1=sonnet/sonnet j2=fable/sonnet j3=sonnet/fable] | TIE [j1=fable/sonnet j2=fable/fable j3=sonnet/fable] |  |
| xcaller_pcb | rp2040_min | A_opus vs A_sonnet | TIE [j1=sonnet/sonnet j2=opus/opus j3=opus/sonnet] | A_sonnet [j1=sonnet/sonnet j2=sonnet/sonnet j3=opus/opus] | from TIE |
| xcaller_pcb | rp2040_min | E7_fable vs E7_opus | TIE [j1=opus/fable j2=fable/fable j3=opus/opus] | E7_opus [j1=opus/opus j2=opus/opus j3=opus/opus] | from TIE |
| xcaller_pcb | rp2040_min | E7_fable vs E7_sonnet | TIE [j1=fable/fable j2=sonnet/fable j3=sonnet/sonnet] | E7_sonnet [j1=sonnet/sonnet j2=fable/fable j3=sonnet/sonnet] | from TIE |
| xcaller_pcb | rp2040_min | E7_opus vs E7_sonnet | TIE [j1=opus/opus j2=sonnet/opus j3=sonnet/opus] | TIE [j1=opus/sonnet j2=sonnet/opus j3=opus/opus] |  |

35 pairs judged under both stimuli: 16 same, 19 moved (13 to TIE, 4 from TIE, 2 opposite)
old controls (31): panel false preferences 0; per judge j1 0, j2 0, j3 0
new controls (16): panel false preferences 0; per judge j1 0, j2 0, j3 0

=== harness/analyze_r7.py with the PCB roots swapped for the re-judged ones (schematic roots as recorded)
## Controls (pixel-identical)
- 16 controls; per-judge false preferences {'j1': 0, 'j2': 0, 'j3': 0}; panel false preferences per pairs root {'primary_sch': 0, 'r7_primary_pcb': 0, 'secondary_sch': 0, 'r7_secondary_pcb': 0}

## Q1 — the SR-1852 gate: E7 vs the same caller's A
- cells: 14 (pre-registered: 14); E7 beats A: 0; E7 ties or beats A: 1; gate (>= 7 ties-or-beats): NOT MET
| caller | circuit | schematic | PCB |
|---|---|---|---|
| fable | rp2040_min | A [E7 0 / A 3 / tie 0; j1=RR j2=RR j3=RR] | A [E7 0 / A 3 / tie 0; j1=RR j2=RR j3=RR] |
| fable | afe4ch | A [E7 0 / A 3 / tie 0; j1=RR j2=RR j3=RR] | A [E7 0 / A 3 / tie 0; j1=RR j2=RR j3=RR] |
| fable | daq_node | A [E7 0 / A 3 / tie 0; j1=RR j2=RR j3=RR] | A (veto; judges E7) [E7 3 / A 0 / tie 0; j1=LL j2=LL j3=LL] |
| opus | rp2040_min | A [E7 0 / A 3 / tie 0; j1=RR j2=RR j3=RR] | TIE [E7 0 / A 1 / tie 2; j1=LR j2=LL j3=LR] |
| opus | afe4ch | A [E7 0 / A 3 / tie 0; j1=LL j2=LL j3=LL] | A [E7 0 / A 3 / tie 0; j1=LL j2=LL j3=LL] |
| sonnet | rp2040_min | A [E7 0 / A 3 / tie 0; j1=LL j2=LL j3=LL] | A (veto; judges TIE) [E7 1 / A 1 / tie 1; j1=LL j2=RL j3=RR] |
| sonnet | afe4ch | A [E7 0 / A 3 / tie 0; j1=LL j2=LL j3=LL] | A (veto; judges TIE) [E7 0 / A 1 / tie 2; j1=LL j2=RL j3=RL] |
- TIE cell: opus rp2040_min pcb [j1=LR j2=LL j3=LR]

### daq_node cross-caller (E7_opus / E7_sonnet vs Fable's A; not in the gate)
- sonnet daq_node schematic: A [E7 0 / A 3 / tie 0; j1=LL j2=LL j3=LL]
- opus daq_node schematic: A [E7 0 / A 3 / tie 0; j1=RR j2=RR j3=RR]
- opus daq_node pcb: E7 [E7 3 / A 0 / tie 0; j1=RR j2=RR j3=RR]
- sonnet daq_node pcb: A (veto; judges E7) [E7 3 / A 0 / tie 0; j1=LL j2=LL j3=LL]

## Q2 — direction: E7 vs the same caller's E6
- schematic: E7 wins 2, ties 2, E6 wins 5 of 9; majority of decided pairs: E6
- pcb: E7 wins 4, ties 3, E6 wins 2 of 9; majority of decided pairs: E7
- all: E7 wins 6, ties 5, E6 wins 7 of 18; majority of decided pairs: E6
| caller | circuit | schematic | PCB |
|---|---|---|---|
| fable | rp2040_min | TIE [E7 0 / E6 0 / tie 3; j1=LR j2=RL j3=LR] | E7 (veto; judges TIE) [E7 1 / E6 0 / tie 2; j1=LR j2=RR j3=RL] |
| fable | afe4ch | E6 [E7 0 / E6 2 / tie 1; j1=LL j2=RL j3=LL] | TIE [E7 1 / E6 1 / tie 1; j1=RR j2=LL j3=RL] |
| fable | daq_node | E6 [E7 0 / E6 3 / tie 0; j1=LL j2=LL j3=LL] | E6 [E7 0 / E6 2 / tie 1; j1=RR j2=RR j3=RL] |
| opus | rp2040_min | TIE [E7 0 / E6 1 / tie 2; j1=LR j2=RL j3=RR] | E7 [E7 3 / E6 0 / tie 0; j1=LL j2=LL j3=LL] |
| opus | afe4ch | E6 [E7 0 / E6 2 / tie 1; j1=LL j2=RL j3=LL] | TIE [E7 0 / E6 0 / tie 3; j1=RL j2=RL j3=LR] |
| opus | daq_node | E7 [E7 2 / E6 0 / tie 1; j1=RR j2=LR j3=RR] | E7 (veto; judges TIE) [E7 1 / E6 1 / tie 1; j1=LL j2=RR j3=RL] |
| sonnet | rp2040_min | E6 [E7 0 / E6 2 / tie 1; j1=LL j2=RL j3=LL] | E7 [E7 2 / E6 1 / tie 0; j1=RR j2=LL j3=RR] |
| sonnet | afe4ch | E7 [E7 2 / E6 0 / tie 1; j1=LL j2=RL j3=LL] | E6 (veto; judges TIE) [E7 1 / E6 1 / tie 1; j1=LL j2=RL j3=RR] |
| sonnet | daq_node | E6 [E7 0 / E6 3 / tie 0; j1=RR j2=RR j3=RR] | TIE [E7 0 / E6 0 / tie 3; j1=RL j2=LR j3=RL] |

## Q3 — objective metrics (harness/evaluate.py)
| circuit | caller | arm | netlist exact | ERC err | DRC err | unconnected | parity | fab-clean | lex nospec |
|---|---|---|---|---|---|---|---|---|---|
| rp2040_min | fable | E7 | True | 0 | 0 | 0 | 0 | yes | [0, 5, 97, 62] |
| rp2040_min | fable | E6 | True | 0 | 0 | 3 | 0 | no | [0, 4, 84, 76] |
| rp2040_min | fable | A | True | 0 | 0 | 0 | 0 | yes | [6, 2, 100, 8] |
| rp2040_min | opus | E7 | True | 0 | 0 | 0 | 0 | yes | [1, 3, 96, 82] |
| rp2040_min | opus | E6 | True | 0 | 0 | 3 | 131 | no | [1, 0, 84, 55] |
| rp2040_min | opus | A | True | 0 | 0 | 0 | 0 | yes | [8, 0, 79, 51] |
| rp2040_min | sonnet | E7 | True | 0 | 0 | 10 | 0 | no | [0, 13, 99, 126] |
| rp2040_min | sonnet | E6 | True | 0 | 1 | 43 | 0 | no | [3, 13, 96, 90] |
| rp2040_min | sonnet | A | True | 0 | 0 | 0 | 0 | yes | [1, 5, 87, 49] |
| afe4ch | fable | E7 | True | 0 | 0 | 0 | 0 | yes | [0, 1, 36, 21] |
| afe4ch | fable | E6 | True | 0 | 0 | 0 | 0 | yes | [0, 1, 43, 20] |
| afe4ch | fable | A | True | 0 | 0 | 0 | 0 | yes | [0, 0, 24, 21] |
| afe4ch | opus | E7 | True | 0 | 0 | 0 | 0 | yes | [0, 0, 39, 14] |
| afe4ch | opus | E6 | True | 0 | 0 | 0 | 0 | yes | [0, 0, 39, 16] |
| afe4ch | opus | A | True | 0 | 0 | 0 | 0 | yes | [0, 0, 20, 4] |
| afe4ch | sonnet | E7 | True | 0 | 3 | 0 | 0 | no | [0, 4, 40, 43] |
| afe4ch | sonnet | E6 | True | 0 | 0 | 0 | 0 | yes | [0, 12, 43, 53] |
| afe4ch | sonnet | A | True | 0 | 0 | 0 | 0 | yes | [0, 0, 39, 5] |
| daq_node | fable | E7 | True | 0 | 0 | 2 | 0 | no | [1, 6, 132, 160] |
| daq_node | fable | E6 | True | 0 | 0 | 4 | 0 | no | [1, 11, 159, 111] |
| daq_node | fable | A | True | 0 | 0 | 0 | 0 | yes | [6, 2, 144, 5] |
| daq_node | opus | E7 | True | 0 | 0 | 0 | 0 | yes | [2, 7, 126, 100] |
| daq_node | opus | E6 | True | 0 | 0 | 1 | 0 | no | [1, 20, 161, 145] |
| daq_node | opus | A | True | 0 | 0 | 0 | 0 | yes | [6, 2, 144, 5] |
| daq_node | sonnet | E7 | False | 1 | 795 | 3 | 3 | no | [102, 174, 358, 160] |
| daq_node | sonnet | E6 | True | 0 | 0 | 1 | 0 | no | [9, 13, 144, 137] |
| daq_node | sonnet | A | True | 0 | 0 | 0 | 0 | yes | [6, 2, 144, 5] |
- fab-clean E7 boards: 5 of 9 (round 6: 3 of 9)

## Judging cost: $7.53 (api_run.json totals over every run given)

## Every scored pair
- primary_sch b1_pair_02 fable afe4ch schematic E7 vs A: A [E7 0 / A 3 / tie 0; j1=RR j2=RR j3=RR] — LEFT has many overlapping texts (J1 net labels colliding with AIN2_RAW, R/C references and values tangled on the op-amps, labels sitting on wires) and ambiguous
- primary_sch b1_pair_03 sonnet daq_node schematic A vs E7: A [E7 0 / A 3 / tie 0; j1=LL j2=LL j3=LL] — LEFT is organised into labelled functional blocks with clean local wiring. RIGHT has long diagonal wires crossing the sheet, overlapping labels and parts, and s
- primary_sch b1_pair_05 opus afe4ch schematic A vs E7: A [E7 0 / A 3 / tie 0; j1=LL j2=LL j3=LL] — LEFT is cleanly organised into four identical, labelled channel blocks plus separate ADC, pull-up, supply and LDO sections, with text placed clear of parts and 
- primary_sch b1_pair_06 fable rp2040_min schematic E7 vs A: A [E7 0 / A 3 / tie 0; j1=RR j2=RR j3=RR] — LEFT has many overlapping labels (USB_CONN_DP text collisions at U4, +3V3 labels stacked at the top of U1, LED_PWR/R10 text overlap, values floating far from th
- primary_sch b1_pair_07 fable daq_node schematic E7 vs A: A [E7 0 / A 3 / tie 0; j1=RR j2=RR j3=RR] — LEFT has crowded, overlapping labels and many wires crossing near the MCU and op-amps, which makes the connectivity hard to trust. RIGHT is organised into clear
- primary_sch b1_pair_09 opus daq_node schematic E7 vs A: A [E7 0 / A 3 / tie 0; j1=RR j2=RR j3=RR] — RIGHT groups the circuit into labeled functional blocks (buck, USB-C, LDO, analog front end, MCU, headers, debug) with cleaner spacing. LEFT has crowded, overla
- primary_sch b1_pair_10 sonnet rp2040_min schematic A vs E7: A [E7 0 / A 3 / tie 0; j1=LL j2=LL j3=LL] — LEFT lays the design out in labelled functional blocks with clean net labels and readable text. RIGHT has many overlapping labels (GPIO labels stacked on top of
- primary_sch b1_pair_11 sonnet afe4ch schematic A vs E7: A [E7 0 / A 3 / tie 0; j1=LL j2=LL j3=LL] — RIGHT has many overlapping labels: the BAT54S text runs into diode bodies, R18/R19/R20 values and labels collide, and the FB, AIN_F and 100nF text crowds the re
- primary_sch b1_pair_12 opus rp2040_min schematic E7 vs A: A [E7 0 / A 3 / tie 0; j1=RR j2=RR j3=RR] — LEFT has many overlapping texts, among them the +3V3/+1V1 labels colliding near the U1 supply pins, RUN text over a wire, and the CC resistor labels crowded tog
- r7_primary_pcb b1_pair_01 opus afe4ch pcb A vs E7: A [E7 0 / A 3 / tie 0; j1=LL j2=LL j3=LL] — LEFT has an orderly, compact placement with a solid ground pour, wide power tracks and a clean regulator section. RIGHT's routing is tangled and crisscrossing, 
- r7_primary_pcb b1_pair_02 fable daq_node pcb E7 vs A: A (veto; judges E7) [E7 3 / A 0 / tie 0; j1=LL j2=LL j3=LL] — LEFT is a compact board with a solid ground plane on In1 and tight placement around the MCU. RIGHT's inner layers carry no plane or tracks, only via rings, so i
- r7_primary_pcb b1_pair_05 opus daq_node pcb A vs E7: E7 [E7 3 / A 0 / tie 0; j1=RR j2=RR j3=RR] — RIGHT uses its inner layers as solid reference planes and has a compact, orderly placement with 45° routing. LEFT's inner layers are essentially empty, so it ha
- r7_primary_pcb b1_pair_06 sonnet daq_node pcb E7 vs A: A (veto; judges E7) [E7 3 / A 0 / tie 0; j1=LL j2=LL j3=LL] — LEFT has solid inner ground and power planes that the many vias tie into, giving a proper return path. RIGHT's inner layers are empty apart from via pads, so it
- r7_primary_pcb b1_pair_07 fable rp2040_min pcb E7 vs A: A [E7 0 / A 3 / tie 0; j1=RR j2=RR j3=RR] — RIGHT has an orderly, compact layout: the USB-C sits on the board edge, the headers run along the edges, decoupling caps are clustered near the MCU, and there a
- r7_primary_pcb b1_pair_09 fable afe4ch pcb E7 vs A: A [E7 0 / A 3 / tie 0; j1=RR j2=RR j3=RR] — RIGHT has an orderly, symmetric placement with readable silkscreen, edge connectors and a stitched ground pour. LEFT is crowded, with overlapping parts and silk
- r7_primary_pcb b1_pair_10 sonnet rp2040_min pcb E7 vs A: A (veto; judges TIE) [E7 1 / A 1 / tie 1; j1=LL j2=RL j3=RR] — Both boards look complete, but LEFT places the crystal and decoupling caps tight around the RP2040 and routes with direct 45° tracks. RIGHT puts its decoupling 
- r7_primary_pcb b1_pair_11 opus rp2040_min pcb A vs E7: TIE [E7 0 / A 1 / tie 2; j1=LR j2=LL j3=LR] — LEFT's placement and fanout are orderly, with readable silkscreen and the USB connector on the board edge. RIGHT is crammed, with overlapping labels, many cross
- r7_primary_pcb b1_pair_13 sonnet afe4ch pcb A vs E7: A (veto; judges TIE) [E7 0 / A 1 / tie 2; j1=LL j2=RL j3=RL] — LEFT is orderly and symmetric, with connectors on the board edges, clean routing on both layers and a ground pour. RIGHT has crowded, overlapping silkscreen lab
- secondary_sch b1_pair_01 fable rp2040_min schematic E6 vs E7: TIE [E7 0 / E6 0 / tie 3; j1=LR j2=RL j3=LR] — Both drawings have overlapping text. RIGHT is worse: the USB_CONN_DP labels pile up at U4, text collides around R9/R10 and the LEDs, the RUN and +3V3 labels sta
- secondary_sch b1_pair_02 opus afe4ch schematic E6 vs E7: E6 [E7 0 / E6 2 / tie 1; j1=LL j2=RL j3=LL] — LEFT lays out the four channels with clear spacing and readable labels. RIGHT is cramped: values such as 100nF collide with R3/R7/R11 text, R13 and C7 values st
- secondary_sch b1_pair_03 sonnet daq_node schematic E7 vs E6: E6 [E7 0 / E6 3 / tie 0; j1=RR j2=RR j3=RR] — LEFT has long diagonal wires sweeping across the sheet, overlapping text around the USB, buck and protection diodes, and scattered analog parts. RIGHT groups th
- secondary_sch b1_pair_05 opus daq_node schematic E6 vs E7: E7 [E7 2 / E6 0 / tie 1; j1=RR j2=LR j3=RR] — LEFT has many overlapping labels and wires crossing text: GPIO labels pile onto the J3 pins, the R4/R5 and USB area is crowded, and net names sit inside the op-
- secondary_sch b1_pair_06 fable daq_node schematic E6 vs E7: E6 [E7 0 / E6 3 / tie 0; j1=LL j2=LL j3=LL] — LEFT has a clear block layout: power at the top, MCU in the middle, analog front-end channels in neat rows at the right, with readable spacing. RIGHT crams part
- secondary_sch b1_pair_08 opus rp2040_min schematic E7 vs E6: TIE [E7 0 / E6 1 / tie 2; j1=LR j2=RL j3=RR] — Both drawings have flaws, but RIGHT has more text collisions: capacitor values run into neighbouring caps, the regulator's +3V3 labels overlap, RUN/R4 overlap, 
- secondary_sch b1_pair_09 sonnet rp2040_min schematic E6 vs E7: E6 [E7 0 / E6 2 / tie 1; j1=LL j2=RL j3=LL] — RIGHT has more overlapping and illegible text, including the pile of labels on U4, the CC1/CC2 labels on the 5.1k values, the R4/R5 area and the stacked GPIO la
- secondary_sch b1_pair_11 sonnet afe4ch schematic E7 vs E6: E7 [E7 2 / E6 0 / tie 1; j1=LL j2=RL j3=LL] — RIGHT has more overlapping text and ambiguous connections: the R18/R19/R20/SDA/+5V cluster at J2 is jammed together, labels such as AIN1_RAW/AIN2_RAW at J1 coll
- secondary_sch b1_pair_12 fable afe4ch schematic E6 vs E7: E6 [E7 0 / E6 2 / tie 1; j1=LL j2=RL j3=LL] — RIGHT is cramped and has many text collisions: J1's AIN2_RAW pin text runs into a net label, several resistor values sit on their resistor bodies, R17 and the 1
- r7_secondary_pcb b1_pair_02 sonnet rp2040_min pcb E6 vs E7: E7 [E7 2 / E6 1 / tie 0; j1=RR j2=LL j3=RR] — LEFT appears largely unrouted: most GPIO header pins have no tracks and the parts are spread out with long, meandering connections. RIGHT fans out nearly every 
- r7_secondary_pcb b1_pair_03 opus rp2040_min pcb E7 vs E6: E7 [E7 3 / E6 0 / tie 0; j1=LL j2=LL j3=LL] — RIGHT has odd thick diagonal copper blobs near C8 on both F.Cu and B.Cu that run over nearby pads and look like shorts or malformed tracks, and its core is cram
- r7_secondary_pcb b1_pair_05 fable rp2040_min pcb E6 vs E7: E7 (veto; judges TIE) [E7 1 / E6 0 / tie 2; j1=LR j2=RR j3=RL] — LEFT is a more compact, orderly layout: the crystal, decoupling caps and regulator sit close to the MCU and the USB path is short. RIGHT scatters parts over a l
- r7_secondary_pcb b1_pair_07 opus daq_node pcb E7 vs E6: E7 (veto; judges TIE) [E7 1 / E6 1 / tie 1; j1=LL j2=RR j3=RL] — LEFT has an orderly, functionally grouped layout, with the analog section kept apart from the MCU and wide power tracks. RIGHT packs parts so tightly that silks
- r7_secondary_pcb b1_pair_08 sonnet daq_node pcb E7 vs E6: TIE [E7 0 / E6 0 / tie 3; j1=RL j2=LR j3=RL] — LEFT's F.Cu has several thin tracks that stop mid-board and look unfinished, and its routing is a tangle of long crossing diagonals. RIGHT appears fully routed 
- r7_secondary_pcb b1_pair_10 sonnet afe4ch pcb E6 vs E7: E6 (veto; judges TIE) [E7 1 / E6 1 / tie 1; j1=LL j2=RL j3=RR] — RIGHT packs the parts so tightly that silkscreen labels and footprints appear to collide, which risks overlaps and makes the board hard to read. LEFT is sprawli
- r7_secondary_pcb b1_pair_11 fable daq_node pcb E7 vs E6: E6 [E7 0 / E6 2 / tie 1; j1=RR j2=RR j3=RL] — RIGHT puts its MCU decoupling caps on the back, directly under U1, and keeps solid ground and power planes on the inner layers. Its routing is tidier, with bund
- r7_secondary_pcb b1_pair_12 opus afe4ch pcb E7 vs E6: TIE [E7 0 / E6 0 / tie 3; j1=RL j2=RL j3=LR] — RIGHT is more compact and orderly, with both connectors on the board edges, mostly top-side routing and a nearly uncut bottom ground plane. LEFT is sprawling, h
- r7_secondary_pcb b1_pair_13 fable afe4ch pcb E7 vs E6: TIE [E7 1 / E6 1 / tie 1; j1=RR j2=LL j3=RL] — Neither side shows a clear unrouted net or short. RIGHT is the more compact and orderly layout, with shorter, more direct tracks around the MCP6004 and both con

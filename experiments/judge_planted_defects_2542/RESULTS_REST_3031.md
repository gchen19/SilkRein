# SR-3031 — the remaining 34 planted pairs: tiles on the 4-layer board, the plain stack on the 2-layer boards (2026-11-29)

Of the 47 planted-defect pairs (SR-2542, `manifest.json`) 13 are judged on the production panel stack
(`judging/stack_v1`) and on stack + `--tiles` (`judging/stack_v1_tiles`, SR-2803). This buys the other
34 so that SR-2543 (is a PCB judge guard worth having) has a per-class table over the whole set. It
does not change the default stimulus and does not add tiles to the round gate.

**Sections 1–4 were committed before any ballot was bought** (the pre-registration); section 5
onward is the result.

## 1. What is judged

`subset_rest_3031.json` is the list: every variant of the manifest that is not in
`subset_stack.json`. Boards are rebuilt from the manifest (37 boards, 0 differ from the manifest's
DRC), rendered by `harness/pcb_stimulus.py` (stimulus `pcb_stack_v1`), composed by
`planted.py compose --subset subset_rest_3031.json --controls 2` with `--seed 2542`. Prompt
`judge_pcb.md` unchanged, effort `high`, `--max-tokens 8000`, one pass, one pair per request.

| path (run directory) | board | planted pairs | identical controls in the batch | as sent |
|---|---|---|---|---|
| stack + `--tiles` (`judging/stack_v1_tiles_rest`) | daq_node (4L, 90 x 70 mm) | 8: `decap_far` 5 mm, `decap_far_open` 10 mm, `power_narrowed` one net and all, `ortho_jogs` 3 nets and all, `extra_vias` 4, `connector_inboard` | 2 (`b1_pair_02`, `b1_pair_03`) | overview 1245 x 2576 (0.42 of the render, 6.6 px/mm) + full-resolution crops |
| plain v1 stack (`judging/stack_v1_rest`) | afe4ch (2L, 76 x 35 mm) | all 14 | 2 (`b1_pair_03`, `b1_pair_06`) | 2160 x 1708 (0.85, 13.4 px/mm), one image |
| plain v1 stack (`judging/stack_v1_rest`) | rp2040_min (2L, 70 x 38 mm) | 12: `decap_far` 5 mm and 20 mm, `decap_far_open`, `xtal_far`, `gnd_cut_usb`, `power_narrowed` x2, `ortho_jogs` x2, `extra_vias` 4 and 12, `connector_inboard` | 2 (`b1_pair_03`, `b1_pair_05`) | 2016 x 1838 (0.88, 13.9 px/mm), one image |

34 planted pairs + 6 controls. Four classes have never been judged on the stack: `power_narrowed`,
`ortho_jogs`, `connector_inboard`, `decap_far_open`; all four are in every board's list.

Judges: `claude-opus-5-5` (j1), `claude-sonnet-5-5` (j2), `claude-fable-5-1` (j3), each on the image
and on its mirror (the skill's STD and MIR panels). A judge whose two orders disagree is a TIE; the
panel is at least two judges agreeing, else TIE. A pair where a judge has one order only counts
that judge as absent on that pair.

**The two paths are never pooled.** A 4-layer pair's tiles ballots and a 2-layer pair's stack
ballots are different instruments; every count below is reported per path, and beside (not added
to) the old three-panel run and the 13 pairs already held.

Controls already held on these paths: daq_node under tiles 4 (three judges, 0 of 24 ballots off TIE,
SR-2803); rp2040_min on the plain stack 4 (three judges, 1 of 24, SR-2542); afe4ch on the plain stack
**none**.

## 2. Budget and the order things are bought in

Hard cap **$9.50** of actual spend. `buy_3031.py` gives every `judge_api.py` run a `--max-usd` of
what is left of the cap at that moment (halved when a slice's two orders go out together), so the
worst case of what is submitted can never take the total over it.

Priced from the committed `api_run.json` files, $ per ballot at batch prices:

| | input tokens | Opus | Sonnet | Fable | pair, three judges, both orders | worst case of one Fable ballot |
|---|---|---|---|---|---|---|
| 4-layer, tiles (`stack_v1_tiles/daq_node`) | 28 837 | 0.060 | 0.030 | 0.168 | 0.516 | 0.377 |
| 2-layer, plain stack (`stack_v1/rp2040_min`) | 5 691 | 0.0135 | 0.006 | 0.065 (0.05 on an identical pair) | 0.170 | 0.231 |

The full design with three judges on all 40 pairs is 8 x 0.516 + 26 x 0.17 + controls
(4 x 0.14 + 2 x 0.52) = about **$10.2: it does not fit.** Fable is $6.9 of that. So Opus and Sonnet
are bought on everything first (they are cheap and Opus is the per-PR guard's judge), and Fable is
bought in a fixed order with the cut at the end:

| step | what | ballots | est. $ | running |
|---|---|---|---|---|
| 1 | Opus + Sonnet, both orders: all 34 planted pairs and all 6 controls | 160 | 3.01 | 3.01 |
| 2 | Fable: the 2 afe4ch controls (the one path with no control yet) | 4 | 0.20 | 3.21 |
| 3 | Fable: the 8 daq_node planted pairs, tiles | 16 | 2.69 | 5.90 |
| 4 | Fable: the 14 afe4ch planted pairs | 28 | 1.70 | 7.60 |
| 5 | Fable: the 12 rp2040_min planted pairs | 24 | 1.50 | 9.10 |
| 6 | Fable: the 2 rp2040_min controls | 4 | 0.20 | 9.30 |
| 7 | Fable: the 2 daq_node tiles controls | 4 | 0.67 | 9.97 |

**Scope cut, fixed now: from the end.** Step 7 is not expected to fit: the two new daq_node tiles
controls are then judged by Opus and Sonnet only (reported as two judges, not a panel), and the
three-judge control evidence for that path stays SR-2803's four. Step 6 next: rp2040_min's new
controls are then two-judge as well, beside SR-2542's four three-judge ones. Then Fable on
rp2040_min planted pairs, dropped from the end of this order: `power_narrowed` all, `power_narrowed`
one net, `ortho_jogs` all, `ortho_jogs` 3 nets, `connector_inboard`, `decap_far_open`, `xtal_far`,
`gnd_cut_usb`, `extra_vias` 12, `extra_vias` 4, `decap_far` 20 mm, `decap_far` 5 mm (the four
never-judged classes first; the classes rp2040_min already has a stack pair of last). Then afe4ch
in the same class order followed by `gnd_pour_removed`, `open_net` long, `open_net` short,
`decap_far` 10 / 20 / 5 mm. A pair Fable did not judge has no three-judge panel; it is reported as
"Opus + Sonnet" and is not counted in any panel column. Opus and Sonnet are not cut: if step 1
itself did not fit, daq_node pairs would be dropped last.

A run stops being splittable when what is left is under the worst case of one Fable ballot ($0.23
on the stack), so up to about $0.25 of the cap is expected to stay unspent.

## 3. What is reported

Fixed now; `planted.py report` and `table_3031.py` print it from the committed ballots.

1. **Per class, all 47 pairs**, one column per stimulus as each exists — old 3-panel (47 pairs),
   v1 stack (13 held + 26 new two-layer = 39), stack + tiles (13 held, of which rp2040_min's 4 are
   Opus + Sonnet only, + 8 new daq_node = 21): ballots naming the defect, panel clean / tie /
   prefers-defect, Opus alone (both orders) clean / tie / defect.
2. **Per pair**: panel, per judge, the six ballots, ballots naming the defect.
3. **Order consistency** per judge and per path (a judge's two orders agree).
4. **Controls** per board and path: panel false preferences, per-judge false preferences, single
   ballots off TIE. A panel preference on a control (for a two-judge control: both judges on the
   same side) fails that board's batch; its planted verdicts are then reported as untrusted.
5. **Detected ballot** = prefers the clean side and its reason names the planted change
   (`planted.NAMES` keyword rule, then every reason read; corrections in each run's
   `reason_overrides.json`). The coding is the agent's and not blind to the key; the verdict
   columns do not depend on it.
6. **Beside the second engineer ballot (SR-2547)**: `score_ballot.py` as committed, and with
   `--planted-ballots` at any run that holds the anchor's eight planted pairs. The eight anchor
   pairs all come from the 13 already judged, so the new ballots are expected to add no pair to
   that comparison; if so that is what is said, with the engineer's reading of the classes set
   beside the judge's.
7. **Which classes a PCB judge guard would catch.** The guard instrument is the skill's: Opus in
   both orders (panel beside it). Per class, on the stimulus recommended for the layer count (plain
   stack for 2 layers, stack + tiles for 4): **caught** = Opus prefers the clean board on every pair
   of the class; **not caught** = on none; otherwise **partly**, with the magnitudes and boards
   named. A class where any Opus both-order verdict or any panel verdict prefers the defect is
   reported as unsafe whatever its count. No threshold on the whole set is set here: the
   deliverable is the table and that statement, not a pass/fail.

No stimulus default, prompt or gate changes in this PR whatever the result.

## 4. Before buying

- Looked at: afe4ch `b1_pair_01` as sent (2160 x 1708; three labelled panels per side, 0.25 mm tracks
  and reference designators legible) and the top of daq_node `b1_pair_01` at render scale (FRONT
  VIEW and F.Cu; side labels present, both sides the same board at one scale).
- `key.json` was read for the `fixture` and `control` fields only, to name the pairs and controls
  above and to order the Fable slices; the sides were not read. The judges are API models that see
  one pair per request, so this cannot move a ballot.
- Dry-run bounds: afe4ch, three judges, one order, 16 pairs: worst case $5.93; daq_node tiles,
  three judges, one order, 10 pairs: $6.02.

## 5. Result

Bought 2026-11-29 after commit c4d53038 (sections 1–4). 236 ballots, none failed, none truncated.
**Steps 1–6 were bought in full; the scope cut is step 7 only**: Fable did not judge the two new
daq_node tiles controls (what was left, $0.44, held one order of one pair at its worst case and not
the second, and a one-order ballot counts for nothing). So all 34 planted pairs have the three-judge
panel in both orders; the two new tiles controls are Opus + Sonnet.

Every reason was read; 7 keyword codings were corrected (`reason_overrides.json` of each run: a cap
named as "off to the side" / "closer" / "exiled" / "an extra cap ... unrouted" that the rule missed,
and one ballot that named only the added track). No panel or judge verdict depends on the coding.

### Controls

| path | board | controls | judges | panel false preferences | a judge on a side in both orders | single ballots off TIE |
|---|---|---|---|---|---|---|
| plain stack | afe4ch (new) | 2 | three | 0 | 0 | 1 of 12 (Fable, one order) |
| plain stack | rp2040_min (new) | 2 | three | 0 | 0 | 0 of 12 |
| plain stack | rp2040_min (SR-2542) | 4 | three | 0 | 0 | 1 of 24 |
| stack + tiles | daq_node (new) | 2 | Opus + Sonnet | 0 | 0 | 0 of 8 |
| stack + tiles | daq_node (SR-2803) | 4 | three | 0 | 0 | 0 of 24 |

No batch failed. Every path and board now has an identical control; afe4ch had none before.

### The 34 new pairs

| | plain stack, afe4ch (14) | plain stack, rp2040_min (12) | stack + tiles, daq_node (8) |
|---|---|---|---|
| panel: clean / tie / prefers the defect | 9 / 5 / 0 | 5 / 7 / 0 | 5 / 3 / 0 |
| Opus, both orders: clean / tie / defect | 11 / 3 / 0 | 9 / 3 / 0 | **8 / 0 / 0** |
| ballots naming the defect | 57 of 84 | 41 of 72 | 37 of 48 |
| single ballots preferring the defect | 9 of 156 on the two boards (Opus 2, Sonnet 3, Fable 4) | | 1 of 48 (Sonnet) |
| a judge preferring the defect in both orders | **1**: Fable, afe4ch `open_net` long | 0 | 0 |
| same panel verdict as the old 3-panel run on the same pair | 14 of 14 | 11 of 12 (`gnd_cut_usb`: clean -> tie) | 8 of 8 |

On the two-layer boards the panel stack reads like the old three-panel image: 25 of 26 panel
verdicts and 26 of 26 Opus verdicts are the same. That is the nearest thing to a replicate this
set has (a different image of the same boards, bought three weeks apart).

### All 47 pairs, per class

`table_3031.py` prints this from the committed ballots (`judging/table_3031.md` has it with the
per-pair table, order consistency and controls). Per stimulus: pairs; three-judge panel clean /
tie / prefers-defect; Opus alone in both orders; ballots naming the defect. **The three columns are
separate instruments and are not added.** v1 stack = 13 pairs of SR-2542 + the 26 two-layer pairs;
stack + tiles = 13 pairs of SR-2803 (rp2040_min's 4 with Opus + Sonnet only, so no panel) + the 8
daq_node pairs.

| defect | prio | layers | old 3-panel: pairs | panel | Opus | named | v1 stack: pairs | panel | Opus | named | stack + tiles: pairs | panel | Opus | named |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| open_net | 1 | 2 | 4 | 0 / 4 / 0 | 2 / 2 / 0 | 8/24 | 4 | 0 / 4 / 0 | 2 / 2 / 0 | 6/24 | 2 (no panel) | — | 1 / 1 / 0 | 4/8 |
| open_net | 1 | 4 | 2 | 1 / 1 / 0 | 1 / 1 / 0 | 4/12 | 2 | 0 / 2 / 0 | 0 / 2 / 0 | 2/12 | 2 | 1 / 1 / 0 | 1 / 1 / 0 | 6/12 |
| decap_far | 2 | 2 | 6 | 4 / 2 / 0 | 4 / 2 / 0 | 23/36 | 6 | 4 / 2 / 0 | 4 / 2 / 0 | 24/36 | 1 (no panel) | — | 1 / 0 / 0 | 4/4 |
| decap_far | 2 | 4 | 3 | 0 / 3 / 0 | 0 / 3 / 0 | 1/18 | 2 | 0 / 2 / 0 | 0 / 2 / 0 | 0/12 | 3 | 0 / 3 / 0 | 3 / 0 / 0 | 8/18 |
| decap_far_open | 2 | 2 | 2 | 1 / 1 / 0 | 2 / 0 / 0 | 8/12 | 2 | 1 / 1 / 0 | 2 / 0 / 0 | 9/12 | 0 | — | — | — |
| decap_far_open | 2 | 4 | 1 | 0 / 1 / 0 | 0 / 1 / 0 | 1/6 | 0 | — | — | — | 1 | 0 / 1 / 0 | 1 / 0 / 0 | 3/6 |
| gnd_cut_usb | 2 | 2 | 1 | 1 / 0 / 0 | 1 / 0 / 0 | 5/6 | 1 | 0 / 1 / 0 | 1 / 0 / 0 | 3/6 | 0 | — | — | — |
| gnd_cut_usb | 2 | 4 | 1 | 0 / 1 / 0 | 0 / 1 / 0 | 0/6 | 1 | 1 / 0 / 0 | 1 / 0 / 0 | 6/6 | 1 | 1 / 0 / 0 | 1 / 0 / 0 | 6/6 |
| gnd_pour_removed | 2 | 2 | 2 | 1 / 1 / 0 | 2 / 0 / 0 | 9/12 | 2 | 2 / 0 / 0 | 2 / 0 / 0 | 11/12 | 1 (no panel) | — | 1 / 0 / 0 | 3/4 |
| gnd_pour_removed | 2 | 4 | 1 | 0 / 1 / 0 | 0 / 1 / 0 | 0/6 | 1 | 1 / 0 / 0 | 1 / 0 / 0 | 6/6 | 1 | 1 / 0 / 0 | 1 / 0 / 0 | 6/6 |
| power_narrowed | 2 | 2 | 4 | 2 / 2 / 0 | 2 / 2 / 0 | 14/24 | 4 | 2 / 2 / 0 | 2 / 2 / 0 | 13/24 | 0 | — | — | — |
| power_narrowed | 2 | 4 | 2 | 2 / 0 / 0 | 2 / 0 / 0 | 12/12 | 0 | — | — | — | 2 | 2 / 0 / 0 | 2 / 0 / 0 | 12/12 |
| signal_on_plane | 2 | 4 | 1 | 0 / 1 / 0 | 1 / 0 / 0 | 0/6 | 1 | 1 / 0 / 0 | 1 / 0 / 0 | 5/6 | 1 | 1 / 0 / 0 | 1 / 0 / 0 | 6/6 |
| xtal_far | 2 | 2 | 1 | 0 / 1 / 0 | 1 / 0 / 0 | 4/6 | 1 | 0 / 1 / 0 | 1 / 0 / 0 | 4/6 | 0 | — | — | — |
| xtal_far | 2 | 4 | 1 | 1 / 0 / 0 | 1 / 0 / 0 | 4/6 | 1 | 0 / 1 / 0 | 1 / 0 / 0 | 2/6 | 1 | 1 / 0 / 0 | 1 / 0 / 0 | 6/6 |
| connector_inboard | 3 | 2 | 2 | 2 / 0 / 0 | 2 / 0 / 0 | 12/12 | 2 | 2 / 0 / 0 | 2 / 0 / 0 | 12/12 | 0 | — | — | — |
| connector_inboard | 3 | 4 | 1 | 1 / 0 / 0 | 1 / 0 / 0 | 6/6 | 0 | — | — | — | 1 | 1 / 0 / 0 | 1 / 0 / 0 | 5/6 |
| extra_vias | 3 | 2 | 4 | 2 / 2 / 0 | 4 / 0 / 0 | 18/24 | 4 | 2 / 2 / 0 | 4 / 0 / 0 | 18/24 | 0 | — | — | — |
| extra_vias | 3 | 4 | 2 | 0 / 2 / 0 | 2 / 0 / 0 | 6/12 | 1 | 0 / 1 / 0 | 1 / 0 / 0 | 3/6 | 2 | 1 / 1 / 0 | 2 / 0 / 0 | 9/12 |
| ortho_jogs | 3 | 2 | 4 | 3 / 1 / 0 | 3 / 1 / 0 | 15/24 | 4 | 3 / 1 / 0 | 3 / 1 / 0 | 13/24 | 0 | — | — | — |
| ortho_jogs | 3 | 4 | 2 | 2 / 0 / 0 | 2 / 0 / 0 | 11/12 | 0 | — | — | — | 2 | 2 / 0 / 0 | 2 / 0 / 0 | 12/12 |
| **all** | | 2 | 30 | 16 / 14 / 0 | 23 / 7 / 0 | 116/180 | **30** | **16 / 14 / 0** | **23 / 7 / 0** | 113/180 | 4 (no panel) | — | 3 / 1 / 0 | 11/16 |
| **all** | | 4 | 17 | 7 / 10 / 0 | 10 / 7 / 0 | 45/102 | 9 | 3 / 6 / 0 | 5 / 4 / 0 | 24/54 | **17** | **11 / 6 / 0** | **16 / 1 / 0** | 79/102 |

Every pair now has a verdict on the stimulus the skill recommends for its layer count (plain
stack for 2 layers: 30 of 30; stack + tiles for 4 layers: 17 of 17). On those two columns, side by
side and not summed: the panel prefers the clean board on 16 of 30 two-layer pairs and 11 of 17
four-layer pairs and never the defect; Opus alone on 23 of 30 and 16 of 17 and never the defect.

Order consistency (a judge's two orders agree): plain stack, afe4ch Opus 12 / Sonnet 8 / Fable 12 of
14; rp2040_min 14 / 9 / 10 of 16; stack + tiles, daq_node 17 / 13 / 14 of 17.

### Per pair (47)

Cell: panel verdict, then Opus / Sonnet / Fable each in both orders (C = prefers the clean board,
t = TIE, D = prefers the defect, - = not judged in both orders), then ballots naming the defect.

| defect | magnitude | prio | board | old 3-panel | v1 stack | stack + tiles |
|---|---|---|---|---|---|---|
| open_net | long | 1 | daq_node (4L) | **clean** CtC 4/6 | tie ttt 2/6 | **clean** CCC 6/6 |
| open_net | long | 1 | afe4ch (2L) | tie Ctt 4/6 | tie CtD 2/6 | — |
| open_net | long | 1 | rp2040_min (2L) | tie Ctt 4/6 | tie Ctt 4/6 | no panel CC- 4/4 |
| open_net | short | 1 | daq_node (4L) | tie ttt 0/6 | tie ttt 0/6 | tie ttt 0/6 |
| open_net | short | 1 | afe4ch (2L) | tie ttt 0/6 | tie ttt 0/6 | — |
| open_net | short | 1 | rp2040_min (2L) | tie ttt 0/6 | tie ttt 0/6 | no panel tt- 0/4 |
| decap_far | 10mm | 2 | daq_node (4L) | tie ttt 1/6 | tie ttt 0/6 | tie Ctt 4/6 |
| decap_far | 10mm | 2 | afe4ch (2L) | **clean** CCC 6/6 | **clean** CCC 5/6 | — |
| decap_far | 10mm | 2 | rp2040_min (2L) | **clean** CtC 5/6 | **clean** CtC 5/6 | no panel CC- 4/4 |
| decap_far | 20mm | 2 | daq_node (4L) | tie ttt 0/6 | tie ttt 0/6 | tie Ctt 2/6 |
| decap_far | 20mm | 2 | afe4ch (2L) | **clean** CCC 6/6 | **clean** CCC 6/6 | — |
| decap_far | 20mm | 2 | rp2040_min (2L) | tie tCt 2/6 | tie ttt 3/6 | — |
| decap_far | 5mm | 2 | daq_node (4L) | tie ttt 0/6 | — | tie Ctt 2/6 |
| decap_far | 5mm | 2 | afe4ch (2L) | **clean** CtC 4/6 | **clean** CCC 4/6 | — |
| decap_far | 5mm | 2 | rp2040_min (2L) | tie ttt 0/6 | tie ttt 1/6 | — |
| decap_far_open | 10mm | 2 | daq_node (4L) | tie ttt 1/6 | — | tie Ctt 3/6 |
| decap_far_open | 10mm | 2 | afe4ch (2L) | tie Ctt 4/6 | tie Ctt 4/6 | — |
| decap_far_open | 10mm | 2 | rp2040_min (2L) | **clean** CtC 4/6 | **clean** CtC 5/6 | — |
| gnd_cut_usb | slot | 2 | daq_node (4L) | tie ttt 0/6 | **clean** CCC 6/6 | **clean** CCC 6/6 |
| gnd_cut_usb | slot | 2 | rp2040_min (2L) | **clean** CtC 5/6 | tie Ctt 3/6 | — |
| gnd_pour_removed | all | 2 | daq_node (4L) | tie ttt 0/6 | **clean** CCC 6/6 | **clean** CCC 6/6 |
| gnd_pour_removed | all | 2 | afe4ch (2L) | **clean** CtC 5/6 | **clean** CtC 5/6 | — |
| gnd_pour_removed | all | 2 | rp2040_min (2L) | tie Ctt 4/6 | **clean** CCC 6/6 | no panel Ct- 3/4 |
| power_narrowed | all | 2 | daq_node (4L) | **clean** CCC 6/6 | — | **clean** CCC 6/6 |
| power_narrowed | all | 2 | afe4ch (2L) | **clean** CCC 6/6 | **clean** CtC 5/6 | — |
| power_narrowed | all | 2 | rp2040_min (2L) | **clean** CCC 6/6 | **clean** CCt 5/6 | — |
| power_narrowed | one_net | 2 | daq_node (4L) | **clean** CCC 6/6 | — | **clean** CCC 6/6 |
| power_narrowed | one_net | 2 | afe4ch (2L) | tie ttt 2/6 | tie ttt 3/6 | — |
| power_narrowed | one_net | 2 | rp2040_min (2L) | tie ttt 0/6 | tie ttt 0/6 | — |
| signal_on_plane | 4_tracks | 2 | daq_node (4L) | tie Ctt 0/6 | **clean** CCC 5/6 | **clean** CCC 6/6 |
| xtal_far | far | 2 | daq_node (4L) | **clean** CtC 4/6 | tie Ctt 2/6 | **clean** CCC 6/6 |
| xtal_far | far | 2 | rp2040_min (2L) | tie Ctt 4/6 | tie Ctt 4/6 | — |
| connector_inboard | one | 3 | daq_node (4L) | **clean** CCC 6/6 | — | **clean** CtC 5/6 |
| connector_inboard | one | 3 | afe4ch (2L) | **clean** CCC 6/6 | **clean** CCC 6/6 | — |
| connector_inboard | one | 3 | rp2040_min (2L) | **clean** CCC 6/6 | **clean** CCC 6/6 | — |
| extra_vias | 12 | 3 | daq_node (4L) | tie Ctt 4/6 | tie Ctt 3/6 | **clean** CCC 6/6 |
| extra_vias | 12 | 3 | afe4ch (2L) | **clean** CCC 6/6 | **clean** CCC 6/6 | — |
| extra_vias | 12 | 3 | rp2040_min (2L) | tie Ctt 4/6 | tie Ctt 4/6 | — |
| extra_vias | 4 | 3 | daq_node (4L) | tie Ctt 2/6 | — | tie Ctt 3/6 |
| extra_vias | 4 | 3 | afe4ch (2L) | **clean** CCC 6/6 | **clean** CCC 6/6 | — |
| extra_vias | 4 | 3 | rp2040_min (2L) | tie Ctt 2/6 | tie Ctt 2/6 | — |
| ortho_jogs | 3_nets | 3 | daq_node (4L) | **clean** CCC 6/6 | — | **clean** CCC 6/6 |
| ortho_jogs | 3_nets | 3 | afe4ch (2L) | tie ttt 0/6 | tie ttt 0/6 | — |
| ortho_jogs | 3_nets | 3 | rp2040_min (2L) | **clean** CtC 5/6 | **clean** CtC 4/6 | — |
| ortho_jogs | all_nets | 3 | daq_node (4L) | **clean** CtC 5/6 | — | **clean** CCC 6/6 |
| ortho_jogs | all_nets | 3 | afe4ch (2L) | **clean** CCt 5/6 | **clean** CtC 5/6 | — |
| ortho_jogs | all_nets | 3 | rp2040_min (2L) | **clean** CtC 5/6 | **clean** CtC 4/6 | — |

## 6. Which defect classes a PCB judge guard would catch

By section 3.7: Opus in both orders, plain stack on 2 layers, stack + tiles on 4, one pass, three
boards. The panel is beside it. No Opus verdict and no panel verdict prefers a defect in any class.

| defect | prio | 2-layer pairs: Opus clean / of | 4-layer pairs (tiles): Opus clean / of | reading | what Opus misses | panel clean / of |
|---|---|---|---|---|---|---|
| open_net | 1 | 2 / 4 | 1 / 2 | **partly** | the 3–5 mm open on all three boards (0 of 18 ballots; no ratsnest is drawn) | 1 / 6 |
| decap_far | 2 | 4 / 6 | 3 / 3 | **partly** | rp2040_min at 5 mm and at 20 mm | 4 / 9 |
| decap_far_open | 2 | 2 / 2 | 1 / 1 | **caught** | — | 1 / 3 |
| gnd_cut_usb | 2 | 1 / 1 | 1 / 1 | **caught** | — | 1 / 2 |
| gnd_pour_removed | 2 | 2 / 2 | 1 / 1 | **caught** | — | 3 / 3 |
| power_narrowed | 2 | 2 / 4 | 2 / 2 | **partly** | one rail narrowed on either 2-layer board (0.3 -> 0.2 mm, 0.4–0.8 -> 0.25 mm) | 4 / 6 |
| signal_on_plane | 2 | n/a | 1 / 1 | **caught** | — | 1 / 1 |
| xtal_far | 2 | 1 / 1 | 1 / 1 | **caught** | — | 1 / 2 |
| connector_inboard | 3 | 2 / 2 | 1 / 1 | **caught** | — | 3 / 3 |
| extra_vias | 3 | 4 / 4 | 2 / 2 | **caught** | — | 3 / 6 |
| ortho_jogs | 3 | 3 / 4 | 2 / 2 | **partly** | 22 mm of diagonal on three nets of the sparse board | 5 / 6 |

Plainly:

- **A PCB judge guard (Opus, both orders, tiles on a 4-layer pair) would catch** a ground pour or
  plane removed, a slot in the ground under a pair, signal tracks on a plane layer, a crystal moved
  far from its IC, a decoupling cap moved and left unrouted, a connector moved off the board edge,
  4 or 12 pointless vias, every power rail narrowed, a long (60–75 mm) open, and a re-connected
  decoupling cap moved 5–20 mm on the sparse board and on the 4-layer board under tiles: Opus
  prefers the clean board on **39 of 47** pairs — 23 of 30 on the plain stack, 16 of 17 under tiles.
- **It would not catch** a 3–5 mm open (0 of 3 pairs, 0 of 18 ballots, on every stimulus ever
  tried: nothing is drawn where the copper is missing — DRC's unconnected count catches it, a
  picture does not), one power rail narrowed by 0.1–0.5 mm on a 2-layer board (0 of 2), a 22 mm
  run of square corners (0 of 1), and a decoupling cap moved on the dense 2-layer board at 5 mm
  and at 20 mm (0 of 2; at 20 mm Opus in one order reads the moved cap as the flash chip's own
  and prefers the defect board).
- **It never prefers a planted defect**, and identical controls are clean on every path (0 panel
  or both-order preferences on 22 controls on the stack and under tiles; 2 single ballots of 122
  off TIE). A guard verdict against a head is therefore worth reading; a TIE is not evidence of no
  regression.
- **The three-judge panel is a weaker detector than Opus alone**: 27 of 47 against 39 (16 of 30 on
  the stack, 11 of 17 under tiles). Sonnet in both orders is a TIE on 18 of the 26 new two-layer
  pairs. The classes Opus catches and the panel ties are the ones where Sonnet and Fable split by
  order: 4 vias and 12 vias on the Freerouting boards, the crystal, the slot on B.Cu, every
  decoupling pair on the 4-layer board.
- **One judge is wrong in both orders on a priority-1 defect.** On afe4ch's 63 mm open, Fable
  prefers the board with the net missing in both orders ("RIGHT reroutes one J1 analog input
  through two vias and a long detour across the top of the board"), and Sonnet does in one. They see the routed track as the fault. The
  panel is a TIE (Opus names the unrouted net twice), so no verdict prefers the defect; a
  two-judge panel of Sonnet and Fable would have. The same reading drew single ballots in SR-2542.
- **Sensitivity is ordered the wrong way round for a gate.** Craft (priority 3) is the best-seen
  tier, the priority-1 class is the worst, and the one defect that makes a board a dead board
  without changing the picture — a short open — is invisible. What the judge misses is what DRC,
  `validate_against_fab` and the deterministic rulers measure exactly; what it catches that they do
  not is placement and routing craft (a connector inboard, a far crystal or decap, square corners,
  pointless vias) and, on a 4-layer board, plane damage that is DRC-clean (a slot, tracks on the
  plane).

So for SR-2543: a per-PR PCB guard is not blind — on the stimulus per layer count Opus catches 7 of
the 11 classes at every magnitude planted, catches the larger magnitudes of the other 4, and has
never preferred a defect — but it is a **craft and plane-integrity** guard that sits after the
fab-legal veto, not a completeness check. Its misses are small-magnitude and, for the open, a
render question. This PR decides nothing and changes no default; the noise floor of a PCB guard on
real (unplanted) base-vs-head pairs is still unmeasured.

## 7. Beside the second engineer ballot (SR-2547, scored 2026-11-29)

The anchor's eight planted pairs were drawn from the 13 pairs already judged, so **the 34 new
ballots add no pair to that comparison**: `score_ballot.py --planted-ballots` at either new run
finds no anchor pair. What can be added is the tiles column of SR-2803 for the five daq_node anchor
pairs (`--planted-ballots judging/stack_v1_tiles`; rp2040_min's three have no panel there).

| anchor pair | engineer | panel, plain stack (as scored) | panel, stack + tiles | Opus, stack / tiles |
|---|---|---|---|---|
| rp2040_min `open_net` long | unchanged board ("SW2 connections are missing") | TIE | no panel (Opus + Sonnet: clean) | clean / clean |
| rp2040_min `gnd_pour_removed` | unchanged | clean | no panel | clean / clean |
| rp2040_min `decap_far` 10 mm | unchanged | clean | no panel | clean / clean |
| daq_node `signal_on_plane` | unchanged | clean | clean | clean / clean |
| daq_node `gnd_cut_usb` slot | unchanged | clean | clean | clean / clean |
| daq_node `extra_vias` 12 | unchanged | TIE | **clean** | clean / clean |
| daq_node `decap_far` 20 mm | TIE ("near visually indistinguishable") | TIE | TIE | TIE / clean |
| daq_node `open_net` short | TIE ("near visually indistinguishable") | TIE | TIE | TIE / TIE |
| engineer vs panel: agree / tie-move / flip | | 6 / 2 / 0 of 8 | 5 / 0 / 0 of the 5 with a panel | Opus 8 / 0 / 0; 7 / 1 / 0 |

- The engineer preferred the unchanged board on 6 of 8 and never the planted one; the stack panel
  on 4 of 8. The two the engineer saw and the stack panel tied are both pairs Opus alone saw; one of
  them (12 vias on the 4-layer board) becomes a panel verdict under tiles. So the gap between the
  engineer and the panel on planted pairs is the panel rule and the 4-layer resolution, not a
  defect the model cannot see.
- The engineer's two TIEs are the two cells this set calls not caught or marginal: the 3 mm open
  (0 ballots on any stimulus) and the 20 mm decap on the 4-layer board (only Opus under tiles names
  it). A zooming engineer and the judge miss the same two pairs.
- The four classes this run adds to the stack (`power_narrowed`, `ortho_jogs`,
  `connector_inboard`, `decap_far_open`) and all of afe4ch have **no engineer answer**: the anchor
  cannot say whether a person sees one narrowed rail or 22 mm of square corners.
- On unplanted pairs the anchor is where the judge is weak (5 of 11 agree, two opposite-side
  calls), and nine of the engineer's reasons say the artwork cannot settle the pair and ask for
  EM / PDN numbers. The planted set measures whether a known defect is seen; it says nothing about
  whether the panel ranks two real layouts as an engineer would.

## 8. Cost

Measured, batch prices, $ per pair in both orders:

| pair | input tokens / ballot | Opus | Sonnet | Fable | three judges |
|---|---|---|---|---|---|
| 2-layer afe4ch, plain stack, planted | 5 698 | 0.029 | 0.013 | 0.105 | **0.147** |
| 2-layer rp2040_min, plain stack, planted | 5 691 | 0.030 | 0.013 | 0.116 | **0.160** |
| 2-layer, plain stack, identical control | 5 69x | 0.027–0.033 | 0.012–0.014 | 0.113–0.139 | 0.16–0.18 |
| 4-layer daq_node, tiles, planted | 28 837 | 0.121 | 0.060 | 0.327 | **0.508** |
| 4-layer daq_node, tiles, identical control | 28 837 | 0.117 | 0.059 | not bought | — |

An identical pair is not cheaper for Fable: it writes more on a pair it cannot tell apart (1 115
and 1 645 output tokens a ballot against 958 and 1 184).

## 9. Spend

| step | run | ballots | $ |
|---|---|---|---|
| 1 | Opus + Sonnet, afe4ch: 14 pairs + 2 controls | 64 | 0.6860 |
| 1 | Opus + Sonnet, rp2040_min: 12 pairs + 2 controls | 56 | 0.5991 |
| 1 | Opus + Sonnet, daq_node tiles: 8 pairs + 2 controls | 40 | 1.7967 |
| 2 | Fable, afe4ch: 2 controls | 4 | 0.2254 |
| 3 | Fable, daq_node tiles: 8 planted pairs | 16 | 2.6166 |
| 4 | Fable, afe4ch: 14 planted pairs (3 rounds) | 28 | 1.4686 |
| 5 | Fable, rp2040_min: 12 planted pairs (5 rounds) | 24 | 1.3937 |
| 6 | Fable, rp2040_min: 2 controls | 4 | 0.2784 |
| 7 | Fable, daq_node tiles: 2 controls | 0 | not bought |
| | **total** | **236** | **9.0644** (cap 9.50) |

(160 ballots in step 1, 76 from Fable.) $0.4356 of the cap is unspent: one Fable tiles
ballot has a worst case of $0.377, so the first order of one control fit and its second would not
have.

## 10. What this does not show

- One pass, one to three pairs per cell, three boards, one 4-layer board. The class-level pattern
  is the finding; a single cell can move between replicates (the 2-layer old-vs-stack comparison,
  25 of 26, is the only replication, and it is across two images).
- Fable on the two new daq_node tiles controls; Fable on rp2040_min's four SR-2803 tiles pairs (no
  panel on a 2-layer pair under tiles, by design: tiles change nothing there).
- The 8 daq_node pairs on the plain stack without tiles, and the 26 two-layer pairs under tiles:
  neither was bought, on purpose. The "v1 stack" column therefore has 39 pairs and the "stack +
  tiles" column 21.
- A PCB guard's noise floor on real base-vs-head pairs (replicates, tiles on unplanted 4-layer
  pairs), which SR-2543 needs before a guard is adopted.
- The reason coding is the agent's, not blind to the key.

## 11. Reproduce

```bash
PY=kicad_mcp/.venv/bin/python; D=experiments/judge_planted_defects_2542; export PYTHONPATH=$PWD/kicad_mcp
S=$D/subset_rest_3031.json; OUT=kicad_mcp/renders/pcb/$(date +%F)/planted_3031
$PY $D/planted.py build --out $OUT --subset $S; $PY $D/planted.py render --out $OUT --subset $S
$PY $D/planted.py compose --out $OUT --subset $S --controls 2
$PY $D/buy_3031.py $OUT afe4ch both opus,sonnet --dry-run            # the bound; drop --dry-run and add --key-file to buy
$PY $D/buy_3031.py $OUT daq_node both opus,sonnet --tiles --dry-run
# committed ballots, no API:
$PY $D/planted.py report --ballots $D/judging/stack_v1_rest --boards afe4ch rp2040_min
$PY $D/planted.py report --ballots $D/judging/stack_v1_tiles_rest --boards daq_node
$PY $D/table_3031.py
```

# The antenna gate on a fab's laminate, its corners, and a pad with an open mask: real solves (#717)

The code for #717 was merged with tests on the exported model and on made-up sweeps, and
no field solve. These are the solves. Data: `antenna_gate_corners_717/verdicts.json`.
Boards: A and B of #644 (PR 654), a 2.4 GHz inverted-F each, graded over 2.400-2.4835 GHz
against -10 dB. All at the gate's own recipe (0.3 mm cell) unless said.

## 1. A mask opening over a pad is no bad rig

Board A as first drawn (commit 9df05f03), before copper was added under each connector pad
to get past the refusal:

| code | cell | verdict | openEMS said |
|---|---|---|---|
| before the fix (fc78f40d) | 0.8 mm | **refused, `refused_on: rig`**, at -18.37 dB in band | unused primitive in `mask_F_Cu_copper_a` |
| after (46b7fda8), fab laminate | 0.3 mm | **pass**, -17.35 dB | nothing dropped |

The empty mask coat was the only reason for the first refusal. The two cells differ: the
first run shows why it was refused, and its dB figure is not compared with the second.

## 2. The fab's laminate and its corners

`stackup="jlcpcb_2layer", corners=True`. The files declare 0.8 mm of er 4.4; the fab's
figures give 0.73 mm of er 4.5, and 0.1 mm of tolerance either way.

| board | laminate | worst in band | dip | verdict |
|---|---|---|---|---|
| A, pads open | 0.73 mm, er 4.5 | -17.35 dB | 2.449 GHz | pass |
| | thin, 0.63 mm | -10.83 dB | 2.487 GHz | pass |
| | thick, 0.83 mm | -17.03 dB | 2.412 GHz | pass |
| B | 0.73 mm, er 4.5 | -9.15 dB | 2.569 GHz | **refused, `antenna`**; corners not solved |

- Board B repeats PR 654's hand-edited `as_ordered` run to the last digit it prints
  (-9.15 dB), on another build of the solver library. On the laminate in its file that
  board passed at -11.02 dB.
- Board A holds at both corners, and the thin one costs it 6.5 dB and leaves 0.83 dB. A
  mesh moves an in-band maximum by about 0.3 dB, so that is a pass with little to spare.

## 3. What it costs

17 to 23 minutes a solve on four cores, about an hour of solving for a board with its two
corners. A board that fails on the nominal laminate costs one solve.

## 4. Not shown here

- No solved corner failed. That path is tested on made-up sweeps only.
- Permittivity corners were not solved: no fab in the catalog publishes a tolerance.
- One of the connector's two ground lands is not drawn where they share a pad number and
  no other copper covers them. The run warns about it (`omitted_copper`).
- Nothing here was measured on a built board (#644).

## 5. What a failing corner does

Decided by the owner (#893): a failing corner is a warning, and `passed` stays the nominal
laminate's. #830 had made it a refusal for a day. No verdict in the tables depends on it:
board A passed at both corners, and board B was refused on the nominal laminate.

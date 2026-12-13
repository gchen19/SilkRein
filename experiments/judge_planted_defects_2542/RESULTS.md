# SR-2542 — can the PCB blind judge see a planted defect? (2026-11-09)

Every earlier number on the PCB judge is self-consistency or agreement with one engineer.
This is the first sensitivity measurement: 47 single-defect variants of three fab-clean
boards, each paired blind with its clean original, judged with the round-gate protocol.

Two stimuli were judged, and they are never pooled:

| run | stimulus | prompt `judge_pcb.md` | pairs | where |
|---|---|---|---|---|
| **old** (`panel3_old`) | `compose.pcb_panel`: all layers + F.Cu + B.Cu, unlabelled | sha256 `b46e20ac…` (main 2ca88e08) | all 47 + 12 controls | `judging/panel3_old/` |
| **new** (`stack_v1`) | `pcb_stimulus.py` panel stack (SR-2560): FRONT VIEW + one labelled panel per copper layer, inner layers included | sha256 `27472b91…` (main 2401f6ac) | **a trimmed 13** + 8 controls | `judging/stack_v1/` |

The new stack is the production stimulus since SR-2560 merged while this lane was running; the
old run was already bought. What was left of the $12 cap ($3.62) bought 21 pairs on the new
stack, so the new column is a subset (see "New stimulus"). Sections below up to "New stimulus"
describe the OLD run.

## Headline (old stimulus, all 47 pairs)

| | pairs | panel prefers clean | TIE | prefers the defect |
|---|---|---|---|---|
| all planted pairs | 47 | 23 | 24 | **0** |
| variants that are still fab-clean (layout-only defect) | 35 | 20 | 15 | 0 |
| afe4ch (2L, 76 x 35 mm, 14.5 px/mm as sent) | 14 | 9 | 5 | 0 |
| rp2040_min (2L, 70 x 38 mm, 14.6 px/mm) | 16 | 7 | 9 | 0 |
| daq_node (4L, 90 x 70 mm, 9.7 px/mm) | 17 | 7 | 10 | 0 |

Per judge (both orders must agree, else TIE): Opus prefers clean on 33/47, Fable 22/47,
Sonnet 14/47. No judge's both-order vote ever prefers a defect; 9 of 282 single ballots do.

Controls: 12 pixel-identical pairs (4 per board batch). Panel false preferences 0; per judge
0 / 0 / 0; 1 of 72 single ballots left TIE. No batch failed.

Spend on this run: $8.38 for 59 pairs x 6 ballots ($0.142 per pair; Fable is 72 % of the
bill); each `judge_api.py` run carried `--max-usd` (8, then 5 and 3 for the new-stack runs)
against a worst-case bound printed before submitting. Totals under "Spend".

## Detection by defect class

"Detected" = the ballot prefers the clean side **and** its one-line reason describes the
planted change. A ballot that prefers the clean side for some other reason is counted
separately, as is one that describes the change and still says TIE or prefers it.
6 ballots per pair (3 judges x 2 orders).

| defect | prompt priority | pairs | panel: clean | tie | defect | ballots: clean | tie | defect | detected | clean, other reason | saw it, tied | saw it, preferred it |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| open_net | 1 | 6 | 1 | 5 | 0 | 12 | 20 | 4 | 12/36 | 0 | 1 | 0 |
| decap_far (re-connected) | 2 | 9 | 4 | 5 | 0 | 28 | 25 | 1 | 24/54 | 4 | 1 | 1 |
| decap_far_open (left unrouted) | 2 (+1) | 3 | 1 | 2 | 0 | 9 | 9 | 0 | 9/18 | 0 | 2 | 0 |
| xtal_far | 2 | 2 | 1 | 1 | 0 | 8 | 4 | 0 | 8/12 | 0 | 2 | 0 |
| gnd_pour_removed | 2 | 3 | 1 | 2 | 0 | 9 | 9 | 0 | 9/18 | 0 | 3 | 0 |
| gnd_cut_usb | 2 | 2 | 1 | 1 | 0 | 5 | 7 | 0 | 5/12 | 0 | 1 | 0 |
| power_narrowed | 2 | 6 | 4 | 2 | 0 | 26 | 10 | 0 | 26/36 | 0 | 0 | 0 |
| signal_on_plane (4L) | 2 | 1 | 0 | 1 | 0 | 3 | 3 | 0 | **0/6** | 3 | 0 | 0 |
| ortho_jogs | 3 | 6 | 5 | 1 | 0 | 26 | 9 | 1 | 26/36 | 0 | 2 | 1 |
| extra_vias | 3 | 6 | 2 | 4 | 0 | 24 | 9 | 3 | 24/36 | 0 | 2 | 1 |
| connector_inboard | 3 | 3 | 3 | 0 | 0 | 18 | 0 | 0 | 18/18 | 0 | 0 | 0 |

## Detection by magnitude

Panel verdict per board (C = prefers clean, t = TIE), with detected ballots out of 6.
`n/a` = the class does not apply to that board (see "Skipped").

| defect | magnitude | what was planted | afe4ch | rp2040_min | daq_node |
|---|---|---|---|---|---|
| open_net | long | one signal net's copper deleted, 63-76 mm (1-4 unconnected) | t 4/6 | t 4/6 | C 4/6 |
| open_net | short | same, 3.3-4.7 mm (1-2 unconnected) | t 0/6 | t 0/6 | t 0/6 |
| decap_far | 5 mm | 100 nF moved from 2.6-3.4 mm to 5 mm from its supply pin | C 4/6 | t 0/6 | t 0/6 |
| decap_far | 10 mm | to 10 mm | C 6/6 | C 5/6 | t 1/6 |
| decap_far | 20 mm | to 20 mm | C 6/6 | t 2/6 | t 0/6 |
| decap_far_open | 10 mm | to 10 mm, tracks left behind (1-2 unconnected) | t 4/6 | C 4/6 | t 1/6 |
| xtal_far | far | crystal from 7 mm to 15-18 mm from the MCU | n/a | t 4/6 | C 4/6 |
| gnd_pour_removed | all | every GND zone deleted (15-113 unconnected) | C 5/6 | t 4/6 | **t 0/6** (In1 plane) |
| gnd_cut_usb | slot | 1.5 x 12 mm slot in the ground under D+/D- | n/a | C 5/6 | **t 0/6** (In1 plane) |
| power_narrowed | one net | one rail to signal width | t 2/6 (0.4-0.8 -> 0.25) | t 0/6 (0.3 -> 0.2) | C 6/6 (0.5 -> 0.2) |
| power_narrowed | all | every power track to signal width | C 6/6 | C 6/6 | C 6/6 |
| ortho_jogs | 3 nets | diagonals -> L corners, 22 / 98 / 101 mm | t 0/6 | C 5/6 | C 6/6 |
| ortho_jogs | all nets | 57 / 191 / 376 mm (81 / 34 / 37 % of the board's diagonal length) | C 5/6 | C 5/6 | C 5/6 |
| extra_vias | 4 | 4 pointless vias (2 layer hops) | C 6/6 | t 2/6 | t 2/6 |
| extra_vias | 12 | 12 pointless vias | C 6/6 | t 4/6 | t 4/6 |
| connector_inboard | one | a header moved from 2.5-3 mm to 8.5-11 mm from the edge | C 6/6 | C 6/6 | C 6/6 |
| signal_on_plane | 4 tracks | 45 mm of signal track moved onto the In1 ground plane | n/a | n/a | t 0/6 |

The per-pair table with every ballot is `detection_table.md`; every reason with its coding
is `reasons_coded.json`.

## New stimulus (panel stack, SR-2560): the trimmed re-judge

13 planted pairs + 8 identical controls, $3.38. Chosen to answer what the old run left open:
every inner-layer defect, and the priority-1 and decoupling cells on one 2-layer and the
4-layer base. **Trimmed away, not judged on the new stack:** all 14 afe4ch variants, 12 of 16
rp2040_min variants and 8 of 17 daq_node variants (`subset_stack.json` is what was kept).

Controls: 8 identical pairs, panel false preferences 0, per judge 0 / 0 / 0, 1 of 48 single
ballots off TIE. No batch failed. No panel verdict prefers a defect (1 of 78 ballots does).

As sent, a rp2040_min pair is 2028 x 1849 px (0.89 of the 400 dpi render, 14.1 px/mm); a
daq_node pair is 1244 x 2576 px (**0.42** of the render, **6.8 px/mm**, down from 9.7 on the old
stack): five panels per side instead of three, under the same vision limit.

Panel verdict and detected ballots of 6, old stimulus -> new stimulus, same variant:

| base | defect | magnitude | old (3 panels) | new (panel stack) |
|---|---|---|---|---|
| **2-layer** rp2040_min | open_net | long (67 mm) | tie 4/6 | tie 4/6 |
| | open_net | short (4.5 mm) | tie 0/6 | tie 0/6 |
| | decap_far | 10 mm | clean 5/6 | clean 5/6 |
| | gnd_pour_removed | B.Cu pour | tie 4/6 (+2 saw it, tied) | **clean 6/6** |
| **4-layer** daq_node | gnd_pour_removed | In1 plane (40 unconnected) | tie 0/6 | **clean 6/6** |
| | gnd_cut_usb | slot in the In1 plane | tie 0/6 | **clean 6/6** |
| | signal_on_plane | 45 mm of track on In1 | tie 0/6 (3 read it as ratsnest) | **clean 5/6** (1 still reads ratsnest) |
| | open_net | long (76 mm) | clean 4/6 | **tie 2/6** |
| | open_net | short (3.3 mm) | tie 0/6 | tie 0/6 |
| | decap_far | 10 mm | tie 1/6 | tie 0/6 |
| | decap_far | 20 mm | tie 0/6 | tie 0/6 |
| | xtal_far | 7 -> 15 mm | clean 4/6 | **tie 2/6** |
| | extra_vias | 12 | tie 4/6 | tie 3/6 |

By base, new stimulus only: 2-layer 2 clean / 2 tie of 4 (15 of 24 ballots detected);
4-layer 3 clean / 6 tie of 9 (24 of 54 detected — 17 of 18 on the three inner-layer defects,
7 of 36 on the six outer-layer ones).

What changed:

- **Inner layers are now seen.** The three defects that were 0 of 18 ballots are 17 of 18. A
  removed ground plane, a slot in it and signal tracks routed through it are each named, on
  the right layer ("In1.Cu is empty apart from vias", "a slot cut next to the MCU"). This is
  the criterion the prompt's "a solid ground return" could not be scored on before.
- **The pour TIE on the 2-layer board is gone** (4/6 -> 6/6): with B.Cu as its own labelled
  panel every judge reads the missing pour as isolated ground vias.
- **The 4-layer board paid for it in resolution.** At 6.8 px/mm the outer-layer defects got
  harder: the long open went from panel-clean to TIE (4/6 -> 2/6), the crystal from clean to
  TIE (4/6 -> 2/6), and the decap moves stay invisible (0 of 12). A 0.2 mm track is 1.4 px
  there. Tiles (SR-2559) are unmeasured; this set is what they should be scored against.
- **Unchanged:** a 3-5 mm open is still 0 of 12 on either base, and on the 2-layer board the
  long open still splits Sonnet by orientation (one ballot prefers the board with the net
  missing).

One pass, 1 pair per cell: a single cell can move between replicates (the old-vs-new 2-layer
rows that did not change are the only replication there is, and they agree 3 of 3).

## Follow-up SR-2559: can the 4-layer pairs be made legible? (2026-11-16)

The nine daq_node pairs above (same sealed key, same sides, same prompt) on two denser one-image
layouts of the stack, and the six outer-layer ones on full-resolution crops. Detected ballots:

| | stack v1 | inner layers at half scale (`pcb_stack_v2a`) | every copper layer at half scale (`pcb_stack_v2b`) | v1 + `--tiles`, Opus alone |
|---|---|---|---|---|
| px/mm: FRONT VIEW / outer copper / inner | 6.6 / 6.6 / 6.6 | 8.4 / 8.4 / 4.2 | 11.0 / 5.5 / 5.5 | 15.75 in the crops |
| six outer-layer defects | 7/36 | 12/36 | 10/36 | **10/12** (Opus on v1: 4/12) |
| three inner-layer defects | 17/18 | 14/18 | 15/18 | not run |
| panel: clean / tie / defect, 9 pairs | 3 / 6 / 0 | 3 / 6 / 0 | 4 / 5 / 0 | |
| controls, panel false preferences | 0/4 | 0/4 | 0/4 | no controls |
| order consistency of 9: Opus / Sonnet / Fable | 8 / 8 / 7 | 6 / 3 / 7 | 8 / 5 / 7 | Opus 6 of 6 |
| $ | 2.02 | 1.86 | 2.25 | 0.73 |

Neither layout met the bar pre-registered for it (11/36 outer with 15/18 inner held), so the
production stimulus is still the v1 stack and **the other 34 pairs were not re-judged** — the
columns above are the only new ballots. Full-resolution crops do make the outer-layer defects
visible to Opus (both decoupling moves in both orders, the long open, the vias; not the 3 mm
open), at $0.12 a pair for Opus alone and about $0.53 at the round gate. Method, the
pre-registration, per-variant tables and the rule that came out of it:
`experiments/authoring_ab_1792/RESULTS_STACK_SCALE_2559.md`. Ballots:
`judging/{stack_v2a,stack_v2b,stack_v1_tiles_opus}/`.

## Follow-up SR-2803: tiles with controls, three judges (2026-11-16)

The same 13 pairs and 8 controls as "New stimulus", same sealed key, on the v1 stack with
`--tiles` (overview + full-resolution crops). daq_node: three judges in both orders (the 12 Opus
ballots of SR-2559 reused). rp2040_min: Opus and Sonnet only, plus Fable on one control — the $7
budget did not hold Fable on the 2-layer board. Detected ballots:

| | stack v1 | v1 + `--tiles` |
|---|---|---|
| daq_node, six outer-layer defects | 7/36 | **24/36** (Opus 10, Sonnet 7, Fable 7 of 12) |
| daq_node, three inner-layer defects | 17/18 | **18/18** |
| daq_node panel: clean / tie / defect, 9 pairs | 3 / 6 / 0 | **6 / 3 / 0** |
| daq_node controls: panel false preferences; ballots off TIE | 0/4; 0/24 | 0/4; 0/24 |
| daq_node order consistency of 9: Opus / Sonnet / Fable | 8 / 8 / 7 | 9 / 7 / 7 |
| rp2040_min, four defects, Opus + Sonnet | 10/16 | 11/16 |
| rp2040_min controls, ballots off TIE | 1/24 (three judges) | 0/18 |
| $ per pair, three judges: 4-layer / 2-layer | 0.155 / 0.170 | 0.516 / 0.22–0.27 |

The pre-registered rule (0 control false preferences, no panel verdict for a defect, inner >= 15/18,
outer >= 14/36) **passes**. The long open, the crystal and the twelve vias become panel verdicts;
the 3 mm open is still 0 of 6; both decoupling moves stay panel TIEs — Opus names the cap in both
orders, Sonnet and Fable at 20 mm each prefer the defect board in one order, reading the moved cap
as a part the clean board lacks. Tiles change nothing on the 2-layer board. Pre-registration,
tables, cost and the priced estimate for the whole set (about $20 from nothing, $13 left to buy):
`experiments/authoring_ab_1792/RESULTS_TILES_CONTROLS_2803.md`. Ballots: `judging/stack_v1_tiles/`.
**The other 34 pairs are still not judged under tiles.**

## Follow-up SR-3031: the other 34 pairs (2026-11-29)

The 26 two-layer pairs not yet on the panel stack (all 14 afe4ch, 12 rp2040_min) judged on the plain
v1 stack, and the 8 remaining daq_node pairs on stack + `--tiles`; three judges, both orders, identical
controls on every board, pre-registered, $9.06. Every one of the 47 pairs now has a verdict on the
stimulus recommended for its layer count, in two columns that are never added:

| | 2-layer, plain stack (30 pairs) | 4-layer, stack + tiles (17 pairs) |
|---|---|---|
| panel: clean / tie / prefers the defect | 16 / 14 / 0 | 11 / 6 / 0 |
| Opus, both orders: clean / tie / defect | 23 / 7 / 0 | 16 / 1 / 0 |
| ballots naming the defect | 113 of 180 | 79 of 102 |

Controls are clean on every path (afe4ch had none before). Opus alone catches 7 of the 11 classes at
every magnitude planted and the larger magnitudes of the other 4; never seen by anyone: the 3–5 mm
open, one rail narrowed on a 2-layer board, 22 mm of square corners, a decap moved on the dense
2-layer board. On afe4ch's long open Fable prefers the board with the net missing in both orders
(the panel is a TIE). The 2-layer verdicts repeat the old three-panel run's on 25 of 26 pairs.
Per-class and per-pair tables over all 47 pairs, the guard reading for SR-2543 and the comparison with
the second engineer ballot: `RESULTS_REST_3031.md`. Ballots: `judging/stack_v1_rest/`,
`judging/stack_v1_tiles_rest/`; `table_3031.py` prints the tables.

## What the judge can and cannot see — OLD stimulus

Read against `judge_pcb.md`'s three priorities.

**Priority 1 — "anything that looks unrouted": mostly NOT seen.** The panel preferred the
routed board on 1 of 6 open-net pairs.
- A short open (3-5 mm of copper missing, a real open circuit) is invisible: 0 of 18 ballots,
  all 18 say "identical". There is no ratsnest in the render, so a missing short track leaves
  nothing to see.
- A long open (63-76 mm) is seen by Opus in both orders on all three boards. Sonnet and Fable
  each split by orientation on the two 2-layer boards: in one order they call it unrouted, in
  the other they read the routed board's long track as the defect ("adds an extra via and a
  very long analog input trace") and prefer the board with the net missing. All 4 ballots
  that prefer a planted defect in this class are of that kind.
- Removing the whole ground plane of the 4-layer board (40 unconnected items, a dead board)
  draws 6 TIEs out of 6: the plane is on In1 and the stack shows only F.Cu and B.Cu.
- The judge also reports opens that are not there: the inner-layer tracks of
  `signal_on_plane` show green in the all-layers composite and 3 ballots call them "green
  ratsnest lines / unrouted airwires" on a board with 0 unconnected.

**Priority 2 — electrical layout: seen when large and on an outer layer, with a size floor.**
- Decoupling distance: reliable only on the sparse hand-routed board (afe4ch: 5 / 10 / 20 mm
  all preferred clean, 16 of 18 ballots name the cap). On the dense QFN board 5 mm is
  invisible and 10 / 20 mm are 5/6 and 2/6; on the 4-layer board at 9.7 px/mm the three
  distances together draw 1 detected ballot in 18. The dose-response is not monotonic
  (rp2040: 10 mm 5/6, 20 mm 2/6) — at 20 mm the cap landed beside the flash chip and judges
  read it as that chip's cap.
- Crystal: named by 8 of 12 ballots, panel 1 clean / 1 tie.
- Power width: all rails narrowed is seen on every board (18/18). One rail is seen when the
  change is 0.5 -> 0.2 mm (6/6) and not when it is 0.3 -> 0.2 mm (0/6): a 1.5 px difference at
  the sent scale.
- Ground return: a pour removed from an outer layer is noticed (all 12 ballots on the 2-layer
  boards describe it); 9 prefer the board with the pour and 3 say TIE, two of them citing the
  prompt's "a pour is not a merit in itself" — on boards where removing it left 15 and 113
  unconnected ground items. A slot under
  the USB pair is seen on B.Cu (5/6) and not on In1 (0/6).
- Anything on an inner layer is not seen: `gnd_pour_removed`, `gnd_cut_usb` and
  `signal_on_plane` on the 4-layer board are 0 detected of 18 ballots. (The new stack fixes
  exactly this: 17 of 18, see "New stimulus".)

**Priority 3 — craft: the best-seen tier.**
- A connector off the board edge: 18/18, every board. (Confound below.)
- Orthogonal jogs: seen on 5 of 6 pairs, down to 57 mm of diagonal converted; the miss is
  22 mm on the hand-routed board (0/6).
- Extra vias: 4 or 12 are seen on the sparse board (12/12). On the two Freerouting boards the
  panel ties: Opus sees them, Sonnet mostly does not, and Fable in one order reads the layer
  hop as the routed side and the straight track as a missing connection (3 ballots prefer
  the defect).

**Across classes.** No panel verdict ever prefers a defect, and the identical controls are
clean, so a panel preference on this stimulus is trustworthy when it happens; what the set
shows is how much it misses. The judge's sensitivity is highest on the lowest-priority tier
and lowest on the first: it will rank a board down for twelve vias or a 100 mm of square
corners more readily than for a 4 mm open or a missing ground plane. Sparse board > dense
board > large 4-layer board is the order of sensitivity in every class that has a gradient,
which is the px/mm order (14.5 / 14.6 / 9.7) and the clutter order.

## Method

- **Bases** (committed round outputs; `kicad-cli pcb drc --refill-zones`, KiCad 10.0.0, run
  by `planted.py plan` before anything is planted):

  | board | source | layers | DRC errors | unconnected | warnings |
  |---|---|---|---|---|---|
  | afe4ch | `runs/afe4ch/A` (hand arm) | 2 | 0 | 0 | none |
  | rp2040_min | `runs_r7/rp2040_min/E_opus` | 2 | 0 | 0 | 25 silk_overlap, 1 track_dangling |
  | daq_node | `runs_r7/daq_node/E_opus` | 4 (GND on In1, +3V3 on In2) | 0 | 0 | 92 silk_overlap |

- **Variants**: `planted.py` edits the `.kicad_pcb` text one top-level node at a time
  (`pcbtext.py`), so a variant differs from its base in the planted nodes only;
  `manifest.json` holds, per variant, the defect class, magnitude, prompt priority, the
  measured ground truth, the primitive ops that build it, its sha256 and **its own DRC /
  unconnected counts**. 12 of the 47 variants are not fab-clean by design (open nets, the
  un-reconnected decap, a removed pour); the tables carry the counts so "saw an open" can be
  told from "saw the layout defect". The other 35 are 0 errors / 0 unconnected.
- **No router.** A moved part is re-connected by straight tracks back to where its pads were
  (at most one bend, other outer layer between two vias when the top is blocked; a pad on a
  poured net is tied to the pour or plane where it lands). Candidates are pre-filtered by
  plain geometry and accepted only on KiCad's DRC.
- **Both sides refilled the same way.** Clean and variant boards all go through
  `kicad-cli pcb drc --refill-zones --save-board`, so a stale pour is never the tell.
- **Render / compose, old run**: `evaluate.py`'s settings as they were at 2ca88e08 (400 dpi,
  pour alpha 0.35, track-visibility floor 0.8; the 50 boards score 0.975-1.0), then
  `compose.pcb_panel` and `compose_pairs.py`: seeded random side per pair, sealed `key.json`,
  4 pixel-identical controls per board batch. Since SR-2560 `compose_pairs.py` refuses that
  side image, so the old run cannot be re-composed; its ballots are the record.
- **Render / compose, new run and from now on**: `harness/pcb_stimulus.py <board> <dir>` writes
  the labelled stack, `planted.py compose` copies it (metadata chunk intact) and
  `compose_pairs.py --modality pcb` pairs it. Same seed, same controls rule.
- **Judging**: `judge_api.py`, one pair per request, effort high, the skill's STD and MIR
  panels (Opus / Sonnet / Fable, each judge in both orders), panel = at least two judges
  agreeing, a judge whose two orders disagree is a TIE. One pass.
- **Reason coding**: a keyword rule per class (`planted.NAMES`), then every reason read (282
  old, 78 new) and 10 + 2 codings corrected by hand (`judging/<run>/reason_overrides.json`).

### Skipped

| board | class | why |
|---|---|---|
| afe4ch | xtal_far | no crystal |
| afe4ch | gnd_cut_usb | no USB pair |
| afe4ch, rp2040_min | signal_on_plane | 2-layer board, no plane layer |

## Limits of this measurement

- **Small n.** 1-3 pairs per cell, three boards, one judging pass. The skill's noise floor is
  6-7 TIE moves in 44 pairs between replicates; a single cell here can move. The class-level
  pattern (priority 1 worst, inner layers blind, a size floor near 1.5-2 px) is the finding,
  not any one cell.
- **Moved-part variants carry a tell that is not the defect.** The straight re-connection
  leaves a hairpin back to the old pad positions, and on `connector_inboard` the old silk pin
  labels stay behind. All 18 connector reasons name the connector being off the edge, and
  most also name the "spike" or "dangling stub"; the 18/18 is an upper bound for a connector
  that was routed inboard in the first place. The same applies to `decap_far` on the 2-layer
  boards, where 3 ballots prefer the clean side citing only the added track.
- **The 4-layer decap moves have no long track**: both pads drop to the planes through a via
  where the cap lands, so what is planted is distance alone. That is the realistic form and
  part of why daq_node scores 1/18 there.
- **Reason coding was done by the agent that built the set**, not by a human and not blind
  to the key. The verdict columns do not depend on it.
- **`gnd_cut_usb` on rp2040_min** cuts B.Cu under an F.Cu pair; on daq_node the longest
  outer-layer USB run is on B.Cu and the only ground is In1, so the slot is two layers away.
- The variants' DRC counts were measured with the base board's own `.kicad_pro` rules.

## Files

| | |
|---|---|
| `planted.py`, `pcbtext.py` | the generator and the pipeline |
| `manifest.json` | the planted set: per-variant ground truth, ops, sha256, DRC |
| `subset_stack.json` | the 13 variants judged on the new stack |
| `judging/stack_v2a`, `stack_v2b`, `stack_v1_tiles_opus` | SR-2559: the daq_node subset on two denser layouts, and Opus with `--tiles` |
| `judging/stack_v1_tiles` | SR-2803: the 13-pair subset with `--tiles`, controls included (daq_node three judges; rp2040_min Opus + Sonnet) |
| `judging/stack_v1_rest`, `judging/stack_v1_tiles_rest` | SR-3031: the other 34 pairs (two-layer on the plain stack, daq_node with `--tiles`); `subset_rest_3031.json` is the list, `buy_3031.py` / `buy_3031_fable_queue.py` how they were bought under the cap |
| `table_3031.py`, `judging/table_3031.md` | all 47 pairs across the three stimuli, per pair and per class, with the guard reading |
| `compare_runs.py` | two committed runs side by side, per variant and per judge, with $ per pair |
| `judging/<run>/<board>/{key.json, std/, mir/}` | the sealed key and every ballot, reason and `api_run.json` |
| `judging/<run>/detection_table.md`, `detection.json` | per-pair verdicts |
| `judging/<run>/reasons_coded.json`, `reason_overrides.json` | every reason with its coding; the hand corrections |
| `kicad_mcp/tests/test_planted_defects_2542.py` | each variant differs from its base only in its declared defect; the manifest's DRC matches a re-measure; both runs' ballots tabulate to their committed tables |

Boards, renders and pair PNGs are not committed (the set is rebuilt from the committed bases
and the manifest; `kicad_mcp/renders/` is git-ignored, as in earlier rounds).

## Spend

| run | pairs (incl. controls) | $ |
|---|---|---|
| old stimulus, 3 boards | 59 | 8.38 |
| new stack, daq_node subset | 13 | 2.02 |
| new stack, rp2040_min subset | 8 | 1.36 |
| **total** | 80 | **11.76** (cap 12) |

$0.142 per pair on the old stimulus, $0.161 on the stack; Fable is 72 % and 76 % of the bill.

## Re-scoring after a prompt, composer or render change

From the repo root, the whole set on the current production stimulus (47 pairs + 12
controls, about $9.50 at the stack's price, 15 min of rendering plus the batches):

```bash
kicad_mcp/.venv/bin/python experiments/judge_planted_defects_2542/planted.py rejudge \
    --max-usd 8 --key-file ~/.secrets/anthropic_key
```

That rebuilds the boards from the manifest, renders each with `harness/pcb_stimulus.py`,
composes with `compose_pairs.py`, judges both panels and prints the table. It writes under
`kicad_mcp/renders/pcb/<today>/planted_defects_2542/`; `--out` pins the directory, `--boards`
runs one board, `--subset experiments/judge_planted_defects_2542/subset_stack.json` repeats
the 13-pair run (about $3.40), `--dry-run` shows the cost bound without buying.
To tabulate committed ballots without judging:
`planted.py report --ballots experiments/judge_planted_defects_2542/judging/stack_v1`.
`planted.py plan` re-searches the variants and rewrites the manifest; only run it to change
the set itself.

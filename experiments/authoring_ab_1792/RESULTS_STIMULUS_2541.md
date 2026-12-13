# SR-2540 / SR-2541 / SR-2544 — the PCB judge stimulus, fixed, and the recorded PCB pairs re-judged under it (2026-11-09)

Three defects in what the blind PCB judge was shown, one compose/render path:

- **SR-2540** `prompts/judge_pcb.md` said "each side is a vertical stack: all layers, then top copper
  (F.Cu), then bottom copper (B.Cu)". Rounds 5, 6, 7 and the cross-caller pass sent the composite alone.
- **SR-2541** no round showed an inner copper layer. daq_node is a 4-layer board in every round.
- **SR-2544** the composite drew back-side footprints over front-side ones. Round 6's Fable daq_node arm
  has 8 decoupling caps on B.Cu under the QFN; the judges read "parts piled onto the MCU footprint ...
  could not be built".

Ballots, sealed keys, manifests, the pipeline and its verbatim output: `judging/stimulus_2541/`.
Nothing was re-routed: every board is the committed arm output, re-rendered.

## What the judge sees now

One labelled panel stack per board (`harness/pcb_stimulus.py`, written by `evaluate.py` as
`_eval/pcb_stack.png`), every panel seen from the top:

| panel | content |
|---|---|
| `FRONT VIEW` | front-side footprints, silk and fab drawing over every copper layer, pours at 35 % (SR-2146). Back-side footprints are not drawn. |
| `F.Cu` | top copper |
| `In1.Cu` … | every inner copper layer the board has, in stackup order |
| `B.Cu` | bottom copper **as seen from the top, not mirrored**; back-side footprints are drawn here with their silk and courtyard, so their text reads reversed |

A 2-layer board with no back-side parts keeps the three drawings `compose.pcb_panel` builds (its front
view is pixel-identical to the old composite), now each under its label. `pcb_panel` itself is unchanged.

The prompt describes exactly this, a varying layer count, and parts on both sides ("a part on the back
underneath a part on the front is two parts on opposite faces, not an overlap"); the three priorities
are word for word as before. `system_sha256.pcb` is `27472b914ca6…` (rounds 5–7 after SR-2145:
`b46e20acfb51…`). The request names each side's panels after the image.

What now holds the image and the prompt together:

- the stack PNG carries a `silkroute_stimulus` record (`pcb_stack_v1`, panel list, back-side part count);
- `compose_pairs.py --modality pcb` refuses a side image without it — copying `_eval/pcb.png`, as the
  round 5–7 pipelines did, now fails — and writes both sides' panel lists into the pair PNG;
- `judge_api.py` refuses (exit 2) a PCB pair that is not two stacks, and a `judge_pcb.md` that lost the
  description; `api_run.json` records `stimulus_kind` beside `system_sha256`;
- `evaluate.py` reports `pcb_side_overlap` next to `pcb_track_visibility`: back-side footprints,
  front/back courtyard overlaps, and `back_px`, the pixels back-side footprints change in the front
  view. On round 6's Fable daq_node: 8 back-side parts, 8 overlaps (all with U1), `back_px` 6756 in
  the old composite and 0 in the front view. A non-zero `back_px` over an overlap exits, as a hidden
  track does.

Example images (renders are not committed): one 4-layer pair
`kicad_mcp/renders/pcb/2026-11-09/judge-stack-2541/pair_4layer_example.png`, and the stacks of the
round-6 board with back-side caps and of a 2-layer board beside it.

## Resolution against the vision limit

The whole pair is still reduced to 2576 px on the long edge and 3.75 MP. Scale = pixels sent / pixels
composed at 400 dpi, from `px_sent` / `px_disk` in the committed `api_run.json` files.

| pair | images | scale min / median / max | px per mm at the judge |
|---|---|---|---|
| rounds 5–7, composite only (round 7's 26 pairs) | 26 | 0.84 / 1.00 / 1.00 | 13–16 |
| stack, 2-layer vs 2-layer | 30 | 0.67 / 0.79 / 0.96 | 10.5–15 |
| stack, 4-layer vs 4-layer | 15 | **0.32 / 0.37 / 0.56** | 4–9 |

The worst 4-layer pair is daq_node with the 110 mm A board: 2630 × 8100 px composed, 836 × 2576 sent;
a 0.2 mm track is under one pixel there. A tall stack hits the edge limit before the area limit.

**Tiles were not used and not measured here.** With the round-gate panel `--tiles` would cost about
$0.43 per 4-layer pair against $0.16, outside this lane's budget, and SR-2082 found crops did not move
agreement on the round-4 pairs (three-panel stacks at a milder reduction). Whether a 4-layer stack
needs them is open: SR-2559.

## Re-judge

Round-gate protocol: Opus 5.5, Sonnet 5.5, Fable 5.1, one pair per request, both orders, effort high,
4 pixel-identical controls per batch. A judge's vote is its two orders agreeing, else TIE; the panel
is ≥ 2 judges, else TIE. Old = the committed ballots (`judging/r7`, `judging/r6`,
`judging/xcaller_1852`); new = `judging/stimulus_2541`. The round-7 sets use round 7's seeds and
their keys are byte-identical to the committed ones.

| set | pairs | old panel verdicts | new panel verdicts | moved |
|---|---|---|---|---|
| round 7, E7 vs A | 9 | E7 2 / tie 0 / A 7 | E7 3 / tie 3 / A 3 | 4 (3 to TIE, 1 opposite) |
| round 7, E7 vs E6 | 9 | E7 6 / tie 0 / E6 3 | E7 2 / tie 6 / E6 1 | 7 (6 to TIE, 1 opposite) |
| round 6, Fable daq_node E6 vs A, vs E5 | 2 | tie 1 / E5 1 | E6 1 / tie 1 | 2 (1 from TIE, 1 to TIE) |
| cross-caller, E7 and A arms | 15 | 10 decided, 5 tie | 10 decided, 5 tie | 6 (3 to TIE, 3 from TIE) |
| **all** | **35** | | | **19 moved: 13 to TIE, 4 from TIE, 2 opposite; 16 same** |

**Controls: 0 panel false preferences on 16 identical pairs; 0 per judge** (single-order slips on 4
controls, all Fable, absorbed by both orders). No batch failed; 0 failed ballots of 306.

By layer count: the eleven 4-layer pairs (daq_node) — 5 same, 6 moved (3 to TIE, 1 from TIE, 2
opposite); the 24 2-layer pairs — 11 same, 13 moved (10 to TIE, 3 from TIE, 0 opposite).

### What moved, and why

The per-pair table (`[std/mirrored]` ballots per judge) is in `judging/stimulus_2541/analysis.md`.

**Both opposite verdicts are on daq_node, and the judges name what they could not see before.**

- Sonnet's E7 vs A: A [E7 0 / A 2 / tie 1] → **E7 [3 / 0 / 0]**. "LEFT has solid inner ground and
  power planes that the many vias tie into ... RIGHT's inner layers are empty apart from …". The A
  build of daq_node is a 4-layer board whose In1/In2 carry no copper; with the inner layers shown,
  all three callers' E7 boards beat it 3 / 0 / 0 (the panel already preferred Fable's and Opus's on
  the composite).
  This E7 board has 795 DRC errors and an inexact netlist: the fab-legal veto, not the judge, is what
  stops it, as before.
- Fable's E7 vs E6: E7 [E7 2 / E6 0 / tie 1] → **E6 [0 / 2 / 1]**. Old reason: "RIGHT has a cluster
  of decoupling caps piled directly on top of the MCU footprint, which looks overlapping and
  unbuildable." New: "RIGHT puts its MCU decoupling caps on the back, directly under U1, and keeps
  solid ground and power planes on the inner layers ... LEFT spends an inner layer on scattered long
  signal routing."

**SR-2544's two round-6 pairs.** E6 vs A: TIE (every judge split by order, the first reason "parts
piled onto the MCU footprint ... could not be built") → **E6 [E6 2 / A 0 / tie 1]**. E6 vs E5: E5
[2 / 0 / 1] ("decoupling caps stacked directly on top of the MCU footprint, an overlap that cannot be
built") → TIE. In the 18 ballots on the three pairs that contain this board, no judge calls it
unbuildable or says parts sit on top of each other; six name the back-side caps under the MCU, as a
placement. One ballot (Opus, mirrored, E6 vs E5) calls it "crowded around the MCU with overlapping
labels" — the front silkscreen.

**The rest is movement to TIE, and it is not only the 4-layer pairs.** A judge's two orders agree
less often on the stack than on the composite, on the same 33 round-7 and cross-caller pairs:

| judge | composite | stack |
|---|---|---|
| Opus | 29 / 33 | 27 / 33 |
| Sonnet | 28 / 33 | 22 / 33 |
| Fable | 25 / 33 | 20 / 33 |

The stimulus and the prompt changed together, so this does not say whether the cause is the lower
resolution, the extra panels to weigh, or the wording. The noise floor measured for this panel on
schematic and three-panel PCB pairs is 39 of 44 with 0 flips; 16 of 35 is well outside it.

### Rounds 6 and 7 as recorded stand

No gate is re-opened by this note. For orientation only, `harness/analyze_r7.py` on the re-judged PCB
ballots (schematic roots as recorded; last section of `analysis.md`):

- Q1, E7 vs the same caller's A: ties-or-beats **1 of 14** (recorded 0) — Opus rp2040_min PCB is a
  TIE. Gate NOT MET either way. Sonnet's rp2040_min and afe4ch PCB cells are panel TIEs that the veto
  gives to A; Fable's daq_node PCB cell is E7 3 / 0 / 0 and vetoed to A, as recorded.
- Q2, PCB: E7 4, tie 3, E6 2 of 9 after the veto (recorded 7 / 0 / 2).
- Cross-caller PCB: Sonnet is no longer last in every cell — it takes rp2040_min E7 from Fable and
  rp2040_min A from Opus; Fable's two A-arm wins over Opus become TIEs.

## Spend

| set | pairs incl. controls | $ |
|---|---|---|
| round 7 primary + secondary | 26 | 4.17 |
| round 6 daq_node | 6 | 0.96 |
| cross-caller | 19 | 3.34 |
| **total** | **51** | **$8.47** (budget $10) |

$0.166 per pair (rounds 5–7: $0.105): about 5,300 input tokens per ballot against 3,400–4,000, and
about 660 output tokens against 410. Fable is $6.39 of the total, Opus $1.47, Sonnet $0.62.

## Not done

- **Recalibration.** The skill asks for a re-run on the sealed round-4 pairs when a prompt changes.
  Their PCB images are the old three-panel stacks, which `judge_api.py` now refuses; they have to be
  recomposed from stacks first. Not bought here.
- **Rounds 4 and 5** PCB pairs were not re-judged.
- **Tiles / a denser stack** for 4-layer pairs: SR-2559.
- `judging/r5`, `r6`, `r7/judge_pipeline.sh` are left as the record of what ran; they copy
  `_eval/pcb.png` and would now be refused at compose. `judging/stimulus_2541/judge_pipeline.sh` is
  the PCB half to copy for the next round.

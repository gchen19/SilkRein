---
name: judge-schematic
description: Blind VLM judging of schematic (and PCB) drawings through the Claude API — the one instrument that tracks what a reader sees. Use before merging any sch_gd / placement / wiring change, for each pre-registered eval round, and for the monthly drift check. Covers the measured protocol, its cost and noise floor, what a verdict can and cannot show, and the rules that keep it honest.
---

# Blind judging of schematic drawings

The internal rulers (lex, the ink lenses, the fitted preference model) agree with blind judges
at chance on placement changes (SR-1735: 0.48–0.50) and score the hand-drawn references
162 LETHAL (SR-1639). The judge panel is what remains. It is a **gate**, not an objective:
SR-1743 fitted a model to judge ballots and the search reward-hacked it within two rounds.

Every number here was measured in SR-2082 / SR-2108 on the 44 round-4 pairs; the tables are in
`experiments/authoring_ab_1792/RESULTS_JUDGE_DESIGNS.md`. Change the protocol only with a new
calibration on the same pairs.

**The Opus judge is `claude-opus-5-6` since 2026-12-29** (the owner's choice: the newer model at the same
price, #1006). The costs, noise floors and agreement figures below were measured with `claude-opus-5-5` and
have not been measured again. Its first calibration (`experiments/part_limit_1006/RESULTS.md`, 31 pairs and
4 controls of 16 to 40 parts, `--tiles`): the same answer as 5.5 on 30, the opposite on 1, no control
preferred, no pair that depends on the order, $0.04 per pair in both orders. Do not add a tally by one to a tally by the other.

## The protocol

| item | per-PR guard | round gate |
|---|---|---|
| judges | `claude-opus-5-6` only | Opus, `claude-sonnet-5-5`, `claude-fable-5-1` |
| orders | **both**: one run on the image, one on its mirror; disagreement = TIE | both, every judge |
| panel rule | the one judge, both orders agree | >= 2 judges agree, else TIE |
| stimulus | one pair per request, whole pair reduced to the vision limit, no crops, long edge >= 1400 px; a PCB side is the panel stack below | same |
| ask | holistic LEFT / RIGHT / TIE + one-line reason, effort `high` | same |
| controls | >= 4 **pixel-identical** pairs per batch; a preference on one fails the batch | same |
| cost | **$0.025 per pair**; 44 pairs ≈ $1.10 | $0.13 per pair; 44 pairs ≈ $5.70 |
| noise floor | replicates agree 41/44, **0 flips**, 3–4 TIEs | 39/44, 0 flips, 6–7 TIEs |

Why this and not the alternatives (all measured, same pairs):

- **Both orders, not ×3.** One pass flips 1–3 verdicts between replicates; both orders never
  flips, it reports the close call as a TIE. ×3 buys the same information at 1.5× the price and
  reports a 2–1 split as a verdict.
- **Opus alone for the guard.** Seen in both orders it agrees with the three-judge panel 39–40/44
  (as often as the panel agrees with itself), makes no control false preference, and costs 40 %
  of one panel pass. Fable (70 % of the panel's bill) adds nothing Opus lacks; the round gate
  keeps the three model families because a round's claim is public and a one-model panel is
  one model's taste.
- **Sonnet never in one order.** It prefers the side it sees on the LEFT in either orientation
  (position consistency 27–31/44, 3–5 of 6 controls preferred when unmirrored). In both orders it
  is a TIE machine (12/44). Haiku is self-consistent and contradicts every stronger judge on 9
  pairs, and the human anchor (SR-2139) sides with the stronger judges on those: not a judge.
- **Not rubric, not many-in-context, not absolute.** The rubric's final verdict is its first
  non-TIE criterion 263/264 times, at 1.2× the cost and more control false preferences. Many
  pairs in one context (the in-session setup of rounds 1–4) agrees with itself 32/44 with 11
  outright flips. Absolute per-side scores (1–10, one drawing at a time) give the same
  drawing's twin a different integer on 5 of 6 controls and tie a third of the real pairs.
- **Identical controls, not jittered.** A single judge invents a difference on 1 of 4–6
  pixel-identical pairs (the floor); the 2.5 % jitter is invisible except on one pair. The
  panel rule and both orders each take the floor to 0 in every run measured.

**Never mix ballots across protocols.** The in-session panel and the API panel agree on 36–37
of 44 and the in-session setup is the noisy one. If a comparison's two sides were judged
differently, re-judge both. Earlier rounds compare to round 5 only after re-judging. Rounds 1–3 are re-judged under this protocol (SR-2131,
`RESULTS_REJUDGE_R1_R3.md`): no headline reversed, 15 of 89 pairs moved to or from TIE.

## Per-PR regression guard (every sch_gd / placement / wiring PR)

The PR regenerates the emit goldens (`SCH_GD_UPDATE_GOLDENS=1`) — the single-sheet
`<fixture>.canon.sch` and, since SR-2436, the hierarchical `hier/<fixture>__<sheet>.canon.sch` (one per
sub-sheet, planner pages included, plus `<fixture>__root`) — so base-vs-head sheets are already in git.
From `experiments/authoring_ab_1792/`:

```bash
H=harness; PY=../../kicad_mcp/.venv/bin/python; W=$HOME/tmp/judge_$PR          # any scratch dir outside the repo
BASE=$(git merge-base origin/main HEAD)
# 1. the sheets the PR changed — flat and hier/ alike; a hierarchical golden is one file per sub-sheet,
#    so the sub-sheets a PR moved land here under their <fixture>__<sheet> name (a deleted page: base only)
mkdir -p $W/base $W/head
for f in $(git diff --name-only $BASE HEAD -- ../../kicad_mcp/tests/goldens/sch_gd_emit/ | grep canon.sch); do
  git show $BASE:$f > $W/base/$(basename $f) 2>/dev/null || rm -f $W/base/$(basename $f)   # absent on base: new page
  [ -f ../../$f ] && cp ../../$f $W/head/                                                  # absent on head: deleted page
done
# 2. render large enough to read (a 108x90 px drawing made round-4 judges confabulate a wire).
#    --project reads a golden dir as sheet SETS: each <fixture>__<sheet> renders on its own under that
#    stem, a plain <fixture>.canon.sch renders as before, and <fixture>__root is never rendered (sheet
#    boxes, no circuit — SR-2389 protocol step 1; add --root only to eyeball it, it is not a pair)
$PY $H/render_sheets.py $W/png/base --project $W/base;  $PY $H/render_sheets.py $W/png/head --project $W/head
# 3. blind pairs, seeded sides, identical controls, sealed key (every pair is judged; the SR-3584
#    salience floor is opt-in, see below)
$PY $H/compose_pairs.py $W/pairs --modality schematic --controls 4 base=$W/png/base head=$W/png/head
# 4. judge: Opus on the image and on its mirror
for b in $W/pairs/batch*; do
  $PY $H/judge_api.py $b --out $W/j_std/$(basename $b) --judges j1=claude-opus-5-6          --max-usd 3 --key-file ~/.secrets/anthropic_key
  $PY $H/judge_api.py $b --out $W/j_mir/$(basename $b) --judges j1_mirrored=claude-opus-5-6 --max-usd 3 --key-file ~/.secrets/anthropic_key
done
# 5. unseal and tally; exit 1 = a control drew a preference, do not trust this batch
$PY $H/judge_report.py $W/pairs --head head --runs $W/j_std $W/j_mir
```

Paste the tally and the per-pair lines into the PR. **Reading it:**

- **The salience floor (SR-3584) is OFF by default — do not use it to discard pairs.** `compose_pairs.py
  --salience-floor 0.065` measures each schematic pair (`harness/salience.py`: the share of the
  drawing's ink that changed, at 1,400 px, after registering the two crops) and scores a pair under the
  floor as an unjudged TIE. It was calibrated on two ballots (SR-3432 label nudges 0.001–0.035, all human
  TIE; SR-3281 crystal wiring ≥ 0.127, human picked 35/36) and then **failed its first new test**: on
  ballot 3 (SR-3598) every one of 39 single-defect pairs scored 0.003–0.045, below the floor, yet the
  human saw the defect on 33 and the judge agreed with the human on 32 (no opposite calls). Ink changed
  does not tell a defect a reader sees from a nudge nobody sees; the judge does. Read the score as a
  reported number at most. The SR-3584 history re-tally (SR-2301's drift regression vanishing, SR-2403/SR-2350
  head wins becoming TIEs) used the floor and is not a finding.

- `head wins >= base wins` with controls clean → ship. TIEs are the normal result for a
  subtle change; the instrument resolves about ±3 pairs in 44.
- `base wins > head wins + 2` → a regression the rulers did not see; read the losing pairs'
  reasons before arguing with the verdict.
- Fewer than 8 changed sheets → the tally cannot reach significance; report it anyway, as
  evidence not a gate.
- A changed sheet the PR did not intend to change is itself a finding (SR-1472, SR-1548).
- A hierarchical golden is judged **per sub-sheet** (SR-2389: the per-sheet lens reads a sub-sheet's
  defects as well as a golden's; the whole-project stack sees one defect in five). The root is never
  a pair. A `<fixture>__<sheet>` stem `compose_pairs.py` reports as `unpaired` means the partition
  changed (a planner page added or dropped, a sheet renamed) — that is not a legibility pair; report
  it as a partition change and use `--group-splits` only when the authored sheets still match.
- A verdict is a legibility preference between two drawings, nothing more. It is not an
  absolute score and two PRs' tallies do not add.

## Multi-sheet projects (SR-2389)

A hierarchical build is judged **sheet by sheet**, never as the whole-project stack rounds 1–6 used
(`compose.sch_panel`): a 9-page design stacked into one pair is sent at ~400 px per page, and on the
SR-2389 arms that stimulus saw one defect of the five the per-sheet pairs resolved (and none of the
regression). Measured on main d1836262 vs main a month earlier, 18 sub-sheets of rp2040_min + the four
`cross_sheet` fixtures: 3 / 13 / 2, controls 0 false preferences in both runs, replicate 21/22 with
0 flips, **$0.016 per pair both orders** — the single-sheet noise floor, at a lower price. Numbers and
ballots: `experiments/authoring_ab_1792/RESULTS_MULTISHEET_2389.md`, `judging/multisheet_2389/`.

```bash
# both arms are built projects (root .kicad_pro + sub-sheets), e.g. from build_project on base and head
$PY $H/render_sheets.py $W/png/base --project $W/build/base/<project>;  $PY $H/render_sheets.py $W/png/head --project $W/build/head/<project>
# then steps 3–5 of the per-PR guard unchanged; stems are <project>__<sheet>, one pair per sub-sheet
```

- **Never pair the root sheet** (`--root` renders it for the eyeball only): it is sheet boxes and
  hierarchical pins, no circuit — a verdict on it is the SR-1422 vacuous-gate shape.
- Partitions must match for stems to pair. When only the real-estate auto-split differs
  (`auto_split` on vs off, or two mains that split a sheet differently), `--group-splits` stacks an
  authored sheet's `X_p1, X_p2 …` pages into one `X.png` and pairs at the authored-sheet grain (the
  SR-2389 B set: split pages beat the unsplit 10–11-part page 2–0–2, so the split is not the defect —
  SR-2407). When the **authored** partitions differ there is no pair: which parts belong on which sheet
  is not a legibility question and this instrument has not been pointed at it.
- The same reading rules: TIEs are the normal result, fewer than 8 changed sheets is evidence not a
  gate, a sheet the PR did not intend to change is a finding. A multi-sheet fixture adds its sub-sheets
  to the tally one each; it does not add a whole-design verdict.

## Round gate (pre-registered rounds, SR-1792 / SR-2005 onward)

Three judges, both orders, one pass (`--judges` STD then MIR below), report the vote split per
cell, not a 2–1 majority as a verdict. `harness/analyze_designs.py NAME=RUN+RUN …` prints the
six metrics for any set of runs and `--unstable` lists the pairs that moved;
`harness/compare_judges.py --verdicts` re-scores the gate cells. About $5.70 per 44-pair round;
a second pass ($11.40 total) only when a cell's vote split decides the round.

```
STD=j1=claude-opus-5-6,j2_mirrored=claude-sonnet-5-5,j3=claude-fable-5-1
MIR=j1_mirrored=claude-opus-5-6,j2=claude-sonnet-5-5,j3_mirrored=claude-fable-5-1
```

**The PCB fab veto comes before the panel (SR-2577).** When exactly one board of a PCB pair is
fab-legal it wins the pair, and both the panel's pick and the final are reported. What
"fab-legal" means is set by the round, in `harness/fab_veto.py`:

- rounds 1–7: exact netlist, 0 KiCad DRC errors, 0 unconnected;
- **round 8 onward:** the above, and `validate_against_fab` has 0 violations, and
  `check_placement` has 0 pad conflicts and no courtyard overlap that KiCad's own
  `courtyards_overlap` confirms (the tool compares bounding boxes, so a part in the corner
  notch of a QFN courtyard reads as an overlap that is not one).

`evaluate.py` writes both readings to `summary.json["fab_veto"]`. A round's analysis script
calls `fab_veto.fab_legal(summary, ROUND)` with its own round number; there is no default.
From round 8 a missing column fails the board ("not measured"), so grade every arm with the
current `evaluate.py`. Past rounds are annotated, never re-scored; a re-run of
`analyze_r7.py` or earlier still gives its recorded verdicts
(`RESULTS_FAB_VETO_2577.md`).

## PCB pairs: the stimulus is a panel stack (SR-2540 / SR-2541 / SR-2544)

A PCB side is **one labelled panel stack per board**, written by `harness/evaluate.py` (or, render
only, `harness/pcb_stimulus.py <board> <out_dir>`) as `_eval/pcb_stack.png`:

| panel | shows |
|---|---|
| `FRONT VIEW` | front-side footprints, silk and fab drawing over every copper layer, pours at 35 % (SR-2146). **Back-side footprints are not drawn here.** |
| `F.Cu`, `In1.Cu` …, `B.Cu` | one panel per copper layer the board has, in stackup order. `B.Cu` is seen **from the top, not mirrored**; back-side footprints are drawn on it (silk + courtyard), so their text reads reversed. |

`prompts/judge_pcb.md` describes exactly this, and the three scripts hold each other to it:
`compose_pairs.py --modality pcb` refuses a side PNG that does not carry the stack's
`silkroute_stimulus` record (so copying `_eval/pcb.png`, as the round 5–7 pipelines did, fails);
`judge_api.py` refuses a PCB pair that is not two stacks, or a prompt that lost the description,
names each side's panels in the request (the layer count varies with the board) and writes
`stimulus_kind` beside `system_sha256` in `api_run.json`. `evaluate.py` reports
`pcb_side_overlap` (back-side footprints, front/back courtyard overlaps, `back_px` drawn in the
front view — 0) next to `pcb_track_visibility` and exits on a non-zero `back_px` over an overlap.
`judging/stimulus_2541/judge_pipeline.sh` is the PCB half of a round pipeline to copy.

- **Why:** rounds 5–7 and the cross-caller pass told the judge "a vertical stack: all layers,
  then F.Cu, then B.Cu" and sent the composite alone; no round showed an inner layer; and round 6
  read 8 decaps on B.Cu under a QFN as "parts piled onto the MCU footprint ... could not be built".
- **Resolution:** the pair is reduced whole to the API's vision limit — 2576 px on the long edge
  **and 4784 visual tokens** of 28 x 28 px (about 3.75 MP; `judge_api.resized_size` is the docs'
  rule, so the size logged as sent is the size judged, SR-2559). One image is an area budget.
  A 2-layer pair is sent at 0.67–0.96 of the 400 dpi render, a 4-layer pair at **0.32–0.56**
  (median 0.37; the composite alone was 0.84–1.0), and a judge's two orders agree less often
  (Opus 29 → 27, Sonnet 28 → 22, Fable 25 → 20 of 33 pairs), so expect more TIEs: 13 of 35
  re-judged pairs moved to TIE, 2 to the opposite side, both on the 4-layer board and both for a
  reason the old image hid. A PCB pair costs about **$0.17** at the round gate, not $0.13.
- **A 4-layer TIE is not evidence the outer layers are the same (SR-2542, SR-2559).** On the planted
  4-layer pairs the stack names an inner-layer defect on 17 of 18 ballots and an outer-layer one
  on 7 of 36 (6.6 px/mm): a decoupling cap moved 10–20 mm draws 0 of 12. Two denser one-image
  layouts were measured on the same pairs and **neither is adopted** — inner layers at half
  scale 12/36 outer and 14/18 inner, every copper layer at half scale 10/36 and 15/18, one panel
  verdict moved in nine, and Sonnet's order consistency fell 8 → 3 and 5 of 9 (it describes a
  plane defect drawn small and calls it a TIE). They stay registered in `pcb_stimulus.LAYOUTS`
  (`SILKREIN_PCB_STIMULUS_KIND`) for a re-measurement; the stimulus is still `pcb_stack_v1`.
- **`--tiles` is what resolves a 4-layer pair, and it is not in the gate yet.** With `--tiles`
  (overview + full-resolution crops) the 13 stack-judged planted pairs were re-judged with
  identical controls (SR-2803, rule pre-registered, passed). On the 4-layer board the three judges
  name an outer-layer defect on **24 of 36** ballots (stack: 7) and an inner-layer one on 18 of 18;
  three of six outer-layer pairs become a panel verdict (stack: none); no panel verdict prefers a
  defect; 8 identical controls draw 0 of 42 ballots off TIE. It is 28.8k input tokens a ballot
  against 5.1k: **$0.12 per 4-layer pair for Opus in both orders, $0.52 at the round gate**. On a
  2-layer pair tiles change nothing (Opus + Sonnet 11 of 16 against 10) and cost $0.22–0.27
  instead of $0.17: do not pass `--tiles` for one. What tiles do not fix: a 3–5 mm open (no
  ratsnest is drawn; that is what the layout rulers are for), and a decoupling cap moved 10–20 mm
  is a panel verdict on 0 of 2 — Opus names it, Sonnet and Fable each read the 20 mm move in one
  order as a part the clean board lacks and prefer the defect. **Rule:** rounds and guards judge
  the stack; when a claim rests on a 4-layer pair the stack tied, re-judge that pair with
  `--tiles` — Opus in both orders for a PR guard, the three-judge panel in both orders for a
  round's claim — with identical controls in the batch, and report it beside the stack verdict,
  never pooled with it. Unmeasured: a replicate, any 4-layer board but daq_node, tiles on
  real (unplanted) pairs. Tables: `RESULTS_TILES_CONTROLS_2803.md`, `RESULTS_STACK_SCALE_2559.md`.
- **What a PCB judge sees, over all 47 planted pairs (SR-3031).** With the plain stack on the 30
  two-layer pairs and tiles on the 17 four-layer ones (two columns, never added): the panel prefers
  the clean board on 16 of 30 and 11 of 17, Opus in both orders on 23 of 30 and 16 of 17, neither
  ever the defect, identical controls clean on every board. Opus sees plane damage, a far crystal,
  an unrouted or far decap, a connector off the edge, pointless vias, all rails narrowed and a long
  open; nobody sees a 3–5 mm open, one rail narrowed on a 2-layer board, or 22 mm of square
  corners, and on a long open Fable prefers the board with the net missing in both orders. A PCB
  verdict is a craft and plane-integrity reading that sits after the fab veto; a TIE is not
  evidence of no regression. No PCB per-PR guard is adopted yet (SR-2543: its noise floor on real
  pairs is unmeasured). Tables: `experiments/judge_planted_defects_2542/RESULTS_REST_3031.md`.
- **A second engineer ballot on PCB pairs (SR-2547, 2026-11-29; 22 pairs, 19 judged).** Against the
  panel on the stack: 11 agree, 6 moved to or from TIE, 2 opposite (0.58, exact 95 % interval
  0.33–0.80); the first anchor's 13 PCB pairs were 6 / 6 / 1. Fab-clean arm pairs: 4 / 2 / 1 of 7
  (2-layer 3 / 2 / 1 of 6; one judged 4-layer pair). Near-clean 4-layer: 1 / 2 / 1 of 4. Planted:
  6 / 2 / 0 of 8, and neither the engineer nor the panel prefers a planted board. Both opposite
  calls are 6 of 6 ballots. A panel TIE on a fab-clean pair is not "equal": the engineer decided
  2 of 3. Nine of the engineer's 20 reasons ask for EM / PDN numbers, including all five judged
  4-layer arm pairs. Agreement is not lower on pairs whose reasons the prompt has no words for
  (7 of 11 against 4 of 8), so the prompt is unchanged. One engineer, one pass. Tables:
  `experiments/human_anchor_2547/RESULTS.md`. The unjudged pair was bought in SR-3115 (2026-12-10)
  and agrees: 12 / 6 / 2 of 20, fab-clean arm pairs 5 / 2 / 1 of 8.
- **The wording that ballot proposed was measured and is not adopted (SR-3115, 2026-12-10).** Four
  lines: pour as an emissions measure, board size and connector edge set by an unseen enclosure, a
  decap on the back as good as on the front, TIE when only a measurement would settle it. On the
  ballot's 20 pairs and 4 identical controls, Opus and Sonnet in both orders (Fable on 4 pairs
  only, so the panel is fixed on 15 of 20): the pre-registered rule fails on one planted pair
  (decap moved 10 mm, panel clean → TIE through a Fable order split); against the engineer Opus is
  13 → 12 of 19 and Sonnet 7 → 8; Sonnet ties more (12 → 15 of 24) and its orders agree less
  (18 → 15); controls 0 of 16 off TIE. No judge ever uses the measurement clause, and the three
  both-order moves are away from the engineer. Tables: `RESULTS_PROMPT3_3115.md`.
- **Board PRs (SR-3180):** `layout-ruler-guard`'s "Pair it with the PCB judge" runs this per-PR
  protocol on the guard's boards with `judge_api.py --targeted` (crystal / connector fields, off by
  default, PCB pairs only; never pooled with untargeted ballots).
- **Earlier PCB ballots are a different instrument.** Compare a new round's PCB cells to rounds
  5–7 only through `RESULTS_STIMULUS_2541.md`, which re-judges those pairs under the stack.
  The sealed round-4 pairs (`~/silkroute-eval-data/r4_pairs`) hold the old three-panel PCB images:
  `judge_api.py` now refuses them, so a recalibration covers the schematic pairs until the PCB
  ones are recomposed from stacks.

## Monthly drift check

Render the 101 goldens on today's `main` and on `main` a month ago, pair them, judge with the
per-PR guard (Opus, both orders, identical controls). Fixtures that moved are the month's net
effect on legibility. Pair only the sheets whose PNGs differ in pixels: most golden diffs are
coordinates KiCad draws identically (72 of 100 since round 6 in the first run), and judging them buys
guaranteed TIEs. Adding the last round's base as a third commit attributes the change to a round.
First run (SR-2301, `RESULTS_DRIFT_2026-10-30.md`): 131 pairs, 262 ballots, $2.99; it found SR-2310, a
regression that had merged green.

## When to recalibrate

Only when a judge model or a prompt changes: re-run STD and MIR on the sealed round-4 pairs
(`~/silkroute-eval-data/r4_pairs`, ≈ $6) and check the noise floor above still holds. Not
nightly, not per PR.

## Rules

- **Never inside a search loop.** Judges are the held-out check at the end of a lane, never
  the cost a search minimises. Seal a fixture set the search never sees.
- **Key handling:** `--key-file ~/.secrets/anthropic_key`, never `export ANTHROPIC_API_KEY` in a
  profile (every session on the box would bill, and the claude.ai connectors switch off).
  `--max-usd` on every run; the bound is 3–5× the actual spend. `max` effort needs
  `--max-tokens 24000` or more than half the ballots truncate.
- **Do not read `key.json`** until the ballots are in; `judge_report.py` is the only reader.
- **Re-runs are idempotent** — a crashed run is resumed by the same command, nothing is
  re-bought.
- **One human anchor exists (SR-2139, 22 pairs, 2026-10-18).** The user's blind ballot agrees
  with the three strong judges wherever they disagree with Haiku (4 of the 5 pairs the human
  decided; Haiku 1), both controls TIE, and the only opposite-side call is one PCB pair where the
  human prizes 45° traces (`RESULTS_JUDGE_DESIGNS.md`, "The anchor ballot"). The human says
  TIE on half the real pairs the judges rank: a judge LEFT/RIGHT where a human would say TIE is
  the normal disagreement; a judge on the opposite side is the one to investigate. The PCB
  prompt now names trace geometry (SR-2145: 45°/curved bends, connectors on the edge, a pour is
  not a merit); ballots before SR-2145 were bought under the old wording, and `api_run.json`
  carries the prompt hash; SR-2180 re-judged the round-4 and round-5 PCB pairs under the new one
  (18/22 and 22/26 agree, 0 control false prefs, no gate changes state —
  `RESULTS_PROMPT2_2180.md`). Any further prompt change is a pre-registration amendment, not a
  judging-time tweak. Everything else here is still
  self-consistency; extend the anchor rather than substituting a model.
- Arms (agent runs) stay on the subscription: one Opus arm costs ~$16 on the key (SR-2082).

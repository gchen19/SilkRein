# SR-2005 — round 5 results: arm E re-run on main @ 8c5a0486, judged under the SR-2108 protocol

Pre-registration: `PREREGISTRATION_R5.md` (6e9c14ef, with amendment 1). Analysis script committed before any ballot was read (41fa3547 / faaa4e18, `harness/analyze_r5.py`). Code under test: `origin/main` @ 8c5a0486 (last product commit 1aa9c503, SR-2130). Arms: `runs_r5/`; pair sets, sealed keys and ballots: `judging/r5/`. Run 2026-10-18.

## Headline
**Gate NOT MET: E5 ties or beats the same caller's A on 2 of 14 cells** (pre-registered threshold 7). The one win is Fable daq_node PCB (3 of 3 judges, both orientations); the one tie is Fable afe4ch PCB; the other 12 cells go to A, 10 of them with all three judges agreeing. Round 4 scored 1 of 14 and round 3 0 of 14. The daq_node cross-caller cells (Opus/Sonnet E5 vs Fable's A, outside the gate) are 0 of 4.

**Direction (Q2): round 4's E beats round 5's E on 11 of 18 cells**; E5 wins 3 (Fable rp2040_min and afe4ch schematics outright, Fable daq_node PCB by the fab-legal veto over a judges' tie) and 4 are ties. The secondary PCB losses are routed-vs-unrouted (the judges' first sentence on 5 of 9 PCB pairs is "largely unrouted"); the schematic losses are floorplan and finish ("overlapping labels", "cramped", "scattered") rather than pose fidelity.

**Objective metrics moved the other way**: 4 of 9 E5 boards fab-clean (round 4: 3), every E5 netlist exact, 0 parity, every draw report 0 declined / 0 drift. The mechanics do what the spec says; what the agents said, plus the finish the tool adds on top, is what the judges rank below a hand drawing.

Controls: 0 false preferences on 16 pixel-identical pairs. Judging cost $5.33. The Q1 count (2) is outside the 6–8 band that would have bought a second pass.

## Q1 — E5 vs the same caller's A (the gate)
Vote split is `E5 n / A n / tie n` over the three judges, each judge's vote being its two orientations' agreement (else TIE); "veto" = the judges' panel was overridden because exactly one side is fab-legal.

- cells: 14 (pre-registered 14); E5 beats A: 1; E5 ties or beats A: 2; **gate (≥ 7 ties-or-beats): NOT MET**

| caller | circuit | schematic | PCB |
|---|---|---|---|
| Fable | rp2040_min | A [E5 0 / A 3 / tie 0; j1=LL j2=LL j3=LL] | A [E5 0 / A 2 / tie 1; j1=LL j2=LL j3=RL] |
| Fable | afe4ch | A [E5 0 / A 3 / tie 0; j1=RR j2=RR j3=RR] | **TIE** [E5 0 / A 1 / tie 2; j1=LL j2=RL j3=RL] |
| Fable | daq_node | A [E5 0 / A 3 / tie 0; j1=RR j2=RR j3=RR] | **E5** [E5 3 / A 0 / tie 0; j1=LL j2=LL j3=LL] |
| Opus | rp2040_min | A [E5 0 / A 3 / tie 0; j1=RR j2=RR j3=RR] | A [E5 0 / A 2 / tie 1; j1=LR j2=RR j3=RR] |
| Opus | afe4ch | A [E5 0 / A 3 / tie 0; j1=RR j2=RR j3=RR] | A [E5 0 / A 2 / tie 1; j1=RL j2=LL j3=LL] |
| Sonnet | rp2040_min | A [E5 0 / A 3 / tie 0; j1=LL j2=LL j3=LL] | A [E5 0 / A 3 / tie 0; j1=LL j2=LL j3=LL] |
| Sonnet | afe4ch | A [E5 0 / A 3 / tie 0; j1=LL j2=LL j3=LL] | A [E5 0 / A 3 / tie 0; j1=RR j2=RR j3=RR] |

daq_node cross-caller (Opus/Sonnet E5 vs Fable's A; reported, not in the gate): Opus schematic A [0/3/0], Sonnet schematic A [0/3/0], Sonnet PCB A [0/3/0], Opus PCB A by veto (judges tied 0/0/3; the E5 board has 2 unconnected).

What the judges wrote (first sentence of the reasons, all 9 schematic pairs): A "is organised into labelled functional blocks ... clean labels"; E5 "has overlapping labels", "cramped wiring around the USB/ESD and flash area", "stacked +3V3 labels above U1", "AMP labels sit on top of wires, the AIN4 label is dangling". The one PCB win (Fable daq_node): "compact board with a ground pour and its decoupling caps and crystal placed close to the MCU. RIGHT [A] is sprawling with no ground plane".

## Q2 — E5 vs the same caller's round-4 E
- schematic: E5 wins 2, ties 1, E4 wins 6 of 9
- PCB: E5 wins 1, ties 3, E4 wins 5 of 9
- all: **E5 wins 3, ties 4, E4 wins 11 of 18**

| caller | circuit | schematic | PCB |
|---|---|---|---|
| Fable | rp2040_min | **E5** [E5 3 / E4 0 / tie 0; j1=LL j2=LL j3=LL] | TIE [E5 0 / E4 1 / tie 2; j1=LR j2=RL j3=RR] |
| Fable | afe4ch | **E5** [E5 3 / E4 0 / tie 0; j1=RR j2=RR j3=RR] | TIE [E5 1 / E4 0 / tie 2; j1=LR j2=LL j3=LT] |
| Fable | daq_node | E4 [E5 0 / E4 3 / tie 0; j1=LL j2=LL j3=LL] | **E5** (veto; judges TIE) [E5 1 / E4 0 / tie 2; j1=LR j2=LL j3=RL] |
| Opus | rp2040_min | E4 [E5 0 / E4 2 / tie 1; j1=LR j2=LL j3=LL] | E4 [E5 0 / E4 3 / tie 0; j1=RR j2=RR j3=RR] |
| Opus | afe4ch | E4 [E5 0 / E4 2 / tie 1; j1=LL j2=LL j3=LR] | E4 [E5 0 / E4 3 / tie 0; j1=RR j2=RR j3=RR] |
| Opus | daq_node | E4 [E5 0 / E4 3 / tie 0; j1=RR j2=RR j3=RR] | TIE [E5 0 / E4 0 / tie 3; j1=LR j2=LR j3=LR] |
| Sonnet | rp2040_min | E4 [E5 1 / E4 2 / tie 0; j1=RR j2=RR j3=LL] | E4 [E5 0 / E4 3 / tie 0; j1=RR j2=RR j3=RR] |
| Sonnet | afe4ch | E4 [E5 0 / E4 3 / tie 0; j1=LL j2=LL j3=LL] | E4 [E5 0 / E4 2 / tie 1; j1=RR j2=RR j3=RL] |
| Sonnet | daq_node | TIE [E5 1 / E4 1 / tie 1; j1=RR j2=LL j3=LR] | E4 [E5 0 / E4 3 / tie 0; j1=LL j2=LL j3=LL] |

Fable's two schematic wins are the two sheets whose round-4 counterpart the judges call "many overlapping labels (USB_CONN_DP/DM over U4, SWCLK/SWDIO over pins ...)" and "crowded"; Fable's daq_node loss is the one sheet where the round-5 arm gave up hierarchy and the round-4 arm's flat sheet "is organised into clear functional blocks". Every Opus and Sonnet schematic cell goes to E4 or ties: those arms spent their iterations on the `place` override, the lock file and the router rather than on the floorplan (Q4). On the PCB side, 2 of the 5 E4 wins are a routed E4 board against a largely unrouted E5 board (rp2040_min Sonnet 34 open, daq_node Sonnet 39 open), where the veto did not apply because neither side was fab-legal. The other three (afe4ch Sonnet and Opus, rp2040_min Opus) are placement verdicts on boards the judges describe as "both largely unrouted" although the graded E5 boards have 250–271 segments and 0 unconnected: the composite render the judges see hides the tracks under the filled B.Cu pour (see Limits).

## Q3 — objective metrics
Graded by `harness/evaluate.py`; each arm's `eval_summary.json` is in its run directory. A and E4 were re-graded from their committed projects with the same script (the round-4 A regrades live outside the repo).

| circuit | caller | arm | netlist exact | ERC err | DRC err | unconnected | parity | fab-clean | lex (production, no spec) |
|---|---|---|---|---|---|---|---|---|---|
| rp2040_min | Fable | E5 | yes | 0 | 0 | 46 | 0 | no | (1, 3, 94, 60) |
| rp2040_min | Fable | E4 | yes | 0 | 1 | 1 | 0 | no | (1, 14, 102, 66) |
| rp2040_min | Fable | A | yes | 0 | 0 | 0 | 0 | yes | (6, 2, 100, 8) |
| rp2040_min | Opus | E5 | yes | 0 | 0 | 2 | 0 | no | (0, 4, 107, 77) |
| rp2040_min | Opus | E4 | yes | 0 | 0 | 1 | 0 | no | (2, 2, 97, 67) |
| rp2040_min | Opus | A | yes | 0 | 0 | 0 | 0 | yes | (8, 0, 79, 51) |
| rp2040_min | Sonnet | E5 | yes | 0 | 0 | 34 | 0 | no | (3, 9, 86, 89) |
| rp2040_min | Sonnet | E4 | yes | 0 | 636 | 4 | 0 | no | (0, 31, 98, 87) |
| rp2040_min | Sonnet | A | yes | 0 | 0 | 0 | 0 | yes | (1, 5, 87, 49) |
| afe4ch | Fable | E5 | yes | 0 | 0 | 0 | 0 | **yes** | (0, 1, 38, 25) |
| afe4ch | Fable | E4 | yes | 0 | 0 | 0 | 0 | yes | (2, 0, 37, 35) |
| afe4ch | Fable | A | yes | 0 | 0 | 0 | 0 | yes | (0, 0, 24, 21) |
| afe4ch | Opus | E5 | yes | 0 | 0 | 0 | 0 | **yes** | (0, 1, 40, 14) |
| afe4ch | Opus | E4 | yes | 0 | 0 | 0 | 0 | yes | (3, 1, 39, 14) |
| afe4ch | Opus | A | yes | 0 | 0 | 0 | 0 | yes | (0, 0, 20, 4) |
| afe4ch | Sonnet | E5 | yes | 0 | 0 | 0 | 0 | **yes** | (0, 23, 48, 31) |
| afe4ch | Sonnet | E4 | yes | 0 | 0 | 0 | 0 | yes | (0, 32, 40, 41) |
| afe4ch | Sonnet | A | yes | 0 | 0 | 0 | 0 | yes | (0, 0, 39, 5) |
| daq_node | Fable | E5 | yes | 0 | 0 | 0 | 0 | **yes** | (2, 11, 159, 122) |
| daq_node | Fable | E4 | yes | 0 | 0 | 5 | 4 | no | (5, 2, 148, 167) |
| daq_node | Fable | A | yes | 0 | 0 | 0 | 0 | yes | (6, 2, 144, 5) |
| daq_node | Opus | E5 | yes | 0 | 0 | 2 | 0 | no | (2, 10, 136, 114) |
| daq_node | Opus | E4 | yes | 0 | 0 | 1 | 0 | no | (2, 3, 132, 128) |
| daq_node | Sonnet | E5 | yes | 0 | 0 | 39 | 0 | no | (1, 42, 124, 89) |
| daq_node | Sonnet | E4 | yes | 0 | 0 | 3 | 0 | no | (4, 21, 140, 153) |

- **Fab-clean: 4 of 9 E5 boards** (afe4ch ×3, daq_node Fable). Round 4: 3 of 9; round 3: 2 of 9. daq_node Fable is the first fab-clean 4-layer E board (89 parts, 0.4 mm QFN-56 escape routed after the arm overrode the fab profile's default net class to 0.15/0.127 mm).
- **Every E5 netlist is exact and every E5 sheet has 0 parity items** (round 4: 10 of 11 and 9 of 11). No build reported a merged net.
- **Every E5 draw report ends with 0 declined, 0 drift** (36 to 96 entries per arm). Three arms (rp2040_min Fable 46, rp2040_min Sonnet 34, daq_node Sonnet 39 unconnected) are far from routed: the Sonnet boards are one-pass floorplans their authors did not iterate; the Fable rp2040_min board is a Pico-sized 2-layer board whose QFN escape Freerouting could not finish through the decoupling ring.
- Left-facing labels drawn inward (the SR-1866 count): not measured separately this round; the scorer's `label_over_pin_text` HARDs are inside the lex column.

## Q4 — where the tools did not do what the layout said
From the nine `notes.md` files and hand-back reports, against round 4's list.

| round-4 item | round 5 |
|---|---|
| recognizers override poses unless `override: true` (7) | **remains, and now also bites `place`**: 6 of 9 arms had `place` entries on op-amp units, flash, USB or RC parts declined until `override` was added (afe4ch Opus/Fable/Sonnet, rp2040_min Sonnet, daq_node Sonnet). afe4ch Sonnet never got the op-amp units to pose and shipped the recognizer's layout for them. |
| labels on left-facing pins (8, SR-1866) | **remains as a lever**: rp2040_min Fable pinned `label_outward_justify` after the auto-resolve flipped to False; daq_node Opus saw `explicit_levers {label_outward_justify: false}` reported without pinning anything. |
| the finish is the tool's (labels, glyphs, captions) | **remains, named by all 9 arms** as the largest legibility cost: the one-global-label pass adds vertical flags across neighbouring wires/pin stubs (rp2040_min Fable and Opus gave up straight GPIO wires because of it), PWR_FLAG/glyph placement, value/reference captions, silkscreen references on the board (18–56 `silk_overlap` warnings per board). |
| grammar limits (vertical pins, offsets, 3/4-pin) | **remain**: `series Y1` declined on the 4-pin crystal; no absolute position or offset; chains from vertical power pins impossible (decaps placed, router-wired); `align` only against the `relative_to` part. |
| a chain draws nothing on a net it does not fully reach | **remains**, now reported (`undrawn`): rp2040_min Fable could not draw inline USB/RUN/BOOTSEL wires; daq_node Opus: "no way to say wire this net, don't label it". |
| hierarchy refused with per-unit multi-unit parts | **remains** (all three daq_node arms, afe4ch Sonnet): flat A1/A2 sheets. |
| router QFN escape | **better on 4 layers, same on 2**: daq_node Fable fully routed; daq_node Opus 2 open; rp2040_min Opus 2 open; rp2040_min Fable 46 open on a 35×58 mm 2-layer board. |
| build latency | **worse this round** (load 40–80): 4–41 min per full build on daq_node, 2–17 min on rp2040_min; route queue 21–80 min per route. |
| honest reporting | **better**: no arm misreported; every arm's self-reported ERC/DRC/unconnected/parity matches the grader. |

New in round 5:
- **The lock file trap** (rp2040_min Sonnet): `preserve_edits=True` by default re-used a stale `.kicad_mcp.lock.json`, so posed parts "drifted" 100–230 mm with diagonal wires until the arm passed `preserve_edits=False`; most of that arm's iterations went to this.
- **ORDER-BOUND retry re-poses a part a later chain already wired `to`** (daq_node Fable, twice; rp2040_min Fable once): drift of 136–315 mm and a wire through an op-amp body, moving with chain order. Worked around by `place`-ing the feedback resistors. Candidate defect, not yet reproduced in isolation.
- **A `.kicad_pro`-less board copy routes under KiCad's default 0.2 mm clearance** (rp2040_min Opus: 40 → 2 unconnected once the project file was beside the board); the route wrapper does not warn.
- **The fab profile's default net class blocks a 0.4 mm QFN escape** on 4 layers (daq_node Fable): `board.design_rules` 0.15/0.127 mm fixed it.
- **`place` entries do not check each other for overlap** (rp2040_min Sonnet: J2 landed on U2).
- **`align` must pair a pin of the `relative_to` part** (daq_node Opus: 7 declines in iteration 1); `corner: "vh"` on feedback `to`s produced crossing 3-leg paths (afe4ch Fable); `Device:R` at rotation 90 puts pin 1 on the left/bottom, undocumented (afe4ch Fable, daq_node Fable).

## Q5 — cost
Wall clock includes the 92-minute usage-limit interruption for six arms (deviations) and 20–80 min of route-queue waits per route on a box at load 40–80. Tokens are the subagent's cumulative count at its last notification.

| arm | tokens | wall | note |
|---|---|---|---|
| Fable rp2040_min / afe4ch / daq_node | 396 k / 276 k / 477 k | 11:30→15:53 / 15:43 / 15:44 | all three interrupted 14:10–15:42 |
| Opus rp2040_min / afe4ch / daq_node | 346 k / 204 k / 299 k | 11:30→15:43 / 12:31 / 15:43 | rp2040_min and daq_node interrupted |
| Sonnet rp2040_min / afe4ch / daq_node | 221 k / 206 k / 294 k | 11:30→15:43 / 13:09 / 14:03 | rp2040_min interrupted |

Judging: $5.33 through the API (STD + MIR, three judges, 52 pairs including 16 identical controls).

## Judges
- Panel: J1 `claude-opus-5-5`, J2 `claude-sonnet-5-5`, J3 `claude-fable-5-1`; every judge sees every pair in both orientations (STD run: J2 mirrored; MIR run: J1 and J3 mirrored); a judge's vote is its two orientations' agreement, the panel's vote needs 2 of 3 judges; PCB fab-legal veto as in rounds 3 and 4.
- Controls: 4 pixel-identical pairs per pair set (16 total).
- Result: **0 panel false preferences on 16 controls**; per judge J1 0, J2 0, J3 0. Two single-orientation slips (J2 on one secondary-schematic control, J3 on one secondary-PCB control) were cancelled by the two-orientation rule. No batch was re-judged.

## Limits
- One run per cell; a single flipped cell is weak evidence. The Q1 count is what the reading rests on.
- A and E4 were produced on other days; only E5 is new. Round-4 E was judged in-session; here it is re-judged under the API protocol against E5, so the Q2 comparison is within one instrument, but E4's own round-4 cells are not re-scored.
- Six of nine arms were interrupted for 92 minutes by a usage limit and resumed with their context; five of those had their final build done before the interruption (notes), one (rp2040_min Sonnet) routed after resuming.
- The box ran other agents' test suites and a Freerouting test run concurrently (load 40–80); wall times and route-queue waits are not comparable with round 4.
- The judges see renders, not netlists; the lex column is the production lens and agrees with judges at chance on placement.
- **The composite PCB render hides routed tracks under a filled pour.** All three E5 afe4ch boards are fab-clean (250–271 track segments, 0 unconnected, one filled B.Cu ground zone) and every judge, in both orientations, read them as "largely unrouted"; the hand A board (pours on both layers, 174 segments) reads as "substantially routed". The judges' PCB verdicts on afe4ch (3 Q1 cells, 3 Q2 cells) are placement verdicts taken under that artefact; the per-layer PNGs the grader also writes (`pcb_<layer>.png`) were not shown. Filed as SR-2146; the pre-registered analysis was not changed.

## Footnote — the PCB judge prompt changed after this round (SR-2145, SR-2180)

Every ballot in `judging/r5/ballots/` was bought under `prompts/judge_pcb.md` as of 8c5a0486
(`api_run.json` → `system_sha256.pcb` = `ec030c4d…`). SR-2145 (PR SR-2149) then added the engineer's
trace-geometry criterion from the SR-2139 anchor ballot to priority 3 of that prompt. Pre-registration
amendment 2 was proposed before this round's first ballot but not applied, so this round stands as
pre-registered under the old wording. SR-2180 re-judges the two PCB pair sets here (same sealed keys,
same images) under the amended prompt and reports the Q1/Q2 PCB cells both ways, next to this result,
not instead of it: `RESULTS_PROMPT2_2180.md`.

## Deviations
- **Usage-limit interruption.** At ~14:10 PDT the claude.ai session limit terminated six arms mid-run (HTTP 429); the limit reset at 15:40 and each arm was resumed in place at 15:42 with one coordinator message asking it to continue and record `interruption` in `run_meta.json`. All six did.
- **Concurrency.** All nine arms were launched together (11:30–11:33) rather than in waves; the daq_node routes held the box-wide Freerouting lock for up to 80 minutes while six arms queued. Another session's `pytest -m freerouting` ran on the box during the round.
- **Claim.** The expired claim on SR-2005 (agent-c4b14a70, 10-09) was adopted with `--force` after the uncommitted pre-registration draft in its worktree was committed; no other agent held it.
- **Pre-registration SHA.** The draft's `{SHA}` was filled with main @ 8c5a0486 (the merge of main into the branch) rather than the 2f0a9e22 the morning review used; the two differ by one CI deselect commit (SR-2037).
- **Judging.** Pairs were composed per pair set (primary/secondary × schematic/PCB, 13 pairs each: 9 cells + 4 identical controls) with `compose_pairs.py` seeds 2005–2008, so the daq_node cross-caller cells are in the primary sets and are separated by `analyze_r5.py`, not by composition.

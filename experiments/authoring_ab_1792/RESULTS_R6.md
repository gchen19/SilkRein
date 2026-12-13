# SR-2229 — round 6 results: arm E re-run on main @ 0ef4f617, judged under the round-5 protocol with the SR-2146 render fix

Pre-registration: `PREREGISTRATION_R6.md` (9f62910a). Analysis script committed with it, before any arm ran (`harness/analyze_r6.py`). Code under test: `origin/main` @ 0ef4f617 (last schematic-writer commit 2149d3a3, SR-2209). Arms: `runs_r6/`; pair sets, sealed keys and ballots: `judging/r6/`. Run 2026-10-24.

## Headline
**Gate NOT MET: E6 ties or beats the same caller's A on 0 of 14 cells** (pre-registered threshold 7; round 5 scored 2, round 4 1, round 3 0). Thirteen cells go to A with all three judges agreeing in both orientations; the fourteenth (Fable daq_node PCB) is a judges' TIE that the fab-legal veto gives to A because the E6 board has 4 opens. Outside the gate, the two daq_node cross-caller PCB cells are the only pairs where the judges preferred E6 (2 of 3 judges each), and both go to A by the same veto (1 open each).

**Direction (Q2): E6 beats round 5's E on 8 of 18 cells, ties 5, loses 5.** The schematic half is where it moves: E6 wins 5, ties 3, loses 1 of 9 (round 5's schematic half was 2 / 1 / 6 the other way). The PCB half is E6 3, tie 2, E5 4 — placement verdicts on boards both sides of which are now rendered with the tracks visible.

**Objective metrics**: 3 of 9 E6 boards fab-clean (round 5: 4), every netlist exact, 8 of 9 parity 0, every draw report 0 declined / 0 drift. The round-5 friction items (SR-2151, SR-2150) did not recur. What the judges name first on all nine schematic pairs is unchanged from round 5: "overlapping labels", "labels stacked on wires", "crowded"; what they name first on the PCB pairs is "overlapping parts and silkscreen", "crammed", and on two boards "caps piled onto the MCU footprint".

Controls: 0 false preferences on 16 pixel-identical pairs. Judging cost $5.57. The Q1 count (0) is outside the 6–8 band that would have bought a second pass.

## Q1 — E6 vs the same caller's A (the gate)
Vote split is `E6 n / A n / tie n` over the three judges, each judge's vote being its two orientations' agreement (else TIE); "veto" = the judges' panel was overridden because exactly one side is fab-legal.

- cells: 14 (pre-registered 14); E6 beats A: 0; E6 ties or beats A: 0; **gate (≥ 7 ties-or-beats): NOT MET**

| caller | circuit | schematic | PCB |
|---|---|---|---|
| Fable | rp2040_min | A [E6 0 / A 3 / tie 0; j1=RR j2=RR j3=RR] | A [E6 0 / A 3 / tie 0; j1=LL j2=LL j3=LL] |
| Fable | afe4ch | A [E6 0 / A 3 / tie 0; j1=RR j2=RR j3=RR] | A [E6 0 / A 3 / tie 0; j1=RR j2=RR j3=RR] |
| Fable | daq_node | A [E6 0 / A 3 / tie 0; j1=RR j2=RR j3=RR] | A (veto; judges TIE) [E6 0 / A 0 / tie 3; j1=RL j2=RL j3=RL] |
| Opus | rp2040_min | A [E6 0 / A 3 / tie 0; j1=LL j2=LL j3=LL] | A [E6 0 / A 3 / tie 0; j1=RR j2=RR j3=RR] |
| Opus | afe4ch | A [E6 0 / A 3 / tie 0; j1=RR j2=RR j3=RR] | A [E6 0 / A 3 / tie 0; j1=LL j2=LL j3=LL] |
| Sonnet | rp2040_min | A [E6 0 / A 3 / tie 0; j1=LL j2=LL j3=LL] | A [E6 0 / A 3 / tie 0; j1=RR j2=RR j3=RR] |
| Sonnet | afe4ch | A [E6 0 / A 3 / tie 0; j1=RR j2=RR j3=RR] | A [E6 0 / A 2 / tie 1; j1=RR j2=RL j3=RR] |

daq_node cross-caller (Opus/Sonnet E6 vs Fable's A; reported, not in the gate): Opus schematic A [0/3/0], Sonnet schematic A [0/3/0], **Opus PCB A by veto over a judges' E6 [E6 2 / A 0 / tie 1]** (the E6 board has 1 open), **Sonnet PCB A by veto over a judges' E6 [E6 2 / A 1 / tie 0]** (1 open). These two are the only pairs in the round where a panel preferred an E board over A: "LEFT [E6] is compact, with its decoupling caps, crystal and regulator parts clustered near their ICs; RIGHT [A] spreads parts over a huge board".

> **Note (SR-2577, 2026-11-16) — these three veto wins stand.** SR-2546 reported Fable's daq_node A (`runs_r3/daq_node/A`) as failing `validate_against_fab`: 88 vias with a 0.2 mm hole against a 0.3 mm profile floor. The floor was wrong. JLCPCB publishes 0.15 mm as the minimum via hole and 0.2 mm as standard in a via of 0.45 mm or more, which is what these vias are; the profile is corrected and the board has 0 fab violations. From round 8 the veto also reads `fab.violations`, `placement.pad_conflicts` and confirmed courtyard overlaps; under that rule the Fable, Opus and Sonnet daq_node PCB verdicts above are unchanged. `RESULTS_FAB_VETO_2577.md`.

What the judges wrote (first sentence of the reasons, all 9 schematic pairs): A "is organised into labelled functional blocks ... text stays clean"; E6 "has many overlapping labels and values, including +3V3 symbols colliding, R4/R5 text crowding", "labels stacked on wires, an R3/C1 text clash", "crowded, with many overlapping labels and wires running through parts (USB ESD area, QSPI labels, the GPIO header labels, the analog clamp diodes)", "net labels sit inside the op-amp bodies". On the PCB pairs: A "orderly and clearly buildable, with the USB-C connector on the board edge, wide power traces and readable silkscreen"; E6 "congested: parts and silkscreen overlap", "decoupling caps and other parts piled onto the MCU footprint, with overlapping pads and labels that could not be built" (Fable daq_node, the 8 decaps the arm put on B.Cu under U1, drawn on top of the QFN in the composite), "looks largely unrouted, with most GPIO header pins left unconnected" (Sonnet rp2040_min, 43 opens).

## Q2 — E6 vs the same caller's round-5 E
- schematic: E6 wins 5, ties 3, E5 wins 1 of 9
- PCB: E6 wins 3, ties 2, E5 wins 4 of 9
- all: **E6 wins 8, ties 5, E5 wins 5 of 18**

| caller | circuit | schematic | PCB |
|---|---|---|---|
| Fable | rp2040_min | TIE [E6 0 / E5 0 / tie 3; j1=LR j2=RL j3=LR] | E5 [E6 0 / E5 2 / tie 1; j1=RR j2=RR j3=RL] |
| Fable | afe4ch | **E6** [E6 3 / E5 0 / tie 0; j1=LL j2=LL j3=LL] | TIE [E6 1 / E5 0 / tie 2; j1=RR j2=RL j3=LR] |
| Fable | daq_node | TIE [E6 0 / E5 0 / tie 3; j1=LR j2=RL j3=LR] | E5 [E6 0 / E5 2 / tie 1; j1=LL j2=RL j3=LL] |
| Opus | rp2040_min | TIE [E6 0 / E5 1 / tie 2; j1=LR j2=RL j3=RR] | **E6** [E6 3 / E5 0 / tie 0; j1=RR j2=RR j3=RR] |
| Opus | afe4ch | **E6** [E6 3 / E5 0 / tie 0; j1=LL j2=LL j3=LL] | E5 [E6 0 / E5 3 / tie 0; j1=RR j2=RR j3=RR] |
| Opus | daq_node | E5 [E6 0 / E5 3 / tie 0; j1=LL j2=LL j3=LL] | **E6** [E6 2 / E5 0 / tie 1; j1=LR j2=RR j3=RR] |
| Sonnet | rp2040_min | **E6** [E6 2 / E5 0 / tie 1; j1=LL j2=RL j3=LL] | TIE [E6 1 / E5 0 / tie 2; j1=LL j2=RL j3=RL] |
| Sonnet | afe4ch | **E6** [E6 3 / E5 0 / tie 0; j1=LL j2=LL j3=LL] | E5 [E6 0 / E5 3 / tie 0; j1=LL j2=LL j3=LL] |
| Sonnet | daq_node | **E6** [E6 3 / E5 0 / tie 0; j1=LL j2=LL j3=LL] | **E6** [E6 2 / E5 1 / tie 0; j1=RR j2=LL j3=RR] |

The five schematic wins are unanimous or 2–0; the judges' first sentences credit the floorplan ("clear functional blocks with readable spacing: the power section at the top, the MCU in the centre, and the four analog channels stacked", "reads cleanly left to right, from input connector through the four stacked channels to the ADC"). The one schematic loss (Opus daq_node) is the sheet the judges describe as "net labels sit inside the op-amp bodies, GPIO labels pile onto J3's pins" — the parity flags the arm kept for 0 parity. The three Fable ties are the Fable arms' rp2040_min and daq_node sheets, each read as "crowded" on one side and "cramped" on the other. On the PCB side, the four E5 wins are placement calls ("keeps the crystal and decoupling caps close around the MCU", "overcrowded, with overlapping footprints ... crammed against the top board edge", "decoupling caps stacked directly on top of the MCP footprint, an overlap that cannot be built") on pairs that are now both rendered with tracks visible; none of this round's PCB reasons says "largely unrouted" about a routed board.

## Q3 — objective metrics
`harness/evaluate.py` on every arm, A and E5 re-graded for this round (the PCB image changed; the numbers did not, except the production lens on two daq_node E5 sheets, which moved by 2 cosmetic/soft items because the scorer changed between rounds — a harness drift, not a design change).

- **fab-clean E6 boards: 3 of 9** (round 5: 4 of 9; round 4: 3 of 9) — all three afe4ch boards, each routed clean by Freerouting on its first pass (Opus 112 s, Fable 127 s, Sonnet ~270 s). The six others have 1–43 opens: daq_node 4 / 1 / 1 (Fable / Opus / Sonnet; all U1 QFN escapes, 0 DRC errors), rp2040_min 3 / 3 / 43 (Sonnet also 1 courtyard overlap of its own). Round 5's one fab-clean daq_node board (Fable) is not repeated: this round's Fable floorplan walled the 0.4 mm QFN in with a 13-decap ring, routed to 40 opens, and the re-spin (8 decaps to B.Cu) got to 4.
- **Every E6 netlist exact (9 of 9), every ERC 0, every draw report 0 declined / 0 drift at the shipped build**, as in round 5. Entries posed: rp2040_min 74 / 56 / 52, afe4ch 33 / 44 / 34, daq_node 125 / 77 / 82 (Fable / Opus / Sonnet).
- **Parity:** 8 of 9 at 0. rp2040_min Opus ships 131 `net_conflict` items because the arm turned `single_sheet_global_labels` off to keep the one-global-label flags off its GPIO and QSPI bus wires; connectivity is exact (the harness netlist check passes), only the net names differ. The arm's notes call it a deliberate trade: "you can't get both with this tool".
- **Merged nets:** none reported by any build. `lock_yielded_to_draw` never fired (no arm rebuilt into a directory with a changed pose and a live lock); one ORDER-BOUND retry re-ran its dependent chain correctly (rp2040_min Fable, afe4ch Opus) — the SR-2150 path, visible for the first time.
- **Production lens (lethal, hard, soft, cosmetic), E6 vs E5 vs A:**

| circuit | caller | E6 | E5 | A |
|---|---|---|---|---|
| rp2040_min | Fable | [0, 4, 84, 76] | [1, 3, 94, 60] | [6, 2, 100, 8] |
| rp2040_min | Opus | [1, 0, 84, 55] | [0, 4, 107, 77] | [8, 0, 79, 51] |
| rp2040_min | Sonnet | [3, 13, 96, 90] | [3, 9, 86, 89] | [1, 5, 87, 49] |
| afe4ch | Fable | [0, 1, 43, 20] | [0, 1, 38, 25] | [0, 0, 24, 21] |
| afe4ch | Opus | [0, 0, 39, 16] | [0, 1, 40, 14] | [0, 0, 20, 4] |
| afe4ch | Sonnet | [0, 12, 43, 53] | [0, 23, 48, 31] | [0, 0, 39, 5] |
| daq_node | Fable | [1, 11, 159, 111] | [2, 11, 159, 122] | [6, 2, 144, 5] |
| daq_node | Opus | [1, 20, 161, 145] | [2, 10, 138, 112] | [6, 2, 144, 5] |
| daq_node | Sonnet | [9, 13, 144, 137] | [1, 42, 126, 87] | [6, 2, 144, 5] |

Full table with board size, segments, vias and track visibility: `judging/r6/analysis.md`.

## Q4 — where the tools did not do what the layout said
Set against round 5's list (`RESULTS_R5.md` Q4): `place` needs `override`; lock-file trap; ORDER-BOUND retry re-pose; `.kicad_pro`-less default clearance; no hierarchy with multi-unit parts.

**Gone.** The lock-file trap (SR-2151) and the ORDER-BOUND re-pose (SR-2150) did not recur in any of the nine arms; no arm reports a part moving after it was posed, and the two retries that fired re-ran their readers. No arm guessed an unknown draw key (SR-2138; nothing to report either way).

**Remain.**
- **`place` needs `override`** — every arm, as in round 5. First builds declined 22 of 82 (daq_node Sonnet), 28 of 78 (daq_node Opus) and the op-amp and flash placements elsewhere because a recognizer already owned the parts; every Fable and Opus arm ended with `override: true` on every entry, the Sonnet arms on the entries that had declined (29 of 52, 18 of 34, 82 of 82). daq_node Opus: "Without `override: true` they win, even over a plain `place`." Two arms lost a 37-minute build to it.
- **Hierarchy refused with a multi-unit part** (SR-229) — all three daq_node arms shipped one flat sheet; the A sheet they are judged against is a flat sheet with eight labelled frames.
- **Chains claim a net only when they reach every pin** — the input / feedback / USB / J1 fan-out nets come out as per-pin labels or router wiring on most sheets; a multi-drop net cannot be posed (rp2040_min Fable, afe4ch Sonnet, daq_node Fable and Opus).

**New or sharper this round** (the agents' own words are in each `notes.md`).
- **The one-global-label-per-net flag is the defect every arm names first.** With `single_sheet_global_labels="one"` the promoter stands a rotated hexagonal flag at a pin tip of every bare-wire net, across the neighbouring 2.54 mm bus wires (GPIO, QSPI) or over a part's pin names. Four arms gave up their straight-wire buses for labels to get a clean render (rp2040_min Fable 35 nets, daq_node Fable 14 wires, rp2040_min Sonnet, daq_node Opus kept it and shipped the clutter); one turned it off and paid 131 parity items. "Cannot be switched off without losing parity" (daq_node Fable).
- **Power glyphs, PWR_FLAGs and captions are outside the grammar** — stacked `+3V3` pairs on adjacent IOVDD pins, an inverted glyph on IOVDD pin 1, a stray `PWR_FLAG` on one channel's filter node (afe4ch Fable and Opus, same node), a part's value text on its own glyph or on a neighbour's caption, U1B/U1C refs beside the pin numbers. Every arm lists these; none could move them.
- **`place` relative to a part a chain later moves** — `place SW2 above R8` could not follow R8 after the RUN chain re-posed it ("spot taken by U1") and stranded the button cluster 200 mm up the sheet (daq_node Fable, loud, fixed by measuring from U2); `align` must name a pin of the `relative_to` part (daq_node Sonnet, two declines).
- **Unplaced parts land wherever a motif likes** — daq_node Fable left U3/C3/C4 unposed once and the decoupler motif dropped them into its cap bank against J3 (3 visual shorts). "Everything placed has to mean everything."
- **No pre-route routability signal** — daq_node Fable's legal, DRC-clean floorplan routed to 40 opens after a 46-minute route; `diagnose_routability` exists and was not in the brief. rp2040_min Sonnet (43 opens) and daq_node Opus (6 → 1 after moving decaps) report the same blind spot. The agent cannot tune Freerouting or retry per net from this surface.
- **Mirroring convention** — `mirror:"y"` did nothing visible and `mirror:"x"` turned the part upside-down; a left-right flip needed `rotation 180` plus `mirror "x"` (rp2040_min Opus).
- **Paper size is chosen from content** (A4 → A3 when the layout spreads; rp2040_min Opus, afe4ch Fable, daq_node Sonnet), not by the author.
- **Build time under load** — daq_node schematic builds took 31–59 minutes each at box load 140–220 (another team's Yocto build, a CI job and an openEMS run shared the 24 cores); the daq_node arms got 2–5 schematic iterations and shipped with known cosmetic defects "rather than buy a sixth build".

## Q5 — cost
Wall time is from `run_meta.json`; token counts are the coordinator's per-subagent totals.

| circuit | caller | wall | tokens | notes |
|---|---|---|---|---|
| rp2040_min | Fable | 1 h 32 | 340 k | 2 routes (541 s FR; KRT pass rejected, 246 DRC) |
| rp2040_min | Opus | 2 h 01 | 294 k | 3 routes, 11–14 min each |
| rp2040_min | Sonnet | 1 h 45 | 220 k | 5 builds, 3 routes (FR 38–43 open; KRT 14 open / 598 DRC) |
| afe4ch | Fable | 0 h 46 | 246 k | 3 builds × 45 s, 1 route 127 s |
| afe4ch | Opus | 0 h 33 | 240 k | 1 route 112 s, first attempt |
| afe4ch | Sonnet | 0 h 26 | 159 k | 4 builds × 2 min, 1 route |
| daq_node | Fable | 3 h 57 | 438 k | 5 builds (31/11/9/10/10 min), 2 routes (46 + 19 min), ~0.8 h in the route queue |
| daq_node | Opus | 3 h 11 | 297 k | builds 37/37/16/12/11 min, 3 routes |
| daq_node | Sonnet | 2 h 55 | 231 k | first schematic build 59 min; board-only builds 2 s |

Total subagent tokens about 2.5 M over nine arms; no arm was interrupted. Judging: $5.57. Wall times are not comparable with round 5 (waves, and the box at load 140–220 for the daq_node wave).

## Judges
Three fresh API judges per pair in both orientations (J1 Opus 5.5, J2 Sonnet 5.5, J3 Fable 5.1; `prompts/judge_schematic.md` dc8ddb5c…, `prompts/judge_pcb.md` a7faabd7… with amendment 2). **0 panel false preferences on 16 pixel-identical controls; per judge J1 0, J2 0, J3 0.** No batch was re-judged. No placeholder ballot. 0 ballots missing.

## Limits
- One run per cell; a single flipped cell is weak evidence. The Q1 count is what the reading rests on.
- A and E5 were produced on other days; only E6 is new. The A arms are hand drawings from rounds 2 and 3.
- The box ran a Yocto BSP build, a CI test job and an openEMS test run concurrently through the daq_node wave (load 140–220 on 24 cores); every daq_node build and route time above is inflated by it, and the arms' iteration counts are lower than they would have been on a quiet box.
- The judges see renders, not netlists; the production lens agrees with judges at chance on placement.
- The PCB pairs are seen through the SR-2146 composite on both sides; round 5's PCB verdicts were not, so the PCB halves of Q2 compare a board judged under the new composite with the same caller's round-5 board also re-rendered under it — the round-5 *verdicts* are not re-used anywhere here.

## Deviations
- **Launch order** was pre-registered as three waves by circuit and was followed (rp2040_min 10:41, afe4ch 12:43, daq_node 13:31 PDT); each wave launched when the previous wave's three arms had all reported.
- **Budget overrun.** daq_node Fable ran 3 h 57 against a 2–3 h brief (board re-spin after a 40-open first route); daq_node Opus 3 h 11. Both are reported as run, not cut.
- **A stray route.** daq_node Opus left a duplicate route of its final board queued after it had finished (it tried to cancel it and was refused); it wrote only under its `probe/` folder and cost one slot of the shared router queue while the Fable arm was waiting.
- **Harness drift on two E5 lens values** (daq_node Opus / Sonnet E5: ±2 items in the soft and cosmetic tiers against the round-5 table) from scorer changes merged between rounds; the fab-legal inputs (netlist, DRC, unconnected) are identical to round 5 on every A and E5 arm.
- **No usage-limit interruption** this round (round 5 had six).

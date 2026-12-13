# SR-2378: round 7 results. Arm E re-run on main @ 16aeaf4c, gate judged on the SR-2318 schematic prompt

Pre-registration: `PREREGISTRATION_R7.md` (1d771085). The analysis script (`harness/analyze_r7.py`) was committed with it, before any arm ran. Code under test: `origin/main` @ 16aeaf4c. Arms: `runs_r7/`. Pair sets, sealed keys and ballots: `judging/r7/`. Arms ran 2026-11-02 and were judged 2026-11-04.

## Headline
**The gate is NOT MET. E7 ties or beats the same caller's A on 0 of 14 cells** (pre-registered threshold 7; rounds 6, 5, 4 and 3 scored 0, 2, 1 and 0). Twelve cells go to A with all three judges agreeing in both orientations. One goes to A 2–0 with one TIE (Opus afe4ch PCB). The Fable daq_node PCB cell is the only gate cell the judges gave to E7, and they gave it unanimously [E7 3 / A 0]. The fab-legal veto turns it to A, because the E7 board has 2 opens. **Under the old schematic prompt the 7 schematic gate cells also go to A** (the 9 schematic pairs score 0 / 9), so the instrument change did not move the gate.

**Direction (Q2): E7 beats round 6's E on 9 of 18 pairs, ties 2, loses 7.** The split runs against the merges' target. **On the schematic, which the merges aimed at, E6 wins (E7 2, tie 2, E6 5).** On the PCB, which had no targeted change, E7 wins 7, E6 2. The pre-registration reads that as run-to-run variance first.

**Objective (Q3): 5 of 9 E7 boards are fab-clean** (round 6: 3 of 9). This is the best count in seven rounds. Six of nine arms hit one defect in the tool layer: `autoroute` on a board copy with no `.kicad_pro` beside it routes and grades under KiCad's built-in rules (SR-2386). It is in two shipped boards.

Controls: 0 false preferences on 16 pixel-identical pairs (20 counting the old-prompt pass), from every judge. No ballot carried placeholder reasons. Judging cost **$7.27**: $6.09 for the gate and secondary sets, plus $1.18 for the old-prompt pass. The Q1 count (0) is outside the 6–8 band, so no second pass was bought.

## Q1: E7 vs the same caller's A (the gate)
The vote split is `E7 n / A n / tie n` over the three judges. Each judge's vote is its two orientations' call when they agree, otherwise TIE. "veto" means the fab-legal rule overrode the panel because exactly one side is fab-clean.

| caller | circuit | schematic | PCB |
|---|---|---|---|
| Fable | rp2040_min | A [E7 0 / A 3 / tie 0] | A [E7 0 / A 3 / tie 0] |
| Fable | afe4ch | A [E7 0 / A 3 / tie 0] | A [E7 0 / A 3 / tie 0] |
| Fable | daq_node | A [E7 0 / A 3 / tie 0] | **A (veto; judges E7)** [E7 3 / A 0 / tie 0] |
| Opus | rp2040_min | A [E7 0 / A 3 / tie 0] | A [E7 0 / A 3 / tie 0] |
| Opus | afe4ch | A [E7 0 / A 3 / tie 0] | A [E7 0 / A 2 / tie 1] |
| Sonnet | rp2040_min | A [E7 0 / A 3 / tie 0] | A [E7 0 / A 3 / tie 0] |
| Sonnet | afe4ch | A [E7 0 / A 3 / tie 0] | A [E7 1 / A 2 / tie 0] |

- Ties-or-beats: **0 under the new prompt, 0 under the old**, reported both ways as pre-registered. There is no TIE cell.
- The old-prompt pass (`ballots/primary_sch_oldprompt/`) agrees with the gate pass on every one of the 9 schematic pairs, including both daq_node cross-caller sheets. All its controls are TIE.
- **daq_node cross-caller row** (Opus and Sonnet E7 vs Fable's A; not in the gate): Opus schematic A [0/3/0]; Sonnet schematic A [0/3/0]; **Opus PCB E7 [E7 2 / A 1]**, which is fab-clean, so no veto applies. Rounds 6 and 7 have no other E-over-A verdict that survives the veto. Sonnet PCB A [0/2/1].

> **Note (SR-2577, 2026-11-16) — the round-7 PCB verdicts stand under the extended veto.** Two findings from SR-2546 were checked before being written down as violations, and neither is one. (1) Fable's daq_node A (`runs_r3/daq_node/A`), the board that takes the Fable daq_node cell by veto: its 88 vias have a 0.2 mm hole in a 0.45 mm via, which JLCPCB builds at the standard price; the profile's 0.3 mm floor was wrong and is corrected. (2) Opus's rp2040_min E7 (`runs_r7/rp2040_min/E_opus`), fab-clean above: `check_placement`'s 2 courtyard overlaps (C7 and C11 against U1) are bounding-box artefacts. Both capacitors sit in the corner notch of the QFN courtyard, 0.37 mm clear of the drawn outline, and KiCad's `courtyards_overlap` does not fire. From round 8 the veto also reads `fab.violations`, `placement.pad_conflicts` and confirmed courtyard overlaps; no round-7 verdict changes under it. `RESULTS_FAB_VETO_2577.md`.

What the judges wrote first, on the 9 schematic pairs: A "is organised into labelled functional blocks with clean net labels and readable text". E7 "has many overlapping labels (USB_CONN_DP text collisions at U4, +3V3 labels stacked at the top of U1, LED_PWR/R10 text overlap …)", "R/C references and values tangled on the op-amps, labels sitting on wires", and "long diagonal wires crossing the sheet" (Sonnet daq_node). This is the same vocabulary as rounds 5 and 6. On the PCB the judges credit A with "orderly placement with connectors on the board edges", and the E7 boards with "decoupling caps and crystal tight around the MCU on a solid ground return" (both daq_node E7 wins). They mark E7 down for "chaotic diagonal routing" and "crammed around U1".

## Q2: E7 vs the same caller's round-6 E
| caller | circuit | schematic | PCB |
|---|---|---|---|
| Fable | rp2040_min | TIE [0 / 0 / 3] | **E7** [2 / 0 / 1] |
| Fable | afe4ch | E6 [0 / 2 / 1] | **E7** [2 / 1 / 0] |
| Fable | daq_node | E6 [0 / 3 / 0] | **E7** [2 / 0 / 1] |
| Opus | rp2040_min | TIE [0 / 1 / 2] | **E7** [3 / 0 / 0] |
| Opus | afe4ch | E6 [0 / 2 / 1] | **E7** [3 / 0 / 0] |
| Opus | daq_node | **E7** [2 / 0 / 1] | **E7 (veto; judges E6)** [0 / 2 / 1] |
| Sonnet | rp2040_min | E6 [0 / 2 / 1] | **E7** [2 / 1 / 0] |
| Sonnet | afe4ch | **E7** [2 / 0 / 1] | E6 [0 / 3 / 0] |
| Sonnet | daq_node | E6 [0 / 3 / 0] | E6 [0 / 3 / 0] |
(split = E7 / E6 / tie)

- Schematic: E7 2, tie 2, E6 5. Majority of decided pairs: **E6**. Every E6 win is a "cramped / text collisions" call against the E7 sheet ("values such as 100nF collide with R3/R7/R11 text", "J1's AIN2_RAW pin text runs into a net label"). The round-6 notes and the round-7 agents agree on what this text is: caption and label text the agent cannot steer. The round-6 E sheets were simply laid out with more room. One E7 schematic win is Opus daq_node, where the judges call the E6 sheet "GPIO labels pile onto the J3 pins". Round 7's Opus switched J3 to forced labels for exactly that reason.
- PCB: E7 7, E6 2. Majority: **E7**. One of the seven is a veto (Opus daq_node: E7 fab-clean, E6 1 open); the judges preferred E6 there. The reasons are placement and routing calls ("RIGHT [E6] appears largely unrouted", "a cluster of decoupling caps piled directly on top of the MCU footprint"). Read per the pre-registration: variance first, since nothing merged since round 6 targets the board except SR-1913.
- All: E7 9, tie 2, E6 7 of 18.

## Q3: objective metrics
`harness/evaluate.py` at the code under test, on all 25 projects (9 E7, 9 E6, 7 A). The A and E6 numbers match round 6's re-grade. That includes rp2040_min E6 Opus's 131 parity items, the deliberate `single_sheet_global_labels=False` trade round 6 already reported. **No harness drift.**

| circuit | caller | netlist exact | ERC err | DRC err | unconnected | parity | fab-clean | vias / track mm | wall (min) | tokens |
|---|---|---|---|---|---|---|---|---|---|---|
| rp2040_min | Fable | yes | 0 | 0 | 0 | 0 | **yes** | 64 / 1613 | 78 | ~351k |
| rp2040_min | Opus | yes | 0 | 0 | 0 | 0 | **yes** | 69 / 1385 | 67 | ~300k |
| rp2040_min | Sonnet | yes | 0 | 0 | 10 | 0 | no | 107 / 1399 | 137 | 222k |
| afe4ch | Fable | yes | 0 | 0 | 0 | 0 | **yes** | 29 / 588 | 55 | 244k |
| afe4ch | Opus | yes | 0 | 0 | 0 | 0 | **yes** | 37 / 778 | 32 | 214k |
| afe4ch | Sonnet | yes | 0 | 3 | 0 | 0 | no | 26 / 765 | 16 | 150k |
| daq_node | Fable | yes | 0 | 0 | 2 | 0 | no | 127 / 2284 | 109 | 304k |
| daq_node | Opus | yes | 0 | 0 | 0 | 0 | **yes** | 125 / 2344 | 126 | 350k |
| daq_node | Sonnet | **no** | 1 | 795 | 3 | 3 | no | 145 / 2929 | 169 | 217k |

- **Fab-clean E7 boards: 5 of 9** (rounds 6, 5 and 4: 3, 4 and 3). Fable and Opus are both clean on rp2040_min, the 0.4 mm QFN board that gave every round-6 arm opens. Opus is clean on daq_node too. The one Fable/Opus board that is not clean has 2 opens (Fable daq_node: an XOUT stub at the QFN pad, and GPIO24).
- **Sonnet's three boards fail for three different reasons:**
  - rp2040_min has 10 opens. `best` kept KRT because Freerouting's 3-open board carried 2 `track_width` errors, and the fab veto prefers an error-free board.
  - afe4ch has 3 DRC errors, 2 of them from routing a detached copy (below) and 1 `starved_thermal`.
  - daq_node has 795 DRC errors, also from the detached copy. It also has an open net (R33.2), so ADC1/ADC2 are split in the netlist. Every round-6 netlist was exact. The arm left about 15 AFE parts to the placer after two `strict_net_merge` refusals it could not diagnose within budget.
- **Merged nets:** `strict_net_merge` refused two of Sonnet daq_node's builds, about 40 min each. Every shipped build has `merged: []`. Draw reports (agent-reported): every Fable and Opus shipped build has 0 declined and 0 drift (rp2040_min 63 / 71; afe4ch 32 / 35; daq_node 80 / 117 for Fable / Opus). Sonnet's shipped builds still carry declines on rp2040_min and daq_node.
- **One-global-label promotions** (the targeted item): not extracted mechanically. The build result does not carry a per-net promotion list in a form `analyze_r7.py` reads (a deviation; see below). What the arms report: the flags are no longer standing *across* bus wires, which was round 6's complaint. Every arm still names "a global-label flag on every bare-wire net" as tool-owned clutter (afe4ch Opus: AINn_F, AMPn, FBn, AINn_RAW, LED_PWR). daq_node Opus measured the alternative: `single_sheet_global_labels=False` renames 72 nets and breaks parity.

## Q4: friction
**New and dominant: the detached-board route (SR-2386).** Six of nine arms routed a renamed copy of their board (`in.kicad_pcb`, `afe4ch_unrouted.kicad_pcb`, `unrouted.kicad_pcb`) with no matching `.kicad_pro`:

| arm | outcome |
|---|---|
| rp2040_min Opus | aborted by the arm |
| rp2040_min Sonnet | 122 via-size errors; discarded |
| afe4ch Opus | 12 `track_width`; re-routed |
| daq_node Opus | 41 open, 40 `track_width`; re-routed (~25 min lost) |
| **afe4ch Sonnet** | **shipped**: 0.10 mm tracks against a 0.127 mm netclass minimum |
| **daq_node Sonnet** | **shipped**: via_diameter / annular_width / track_width / clearance / drill families, 795 errors at grading |

`autoroute` passes `rules_from=pcb_in` to its refill and DRC. When `pcb_in` is itself detached, `drc._no_rules` warns (`BuiltinDesignRulesWarning`) instead of refusing, so the SR-1202 refusal never fires on this path. Every `route.log` carries the warning. One more piece of route friction: daq_node Opus killed its own wrapper, and the orphaned Freerouting JVM kept the box-wide route lock until the arm found and killed it.

**Round 6's list, item by item:**
- **`place` needs `override`: remains, in all 9 arms.** The recognizers (`opamp_noninverting`, `rc_lowpass`, `usb_front_end`, `qspi_flash`) claim their parts first. First-build declines: afe4ch Opus 15/31, afe4ch Fable 12/27, daq_node Fable 12/81.
- **Flags standing across bus wires: changed, not gone.** No arm reports a flag across a bus. Every arm reports a flag on every bare-wire net, which is clutter the agent did not choose.
- **Glyphs, PWR_FLAG and captions unsteerable: remains.** Examples: a sideways rail glyph at the end of a horizontal run (afe4ch Opus), overlapping power glyphs on adjacent connector power pins (daq_node Opus, 2 visual shorts), a stray PWR_FLAG left on a signal wire by an overridden recognizer (afe4ch Opus), a recognizer's pose shipping when the agent's entry was declined (rp2040_min Fable/Opus), power glyphs on vertical pins that no chain can anchor on, and label and caption text placement. **These are what the judges name first.**
- **No routability signal before routing: remains.** The QFN opens and `best` arms timing out (krt_then_fr) are unchanged.
- **No hierarchy with multi-unit parts: remains** (SR-229). Every daq_node arm planned 3 sheets and was refused (U6 MCP6004).
- **`mirror: "y"` a no-op: not exercised** by any round-7 arm.

**New items besides SR-2386:**
- A shunt does not advance the chain's node (afe4ch Fable, Sonnet).
- `to` after `shunt_down` declines, because the chain still tracks the near net.
- A `place` relative to a part that a chain also reads is measured from the pre-chain position.
- `jog_mm` direction is the opposite of what `draw_grammar.md` says (afe4ch Sonnet).
- 3-pin parts (BAT54S, crystal) can only be reached by `to`.
- A chain run on a net with an unreached member is dropped unless it ends on `label` (VBUS on daq_node, through J1's hidden stacked pins).
- `to J2.1` on +5V produced a local label and 3 parity conflicts.
- The placer is 0.25 mm stricter than KiCad courtyards. Every arm took 3–4 rounds of coordinate edits to reach `legal: true`.
- Not expressible: absolute schematic coordinates, wire-vs-label per net, label position, a vertical two-resistor divider off one node, paper size.
- daq_node builds take 13–40 min, which the arms name as the binding constraint (2–4 iterations).
- Freerouting is nondeterministic run to run (afe4ch Opus: 32 vs 37 vias).

**Gone since round 6:** none of round 6's items is gone outright. The bus-flag item changed character. The ORDER-BOUND retry (SR-2150) worked where it fired (afe4ch Fable).

## Q5: cost
- Arms: 16–169 min wall (median 78), 150k–351k subagent tokens (total about 2.35M), on the subscription. Sonnet was fastest on afe4ch (16 min) and slowest on daq_node (169 min). The box ran other agents' work throughout.
- Build time per arm: rp2040_min 2–6 min; afe4ch 15–150 s; daq_node 5–40 min per schematic build. Routes `best`: about 1–2 min on afe4ch, 16–30 min on daq_node and rp2040_min.
- Judging: **$7.27** on the API key. That is 10 runs (STD and MIR on each of 5 pair sets), 3 judges × 13 pairs each: $6.09 for the gate and secondary sets and $1.18 for the old-prompt continuity pass.

## Reading
1. **The mechanics gap on the board has closed for capable callers.** All of Opus's boards are fab-clean, and 2 of 3 of Fable's. The two misses are 2 QFN opens, and on daq_node the judges preferred the Fable and Opus E7 boards to A. **The schematic gap has not moved in seven rounds.** Every schematic gate cell is unanimous for A, under both prompts. The judges' reasons name tool-owned text (captions, labels, glyph placement), and the agents name the same items as what they cannot steer. The next lever is the finish layer, not the grammar the agent already drives (0 declined / 0 drift on every Fable and Opus shipped build).
2. **The merges since round 6 did not help the schematic.** E6 wins 5 to 2. One reading is that the one-global-label change moved the flag from across the bus onto every bare-wire net, and the judges see more text, not less. That is a hypothesis for a lane, not a finding of this round.
3. **SR-2386 is a silent fab defect**, not a friction item. It shipped two boards and cost three more arms a re-route. It is filed `priority:high`.

## Deviations
- **Global-label promotion counts** (a Q3 item) were not extracted mechanically. The build results do not carry a per-net promotion list that `analyze_r7.py` reads. The arms' own reports are quoted instead.
- **Draw posed/declined counts** are taken from the agents' reports and notes, not re-derived by the harness.
- The arm wall times include queueing on the box-wide route lock, and in daq_node Opus's case about 25 min held by its own orphaned JVM.
- Nothing else deviated: no arm was re-run, no output was edited by the coordinator, no ballot was set aside, and no second pass was bought.

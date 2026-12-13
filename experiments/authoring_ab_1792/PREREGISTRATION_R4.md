# SR-1963 — round 4: pre-registration (arm-E re-run on the fixed mechanics layer)

Committed before any round-4 arm runs. This is the blind gate of epic SR-1852.

Round 3 (SR-1810, `RESULTS_R3.md`): for Fable, Opus and Sonnet the agent alone (A) beat "agent layout + MCP mechanics" (E) in 14 of 14 cells, and the E agents' notes blamed the mechanics layer — poses moved or silently declined, wires retracted, fused nets reported `ok: true`, labels over pin text, slow builds — not their layouts.

**Code under test:** `origin/main` @ 1d6feb43 (round 3 ran at 2e78ea8d). Merged since round 3 and expected to help E: SR-1854 (pose report), SR-1821 / SR-1868 (fused nets refused), SR-1853 (posed caps stay put), SR-1855 / SR-1856 (posed wires kept or reported), SR-1860 / SR-1861 (`to` and multi-unit pins), SR-1858 (`place` vs chain order), SR-1857 (a chain can draw a net and name it), SR-1797 (single-sheet parity), SR-1793 (rail T-tap is a connection). **Still open and expected to cost E:** SR-1866 (labels over pin text on left-facing pins), SR-1824 / SR-1864 (router on plane layers, sub-fab vias), SR-1865 asks 2–4 (latency).

## Arm
**E**, `prompts/arm_E.md` byte-for-byte as in round 3. Tools are called from Python on a checkout of the code under test (the prompt already says so), so the live MCP server's version does not enter.

## Cells
| circuit | callers |
|---|---|
| rp2040_min (40 parts) | Fable 5.1, Opus 5.5, Sonnet 5.5, Haiku 4.5 |
| afe4ch (42 parts) | Fable 5.1, Opus 5.5, Sonnet 5.5, Haiku 4.5 |
| daq_node (89 parts, 4 layers) | Fable 5.1, Opus 5.5, Sonnet 5.5 |

11 runs, one per cell, caller model set explicitly per spawn; exact model ID, start and end time and any interruption go in `runs_r4/<circuit>/E_<model>/run_meta.json`. Each arm is graded by `harness/evaluate.py` as in round 3.

No A, B, C or D2 arm is re-run: A does not depend on the code. The committed A outputs are `runs/<circuit>/A` (Fable, round 2), `runs_r3/<circuit>/A_<model>` and `runs_r3/daq_node/A` (Fable).

## Pairs
For each cell, schematic and PCB:
- **primary:** E4_m vs A_m (new E vs the same caller's committed A). On daq_node the only committed A is Fable's; E4_opus and E4_sonnet are judged against it and reported as a separate, cross-caller row.
- **secondary:** E4_m vs E3_m (new E vs the same caller's round-3 E) — did the fixes help the same caller. No E3 exists for Opus or Sonnet on daq_node, or for Haiku on rp2040_min (it produced no project); those pairs are omitted.
- One jittered identical control per circuit × modality (`harness/compose_r3.py`).

## Judging
SR-1774 protocol as in round 3: three fresh judges of different models — J1 Opus, J2 Sonnet (side-swapped images), J3 Fable — committed prompts (`prompts/judge_schematic.md`, `prompts/judge_pcb.md`), JSON to file, majority. PCB fab-legal veto as in round 3 (`harness/analyze_r3.py`). A cell whose arm produced no project is a forfeit.

## Pre-registered questions and how the answers will be read
- **Q1 (the SR-1852 gate):** over the 14 capable-caller primary cells that have a same-caller A (Fable, Opus, Sonnet × rp2040_min, afe4ch × schematic, PCB = 12, plus Fable daq_node × 2), **E ties or beats A on at least 7 ⇒ the mechanics gap is closed** for capable callers. Fewer ⇒ it is not; the E agents' notes then name what is left, and the count is compared with round 3's 0 of 14.
- **Q2 (direction):** E4 vs E3, same caller. E4 wins the majority of decided pairs ⇒ the fixes moved the output the way they were meant to, whatever Q1 says.
- **Q3 (objective):** fab-clean cells (exact netlist, 0 DRC errors, 0 unconnected) — round 3 had 2 of 9 capable-caller E boards fab-clean. Reported, no threshold.
- **Q4 (weak caller):** does Haiku now finish a project through E on either circuit. Reported.
- **Q5 (friction):** each agent's list of where the tools did not do what the layout said, set against the round-3 list of 12. Which items are gone, which remain, what is new. Reported.
- **Q6 (cost):** wall time, subagent tokens, and build time per arm.

## Known limits, stated up front
- One run per cell. Run-to-run variance of an agent arm is not measured, so a single flipped cell is weak evidence; the reading rests on the count.
- A and E3 were produced on other days; only E4 is new.
- The prompt forbids reading other arms' outputs but nothing enforces it; round 3's E outputs are in the same checkout.
- Routes are serialized on one Freerouting lock, so wall time includes queueing.

Deviations will be reported in `RESULTS_R4.md`, never silently folded in.

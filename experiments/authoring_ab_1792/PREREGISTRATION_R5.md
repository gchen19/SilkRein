# SR-2005 — round 5: pre-registration (arm-E re-run after SR-1866 and SR-1955)

Committed before any round-5 arm runs. This is the blind gate of epic SR-1852, run again after the two mechanics items round 4 (SR-1963, `RESULTS_R4.md`) left open.

Round 4 (`origin/main` @ 1d6feb43): E tied or beat the same caller's A on 1 of 14 capable-caller cells (gate: 7). Pose fidelity was clean (0 drift, exact netlists, parity 0); what cost E was the schematic finish the agent cannot steer, the `draw` grammar's limits, and the router's QFN-56 escape.

**Code under test:** `origin/main` @ 8c5a0486 (2026-10-18; the last product commit is 1aa9c503, SR-2130). Merged since round 4 and expected to help E: SR-1866 / PR SR-1961 (left-facing pin labels justified outward on posed specs, with the SR-1944 guard and LETHAL veto — the SR-1814 judges' most-cited defect), SR-1955 (a posed pad on a foreign net's wire now declines instead of fusing the nets), the seven reproduced round-4 defects SR-1965–SR-1971, SR-1976 (a `place` holds what its draw entry is measured from), SR-1977 (Value text placer sees a wire through the text), and the follow-ups SR-1991–SR-1995. **Still open and expected to cost E:** the finishing passes (net-label, power-glyph, caption placement; one global label per net), the grammar limits round 4 listed (chains off vertical pins, `place` offsets, 3/4-pin series/shunt), hierarchy with per-unit multi-unit parts, SR-1981 (edge-clearance errors from Freerouting), SR-2002 / SR-2003.

## Arm
**E**, `prompts/arm_E.md` byte-for-byte as in rounds 3 and 4. Tools are called from Python on a checkout of the code under test; the live MCP server does not enter.

## Cells
| circuit | callers |
|---|---|
| rp2040_min (40 parts) | Fable 5.1, Opus 5.5, Sonnet 5.5 |
| afe4ch (42 parts) | Fable 5.1, Opus 5.5, Sonnet 5.5 |
| daq_node (89 parts, 4 layers) | Fable 5.1, Opus 5.5, Sonnet 5.5 |

9 runs, one per cell, caller model set explicitly per spawn; exact model ID, start and end time and any interruption go in `runs_r5/<circuit>/E_<model>/run_meta.json`. Haiku is not re-run: round 4 answered the weak-caller question (it finishes a project, misreports, and ships no usable board) and it is not in the gate. Each arm is graded by `harness/evaluate.py` as in rounds 3 and 4.

No A arm is re-run: A does not depend on the code. The committed A outputs are `runs/<circuit>/A` (Fable, round 2), `runs_r3/<circuit>/A_<model>` and `runs_r3/daq_node/A` (Fable).

## Pairs
For each cell, schematic and PCB:
- **primary:** E5_m vs A_m (new E vs the same caller's committed A). On daq_node the only committed A is Fable's; E5_opus and E5_sonnet are judged against it and reported as a separate, cross-caller row.
- **secondary:** E5_m vs E4_m (new E vs the same caller's round-4 E, `runs_r4/<circuit>/E_<model>`) — did the fixes since round 4 help the same caller. Every capable-caller cell has an E4.
- One jittered identical control per circuit × modality (`harness/compose_r3.py`).

## Judging
SR-1774 protocol as in rounds 3 and 4: three fresh judges of different models — J1 Opus, J2 Sonnet (side-swapped images), J3 Fable — committed prompts (`prompts/judge_schematic.md`, `prompts/judge_pcb.md`), JSON to file, majority. PCB fab-legal veto as in rounds 3 and 4 (`harness/analyze_r4.py`'s rules, unchanged). A cell whose arm produced no project is a forfeit. Round 4's ballot rule is kept and stated up front: a ballot whose reasons file carries one placeholder reason for every pair is set aside unread and the judge replaced once.

## Pre-registered questions and how the answers will be read
- **Q1 (the SR-1852 gate):** over the 14 capable-caller primary cells that have a same-caller A (Fable, Opus, Sonnet × rp2040_min, afe4ch × schematic, PCB = 12, plus Fable daq_node × 2), **E ties or beats A on at least 7 ⇒ the mechanics gap is closed** for capable callers. Fewer ⇒ it is not; the count is compared with round 4's 1 of 14 and round 3's 0 of 14, and the E agents' notes name what is left.
- **Q2 (direction):** E5 vs E4, same caller, 18 pairs. E5 wins the majority of decided pairs ⇒ the fixes since round 4 moved the output the way they were meant to, whatever Q1 says. Reported by modality, since round 4's PCB and schematic halves moved differently.
- **Q3 (objective):** fab-clean cells (exact netlist, 0 DRC errors, 0 unconnected) — round 4 had 3 of 9. Reported, no threshold. Also: left-facing labels drawn inward (the SR-1866 count) on every E5 sheet, and whether any build reported a merged net.
- **Q4 (friction):** each agent's list of where the tools did not do what the layout said, set against round 4's Q5 list. Which items are gone, which remain, what is new.
- **Q5 (cost):** wall time, subagent tokens, build time per arm.

## Known limits, stated up front
- One run per cell. Run-to-run variance of an agent arm is not measured, so a single flipped cell is weak evidence; the reading rests on the count.
- A and E4 were produced on other days; only E5 is new. The box runs other agents' work at the same time, so wall times are not comparable with round 4's.
- The prompt forbids reading other arms' outputs but nothing enforces it; round 3 and 4 E outputs are in the same checkout.
- Routes are serialized on one Freerouting lock, so wall time includes queueing.

Deviations will be reported in `RESULTS_R5.md`, never silently folded in.

## Amendment 1 — judging protocol (2026-10-15, before any round-5 arm ran; from SR-2108 / PR SR-2127)

SR-2108 measured seven blind-judge designs on the 44 round-4 pairs. The in-session design rounds 1–4 used (three fresh judges, many pairs per context, 2–1 majority) agrees with itself on 32 of 44 pairs with 11 flips; three judges each seeing the pair in both orientations agrees with itself on 39 of 44 with 0 flips at $5.70 a round. Sonnet prefers whichever side it sees on the LEFT (round 4 happened to mirror it). Jittered controls measure nothing a pixel-identical control does not. This amendment replaces the **Judging** section and the control line under **Pairs**; everything else above stands.

**Judging.** Through the API, not in-session: `harness/render_sheets.py` (long edge >= 1400 px) → `harness/compose_pairs.py` (seeded sides, sealed `key.json`) → `harness/judge_api.py` twice per batch, with the committed prompts `prompts/judge_schematic.md` / `prompts/judge_pcb.md` unchanged, effort `high`, one pair per request, `--max-usd` on every run, `--key-file ~/.secrets/anthropic_key`:

```
STD=j1=claude-opus-5-5,j2_mirrored=claude-sonnet-5-5,j3=claude-fable-5-1
MIR=j1_mirrored=claude-opus-5-5,j2=claude-sonnet-5-5,j3_mirrored=claude-fable-5-1
```

- A judge's vote on a pair: its two orientations agree, else TIE.
- The panel's vote: at least 2 of the 3 judges' votes agree, else TIE.
- Every cell is reported with its vote split (e.g. `E 2 / A 0 / tie 1`), never as a bare majority.
- One pass. A second STD+MIR pass is bought only if Q1's count lands on 6, 7 or 8, and then the cells whose split decided it are re-judged and both passes reported.
- `key.json` is read by `harness/judge_report.py` / `harness/analyze_designs.py` after every ballot is in, by nothing else.
- PCB fab-legal veto, forfeits, and the placeholder-ballot rule are unchanged.

**Controls.** At least 4 **pixel-identical** control pairs per batch (`harness/compose_pairs.py --controls 4`, or `harness/compose_identical_controls.py`), not one jittered control per circuit × modality. A judge that prefers a side on an identical control has made a false preference; it is reported per judge. A **panel** preference on any identical control means that batch is not trusted: it is re-judged once with a fresh seed, and if the panel prefers again the batch's cells are reported with that flag and do not count toward Q1.

**How a TIE counts in a gate cell (Q1).** Q1 already reads "E ties or beats A on at least 7". Under both-orders judging a TIE is a real outcome (6–7 of 44 round-4 pairs), so it is stated now rather than argued after the fact:

- a cell whose panel vote is TIE counts toward the Q1 count, as the pre-registered wording says;
- the count is reported both ways — `E beats A` and `E ties or beats A` — and every TIE cell is named with its vote split;
- the comparison row for round 4 is round 4 **re-judged under this protocol** (`judging/r4_api/run_a` + `judging/r4_api/d1_m`: E4 ties or beats A on 1 of 14), not the in-session 1 of 14, so the two rounds are read by the same instrument. In-session ballots from rounds 1–4 are not mixed with round-5 ballots anywhere in `RESULTS_R5.md`.

**Cost.** About $0.13 per pair, so about $7 for the 54 round-5 pairs (36 primary + secondary cells, plus controls); a second pass doubles it. Arms stay on the subscription as before.

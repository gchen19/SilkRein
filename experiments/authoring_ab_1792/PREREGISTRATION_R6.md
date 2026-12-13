# SR-2229 — round 6: pre-registration (arm-E re-run after the round-5 friction fixes and the finish-pass PRs)

Committed before any round-6 arm runs. This is the blind gate of epic SR-1852, run again after round 5 (SR-2005, `RESULTS_R5.md`, PR SR-2147).

Round 5 (`origin/main` @ 8c5a0486): E tied or beat the same caller's A on 2 of 14 capable-caller cells (gate: 7); round 4's E beat round 5's E on 11 of 18; 4 of 9 boards fab-clean; every netlist exact, parity 0, every draw report 0 declined / 0 drift. What cost E was (a) three friction items that ate the Opus and Sonnet arms' iterations — the `place` override, the edit-preservation lock pinning a re-posed part to the previous build, the ORDER-BOUND retry moving a part a later chain had wired `to` — and (b) the finish the tool adds on top of the agent's layout ("overlapping labels", "cramped", "stacked +3V3 labels"). The PCB judgments were taken under an instrument fault: the composite render drew the filled pour over the tracks, and fab-clean boards read as "largely unrouted".

**Code under test:** `origin/main` @ 0ef4f617 (2026-10-24; the last schematic-writer commit is 2149d3a3, SR-2209 / PR SR-2221). Merged since round 5 and expected to help E:

- the three friction items — SR-2151 / PR SR-2153 (a `draw` pose outranks the lock for the parts it holds; the result names them `lock_yielded_to_draw`), SR-2150 / PR SR-2172 (an ORDER-BOUND retry that moves a part re-runs every entry that had already read it; a later-listed `to` no longer needs `override`), SR-2138 / PR SR-2170 (a draw entry or chain step with a key outside the grammar declines, naming the key and the accepted set);
- the finish-pass stream — SR-2124 / PR SR-2129 (a repair run no longer cuts its own member's body), SR-2135 / PR SR-2148 (re-stub a glyph a promoted global label widened onto), SR-2152 / PR SR-2173, SR-2155 / PR SR-2160, SR-2156 / PR SR-2176, SR-2157 / PR SR-2171, SR-2165 / PR SR-2174, SR-2166 / PR SR-2214 (the frames that move power glyphs refuse a move onto a label's text), SR-2167 / PR SR-2178 (a coincident PWR_FLAG turns off its own rail glyph), SR-2175 / PR SR-2208, SR-2177 / PR SR-2215, SR-2179 / PR SR-2213 (a stacked PWR_FLAG with no free side moves along its own net), SR-2182 / PR SR-2187 (a later motif that re-poses an earlier motif's parts retracts the earlier wires), SR-2188 / PR SR-2212, SR-2209 / PR SR-2221 (labels drawn along their own conductor turn to read away from it), SR-2210 / PR SR-2220, SR-2216 / PR SR-2219;
- the judging instrument — SR-2146 / PR SR-2169 (pours at 35 % opacity in the judged `pcb.png`, with a track-visibility check), and the PCB judge prompt amendment 2 (SR-2145 / PR SR-2149; measured after the fact on round 5 in SR-2180 / PR SR-2181: 22 of 26 PCB pairs unchanged, no opposite-side panel change).

**Still open and expected to cost E:** the finish passes as a whole are still per-collision fixes rather than one occupancy check (SR-2015, SR-2017, SR-2036, SR-2046, SR-2052 open); the grammar limits round 4 and 5 listed (chains off vertical pins, no `place` offset or absolute position, 3/4-pin series/shunt, a feedback loop is not one chain); hierarchy with per-unit multi-unit parts; `.kicad_pro`-less boards route at the 0.2 mm default clearance; SR-1981 (edge-clearance errors from Freerouting).

## Arm
**E**, `prompts/arm_E.md` byte-for-byte as in rounds 3, 4 and 5 (sha256 `ef96c2eb5612…`). Tools are called from Python on a checkout of the code under test (`~/SilkRoute-worktrees/2005-r6`); the live MCP server does not enter. The coordinator's recording note appended to each brief is the round-5 one with the paths changed (`runs_r5` → `runs_r6`, worktree `2005-r5` → `2005-r6`).

## Cells
| circuit | callers |
|---|---|
| rp2040_min (40 parts) | Fable 5.1, Opus 5.5, Sonnet 5.5 |
| afe4ch (42 parts) | Fable 5.1, Opus 5.5, Sonnet 5.5 |
| daq_node (89 parts, 4 layers) | Fable 5.1, Opus 5.5, Sonnet 5.5 |

9 runs, one per cell, caller model set explicitly per spawn; exact model ID, start and end time and any interruption go in `runs_r6/<circuit>/E_<model>/run_meta.json`. Haiku is not re-run (round 4 answered the weak-caller question). Each arm is graded by `harness/evaluate.py` as in rounds 3–5.

**Launch order (new, stated up front):** three waves of three, one circuit per wave — rp2040_min, then afe4ch, then daq_node — each wave's three callers launched together and the next wave launched when the previous wave's three arms have all reported. Round 5 launched all nine at once and recorded as deviations an 80-minute Freerouting queue and a usage-limit interruption of six arms; waves trade wall time for cleaner per-arm timing. Wall time is therefore not comparable with round 5 (Q5 reports it anyway).

No A arm is re-run: A does not depend on the code. The committed A outputs are `runs/<circuit>/A` (Fable, round 2), `runs_r3/<circuit>/A_<model>` and `runs_r3/daq_node/A` (Fable).

## Pairs
For each cell, schematic and PCB:
- **primary:** E6_m vs A_m (new E vs the same caller's committed A). On daq_node the only committed A is Fable's; E6_opus and E6_sonnet are judged against it and reported as a separate, cross-caller row.
- **secondary:** E6_m vs E5_m (new E vs the same caller's round-5 E, `runs_r5/<circuit>/E_<model>`) — did the merges since round 5 help the same caller. Every cell has an E5.
- 4 pixel-identical controls per pair set (`harness/compose_pairs.py --controls 4`).

**Every PCB image in every pair is re-rendered with the SR-2146 composite** (`harness/evaluate.py` re-run on copies of the A and E5 projects, `_eval/` regenerated), so both sides of each PCB pair are seen through the same instrument. The schematic renders are unchanged in kind. The re-graded A and E5 metrics are reported next to the round-5 ones; a difference there is a harness change, not a design change, and is called out.

## Judging
Round 5's amendment 1 (SR-2108 / PR SR-2127), folded in: through the API, not in-session — `harness/render_sheets.py` (long edge >= 1400 px) → `harness/compose_pairs.py` (seeded sides, sealed `key.json`; seeds 2229–2232 for primary_sch, primary_pcb, secondary_sch, secondary_pcb) → `harness/judge_api.py` twice per batch, with the committed prompts `prompts/judge_schematic.md` (sha256 `dc8ddb5c834e…`) and `prompts/judge_pcb.md` (sha256 `a7faabd7bdac…`, i.e. WITH amendment 2), effort `high`, one pair per request, `--max-usd` on every run, `--key-file ~/.secrets/anthropic_key`:

```
STD=j1=claude-opus-5-5,j2_mirrored=claude-sonnet-5-5,j3=claude-fable-5-1
MIR=j1_mirrored=claude-opus-5-5,j2=claude-sonnet-5-5,j3_mirrored=claude-fable-5-1
```

- A judge's vote on a pair: its two orientations agree, else TIE. The panel's vote: at least 2 of the 3 judges' votes agree, else TIE. Every cell is reported with its vote split, never as a bare majority.
- One pass. A second STD+MIR pass is bought only if Q1's count lands on 6, 7 or 8, and then the cells whose split decided it are re-judged and both passes reported.
- `key.json` is read by `harness/judge_report.py` / `harness/analyze_r6.py` after every ballot is in, by nothing else. `analyze_r6.py` is committed with this file, before any arm runs.
- PCB fab-legal veto as in rounds 3–5 (exactly one side netlist-exact, 0 DRC errors, 0 unconnected ⇒ it wins). A cell whose arm produced no project is a forfeit. A ballot whose reasons file carries one placeholder reason for every pair is set aside unread and the judge replaced once.
- Controls: a judge that prefers a side on an identical control has made a false preference, reported per judge. A panel preference on any identical control means that batch is not trusted: re-judged once with a fresh seed; if the panel prefers again, the batch's cells are reported with that flag and do not count toward Q1.
- A TIE in a gate cell counts toward "ties or beats", as the wording says; the count is reported both ways and every TIE cell is named with its split.

## Pre-registered questions and how the answers will be read
- **Q1 (the SR-1852 gate):** over the 14 capable-caller primary cells that have a same-caller A (Fable, Opus, Sonnet × rp2040_min, afe4ch × schematic, PCB = 12, plus Fable daq_node × 2), **E ties or beats A on at least 7 ⇒ the mechanics gap is closed** for capable callers. Fewer ⇒ it is not; the count is compared with round 5's 2 of 14, round 4's 1 of 14 (re-judged under this protocol) and round 3's 0 of 14, and the E agents' notes name what is left.
- **Q2 (direction):** E6 vs E5, same caller, 18 pairs. E6 wins the majority of decided pairs ⇒ the merges since round 5 moved the output the way they were meant to, whatever Q1 says. Reported by modality. Round 5's Q2 was E4 over E5 11 of 18 with the PCB half taken under the SR-2146 fault; here both sides of every PCB pair are rendered the same way, so a PCB reversal relative to round 5 is read as instrument first, design second, unless the schematic half moves the same way.
- **Q3 (objective):** fab-clean cells (exact netlist, 0 DRC errors, 0 unconnected) — round 5 had 4 of 9. Reported, no threshold. Also: whether any build reported a merged net, declined entries and drift per draw report, and `lock_yielded_to_draw` / `order_bound_rerun` counts (the two round-5 friction fixes, visible in the result for the first time).
- **Q4 (friction):** each agent's list of where the tools did not do what the layout said, set against round 5's Q4 list (`place` needs `override`; lock-file trap; ORDER-BOUND retry re-pose; `.kicad_pro`-less default clearance; no hierarchy with multi-unit parts). Which items are gone, which remain, what is new.
- **Q5 (cost):** wall time, subagent tokens, build time per arm, judging USD.

## Known limits, stated up front
- One run per cell. Run-to-run variance of an agent arm is not measured, so a single flipped cell is weak evidence; the reading rests on the count.
- A and E5 were produced on other days; only E6 is new. The box runs other agents' work at the same time (a gate train was running at launch), so wall times are not comparable across rounds.
- The prompt forbids reading other arms' outputs but nothing enforces it; rounds 3–5 E outputs are in the same checkout.
- Routes are serialized on one Freerouting lock, so wall time includes queueing.
- The judges see renders, not netlists; the production lens agrees with judges at chance on placement.
- The A arms are 2–3 months old and were drawn by hand under earlier models; they are the fixed yardstick, not a moving one.

Deviations will be reported in `RESULTS_R6.md`, never silently folded in.

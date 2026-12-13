# SR-2378 — round 7: pre-registration (arm-E re-run after the one_global_label / occupancy / finish-pass merges; first round on the SR-2318 schematic judge prompt)

Committed before any round-7 arm runs. This is the blind gate of epic SR-1852, run again after round 6 (SR-2229, `RESULTS_R6.md`, PR SR-2242).

Round 6 (`origin/main` @ 0ef4f617) found that E tied or beat the same caller's A on 0 of 14 capable-caller cells (gate: 7). E6 beat E5 on 8 of 18 pairs. 3 of 9 boards were fab-clean. Every netlist was exact, and every draw report showed 0 declined / 0 drift. Round 6 concluded that the gate was lost on the finish layer the agent cannot steer, plus autorouter opens on the QFN boards (the fab veto), and that re-running on the same tools would not help. What every round-6 arm named first was the one-global-label flag standing across bus wires. Four arms gave up straight-wire buses for labels because of it.

**Code under test:** `origin/main` @ 16aeaf4c (2026-11-02). Merged since round 6, and expected to help E:

- **the item every arm named first:** SR-2244 / PR SR-2245 (one_global_label offers a new flag on the net's own wire runs and promotes the nets with the fewest choices first), SR-2249 / PR SR-2260 (a net whose every promotion costs a new flag gets it at a clear place; the restub reaches plain labels of promoted nets), SR-2265 / PR SR-2289 (the promoter's netlist guard);
- **one occupancy check for the finish passes** (round 6: "per-collision fixes rather than one occupancy check"): SR-2230 / PR SR-2237 (one occupancy builder, power-symbol net name drawn where the placers and the scorer look), SR-2310 / PR SR-2350 (that name no longer drawn through its own arrow), SR-2328 / PR SR-2345;
- **power glyphs and other finish passes:** SR-2015 / PR SR-2060 (power glyph on a `mirror: y` part), SR-2023 / PR SR-2053 (GND bus riding a body), SR-2054 / PR SR-2255 (a lethal power glyph on build_project), SR-2275 / PR SR-2290, SR-2314 / PR SR-2339 (PWR_FLAG lib override), SR-2125 / PR SR-2373 (zero-length wire source), SR-2154 / PR SR-2372 (legibility refine pass 2, labels), SR-2209 / PR SR-2262 (frame-split guard), SR-2263 / PR SR-2266 (stock rail glyphs tabled, flag OFF: no default change);
- **tools the arms call:** SR-1955 / PR SR-2006 (place-by-pads no longer silent), SR-1877 / PR SR-1887 (incremental lock rebuild), SR-1922 / PR SR-2283 (discrete with letter pin names), SR-2258 / PR SR-2259 (netlist partition), SR-1913 / PR SR-2316 (KRT stitch-planes escape via).

**Still open and expected to cost E:** autorouter opens on the QFN boards, with no routability check before routing (round 6: a legal floorplan produced 40 opens). Glyphs, PWR_FLAG placement and captions the agent cannot steer. `place` declines unless `override` is set (22/82 and 28/78 first-build declines in round 6). Hierarchy refused with multi-unit parts (SR-229). `mirror: "y"` as a no-op. SR-2357 (Reference/Value attribution) is **not** in the code under test; it is an open PR.

## Instrument change (stated before any ballot)
The schematic judge prompt is `prompts/judge_schematic.md` as amended by SR-2318 / PR SR-2322, sha256 `4568f3f98581…`. Rounds 1–6 used `dc8ddb5c834e…`. On the SR-2318 calibration set, the amendment moved Opus toward the engineer (opposite-side calls 3 → 1) and cost some position consistency (round-4 Opus 21 → 17). **The gate is judged with the new prompt.** For continuity, and not as the gate, the primary schematic pairs are judged once more with the old prompt (`judge_pipeline.sh judge_oldprompt`, same panel, same pairs, about $2). The Q1 schematic count is reported under both prompts, so a change from round 6 can be split into instrument and design. The PCB prompt is unchanged (`a7faabd7bdac…`).

## Arm
**E**: `prompts/arm_E.md`, byte for byte as in rounds 3–6 (sha256 `ef96c2eb5612…`). Tools are called from Python on a checkout of the code under test (`~/SilkRoute-worktrees/2378-r7`); the live MCP server does not enter. The coordinator's recording note appended to each brief is the round-6 one with the paths changed (`runs_r6` → `runs_r7`, worktree `2005-r6` → `2378-r7`).

## Cells
| circuit | callers |
|---|---|
| rp2040_min (40 parts) | Fable 5.1, Opus 5.5, Sonnet 5.5 |
| afe4ch (42 parts) | Fable 5.1, Opus 5.5, Sonnet 5.5 |
| daq_node (89 parts, 4 layers) | Fable 5.1, Opus 5.5, Sonnet 5.5 |

9 runs, one per cell, with the caller model set explicitly on each spawn. The exact model ID, start and end time, and any interruption go in `runs_r7/<circuit>/E_<model>/run_meta.json`. Each arm is graded by `harness/evaluate.py` as in rounds 3–6.

**Launch order, as in round 6:** three waves of three, one circuit per wave: rp2040_min, then afe4ch, then daq_node. Each wave's three callers launch together, and the next wave launches when all three arms of the previous wave have reported.

No A arm is re-run: A does not depend on the code. The committed A outputs are `runs/<circuit>/A` (Fable, round 2), `runs_r3/<circuit>/A_<model>` and `runs_r3/daq_node/A` (Fable). The A and E6 PCB images come from the round-6 re-grade (`_eval/` with the SR-2146 composite); they are re-graded here with `harness/evaluate.py` at the code under test, and any metric that differs from round 6's is called out as a harness change.

## Pairs
For each cell, schematic and PCB:
- **primary:** E7_m vs A_m (the new E against the same caller's committed A). On daq_node the only committed A is Fable's. E7_opus and E7_sonnet are judged against it and reported as a separate cross-caller row.
- **secondary:** E7_m vs E6_m (the new E against the same caller's round-6 E, `runs_r6/<circuit>/E_<model>`). This asks whether the merges since round 6 helped the same caller.
- 4 pixel-identical controls per pair set (`harness/compose_pairs.py --controls 4`).

## Judging
The same as round 6 (`judging/r7/judge_pipeline.sh render | compose | judge | judge_oldprompt | report`):
- `harness/render_sheets.py` (long edge ≥ 1400 px), then `harness/compose_pairs.py` (seeded sides, sealed `key.json`; seeds 2378–2381 for primary_sch, primary_pcb, secondary_sch, secondary_pcb), then `harness/judge_api.py` twice per batch;
- effort `high`, one pair per request, `--max-usd` on every run, `--key-file ~/.secrets/anthropic_key`.

```
STD=j1=claude-opus-5-5,j2_mirrored=claude-sonnet-5-5,j3=claude-fable-5-1
MIR=j1_mirrored=claude-opus-5-5,j2=claude-sonnet-5-5,j3_mirrored=claude-fable-5-1
```

- **Votes.** A judge's vote on a pair is its call when its two orientations agree, otherwise TIE. The panel's vote is the call at least 2 of the 3 judges agree on, otherwise TIE. Every cell is reported with its vote split, never as a bare majority.
- **One pass.** A second STD+MIR pass is bought only if Q1's count lands on 6, 7 or 8. Then the cells whose split decided it are re-judged, and both passes are reported.
- **Sealing.** `key.json` is read only by `harness/judge_report.py` and `harness/analyze_r7.py`, and only after every ballot is in. `analyze_r7.py` is committed with this file, before any arm runs.
- **Veto and forfeit.** The PCB fab-legal veto is as in rounds 3–6: when exactly one side is netlist-exact with 0 DRC errors and 0 unconnected, that side wins. A cell whose arm produced no project is a forfeit. A ballot whose reasons file carries one placeholder reason for every pair is set aside unread, and the judge is replaced once.
- **Controls.** A judge that prefers a side on an identical control has made a false preference, reported per judge. A panel preference on any identical control means the batch is not trusted. It is re-judged once with a fresh seed; if the panel prefers again, the batch's cells are reported with that flag and do not count toward Q1.
- **TIEs.** A TIE in a gate cell counts toward "ties or beats", as the wording says. The count is reported both ways, and every TIE cell is named with its split.

## Pre-registered questions and how the answers will be read
- **Q1 (the SR-1852 gate):** over the 14 capable-caller primary cells that have a same-caller A (Fable, Opus and Sonnet × rp2040_min and afe4ch × schematic and PCB = 12, plus Fable daq_node × 2), **E ties or beats A on at least 7 ⇒ the mechanics gap is closed** for capable callers. Fewer ⇒ it is not. The count is compared with round 6's 0, round 5's 2, round 4's 1 and round 3's 0 of 14. The 6 schematic cells are also reported under the old prompt; that comparison is the like-for-like one with round 6.
- **Q2 (direction):** E7 vs E6, same caller, 18 pairs. If E7 wins the majority of decided pairs, the merges since round 6 moved the output the way they were meant to, whatever Q1 says. Reported by modality. The schematic half is the one the merges target. The PCB half has no targeted change (only SR-1913 touches routing, and only the KRT stitch path), so a PCB move is read as run-to-run variance first.
- **Q3 (objective):** fab-clean cells (exact netlist, 0 DRC errors, 0 unconnected); round 6 had 3 of 9. Reported, with no threshold. Also: whether any build reported a merged net, declined entries and drift per draw report, and the global-label promotions per schematic (the targeted item).
- **Q4 (friction):** each agent's list of where the tools did not do what the layout said, set against round 6's Q4 list. That list: `place` needs `override`; flags standing across bus wires; glyphs, PWR_FLAG and captions unsteerable; no routability signal before routing; no hierarchy with multi-unit parts; `mirror: "y"` a no-op. The report says which items are gone, which remain, and what is new.
- **Q5 (cost):** wall time, subagent tokens, build time per arm, judging USD (including the old-prompt pass).

## Known limits, stated up front
- One run per cell. Run-to-run variance of an agent arm is not measured, so a single flipped cell is weak evidence; the reading rests on the count.
- A and E6 were produced on other days; only E7 is new. The box runs other agents' work at the same time, so wall times are not comparable across rounds.
- The prompt forbids reading other arms' outputs, but nothing enforces it; the round 3–6 E outputs are in the same checkout.
- Routes are serialized on one Freerouting lock, so wall time includes queueing.
- The judges see renders, not netlists; the production lens agrees with judges at chance on placement.
- The A arms are 2–3 months old and were drawn by hand under earlier models. They are the fixed yardstick, not a moving one.
- The instrument changed between rounds 6 and 7. The old-prompt pass covers the schematic half only.

Deviations will be reported in `RESULTS_R7.md`, never silently folded in.

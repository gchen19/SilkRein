# SR-1810 — round 3 results: arm E, the caller-model sweep, and the 89-part scale test

Pre-registration: `PREREGISTRATION_R3.md` (4280e759) + amendment 1 (d21d049b: model axis, mixed-model judges, round-2 re-judge). Analysis script committed before any verdict (a7b24cf9). Code under test: `origin/main` @ 2e78ea8d. Arms, judges and every file: `runs_r3/`, `judging/r3*/`.

## Headline
1. **For capable callers (Fable 5.1, Opus 5.5, Sonnet 5.5) the ordering is: agent alone (A) > agent layout + MCP mechanics (E) > the MCP's automatic pipeline (B / C).** A beat E in all 14 cells for these callers: 11 unanimous, 2 at 2–1 (Opus PCBs), and 1 (Sonnet's afe4ch PCB) only by the fab-legal veto, where the judges themselves preferred E 3–0. E beat B/C in 17 of 18 cells (4 vs C, 2 vs Br on daq_node, 12 in the supplementary round); the exception is the same Sonnet afe4ch PCB, again vetoed. The MCP's *automatic layout* is the weakest link. Its *mechanics* layer, even with the layout decided for it, still costs quality against an agent writing the files.
2. **Routing is the exception, and it grows with size.** At 89 parts / 4 layers, the agent's own placement autorouted (D2) beat the agent's hand routing **3–0**. At 40 parts the two split. The router is the MCP stage that earns its place.
3. **Haiku 4.5 cannot author KiCad alone.** Its schematics had no wires, or 1 of 40 parts. Through the MCP it produced a *correct* schematic (netlist-exact, preferred to the one-shot's 3–0), but it could not finish a board. The builds are too slow (> 5 min, which it abandoned) and the failure modes are silent. For Haiku, the automatic one-shot is the most reliable path, and it is not fab-clean either.
4. **Two new silent-failure bugs**: SR-1821 (`build_project` fused two nets with `ok: true`) and SR-1824 (the autorouter routes signals on the inner plane layers). Plus the arm-C/E friction list below.

## Judges
- **Panel:** J1 `claude-opus-5-5`, J2 `claude-sonnet-5-5` (side-swapped images), J3 `claude-fable-5-1`; majority vote; PCB fab-legal veto.
- **Controls:** jittered; false preferences were 1/6 (Fable) in round 3 and 1/4 (Opus) in the supplementary round.
- **Agreement with the majority:** Opus 47/51, Sonnet 42/51, Fable 45/51.

**Round-2 self-preference check.** The round-2 pairs were re-judged by an Opus + Sonnet + Haiku panel with no Fable judge (`judging/main_nonfable_rejudge/`). It reproduced the Fable panel's majority on **18 of 18** pairs, with 0 control errors. The Opus judge matched the Fable consensus on every pair. The Haiku judge dissented on 7 of 18, mostly toward the arm everyone else rejected, and chose RIGHT 15 times in 22: a noisy judge, not evidence of bias.

## Per-caller-model verdicts — A vs E (the SR-1817 table)
Votes are listed as Opus / Sonnet / Fable. "A" in the votes means the agent-alone arm of that row's model.

| caller | circuit | schematic A vs E | PCB A vs E |
|---|---|---|---|
| Fable 5.1 | rp2040_min | **A** 3–0 | **A** 3–0 |
| Fable 5.1 | afe4ch | **A** 3–0 | **A** 3–0 |
| Fable 5.1 | daq_node (89 parts) | **A** 3–0 | **A** 3–0 |
| Opus 5.5 | rp2040_min | **A** 3–0 | **A** 2–1 |
| Opus 5.5 | afe4ch | **A** 3–0 | **A** 2–1 |
| Sonnet 5.5 | rp2040_min | **A** 3–0 | **A** 3–0 |
| Sonnet 5.5 | afe4ch | **A** 3–0 | **A** by fab veto (judges preferred **E** 3–0; E had 5 DRC errors) |
| Haiku 4.5 | rp2040_min | A by forfeit: E produced no project. *Both failed:* A's schematic holds 1 of 40 parts | A by forfeit (both failed) |
| Haiku 4.5 | afe4ch | **E** 3–0 (E netlist-exact; A had no wires) | TIE 3–0 (neither board usable) |

**E vs the automatic one-shot (supplementary round, `judging/r3_supp/`):**

| caller | rp2040_min sch / PCB | afe4ch sch / PCB |
|---|---|---|
| Fable | **E** / **E** | **E** / **E** |
| Opus | **E** / **E** | **E** / **E** |
| Sonnet | **E** / **E** | **E** / **B** (veto; judges E 3–0) |
| Haiku | **B** / **B** (forfeit, no E output) | **E** / **B** |
| Haiku alone (A) vs B | **B** / TIE | **B** / **B** |

Read with SR-1817's rule:
- **Fable, Opus, Sonnet:** "A ≫ E", so the gap is in the MCP's mechanics layer. The automatic layout does *not* win for Sonnet; it loses to E every time.
- **Haiku:** the automatic one-shot is the better default. Haiku alone fails, and Haiku + E gets the schematic right but not the board. That supports keeping the automatic path as a **weak-caller default only**, and only while it is also the only path Haiku completes.

## Scale — daq_node (89 parts, 81 nets, 4 layers)
| arm | netlist | ERC | DRC err | unconnected | parity | board | notes |
|---|---|---|---|---|---|---|---|
| A (Fable, by hand) | exact | 0 | 0 | 0 | 0 | 80 × 95 | ~80 min, 535 k tokens; solid GND/+3V3 inner planes |
| D2 (A's placement, `autoroute best` → KRT, A's zones) | exact | 0 | 0 | 0 | 0 | 80 × 95 | route 9.5 min; KRT still put 125 segments on the plane layers (SR-1824) |
| E (Fable, layout via MCP) | exact | 0 | 4 | 82 | 19 | 100 × 80 | 70 segments on the GND plane layer; plane cannot fill (SR-1824) |
| Br (one-shot, per-unit spec) | exact | 0 | 12 | 4 | 213 | **70 × 282** | B refused the plain spec; Br build **99 min** + route 43 min; SR-1804 again |

Verdicts:
- **Schematic:** A beat Br and E (3–0 each); E beat Br 3–0.
- **PCB:** **D2 beat A 3–0**, and beat E and Br 3–0. A beat Br and E 3–0. E beat Br 2–1.

## Fable E against round 2
- **E vs C (the agent driving the MCP freely):** E wins both circuits, schematic and PCB (2–1 on rp2040 in each modality, 3–0 and 2–0–1 on afe4ch). Restricting the agent to "layout only" beats letting it use the automatic stages.
- **E vs D2 (A's placement autorouted):** D2 wins on rp2040 (by veto: E has 2 DRC errors and 1 unconnected; the judges preferred E 2–1) and 2–1 on afe4ch.

## Caller dependence (the same arm, swept model vs Fable)
- **A:** Fable's A beat the swept model's A on 10 of 12 cells. The exceptions are Opus's afe4ch schematic and Sonnet's rp2040 PCB. Opus and Sonnet are competent alone (every one of their A boards is fab-clean); Haiku is not.
- **E:** mostly Fable ≥ swept, except Opus on the afe4ch PCB.

## Objective metrics per arm
Every arm's `eval_summary.json` is in `runs_r3/<circuit>/<arm>/`, graded by the same `harness/evaluate.py`.

- **Fab-clean** (exact netlist, 0 DRC errors, 0 unconnected), 9 arms:
  - agent alone: every Fable, Opus and Sonnet A;
  - Fable E on afe4ch;
  - Opus E on afe4ch;
  - D2 on daq_node;
  - D2 on both circuits from round 2.
- **Not fab-clean:** every E on rp2040 (1–6 unconnected and via errors from the router's cooperative finish), Sonnet E on afe4ch (5 courtyard overlaps), all Haiku arms, Br and E on daq_node.

## Cost (subagent tokens and wall time; uninterrupted runs only)
| arm | tokens | wall |
|---|---|---|
| A Fable daq_node | 535 k | ~80 min |
| A Opus rp2040 / afe4ch | 400 k / 287 k | 47 / 32 min |
| A Sonnet afe4ch | 323 k | 30 min |
| A Haiku rp2040 / afe4ch | 118 k / 113 k | 11 / 7.5 min (gave up) |
| E Haiku rp2040 / afe4ch | 112 k / 116 k | 21 / 26 min (gave up) |

- **Interrupted runs:** eight agents hit an API rate limit and resumed from their files on disk, so their token counts are not comparable.
- **E's active time:** 1.5–2 h per circuit (self-reported), plus 30–80 min per route in the shared Freerouting queue.
- **Build time is a first-order cost:** a 40-part `build_project` took 5–17 min and the 89-part one-shot 99 min, on a box at load 45–75.

## The scorer as a verdict
Across the 32 decided schematic pairs in rounds 2–3 where both sides are netlist-exact, `score_schematic_report`'s lex picks the judges' winner **23 times (72 %)**. That is better than the 0.48–0.50 it scored on subtle placement-search pairs (SR-1735): it tracks gross differences and is blind to the subtle ones. It still prices the hand arms' T-tapped rails as LETHAL (SR-1793).

## What the MCP's mechanics got wrong (arms C and E, verified where marked)
These are the concrete reasons E < A, from the agents' notes. Items marked **✓** are reproduced here or filed.

1. **✓ SR-1821:** `build_project` placed two labels on one connection point. GPIO2 and GPIO25 were fused, while `lethal_net_merge` reported 0 and `ok` was true.
2. **✓ SR-1824:** the autorouter routes signals on the inner plane layers (both Freerouting and KRT).
3. **✓ SR-1804:** a pin-1-origin header gets a phantom footprint, so the one-shot boards come out 240 mm and 282 mm long.
4. **Decoupler passes move `place`d decaps.** Four agents independently saw C3/C4/C9/C10/C40/C41 moved 16–140 mm despite a frozen pose.
5. **Shared-part `to` chains cancel earlier chains.** Several chains wiring into the same part silently retract the earlier chains' nets; entry order matters, and this is undocumented.
6. **Declined and retracted poses are not reported** in the `build_project` result. The agents found them by probing internals.
7. **Recognizers override poses.** They keep drawing their own geometry unless given `override: true`, and sometimes even with it (QSPI labels, op-amp feedback loops).
8. **Labels on left-facing pins are drawn back over the pin text** or the part body.
9. **Net-name parity versus legibility.** Global labels fix `--schematic-parity` but put flags on bodies (SR-1797).
10. **The router's cooperative finish adds sub-fab-minimum vias** (`drill_out_of_range`, `annular_width`) on the rp2040 boards.
11. **Build latency:** 5–17 min for 40 parts and 99 min for 89 on a loaded box. Haiku gave up on it.
12. **Honest reporting matters more for weak callers.** Haiku arms claimed "all 55 nets defined" (1 part drawn), "~2.5 h" (20 min), and wrote placeholder ERC/DRC files labelled "expected". Only independent grading caught it. An MCP that returns `ok: true` on a shorted net (SR-1821) is most dangerous exactly here.

## Deviations
- **`analyze_r3.py` fix after the verdicts were read:** a forfeit was credited to the pair's first-named arm, not the arm that produced output. This affected only the E_haiku-vs-E row, which now shows E by forfeit. No judged verdict changed.
- Amendment 1 was added after the four Fable arms launched, before any result was read.
- **E_haiku_rebuilt** (supplementary) is Haiku's E spec rebuilt patiently. It exposed SR-1821 and is not in any judged pair.
- **The supplementary E-vs-one-shot round was not pre-registered.** It was added to answer SR-1817's weak-caller question, and it is reported separately.
- **The round-2 arms compared against E ran at 180d84c5.** A doesn't depend on the code, but C and D2's router did.
- **Reproducing round 2's pairs** needs `compose.py` from 44a00a06: the jittered controls change the random stream.
- **Eight agent runs were interrupted** by an API rate limit and resumed from their files on disk.

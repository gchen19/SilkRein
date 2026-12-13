# Cross-caller judging of the round-7 arms — Fable vs Opus vs Sonnet on the same circuit (2026-11-06)

Round 7 (`RESULTS_R7.md`) judged each caller's E7 against **its own** A. This pass pairs the **callers**: for each circuit and modality, the three E7 drawings against each other and the three A drawings against each other. Same round-gate panel (`claude-opus-5-5`, `claude-sonnet-5-5`, `claude-fable-5-1`), both orders, holistic ask, effort high; a judge's vote is its two orientations' call when they agree, else TIE; panel = ≥ 2 judges agree. Stimuli are the round-7 PNGs unchanged (`judging/r7` renders). daq_node's A arm is one Fable build shared by every caller, so the A sets hold rp2040_min and afe4ch only.

30 real pairs, 30 pixel-identical controls, 360 ballots. **Controls: 0 panel false preferences in all 12 sets** (single-judge single-order slips on 5 controls, all absorbed by both-orders / panel). **Cost $7.11.** Ballots, sealed keys, manifests, scripts and the per-pair report: `judging/xcaller_1852/` (the PNGs are not committed; `scripts/xcaller_compose.sh` regenerates them from the round-7 renders with the same seeds).

## E7 — the MCP mechanics layer, agent-specified layout

| modality | Opus vs Fable | Fable vs Sonnet | Opus vs Sonnet | order |
|---|---|---|---|---|
| schematic | **Opus 3 / 0 / 0** | **Fable 3 / 0 / 0** | **Opus 3 / 0 / 0** | Opus > Fable > Sonnet |
| PCB | Opus 2 / tie 1 / 0 | Fable 2 / tie 1 / 0 | Opus 2 / tie 1 / 0 | Opus > Fable > Sonnet (rp2040_min ties every cell) |

(cells read `wins / ties / losses` for the first-named caller)

## A — the agent writing KiCad directly

| modality | Fable vs Opus | Fable vs Sonnet | Opus vs Sonnet | order |
|---|---|---|---|---|
| schematic | Fable 1 / tie 1 / 0 | **Fable 2 / 0 / 0** | **Opus 2 / 0 / 0** | Fable ≥ Opus > Sonnet |
| PCB | **Fable 2 / 0 / 0** | Fable 1 / tie 1 / 0 | Opus 1 / tie 1 / 0 | Fable > Opus ≥ Sonnet |

## Reading

1. **Sonnet is last in every cell** of both arms and both modalities (0 wins in 20 pairs). Its boards are the three round-7 arms that were not fab-clean, and the judges' first words on its sheets are the same as round 7's: "long diagonal wires crossing the sheet", "BAT54S values over diode pins, 100nF over R2".
2. **The top of the order flips with the arm.** Writing KiCad directly, Fable's drawings beat Opus's (A: 3 wins, 2 ties, 0 losses across modalities). Through the mechanics layer, Opus's beat Fable's (E7: 5 wins, 1 tie, 0 losses), and the schematic cells are unanimous in both orders from all three judges, the Fable judge included. Three circuits is not a large sample, but the E7 schematic verdicts leave no tie to hide in. One reading, consistent with round 7's Q4 friction list: the E7 result is bounded by what the grammar lets a caller steer, and Opus spent its budget differently (forced labels on J3, re-routes after the detached-board route) than Fable (more `place` entries, more declined chains). Whether that is the caller or the run is a question for a replicate, not for this pass.
3. **The judges credit the same things in every winning drawing:** framed functional blocks, connectors on the board edge, decoupling tight to the IC, no text collisions. They mark the same things down: labels over pin numbers, values on bodies, diagonal wires. None of these is a draw-grammar feature; all are the finish layer round 7 named as the next lever.
4. This is a between-callers comparison under one protocol; it does not change the round-7 gate (0/14), which compares each caller against itself.

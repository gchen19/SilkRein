# SR-1798 — 40+ part authoring A/B: results

Design and analysis: `PREREGISTRATION.md` (committed 68e89000 before any arm ran). Code under test: `origin/main` @ 180d84c5, KRT v0.22.0 provisioned. Parent question: SR-1792.

## Headline
**The agent writing KiCad directly won all 10 of its pre-registered pairs, unanimous 3/3 on 9 and 2/1 on the tenth**; its only loss came in the supplementary D2 round, where the autorouter beat its hand routing on the analog board. That includes the agent *driving* the MCP tools through the intended workflow (arm C) on both the schematic and the board. The MCP arms that improved on the one-shot did so mostly by the agent supplying the layout the tools could not (spec hints, explicit sheets, locked placements). The autorouter is the one component that held its own: on the agent's own placement it produced fab-clean boards in 34–116 s, and with ground pours restored the judges split 1–1 with hand routing.

Controls: 0 false preferences on 6 identical pairs (main round) and 4 (supplementary round). One judge in each round detected the identical pairs by pixel-diffing the halves — see *Protocol notes*.

## Objective metrics (`harness/evaluate.py`, same for every arm)
| circuit | arm | netlist | ERC err | DRC err | unconn | parity | board mm | vias | track mm | lex L,H,S,C (reported only, SR-1793) |
|---|---|---|---|---|---|---|---|---|---|---|
| rp2040_min | **A** agent alone | exact | 0 | 0 | 0 | **0** | 46 × 75 | 55 | 1613 | 6,2,100,8 |
| rp2040_min | B MCP one-shot | exact | 0 | **8** | **24** | 141 | **56 × 240** | 103 | 4739 | 4,30,102,54 |
| rp2040_min | C agent + MCP | exact | 0 | **7** | **8** | 42 | 64 × 44 | 130 | 2019 | 0,12,82,78 |
| rp2040_min | D A-placement, autorouted | exact | 0 | 0 | 0 | 0 | 46 × 75 | 53 | 1832 | = A |
| rp2040_min | D2 = D + A's GND pours | exact | 0 | 0 | 0 | 0 | 46 × 75 | 53 | 1832 | = A |
| afe4ch | **A** agent alone | exact | 0 | 0 | 0 | **0** | 76 × 35 | 120 | 628 | 0,0,24,21 |
| afe4ch | B MCP one-shot | — | — | — | — | — | — | — | — | **refused** (`MultiUnitEmissionError`) |
| afe4ch | Br one-shot after the fix the error names | exact | 0 | 0 | 0 | 75 | 54 × 61 | 60 | 1665 | 2,9,38,37 |
| afe4ch | C agent + MCP | exact | 0 | 0 | 0 | 42 | 66 × 40 | 32 | 618 | 1,3,47,15 |
| afe4ch | D A-placement, autorouted | exact | 0 | 0 | 0 | 0 | 76 × 35 | 14 | 725 | = A |
| afe4ch | D2 = D + A's GND pours | exact | 0 | 0 | 0 | 0 | 76 × 35 | 14 | 725 | = A |

Every arm that produced output got the netlist exactly right.

**Cost**:
- **A:** afe4ch took 55 min wall and ~394 k subagent tokens, uninterrupted. rp2040 took ~70 min (self-reported) and was interrupted once by an API rate limit.
- **C:** ~2 h 15 min (rp2040) and ~2 h 30 min (afe4ch) of agent work, both interrupted once, including 30–60 min per route waiting in the shared Freerouting queue.
- **B build:** 999 s for rp2040 on a box at load 45–75; the afe4ch refusal was immediate and Br took 117 s.
- **B route:** 62 min for rp2040; Br took 3 min.
- **D route:** 116 s (rp2040) and 34 s (afe4ch).

Token counts for interrupted agents are not comparable, so they are not reported.

## Blind verdicts (`judging/main`, `judging/d2`; three judges, majority, J2 on side-swapped images)
| question | rp2040_min | afe4ch |
|---|---|---|
| **S1** schematic, A vs B | **A** 3/3 | B refused (Br: **A** 3/3) |
| **S2** schematic, A vs C | **A** 3/3 | **A** 3/3 |
| schematic, C vs B / Br | C 3/3 | C 3/3 |
| **P1** PCB, A vs D (hand vs autorouted, same placement) | **A** 3/3 | **A** 3/3 — *confounded, see D2* |
| P1′ PCB, A vs D2 (pours equalized) — supplementary | **A** 3/3 | **D2** 3/3 |
| **P2a** PCB, A vs B / Br | **A** 3/3 (and fab-legal veto) | **A** 3/3 (Br) |
| **P2b** PCB, A vs C | **A** 3/3 (and fab-legal veto) | **A** 2/1 |
| **P2c** PCB, D vs C | **D** by fab-legal veto (judges preferred C 3/3) | **C** 3/3 |
| PCB, C vs B / Br | C 3/3 | C 3/3 |

What the judges said, condensed from `judging/*/j*.reasons.json`:
- **A schematics:** "labelled functional blocks", "four clean channel rows flowing into the ADC".
- **MCP schematics:**
  - B and Br: "scattered", "overlapping labels around the ADC/LDO", "long detour wires".
  - C: "overlapping labels in the flash/mcu sheets", "pile of decoupling caps above the MCU", "blocks scattered".
- **B rp2040 board:** "absurdly elongated", "dangling track", "decaps gridded far from the MCU".
- **Br afe4ch board:** "passives in a grid far from the op-amps, long looping tracks".
- **D vs A (P1):** every reason cites D's *missing ground pour*. That made P1 a comparison of "pours" against "no pours", not of routing, so D2 restores A's own zones on D's tracks.
- **With pours equal (P1′):**
  - The router wins the analog board: "shorter and more direct, fewer long loops".
  - It loses the dense MCU board: "diagonal pour-slicing traces fragment both ground planes" against A's "orderly orthogonal fan-out, decaps ringed tight around the RP2040".

## Answers to the pre-registered questions
- **S2 → A won both circuits.** Pre-registered reading: the autonomous schematic path does not beat the agent even when the agent drives it. This is evidence for **approach B** of SR-1792 (the agent authors; the MCP supplies primitives and checks).
- **P1 → A won both, but that comparison was confounded by the missing pours.** The supplementary P1′ splits 1–1. Neither pre-registered reading applies cleanly: the router is competitive on a simple board and loses on a dense 0.4 mm QFN fan-out on 2 layers. Evidence for **approach C** (hybrid by stage) is partial. Routing is not the bottleneck at 40 parts, and it is not a liability either.
- **P2 → neither B nor C beat A or D on either circuit.** MCP *placement* does not earn its place at this scale. Arm C's best board (afe4ch) was, in its own words, "effectively mine, not the placer's": every part was locked through the constraints file after `place_board` "gave poor floorplans with overlapping courtyards".

## What arm C found in the tools (its notes; the first is verified)
1. **The board placer models every courtyard as symmetric about the footprint origin**, so a pin-1-origin 1×20 header becomes a ~99 mm phantom. This is why B's board is 240 mm long. Verified in `footprint_geom._envelope_half_extents` and filed as **SR-1804**.
2. **`MultiUnitEmissionError` on a quad op-amp listed once.** Every spec written from a netlist lists it that way. The error is loud and names the fix, which is the right way to fail, but no one-shot caller gets past it.
3. **`subsystem` hints have side effects.** They drive the auto-splitter (sheet names like `debug_and_flash_and_gpio_and_power_and_x_p1`) and add a symbol field that fails `--schematic-parity` on every part: 40–42 of C's parity items.
4. **Per-sheet `PWR_FLAG` insertion lands on signal nets** (QSPI_SCLK, RUN, SWCLK) and on +3V3 on a sheet without its regulator, which caused ERC pin-to-pin errors.
5. **`refine_region` accepts moves that look worse** when rendered.
6. **`build_project` does not report which `draw` poses it declined.** A `place` on an op-amp unit claimed by a motif is declined, and `override` on it shorts 3 nets.
7. **Subsystem frames are laid out before the draw poses grow them**, so frames overlap. There is no knob to fix the order.
8. **The cooperative KRT finish added fab errors** on rp2040, and `autoroute` returned `ok: false` for it.
9. **`lever_budget_seconds` spent 37 min** to pick one lever.

## Deviations from the pre-registration (all reported, none replace a pre-registered row)
- **Br** (supplementary) is B on afe4ch after the one spec change `MultiUnitEmissionError` names, which splits U1 into 5 per-unit entries. Pre-registered B on afe4ch is recorded as *no output*.
- **D2** (supplementary): D's routed boards plus A's own GND zone definitions, refilled. It was added after the P1 reasons showed a pour confound, and judged in a separate round (`judging/d2`) by 3 fresh judges.
- **`harness/evaluate.py`** was fixed mid-run to score every sheet file, because scoring a hierarchical root reported a vacuous (0,0,0,0). Every arm was re-graded with the fixed version.
- **Interruptions:** three agent arms (A-rp2040, C-rp2040, C-afe4ch) were interrupted by an API rate limit and resumed from their files on disk.

## Protocol notes for the next round
- **Controls are detectable.** In each round one judge (D2-J1, D2-J2) found the identical pairs by pixel-diffing the halves. The controls therefore bound bias only for judges that don't. Jitter control halves next time (re-render with a sub-mm offset or a different dpi).
- **Two circuits and three judges give a directional signal.** Unanimity on 17 of 18 main-round pairs is strong for *these* circuits, but the ledger needs more circuits before a default changes (SR-1792).
- **Not tested here:** 4-layer boards, 100+ parts, and hierarchical designs authored by A. solar_charger-scale work stays with SR-1777's sealed set.

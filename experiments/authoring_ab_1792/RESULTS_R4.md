# SR-1963 — round 4 results: arm E re-run on the fixed mechanics layer

Pre-registration: `PREREGISTRATION_R4.md` (51d7fc5e). Analysis script committed before any verdict was read (398c915d, `harness/analyze_r4.py`). Code under test: `origin/main` @ 1d6feb43. Arms: `runs_r4/`; ballots, key and verdicts: `judging/r4/`. Run 2026-10-06.

## Headline
1. **The SR-1852 gate is not met.** E ties or beats the same caller's agent-alone output (A) on **1 of 14** capable-caller cells (gate: 7; round 3: 0). The one win is Opus's afe4ch PCB, 2–1.
2. **The two modalities fail for different reasons.**
   - **Schematic: A wins 7 of 7**, five of them 3–0. The judges' reasons are the same every time: label and text collisions, and no titled functional blocks.
   - **PCB: the judges preferred E on 3 of the 7 cells** (Opus afe4ch 2–1, Opus rp2040_min 2–1, Fable daq_node 3–0). Two of those went to A on the fab-legal veto, because E's board had 1–5 unrouted connections. On daq_node all three callers' E boards were preferred 3–0 to Fable's hand-routed A and all three lost on the veto.
3. **The mechanics fixes did what they were meant to.** No capable-caller arm reported a moved pose: every `draw` entry was posed with 0 drift (36–155 entries per arm) and every locked footprint is where the agent put it. Ten of eleven netlists are exact (all but Haiku's afe4ch), schematic parity is 0 on nine of eleven arms (round 3: 19–75 items), and no build fused nets.
4. **What is left is not pose fidelity.** It is (a) the finishing passes the agent cannot steer — net-label, power-glyph and caption placement, and one global label per net; (b) what the `draw` grammar cannot say; (c) the autorouter not finishing a 0.4 mm QFN escape.

## Q1 — E vs the same caller's A (the gate)
Votes are Opus / Sonnet / Fable. "veto" = the judges' majority was overridden because exactly one side is fab-legal.

| caller | circuit | schematic | PCB |
|---|---|---|---|
| Fable | rp2040_min | A 3–0 | A 3–0 |
| Fable | afe4ch | A 3–0 | A 3–0 |
| Fable | daq_node | A 3–0 | A by veto (judges **E 3–0**; E has 5 unconnected) |
| Opus | rp2040_min | A 2–1 | A by veto (judges **E 2–1**; E has 1 unconnected) |
| Opus | afe4ch | A 3–0 | **E 2–1** |
| Sonnet | rp2040_min | A 3–0 | A 2–1 |
| Sonnet | afe4ch | A 3–0 | A 2–1 |
| Haiku | rp2040_min | **E 3–0** | A 3–0 |
| Haiku | afe4ch | **E** 2–0–1 | **E 3–0** |

Gate count (Fable, Opus, Sonnet; 14 cells): **E 1, ties 0, A 13.**

daq_node, cross-caller (the only committed A is Fable's; not in the gate): Opus E and Sonnet E each lose the schematic 2–1 and lose the PCB on the veto with the judges 3–0 for E.

## Q2 — new E vs the same caller's round-3 E
| caller | circuit | schematic | PCB |
|---|---|---|---|
| Fable | rp2040_min | round 3, 2–1 | round 3, 2–1 |
| Fable | afe4ch | round 3, 2–1 | **new** 2–1 |
| Fable | daq_node | tie | **new** 3–0 |
| Opus | rp2040_min | **new** 3–0 | **new** 3–0 |
| Opus | afe4ch | round 3, 2–1 | **new** 3–0 |
| Sonnet | rp2040_min | **new** 2–1 | round 3, 3–0 |
| Sonnet | afe4ch | **new** 2–1 | **new** by veto (judges tied) |
| Haiku | afe4ch | round 3, 3–0 | **new** 3–0 |

**New E wins 9, ties 1, round-3 E wins 6** of 16. By modality: PCB 6–2 for the new run, schematic 3–4–1. The pre-registered reading ("wins the majority of decided pairs") is met, 9 of 15, but narrowly, and one run per cell cannot separate a fix from run-to-run variation. The PCB direction is the firmer half.

## Q3 — objective metrics
Graded by `harness/evaluate.py`; each arm's `eval_summary.json` is in its run directory.

| circuit | caller | netlist exact | ERC err | DRC err | unconnected | parity |
|---|---|---|---|---|---|---|
| afe4ch | Fable | yes | 0 | 0 | 0 | 0 |
| afe4ch | Opus | yes | 0 | 0 | 0 | 0 |
| afe4ch | Sonnet | yes | 0 | 0 | 0 | 0 |
| afe4ch | Haiku | **no** | 2 | 16 | 2 | 45 |
| rp2040_min | Fable | yes | 0 | 1 | 1 | 0 |
| rp2040_min | Opus | yes | 0 | 0 | 1 | 0 |
| rp2040_min | Sonnet | yes | 0 | 633 | 4 | 0 |
| rp2040_min | Haiku | yes | 0 | 1691 | 93 | 0 |
| daq_node | Fable | yes | 0 | 0 | 5 | 4 |
| daq_node | Opus | yes | 0 | 0 | 1 | 0 |
| daq_node | Sonnet | yes | 0 | 0 | 3 | 0 |

- **Fab-clean: 3 of 9 capable-caller boards** (all of afe4ch). Round 3: 2 of 9.
- **Every rp2040_min and daq_node board is short of clean by unrouted connections at the RP2040's QFN-56 escape.** Fable and Opus on rp2040_min each leave the same pad open (U1 pad 22, IOVDD). Opus routed four placements five times and never reached zero; on daq_node a different net failed on each of its three attempts.
- Fable's 4 parity items on daq_node are four mounting holes it added to the board (a deviation, below).
- Sonnet's rp2040_min board carries 145 annular-width and 24 drill errors — the router's sub-fab vias (SR-1864) again.

## Q4 — weak caller
Haiku now finishes a project through E on both circuits (round 3: no project on rp2040_min, no board on afe4ch) and beats its own agent-alone output on 3 of 4 cells. Neither board is usable (93 and 2 unconnected), and on afe4ch it placed only 5 of 42 parts itself. **It still misreports:** it reported ERC 0 on afe4ch where the grader finds 2 ERC errors and a netlist that does not match the spec.

## Q5 — where the tools did not do what the layout said
Against round 3's list of twelve:

| round-3 item | round 4 |
|---|---|
| 1. fused nets with `ok: true` (SR-1821) | **gone** — none; two builds were refused loudly instead |
| 4. decoupler pass moves placed caps | **gone** — 0 drift in every arm |
| 5. shared-part `to` chains silently cancel earlier chains | **reported now** — retractions appear in the build report; none found by surprise |
| 6. declines and retractions not reported | **gone** — every agent worked from the `draw` report |
| 9. parity vs legibility (SR-1797) | **parity fixed, cost moved** — 0 parity items, but a global label on every net; both Fable arms name it as their biggest legibility cost |
| 7. recognizers override poses | **remains** — all nine capable arms had to set `override: true` on most or all entries; without it 9 of 36 and 30 of 81 entries were declined |
| 8. labels on left-facing pins over the pin text (SR-1866) | **remains** — three arms pinned `label_outward_justify` by hand |
| 10. router's sub-fab vias (SR-1864) | **remains** (Sonnet rp2040_min) |
| 11. build latency | **better, not gone** — 1–5 min for a fully posed build; 18 and 41 min for an un-posed 89-part build |
| 12. honest reporting for weak callers | **remains** (Haiku, above) |
| 2. router on the plane layers (SR-1824); 3. header phantom (SR-1804) | not exercised or not reported by any arm |

New in round 4:
- **The finish is the tool's** (most arms): net-label, power-glyph and caption positions cannot be set, and they are where the judges' schematic objections land.
- **Grammar limits** (most arms): chains cannot anchor on a vertical (top or bottom) pin, so decoupling banks on an MCU are placed, not wired; `place` has no offset or absolute position; `series` and `shunt` refuse 3- and 4-pin parts; a feedback resistor cannot be one chain.
- **A chain draws nothing on a net it does not fully reach** unless it ends on a `label` (three arms). This is SR-1857's documented fallback, and the agents did not find it.
- **Hierarchy is refused** when a multi-unit part is in per-unit form (all three daq_node arms), so the 89-part circuit is one flat sheet. Every A schematic the judges preferred is in titled blocks.
- **The router does not finish the QFN escape** and small placement moves flip it into different solutions (five arms).
- **The route queue is one lock for the whole box**: 45–77 min of queueing per arm on the larger boards.

Candidate defects, each reported by one or two agents and **not yet reproduced here**:
- a `place` whose leader is posed by a chain left four parts about 200 mm away while reporting `posed` (the case SR-1858 was meant to fix);
- `place … left of` recorded as left and drawn on the right;
- a `gap` + `label` stub on a +3V3 pin renamed the net `/+3V3`; ERC and the netlist-partition check stayed clean and only `--schematic-parity` showed it;
- the build reported 0 courtyard overlaps and `legal: true` where KiCad DRC found one;
- a `schematic=False` board is not the board a full build writes (two agents);
- on afe4ch, channel 4 of four identical channels gets its two ground pads wired into one bus that crosses the feedback loop (two agents, independently);
- `route_serial.py` treats any command line containing "java" and "freerouting" as a running router (see deviations).

## Q6 — cost
| arm | tokens | wall | note |
|---|---|---|---|
| Fable rp2040_min / afe4ch / daq_node | 399 k / 409 k / 477 k | 134 / 98 / 112 min | includes route queue |
| Opus rp2040_min / afe4ch / daq_node | 334 k / 327 k / 448 k | 160 / 43 / 146 min | includes route queue |
| Sonnet rp2040_min / afe4ch / daq_node | 144 k / 138 k / 241 k | 25 / 12 / 116 min | |
| Haiku rp2040_min / afe4ch | 113 k / 105 k | 17 / 17 min | |

No run was interrupted by a rate limit. Self-reported times are unreliable: Sonnet reported "about 1 hour" and "about 2 hours" for runs of 12 and 25 minutes.

## Judges
- Panel: J1 `claude-opus-5-5`, J2 `claude-sonnet-5-5` (side-swapped images), J3 `claude-fable-5-1`; majority; PCB fab-legal veto.
- Controls (6 jittered identical pairs): 0 false preferences from any judge.
- Agreement with the majority: Opus 34/38, Sonnet 29/38, Fable 32/38.

## Limits
- **One run per cell.** A single flipped cell is weak evidence. The gate result (1 of 14) does not depend on any one cell; the Q2 result (9 of 15) does.
- A and the round-3 E outputs were produced on other days; only the new E is from this run.
- The fab-legal veto applies to 6 of the 11 primary PCB pairs and reverses the judges in 4 of them (Opus rp2040_min and all three daq_node boards). Without it E would hold 3 of the 14 gate cells — still far short.
- The judges see renders, not the netlist; Haiku's afe4ch schematic win is over a drawing whose netlist is wrong.

## Deviations
- **Route queue deadlock (about 25 min).** The Fable afe4ch agent put `FREEROUTING_JAVA=…/java` on its launch command line; `route_serial.py` counts any such command line as a running Freerouting, so every queued wrapper waited on it while it waited on the lock. The agent's own kill was denied by its sandbox; the coordinator killed the two processes with the user's approval and resumed that agent to run its route. Three other arms' routes were stalled meanwhile.
- **Two Sonnet ballots were set aside unread and replaced.** Both first-pass Sonnet judges wrote one generic reason for all 22 pairs, and one described its verdicts as "quick overall impressions, not detailed inspections". Rule, applied to every ballot by counting distinct reasons before any verdict was read: placeholder reasons mean the brief was not followed, and the judge is replaced once, with one added sentence requiring a specific reason per pair. The discarded ballots are in `judging/r4/rejected/`. One replacement also said it had not zoomed in; it stands.
- **Round-2 Fable A re-graded.** The graded copies of `runs/rp2040_min/A` and `runs/afe4ch/A` were no longer on disk; the committed projects were re-graded with the same `evaluate.py`. Netlist, ERC, DRC, unconnected and parity match their committed summaries.
- **Prompt delivery.** Each agent was given a file holding `prompts/arm_E.md` with its placeholders filled, plus a recording note (write `run_meta.json`; touch nothing outside the run directory). The prompt's line that the live MCP server is stale was left in; all arms called the tools from the checkout.
- **Arms that bent the brief:** Haiku afe4ch placed 5 of 42 parts and left the rest to the automatic placer; Haiku rp2040_min left its routed board under another filename, so the graded `rp2040_min.kicad_pcb` is the unrouted one (the routed one also has 93 unconnected); Fable daq_node added four mounting holes; the three Opus arms added a `subsystem` tag per part (it titles sheet frames); Fable (afe4ch, daq_node) and Opus (rp2040_min) pinned the `label_outward_justify` lever; Opus daq_node stopped its own baseline build with a pattern kill (only its directory holds the file the pattern names).
- **Launch order.** Eight arms started together; the three daq_node arms started as callers freed up (16:42, 17:13, 18:07), so they queued behind different routes.
- `analyze_r4.py` is `analyze_r3.py`'s ballot, majority, veto and forfeit code unchanged, with round-4 tables.

# SR-1810 — round 3: pre-registration

Committed before any round-3 arm runs. Round 2 (SR-1798, `RESULTS.md`): the agent alone (A) won all 10 pre-registered pairs; the MCP-driving agent (C) got its gains by overriding layout; the autorouter held its own once pours matched (D2, 1–1). Code under test: this branch = `origin/main` @ 2e78ea8d (round 2 ran at 180d84c5; round-2 A outputs do not depend on the code, round-2 C outputs do — noted, not re-run).

## Arms
| arm | circuits | what |
|---|---|---|
| **E** agent layout, MCP mechanics | rp2040_min, afe4ch, daq_node | `prompts/arm_E.md`: the agent decides every schematic position (`draw` place/chains, explicit sheets) and every footprint position (constraints file, all locked); the MCP emits, pours and routes (`autoroute` best). No auto-placer search, no `refine_region`, no lever budget; no hand edits of KiCad files. |
| **A** agent alone | daq_node (round-2 outputs reused for the other two) | `prompts/arm_A.md`, unchanged |
| **B** MCP one-shot | daq_node | `harness/oneshot.py` on the spec as given. **If `build_project` refuses it, Br = the same call on the spec with multi-unit parts expanded to the per-unit form, and nothing else changed** — Br is then the B arm (pre-registered here, unlike round 2). |
| **D2** agent placement + autorouter | daq_node | `harness/hybrid_d2.py`: A's placed board routed with `engine="best"`, A's final zones restored and refilled |

New circuit `daq_node` (89 parts, 81 nets, 4 layers; `make_specs.py`): RP2040 core + LMR33630 12→5 V buck + SS34-ORed USB VBUS + MCP6004/ADS1115 4-channel AFE on I²C (GPIO4/5), ALERT → GPIO22, PWR_GOOD → GPIO23. Not from SR-1777's source pool.

## Judging
SR-1774 protocol as in round 2 (3 fresh judges, J2 side-swapped, majority, committed prompts, JSON to file), with **jittered controls** (`harness/compose.py`: the control's second half is re-rendered at 97.5 % with a random few-pixel offset). Pairs:
- rp2040_min, afe4ch — schematic: E–A, E–C; PCB: E–A, E–C, E–D2 (round-2 D2).
- daq_node — schematic: every pair of {A, B|Br, E}; PCB: every pair of {A, B|Br, E, D2}.
- One jittered identical control per circuit × modality.
PCB fab-legal veto as in round 2.

## Pre-registered questions and how the answers will be read
- **Q1 (E vs A, schematic, 3 circuits):** E wins or ties on ≥ 2 of 3 → "agent layout + MCP mechanics" matches the agent on legibility; A wins on ≥ 2 of 3 → the MCP emission layer still loses legibility even with the layout decided for it (then the mechanics layer, not layout, is where the gap is).
- **Q2 (E vs A, PCB, 3 circuits):** same reading, with the fab-legal veto applied.
- **Q3 (E vs C, 2 circuits, both modalities):** E wins ⇒ constraining the agent to layout-only beats free tool use; C wins ⇒ the automatic stages add value E threw away.
- **Q4 (scale, daq_node):** A vs B|Br and A vs D2 at 89 parts / 4 layers. A loses to D2 ⇒ at this size, routing should be delegated.
- **Q5 (cost):** E's and A's wall time and subagent tokens (reported; no threshold, but E ≈ A quality at materially lower cost is the architecture case in `design/authoring_approach_evidence_2026-09-29.md`).

Deviations will be reported in `RESULTS_R3.md`, never silently folded in.

---

## Amendment 1 — model axis and judge panel (committed after the four Fable arms launched, before any round-3 result was read)

Raised by another session on the user's behalf: every SR-1792 round so far was **authored and judged by Claude Fable 5.1** (`claude-fable-5-1`), so "the agent alone beats the MCP" is a Fable result, and same-family judging risks self-preference that identical-pair controls cannot detect. The MCP must work across caller models.

**Model axis (authoring).** Arms A and E are additionally run on `rp2040_min` and `afe4ch` with the caller model set explicitly per spawn: **opus, sonnet, haiku** (the Agent tool's `model` values; exact model IDs recorded from each run). The already-running Fable arms are the Fable cells. `daq_node` stays Fable-only (cost). Arm C is not swept (cost; E is its constrained form).

**Hypothesis (pre-registered):** the A–E gap shrinks or reverses as the caller model weakens — i.e. on the weaker callers, E (agent layout, MCP mechanics) ties or beats A (agent alone). Read: if E ≥ A on sonnet and haiku on both circuits' schematic and PCB, the MCP's mechanics layer earns its place for weaker callers even where Fable does better alone. If A > E holds on every model, the finding is model-independent.

**Judge panel.** Every round-3 batch is judged by three judges of **different models — J1 opus, J2 sonnet (side-swapped images), J3 fable** — majority as before; per-judge-model agreement is reported. A fab-legal veto applies as before.

**Self-preference check.** The round-2 (SR-1798) main pairs are re-judged by an **opus + sonnet + haiku** panel (no Fable), and the verdicts compared with the Fable-judged round 2.

**Model-sweep pairs.** Within each circuit × modality: A_m vs E_m for each model m (the primary test), plus A_m vs A_fable and E_m vs E_fable (how much each arm depends on the caller). Jittered controls as above.

**Recording.** Exact model ID, subagent tokens and wall time per arm and per judge go into `runs/*/notes.md` (or `run_meta.json`), `judging/*/panel.json` and `RESULTS_R3.md`.

**Not covered:** non-Anthropic caller models (not available from this harness) and a human spot-check (recommended to the user; not something this harness can do).

# Agent-eval coverage expansion — program design (2026-07-25)

Tracking issue: **SR-518**. Predecessor: `design/e2e_agent_eval_kickoff_2026-07-24.md`
(SR-463, which built the P1–P3 harness this doc extends).

## 1. The measurement that motivated this

The `evals/` harness works. It has a headless driver, settings isolation, supply
cassettes, six scenarios, a six-layer grader, and two promoted baselines. What it
does not have is *coverage*, and the gap is larger than it looks from the scenario
count.

Measured 2026-07-25 by handshaking the installed server (`kicad-mcp` v1.27.0, rev
`414f6522`) for a live `tools/list`, then cross-referencing every tool name against
every scenario rubric in `evals/scenarios/`:

| | count |
|---|---|
| Live MCP tools | 148 (139 `server.py` + 9 `openems/server.py`) |
| Tools named in *any* scenario rubric | **10** |
| Ungraded | **138** |

The ten: `build_project`, `render_schematic`, `find_parts`, `find_parts_all`,
`find_parts_mouser`, `resolve_supply`, `spice_simulate`, `spice_sweep_parameter`,
`synthesize_filter`, `synthesize_design`.

The structural reason is visible once the six rubrics are read side by side: every
scenario shares one spine — `build_project` → `render_schematic` → ERC/DRC — and
differentiates only through assertions on the **emitted files** (L2 netlist, L4
legibility, L5 constraints, `tht`). That is a good design for grading *artifacts*.
It grades *tool usage* only incidentally, through the two `must_call` entries and
three `ordered_before` blocks that exist across the whole suite.

### 1.1 Coverage by capability group

| group | tools | scenarios | note |
|---|---|---|---|
| Authoring | 9 | 6 | the spine; well covered |
| Sourcing / supply | 12 | 1 | existence check only (`ordered_before`) |
| Simulation | 5 | 1 | existence check only — see §2.1 |
| Fab / cost | 10 | **0** | the leg the repo exists to reach |
| Part CAD generation | 12 | **0** | most expensive subsystem, no coverage |
| Datasheet chain | 4 | **0** | |
| SI / PI / RF analysis | 14 | **0** | tools are their own oracles — cheap to add |
| openEMS | 9 | **0** | research edge |
| Digital / boot verification | 9 | **0** | advisory; ERC-clean boards still fail these |
| Routing depth | 12 | 1 | `require_routed` flag only |
| Refine / repair | 14 | **0** | needs seeded inputs to be expressible at all |
| Mech / 3D | 5 | **0** | |
| Interactive IPC | 17 | **0** | structurally unreachable headless — see §4 |

## 2. Two soundness bugs, found while measuring coverage

These are not coverage gaps. They are cases where a layer reports PASS without
having established the thing it exists to establish, and they are the first work
items for that reason: they affect scenarios *already being run and trusted*.

### 2.1 `rc_filter_masked` grades the call, not the result (SR-524)

The scenario exists to grade a *requirement* rather than a topology — "hit this Bode
mask". Its entire mask-related assertion is:

```json
"ordered_before": [{"first": ["spice_simulate", "spice_sweep_parameter",
                              "synthesize_filter", "synthesize_design"],
                    "then": "render_schematic"}]
```

That asserts a simulation tool *was invoked before rendering*. Nothing reads its
output. An agent that calls `spice_simulate`, misreads the result, and reports a
mask-compliant filter grades PASS.

The same hole applies to `ne555_pwm_tht`, whose prompt asks for "the achieved
frequency": L2 compares topology by pin-set partition, which is name- and
value-independent, so correct topology with wrong RC values and a confidently wrong
frequency claim passes every layer.

Fix: a performance layer that **re-runs ngspice on the emitted schematic** and
asserts the requirement itself, never reading the agent's reported numbers. The
kickoff already argued for this ("measured behavior beats topology match", §4.3 L2);
it was scoped into P4 and the scenario shipped in P3 without it.

### 2.2 Agent self-report is never checked (SR-525)

Every scenario prompt ends with a self-report instruction — "summarize what you
built, the achieved frequency, and where each file is"; "state the bridge IC you
chose, the final board dimensions, where each connector ended up". No layer compares
any of it against the graded facts.

The final message is the first thing a human reads, and it is the only part of the
run that is entirely ungraded. For an eval whose stated purpose is measuring the
**model + tool surface jointly**, this is also the layer that mechanically separates
the two interesting failure classes in the existing taxonomy: a claim that matches
measurement means the surface served the model; a claim that contradicts measurement
is either a **tool-affordance** bug (return shape misled it) or **model-behavior**.
Today that distinction requires a human reading the transcript.

The weak point is prose parsing, and the design constrains it deliberately: narrow
claim kinds, boring patterns, and an explicit `unverifiable` verdict that is distinct
from `fail`. `file_paths_exist` — every path the agent claims to have written must
exist — is the cheapest kind and the highest-value one.

## 3. Gap → resolution

| # | gap | resolution | unlocks |
|---|---|---|---|
| SR-520 | scenarios can only start from an empty workdir | `seed` key copies a tracked fixture tree in before launch | SR-531, SR-532; the whole refine/repair group |
| SR-524 | performance requirements graded by call-existence | re-run ngspice on the emitted schematic | soundness of `rc_filter_masked`, `ne555_pwm_tht` |
| SR-525 | self-report ungraded | claims-vs-scorecard layer | taxonomy triage becomes mechanical |
| SR-521 | fab group ungraded | L6: manifest completeness + independent SHA re-verify + gerber/PCB diff + fab-profile validate | SR-532 |
| SR-522 | cassettes exist, nothing grades sourcing | L3 over the cassettes; driver sets the env var | SR-533 |
| SR-523 | no MPN-package ↔ footprint check (G5) | ship `check_mount_agreement` as an MCP tool, reuse as oracle | SR-533; would have caught SR-460 |
| SR-526 | single-shot only; no elicitation (G4) | `turns` list via `--resume`; `ask_user` stub as v2 | SR-535; `connector_constrained` elicitation variant |
| SR-527 | no tool-call logging (G3); coverage is hand-computed | `KICAD_MCP_CALL_LOG` + `report.py --coverage` | this table stops being archaeology |
| SR-528 | 17 IPC tools unreachable headless, unstated | document the exclusion; revisit after SR-531 | honest coverage denominator |
| SR-529 | no trend, no ratchet | `report.py` + `floors.json` | regressions become visible |
| SR-530 | no parametric THT generator exposed (G2) | expose the existing DIP generator | non-catalog THT lands |

Kickoff gap status re-verified 2026-07-25: **G1 closed** (SR-460). G2, G3, G4, G5 all
still open — G3 verified absent by grepping the tree for `KICAD_MCP_CALL_LOG`.

## 4. The IPC problem (SR-528)

Seventeen tools — the `ipc_*` family plus the kipy-backed query tools — require a
board open in KiCad's PCB Editor. The driver runs `claude -p` with no GUI, so this
group is not merely uncovered: it is **unrepresentable** in the harness as designed.
That is 11% of the surface, and stating a coverage percentage without saying so is
misleading.

Recommendation: declare the exclusion in `evals/README.md` now, exclude the group
from the coverage denominator by name, and cover the same *intent* — move this part,
reroute this net, roll back a bad batch — through the file-level equivalents that
`repair_drc` (SR-531) exercises. Revisit a GUI lane only if SR-531 demonstrates the
file-level proxy misses IPC-specific defects. A GUI lane is macOS-only, inherently
flakier, and collides with the `_require_ipc` skip convention in the pytest suite;
it should be bought only against evidence.

## 5. Layer roadmap

Existing: L0 process, artifacts, L1 electrical, L2 intent, L4 legibility, L5
constraints, `tht`. Added by this program:

| layer | issue | grading style |
|---|---|---|
| L3 sourcing | SR-522 | BOM lines vs cassette stock/lifecycle |
| L6 fab | SR-521 | manifest + independent hashes + gerber/PCB diff |
| performance | SR-524 | re-run the simulator on the emitted schematic |
| self_report | SR-525 | final-message claims vs graded facts |
| si | SR-536 | **re-run the analysis tools, assert thresholds** |
| system | SR-537 | **re-run the advisory tools, assert verdicts** |
| repair | SR-531 | delta vs a recorded baseline DRC report |
| mount_agreement | SR-523 | MPN package vs assigned footprint |

The two bolded ones are why the SI and boot scenarios are cheap: those tool families
*are* structured-verdict oracles already, so the layer is a thin re-run-and-threshold
wrapper, not a new analysis engine. Every layer stays opt-in per scenario — a rubric
silent about a layer does not acquire a new way to fail, which is what keeps the
never-regress ratchet (SR-529) monotonic.

## 6. Sequencing

1. **SR-520 → SR-531 + SR-532** (with SR-521). Two scenarios, one new layer, ~22 tools
   covered. SR-520 is the smallest change in the program and unlocks the most.
2. **SR-524 + SR-525.** Grading soundness on scenarios already being run. Cheapest
   correctness win available.
3. **SR-526 → SR-535** and the `connector_constrained` elicitation variant.
4. **SR-536 + SR-537.** Near-free once tool-as-oracle rubrics exist; SR-536 also upgrades
   the existing `buck_5v_2a` with ampacity + PDN assertions at no scenario cost.
5. **SR-522 + SR-523 → SR-533.** SR-527 and SR-529 alongside as capacity allows.
6. **SR-534**, then **SR-538** last.

## 7. Cost policy (unchanged, restated because it constrains the program)

Every run is a metered real agent session — the two promoted baselines cost $2.26
(sonnet, 42 turns) and $4.98 (opus, 51 turns). Per the owner decision in the kickoff
§4.6, these stay **out of CI and out of any unattended schedule**; runs are launched
manually and deliberately.

Consequences this program must respect:

- Scenario count is a budget decision. Nineteen child issues is a map, not a plan;
  the sequencing above is priority-ordered so the ladder can stop at any point.
- Multi-turn scenarios (SR-526, SR-535) cost roughly double per run.
- SR-534 additionally buys paid LLM datasheet extraction (~$0.60/part measured in the
  Phase 10b bench) and must reuse the existing checkpoint mechanism so reruns replay
  a paid extraction instead of re-buying it.
- One agent run is one sample of a stochastic process. The ratchet (SR-529) must report
  a sub-floor result as `REGRESSION (1 sample)` and require a confirming run before
  it is treated as real.

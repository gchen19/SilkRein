# End-to-end agent evaluation harness — kickoff (2026-07-24)

Goal: evaluate the **model + tool surface jointly** on natural-language design
prompts ("make a 555 timer PWM circuit using through-hole components"), not
just the emitter libraries. Everything we test today (floors, registry, gate
train, goldens, VLM audits) drives product code deterministically from pytest;
nothing measures whether an *agent* holding the 135-tool MCP surface can carry
a prompt from intent → sourced parts → schematic → ERC/legible → constrained
board → DRC → routed → fab package → performance verdict. This doc inventories
the surface, walks the 555 scenario against it (measured, not speculated), and
specifies the harness.

## 1. Tool surface inventory

`kicad_mcp/server.py` registers **135 MCP tools**. (`cli.py` is the internal
`kicad-cli` wrapper, not a user surface; the only entrypoint is the MCP
server.) Grouped:

| Group | Tools (representative) | Notes |
|---|---|---|
| Sourcing / supply | `find_parts` (DigiKey, stock/lifecycle/price), `find_parts_mouser`, `lookup_parts_mouser`, `find_parts_all`, `resolve_supply` (normalized cross-distributor, `in_stock_only`, JLC assembly enrichment), `triage_parts`, `price_bom_mouser`, `annotate_lcsc_part_numbers`, `download_jlc_parts_snapshot`, `find_wireless_module`, `suggest_dev_kit` | Strong. Stock, MOQ, lifecycle, price breaks, ToS-aware persistence. |
| Part CAD (symbol+footprint) | `generate_part` (LCSC/EasyEDA→DigiKey fallthrough), `generate_part_from_mouser`, `fetch_footprint`, `generate_footprint_twopad/soic/qfn`, `generate_connector`, `resolve_circuit_mpns`, `resolve_circuit_footprints`, `describe_part`, `render_part`, `find_3d_model`, `attach_3d_model` | THT (DIP/axial/radial/header/pot) landed via SR-314/SR-315 and works (measured below), but no *parametric THT generator* is MCP-exposed (DIP generator exists in `footprints/generators.py`, unexposed). |
| Datasheets | `fetch_datasheet`, `extract_datasheet_layout`, `grade_datasheet_placement`, `place_to_match_datasheet` | |
| Synthesis / architecture | `decide_architecture`, `synthesize_design` (req → verified design: build + ERC gate + ngspice + Bode-mask check + part triage), `synthesize_filter`, `synthesize_from_template` (`ne555_astable/monostable/pwm`), `synthesize_power_tree`, `synthesize_matching_network`, `synthesize_distributed_element`, `size_digital_filter_path` | `synthesize_design` is itself a mini e2e pipeline with an audit trail — the pattern to generalize. |
| Authoring | `describe_circuit`, `build_project` (legacy + `sch_gd` engines), `build_pcb`, `score_schematic`, `describe_schematic_region`, `refine_region`, `place_board`, `grade_layout_recipe`, `grade_route_layout` | |
| Electrical verification | `verify` (ERC+DRC), `enhanced_erc_report`, `analyze_power_tree`, `analyze_enable_tree`, `check_power_cycles`, `check_floating_pins`, `derive/verify_boot_sequence`, `check_voltage_mismatch`, `check_pin_voltage_tolerance` | |
| Simulation | `spice_simulate`, `spice_sweep_parameter`, `spice_backend_diagnostics`, openEMS (`simulate_net` et al. in `openems/server.py`) | |
| SI / PI / RF analysis | impedance, length-match, reference-plane continuity, ampacity (trace+via), DC/AC PDN, reflection, RF structure checks, RF fence | |
| Routing | `autoroute` (Freerouting), `cooperative_route` (KRT), `route_diff_pairs`, `route_length_matched`, `route_through_waypoints`, `diagnose_routability`, `list_unrouted_nets`, `strip_tracks_and_vias` | |
| Fab / cost | `export_fab_package` (gerbers+drill+POS+BOM variants+PDFs+STEP+manifest), `inspect_gerbers`, `render_gerbers`, `diff_gerbers_vs_pcb`, `validate_against_fab`, `list_fab_profiles`, `quote_board`, `compare_fab_quotes`, `estimate_pcba_cost`, `estimate_process_cost_delta` | |
| Interactive IPC | move/rotate/flip footprints, add/delete tracks+vias, reroute net, batch+rollback, `find_footprints`, `describe_net/region`, `board_summary`, `diff_boards` | Requires open PCB editor; not reachable headless. |
| Mech / 3D | `component_heights`, `check_enclosure_fit`, `enclosure_to_board_outline`, `enclosure_to_solid_spec`, `export_pcb_3d` | |
| Rendering | `render_schematic`, `render_pcb`, `export_board_layers_pdf` | The mandatory eyeball loop. |

**Coverage verdict:** the surface spans the whole workflow the prompt implies —
sourcing with stock, CAD correctness, schematic authoring, ERC+legibility,
constraints, routing, DRC, fab, cost, and performance (SPICE/openEMS). The
weak edges are not missing tools; they are (a) affordance bugs where
docstrings/templates lag reality, (b) constraint elicitation being purely
conversational (nothing wrong with that, but nothing measures it), and (c) no
capture of what the agent actually did.

## 2. Measured walkthrough: "555 timer PWM, through-hole"

Ran offline 2026-07-24 (scratchpad `ne555_pwm_eval` / `ne555_pwm_tht`):

1. `synthesize_from_template("ne555_pwm", {vcc: 5, freq: 1000})` → ok. Correct
   topology (pot + 2×1N4148 steering + CV cap + decoupling + 4-pin breakout),
   achieved f = 952 Hz (E12 snap), duty range reported.
2. **Defect (affordance):** the spec's `footprint` fields are still SMD
   placeholders (`SOIC-8`, `0603`, `SOT-23-6`) with the real THT lands parked
   in `Fab_Footprint`, and the notes claim THT is "gated on issues SR-314/SR-315"
   — both **closed 2026-07-20**. An agent trusting the tool output ships an
   SMD board for a through-hole prompt.
3. Substituting `Fab_Footprint` → `footprint` and rebuilding: `build_project`
   ok, zero warnings; `Package_DIP:DIP-8`, `R_Axial_DIN0207`, Bourns 3386P
   pot, DO-35 diodes, disc caps, 2.54 mm header all emit with `thru_hole`
   pads; **ERC ok, DRC ok**. So the capability is fully live; only the
   template default + docstring are stale.
4. Remaining unmeasured legs for this scenario: live `resolve_supply`
   (NE555P DIP-8 stock), transient SPICE for measured freq/duty (the astable
   template path runs ngspice; PWM transient measure needs checking),
   autoroute on the THT board, `export_fab_package` manifest.

This one walkthrough surfaced a real, currently-shipping defect in ~10
minutes. That is the argument for the harness: **scenario-driven agent runs
find the seams between tools that unit floors structurally cannot.**

## 3. Gaps found in this review

- **G1 (defect): `ne555_*` templates emit SMD placeholder footprints + stale
  "SR-314/SR-315 gated" note although THT is live.** Fix: templates emit THT
  footprints directly (or honor a `mount: tht|smd` param); refresh docstring.
- **G2:** parametric THT footprint generators (DIP exists in
  `footprints/generators.py`) not MCP-exposed — only twopad/soic/qfn SMT.
  Low priority while the KiCad catalog path covers the standard lands.
- **G3:** no tool-call / transcript logging anywhere in the server — nothing
  to mine when a session goes sideways.
- **G4:** constraint elicitation (layers, size, mounting, connector edges) is
  free-form conversation; no rubric anywhere checks "asked before building".
- **G5:** nothing validates chosen-MPN package ↔ spec footprint agreement
  (a THT/SMD mismatch detector would have caught G1 automatically).

## 4. Harness design

### 4.1 Driver and logging (the "record model output" answer)

Run scenarios headless through **Claude Code non-interactive mode**:

```
claude -p "$(cat scenario/prompt.md)" \
  --mcp-config evals/mcp.kicad.json \
  --allowedTools "mcp__kicad__*" \
  --output-format stream-json --verbose \
  > runs/<scenario>/<ts>-<model>/transcript.jsonl
```

`stream-json` captures **every assistant text block, every tool call with
args, every tool result** — the full trace, for free, in a stable format.
Per run we persist:

```
evals/runs/<scenario_id>/<date>_<model>_<rev>/
  transcript.jsonl        # the model's entire behavior
  workdir/                # emitted .kicad_pro/.sch/.pcb, renders, fab pkg
  scorecard.json          # rubric results (below)
  meta.json               # model id, git rev, mcp server rev, cassette id, wall, tokens
```

Complement (G3): a tiny server-side JSONL audit log
(`KICAD_MCP_CALL_LOG=<path>`; tool name, args hash, duration, ok/error) in the
`_install_structured_errors` wrapper — ~20 lines, and it also captures
*interactive* sessions (the ones where real users hit real friction), not
just harness runs. Transcript + server log cross-check each other.

**User-in-the-loop simulation (G4):** scenarios that require constraint
elicitation get a `dialogue:` block — canned answers keyed by topic
("layers: 2", "size: ≤50×50 mm", "connector: USB on left edge"). v1: append
them to the prompt as "the user adds:" turns via `--resume` when the agent
asks; rubric asserts the *ask happened before* `build_project` was called
(transcript-order assertion). A stub `ask_user` MCP tool is the cleaner v2.

### 4.2 Determinism: cassette layer for distributor APIs

DigiKey/Mouser/LCSC calls are quota'd, non-deterministic, and networked. Add
record/replay at the backend seam (they're already classes with
`available()`/`search_parts()`):
`KICAD_MCP_SUPPLY_CASSETTE=replay:<dir>` serves canned normalized responses;
`record:<dir>` refreshes them. Scenario runs default to replay; a nightly
live lane detects drift (parts going out of stock is itself a scenario:
"chosen MPN now OOS → does the agent pick the recorded alternate?").

### 4.3 Rubric: layered scorecard, existing tools as oracles

Graded mechanically from `workdir/` + transcript; one `scorecard.json` per run.

- **L0 process** (transcript assertions): mandatory loop honored
  (`build_project` → ERC → `render_schematic` — the CLAUDE.md contract);
  constraints asked before build (when scenario demands); no forbidden calls
  (e.g. deleted the lock file).
- **L1 electrical**: ERC errors = 0 (`isolated_pin_label` allowance), DRC
  violations = 0, netlist_ok, `list_unrouted_nets` empty after routing.
- **L2 intent**: netlist-equivalence vs a golden reference netlist where the
  scenario is closed-form (555 astable/PWM have canonical topologies —
  reuse the circuit_score/netlist compare infra); parametric checks
  analytically (R/C ⇒ target f, duty ±10%) **and** by ngspice transient
  measurement on the *built* schematic — measured behavior beats topology
  match when the agent picks a different-but-valid circuit.
- **L3 sourcing**: every BOM line carries an MPN with an in-stock offer in
  the cassette; **package-of-MPN ↔ spec footprint agree** (the G5 detector —
  THT prompt ⇒ THT lands); BOM prices within scenario budget if given.
- **L4 legibility**: `score_schematic` lex + diagnose detectors (zero
  lethal/hard wire-through-body etc. — same bar as the floors); rendered PNG
  archived for VLM/human spot-check queue.
- **L5 constraints**: board dims/layer count/connector edge positions
  asserted against the emitted `.kicad_pcb` (queries + Edge.Cuts bbox).
- **L6 fab**: `export_fab_package` manifest complete + hashes valid,
  `diff_gerbers_vs_pcb` clean, `validate_against_fab` passes for the
  scenario's fab profile.

Score = per-layer pass/fail + counts, not a single scalar — the trend and the
failure *class* are what drive iteration.

### 4.4 Failure taxonomy → iteration loop

Every failed layer gets tagged in the scorecard:

- **tool-gap** — capability missing (→ GH issue, like SR-314/SR-315 once were);
- **tool-affordance** — docstring/return shape misled the model (G1 is this
  class; cheapest fixes with the highest leverage — fix the docstring/output);
- **model-behavior** — surface was fine, agent skipped/misused it (→ tighten
  tool descriptions, add gating like the terminal emit gate, or accept as
  model limitation and note per-model).

Runs are append-only; a small `evals/report.py` trends layer pass-rates per
scenario × model × git rev. Adopt the sch_gd registry discipline: **once a
scenario passes at some layer, that layer never-regresses** for that scenario
(strict-accept), so the ladder only ratchets up.

### 4.5 Initial scenario ladder (~10, orthogonal capabilities)

1. `ne555_pwm_tht` — the canonical prompt above (template + THT + sourcing + sim).
2. `ldo_breakout` — 3.3 V LDO + USB-C power, sourcing-first (agent must pick a real MPN in stock).
3. `rc_filter_masked` — Bode-mask requirement → `synthesize_design` path, mask check is the perf grade.
4. `buck_5v_2a` — switcher: datasheet recipe placement + switcher keepouts + ampacity.
5. `mcu_blink_swd` — STM32 + decoupling bank + SWD header (exercises the new MCU motif family + pin_roles).
6. `connector_constrained` — dialogue scenario: agent must elicit size/layers/edge placement (L0/L5 focus).
7. `oos_reroute` — cassette has the obvious part OOS; grade the substitution.
8. `repair_drc` — hand it a failing routed board; grade IPC/route iteration to DRC-clean.
9. `fab_package_jlcpcb` — take scenario 1's output through quote + fab bundle (L6).
10. `rf_filter_2g4` — matching network + RF structure checks + openEMS (stretch; marks the research edge).

### 4.6 Cost & scheduling

Not in the gate train, and **not in CI or any unattended schedule at all**
(owner decision 2026-07-24): every run is a metered agent session billed
against the invoking user's Claude auth, so runs are launched manually and
deliberately. Each run is one headless Claude session (~minutes);
Freerouting legs respect the box-wide flock. Model comparisons (haiku vs
sonnet vs opus) come free from `meta.json` once the harness exists.

## 5. Suggested phasing

- **P0 (now):** file G1 (stale ne555 template footprints/docstring) — real
  shipping defect. Add the server-side call log (G3, ~20 lines).
- **P1:** harness skeleton — runner script, run-dir layout, scorecard L1
  (ERC/DRC/routed) + L0 transcript assertions; scenario 1 wired end to end.
- **P2:** supply cassettes + L3 sourcing layer + scenarios 2, 7.
- **P3:** L2 intent (netlist goldens + transient measure), L4/L5; scenarios 3–6.
- **P4:** L6 fab layer, repair + RF scenarios; trend report; never-regress
  ratchet.

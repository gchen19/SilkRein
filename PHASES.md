# kicad_mcp Phase Plan

Roadmap from the initial scaffold to an agent that can design, verify, and
manufacture a real PCB end-to-end. Each phase produces something usable on its
own; no phase depends on a later one.

**The invariant through every phase:** every mutation returns a structured delta
against the agent's verification signal — ERC for schematic changes, DRC for PCB
changes. Verbosity stays high (counts + full lists) until a subsystem has earned
the right to be summarized.

This file is the **status + rationale** index. Blow-by-blow implementation notes
live in git history, `design/<phase>*.md`, and `LIMITATIONS.md`; per-phase
examples live under `kicad_mcp/examples/`.

## Status at a glance

| Phase | Title | Status |
|---|---|---|
| 0 | Baseline scaffold (kicad-cli + IPC + MCP) | ✅ DONE |
| 1 | PCB mutation primitives (tracks/vias/poses + DRC delta) | ✅ DONE |
| 2 | Batch commit transactions | ✅ DONE |
| 3 | Agent-friendly query API | ✅ DONE |
| 4 | Schematic authoring (direct S-expr emission) | ✅ 4a/4b/4g DONE; 4c IPC blocked externally |
| 5 | Manufacturing + 3D export (fab package) | ✅ DONE |
| 6 | Autorouter bridge (Freerouting) | ✅ DONE |
| 7 | Simulation + SI/PDN bridge (SPICE, PDN, impedance, openEMS) | ✅ 7a/7b DONE; 7c openEMS live, capability-ahead-of-demand |
| 8 | End-to-end agent demo | ✅ DONE |
| 10 | Component intelligence (footprints, datasheet→part, fab-source backends) | ✅ DONE |
| 11 | Circuit template extraction (datasheet → schematic) | ✅ DONE (live-API run pending) |
| 12 | Signal + rule intelligence (net classification → layout rules) | ✅ DONE |
| 13 | Enhanced ERC (power/enable/sequencing) | ✅ 13a/13c DONE; 13b done |
| 14 | Board bring-up (board config + floorplan + routing channels) | ✅ DONE (merged PR SR-25/SR-27) |
| 15 | Place for routability (validated proxy + global placer) | ✅ DONE (merged PR SR-28) |
| 16 | Constraint-aware + electrically-aware placement | 🔨 IN PROGRESS (A/B′/C DONE; B decap-placement NO-GO) |
| 18 | Datasheet-style placement / connected-geometry fidelity | ✅ P4 + local pours DONE; P1 NO-GO (reverted) |
| 19 | KRT-assisted layout closure (diagnostics-scored placement vs the floor-1 slot economy) | 📋 kickoff |
| 20 | Fab quoting + advanced-process cost estimation | ✅ DONE (epic SR-266; JLCPCB live backend deferred) |
| 21 | Pluggable vendor part-search + wireless/silicon part-selection | ✅ SHIPPED (epic SR-335) |

(Phase 9 was folded; the schematic-authoring work absorbed it. A long-standing
"placement constraints" transverse slice shipped at the IPC level — see the
Transverse section.)

---

## Phase 0 — Baseline scaffold · DONE
Three foundational surfaces against `solar_charger/`: kicad-cli wrapper with
structured results (ERC/DRC/gerbers/STEP/BOM/netlist/PDFs); hierarchical
schematic → JSON via netlist XML; IPC connect/list/move with before/after DRC
delta; MCP server exposing all of it.

## Phase 1 — PCB mutation primitives · DONE
IPC mutations behind a shared `_run_with_drc` harness (snapshot → kipy commit →
re-snapshot → `{drc_before, drc_after, drc_delta}`): footprint pose
(rotate/flip/set-layer), tracks (`add_track`/`delete_track`), vias
(`add_via`/`delete_via`), `reroute_net` (placeholder strategies for DRC-delta
observation, not a real router). **Constraints** (LIMITATIONS.md): `add_via`
seeds its padstack from an existing via when there is one (with none, the
default kipy padstack is used, not yet exercised live — #247); `reroute_net("straight_line")` is
obstacle-unaware by design.

## Phase 2 — Batch commit transactions · DONE
Process-global batch state in `ipc.py`: one kipy commit absorbs many mutations
(`begin_batch`/`end_batch`/`rollback_batch`/`batch_status`; `batched=True` on
every mutation). 5 batched moves run ~5× faster than unbatched (bounded by the
one-DRC-each-way floor). kipy binds commits to the client connection — the
batch reuses its board across mutations.

## Phase 3 — Agent-friendly query API · DONE
Read-only JSON helpers in `queries.py`: `find_footprints` (AND-combined
filters), `describe_net`, `describe_region`, `board_summary` (outline/layers/
stackup/counts/DRC), `diff_boards` (offline S-expr diff of two `.kicad_pcb`).
kipy quirks documented in LIMITATIONS.md (`Box2.merge` mutates+returns None; Pad
has no parent pointer; Zone uses `.layers`).

## Phase 4 — Schematic authoring · DONE (4a/4b/4g); 4c blocked externally
The weakest KiCad API surface. **Pivot:** scriptable netlist import doesn't
exist in KiCad 10, so we emit the S-expression directly and validate via
`kicad-cli {sch,pcb} drc/erc` (the atopile/faebryk path).
- **4a — direct `.kicad_pcb` emission · DONE.** `pcb_writer.py`:
  `PartSpec`/`NetSpec`/`CircuitSpec`, `parse_spec`, `build_pcb` (deterministic
  UUIDv5, inline footprint geometry, bbox `Edge.Cuts` by default). Footprint
  catalog: passives + SOIC/TSSOP/QFN families. `.kicad_pro` ships
  `rule_severities` to suppress cosmetic warnings.
- **4b — schematic S-expr generation · DONE** (`-1` foundation, `-2` legible
  with power symbols + drawn wires + force-directed placement, `-3` hierarchical
  scaffold, `-4` edit-preserving via a `.kicad_mcp.lock.json` sidecar, `-8`
  extractor multi-sheet + round-trip). Per-sheet layout polish (`-5/-6/-7`)
  deferred → `design/phase_4b_render_quality.md`.
- **4g — keepout-aware power-symbol placement · DONE** (2/3 audit fixtures;
  emit-time PWR_FLAG candidate search + rail stagger).
- **4c — IPC schematic mutation · BLOCKED externally** (KiCad 10 has no schematic
  IPC surface).
- **4h — circuit edits on an existing schematic · DONE (SR-2583 add / remove /
  connect; SR-2603 `rename_net` across the hierarchy; power nets by glyph swap behind `power=True`, SR-2659).** `add_part`, `remove_part`,
  `connect_pins` change the netlist of a sheet the tools did not write, by
  splicing text in place (`schematic_circuit_edit.py` + `schematic_splice.py`)
  rather than through the 4b-8 extract → rebuild round trip — the decision and
  its solar_charger numbers are in LIMITATIONS.md ("Circuit edits on an
  existing schematic"). Each returns an ERC delta and a kicad-cli netlist
  delta and is written only when the netlist is the one the edit meant.
- The schematic legibility/placement work (sch_gd) continued well past 4b — see
  the `design/sch_gd_*.md` series and the memory index.

## Phase 5 — Manufacturing + 3D export · DONE
`manufacturing.py::export_fab_package` → one bundle: gerbers + drill (+report/
map) + pick-and-place + BOM (raw + JLCPCB/LCSC variants) + PCB/schematic PDFs +
STEP (format-configurable) + `manifest.json` (per-file SHA-256) + README +
optional zip. Reruns byte-identical after stripping KiCad's embedded timestamps.
Opt-in since SR-2588: `interchange=["ipcd356", "ipc2581", "odb"]` adds the
IPC-D-356 test netlist / IPC-2581 XML / ODB++ job, each hashed and structurally
checked (`fab_interchange.py`); the same three are `export` kinds.
Opt-in since SR-2589: `drawings=["assembly", "fab"]` adds an assembly drawing per
populated side and a fabrication drawing as PDF (`fab_drawings.py`), also as
`export` kinds `assembly_drawing` / `fab_drawing`.

## Phase 6 — Autorouter bridge (Freerouting) · DONE
`AutorouterBackend` protocol + `FreeroutingJarBackend` (reused KiCad's plugin
jar on Java 21 at the time; today the pinned 2.6.0 jar, #510, needs Java 25). DSN export → route → SES import → DRC delta via
`autoroute(...)`. Runs **headless + dialog-free** (load-bearing `freerouting.json`
+ `-host kicad-mcp` + `-mt 1`). Honest bar: monotonic progress on dense boards
(Freerouting hits local minima; accept partial). `list_unrouted_nets`,
`strip_tracks_and_vias` helpers. ⚠ DSN export uses the deprecated SWIG `pcbnew`
worker — blast radius is one file (LIMITATIONS.md).

## Phase 7 — Simulation + SI/PDN bridge · DONE (7a/7b); 7c live
"Is this going to work electrically?" Connects netlist/board state to sim tools.
- **7a — SPICE via ngspice · DONE.** `simulation.py`: op/ac/tran/dc + param
  sweeps + injected sources; active-device model plumbing (`models=[...]` +
  `PartSpec.spice`). RC filter recovers textbook cutoff <5%.
  Tolerance analysis (SR-2587, `spice_tolerance.py`): `spice_monte_carlo` +
  `spice_worst_case` over R/L/C tolerances from `parts[].ratings.tolerance_pct`
  (stated defaults otherwise, named in the result); corner method and its
  blind spot in `LIMITATIONS.md`.
  Values (SR-2615, `component_values.py`): the schematic convention is the one
  reading — `M` mega, `m` milli — and every netlist is respelled to
  unambiguous SPICE (`1M` → `1Meg`) on load; results report it in `values`.
- **7b — analytical SI/PDN · DONE** (the workhorse oracles for low-speed boards):
  - **DC PDN / IR-drop** (`analysis/pdn.py` — a façade since SR-1666; the code is in `analysis/pdn_*.py`): networkx conductor graph; plane
    meshing + effective-resistance solve; simultaneous multi-sink nodal solve
    (`coupled=True`); per-via barrel resistance + temp-dependent ρ; IPC-2221
    trace + via ampacity.
  - **Controlled impedance + length matching** (`analysis/impedance.py`):
    microstrip/stripline Z0 from the board `(stackup)` (Hammerstad-Jensen +
    a 2-D boundary-element offset stripline since SR-3037; IPC-2141A before), diff-pair
    auto-detect, `solve_width_for_z0`, length/skew match. Outer layers are read
    and solved under the solder mask where the stackup declares one (SR-3120:
    thickness + `epsilon_r`; the fab catalog carries JLCPCB's and OSH Park's),
    and an inner trace is embedded in its prepreg side. The delay and every
    skew of a masked outer-layer line are on the masked effective permittivity
    of that solve (SR-3147); a two-dielectric cavity is weighted by field energy
    (SR-3149); the dense solves run on one BLAS thread (SR-3148).
  - **AC PDN target-impedance** (`analysis/ac_pdn.py`): `|Z(f)|` vs
    `Z_target = V_ripple/I_transient`, per-package ESR/ESL, plane cap,
    anti-resonance peaks. ⚠ board-level lumped (not spatial per-pin); per-package
    cap models are ±2-3× — override via `cap_models`.
  - **Reflection/ringing** (`simulation.py`, on bundled ngspice).
    **IBIS models (SR-2593):** `analysis/ibis.py` reads `.ibs` files
    (stdlib; typ/min/max corners; unsupported keywords named, not dropped),
    `analysis/ibis_derive.py` reduces a `[Model]` to source impedance at the
    first-step operating point / 20-80 % edge / `C_comp`, and
    `analyze_reflection_tool` takes `driver_ibis` / `receiver_ibis` in place
    of the hand-entered numbers; `describe_ibis_model` is the read-only view.
    ⚠ one resistor behind a linear ramp, rising edge, no package — SR-2634.
    **Channel / eye simulation: NOT BUILT** — SR-2633.
- **7c — full-wave SI / openEMS · LIVE (capability-ahead-of-demand).**
  `openems/` sub-package (export→ports→mesh→run + MCP sub-server: 6 tools at 7c, 18 today): FDTD
  recovers the 50 Ω microstrip Z0/εeff/S-params to <2% of the closed form;
  general N-port + auto port-placement + loss models + graded meshing + diff
  mixed-mode + single-pole Debye loss. ⚠ EXPENSIVE; no current design target
  (solar_charger is low-speed) needs it — 7b answers its SI/PI. Setup recipe in
  `design/phase_7c_openems_scope.md` (the docs' `brew install openems` is broken;
  use the `--python` source build); box-local install + test-tier semantics in
  `design/openems_provisioning.md` (issue SR-91 session 0: solver-running tests
  carry `@pytest.mark.openems`, deselected by default like `freerouting`).
  **Honest via geometry (SR-91 session 1, 2026-07-02):** each via is now a plated
  barrel (`drill/2`+25 µm) + per-layer annular pads (`size/2`) + **anti-pads**
  carved through foreign-net pours at the zone's parsed clearance — previously a
  solid pad-radius cylinder that galvanically shorted any signal via to the
  planes it pierced. Validated full-wave on the new
  `examples/phase_7c_openems/via_transition.kicad_pcb` (4-layer F.Cu→B.Cu
  transition through 2 stitched GND planes): honest S21 ≈ 0 dB / S11 ≤ −27 dB
  vs legacy S11 ≈ 0 dB / S21 −67…−106 dB. Residual (documented in the exporter):
  net-class/via-local clearance overrides aren't parsed; thermal reliefs not
  modeled. **Next:** general routed-board meshing (SR-91 sessions 2–3); pending
  field validations (via-fence / NEXT-FEXT / return-path, SR-91 sessions 4–6);
  robust dense/multi-GHz meshing.
  **Dielectric loss, measured (SR-593, 2026-08-25):** all three models
  (`constant_kappa` | `debye` | `djordjevic`) are now reachable from every
  solve entry point — `simulate_microstrip`, `simulate_ports` (so the antenna
  gate) and `simulate_ifa` — and the FDTD coupon A/B grades them against the
  closed-form flat-tan δ answer. On the shipped 50 Ω coupon (Dk 4.4 / Df 0.02,
  fit at 5 GHz, dielectric loss only) the **default `constant_kappa` returns a
  frequency-FLAT α_d**: +380 % at 1 GHz and −51 % at 10 GHz against the flat
  answer — the wrong shape, not a small error — while the 8-pole Djordjević
  fit tracks it to ≤ 18 % across the decade. Every lossy result now carries
  `loss_model.tan_delta_profile` (what tan δ the run actually presented) and a
  caveat that reaches `warnings`; a **lossless** solve says so in the same
  place, because η_rad and bandwidth off one are upper bounds.
  See `design/openems_593_substrate_loss_2026-08-25.md`.

## Phase 8 — End-to-end agent demo · DONE
A two-stage RC low-pass that exercises every surface: spec → build_project →
ERC+DRC → render → layout rules → SPICE sweep → autoroute → fab package. One
runner + one regression test. (Scope trimmed from an LDO to stay in the current
catalog and exercise SPICE.)

## Phase 10 — Component intelligence: footprints + 3D · DONE
"Start from a part, not from a library."
- **10a — parametric footprint generators** (twopad/SOIC/QFN/DIP/TO-92/SOT-23/
  SOD/connectors) + two-layer validators (bbox overlap + synthetic-board DRC).
- **10b — datasheet PDF → footprint:** acquisition (per-manufacturer URL
  resolvers + fetcher) → Claude-vision extraction (cached prompt, PDF slicing,
  semantic page-finder) → dispatcher → generator → bbox+DRC validation. Hand-
  labeled 6-part corpus; ~98% geometric pass. BGA second pinout pass.
- **Fab-source backends (`generate_part` tiers):** checkpoint → local-PDF extract
  → URL-fetch extract → **LCSC/EasyEDA** (tier 4, free) → **DigiKey/Ultra
  Librarian** (tier 5, OAuth). Third-party CAD passes a structural validator.
- **KiCad HTTP-library server** (`library_server/`) so generated parts appear in
  KiCad's browser without restarts; `render_part` + `describe_part` +
  `list_corpus_parts`/`inspect_checkpoint` for read-only review.

## Phase 11 — Circuit template extraction (datasheet → schematic) · DONE
Extract a "Typical Application" circuit into a spec that feeds Phase 4.
`extraction/circuit_extractor.py` (multimodal, confidence + page citations) +
`circuit_score.py` net-graph scorer + `authoring/circuit_to_spec.py`
(pin-name→number resolver, generic-footprint map, draft stamping). **The full
14-part power-component corpus builds 0-ERC / 0-DRC end-to-end.** Catalog
extended for SOT/TO/SON/VSON/SOIC-EP. ⚠ Live-API extraction bench pending (no key
in env); output is always flagged "agent draft, review before fab." Real-MPN
resolution shipped in 11c (`resolve_circuit_mpns` via DigiKey).

## Phase 12 — Signal + rule intelligence · DONE
Structured knowledge of what each net *is*.
- **12a — rule-based classification** (`analysis/annotate.py`): name/pin-function/
  regulator-output passes, pull-up/-down detection → effective voltage,
  diff-pair ID (name + structural connector-pin), passive-traversal signal
  groups, logic-gate enable walkback.
- **12c — per-component ERC overlay** (`analysis/pin_voltage.py`): pin voltage
  ranges via overrides → curated part table → structural inference; a
  datasheet tier (SR-3177) replaces structural entries from cached
  `kicad_mcp.pin_limits/1` files (`pin_limits.py`), extracted by
  `extraction/pin_limit_extractor.py` (`python -m kicad_mcp.extraction.pin_limits_run
  --dry-run`). The paid extraction run and its hand-labelled bench are pending.
- **12d — layout rules from classification** (`analysis/layout_rules.py`): a
  reviewable `net_settings` patch (High-Current/Power/Ground/DiffPair classes +
  per-net patterns), `apply_layout_rules_to_pro` (idempotent). **This is the
  classifier Phase 14d's net-class bridge reuses.**
- **12b — LLM context classification · DEFERRED** (which `VCC_3V3` is noisy, etc.).

## Phase 13 — Enhanced ERC (power/enable/sequencing) · DONE
Catches bring-up killers. `analysis/{graph,power_tree,enable_tree,checks,mermaid}`.
- **13a** — power tree + enable tree + mermaid + SCC power-cycle detector.
- **13b** — floating-control-pin check, voltage-mismatch (logical-signal-group
  aware), per-component pin-voltage-tolerance (the 12c overlay).
- **13c** — boot-sequence derivation + verification + sequence mermaid.
- solar_charger validates clean (7 rails, 5 regulators, 0 critical cycles,
  12-step boot order).
- **Connector ESD/EMC coverage (SR-2590)** — `check_connector_protection`
  (`analysis/connector_protection.py`): every pin of an external connector
  reaches a TVS / ESD array / clamp (through at most 2 series parts) or carries
  a recorded waiver. External is declared or inferred, reported per connector;
  everything else is listed as internal. solar_charger baseline: no protection
  part on the board — 6 errors (J2 D+/D-/CC), 8 VBUS warnings.
- **Rail budget and I2C pull-ups (#701)** — `analyze_power_tree` returns
  `rail_budget` (`silkrein-authoring` `rail_budget.py`): summed load against each
  regulator's rated current, dropout headroom, dissipation. `enhanced_erc_report`
  returns `i2c_pullups` (`silkrein-analysis` `i2c_pullups.py`): the pull-up window
  from bus capacitance, rise time and sink current. Both answer `not_assessed`,
  with the input that would unlock it, for whatever nobody stated.
- **Emissions estimate (#469) · DESIGN NOTE, nothing built.**
  `design/emissions_estimate_469.md` says which estimates are defensible from a board
  file, their expected error, the board to measure, and the first child issue (buck input
  ripple against a conducted limit). Its numbers: `design/emissions_estimate_469/calc.py`.
- **Reliability outputs (SR-2592) — OPTIONAL, never a gate.**
  `estimate_reliability` (`analysis/reliability.py`, tables in
  `analysis/reliability_tables.py`): MIL-HDBK-217F Notice 2 Appendix A parts
  count, `GB`/`GF`/`GM`, per-part lambda with its page/row or its override
  source, board lambda, MTBF, top contributors; every part it cannot rate is
  named and the verdict is `incomplete`. `fmea_skeleton` (`analysis/fmea.py`):
  one row per part x generic failure mode, local effect from the netlist /
  power tree / enable tree where it is mechanical, severity / occurrence /
  detection blank, no RPN. Both write JSON + CSV with SHA-256 on `out_dir`.
  Decision recorded in the issue: MIL-HDBK-217F is the only vendorable
  standard (public domain); SR-332 / IEC 61709 / FIDES are licensed.
  solar_charger baseline (GB, commercial): 95 of 103 parts rated, 8 ICs
  unrated, lambda >= 3.764 FPMH; FMEA 321 rows, 229 with a derived effect.
  The part-stress method is DEFERRED (see `LIMITATIONS.md`).

## Phase 14 — Board bring-up: config + floorplan + routing channels · DONE
PCB-side counterpart to the schematic authoring. Merged to main (PR SR-25 `c909c2f`,
follow-up PR SR-27 `e36ca06`). Each piece **default-off byte-identical**.
- **Board config + fab profiles:** `BoardSpec` drives copper-layer count, stackup
  (2/4/6-layer, ordinals pinned from a real pcbnew board), mounting holes, design
  rules, polygon outline; `jlcpcb`/`generic` fab profiles; `validate_against_fab`.
  Controlled impedance solves each net's trace width on the published stackup to
  hit its Z0 (the default since #831); `impedance_solve: "height"` back-solves
  the dielectric heights at a fixed width instead, which was the only solve here.
  **Fab stackup catalog (SR-2553):** `jlcpcb_2/4/6layer` and the new
  `oshpark_2/4/6layer` profiles build the fab's PUBLISHED stackup
  (`analysis/data/fab_stackups.json`, source URL + retrieval date per entry;
  loader `authoring/fab_stackup_catalog.py`). `jlcpcb_4layer` was NAMED
  JLC04161H-7628 over a generic 0.1 mm-prepreg table; it now builds the
  published JLC04161H-3313 (0.0994 mm prepreg, 0.5 oz inner — the entry that
  table was nearest to) and the -7628 (0.2104 mm, JLCPCB's no-requirement
  build) by name with `board.fab_stackup`; which of the two should be the
  default is SR-2567. The build result names the entry
  (`stackup.source: explicit | fab_catalog | generic`, plus `order_note` when
  the entry must be selected at order time), `list_fab_profiles`
  lists the offered entries with per-layer rows, and `validate_against_fab`
  reports exact / nearest + per-layer deltas / no match — for a spec or for a
  `.kicad_pcb` on its own. The `generic_2layer`, HDI and 8+ layer profiles
  still emit the generic table (no published entry behind them yet).
- **Deterministic board placer** (`authoring/pcb/board_placer.py`): connectors→
  edges, subsystem clusters, decoupler-snap, signal-flow order, courtyard-
  legalize. **Routing channels (14c):** per-side placement margin derived from
  the net class (clearance + track/2) so a trace fits between parts. Opt-in
  Pass-G hill-climb refine.
- **Net-class bridge (14d-C):** the 12d classifier reads name-derived tags, so no
  pin metadata is needed — a thin `circuit_to_netgraph` bridge writes derived
  Power/Ground/HighCurrent/DiffPair classes into the `.kicad_pro`.
- **MCP:** `place_board`, `list_fab_profiles`, `validate_against_fab`,
  `build_pcb(place_board=…)`, `export_board_layers_pdf`; placer floorplan centers
  on the page (`center_on_page`). Design: `design/phase14*.md`.

## Phase 15 — Place for routability · DONE
Make the board placer produce floorplans a router can route **short and clean** —
optimize *for routability*, not just non-overlap + raw HPWL. Merged to main
(PR SR-28 `91ddec2`). Methodology gate: **validate every proxy against the real
place→route→DRC oracle (Spearman ρ) before it ships.**
- **S1 — proxy validation:** a 240-run correlation study promoted the cross-net
  **pad-proximity family** (`escape_deficit`/`gap_min`, ρ≈−0.56 on all fixtures),
  **refuted RUDY** (sign-flips across fixtures) and hard-threshold pad-gap
  (inert), and quantified HPWL as length-not-routability (the 14c trap).
- **S2 — objective:** opt-in `refine_objective="routability"` (escape-deficit +
  demoted HPWL); `"hpwl"` default byte-identical. Oracle: no regression when the
  cascade is comfortable; decisive win in the failure regime.
- **S3/S4 — global placer:** force-directed `global_place` (springs +
  courtyard repulsion, **not** RUDY) wins small boards (≤13p: clean + 30-69%
  shorter); self-tuning `fd_adaptive` clearance scales it to the 47-part mcu
  subset. ⚠ Don't pair the routability *refine* with the global placer on a large
  board (re-compacts the spread seed → dirty 108). Key negative result: **no
  route-free pad proxy predicts the large-board refine failure** — the erosion is
  structural (correlation ≠ causation, like RUDY).
- **S5 — integration:** `placer_config("cascade"|"global")` seam threaded through
  `build_pcb`/`build_project`/3 MCP tools (default byte-identical); `+1`
  escalated-only margin band (`fd_adaptive_margin_bands`) closes the large-board
  residual so **global is strictly better than the cascade on both tested
  scales** (mcu dirty 1→0, −36%; +2 over-spreads → dirty 2). `render_pcb` gained
  `crop` (center on the board outline) + `per_layer` (one PNG per copper layer).
  Runnable example `kicad_mcp/examples/phase15_placement/`. Design:
  `design/phase15_*.md`.

## Phase 16 — Constraint-aware + electrically-aware placement · IN PROGRESS
Take placement from "routes well" to "routes well **and** meets the user's
mechanical constraints **and** the board's PDN/SI requirements." Three threads,
ordered by shippability. Full design: `design/phase16_electrical_placement_kickoff.md`.
- **A — user placement constraints** (deterministic, ship first): let the user
  pin a part to an absolute position / a named edge / a region ("USB on the right
  at (80,30), locked") and have the placer arrange the rest around it. The
  mechanism exists — the legalizer + force-directed placer already honor a
  `fixed` frozenset (connectors); user-pinned parts are extra anchors. (Builds on
  the IPC-level `constraints.json` and the schematic-side `placement_hint`
  grammar.)
  - **A1 — locked absolute anchors · DONE.** `place_board(circuit,
    constraints=…)` reads the same `{project}.constraints.json` sidecar the IPC
    guard uses; every entry pinning both `x_mm`+`y_mm` becomes a hard anchor
    (seeded at that pose with its `rotation_deg`, added to `fixed`, excluded from
    auto-arrangement + grid-snap; a locked IC's decouplers still snap to it). A
    locked connector overrides the left-edge rule. `build_pcb`/`place_board`
    (MCP) load the sidecar and skip centering when locks are present. New
    `constraint_violations` lex tier (above `courtyard_overlaps`) flags
    infeasible locks (two locked overlapping; lock off-board), not double-counted
    in the lower tiers. Honored under both `cascade` and `global` strategies.
    Default-off byte-identical (no coordinate-bearing entry ⇒ identical bytes).
    Tests: `test_board_constraints.py`. **Surfaced + fixed a latent emitter bug:**
    multi-pin footprints rotated 90°/270° had non-rotating pad *shapes* → DRC
    clearance/solder-mask errors; `_emit_pad` now records the footprint rotation
    in the pad angle (see LIMITATIONS.md).
  - **A2 — edge / region constraints · DONE.** Same sidecar gains `edge`
    (`left|right|top|bottom`, + `edge_pos` 0..1 along it), `region`
    (`[x0,y0,x1,y1]` keep-in), and `lock` (hard vs soft). An `edge` resolves
    against the explicit board outline (courtyard inset `edge_anchor_inset_mm`
    so copper keeps board-edge clearance while a pinned connector still scores
    on-edge) → flows through the A1 hard-anchor path (or a soft seed when
    `lock:false`). A `region` is a hard keep-in: the legalizer clamps the part
    inside each sweep + the refine respects it via a `region_violation` entry in
    the `constraint_violations` tier; an edge-pinned IC's auto-snapped decouplers
    are clamped back on-board. `edge` without an explicit outline is a clear
    error. Default-off byte-identical. Eyeballed + DRC-clean
    (`renders/phase16-a2-edge-region-2026-06-03/`). Remaining in A: a true
    force-directed *zone pull* for soft anchors under the `global` strategy
    (currently soft degrades to a seed there; cascade is full-featured).
- **B — electrically-aware decoupling-cap placement:** minimize the *mounting
  loop inductance* (cap↔pin↔via), not just proximity — orientation
  (connection-aware, Phase-15 idea B), bulk-vs-HF tiering, via assignment.
  **Graded by the analytic AC-PDN oracle** (7b-acpdn) once L_mount is wired into
  its cap model; full-wave openEMS (7c) validates the model sparingly.
  - **B1 — L_mount into the PDN cap model + the ρ gate · DONE (validation
    slice, no placer change).** `ac_pdn.mounting_loop_inductance` (closed-form
    trace-over-plane + via loop) folds into each cap's ESL via
    `analyze_ac_pdn(cap_geometry=…)` (default-off byte-identical).
    ⭐ **Gate result:** the physics is real (tight bank beats loose 7×; single-cap
    monotone) BUT a *scalar* L_mount proxy is **REFUTED** as an objective (best
    Spearman ρ ≈ 0.13 vs the oracle peak |Z| across independent placements — the
    peak is a frequency-shifting anti-resonance, a RUDY trap). Since the analytic
    oracle is itself cheap (~100 µs/eval), **B2 should evaluate the analytic
    |Z| directly**, not a scalar. openEMS calibration of the L_mount constant is
    the remaining (sign-invariant) cross-check. **Corrected by #285:** that ρ was
    sweep-grid noise on a sharp peak; with refined peaks the parallel effective
    L reads ρ = 0.93, so the refutation no longer stands. Tests:
    `test_loop_inductance_pdn.py`; note: `design/phase16_b1_lmount_pdn_validation_2026-06-04.md`.
  - **B2 — decap-placement objective · NO-GO (deterministic tiering refuted).**
    Trialed HF-closest radial-stack tiering + power-pad orientation against the
    oracle: it *spreads* the bank (later caps far → higher L_mount) and regressed
    peak |Z| in 4/5 fixtures (one "win" was a baseline-ordering fluke). Measured
    directly: **"every decap as close as possible" is the PDN floor — no spread
    beats it** — and even "compact ≤ spread" inverts on a 2-cap anti-resonance, so
    no monotone geometric tiering rule exists. The existing compact proximity snap
    already targets the optimum, so **no decap-placement lever ships** (the harmful
    `decap_pdn` heuristic was reverted). Pinned by
    `test_all_near_is_the_pdn_floor_no_tiering_gain`. The only viable future B2 is
    oracle-arbitrated *compact* packing (legalize-in-loop, baseline-floored) — the
    marginal gain lives in anti-resonance noise, needing the oracle as arbiter.
- **B′ — current-driven design rules + copper pours + via stitching:** make the
  electrical analysis a *driver*, not a checker.
  - **B′.1 — current-driven trace width · DONE.** `NetSpec.current_a` (amperes)
    drives ampacity-sized track width: a net with a known current is sized from
    the IPC-2221 curve (`pdn.trace_min_width_mm` — width that holds ΔT ≤ 10 °C),
    floored by its name-based class width + the fab min track, bucketed into a
    shared `Current_<w>mm` class that *overrides* the name list (a 5 A
    `+VSOLAR_IN` → 2.8 mm, not the name-based 0.3 mm). Power/ground rails without
    a current keep the name-based width but are flagged "current not specified".
    No new oracle (same closed form `check_ampacity` runs); **gate** = the set
    width's ΔT ≤ budget (`pdn.trace_temp_rise_c`). Wired through
    `derive_layout_rules(currents=…)` → `derive_circuit_layout_rules` (auto-reads
    `current_a`) → `_board_net_settings` (fab-floored). Default-off byte-identical
    (no `current_a` ⇒ name-based). Tests: `test_current_driven_width.py`.
    Since #685 a spec with no `board` block that declares a current gets the default
    board's net settings, and a pair class guessed from net names (`MOTOR_P` /
    `MOTOR_N`) yields to a current it is too narrow for, with a warning; a pair with
    a declared `impedance_targets` entry keeps its geometry and is warned about.
    *IR-drop* width is length-dependent (no geometry at net-graph time) → stays
    the post-route `analyze_pdn` check; B′.1 ships the geometry-free ampacity arm.
  - **B′.2 — copper-pour generation · DONE.** `build_pcb(generate_pours=True)`
    emits zones: a ground **return plane** always (B.Cu on 2-layer, In1.Cu on
    ≥4-layer) + (opt-in `pour_power_planes`, ≥4-layer) the dominant power rail on
    In2.Cu. Outline inset from the board edge by `pour_clearance_mm`; thermal
    relief by default; nets classified via the same topology ladder. ⚠ Zones are
    emitted as *outlines*; KiCad must refill them (`KiCadCli.refill_zones`, or
    `export gerbers --check-zones` — now on by default) to materialise copper —
    `pdn`/`ac_pdn` mesh the outline so it's gradeable pre-refill, fab needs the
    refill. ⚠ A power plane isn't unconditionally good (interplane-cap
    anti-resonance — measured a small 0.45 nF plane *raised* peak |Z|) → opt-in,
    grade with `analyze_ac_pdn`. Default-off byte-identical; threaded through
    `build_project`. Tests: `test_copper_pours.py`.
  - **B′.3 — via stitching · DONE (plane-to-plane GND grid).**
    `build_pcb(generate_stitching=True)` pours GND on every (non-power) copper
    layer and drops a GND through-via grid at `stitch_pitch_mm` (5), clipped to
    the inset outline + skipping part courtyards (no via on a pad). ⭐ **Gate:**
    the PDN mesh grades stitch density directly — measured plane-to-plane R drops
    monotonically (0 stitches = planes ISOLATED/no-bridge; 1→2.57, 2→1.70, 4→1.28,
    9→1.02, 20→0.86 mΩ). DRC-clean (refilled), pitch controls density,
    default-off byte-identical, threaded through `build_project`. Tests:
    `test_via_stitching.py`. The other three stitch flavours are deferred (each
    needs its own oracle/inputs): **return-path** (GND via per high-speed signal
    layer-transition — needs routing, Thread C); **edge via-fence** (λ/10 ring —
    needs openEMS cavity-mode validation); **thermal** (via array under an
    exposed pad — needs the package thermal-pad geometry + a θ budget).
    **SR-1902 — `stitch_style="targeted"` (opt-in):** vias beside each capacitor /
    IC ground pad (a recipe's `gnd_stitch` companions first), then the pour
    perimeter at the pitch, then a sparse fill, each still inside two pours
    (SR-1796). Unrouted, on the eight 4-layer recipe hand references: 0
    `via_dangling`, no new DRC error, graded hot-loop inductance down on all
    seven with a graded loop. Not the default — its effect on the autoroute is
    unmeasured. A recipe whose GND is poured on ONE layer now lays its
    `gnd_stitch` as per-cap return vias (`return_vias=None`, automatic).
- **C — PDN/SI feeding routing decisions:** length/skew match, crosstalk spacing,
  reference-plane continuity, sensitive-net keepouts. The 7b/7c suite is the
  oracle; each SI rule needs a fast proxy validated against it before it gates
  routing.
  - **C slice 1 — crosstalk aggressor/victim spacing · DONE (rule + validation).**
    `impedance.coupled_microstrip_coupling` / `coupled_stripline_coupling` (the
    IPC-2141A coupling coefficient `k = A·e^(−B·s/h)`, now shared by the diff-Z0
    funcs) + `crosstalk_min_spacing(h, k_target)` (its inverse) +
    `crosstalk_spacing_for_layer(stackup, layer, k_target)` (router-consumable
    spacing from the stackup). ⭐ **Finding (validated vs the coupled-line
    reference; openEMS field check pending):** the "3·W spacing" rule of thumb is
    geometry-dependent — `k` is driven by spacing/**height** (s/h), with **no
    width term** — so coupling at s=3·w spans ~0…0.27 across realistic (w,h). The
    *height*-based rule (`s=(h/B)·ln(A/k_target)`) holds coupling constant
    (s=2.36·h for k=0.05, any width). Tests `test_crosstalk_spacing.py`; note
    `design/phase16_threadC_crosstalk_spacing_2026-06-04.md`.
  - **C slice 2 — gate routing · DONE.** `layout_rules.derive_crosstalk_rules`
    classifies aggressors (clock/oscillator + switch nodes) vs victims (reset /
    feedback / high-Z) → one rule per pair at the slice-1 stackup spacing;
    `render_crosstalk_dru` emits a KiCad `.kicad_dru`; `build_project(crosstalk_
    rules=True)` resolves spacing from the emitted stackup + writes
    `<project>.kicad_dru` (`files["dru"]`). ⭐ **Verified enforced:** `kicad-cli
    pcb drc` loads `<board>.kicad_dru` and flags a CLK↔RESET pair closer than the
    rule (`A.NetName`/`B.NetName` is the working token — `A.Net` silently never
    matches). Default-off byte-identical. Tests `test_crosstalk_routing_rules.py`.
    ⚠ Freerouting consumption (DSN clearance) is best-effort/unwired; openEMS A,B
    calibration pending.
  - **C slice 3 — geometric switcher keep-out · DONE.** 12d's switcher-keepout
    guidance becomes a real rule area now that Thread-A placement gives x/y:
    `layout_rules.switcher_keepout_geometry` (loop-centroid + radius polygon) +
    `pcb_writer._emit_keepout_zone` (named `(zone (keepout …))`) +
    `keepout_dru_rules` (`A.insideArea(name) && A.NetName==<sensitive>` → disallow
    track via). `build_pcb(switcher_keepouts=True)` emits the zone (needs
    place_board) + returns areas; `build_project` folds the rules into the project
    `.kicad_dru`. Authored-spec detection via `switcher_keepouts_by_name` (a
    `SW`/`LX`/… net + an inductor — no pin functions; the pin-function detector is
    extractor-only). ⭐ Verified enforced (RESET track in the region →
    `items_not_allowed`; the bare `(keepout tracks not_allowed)` alone was NOT
    enforced by kicad-cli — the `insideArea` rule is what bites). Default-off
    byte-identical. Tests `test_switcher_keepout.py`.
  - **C slice 4 — length/skew matching · DONE.**
    `layout_rules.derive_length_match_rules` groups diff pairs (auto from 12a
    `diff_partner`) + buses (explicit `bus_groups`); `length_match_dru_rules` →
    `(constraint skew (max …mm))` over each group; `build_project(length_match=
    True, bus_groups=…)` folds them into the project `.kicad_dru`. ⭐ Verified
    enforced (`kicad-cli pcb drc` → `skew_out_of_range` on a skewed pair; matched
    lengths pass). ⚠ Caveat (validated vs `propagation_delay`): mm-skew = delay
    only same-layer (diff pairs ✓); cross-layer buses need the delay-accurate
    post-route `impedance.analyze_length_match` (a microstrip+stripline of equal
    length differ >5 ps/20 mm). Time-unit `(skew (max …ns))` didn't fire under
    kicad-cli. Default-off byte-identical. Tests `test_length_match.py`.
  - **C slice 5 — reference-plane continuity · DONE (grader).**
    `pdn.analyze_reference_plane_continuity(pcb, signal_nets, reference_nets=)`
    samples each signal trace + flags points with no GND pour on a physically
    adjacent layer (prev/next in stack order) — off the pour edge / across a
    split / on a layer with no adjacent plane. KiCad has NO native
    plane-continuity DRC, so (unlike C1–C4) this is a post-route grader, not a
    `.kicad_dru` rule. Detects all 3 failure modes. Routing fix it points at:
    keep the trace over the pour + a return-path stitch via at layer changes
    (B′.3 return-path flavour). openEMS field validation pending. Tests
    `test_reference_plane_continuity.py`. **Thread C complete** (4 DRU-gated
    rules + 1 grader). DSN consumption of the rules now exists (see Integration
    batch below); remaining: the live-router round-trip + openEMS field calibration.
  - **Integration batch (3 parallel slices) · DONE.** Three independent
    follow-ups landed concurrently (disjoint files):
    - **MCP-tool surface.** `server.py` `build_pcb`/`build_project` tools now
      expose the Phase-16 emit flags (`generate_pours`, `pour_*`,
      `generate_stitching`, `stitch_pitch_mm`, `crosstalk_rules`,
      `crosstalk_k_target`, `switcher_keepouts`, `length_match`, `bus_groups`)
      + a new `analyze_reference_plane_continuity_tool`. Every new param
      defaults to the underlying function's default ⇒ omitting them is
      byte-identical. `test_phase16_mcp_surface.py` (9). (`constraints` stays a
      `{project}.constraints.json` sidecar — not a tool arg.)
    - **Freerouting DSN consumption.** The crosstalk clearances + switcher
      keep-outs now inject into the Specctra DSN the autorouter consumes (not
      just KiCad DRC). `autorouter/dsn_si.augment_dsn_text` maps each
      aggressor/victim net to a Specctra `(class si_<net> …)` + a
      `(class_class … (rule (clearance N)))` per `CrosstalkRule`, and each
      `SwitcherKeepoutArea` to a `(keepout …)` polygon per copper layer; DSN
      units read from `(resolution …)`, y negated to KiCad convention. Wired
      into `orchestrator.autoroute(si_crosstalk_rules=, si_keepout_areas=)`
      (opt-in, default None ⇒ DSN byte-identical). `test_dsn_si_rules.py` (22).
    - **Freerouting class_class round-trip · VERIFIED (was deferred).** A live
      route (`test_dsn_si_roundtrip.py`, `freerouting` marker, Java 25) confirmed
      the router honors the injected clearance — and exposed that the **naive
      injection was inert**: Freerouting only assigns a net to a dedicated
      clearance class when its `(class …)` carries a clearance rule, so a bare
      `(class si_X X)` (net left in `kicad_default`) is parsed but the
      `class_class` matrix entry is never consulted. Fixed `augment_dsn_text` to
      give each `si_` class its own `(rule (width)(clearance))` + `use_via` and
      strip the nets from pre-existing classes; the injected pair then opened from
      0.38 mm to ≥ the clearance while non-injected pairs stayed put.
    - **Return-path stitch via (B′.3 flavour).** `authoring/return_path.
      add_return_path_vias(pcb_in, pcb_out, signal_nets, reference_net="GND",
      radius_mm=, existing_ok_mm=, …)` — the post-route *fixer* C5 grades:
      drops a GND companion via beside each signal-net via (spanning the same
      layer pair) when none is already within `existing_ok_mm`. Standalone
      opt-in callable (post-route ⇒ not in `build_pcb`); reuses `_emit_via`;
      output byte-identical except the appended vias. `test_return_path_via.py`
      (9). ~~⚠ v1 uses a fixed +x offset (no obstacle dodge)~~ → #243: first
      legal site of cardinals / diagonals / rings to 2·radius, else `skipped`
      (`test_return_path_sites_243.py`, DRC-checked); openEMS field
      validation pending.
- **Methodology (non-negotiable, carried from Phase 15):** validate every
  electrical proxy against its oracle (ρ) before it drives placement — RUDY
  nearly shipped on plausibility alone. Every lever stays opt-in / default-off
  byte-identical until oracle-validated.

## Phase 18 — Datasheet-style placement / connected-geometry fidelity · P4 + local pours DONE
Make the layout look like the part's datasheet — datasheet-style placement +
the connected copper geometry, on the genuine 4-layer BQ25622. Full ledger:
`design/phase18_placement_ledger_2026-06-12.md`.
- **P1 — pad-column alignment · NO-GO (reverted).** Forcing a companion cap's
  pad onto its IC pin's column (placement-time) gave **zero floor upside** and
  real downside, so all P1 code + the recipe flag were reverted. The PMID
  pad-17 residue is a *track-through-corridor*, position-independent — moving
  its cap onto the column does not close it (measured). The downside: the
  decouple→all-caps fan-out radial-stacks the bulk cap, destabilising the
  global legalize (side fidelity 7.5→7.0, an s11 HARD break) plus a SW/C8
  strand under the pair-freeze needed to hold the column. **The residue is
  interior-via-packing-bound, not placement-bound.**
- **Floor-1 residue — proven equilibrium.** The floor-1 residue (PMID pad 17)
  is a **3-adjacent-north-pins / 2-corridor-slots** slot economy: VBUS(18)/
  PMID(17)/SW(16) sit at fixed 0.4 mm pin pitch; SW must inner-link, and only
  one of {VBUS, PMID} can take the other north-corridor slot. Baseline picks
  VBUS-in / PMID-out → floor 1 (the optimal equilibrium); flipping to PMID-in
  starves VBUS and cascades to BAT → floor 2. Floor 0 needs a topology / layer
  / fab change (thinner interior via packing, via-in-pad, or 6 layers — the
  capstone forbids the layer crutch), **not a placement patch.**
  (`diagnose_routability` independently names this `placement_bound`.)
- **P4 — placement-fidelity grader · DONE.** `grade_placement_fidelity` scores
  datasheet-style placement; baseline locked in `test_side_fidelity.py`.
- **Local power pours · DONE (the datasheet Fig 11-2 top layer).** Fig 11-2 is
  a PGND flood with local power pours carved out per net — and local pours
  don't need routing channels, so they sidestep the tightness-vs-routability
  wall (they're stamped *post*-route). VBUS / SYS / BAT / REGN each pour one
  clean connected local F.Cu island at priority 5 over the GND flood (floor 1,
  0 errors, combined). **PMID is excluded** — it fragments (Zone split ×2) at
  the corridor, the floor-1 residue. Productized as
  `hot_loop.local_power_pour_specs`; capstone
  `test_bq25622_genuine.py::test_local_power_pours_datasheet_top_layer`
  (freerouting) locks floor ≤1 / 0 errors / four pours present + connected.
  Renders: `kicad_mcp/renders/archive/renders-legacy-2026-06-20.zip → phase18/local-pours-2026-06-12/`.

---

## Phase 19 — KRT-assisted layout closure · in progress
> SR-1456 (2026-09-06): no longer "kickoff". The prerequisite verdict that
> blocked it — "KRT routes worse, never swap it in" (KRT 0.15.11, June) — is
> retired: on 0.22.0 under `--escalation board` KRT is a first-class routing
> arm. The live lanes are SR-1451 (promote 0.22 to a production engine), SR-1452
> (router-in-the-loop placement repair) and SR-1455 (the 0.22 rule gaps that
> still need a backend margin), under tracking issue SR-1457.
Placement closure scored by KiCadRoutingTools (KRT) routing diagnostics against
the floor-1 slot economy. Design thread:
`design/krt_improvements_kickoff_2026-06-15.md`. The prerequisite KRT
router-hardening backlog (submodule, branch `silkroute`) has shipped its
tractable items:
- **#2 fine-pitch dogbone clearance gate** — rect + layer-aware gate mirroring
  `check_drc`, skips unroutable single-pad/`unconnected-*` nets, opt-in
  `--retry`. Merged KRT PR #7.
- **#3 escape-scoped clearance** — `escape_clearance.py` emits a
  `krt_clearance` zone + `.kicad_dru`; `route.py --region-rules` makes the
  router region-aware. Verified against KiCad 10's own DRC. Merged KRT PR #8.
- **#5 push-and-shove (shove-lite)** — `shove_lite.py`, a post-route windowed
  blocked-net-aware rip-reroute gated on full (multipoint) connectivity + DRC
  no-regression, measured vs the whole-net rip-up baseline on the stress
  corpus. **Verdict:** mechanism works but the win condition is narrow —
  neo6502 (2L) recovered 1 net by a genuine shove, castor_pollux (4L) 0; both
  DRC-clean with connectivity preserved. At fat default track/clearance the
  binding constraint is pad fields, not movable copper (extends kit's REFUTED
  finding to the corpus). Merged KRT PR #10; detail in KRT
  `docs/research/02_push_and_shove.md`. SilkRein submodule pointer bumped to
  KRT `silkroute` `e012c11`.

The placement-closure work proper (diagnostics-scored placement) remains
kickoff.

---

## Phase 20 — Fab quoting & advanced-process cost estimation · SHIPPED (epic SR-266)

Prices the bare board the agent just designed, compares fabs, and answers
"what does this process upgrade cost per unit at volume N". Module:
`kicad_mcp/quoting/` (package).

- **20a QuoteSpec (SR-259) · DONE.** One normalized fab-quote input, extracted
  pre-route (`quote_spec_from_board_spec`, profile floors + resolved
  stackup) or post-route (`quote_spec_from_pcb`, pure S-expr parse; optional
  Excellon enrichment via `inspect_gerbers`). Microvia = via
  `micro/blind/buried` flag or any drill < 0.30 mm.
- **20b Backends (SR-260/SR-262) · DONE.** `FabQuoteBackend` protocol +
  `FabQuote` (line-item breakdown, `display_only` ToS flag, `meta`).
  Three backends: `analytical` (offline parametric `_COST_MODEL`, anchored
  on OSHPark's published rates + JLC/PCBWay adders), `oshpark`
  (deterministic published rate sheet incl. medium-run tiers), `pcbway`
  (documented partner API, `PCBWAY_API_KEY`-gated, house HTTP style).
- **20c JLCPCB live backend (SR-261) · DEFERRED.** The web quote XHR
  (`calculationGoodsCostsNew`) is auth/gateway-gated — probes 404; the
  official OpenAPI needs partner credentials + RSA signing. Notes:
  `design/fab_quoting_jlcpcb_backend_2026-07-16.md`.
- **20d Cost-delta estimator (SR-263) · DONE.** `estimate_cost_delta` /
  `rank_process_options`: per-unit delta curves per `ProcessChange`, with
  line-item attribution and a `validate_against_fab`-backed feasibility
  veto. The pricing sibling of `validate_against_fab`.
- **20e MCP surface (SR-264) · DONE.** `quote_board`, `compare_fab_quotes`,
  `estimate_process_cost_delta`, `list_fab_quote_backends`;
  `backend="auto"` = real vendors first, analytical fallback.
- **20f PCBA rollup (SR-265) · DONE.** `estimate_pcba_cost`: board fab +
  parametric assembly model (setup/stencil/per-joint + extended-feeder
  fees via `summarize_jlc_lookups`) + BOM pricing (JLC tiers →
  `resolve_supply`, MOQ/price-break aware, Mouser `display_only` taints
  the rollup) → `total_unit_cost` + volume curve. DNP excluded and
  reported.

---

## Phase 21 — Pluggable vendor part-search & wireless/silicon part-selection · SHIPPED (epic SR-335)

Component **selection** — especially wireless silicon (BLE / Wi-Fi / cellular /
LoRa / GNSS) — through a pluggable vendor-search layer any distributor, silicon
vendor, or user can extend **without forking**. The repo can already *realize* a
chosen MPN (Phase 10 `generate_part`) and *price* a known one (`resolve_supply` /
`find_parts_all` across DigiKey + Mouser + LCSC), but nothing helps *choose*:

- **Search is keyword/MPN only** — the DigiKey call posts `{"Keywords": pn}`
  (`footprints/digikey.py:841`); no parametric filter is expressible. Parametric
  scoring lives only post-hoc in `triage_parts`, over six analog/passive classes
  (`ldo/buck/mlcc/resistor/opamp/adc`, `footprints/triage.py:587`).
- **Wireless-silicon vendors are absent from the code** — grep for
  `nordic/nrf/ambiq/ublox/silabs/espressif/esp32/qualcomm` returns zero hits, so
  `generate_part("nRF52840")` fails manufacturer inference
  (`extraction/generate_part.py:47`) and only reaches a model by luck via the
  LCSC/EasyEDA fallback.
- **No plugin seam for search.** CAD *fetch* is already pluggable — a
  `FootprintBackend` protocol (`footprints/backends.py:41`) + factory registry
  (`footprints/registry.py`) — but part *search* is hard-wired into
  `find_parts_all` (`footprints/supply.py:569`); adding a vendor means editing core.
- **No notion of modules / dev kits / firmware ecosystems** (Zephyr, u-blox EVKs,
  vendor SDKs) — selection is component-level only.

The fix follows the pattern the repo already trusts: give search the same
pluggable registry footprint-fetch has, open it to third-party plugins, then
layer wireless knowledge on top. All eight child issues shipped:

- **SR-327 — `SupplyBackend` search protocol + registry · DONE.** `footprints/
  supply_backends.py` (protocol + factory registry mirroring `registry.py`);
  `find_parts_all` iterates the registry via `_DistributorSearchBackend` /
  `_LCSCSearchBackend` adapters; `list_supply_backends()` + MCP tool.
  Byte-identical.
- **SR-328 — third-party vendor plugins · DONE.** `footprints/plugins.py`
  discovers `silkrein.supply_backends` entry points — opt-in
  (`SILKREIN_LOAD_PLUGINS`, default off = hermetic), isolated (a broken plugin
  is skipped). `examples/vendor_plugin/` copy-me skeleton.
- **SR-329 — parametric filters · DONE.** `find_parts_all(filters=, part_class=)`;
  a backend that pushes filters down is marked `filtered: "server"`, everyone
  else is filtered client-side via `triage.evaluate_candidate` post-merge.
  Byte-identical default.
- **SR-330 — wireless/silicon vendor knowledge pack · DONE.** Prefix inference +
  datasheet resolvers (Espressif / SiLabs raw-PDF; Nordic product-page pointer;
  u-blox / Ambiq / Qualcomm / Semtech inference + deliberate LCSC fallback) +
  shared `vendor_aliases.py`. `generate_part("nRF52840")` now resolves.
- **SR-331 — digital/wireless parametric part-classes · DONE.** `mcu` /
  `wireless_soc` / `wifi_module` / `cellular_module` in `CLASS_ATTRIBUTE_MAPS`;
  new `memory_kb` parser + `dBm`/`bps` units. DigiKey param names UNVERIFIED
  (marginal-not-silent).
- **SR-332 — reference vendor backend · DONE.** `catalog_backend.py`
  `CatalogFileBackend` over a JSON/CSV export — the first `parametric=True`
  backend (makes SR-329's push-down live); in-tree (env `SILKREIN_CATALOG_FILE`)
  + SR-328-plugin wiring. (Chose a generic catalog over a live TI API:
  honest/testable.)
- **SR-333 — wireless module + dev-kit + RTOS index · DONE.** `data/
  wireless_modules.json` (12 curated entries) + `wireless_index.py`
  `find_wireless_module` / `suggest_dev_kit`. Offline-first; provenance-flagged.
- **SR-334 — MCP surface + docs · DONE (this commit).** `find_wireless_module` /
  `suggest_dev_kit` MCP tools; `docs/writing_a_vendor_plugin.md` authoring
  guide; LIMITATIONS.md parametric-support + curated-index caveats.

**Residual (documented in LIMITATIONS.md):** no built-in backend pushes
parametric filters *server*-side yet (DigiKey keyword-only; `CatalogFileBackend`
is the only `parametric=True` source) — a DigiKey parametric-product-search
backend is the obvious next add. Wireless DigiKey `ParameterText` names are
UNVERIFIED; the module index is curated, not crawled. Extends the Phase 10/11
component-intelligence layer.

**Invariants (carried):** every new lever default-off byte-identical; `display_only`
(ToS) preserved through the registry and honored by every plugin; plugin
auto-discovery opt-in (`SILKREIN_LOAD_PLUGINS`, default off) + isolated (a
failing plugin is skipped, never sinks the built-ins); no live network in the
default suite (pinned fixtures + deselected markers, mirroring `freerouting` /
`openems`); live crawling of vendor/Zephyr sites is explicitly out of scope.

---

## Transverse concerns (not phases)

- **Placement constraints (IPC level) · DONE.** A sidecar
  `{project}.constraints.json` pins fixed refs (USB-C, mounting holes, stacking
  headers); Phase 1 mutations + `find_footprints(fixed=…)` honor it
  (`refuse_if_fixed`). The board *placer* now also reads it (Phase 16 A1):
  coordinate-bearing entries become hard placement anchors. Deferred: soft
  (tolerance-pull) anchors; Freerouting fixed-ref fencing.
- **Placement plan (#370) · SHIPPED.** `plan_placement` runs `build_pcb`'s first half
  (parse, pin binding, placer, outline fit) and returns every part's pose with its
  `source` (`constraints` / `spec` / `anchor` / `placer`) and a rule verdict, written as
  `<name>.placement.json`; no board is emitted. `check_placement_plan` re-checks an
  edited plan in a few hundred ms; `placement_plan=` on `build_pcb` / `build_project`
  emits it (byte-identical to the direct build on the four guard specs). `autoroute`
  runs a geometric placement preflight first (`placement_preflight="auto"`, the default
  since #380, does not route a pad short / clearance / hole-in-courtyard / pad off the
  board; `"warn"` reports and routes, `"refuse"` stops on any error). Measured: `design/placement_plan_370.md`. `plan_project_placement` /
  `plan_placement(build_project_options=…)` (#381) plans a `build_project` build, recipe
  anchors included. Deferred: calibrated bounds
  for the undeclared-decoupler and companion rules (#379), the reference-silk pass on a
  planned build.
- **Requirements traceability (SR-2591) · SHIPPED.** Decision recorded on the
  issue: ONE canonical JSON trace (requirement → check → evidence, stable ids)
  is the source of truth; everything else is an export. `kicad_mcp/traceability/`
  holds the format (`schema/requirements_trace-1.2.schema.json`, validated on
  every read and write), three tools sit on it — `trace_requirements`,
  `record_trace_check`, `report_requirements_trace` — and CSV / self-contained
  HTML / ReqIF 1.2 are rendered from it. A verdict is the named field of the
  tool result the caller passes (never a bare "pass"); evidence files carry the
  `path / size_bytes / sha256 / category` row of `export_fab_package`'s
  manifest and are re-hashed by the report, which lists requirements with no
  verification, checks tied to no requirement, failed and stale evidence.
  The `synthesize_design` intake is mapped INTO the format
  (`design_requirements=`), not replaced by it. Worked example on a
  solar_charger copy: `kicad_mcp/examples/requirements_trace_2591/`
  (2 verified, 2 failed — ERC and connector ESD, both real — 1 stale after a
  gerber edit, 1 uncovered). **SR-2644 follow-ups · SHIPPED:** schema 1.1
  records each check's design files and the report stales the evidence when
  the design changes (`design_changed`); ReqIF import
  (`trace_requirements(reqif_path=)`, round-trips our export and StrictDoc
  0.30.4's); `.reqifz`; `synthesize_design(trace_path=)` records its own
  mask check. **SR-2674 · SHIPPED:** JUnit XML (`formats=["junit"]`, valid
  against Jenkins' `junit-10.xsd`, read by junitparser), XLSX
  (`formats=["xlsx"]`, stdlib-only, read back equal by openpyxl), Doorstop
  input (`trace_requirements(doorstop_dir=)`, fixture written by Doorstop
  3.2). DEFERRED: an import into DOORS / Polarion / Jama (none can run
  here), and a ReqIF XSD gate in CI (OMG's notice forbids committing the
  XSD; a gate would fetch it from omg.org every run) (`LIMITATIONS.md`).
- **Electrical-safety isolation, Layer 4 (SR-751, SR-2596) · SHIPPED, with one
  DEFERRED slice.** The SR-750 domain-pair spacing feeds *forward*: domain-pair
  clearances export as Specctra per-pair `class_class` rules
  (`autorouter/isolation_dsn.py`) so Freerouting keeps the distance while it
  routes, and the routed board is gated against its own `iso_*` `.kicad_dru`
  rules — an isolation violation returns `ok: False`, `stage:
  "isolation_gate"`. `authoring/isolation_layout.py` partitions the outline
  into one region per domain separated by a **barrier corridor** of the derived
  creepage, with barrier parts pinned to straddle it, handed to `place_board`
  through the existing `.constraints.json` region mechanism. An outline that
  cannot hold the partition refuses with a **creepage-slot proposal**
  attached — reported, never applied.
  - **Three or more net-owning domains (SR-2596) · SHIPPED** — was DEFERRED
    under SR-751. Two domains stay on the 1-D split (byte-identical: a golden
    made on the pre-SR-2596 tree is compared in
    `test_isolation_partition_2596`); three or more go to
    `authoring/isolation_partition.py`, a **region tree**. The barrier graph
    (one node per domain, one edge per bridged pair) is the skeleton: a node is
    a strip, its children sit beyond it side by side, the node/child boundary
    is that pair's barrier corridor at **that pair's** creepage (5 mm
    mains/SELV and 8 mm SELV/patient on one board — the placement twin of the
    SR-702 collapse), and sibling cells are split by a separation corridor sized
    for every pair across it. Every rooting and child order is tried; the one
    spending the least creepage on boundaries no barrier bridges wins, so
    mains / SELV / patient is a chain with the 8 mm mains/patient pair not
    adjacent at all, and becomes a T only when the chain does not fit. A
    non-adjacent pair the corridors between do not already clear widens the
    intermediate strip, never a barrier corridor; every ruled pair's
    region-to-region gap is then measured, not assumed. Barriers are pinned by
    their **copper**: rotated so each declared side's pads face their own
    domain and centred so those pads land at or inside that domain's region —
    a hard pose (`lock`, `rotation_deg`) in the sidecar, which
    `plan_isolation_layout(constraints_out=…)` now writes. Measured on the
    mains / SELV / patient fixture (two wide-body barriers, 2 MOPP on both
    patient pairs), a T variant and a four-domain star: `place_board` under the
    plan, then `kicad-cli pcb drc` against the board's own six (twelve)
    per-pair `iso_*` rules — **0 violations with no `certified_barriers`
    exemption**, against 45 on the same spec placed without the floorplan.
    Refuses by name, with the reason:
    - an outline too small — one slot proposal per corridor, each stating what
      the outline can give that pair, and whether the other `axis` would fit;
    - a barrier narrower than the creepage of **its own** pair (the same
      SOIC-8 passes across a 2.5 mm corridor and is refused across an 8 mm
      one);
    - a barrier graph with a **cycle** a T-junction cannot draw — a
      chordless ring of four or more (below, SR-2609);
    - a barrier whose sides touch three domains.
  - **A barrier graph with a cycle (SR-2609) · SHIPPED** — was refused by name
    under SR-2596. `authoring/isolation_junction.py` draws a cycle as a
    **T-junction**: drop one barrier pair from the cycle, root the rest at
    the domain the other two barriers share, and the remaining two domains
    become side-by-side sibling cells beyond the hub's strip. Three regions
    meet at one point (the end of the hub's strip); each pair has its own
    arm — two node/child corridors along the stacking axis, each at its own
    pair's creepage (so the two siblings start at different distances from the
    hub), and the cut between the siblings turned into a **barrier corridor
    rotated 90°**, sized to EXACTLY its pair's creepage (not the
    every-pair-across-the-cut width a tree's separation uses, which a barrier
    might not span), its barrier oriented across it and pinned on the
    **facing stretch** — clear of the junction square and of the hub-side
    barriers' courtyards; the board is made long enough to hold it. Every
    ruled pair's region gap is measured after the cut, and a candidate that
    falls short is rejected in the search, never shipped. The search is
    general — any spanning forest, rooting and child order where every barrier
    pair left out of the tree joins two **leaf siblings side by side** — so it
    also draws a fan of 3-cycles round one hub (a four-ring with a chord
    through the hub) and a 3-cycle with pendant domains on its hub. Measured
    on mains / SELV / patient with all three pairs bridged at 5 / 4 / 8 mm
    (2 MOOP / 1 MOPP / 2 MOPP, three DIP-8 barriers), on both axes, and on the
    chorded four-ring: `place_board` under the plan, then `kicad-cli pcb drc`
    against the board's own six (ten) per-pair `iso_*` rules — **0 violations,
    no `certified_barriers` exemption**; the same triangle placed without the
    floorplan fails the gate. Two-domain output stays byte-identical (the
    SR-2596 golden) and every region-tree output is unchanged (127 tree plans
    and refusals compared as JSON against `origin/main`, zero differ).
    **Refuses by name** (`detail.reason == "barrier_graph_cycle"`,
    `detail.junction == "no_t_layout"`, `detail.chordless_rings`): a
    **chordless ring of four or more**. Two siblings of a tree are two steps
    apart, and a chordless ring's left-out barrier always joins the two ends
    of a path at least three long, so no T draws it; it needs four regions
    meeting at one point — a 2×2 cross, where the diagonal pairs meet only
    corner to corner and a straight cross forces its collinear arms to one
    width while each barrier needs its own, or a pinwheel, which is not a
    slicing floorplan. Not built: deferred until a real board needs it; the
    refusal names the ring and the two legal moves (add a chord, drop a
    barrier pair).

    Known limits: regions are axis-aligned rectangles inside the outline's
    bounding box (an L-shaped board is planned as its box); the separation
    corridor between sibling cells NO barrier bridges is still sized
    conservatively for every pair across the cut, so a star with mixed
    creepages spends more board than the minimum (a junction arm is sized to
    its own pair only, with the other pairs across it measured); and a
    certified barrier whose pads are closer than its pair's
    creepage still plans (with a warning and a slot proposal) but its pads sit
    inside the corridor, which is the slice below.
  - **DEFERRED: routing to a barrier whose own pads pre-violate the rule.**
    Measured on a real Freerouting run: an SOIC-8 optocoupler puts its pad
    rows 1.94 mm apart, so under a 2.5 mm class-to-class rule Freerouting
    leaves all four of the part's connections unrouted — it will not attach to
    a pad already inside the other domain's clearance. The DRC side has a
    principled answer (`certified_barriers=`, which records the
    component-certification exemption explicitly and keeps the violations in
    the report); the DSN side does not, because Specctra has no per-pad
    clearance exception. Today this is *diagnosed* rather than fixed:
    `result["isolation"]["pre_route"]` runs the same gate on the unrouted input
    and names the cause instead of leaving an unexplained unconnected count.
    A real fix needs either a per-barrier relaxed class or a slot under the
    package.

- **Session logging.** Every MCP tool call + result appends to a replayable
  session log.
- **Performance baseline · DONE.** `test_perf_baseline.py` times 10 offline tools
  vs `max(2 s, 3× baseline)`; snapshot `design/perf_baseline.md`.
- **Cross-platform · DONE.** Linux paths shipped (PATH-first kicad-cli/python
  resolution + AppImage fallback; stdlib PNG header parse replaced macOS `sips`).
  Windows `kicad-cli` resolution now covers the native install too:
  `find_kicad_cli` globs `Program Files\KiCad\<ver>\bin` (system) and
  `LocalAppData\Programs\KiCad\<ver>\bin` (per-user), newest version first —
  version-generic (any 10.0.x resolves through the `10.0` dir), no pin.
  Windows named-pipe IPC remains a Phase 2+ concern.
- **Firmware handoff (SR-2585) · slice 1 SHIPPED, validation is a pending
  decision.** `export_pin_map(project, format)` reads the finished pin
  assignment out of KiCad's netlist of the schematic: a per-MCU pin table
  (json/csv — net, peers, SR-385 role; power and unconnected pins listed) and a
  Zephyr board DTS / pinctrl skeleton for Nordic nRF (`NRF_PSEL`) and STM32
  (`usart1_tx_pa9` node references). The skeleton emits a line only when every
  part of it is in the schematic and marks the rest `TODO` (`firmware/`,
  `tools/firmware.py`). Not done: other RTOSes / vendor HAL pin tables. See
  LIMITATIONS "Firmware handoff".
- **Firmware handoff (SR-2597) · the Zephyr skeleton completed from the pin's
  function table SHIPPED.** `format="zephyr"` now writes a board directory
  (`<board>.dts`, `<board>-pinctrl.dtsi` on nRF, `<board>_defconfig`,
  `board.yml`, `Kconfig.<board>`) and takes the instance a net name leaves
  out from `check_pinmux`'s own verdict (`pinmux.check_mcu`): one matching
  function is derived with its evidence, two are a TODO naming both, and a
  derived pin is `ok` in `check_pinmux` by construction. A UART's far end is
  read through one series resistor / ferrite bead (`firmware/series_walk.py`,
  shared with `check_pinmux`). Pinctrl node names, include paths and SoC
  symbols are READ from a Zephyr workspace when `zephyr_base` / `$ZEPHYR_BASE`
  gives one (`firmware/zephyr_vendor.py`); nothing is vendored. Research
  (what exists upstream, licences, why the generator stays ours) is the first
  comment on SR-2597. `solar_charger`: 0 → 3 derived (I2C1 on PA9/PA10, SPI2_SCK
  on PB13); with only clocks filled in by hand the generated board builds
  `hello_world` under Zephyr 4.4.0-rc3. Not done: clocks, baud rates, console
  choice, `board.cmake`; timers / ADC / CAN nodes. See LIMITATIONS "Firmware
  handoff — the Zephyr skeleton".
- **Firmware handoff (SR-2675) · Zephyr skeleton follow-ups SHIPPED.** nRF
  `PWMn_OUTm` nets write `NRF_PSEL(PWM_OUTm, …)` + `&pwmN` (channel / instance
  limits and double claims are `check_pinmux` violations; `LED_PWM` stays
  firmware's choice); an analog net on an nRF `AINn` pin writes a SAADC
  `channel@n` with `zephyr,input-positive`. A net naming only the kind
  (`MOTOR_PWM`, `VBAT_SENSE`, `CAN_TX`) takes the instance from the pin's one
  function of that kind (`firmware/pinmux_kind.py`, shared by `check_pinmux`).
  F1's instance-less `CAN_RX` is read from the workspace. Every enabled node
  is checked against its binding's required properties (read from the
  workspace YAML); `placeholders=True` writes compiling stand-ins, and with it
  `solar_charger` and the nRF52832 fixture build `hello_world` under Zephyr
  4.4.0-rc3 unmodified. See LIMITATIONS "Firmware handoff — the Zephyr
  skeleton".
- **Firmware handoff (SR-2586) · `check_pinmux` SHIPPED.** Per MCU, each net's
  required function (read the SR-2585 way: net name, UART direction from the
  far end) against what its pin can carry; a pin that cannot, two pins
  claiming one peripheral signal, and a bus split across instances are
  violations by ref, pin and net. Data-source decision (owner, 2026-11-10):
  vendor files first, datasheet extraction as the fallback, source named per
  MCU. Shipped sources, in order: a vendor file the caller points at (ST
  `STM32_open_pin_data` XML, Zephyr `-pinctrl.dtsi`, or a
  `kicad_mcp.pin_functions/1` JSON table); the `(alternate …)` lists stock
  KiCad `MCU_ST_STM32*` symbols embed in the schematic (vendor-derived);
  Nordic's any-pin model with its exceptions; an LLM datasheet pass
  (`extraction/pin_function_extractor.py`). No vendor data set is committed.
  An MCU with no source is `unchecked` by name and an undeterminable
  requirement is `undetermined` — neither passes (`firmware/pinmux.py`,
  `firmware/pin_functions.py`). Not done: AF numbers; a built-in table for
  RP2040 / ESP32 / AVR. **SR-2617:** the datasheet pass was benched live vs ST
  open pin data (recall 1.0; serial precision 1.0 / 1.0 / 0.85 on F407 /
  L431 / L412-WLCSP36) and is now opt-in (`allow_datasheet_extraction`),
  its "can carry" `undetermined` until the JSON is reviewed; the recordings
  replay in CI (`tests/test_pin_function_bench_2617.py`). **SR-2668:** an
  extraction now drops instances the package does not bond out
  (`extraction/package_instances.py`): serial precision 1.0 on all three
  replays, recall 1.0; the owner then turned the pass ON by default
  (`allow_datasheet_extraction=False` opts out), keeping the warning and the
  reviewed-before-`ok` gate. See
  LIMITATIONS "Firmware handoff — `check_pinmux`".

## Priority note
Phases 10–13 (the "component + signal intelligence" layer) are the highest
long-term value — they unlock "agent starts from a shopping cart of parts,
produces a verified board." They're orthogonal to 1–8 rather than blocked by
them. Phases 14–16 are the board-realization layer (config → placement →
electrical-aware placement) built on top.

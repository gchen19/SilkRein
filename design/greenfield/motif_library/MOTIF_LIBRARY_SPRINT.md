# Motif-Library Sprint — completing the sch_gd motif catalog

**Branch/worktree:** `greenfield-sch-motif-library` @ `~/SilkRoute-motiflib`
(own `.venv`). Based off `greenfield-sch-motifs` (inherits the mature motif +
legibility infra). **Multi-session, heavily parallelized.** Update the STATUS line
+ append to `MOTIF_SPRINT_LOG.md` (newest last) every session.

> **STATUS (2026-06-29, session 0 — kickoff):** scaffold kit built + verified; 4
> parallel deep-research notes landed (`research/*.md`); backlog assembled (§6,
> ~30 motifs across 4 waves + a multi-unit-symbol prerequisite). No motif arcs
> launched yet — pending user review. Suggested first launch: `rc_lowpass`,
> `mosfet_low_side_switch`, `opamp_buffer`.

---

## 1. Goal

The `sch_gd` motif catalog is **thin and power/decap-centric**. Today's motifs:
`decoupler`, `oscillator`, `bypass_rail` (Tier-A Primitives) + `fb_divider`,
`indicator`, `coupled_mirror`, `comb`, `pullup`, `signal_bus`, `port_labels`
(Tier-B levers). There is **no RC/RLC filter, op-amp, discrete transistor, or
comparator/reference motif**. When a circuit isn't covered, the generic fallback
ships an illegible schematic — which is exactly the failure the *parallel*
legibility-as-fault-handling track ([[sch_gd_legibility_fault_handling_20260629]],
on `greenfield-sch-motifs`) is hardening against.

**These two tracks are complementary, not competing:** more motif coverage
*reduces how often* the fallback fires; the fallback catches the residue. This
sprint grows coverage. First wave (user-chosen): **RC/RLC filters, op-amp
topologies, discrete BJT/MOSFET stages, comparator/reference/bias**.

## 2. The extension surface (read before authoring)

Two co-existing motif mechanisms — pick the right tier per motif:

- **Tier-A `Primitive`** — `kicad_mcp/authoring/sch_gd/layer2_templates/`. A class
  with `name`, `detect(ctx)->list[Match]`, `emit(match,ctx)->LocalLayout`
  (`placed_parts {ref:(xy,rot)}`, `wires`, `labels`, `power_symbols`,
  `handled_nets`). Registered via `register(XPrimitive())` + a side-effect import
  in `layer2_templates/__init__.py`. **Wins structurally**: it overrides positions
  and claims `handled_nets`, so the generic placer/router skips them. Worked
  examples: `oscillator.py` (places + wires), `decoupler.py` (positions only).
  Use Tier-A for **self-contained sub-circuits with a canonical drawing**
  (op-amp stages, RC filters, transistor stages) — most first-wave motifs.
- **Tier-B lever** — `registry.py` `LEVERS` + `layer3_judgment/detectors.py`. A
  netlist detector + a declarative `Lever{rank,trigger,candidates,improvement,
  guard}`. **Default-OFF, selector-gated, byte-identical when not triggered**,
  wins only by *strictly improving* a serialized `(lethal,hard,soft,cosmetic)`
  lex without regressing a guarded dimension (lethal/HARD never declinable). Use
  Tier-B when the motif is a **placement/wiring policy** on top of existing parts
  rather than a self-contained block.

**Recognition is connectivity + role/value heuristics, NOT subgraph isomorphism**
(explicit design rule, `layer2_templates/__init__.py:9`). `role="filter"` already
exists in `pcb_writer.ROLE_ENUM`.

**Scoring contract — how a motif "wins":** every candidate is serialized to a
temp `.kicad_sch` and scored by the production `boundary_score`. A motif never
wins on aesthetics — only by moving a *measured* metric on the *emitted artifact*.
This is also why a half-built motif is safe: a `detect()` that returns `[]` is a
no-op and the corpus stays byte-identical.

**Symbols — there is NO symbol synthesis in code.** Parts resolve from stock
KiCad libs (`Device:R/C/L`, `Amplifier_Operational:LM358`, `Comparator:LM393`,
`Reference_Voltage:TL431`, `Device:Q_NMOS_GSD`, …) or from a hand-authored
`.kicad_sym` injected via the spec's `_lib_symbols`. **Op-amps/comparators are
multi-unit + often derived** (`(extends …)`); `symbol_lib.py` already flattens
extends and partitions per-unit pins, and there's partial multi-unit emit support
in the `opamp-multigate` worktree (`test_multiunit_emit.py`). **The existing
op-amp / buck fixtures use placeholder `Connector_Generic:Conn_01xN` symbols** —
real motifs must use real pinouts. Custom symbols, when a part isn't stock, are
authored out-of-band (`extraction/generate_part.py` datasheet→`.kicad_sym`, or by
hand) and referenced via `_lib_symbols` (precedent: `ltm4644/footprints/
LTM4644.kicad_sym`).

## 3. Orchestration — hybrid (user-chosen)

Ralph-loop here is **single-session, no native parallelism, and its
promise-based auto-stop is broken in this harness** (documented; rely on
`--max-iterations` + manual `/cancel-ralph`). So:

- **Outer parallelism = one git worktree + one background Agent per motif arc.**
  Each arc self-terminates at a PR. This is the proven pattern on this box
  (worktree-isolated agents, append-only ledger).
- **Inner loop = a bounded ralph-style iteration** *inside* an arc (when a human
  drives one arc in a session): `/ralph-loop` with `--max-iterations N`, the
  `MOTIF_SPRINT_LOG.md` as durable state, and an explicit convergence promise.
- **Shared state = `MOTIF_SPRINT_LOG.md`** (append-only, one entry per iteration)
  + the per-arc PR. The prompt an arc re-receives must be self-contained (see
  `ARC_BRIEF_TEMPLATE.md`).

### Worktree layout
```
~/SilkRoute-motiflib         greenfield-sch-motif-library   (this — integration tree)
  └─ per-arc worktrees, each own .venv:
     .claude/worktrees/motif-<name>      motif-<name>  (branched off greenfield-sch-motif-library)
```
Create an arc worktree:
```
git worktree add .claude/worktrees/motif-<name> -b motif-<name> greenfield-sch-motif-library
cd .claude/worktrees/motif-<name>/kicad_mcp && python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
```
(Each worktree needs its OWN venv — the editable finder can't be PYTHONPATH-overridden.)

### Coordination with the parallel legibility agent
The legibility track edits `detectors.py`, `registry.py LEVERS`, `glue.py` on
`greenfield-sch-motifs`. New Tier-A Primitives mostly add NEW files (low
collision); Tier-B levers touch those same shared files (high collision). **Keep
Tier-A primitives the default**; quarantine Tier-B work and merge often. Merge
cadence: pull `greenfield-sch-motifs` → `greenfield-sch-motif-library`
periodically (the placer/legibility merges have been clean); land arcs to
`greenfield-sch-motif-library`, then surface to `greenfield-sch-motifs` in a
batch when stable.

## 4. The per-arc iteration contract

One arc = one motif (or a tight family). One iteration does the **smallest
artifact-producing step**, then logs. The loop:

1. **Read** the arc's research note (`research/<family>*.md`) + `MOTIF_SPRINT_LOG.md`.
2. **Scaffold** (once): `scripts/scaffold_motif.py <name> --family <fam>` →
   compiling no-op stubs (module + registry import + test + fixture + README).
3. **Author the fixture** `spec.json` — minimal real topology, **real lib_ids**.
   Author/inject a custom `.kicad_sym` via `_lib_symbols` only if no stock symbol
   fits.
4. **Implement `detect`** — connectivity/role predicate; guard against false
   triggers on adjacent motifs (e.g. inverting-amp vs non-inverting vs buffer;
   bias divider vs the existing `fb_divider`).
5. **Implement `emit`** — canonical placement + the short legs as wires; mark
   fully-wired nets `handled`.
6. **Eyeball + score** (the inner-loop gate, ~1-3 min, contention-survivable):
   `scripts/motif_dev_gate.py <name> --compare-default` → lex + defect-overlay PNG.
   **Actually look at the PNG** (CLAUDE.md step 3). Iterate 4-6 until clean.
7. **Test** — unskip/write `tests/test_sch_gd_<name>.py` (detect fires; fixture
   lex `(0,0,*,*)`; if a lever, default-off byte-identity).
8. **Golden** — `SCH_GD_UPDATE_GOLDENS=1 pytest tests/test_golden_harness.py -k <name>`;
   review the diff.
9. **Full gate** (PR time only) — `scripts/sch_gd_gate_train.sh` (serialize these;
   the box SIGTERM-kills concurrent long trains).
10. **Log** a dated `MOTIF_SPRINT_LOG.md` entry; open the PR.

### Convergence / exit criteria (per arc)
An arc is DONE when, for its motif:
- `detect()` fires on the motif's fixture and on any real corpus instance, and
  does **not** false-trigger elsewhere (golden harness byte-identical on all
  other fixtures).
- The motif's fixture emits a clean `(0,0,*,*)` lex (no lethal/HARD) and the
  render is eyeball-legible (idiomatic drawing per the research note).
- If a Tier-B lever: **default-off byte-identical** across the corpus; on its
  target fixture it strictly improves the serialized lex.
- New unit test green; full gate train shows **no new failures** vs the
  pre-existing baseline.
- A clean **negative result is a valid exit**: if a motif proves not worth a
  Primitive (generic fallback already legible, or recognition too ambiguous),
  log the finding and close the arc.

## 5. Phase plan

- **Phase 0 — Deep research (running now).** 4 parallel agents → `research/*.md`,
  each motif specced (recognizer, idiomatic drawing, symbols, tier, fixture). →
  assemble the backlog in §6.
- **Phase 1 — Scaffold (done).** `scripts/motif_dev_gate.py` +
  `scripts/scaffold_motif.py` + this doc + the ledger + the arc brief template.
- **Phase 2 — Parallel motif arcs.** One worktree+Agent per motif. Start with the
  lowest-risk, highest-frequency motifs (RC low/high-pass, op-amp
  inverting/non-inverting/buffer) to validate the loop, then fan out.
- **Phase 3 — Integration.** Merge arcs to `greenfield-sch-motif-library`, run the
  full gate train serialized, deliberately re-baseline goldens, re-measure the
  corpus legibility floor (should drop as coverage rises — compounds with the
  legibility track), surface to `greenfield-sch-motifs`.

## 6. Motif backlog (assembled from `research/*.md`)

Full per-motif specs (recognizer, drawing, fixtures, risks) live in the four
research notes. Summary, organized into **waves** by `frequency × value ÷ risk`.
Names are the `<motif>` arg to `scaffold_motif.py`.

**Cross-cutting prerequisite — `multi_unit_symbol_emit` (do FIRST or in parallel):**
op-amps and comparators are multi-unit + derived (`extends`) symbols; one `ref`
→ multiple `PartSpec`s (per-`unit` gate + a shared V± supply unit). Partial
support exists (`symbol_catalog.py`, `opamp-multigate` worktree
`test_multiunit_emit.py`). Harden + fixture-test this before Wave 2/4 lean on it.
**Recurring rule from all four notes:** resolve pins by **net-role / pin-name /
pin-type**, NEVER hardcoded pad numbers (Device transistors use letter pads
G/S/D, B/C/E or get stood up as `Conn_01x03`; op-amp/comparator pin numbers
differ per package; `TL431`/`LM4040`/`ADR4x` have **no bare lib_id** — match a
lib_id *prefix* or value text). And: a Primitive claims only internal SIGNAL
nodes in `handled_nets` — **never GND** (leave it to the power-symbol router, per
`decoupler.py`), or `power_pin_not_driven` ERC regresses.

### Wave 1 — validate the loop (lowest risk, all-stock passives + the keystone)
| motif | family | tier | symbols | notes |
|---|---|---|---|---|
| `rc_lowpass` | RC | Primitive | `Device:R,C` | 1st-order series-R + shunt-C; the canonical starter |
| `rc_highpass` | RC | Primitive | `Device:R,C` | AC-coupling; series-C + shunt-R |
| `rc_snubber` | RC | Primitive | `Device:R,C` | series R+C across a node pair |
| `ferrite_bead_pi` | RC | Primitive | `Device:L/FerriteBead,C` | π supply filter; resolve bead lib_id via catalog |
| `mosfet_low_side_switch` | BJT/FET | Primitive | `Device:Q_NMOS`+flyback `D` | **keystone — fixture `mosfet_gate_drive` exists**; extend `lane_arbiter._detect_gate_drive_motif` for flyback awareness |

### Wave 2 — op-amp family (needs `multi_unit_symbol_emit`)
One parameterized **`OpAmpStagePrimitive`** with a topology classifier (research
note ranks 8); ship incrementally as fixtures:
| motif | tier | symbols | notes |
|---|---|---|---|
| `opamp_buffer` | Primitive | `Amplifier_Operational:LM358` | OUT→−IN; simplest classifier branch |
| `opamp_inverting` | Primitive | LM358 | **replaces the placeholder in `opamp_inverter` fixture**; W1 wire-vs-label (feedback net owned via `handled_nets`) |
| `opamp_noninverting` | Primitive | LM358 | divider on −IN, signal to +IN |
| `opamp_difference` | Primitive | LM358 | 4-R diff amp |
| `opamp_summing` | Primitive | LM358 | N input R's to −IN |
| `opamp_integrator` | Primitive | LM358 | feedback C (or C∥R) |
| `opamp_sallen_key` | Primitive | LM358 | 2nd-order active filter |
| `instrumentation_amp` | **lever** | LM358×… | 3-op-amp composite; cascade-prone → Tier-B |
> Note: emitter must **mirror the gate vertically** for the feedback-above
> convention (KiCad draws +IN-up/−IN-down by default).

### Wave 3 — discrete transistor stages
| motif | tier | symbols | notes |
|---|---|---|---|
| `mosfet_high_side_switch` | Primitive | `Q_PMOS`/`Q_NMOS`+gate R | orientation differs from low-side |
| `common_source_amp` | Primitive | `Q_NMOS`/`Q_NPN` | amp vs switch disambiguation |
| `source_follower` | Primitive | `Q_*` | OUT at source/emitter |
| `level_shifter` | Primitive | `Q_NPN`/`Q_NMOS` | |
| `current_source` | Primitive | `Q_*`+sense R | |
| `push_pull_output` | Primitive | NPN+PNP / N+P FET | totem-pole |
| `current_mirror` | **lever** | `Q_NPN_CurrentMirror` / pair | symmetry placement → reuse `coupled_mirror` `mirror="y"` |
| `back_to_back_fet_switch` | **lever** | 2×`Q_*` | reverse-protect load switch; symmetry |

### Wave 4 — comparator / reference / bias
| motif | tier | symbols | notes |
|---|---|---|---|
| `tl431_shunt_ref` | Primitive | `Reference_Voltage:TL431*` (prefix) | **discriminate from `fb_divider`**: top-net is an undriven rail, not the IC's own output; claim parts via `handled_parts` so rank-4 `pin_anchor_fb` yields |
| `hysteresis_comparator` | Primitive | `Comparator:LM393` | feedback R OUT→+IN + input divider |
| `comparator_open_drain_pullup` | **extend `pullup_column`** | LM393+pull-up | don't add a new lever |
| `bias_string` | Primitive | `Device:R` | level-set ladder; discriminate from `fb_divider` |
| `window_comparator` | Primitive | LM393 (dual) | **new multi-unit territory — early standalone test** |
| `por_rc` | Primitive | `Device:R,C` | power-on-reset RC |
| `series_vref` | — | `Reference_Voltage:LM4040*` | **DEFER** (low value) |

### Deferred / Tier-B-gated (not first-wave)
`lc_output_filter` (lever→Primitive), `pi_filter`/`t_filter`/`bandpass` (compose
from RC primitives), and the levers above (`instrumentation_amp`,
`current_mirror`, `back_to_back_fet_switch`) — these touch the shared
`registry.py`/`detectors.py` the legibility track is live on, so sequence them
*after* the Tier-A waves and merge carefully.

### Suggested first launch (3 arcs, to prove the loop end-to-end)
`rc_lowpass` (pure-passive, trivial symbols), `mosfet_low_side_switch` (keystone,
fixture exists), `opamp_buffer` (exercises the multi-unit path early). Land these,
confirm the gate + golden flow, then fan out the rest of Wave 1-2.

## 7. Risks & guardrails

- **Box contention** SIGTERM-kills long builds. Inner loop = single-fixture dev
  gate (~1-3 min); full gate train only at PR time, never concurrent with another
  session's train or any Freerouting run.
- **Golden byte-identity** is the selection lock. An always-on Primitive that
  changes a fixture's emit is a *deliberate* re-baseline (review the diff +
  justify); a no-op `detect` keeps it byte-identical until ready.
- **False triggers** are the main correctness risk — recognizers must be strict
  and complementary (don't overlap `fb_divider`/`indicator`/`coupled_mirror`).
  The golden harness catches regressions on the 17 golden fixtures.
- **Multi-unit / derived symbols** (op-amps, comparators) are the main *emission*
  risk; lean on the existing `symbol_catalog`/`opamp-multigate` work and add
  fixtures with real pinouts.
- **Don't edit product files while the gate train runs** (scaffold/determinism
  tests spawn fresh interpreters off the live tree). Don't wrap the train in
  `timeout`.

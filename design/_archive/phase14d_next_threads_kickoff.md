# Phase 14d kickoff — board config breadth + controlled-impedance + net-class rules

**Start here next session.** Branch `phase-14-board-bringup` (PR SR-25). Prereq
reading: `memory/project_phase14c_routing_channels_20260602.md` (Tracks 1+2,
the oracle, the routability findings) + `memory/project_phase14_board_bringup_20260602.md`
(14a/b) + `memory/reference_kicad_bundled_python_dsn.md` (env + durable JRE) +
the approved plan `~/.claude/plans/floating-cooking-umbrella.md` (§"V1 vs
research extension").

## Where we are (end of session 2026-06-02)

Phase 14 is built out through the place→route→DRC oracle:

- **14a** — board config: `BoardSpec` + fab profiles + 2/4-layer stackup +
  mounting holes + design rules. (`1b5ec69`)
- **14b** — deterministic board placer: connectors→edges, subsystem clusters,
  decoupler-snap, signal-flow order, courtyard-legalize, multi-row wrap.
- **14c Track 1** — design-rule-tied routing channels (`routing_channel_mm`,
  per-side margin = `clearance + track/2`); kills dense courtyard overlaps;
  oracle-validated. (`f54e272`, PUSHED)
- **14c Track 2** — opt-in Pass G hill-climb refine (`refine=True`), in-process
  `BoardScore` faithful (linear emitter); HPWL −17%/−12% while preserving the
  min cross-net pad gap so the board stays routable. (`a970db0`, PUSHED)

All board features default off / absent ⇒ byte-identical canary holds. The
place→route→DRC loop works end-to-end on this box (see env below).

**Two findings worth carrying forward (from 14c):**
1. The place→route→DRC oracle is real but **Freerouting routing is
   non-deterministic** — validate routability across a few runs, not one.
2. **HPWL is a treacherous board objective**: minimizing it compresses the
   board and erodes routability. The metric that predicts routability is the
   **minimum cross-net pad gap**, not courtyard overlap. Any new placement
   objective must guard it.

## The three remaining threads (largely independent — pick any; recommended
order **B → A → C**, by tractability × value)

---

### Thread A — 6-layer + custom outline shapes ✅ DONE (2026-06-02, `cd8d915`)

**Status:** built + tested + committed. **6-layer:** verified copper ordinals
F=0/In1=4/In2=6/**In3=8/In4=10**/B=2 read back from a REAL pcbnew 10.0.0 board
(saved as `tests/datasets/kicad10_layer_reference/` which pins them);
`_emit_layers(6)`, `_stackup_6layer`, `jlcpcb_6layer` profile, generic→(2,4,6),
`_V1_SUPPORTED_LAYERS=(2,4,6)`. DRC-clean, stackup round-trips, works with CI.
**Polygon:** `BoardSpec.outline_polygon` + `_emit_edge_cuts_poly` (gr_poly on
Edge.Cuts), bbox=AABB coarse gate (placer untouched — convex/rounded-rect V1,
documented), `point_in_polygon` helper. DRC-clean, STEP-exports,
rendered+eyeballed hexagon+L-shape. NEW `tests/test_board_6layer_outline.py`
(14). Default-off byte-identical. **NOT pushed.**

**Goal:** an agent can spec a 6-layer board and a non-rectangular outline.

**A1. 6-layer layer table + stackup.**
- `board_spec.py:_V1_SUPPORTED_LAYERS = (2, 4)` and `BoardSpec.layers` doc say
  "6 deferred". `pcb_writer.py:_emit_layers` handles 2 (verbatim `_LAYER_BLOCK`)
  and 4 (inserts `(4 "In1.Cu")(6 "In2.Cu")`, B.Cu stays 2) and **raises** for 6.
- **⚠ Ground truth gap:** solar_charger is the only in-tree multilayer reference
  and it is **4-layer** — the KiCad-10 (`v20241229`) ordinals for In3.Cu/In4.Cu
  are **NOT known/verified**. The 4-layer scheme (F=0, In1=4, In2=6, B=2) is NOT
  the newer F=0/In1=1/…/B=31 scheme. **Do not guess.** Generate a real
  KiCad-10 6-layer board first: open KiCad, File→New 6-layer PCB (or
  `kicad-cli`/pcbnew), export, and read its `(layers …)` ordinals + `(stackup)`
  block. Anchor `_emit_layers(6)` and a 6-layer default stackup on THAT, exactly
  as 14a anchored 4-layer on solar_charger.
- Add a `jlcpcb_6layer` (or generic) fab profile + `default_stackups[6]`.
  Extend `_V1_SUPPORTED_LAYERS` and the fab `supported_layers`.

**A2. Custom (polygon) outline.**
- Today: `_emit_edge_cuts_rect` / `_emit_edge_cuts_explicit` emit a single
  `(gr_rect …)`. `BoardSpec.size_mm` gives a rect only.
- Add `BoardSpec.outline_polygon: list[(x,y)] | None` (or a `shape` enum:
  rect / rounded-rect / polygon) and `_emit_edge_cuts_poly` emitting
  `(gr_poly (pts (xy …)…) (layer "Edge.Cuts") (width 0.1))`.
- **⚠ Placer + scorer are AABB-based.** `board_score.score_board`'s off-board
  tier checks each courtyard AABB against an `(x0,y0,x1,y1)` outline rect, and
  the placer sizes a rect arena. A true polygon outline needs a point-in-polygon
  / courtyard-inside-polygon test, and the placer's arena/legalize math to
  respect it. V1 cut: support **rounded-rect + simple convex polygon**, keep the
  scorer's bounding rect as a coarse gate, and add a polygon-containment refine.
  Document the convex-only limitation.

**Verification:** 6-layer board → `kicad-cli pcb drc` rc 0, no `invalid_layer`;
layer table contains the verified In1–In4 ordinals; stackup round-trips through
`impedance.parse_stackup` (≥6 copper). Polygon outline → no `invalid_outline`;
STEP/GLB export succeeds; placed parts inside the polygon.

**Files:** `board_spec.py` (`_V1_SUPPORTED_LAYERS`, profiles, `default_stackups[6]`,
`outline_polygon`/`shape`), `pcb_writer.py` (`_emit_layers`, `_emit_edge_cuts_poly`,
`_INNER_*` ordinals), `pcb/board_score.py` + `pcb/board_placer.py` (polygon arena),
NEW 6-layer reference board under `tests/datasets/`.

---

### Thread B — controlled-impedance auto-stackup ✅ DONE (2026-06-02, uncommitted)

**Status:** built + tested, NOT committed. `solve_height_for_z0` added to
`impedance.py`; `solve_impedance_stackup` in `board_spec.py` (outer→microstrip /
interior→stripline, **total thickness preserved by absorbing the delta into the
thickest non-targeted dielectric**, deep-copies the SHARED profile default so it
isn't poisoned); `resolve_stackup` honors targets; `build_pcb` emits the solved
stackup + attaches `result["controlled_impedance"]`. Oracle (NEW
`tests/test_controlled_impedance.py`, 19 tests): emit → `parse_stackup` →
`layer_geometry` → `microstrip_z0` lands EXACTLY on target. Gate 122✓.
Findings: out-of-range is the LOW side (12Ω/0.1mm → sub-30µm dielectric, not the
high side — height grows like ln Z0); conflict = first-writer-wins + flagged.
Default-off byte-identical. See `memory/project_phase14d_controlled_impedance_20260602.md`.

**Goal:** `controlled_impedance=True` + `impedance_targets=[{net, z0, kind}]`
emits a stackup whose dielectric heights make the named nets hit their Z0 — the
thing only hand-authored boards could do before. Self-contained, closes a loop
with the existing solver, clean test oracle.

**B1. The missing solver.** `analysis/impedance.py` has `microstrip_z0`,
`stripline_z0`, `differential_z0_*`, and `solve_width_for_z0(target, height, …)`
(back-solves *width* given height) + `parse_stackup` + `layer_geometry`. It does
**NOT** have a height back-solver. Add `solve_height_for_z0(target_ohm,
width_mm, thickness_mm, eps_r, kind="microstrip") -> height_mm` — a bisection
mirroring `solve_width_for_z0` but solving for the dielectric height (Z0
increases with height, monotonic ⇒ bisection is valid).

**B2. Wire it in.** `BoardSpec.controlled_impedance` + `impedance_targets` exist
but are "validated-but-unused in V1" (`board_spec.py:113`). When set: for each
target, pull the trace width from the resolved design rules (or the target), the
copper thickness + εr from the stackup, back-solve the dielectric height for the
signal-layer→reference-plane gap, and write that height into the emitted
`(stackup)` dielectric. Keep total board thickness sane (rescale other
dielectrics, or warn if the target forces an out-of-range height).

**B3. Close the loop (the oracle).** Emit the board → `impedance.parse_stackup`
→ `layer_geometry` for the target layer → `microstrip_z0`/`stripline_z0` with the
target net's actual routed width → assert it lands within tolerance (±5–10%) of
the requested Z0. This is the real-emit-real-measure discipline, board-side.

**Gotchas:** `parse_stackup` keys dielectric on a present `epsilon_r` — every
emitted dielectric must carry it (already true). `validate_against_fab` already
checks `controlled_impedance` support against the profile — only the
`jlcpcb_4layer` profile advertises it; gate B on a CI-capable profile.

**Files:** `analysis/impedance.py` (`solve_height_for_z0`), `board_spec.py`
(`resolve_stackup` honoring `impedance_targets`), `pcb_writer.py`
(`_emit_setup_with_stackup` consuming the solved heights), NEW
`tests/test_controlled_impedance.py`.

---

### Thread C — full `derive_layout_rules` net-class integration ✅ DONE (2026-06-02, `da6b137`)

**Status:** built + tested + committed. **The "structural blocker" dissolved on
inspection:** the net-class ladder in `derive_layout_rules` reads ONLY
name-derived tags (`kind`/`signal_class`/`diff_partner`/`voltage`), and
`annotate()` derives all of those from net NAMES — so **no pin-function metadata
is needed** to classify an authored spec. The bridge is thin: rebuild the
NetGraph from the spec and reuse the existing tested classifier. NEW
`authoring/circuit_to_netgraph.py` (`circuit_to_netgraph` + `derive_circuit_layout_rules`);
`_board_net_settings` keeps the Default class first (fab geometry) and appends
the derived Power/Ground/HighCurrent/DiffPair classes + `netclass_patterns`.
Board-gated → board-less stays byte-identical. Verified USB pair→DiffPair_USB,
+5V→HighCurrent_Power, +3V3→Power, GND→Ground; DRC clean; deterministic. NEW
`tests/test_netclass_integration.py` (10). Pin-level passes (switcher keepouts,
power-pin inference) stay extractor-only (option-1 V1). **NOT pushed.**

**Goal:** the emitted `.kicad_pro` carries per-net-class rules (power, ground,
diff-pair, high-current) derived from the topology, not just the single Default
class 14a emits.

**The structural blocker (verified):** `analysis/layout_rules.py:derive_layout_rules
(graph: NetGraph)` + `derive_layout_rules_with_keepouts` already exist and
produce a `LayoutRulesPatch` of `NetClassDefinition`s (each with `to_kicad_dict`).
But `NetGraph.from_describe` needs nodes carrying `pinfunction`/`pintype`
(`graph.py:56`), and **`pcb_writer.describe_circuit` emits bare `[ref, pad]`
nodes** (`pcb_writer.py:~1088`, `"nodes": [list(node) …]`) with no pin function.
Authored `CircuitSpec`/`PartSpec` don't carry pin-function metadata either (the
emitter hardcodes `(pintype "passive")` per pad). So `derive_layout_rules` can't
classify nets on authored specs — only extractor-sourced specs (which DO have
pin functions) could feed it today.

**The bridge to build (this is the work):** a `CircuitSpec → NetGraph` adapter
that surfaces pin functions. Options, easiest→hardest:
1. **Heuristic from net names + roles**: classify nets by name (`GND`/`VBUS`/
   `3V3` → power/ground; `*_P`/`*_N` or `USB_D±` → diff-pair) and part roles —
   no pin metadata needed. Gets 80% of the value cheaply. **Recommended V1.**
2. **Catalog pin functions**: look up each pad's function from the footprint /
   symbol catalog and thread it into `describe_circuit`'s nodes, then
   `NetGraph.from_describe` works unchanged.
3. **Spec-level pin metadata**: add optional `pinfunction` to `PartSpec` pads.

Then in `build_project` (`authoring/__init__.py`), when `circuit.board` is
present, run `derive_layout_rules(bridge(circuit))`, merge its classes with the
14a Default class (both use `to_kicad_dict`), and pass as `net_settings` to
`build_pro`. **Keep default-off / additive** — no board ⇒ no extra classes ⇒
byte-identical.

**⚠ Note:** `derive_layout_rules` / `derive_switcher_keepouts` /
`SwitcherKeepout` are re-exported from `kicad_mcp.analysis` — a full-gate run
this session stripped those re-exports as a test side-effect (restored to HEAD).
If they go missing again, that's the same pollution, not your change.

**Verification:** an authored spec with a `USB_D+/USB_D-` pair and power rails →
emitted `.kicad_pro` carries a diff-pair class + power class with the right
geometry; autoroute honors them; byte-identical when no board / no classifiable
nets.

**Files:** NEW `authoring/circuit_to_netgraph.py` (the bridge),
`authoring/__init__.py` (`build_project` net_settings merge), maybe
`pcb_writer.py:describe_circuit` (thread pin functions if going option 2).

---

## Environment setup (CRITICAL — re-establish each session)

The place→route→DRC oracle needs three env vars (none persisted; the `/tmp` JRE
vanishes on reboot — a durable Java 25 is now installed):
```
export KICAD_BUNDLED_PYTHON=~/.local/opt/AppDir/bin/python3.11
export FREEROUTING_JAR=~/.local/share/kicad/10.0/3rdparty/plugins/app_freerouting_kicad-plugin/jar/freerouting-2.2.4.jar
export FREEROUTING_JAVA=~/.local/opt/jdk25/bin/java   # DURABLE (was /tmp, gone on reboot)
```
Run the gate from `kicad_mcp/` with `.venv/bin/python -m pytest`. The freerouting
e2e tests are `@pytest.mark.freerouting` (skipped by default; the backend now
rejects Java < the jar's requirement so they skip cleanly without the JRE).
Smoke harnesses: gitignored `kicad_mcp/scratch/route_probe.py`
(`python scratch/route_probe.py buck [refine]` places → routes → reports DRC).

## Gotchas carried from 14c
- **place→route is SLOW (~15–30s) + non-deterministic.** Never inside an inner
  loop; in-process `BoardScore` for search, real route only on the final
  candidate, across a few runs.
- **25-ish full-suite failures are PRE-EXISTING/env** (hierarchical auto-split
  rename; solar_charger sch_gd baselines that pass only on `sch-gd-placement-wip`;
  `dsn_export` needs `KICAD_BUNDLED_PYTHON`; `freecad` needs FreeCAD;
  `test_audit_placement_optimization[branching_signal]` is an order-dependent
  flake). Prove new failures via stash/checkout against HEAD, like 14c did.
- **Determinism:** keep the cascade + seeded hill-climb deterministic; the
  byte-identical canary + `test_deterministic` must stay green.
- **Render + eyeball** every board change (repo cardinal rule) — date-stamp the
  `renders/phase14/<label>-YYYY-MM-DD/` folder.

## Critical files (index)
- `kicad_mcp/authoring/board_spec.py` — layers/profiles/stackup/rules; CI fields.
- `kicad_mcp/authoring/pcb_writer.py` — `_emit_layers`/`_emit_setup_with_stackup`/
  `_emit_edge_cuts_*`/`describe_circuit`.
- `kicad_mcp/analysis/impedance.py` — Z0 solvers (add `solve_height_for_z0`).
- `kicad_mcp/analysis/layout_rules.py` — `derive_layout_rules` + `NetClassDefinition`.
- `kicad_mcp/analysis/graph.py` — `NetGraph.from_describe` (needs pinfunction).
- `kicad_mcp/authoring/__init__.py` — `build_project` net_settings wiring.
- `solar_charger/solar_charger.kicad_pcb` — 4-layer ordinal/stackup reference
  (NOT a 6-layer reference — generate one for Thread A).

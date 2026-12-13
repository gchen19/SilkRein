# Greenfield: constructive, composition-first schematic generation

**Started 2026-06-17.** Branch `sch-gd-streamline-phase0`. Posture: **learning
experiment** — prototypes are disposable; the deliverable is an evidence-backed
architecture recommendation plus a few working demos measured against the hand
refs. We are NOT rewriting `sch_gd` yet. **Do not edit `sch_gd` product files.**
All prototype code lives under `experiments/greenfield_sch/`; all renders under
`experiments/greenfield_sch/renders/<YYYYMMDD-HHMMSS>-<label>/`.

This doc is the loop's spec. Read it + `CONCLUSIONS.md` at the start of every
iteration. Append findings to `CONCLUSIONS.md`; update the backlog here.

---

## Why we are doing this (the diagnosis)

`sch_gd` is **greedy local search against an incomplete, hand-tuned proxy, using
a growing library of special-case levers.** Three failure modes compound and
produce the regression treadmill (each iteration fixes one fixture, reopens
another):

1. **The proxy is blind by design.** The gate scores a *subset* of detectors
   (`net_merge`, `wire_over_pin_stub`, `wire_body_lethal` + HARD tier). The
   defects you actually see in the PNG — `glyph_pierce`, `pin_text_pile`,
   `annotation_stack`, wire-through-own-power-body — are "diag-only," NOT gated.
   So the optimizer hill-climbs a number that reads "clean" while the render is
   unreadable. Promoting a blind detector into the gate adds a constraint that
   conflicts with existing levers → fresh regressions. (Documented "proxy-trust
   miss," twice.)

2. **Reactive repair can't reach patterns it doesn't represent.** Parts are
   placed by a force-directed spring solver, *then* nudged to fix collisions.
   The good hand-ref layouts aren't nudged-random equilibria — they're *drawn
   from known patterns* (decap against its pin, GND triangle outboard; one cap
   per side of a QFN at the right rotation). Greedy nudging from a random start
   can't reliably arrive at a motif it has no representation of.

3. **Lever sprawl is N² interactions.** Every fixture defect spawns an opt-in
   lever (`decap_anchor`, `align_decaps`, `pin_anchor`, `coupled_mirror`,
   `power_avoid_wires`, `lane_pairing`, `decap_power_hop`, …). They interact
   ("fixes four_sided, cascades to i2c/same_net"). The new JSON wire-forcing is
   just the newest lever; "escalate to termination resistors, op-amp passives,
   …" is the treadmill announcing itself.

And we've worked at the wrong altitude: real schematics are subsystems across
pages with global/local/hierarchical nets. `sch_gd` literally `raise`s on
multi-sheet input (`authoring/__init__.py:857`). Spreading parts across pages
dissolves the very density that produces the pierces.

## The reframe we are testing

**Constructive, composition-first generation.** Move the intelligence from a
post-hoc scorer into (a) a **composition grammar** that decomposes a design into
subsystems, places them on a sheet/page floorplan (signal flow L→R, power
top/bottom), and routes inter-subsystem nets as labels / global / hierarchical;
and (b) a vocabulary of parameterized, pre-verified **motifs** that emit
complete legible sub-drawings (placement + wires + power symbols together),
clean by construction. The detectors stop being the objective of a search and
become **verifiers / regression tests of the templates** — a template that ever
emits a pierce is one bug fixed once, not a lever added forever.

Lead from the outer grammar (composition-first); build motifs as the building
blocks it needs.

---

## Measurement protocol (NON-NEGOTIABLE — this is how we avoid the proxy trap)

For every prototype output, run ALL of these and record in `CONCLUSIONS.md`.
Never declare an output "clean / close to the hand ref" off the production lex
alone (the twice-burned miss).

1. **Emit** a real `.kicad_sch` from the prototype's geometry.
2. **Diagnose with EVERY detector on** —
   `sch_gd.verification.corpus_render.diagnose(sch_path, spec)` returns
   `{lex, violations}` with `detect_overlay_short / annotation_stack /
   pin_text_pile / glyph_pierce` all True. This is the honest superset. Count
   defects by `tier:kind`.
3. **Render** the prototype PNG via `rendering.render_schematic`. **Render the
   matching `hand_wired.kicad_sch` once** (cache it) as the reference PNG.
4. **Eyeball — actually `Read` both PNGs** and compare. The loop runner is a
   vision-capable model; open the images and report concrete visual deltas
   (cram, pile-ups, value-on-body, wire-through-body, power-glyph orientation,
   does the structure match the hand ref's motifs). The PNG comparison is the
   ground truth; the diag.json is the quantitative backstop.
5. **ELECTRICAL GATE — MANDATORY for EVERY output (added 2026-06-17 after a
   connectivity-gap catch).** Run `harness.electrical(sch, spec, out, name)`:
   builds a `.kicad_pro`, runs `kicad-cli sch erc`, and checks netlist-equivalence
   (partition) vs the spec. The geometric diag is BLIND to connectivity — a wire
   0.05mm off a pin, or a rotation-sign bug that swaps a cap's pins, renders
   identically and scores diag-clean but does NOT bond / shorts the rail. Require:
   0 `endpoint_off_grid`, 0 `unconnected_wire_endpoint`, 0 real bridge/merge
   (`multiple_net_names` or a cross-net `pin_to_pin`), netlist partition == spec.
   `pin_not_connected` on genuinely-floating pins and benign symbol-pin-type
   `pin_to_pin` (PWR_FLAG / same-net) are reported, not failed. **Parts MUST be
   snapped to the 1.27mm grid before wires are computed** (`snap_parts_to_grid`).

A prototype "passes" a fixture only when: diag defects ≤ the hand ref's on every
kind that matters AND `harness.electrical().ok` is True AND the eyeball says it
reads like the hand ref's structure. Geometry alone is insufficient. Record the
hand ref's own diag numbers first as the target (hand refs are validated
electrically clean; they are the ceiling we accept).

---

## Corpus (fixed — do not expand without a recorded reason)

Four hand-ref fixtures (ground truth) + one multi-sheet composition case.
Specs under `kicad_mcp/tests/datasets/`.

| # | Fixture | Path | What it forces |
|---|---|---|---|
| 1 | `four_sided_chip` | `hand_authored_references/four_sided_chip/` | Motif unit test: per-side decoupling + rotation (GND triangle outboard). The fixture the treadmill keeps failing. |
| 2 | `regulator_with_fb_and_indicator` | `hand_authored_references/regulator_with_fb_and_indicator/` | Multi-group composition within one IC: cap fan + FB-divider motif + PG indicator competing for an edge. |
| 3 | `dual_ldo_power_tree` | `hand_authored_references/dual_ldo_power_tree/` | Multi-cluster handoff: a net leaves one cluster as a port and re-enters another. Canonical two-subsystem composition. |
| 4 | `bq25622_charger` | `hand_authored_references/bq25622_charger/` | Real primary case: asymmetric body, multi-side decoupling, LED sub-cluster, I²C pullups. The integration test. |
| 5 | `multi_sheet_power_rail` | `cross_sheet/multi_sheet_power_rail.spec.json` | Higher-order: 3 sheets sharing a power rail. No gold — bar is ERC-clean + detector-clean + eyeball. Forces global-net + hierarchical composition. |

Each hand-ref ships `spec.json` (source circuit, parts+nets, `_lib_symbols`) and
`hand_wired.kicad_sch` (the gold). Load via
`sch_gd.verification.golden.load_spec(fx)` for the registered ones, or read the
`spec.json` directly. `four_sided_chip/spec.json` shows the shape: each cap
carries a `decouples: "U1.3"` hint and a `purpose` string — the *connectivity
intent* a constructive generator should consume instead of forced wires.

---

## Hypothesis backlog (ordered; falsifiable; the loop works the top open one)

Mark each DONE/REFUTED/PARTIAL in this file and write the evidence in
`CONCLUSIONS.md`. Reorder if a finding changes priorities.

- **H0 — harness up. ✅ DONE (2026-06-17).** `experiments/greenfield_sch/
  harness.py` proven end-to-end on four_sided_chip; loop CAN Read+compare PNGs.
  Emitter decision: **reuse `sch_gd/serialize.py:serialize()`** (geometry→file).
  KEY FINDING: gold has MORE total diag defects than sch_gd (55 vs 39) yet reads
  far cleaner — the 44 `pin_text_over_pin_text` are synthetic-symbol noise BOTH
  share. **Measure per-kind vs the gold, on kinds the gold scores 0 (HARD pierces,
  wire_through_body, body_overlap, overlay shorts) + the eyeball. Never total
  count, never the lex.** (full entry in CONCLUSIONS.md)
- **H1 — motif is clean-by-construction. ✅ SHOWN geometrically AND electrically.**
  Grid-native `decouple_grid` (+ `snap_parts_to_grid`) is clean on every matter-kind
  AND passes the electrical gate (ERC 0 + netlist==spec) on a synthetic 2-pin IC
  (fully ERC-clean) and a real 18-pin BQ25622 (connectivity correct; benign pin-type
  warnings only), with a passing negative control. EARLIER GAP (now fixed): the
  original `decouple_pin_v2` was GEOMETRY-only — off-grid wires that didn't bond, and
  a rotation-sign bug that swapped VCC/GND and shorted the rail. Fix: snap to grid +
  query actual pin positions + stub the VCC glyph off the cap pin (clears neighbours).
  ⭐ four_sided's full-fixture lethals are COMPOSITION (perimeter packing) ⇒ H2.
  Residual (placement polish, deferred to placer): glyph-vs-value-text spacing on
  dense ICs.
- **H2 — composition-first dissolves density. ✅ RESOLVED (refuted→reframed), 2 fixtures.**
  Strong form REFUTED: inter-cluster separation is ALREADY done by sch_gd's layer3
  grouping (dual_ldo → 2 boxes; bq is genuinely 1 subsystem). The real density gap
  is **INTRA-cluster functional-motif placement** — sch_gd scatters groups (bq's LED
  indicator flung ~80mm from its pin; 2 overlay-short lethals), the gold places each
  motif beside its pins datasheet-style. ⇒ Architecture: KEEP grouping, REPLACE the
  intra-cluster force-directed placement+reactive-routing with constructive motifs +
  a per-IC PERIMETER PLACER. The treadmill lives in the intra-cluster layer.
  (evidence in CONCLUSIONS.md)
- **H3 — higher-order grammar works. ✅ SHOWN.** multi_sheet_power_rail emits via the
  EXISTING `sch/hierarchy.py` path (sch_gd raises): root + 3 sub-sheets, shared rails
  bind across sheets via POWER SYMBOLS (correct net-scope rule), unused pins NC,
  ERC-clean except minor endpoint_off_grid. The higher-order machinery (partition,
  net-scope, root references) is largely solved; it's just GATED OUT of sch_gd. The
  unsolved part is again intra-cluster layout. ⇒ Architecture: route multi-sheet
  through the existing hierarchy path + apply constructive motifs per sub-sheet.
  (evidence in CONCLUSIONS.md). Gaps: off-grid snap on multi-sheet path; root SIGNAL
  floorplan + sheet pins (untested here — power-only fixture).
- **H4 — connectivity-intent replaces wire-forcing. ✅ SHOWN.** The spec already
  carries intent (`decouples:"U1.3"`) and every motif CONSUMES a pin reference, not
  forced wires. Defined the intent vocabulary (decouples / pullup_on / terminates /
  current_limit_on / indicator_on / feedback / filter_on), each token → one motif. The
  feared escalation (decap→termination R→current-limit R→opamp passives) becomes
  ADDING MOTIFS TO A LIBRARY (bounded), not per-component wire-forcing (unbounded N²
  lever sprawl). (evidence in CONCLUSIONS.md)
- **H5 — synthesis. ✅ DONE.** `design/greenfield/RECOMMENDATION.md` written:
  4-stage pipeline (reuse grouping + net-scope + emit/detectors; replace ONLY the
  intra-cluster placement/routing with motifs + intent-selection + a perimeter
  placer; detectors become regression gates, not a search target). Honest caveat:
  the perimeter placer (multi-motif packing) is the open build, best done via
  hand-ref transcription. Multi-sheet routes through the existing hierarchy path.

## Iteration contract (what one ralph step does)

1. Read this doc's backlog + `CONCLUSIONS.md`. Pick the **top open hypothesis**.
2. Do the **smallest** prototype step that produces new evidence for it
   (one motif, one fixture, one composition rule — not a framework).
3. Run the **full measurement protocol** (emit → diagnose-all → render →
   Read both PNGs → ERC if multi-sheet).
4. Append a **dated entry** to `CONCLUSIONS.md`: hypothesis, what was built
   (path), diag numbers vs hand ref, the visual comparison verdict, and a
   one-line conclusion (does the evidence support/refute the hypothesis).
5. Update the backlog status here. If a hypothesis is settled, advance.
6. Keep prototype code in `experiments/greenfield_sch/`. Do NOT touch `sch_gd`
   product files or run the gate-train. Do NOT commit unless explicitly told.

## Convergence / exit criteria

Stop the loop when **all of**: H1 shown (motif clean-by-construction beats the
lever output on ≥2 fixtures), H2 shown or refuted on ≥2 multi-cluster fixtures,
H3 shown or refuted on the multi-sheet case, and H5 written. The exit artifact
is the H5 recommendation in `CONCLUSIONS.md` + a short `RECOMMENDATION.md`.
If evidence refutes the constructive reframe, say so plainly — a clean negative
result is a valid exit.

## Guardrails

- Sandbox only (`experiments/greenfield_sch/`). Never edit `sch_gd` product
  files. Never run `sch_gd_gate_train.sh`.
- Date-stamp every render folder (CLAUDE.md rule).
- Never call an output "clean / close to hand ref" off the lex tuple — run the
  full diag + open the PNGs (the twice-burned rule).
- Disposable prototypes: prefer the smallest script that yields evidence over a
  reusable framework. We are learning, not shipping.

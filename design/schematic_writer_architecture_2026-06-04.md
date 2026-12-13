# The schematic writer — architecture & how it works (2026-06-04)

A current, code-grounded map of how `kicad_mcp` turns a JSON circuit spec into a
legible, ERC-clean `.kicad_sch`. Written for review + next-step planning. All
paths are relative to `kicad_mcp/kicad_mcp/`; line numbers are as of
`sch-gd-placement-wip` HEAD `7ddf53b`.

Companion docs: `design/architecture_schematic_pipeline.md` (the older
`sch_writer` cluster path), `PHASES.md` (phase rationale), `LIMITATIONS.md`
(format-version + pin-convention quirks), `CLAUDE.md` (the authoring loop).

---

## 0. The authoring loop (the contract)

Per `CLAUDE.md`, every spec→project emission runs three steps, in order, every
time — this is the loop the whole writer is built to serve:

1. **`build_project(spec, out_dir, name)`** → `.kicad_pro` + `.kicad_sch` +
   `.kicad_pcb` + a sidecar `<name>.kicad_mcp.lock.json` (records last-emitted
   positions; the edit-preservation contract — don't delete it casually).
2. **`kicad-cli sch erc` + `kicad-cli pcb drc`** — structured validation. Zero
   errors is the floor.
3. **`render_schematic(sch, png)` and actually look at the image.** ERC-clean ≠
   legible. This aesthetic feedback loop is the only thing that catches layout
   regressions (upside-down dividers, wires through bodies, label overlap).

Everything below exists to make step 3 come out right while keeping steps 1–2
green.

---

## 1. Two coexisting pipelines

There are **two** schematic emitters in the tree. Know which one you're in.

### A. Legacy cluster path — `authoring/sch_writer.py::build_sch`
The original Phase-4 emitter (documented in
`design/architecture_schematic_pipeline.md`). Force-directed placement +
per-net trace routing + smart labels, with a cluster/umbrella architecture. It
owns the **solar_charger** integration testbed and is what the full
`build_project` bundle has historically used. Still live; the oscillator
template (`sch/oscillator_template.py`) is shared with it (`sch_writer.py:1747`).

### B. Layered R&D path — `authoring/sch_gd/` (`run_on_spec`)
The newer, **layered** pipeline where essentially all current work happens
(Findings A/B/C this cycle). Entry point `sch_gd/glue.py::run_on_spec`
(`glue.py:2877`); thin public face `sch_gd/pipeline.py::generate`. It runs the
hand-authored-reference **corpus** (8 fixtures under
`tests/datasets/hand_authored_references/`) and is where the scoring/gating
model lives. The rest of this document is about path B.

> The two paths share `sch/` emit primitives, `sch/oscillator_template.py`, and
> the symbol catalog. A "Geometry-native pipeline that drops the catalog
> dependency" is noted as future work in `pipeline.py`.

---

## 2. sch_gd layered architecture

```
spec(JSON) ─▶ run_on_spec ─▶ RunResult{geometry, parts, catalog, score, …}
                  │                         │
            (glue._run_once)          serialize_to_file ─▶ .kicad_sch
                  │
   L3 judgment ─ L2 templates ─ L1 geometry ─ L0 invariants/score
```

### The IR — `sch_gd/ir.py`
The emitter's internal geometry, independent of KiCad S-expr:
- `Geometry` (`ir.py:205`): `wires: list[WireSeg]`, `power_symbols:
  list[PowerSym]`, `labels: list[LabelGlyph]`, `no_connects`, `part_poses`.
- `WireSeg` (`ir.py:158`): `(a, b, net)`. **Net is an in-memory scoring
  annotation only — KiCad `(wire …)` carries no net; connectivity is by
  coordinate.** (This subtlety is load-bearing — see §7.)
- `PowerSym` (`ir.py:172`): a power glyph at a pin, with `outward`, `sym_at`,
  and a `stub` polyline (pin→glyph). **Stubs are NOT in `geometry.wires`** —
  they live on the PowerSym. (This is why `dedup_collinear` can't see
  wire-vs-stub overlaps — Finding C slice 2b.)
- `LabelGlyph` (`ir.py:165`): a net label at a pin.

### The layers (directories under `sch_gd/`)
- **L0 `layer0_invariants/`** — the binary correctness gate. `invariants.py`
  splits `BoundaryScore` into hard invariants (LETHAL+HARD) vs taste
  (SOFT+COSMETIC → `legibility.py`); `gate.py` answers pass/fail. *Pure, no
  geometry.* ("This is broken" vs "this is tighter" — the seam the old
  `(lex, HPWL)` accept key fused.)
- **L1 `layer1_geometry/`** — the geometric actors: `placement.py` (force
  solver), `routing.py` (per-net orthogonal router), `wire_label.py`
  (`classify_net`: wire vs label vs power glyph), `wire_cleanup.py`
  (orthogonalize, `dedup_collinear`, uncross), `wire_hygiene.py` (the
  exemption-free "eyes" detectors), `legibility_refine.py`,
  `power_glyph_refine.py`.
- **L2 `layer2_templates/`** — idiomatic sub-circuit motifs the general
  placer/router can't reconstruct: `oscillator.py` (crystal + load caps),
  `bypass_rail.py` (gold cap-row banks), `decoupler.py`, behind the
  `primitive.py` `Primitive` protocol.
- **L3 `layer3_judgment/`** — `grouping.py`: subsystem clustering + signal-flow
  intent (the Step-8 plan).

### The orchestration order — `glue.py::_run_once` (`glue.py:1194`)
`_run_once` is the single-candidate primitive: one deterministic pass with
exactly the levers passed. Execution order (NOT layer order — see the stage
comments in `glue.py`):

| Stage | glue.py | What it does |
|---|---|---|
| Step 8 judgment | `:1371` | `grouping` → LayoutPlan (subsystem bands, flow intent) |
| Step 6 placement | `:1379` | `solve_layout` force solver → part centroids |
| Step 5 templates | `:1525` | L2 motifs (oscillator/bypass-rail) emit AFTER placement is finalized |
| Step 4 wire/label | `:1650` | `classify_net` per net → wire / label / power glyph; `handled_nets` (template-owned) are skipped |
| Step 7 route | `:1699` | per-net orthogonal router → `geometry.wires` |
| R2-3 reroute | `:1990` | `resolve_inter_net_crossings` — flip elbows to remove different-net crossings (score-gated) |
| Power | `:1763` | `_rail_power_net` per power net: rail clean 2-pin pairs, else per-pin glyphs (+ the opt-in **decap hop**, §6) |
| `_place_power_keepout` | `:218` | place each glyph + compute its stub, clear of bodies/pins/wires/titles |
| Step 2 legibility | `:2612` | whitespace + label-slide refinement |

The result is a `RunResult` (`glue.py:88`): `geometry, parts, catalog,
ref_bboxes, net_render, score, legibility, diag, driven_power_nets`.

---

## 3. Scoring & gating — the heart of the design

The thesis (`design/sch_gd_measurement_redesign_*`, the "faithful gate" line):
churn comes from **gating on a weaker artifact than you ship**. So there are
**three measurement surfaces**, and keeping them honest is the whole game.

### The lex tuple — `sch/boundary_score.py`
`BoundaryScore.lex_tuple()` → `(n_lethal, n_hard, n_soft, n_cosmetic)`
(`boundary_score.py`). Tiers (`Tier`, `ViolationKind`):
- **LETHAL** — electrical (shorts, wire-through-foreign-pin, net merge).
- **HARD** — visually catastrophic but ERC-clean (wire through a body, power
  glyph on a foreign wire, `wire_over_pin_stub` rakes).
- **SOFT / COSMETIC** — taste (crowding, label nudges).
Minimising the tuple lexicographically "never trades up a tier."

### Surface 1 — production `score_schematic` (file-based, authoritative)
`boundary_score.score_schematic(.kicad_sch)` parses the **serialized file** and
infers wire nets geometrically (`_infer_wire_nets`). This is what the lever
selector + the `_GD_FLOOR` test ceilings gate on. Independent of
`WireSeg.net`.

### Surface 2 — in-memory `scorecard` (`sch_gd/scorecard.py`)
`score_stages(res, spec, hand_sch)` → one metric vector per pipeline stage,
each comparable to the gold reference. Localises "the render looks worse" to
"stage 6 regressed wire_through_body 0→2." **Reads `WireSeg.net` directly**
(e.g. `_wire_through_own_body:115`, `_power_symbol_on_foreign_wire:137`, and the
new `_decap_glyph_only` Finding-C metric). Tested by
`tests/test_sch_gd_scorecard.py`.

### Surface 3 — exemption-free `wire_hygiene` (`layer1_geometry/wire_hygiene.py`)
The "geometric eyes": re-reads the emitted file with NO exemptions and counts
what the drawing *actually* looks like — `wire_through_body`, `wire_on_body`,
`wire_over_pin_stub`, `collinear_wire_overlap`, and the net-aware
`wire_cross_different_net` / `collinear_wire_overlap_different_net` (the
EXP-D/Finding-A detectors). Pinned by `tests/test_sch_gd_scaffold.py` ceilings
so defects can never silently regress.

### Gold references
Each corpus fixture has a `hand_wired.kicad_sch` — the human target. Tests
assert ours ≤ gold (or gold = 0) per metric. The **net-blind file detector is
authoritative**; in-memory measures that disagree with it are bugs (e.g. the
pin-span-bbox over-report in `_wire_through_own_body`).

> ⭐ **Calibration caveat** (`project_sch_gd_metric_calibration`): the lex tuple
> is NOT itself a legibility objective (Spearman −0.16 vs human ranking). It's a
> regression *ratchet*, not a north star — which is why human render review
> (CLAUDE.md step 3) keeps finding defects the gates miss.

---

## 4. Verification surfaces

- **ERC** — `cli.KiCadCli().erc(sch)` (ground truth). `tests/test_corpus_erc.py`
  gates `no_connect_connected` + `endpoint_off_grid` at 0 on the emitted
  artifact. Power nets need a `power_out` driver (PWR_FLAG) — the constraint
  that makes glyph-suppression (Finding C 2b) ERC-sensitive.
- **DRC** — for the PCB side.
- **Render + eyeball** — `rendering.render_schematic`; the only catch for
  taste-level defects. Date-stamp render folders (`renders/<phase>/<label>/`)
  — a re-run with the same label silently overwrites.

---

## 5. Serialization — `sch_gd/serialize.py`

`serialize_to_file(geometry, parts, catalog, out, paper, driven_power_nets)`
emits the `.kicad_sch` (format version `20250114`). Last-actor passes that run
HERE (so they mutate the shipped artifact directly):
- `center_on_page` — rigid-translate the floorplan to A4 center (lex-invariant).
- grid-snap — snap wire endpoints to the 1.27 mm connection grid (PR SR-29;
  exempts pin-coincident endpoints) → ERC `endpoint_off_grid` = 0.
- `_relocate_crossing_stubs` (`:313`) — relocate a power symbol whose stub
  crosses a foreign-net wire (F2). Power-stub geometry is emitted as `(wire)`
  forms, which is why the file detector sees stubs but `geometry.wires`-based
  measures don't.

---

## 6. Levers & the auto-selector

`_run_once` takes ~20 opt-in levers (`glue.py:1194`+), each "improves SOME
layouts, cascades on others" — so none is a safe unconditional default. Examples:
`use_plan`, `legibility_refine` (default on), `power_glyph_refine`,
`decap_anchor`, `pin_anchor`, `align_decaps`, `use_bypass_rail` (default on,
self-gates to right-edge cap banks), `connection_aware_orient` (orientation
branch), and **`decap_power_hop`** (Finding C, this cycle).

**Auto-selection** (`run_on_spec`, `glue.py:2877`): a *bare* `run_on_spec(spec)`
on a small design sweeps `_AUTO_LEVER_CANDIDATES`, builds + serializes + scores
each, and picks the best by **serial lethal/HARD then honest area** (`_pick_
best_lever_run`). Passing ANY explicit lever kwarg bypasses selection (so A/B
tests stay single-candidate + byte-identical).

### Worked example — the decap local-power-hop (`decap_power_hop`)
The Finding-C fix, in `_rail_power_net` (`glue.py:998`). A QFN's VCC pins +
decaps single-linkage-cluster into one >2-pin group, which can't rail → every
cap gets its own floating "VCC" glyph (the defect: caps read as disconnected,
not "decoupling THIS pin"). The hop, when enabled:
1. For each decoupling cap (`decap_refs`), route a short clean wire to its
   nearest same-net IC power pin; **route-gated** — committed only if the router
   finds a clean path AND it won't lie collinear-on-top of an existing wire (so
   no doubled/short wires).
2. **Feeder-consolidation**: suppress the *hopped IC pin's* glyph (the cap keeps
   its own glyph as the rail anchor; IC pin fed via IC→hop→cap→cap-glyph→rail),
   so the IC pin's stub no longer doubles the hop wire. Guard ≥1 glyph/group
   (ERC driver).
Result: four_sided `decap_glyph_only 4→0`, all collinear 0, ERC unchanged.
Default-off, byte-identical. (Renders: `renders/phaseC-feeder-hop-20260604/`.)

---

## 7. Recurring architecture lessons (from this cycle — read before touching power routing)

1. **`WireSeg.net` is a scoring annotation, not connectivity.** KiCad bonds by
   coordinate. But several scorers/cleanup passes key on it — so changing a
   wire's net silently changes scoring/selection. (Finding B.1: giving the
   oscillator's two legs their real distinct nets — instead of a synthetic
   collapsed `XTAL:U1` — exposed them to the net-keyed lever-selector and
   cleanup and flipped crystal_rotated to a *worse* placement. The synthetic net
   was **load-bearing**; B.1 deferred.)
2. **Power-symbol stubs are NOT `geometry.wires`.** `dedup_collinear` and the
   net-aware geometry detectors are blind to them; only the file detector sees
   them. A wire-vs-stub overlap therefore needs a glyph-level fix
   (consolidation), not a wire-dedup fix. (Finding C 2b.)
3. **The route-gate, not orientation, kills different-net shorts.** Slice 3's
   "pair with orientation" hypothesis was refuted: orientation barely moved the
   residual; the route-gate already drove diff-net collinear to 0, and the
   same-net residual was the stub-doubling above. Don't reach for orientation
   when the real lever is glyph/route management.
4. **Detector-first.** Every fix this cycle landed a *gold-vs-ours metric +
   ratchet* before the fix (Findings A, C). The ratchet prevents the 6
   already-clean fixtures from regressing while you drive the 2 defective ones
   to 0.
5. **Default-off + byte-identical is the safety contract.** New levers gate on
   the serialized production score + ERC and must leave the default path
   bit-for-bit unchanged until proven on the whole corpus.

---

## 8. Status & open work (for next-step decisions)

Recent cycle (branches `sch-gd-placement-wip`, `sch-gd-orientation`; local, not
pushed):

- **Finding A — net-aware collinear gate** ✅. Detector `fb6f5d9`; orient-gate
  fix driving signal_bus's VCC/GND escape-column short 2→0 `ce0d4a6`.
- **Finding B.1 — oscillator per-leg net tag** ⛔ deferred (load-bearing
  synthetic net; preventive only, `xnet=0` today).
- **Finding C — decap direct-wire** ✅ kickoff `92f5dd7` + detector `0592f2d` +
  hop `6d82f30` + **feeder-consolidation `7ddf53b`** (four_sided fully clean,
  default-off).

**Open / candidate next steps:**
1. **Promote the decap hop**: drive mcu's 1 residual `glyph_only` to 0 (a cap
   with no clean-hoppable IC pin — needs a placement/feeder tweak), then make
   the hop default-on or lever-selected and tighten `_DECAP_GLYPH_ONLY_CEIL` →
   {}. four_sided is already clean.
2. **The IC-internal pin-label crowding** (visible in the four_sided render: QFN
   pin names overlap) — a *placement/label* problem, orthogonal to Finding C.
3. **Finding B.3** — the F2 placement-bound residual (crystal_rotated U1.8 GND
   stub × XTAL bus) — the user's actual oscillator complaint; needs
   re-placement, not net-tagging.
4. **Finding D** — analog idioms (opamp inverting-amp arrangement) + decap-bank
   consistency (dual_ldo).
5. **Unify the two pipelines** — the Geometry-native sch_gd path that drops the
   catalog dependency, and folding the legacy cluster path's solar_charger
   coverage onto it.
6. **Metric north-star** — the lex tuple is a ratchet, not a legibility
   objective (Spearman −0.16). The `gold_oracle_tiers` recalibration
   (`sch-gd-metric-recalibration`, default-off) is the lead on a better
   objective; promoting it is blocked on cascade-safety.

---

## 9. File map (quick reference)

| File | Role |
|---|---|
| `sch_gd/glue.py` | orchestration (`_run_once`, `run_on_spec`, `_rail_power_net`, lever selector) |
| `sch_gd/ir.py` | Geometry / WireSeg / PowerSym / LabelGlyph |
| `sch_gd/serialize.py` | Geometry → `.kicad_sch` (center, grid-snap, restub) |
| `sch_gd/scorecard.py` | per-stage in-memory metrics (incl. `_decap_glyph_only`) |
| `sch_gd/pipeline.py` | thin public face of `run_on_spec` |
| `sch_gd/layer0_invariants/` | LETHAL+HARD gate, legibility split |
| `sch_gd/layer1_geometry/placement.py` | force-directed placer |
| `sch_gd/layer1_geometry/routing.py` | per-net orthogonal router |
| `sch_gd/layer1_geometry/wire_label.py` | `classify_net` (wire/label/power) |
| `sch_gd/layer1_geometry/wire_cleanup.py` | orthogonalize, `dedup_collinear`, uncross |
| `sch_gd/layer1_geometry/wire_hygiene.py` | exemption-free defect detectors |
| `sch_gd/layer2_templates/` | oscillator, bypass-rail, decoupler motifs |
| `sch_gd/layer3_judgment/grouping.py` | subsystem clustering + flow intent |
| `sch/boundary_score.py` | production lex-tuple scorer (file-based) |
| `sch/oscillator_template.py` | crystal motif (shared with legacy path) |
| `sch_writer.py` | legacy cluster-path emitter (solar_charger) |
| `cli.py` | `kicad-cli` wrappers (ERC, render) |
| `tests/test_sch_gd_scorecard.py` | scorecard + invariant gates |
| `tests/test_sch_gd_scaffold.py` | exemption-free (EXP-D) detector gates |
| `tests/test_corpus_erc.py` | ground-truth ERC gate |

# sch_gd schematic-resolver experiment backlog

**Branch:** `schematic-gd` (HEAD `3ee2799`, pushed to `origin`)
**Date:** 2026-05-28
**Purpose:** a self-contained playbook so any session (or agent) — on the macOS
box or the Linux workbench — can pick up one experiment, run it against the
scorecard gate, and produce a comparable verdict. Each experiment is independent;
run them in their own git worktree.

Companion docs: `sch_gd_occupancy_model_plan_2026-05-28.md` (the unified-occupancy
arc + §9/§10/§11 results), `sch_gd_status_and_orchestration_2026-05-26.md`
(root-cause analysis of the "1 forward 2 back" pattern).

---

## 1. Where things stand (read first)

The sch_gd pipeline (`kicad_mcp/kicad_mcp/authoring/sch_gd/`, note the nested
`kicad_mcp/`) generates a schematic from a circuit spec:

```
spec → group (Louvain/subsystem) → place (IPSep-CoLa) → pack/snap → templates
     → classify (wire/label) → route → power symbols → serialize → score
```

The **unified occupancy model** (`occupancy.py`, class `Occupancy`) is the shared
boundary set every placer queries: net- and key-tagged bboxes, methods
`collides` / `segment_collides` / `count` / `cost`, a `kinds` filter, and two
exemptions (same-net; exempt-key = the placer's own pin/body). `power_symbol_bbox(
net, anchor, rotation=0)` returns the **scorer-faithful** power-glyph bbox.

The production scorer (`../sch/boundary_score.py::score_schematic`) judges the
emitted `.kicad_sch` as a **lex tuple `(Lethal, Hard, Soft, Cosmetic)`** — lower
is better, compared lexicographically (any HARD reduction dominates all
soft/cosmetic). FREE_TEXT overlaps below `DEFAULT_COSMETIC_AREA_THRESHOLD_MM2 =
0.5 mm²` are demoted from HARD to cosmetic.

### Current floor vs gold (the 8 hand-authored fixtures)

| fixture | floor (now) | GOLD (hand) | HARD vs gold |
|---|---|---|---|
| bq25622_charger | (0,0,18,12) | (0,0,10,3) | match |
| crystal_load_caps | (0,1,12,5) | (0,4,7,2) | **beat** |
| crystal_rotated | (0,3,6,6) | (0,2,6,0) | worse (−1) |
| dual_ldo_power_tree | (0,0,8,11) | (0,0,7,3) | match |
| four_sided_chip | (0,0,14,10) | (0,1,10,7) | **beat** |
| mcu_quad_decoupling | (0,0,15,9) | (0,2,11,1) | **beat** |
| opamp_inverter | (0,0,10,5) | (0,0,5,0) | match |
| signal_bus_crossing | (0,3,15,9) | (0,2,6,4) | worse (−1) |

**6/8 match-or-beat gold on HARD.** The two laggards are `crystal_rotated` and
`signal_bus_crossing`. Residual HARD breakdown:
- crystal_rotated 3 = 2 `critical_attach_far` (oscillator) + 1 `label_over_annotation` (GND-on-IC-Value)
- crystal_load 1 = 1 `label_over_annotation` (from the closer crystal motif)
- signal_bus 3 = 2 `label_over_annotation` (net label D0/D1 over subsystem TITLE 'mcu'/'dac') + 1 `label_over_annotation` (GND-over-cap-Value)

### Shipped levers (don't re-derive)
- **Faithful power bbox in the annotation placer** (`_annotation_overrides`) — clear-here == clear-in-the-file.
- **Tier-aware annotation fallback** + **`Occupancy.cost()`** (area×kind-weight, calibrated to 0.5 mm²) as the fine tiebreaker.
- **Bounded joint solver** `serialize._joint_relocate_boxed_ics` (flag `joint_boxed_ic`, default ON): for an IC ringed by power, relocates the ONE blocking power symbol **inside the serializer** (the last stage) → cascade-free.
- **Oscillator proximity** (canonical motif ≤12 mm).
- **Fidelity:** `_walk_pins` captures pin `(number)`; wire pad reconciled to 0.05.

### Two flags currently OFF (revisit after Exp 1)
`run_on_spec(..., power_avoid_wires=False, joint_power_annotation=False)` — both
measured net-negative because perturbing power *upstream* cascades into the
serializer's annotation pass. They may become viable once the placer's geometry
is faithful (Exp 1).

---

## 2. The cardinal lessons (every experiment must respect)

1. **Protected targets** `bq25622`, `dual_ldo`, `four_sided` are HARD=0. **Never raise their HARD.** It disqualifies a result regardless of other wins (lex dominance). Watch `bq25622` cosmetic too (keep ≤12).
2. **Adapt the LAST stage; don't perturb power upstream.** Moving a power symbol in `glue` changes what the serializer's annotation placer then does → cascade (this killed `power_avoid_wires` and `joint_power_annotation`). The wins (joint solver) act *inside the serializer* against a *frozen* occupancy.
3. **One geometry.** Divergence between placement-time and scoring-time bbox models is the recurring bug generator (Phase 3 proved it for power; Exp 1 is the last instance). Prefer `power_symbol_bbox` / shared geometry over ad-hoc boxes.
4. **Don't edit `../sch/boundary_score.py`** (solar-charger regression risk) unless a coupled fix is unavoidable — and then run the full `sch/*` test set.
5. **Render and eyeball.** ERC-clean + lex-good ≠ legible. Render affected fixtures every change.
6. **The corpus accepts some HARD** (gold isn't all-zero). The target is *beat the hand reference*, not zero.

---

## 3. How to run an experiment (the protocol)

```bash
# 0. get on the branch (Linux workbench: fetch first)
git fetch origin && git checkout schematic-gd     # or: git pull

# 1. isolate the experiment in its own worktree off HEAD
git worktree add -b exp/<name> ../exp-<name> schematic-gd
cd ../exp-<name>

# 2. measure the baseline (sanity: should match the floor table above)
python3 scripts/sch_gd_scorecard.py

# 3. ... make the change in kicad_mcp/kicad_mcp/authoring/sch_gd/ ...

# 4. re-measure + gate
python3 scripts/sch_gd_scorecard.py
cd kicad_mcp && python3 -m pytest tests/test_sch_gd_scorecard.py tests/test_sch_gd_scaffold.py -q
#   if you touched ../sch/* (shared with build_sch / solar), also:
python3 -m pytest tests/test_obstacle_pool.py tests/test_boundary_score.py tests/test_solar_charger_regression.py -q

# 5. render + eyeball affected fixtures
python3 - <<'PY'
import json, sys; from pathlib import Path
sys.path.insert(0, "kicad_mcp")
from kicad_mcp.authoring.sch_gd.glue import run_on_spec
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
from kicad_mcp import rendering
FX = Path("kicad_mcp/tests/datasets/hand_authored_references")
out = Path("renders/exp_<name>_<YYYYMMDD>"); out.mkdir(parents=True, exist_ok=True)
for name in ["four_sided_chip","dual_ldo_power_tree"]:   # <- affected fixtures
    res = run_on_spec(json.loads((FX/name/"spec.json").read_text()))
    sch = out/f"{name}.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, sch, paper="A4",
                      driven_power_nets=res.driven_power_nets)
    print(name, rendering.render_schematic(sch, dpi=180).get("png_path"))
PY
```

**Gate:** the ratchet test `test_sch_gd_does_not_regress_toward_gold` asserts each
fixture's serialized lex ≤ its `_GD_FLOOR` entry, and *fails on improvement* (a
"good surprise") to force you to lower the floor and lock the win. Update
`_GD_FLOOR` in `tests/test_sch_gd_scorecard.py` only on an intentional, measured
improvement; never raise it to paper over a regression.

**Deliverable** (write this at the end of every run): experiment name; files +
functions changed; per-fixture lex floor→result table (all 8, mark ↓/↑);
protected-targets-still-HARD-0 (Y/N); test pass/fail per suite; verdict
(SHIP / DON'T SHIP / NEEDS-MORE-WORK / INFEASIBLE); key finding; floor updates.

Parallelism: experiments are independent — run several at once, each in its own
worktree, then re-measure the winners **combined** (they interact; don't sum).

---

## 4. The backlog

### Tier 1 — scoped, ready, highest value

#### EXP-1 · Rotation-aware power geometry ("one shared geometry")  ⭐ start here
- **Hypothesis:** the glue PLACER is the last component using a non-faithful
  power bbox (`_pwr_footprint`, text-along-`outward`) while the scorer +
  annotation placer + joint solver all use `power_symbol_bbox` (extent fixed by
  net style at the emitted rotation). Aligning it captures soft/cosmetic wins on
  already-clean fixtures.
- **Prior result (off the pre-integration base):** naive swap → dual_ldo
  (0,0,8,11)→(0,0,7,7), mcu (0,0,15,9)→(0,0,12,9), crystal_load soft/cos↓ — **but
  four_sided +3 HARD, bq25622 +1 cosmetic.** Root cause: candidate GENERATION fans
  `sym_at` along `outward`, while the faithful footprint extends in a FIXED
  direction (GND +Y, rail −Y); when `outward` is lateral the footprint extends
  perpendicular to the search axis → on dense boards the rail glyphs land on IC
  annotations and the fan can't search them clear.
- **Fix to try (Option A, preferred):** emit each power symbol at a ROTATION so
  its pin faces back toward the part (glyph extends along +`outward`); use
  `power_symbol_bbox(net, sym, rotation=that_rot)` in `_place_power_keepout` AND
  pass the rotation to `emit_power_symbol`; keep the joint solver's
  `_pwr_stub_candidates`/bbox consistent. Then footprint-extent ∥ stub axis ∥
  candidate-fan axis, and the scorer reads the matching rotation.
- **Option B (if A renders badly):** keep rotation 0 (conventional GND-down /
  rail-up) but fan `sym_at` along BOTH the stub axis and the footprint's extent
  axis; pass `rotation=0` faithful bbox to the placer.
- **Files:** `glue.py::_place_power_keepout` + `_pwr_footprint`; `serialize.py::
  emit_power_symbol` call (rotation) + `_joint_relocate_boxed_ics` consistency;
  `occupancy.py::power_symbol_bbox`; `../sch/label_geometry.py::
  bboxes_for_power_symbol_rotations` (per-rotation extents — read only).
- **Target:** dual_ldo →~(0,0,7,7), mcu →~(0,0,12,9), crystal_load soft/cos, with
  **zero HARD regression** (four_sided stays (0,0,…)).
- **Risk:** HIGH on dense boards (the cascade); GND-down convention vs sideways
  rotation — render+eyeball. A clean "infeasible without unconventional rotation"
  is a valid verdict (then keep the divergence or gate behind a flag).
- **WIP worktree:** `.claude/worktrees/exp-onegeom` (reset to `3ee2799`, clean).

#### EXP-2 · Title clearance in block packing
- **Hypothesis:** signal_bus's 2 net-label-over-TITLE HARDs come from top-row pins
  sitting within ~1.5 mm of the subsystem title strip; a net label binds at its
  pin (anchor can't move off the connection point) and orientation alone can't
  clear it (measured: best −1 cosmetic only).
- **Fix:** in block packing / placement, reserve title-strip headroom so the top
  row of each subsystem sits ≥ `title_height + label_cap` (≈ 6.5 mm) below the box
  inner-top edge. Then the residual is handled by orienting labels.
- **Files:** the block-pack step in `glue.py::run_on_spec` (subsystem tiling) +
  `_spread_decoupler_caps`; subsystem-box sizing in `serialize.py::
  _expanded_subsystem_boxes` / `../sch/emit.py::compute_subsystem_bboxes`. Reusable
  label-orient pass `_orient_labels_clear_titles` is WIP in
  `.claude/worktrees/exp-labelpool`.
- **Target:** signal_bus (0,3,…)→(0,1,…).
- **Risk:** MEDIUM — enlarges blocks (HPWL/area, possible off-page on big sheets).

#### EXP-3 · Crystal_rotated proximity motif (close AND uncrowded)
- **Hypothesis:** the rotated oscillator can be pulled to ≤12 mm (killing 2
  `critical_attach_far`) but the closer crystal then grazes the Cvcc GND symbol +
  clusters (the rotated variant traded 2 HARD for 2 HARD + 2 cosmetic — a wash,
  so it was NOT shipped). A tighter rotated motif (re-routed XTAL wires + load-cap
  reposition) could be both close and uncrowded.
- **Files:** `../sch/oscillator_template.py::_ROTATED` (the diff that regressed is
  in the experiment notes; the canonical half already shipped).
- **Target:** crystal_rotated (0,3,…)→(0,1,…) or (0,2,…) — match gold.
- **Risk:** MEDIUM — motif geometry is fiddly; keep `test_oscillator_template_
  clears_motif_hards` passing (LETHAL=0, motif nets clean).

### Tier 2 — generalizations of shipped wins

#### EXP-4 · Net-label anchor-slide on the pool
- Beyond orientation: a local label binds anywhere its anchor lies on the net's
  wire — so SLIDE the anchor along the wire to a pool-clear spot (not just rotate
  in place). Verify ERC connectivity holds after each slide.
- **Files:** label completion in `glue.py`; `emit_label` / label bbox in
  `../sch/label_geometry.py`. **Target:** signal_bus + any label-over-annotation.
  **Risk:** MEDIUM — must keep the anchor on the wire (ERC).

#### EXP-5 · `Occupancy.cost()` everywhere (one ranking)
- The area×tier cost (shipped only as the annotation fine-tiebreaker) could
  replace the count-based heuristics in the power soft-tiebreak (`glue.py`) and the
  joint solver's acceptance test, so every placer ranks by the same scorer-faithful
  cost. **Risk:** LOW. **Target:** marginal cosmetic/soft on dense boards;
  mostly an architecture-consolidation win.

### Tier 3 — bigger / research-grade

#### EXP-6 · General per-cluster joint solver
- Generalize `_joint_relocate_boxed_ics` from single-IC-single-blocker to a
  per-cluster combinatorial pass: jointly choose all power stubs + annotation
  sides + label orientations in a cluster to minimize pool cost, holding the
  cross-symbol constraints (dense_anchor / shorts). Targets multi-blocker ICs and
  crystal_rotated's IC-Value HARD that single-blocker can't reach.
- **Risk:** HIGH (search complexity + cascade). Keep it in the serializer (last
  stage) to stay cascade-free. Bound the search per cluster.

#### EXP-7 · Feed the pool into placement (attack crowding at the root)
- `solve_layout` (IPSep-CoLa) currently spaces parts by keepout half-extents, not
  the pool. Feed the pool (wires/symbols/annotations) as soft constraints so parts
  leave room up front, reducing downstream crowding (the soft/cosmetic bulk on
  dense boards). **Risk:** HIGH — the solver is tuned; could destabilize layouts.

#### EXP-8 · Re-enable the whitespace/flow legibility terms
- Layer-0 has `whitespace_penalty` / `flow_penalty` computed but gated to weight 0
  (`layer0_invariants/legibility.py`: `WHITESPACE_WEIGHT=FLOW_WEIGHT=0`). Calibrate
  and enable to reduce crowding — but the hand refs are intentionally tight, so
  this needs careful calibration against the corpus (test
  `test_legibility_computes_on_fixtures_and_is_gated` pins the current gated state).
  **Risk:** MEDIUM-HIGH (calibration; could over-spread).

---

## 5. Suggested order
1. **EXP-1** (rotation-aware geometry) — unblocks the dual_ldo/mcu/crystal_load
   soft wins AND may revive the two OFF flags. Highest leverage.
2. **EXP-2** (title clearance) + **EXP-3** (crystal_rotated motif) — these close
   the only two fixtures still behind gold on HARD (signal_bus, crystal_rotated).
3. **EXP-5** (cost everywhere) — cheap consolidation, run alongside.
4. **EXP-6/7/8** — once the corpus is at/above gold on HARD, these chase the
   soft/cosmetic gap and generality.

When several land, re-measure **combined** in one worktree (they interact), update
`_GD_FLOOR` to the combined values, then commit.

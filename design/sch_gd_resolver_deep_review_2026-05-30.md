# sch_gd schematic writer + resolver — independent deep review & experiments

**Date:** 2026-05-30 **Worktree:** `~/sch-gd-research` (branch
`sch-gd-research`, off `schematic-gd @ b94cd70`). **Author:** Claude Code session,
running in isolation from the agent working in `~/sch-gd-review`.

**Method:** read the four-layer `sch_gd` package end-to-end; reproduced the gate
floor and gold gap with an isolated driver (`scripts/research_baseline.py`);
verified every claim against live measurement (not memory); commissioned a
cited external-prior-art survey; ran an honest-scored lever experiment
(`scripts/exp_levers_honest.py`). This review is **additive** to
`design/sch_gd_architecture_audit_2026-05-30.md` — it sharpens the root cause
and changes the recommended next step.

---

## 0. TL;DR (what's new vs the existing audit)

The existing audit concluded "placement is legibility-blind → invest in
legibility-aware placement (R1 forward proxy → R2 placement rewrite)." Two things
have since landed that **redirect the plan**:

1. The other agent ran **R1 and it NO-GO'd**: a position-only forward proxy cannot
   predict the gold gap (gold-cleaner 3/8, Spearman 0.36). They noted the honest
   serialized cost *does* rank gold cleaner 8/8.
2. This review found the root cause is **deeper and cheaper to fix than "placement
   is blind"**: the pipeline's two internal feedback signals — the gate lex
   (`res.score`) and the refine-pass cost (`res.legibility`) — are **structurally
   blind to the entire class of defects that make up the gap**, because the pool
   they score (`glue._to_pool`) omits net labels, power symbols, and pin-NAME text.

**Verdict: do NOT rewrite placement. The single highest-leverage, lowest-risk
change is to make the pipeline's internal gate + refine signal HONEST** (score the
full serialized pool, which already exists), then let the existing serializer-stage
passes — and the operator-steerable refinement (R3) — work against a signal that can
actually see the defects. This is corroborated independently by the external survey
("improve, don't rewrite") and by the other agent's R1 NO-GO.

---

## 1. How the writer + resolver works (as built)

`run_on_spec(spec)` (`glue.py:761`) is the resolver. It realizes the four-layer
design (`design/schematic_redesign_plan_2026-05-25.md`):

- **Layer 3 — judgment** (`layer3_judgment/grouping.py`): `build_layout_plan`
  groups parts into blocks (explicit `subsystem` hint → else Louvain communities),
  picks a deterministic block order, and emits `flow_constraints`.
- **Layer 1 — geometry** (`layer1_geometry/`):
  - `placement.solve_layout` — a pure-Python **IPSep-CoLa** solver: spring step
    toward an ideal separation + projection onto (a) hard separation/flow
    constraints and (b) body non-overlap. In `glue` it's fed `halves` from
    `label_aware_half_extents` (pin+label-aware), block-band seeds, and net-chain
    springs down-weighted across blocks. Then blocks are tiled L→R with a gap.
  - `routing` (`bendmin`), `wire_label` classification, `power_symbols`.
  - **the stitch**: `legibility_refine` (519 LOC) + `wire_cleanup` (1049 LOC) +
    `wire_hygiene` (424 LOC) — multiple serialize→score→maybe-revert passes.
- **Layer 2 — templates** (`layer2_templates/`): decoupler + oscillator motifs.
- **Layer 0 — invariants** (`layer0_invariants/`): `legibility.py`
  (`legibility_score`, `area_weighted` `_KIND_WEIGHTS`, `whitespace_penalty`),
  `gate.py`, `invariants.py`.
- **serialize** (`serialize.py`): geometry → `.kicad_sch`; this is where net
  labels, power glyphs, pin-name text and annotation actually get *placed*.

`RunResult` carries `geometry`, `score` (= `score_pool(_to_pool(...))`) and
`legibility` (= `legibility_score(score, pool, ...)`).

---

## 2. Root cause (verified by measurement): the internal feedback signals are blind

### 2.1 The gate scores a pool that omits the gap-defining geometry
`glue._to_pool` (`glue.py:1786`) builds the scored `ObstaclePool` from **only**:
bodies (1/ref), pin **tips** (points), wires, and one subsystem region per
subsystem. It adds **none** of: net labels (`geometry.labels`), power symbols
(`geometry.power_symbols`), pin-**name** text, or annotation text.

Consequently `score_pool(light_pool)` is *incapable* of returning a non-zero
soft/cosmetic tier for the kinds that constitute the gap. Measured on all 8
fixtures (`scripts/research_baseline.py`):

```
fixture                ours serialized   light-pool gate    gate FIDELITY GAP
bq25622_charger        (0,0,10,9)        (0,0,0,0)          (0,0,10,9)
crystal_load_caps      (0,0,13,5)        (0,0,0,0)          (0,0,13,5)
crystal_rotated        (0,0,5,4)         (0,0,0,0)          (0,0,5,4)
dual_ldo_power_tree    (0,0,7,8)         (0,0,0,0)          (0,0,7,8)
four_sided_chip        (0,0,13,4)        (0,0,0,0)          (0,0,13,4)
mcu_quad_decoupling    (0,0,14,5)        (0,0,0,0)          (0,0,14,5)
opamp_inverter         (0,0,8,3)         (0,0,0,0)          (0,0,8,3)
signal_bus_crossing    (0,0,13,1)        (0,0,1,0)          (0,0,12,1)
```

The gate the pipeline runs on sees **zero** of the 10–14 soft + 4–9 cosmetic
defects the shipped artifact actually has.

### 2.2 The refine-pass optimization signal is blind for the same reason
`res.legibility` (`LegibilityScore`) is `legibility_score(score, pool, …)`
(`legibility.py:106`), whose SOFT/COSMETIC terms come straight from the
`BoundaryScore` it is handed — which is the blind one. Measured: `total=0.0` for
7/8 fixtures (1.0 for signal_bus). So the refine pass that "trades soft for
legibility" is optimizing a cost that already reads ≈0 on the real defects.
The `legibility_score` function and the area-weighted `_KIND_WEIGHTS` table are
fine — **they are simply being fed a blind pool.**

### 2.3 The flow-constraint machinery is inert
`grouping._flow_constraints` (`grouping.py:83`) `return []` unconditionally
(TODO stub: signal-flow needs per-net direction the specs don't carry; supply/
ground are treated as a symbol-orientation concern). Measured `n_flow=0` on all 8
fixtures. So the IPSep-CoLa separation projection — the one mechanism designed to
inject convention (VCC-up/GND-down/signal-L→R) — never runs in production.
`solve_layout` is therefore a generic spring + non-overlap relaxer with block
banding: **no convention awareness whatsoever.**

### 2.4 Why this is the "hit or miss" cause
- The placer cannot pursue legibility (its cost is ≈0 and its convention lever is
  off).
- The gate cannot reject a less-legible layout (it sees ≈0).
- Every lever (`decap_anchor`, `align_decaps`, `power_avoid_wires`,
  `joint_power_annotation`) was disabled because, judged by the blind gate, its
  real win is invisible while the incidental body/wire change it makes *is* visible
  → it reads as a cascade/regression. The only passes that reliably help are the
  few that explicitly call `score_schematic` on a serialized temp file
  (`glue.py:1360`, `:1415`) — i.e. the ones that already use the honest signal.

### 2.5 Corollaries that fall out cleanly
- HPWL is **not** the problem: ours/gold ratio is 0.70–1.60, mean ≈1.0 (the "4×
  HPWL" lore is dead). Only `signal_bus_crossing` sprawls (1.60×).
- The by-kind gap is dominated by **serializer-placed geometry**:
  `sub_threshold_graze +17`, `label_over_pin_text +10`, `structural_pin_label +8`,
  `inter_net_label_overlap +4`, `same_net_power_symbol_overlap +4` — vs the
  routing kind `inter_net_wire_crossing +6` (almost all in signal_bus) and
  `wire_over_pin_text +0` (the kind six sessions chased — at parity).
- These kinds are set by **where the serializer places labels / power glyphs** at a
  given placement (`boundary_score.py:510–557`: a label on a body's own pin axis is
  the benign `structural_pin_label`; off-axis it's a real overlap). They are
  position-influenced but **serializer-determined** — matching the other agent's
  "gap-drivers are serialization-geometry, not position-derivable" and explaining
  why a position-only forward proxy (R1) failed.

---

## 3. External prior art (commissioned survey — full notes in agent transcript)

The asymmetry: PCB/VLSI placement is mature; **legible schematic auto-layout is
thin, and no open tool does convention-aware placement well** (tscircuit is a beta
heuristic scenario-picker; atopile skips schematics; PCBSchemaGen/SKiDL/circuit-synth
delegate layout to KiCad). The dominant product shape *is* "auto first pass → human
refines" — exactly the operator's framing.

High-leverage, low-infra techniques that bolt onto the existing substrate:

1. **Magnetic-spring force-directed placement** (Sugiyama–Misue 1995; survey
   arXiv:2204.01006) — encode GND-down / VCC-up / signal-L→R / decap-near-pin as
   **continuous directional force fields**, not templates. ~200 lines, deterministic.
   This is the right way to fill the currently-inert convention lever (§2.3) *if*
   we touch placement at all.
2. **RUDY congestion map** (Spindler–Johannes, DATE'07) — a few-dozen-line grid
   accumulator of per-net bbox demand = a cheap pre-route congestion/crossing
   proxy. NB: the other agent's R1 NO-GO suggests a *position-only* proxy can't
   predict the *label-geometry* gap; RUDY would predict the *wire-crossing* gap
   (signal_bus), a smaller slice.
3. **Soft/hard constraint layer** (Kieffer–Dwyer–Marriott–Wybrow 2013,
   arXiv:1308.6368) — alignment + separation + grid-snap + non-overlap; the
   IPSep-CoLa family `solve_layout` already belongs to.
4. **Rule-based motif → constraint emission** (US 7,386,823; US 5,187,784;
   PCBSchemaGen's 36 pin-role taxonomy, arXiv:2602.00510) — the industry-validated
   form of "relational priors as constraints." `derive_critical_attachments`
   already detects the motifs; today it feeds a penalty, not an emitter.
5. **Lock-and-replace steerability** (force-directed "fixed points"; QP layout
   adjustment; arXiv:2506.15860) — operator locks a region → hard-pin those symbols
   + a stability penalty on the rest. **The existing `lock.json` already stores
   last positions**, so this is two objective terms, no new infra.

Survey verdict: **improve, don't rewrite** — these are additive terms + a cheap
estimator, and nothing is adoptable off-the-shelf.

---

## 4. Experiment EXP-B — were the disabled levers wins the blind gate hid?

`scripts/exp_levers_honest.py`: for each fixture, run every lever combo, score the
serialized artifact with the HONEST production scorer (`score_schematic`, WITH
`driven_power_nets`), report best-per-fixture vs shipped default vs gold.

**Result: 4 of 8 fixtures have an honest win the blind gate hid, with NO
lethal/HARD regression. Best-lever-per-fixture closes 14 of the 49-pt gap (29%),
zero new code.**

```
fixture              default(S+C)  honest-best  gold   winning lever          full lex default->best
bq25622_charger          18           15         13    power_avoid_wires      (0,0,10,8)->(0,0,10,5)
crystal_load_caps        18           18          8    (none)
crystal_rotated           9            9          6    (none)
dual_ldo_power_tree      15           12         10    power_avoid_wires      (0,0,7,8)->(0,0,6,6)
four_sided_chip          17           17         11    (none)
mcu_quad_decoupling      19           15         12    decap_anchor           (0,0,14,5)->(0,0,11,4)  [reaches gold soft=11]
opamp_inverter           11            7          5    align_decaps           (0,0,8,3)->(0,0,5,2)    [reaches gold soft=5]
signal_bus_crossing      14           14          7    (none)
TOTAL                   121          107         72    -> closed 14 of 49 gap pts
```

### EXP-B2 — proof the blind gate cannot select the win (`scripts/exp_blind_gate_proof.py`)
For each winning case, compare the BLIND gate (`res.score`) vs the HONEST serialized
score, lever off→on:

```
fixture              lever               BLIND gate off->on        HONEST off->on            verdict
dual_ldo_power_tree  power_avoid_wires   (0,0,0,0) -> (0,0,0,0)    (0,0,7,8) -> (0,0,6,6)    GATE BLIND TO WIN
mcu_quad_decoupling  decap_anchor        (0,0,0,0) -> (0,0,0,0)    (0,0,14,5)-> (0,0,11,4)   GATE BLIND TO WIN
opamp_inverter       align_decaps        (0,0,0,0) -> (0,0,0,0)    (0,0,8,3) -> (0,0,5,2)    GATE BLIND TO WIN
bq25622_charger      power_avoid_wires   (0,0,0,0) -> (0,1,0,0)    (0,0,10,8)-> (0,0,10,5)   GATE HALLUCINATES HARD
```

Two failure modes, both proven:
- **Blind to the win** (3/4): the gate is *identical* `(0,0,0,0)` off vs on — it
  cannot distinguish the more-legible layout from the less, so it can never select it.
- **Hallucinated regression** (bq25622): the lever-on light pool invents a HARD
  (`dense_anchor_cluster`, computed on light-pool anchor geometry, **absent from the
  real artifact** — honest is `(0,0,10,5)`, no HARD). The blind gate would *reject*
  a real improvement. (This is the documented `power_avoid_wires` "cascade.")

This is the mechanism behind "hit or miss": the gate is not merely blind, it is
*misleading* — it discards real wins and would block them as phantom HARDs.

---

## 5. Recommendation (ranked)

**R-A (do first; cheap, unblocks everything): make the internal signal honest.**
Replace `score_pool(_to_pool(...))` as the gate/refine signal with a score over the
**full serialized pool** — the machinery exists: `obstacle_pool_parser.
build_pool_from_sch` builds the complete pool (labels/power/pin-text) from a
`.kicad_sch`, and `score_schematic` already scores it. The pipeline already pays
for ~one serialize+score in the score-gated passes, so cost is bounded. This makes
`res.score`, `res.legibility`, and every lever's accept/reject decision truthful.
Expected effect: the *existing* serializer-stage label/power passes and the
disabled levers start helping instead of cascading (EXP-B quantifies the ceiling).

**R-B (the actual gap-closer): honest-cost-gated label/power placement at serialize
time.** The gap is `label_over_pin_text`, `structural_pin_label`,
`inter_net_label_overlap`, `same_net_power_symbol_overlap` — all set by where the
serializer drops labels/glyphs. With R-A's honest signal, a local search over label
direction/offset and power-glyph side, gated on the full score, can close most of
it without moving a single part. This is the operator's "good first pass" lever and
is independent of placement.

**R-C (steerability = the operator's real priority; R3): `refine_region`.** Build on
R-A's honest *local* score. Operator locks a region (hard-pin via `lock.json`),
re-runs placement+serialize for the rest minimizing a stability-penalized honest
cost (survey §4.5). This is what the operator asked for and needs the same honest
substrate as R-A/R-B.

**R-D (optional, only if a better first pass is wanted): magnetic-force placement.**
Fill the inert flow lever (§2.3) with directional fields (survey §3.1) behind a
flag. Justified for the "good first pass," but the R1 NO-GO means placement alone
won't close the label-geometry gap — pair it with R-A/R-B. Lower priority.

**Do NOT:** build the R1 forward proxy (NO-GO'd) or a placement rewrite as the
primary thrust (gap is serializer-determined, not position-derivable); chase
`wire_over_pin_text` (at parity); cite HPWL (≈parity).

---

## 6. Concrete first PR (smallest decisive step)
In `glue.run_on_spec`, add an honest-scoring path: after the geometry is final,
serialize to a temp `.kicad_sch`, `score_schematic` it, and use *that* `BoundaryScore`
to build `res.score` + `res.legibility` (keep the light pool only for the cheap
inner invariant checks). Re-baseline the gate against the honest numbers (they're the
ones already in `_HAND_GOLD`/`_GD_FLOOR`). Then flip on one disabled lever whose
EXP-B honest-best beats default, gated on the honest score. Measure gap closure.

---

## 7. Review of the handoff doc + AREA-ruler reconciliation (added after EXP-C)

Reviewed `~/sch-gd-review/design/sch_gd_handoff_for_review_2026-05-30.md`.
It is accurate, fair, and represents the blind-gate finding correctly. Acting on its
own instruction ("judge legibility by `area_weighted_legibility_cost`, not the lex
tuple; re-measure before relying"), I re-ran on the HONEST area ruler. This both
**corrects my own EXP-B** and surfaces the single highest-value fix.

### 7.1 The lex-COUNT ruler is itself partly misleading — use the AREA cost
`scripts/exp_area_cost.py` + `exp_reconcile.py` (area = `area_weighted_legibility_
cost(score_pool(pool,detect_net_merge=True), pool).total`, ours serialized WITH
`driven_power_nets`):
- Area gap to gold is **concentrated, not diffuse**: `same_net_power_symbol_overlap
  +169`, `inter_net_label_overlap +89`, `label_over_pin_text +73`,
  `raw:free_text×free_text +72`, `structural_pin_label +66`. Gold ≈0 on all 8
  (0.2–17.1); ours 19.6–92.6.
- **My EXP-B "wins" were partly a lex-count mirage.** On the area ruler:
  bq25622 `power_avoid_wires` 81.2→59.0 (REAL, −22); dual_ldo `power_avoid_wires`
  62.1→60.5 (marginal); **mcu `decap_anchor` 37.2→78.3 (MIRAGE — DOUBLES the cost**
  while "winning" 4 lex points; the breakdown itemizes the new label overlaps it
  creates); opamp `align_decaps` 19.6→19.3 (neutral). Lesson: the lex tuple counts
  defects size-blind; only the area cost ranks gold cleaner 8/8 and catches the
  mirage. **Any per-fixture lever selector must gate on the clean area cost.**

### 7.2 Contradiction with the handoff's "NEXT PHASE" recorded wins
The other agent's `project_sch_gd_next_phase_20260530` memory records "mcu 37→36 via
decap_anchor" and "bq25622 81→42 via align_decaps." My clean, itemized runs show the
opposite: mcu `decap_anchor` 37→**78** (worse), bq25622 `align_decaps` 81→**86**
(worse); the real bq25622 win is `power_avoid_wires` 81→**59**. The handoff's own
"Measurement reliability" section warns their display channel corrupted scalars this
session — these look like two such artifacts. **Recommendation: re-measure every
recorded lever "win" with a clean area-cost harness before building the selector on
them.** The selector concept is sound; the specific numbers it was justified with are
not reproducible here.

### 7.3 THE #1 CONCRETE FIX — stop stacking the PWR_FLAG on the power symbol
`serialize.py:652-660` emits each undriven net's `power:PWR_FLAG` **coincident with
that net's power symbol** (`sym`, identical position; the comment calls it an
"already-clear spot" — clear only to the power-blind light pool). Result: a
full-glyph `same_net_power_symbol_overlap`, area 9.2 mm² × weight 4 = **36.8**,
present on **6 of 8 fixtures**, **invariant to every placement lever**, and **absent
in gold** (gold puts the flag on a separate stub). This single decision is the
LARGEST term in the honest gap (+169 summed). **Fix:** emit the PWR_FLAG one stub
segment off the glyph (along `outward`) with a connecting wire — standard human
practice — then re-run ERC (`power_pin_not_driven` must stay satisfied) + the gate.
Est. ~3 serializer lines; removes ≈36.8 from ~6 fixtures (≈220 area-cost) with zero
placement change. **This is the cheapest, highest-value first move — do it before
the lever selector.**

### 7.4 Revised recommendation ordering
1. **PWR_FLAG de-stack** (§7.3) — biggest single area win, serializer-only, ERC-gated.
2. **R-A honest signal** — route `res.score`/`res.legibility` through the full
   serialized pool so the gate/refine/selector stop being blind.
3. **Honest-area-gated per-fixture lever selector** (the handoff's Step 1) — but
   gated on the CLEAN area cost (§7.1), which correctly rejects the mcu mirage.
4. **Serializer-stage label placement** — the next area terms are
   `inter_net_label_overlap`, `label_over_pin_text`, `raw:free_text×free_text`
   (annotation Reference/Value collisions) — all serializer-placed.
5. **R3 steerability** (the operator's actual priority), on the honest local score.
The handoff's Plan A (R3) and Plan B (fix the gate) are compatible; the merged
order above is the minimal high-confidence path. No placement rewrite; R1 forward
proxy stays NO-GO.

---

## 8. IMPLEMENTED — PWR_FLAG de-stack (§7.3), measured

Shipped in this worktree (uncommitted): `ir.py` (PowerSym gains `flag_at`/`flag_stub`),
`glue.py` (`_place_flags` + end-of-pipeline call + score/ERC gate), `serialize.py`
(emit the de-stacked flag on its stub + a junction at the branch node). Verify
harness: `scripts/verify_pwrflag.py` (ERC via kicad-cli + honest area cost on all 8).

**Design (occupancy-aware, last-stage, gated):**
- Placed LAST in `run_on_spec`, after every power-symbol move (the wire-hygiene
  re-stub passes mutate `sym_at` — placing earlier left a stale, disconnected stub),
  against a fresh occupancy of the FINAL geometry.
- `_place_flags` offsets each net's flag laterally onto its own stub, HARD-clear of
  bodies / foreign pins / power glyphs (so the stub can't rake a chip pin column —
  the lethal a naive fixed offset hit on four_sided / mcu).
- **Busy-node fallback:** if a routed wire or component pin already lands on the
  power node, leave the flag coincident (branching a stub there makes a multi-way
  junction KiCad won't auto-connect).
- **Two-part gate, revert all flags to coincident if it fails:** (1) boundary
  score — no lethal/HARD rise (catches a flag glyph landing on an annotation, e.g.
  signal_bus); (2) ERC — revert only if the de-stack *increases* the error count vs
  the coincident baseline (no-op when kicad-cli absent).

**Measured (`verify_pwrflag.py`), honest area cost, ours vs gold:**
```
fixture              ERC  lex          area before  after   delta   note
bq25622_charger       0   (0,0,10,7)      81.2       44.4   -36.8
crystal_load_caps     0   (0,0,13,5)      47.2       30.7   -16.5
crystal_rotated       2*  (0,0,5,3)       78.0       41.2   -36.8
dual_ldo_power_tree   1*  (0,0,7,8)       62.1       62.1    +0.0   coincident fallback
four_sided_chip       0   (0,0,12,4)      92.6       92.6    +0.0   coincident fallback
mcu_quad_decoupling   0   (0,0,13,4)      37.2        0.4   -36.8   ≈gold
opamp_inverter        0   (0,0,8,3)       19.6       19.6    +0.0   no flag to move
signal_bus_crossing   0   (0,0,13,0)      89.2       52.4   -36.8
TOTAL                                    507.1      343.4  -163.7
```
**Honest area gap to gold closed by 163.7 of 461 (36%), zero lethal/HARD regression,
zero NEW ERC errors, all 24 raw-geometry invariants (wire_through_body /
wire_over_pin_stub / collinear_wire_overlap / wire_wire_crossing) hold.** mcu drops
to ≈gold (0.4). 5/8 de-stack cleanly; **dual_ldo + four_sided fall back to
coincident** (their power symbols are stacked, so both lateral stub directions hit a
wire/pin/stub — the guards correctly decline rather than regress). opamp has no
non-driven flag to move.

The candidate guards that make it safe (in `_place_flags`): glyph clears
bodies/foreign-pins/power-glyphs (occupancy); **busy-node fallback** (no de-stack
where a wire/pin lands on the node); **stub must not cross OR run collinear over any
routed wire / power stub** (exemption-free defects the lethal/HARD gate can't see);
plus the global score+ERC revert.

**Pre-existing-bug finding (`*`):** crystal_rotated (2) and dual_ldo (1)
`pin_not_connected` ERC errors are **PRE-EXISTING on `b94cd70`** (confirmed by
`git stash` + ERC on the original) — a real floating-pin generator bug the scaffold
ERC test never caught (it only checks bq25622/mcu/opamp). The de-stack does NOT add
to them (the count-increase gate keeps the de-stack since it's net-neutral on ERC),
but **these two fixtures do not actually emit ERC-clean today** — worth a follow-up
(and the scaffold ERC test should cover all 8).

**Caveat / follow-up:** the ERC half of the gate couples `run_on_spec` to kicad-cli
(the rest of the pipeline is cli-free). Acceptable for this proof; the cleaner long
-term form is a pure-geometric connectivity check, or fixing the pre-existing
floating-pin bug so the busy-node guard alone suffices. The de-stack belongs to the
same serializer-stage label/glyph placement actor R-B calls for.

(Shipped: commit `6b0ce55` on branch `sch-gd-research`.)

---

## 9. FIXED — the pre-existing floating-pin bug (two root causes, one repair)

The de-stack review surfaced that **crystal_rotated (2) and dual_ldo (1)
`pin_not_connected` ERC errors are pre-existing on `b94cd70`** — the generator emits
electrically broken schematics there, hidden because the scaffold ERC test only
covered 3 of 8 fixtures. Two distinct root causes (both: a net member left in a
different physical component than the rest of its net):
- **crystal_rotated** — the oscillator template's rotated geometry routes the XTAL
  nets as U-shaped loops that go AROUND the crystal; Y1 is placed but its pins are
  never wired (template wires reach U1.5/Cl1.1 but not Y1.1/Y1.2).
- **dual_ldo** — a wire-hygiene reroute collapses the 3-pin VIN_5V net
  (`U1.3→C1.1→C2.1`) to its endpoints (`C2.1→U1.3`), dropping the middle pin C1.1.

Neither is visible to the boundary score (a floating pin is an *absence* of geometry,
not an overlap), so the gate can't catch it.

**Fix — a general connectivity-repair pass** (`glue._repair_floating_pins`, runs
after wire-hygiene, before the flag de-stack): union-find the emitted geometry's
physical connectivity (wire segments + power-symbol stubs); for each net, any member
in a separate component from the rest is routed (obstacle-aware, to a wire endpoint
so KiCad's junction pass ties it in) into the net's largest component. **Pins
connected BY NAME (a power symbol or label at the pin) are excluded** — that is how
power nets connect (every VDD/GND pin on its own symbol), and wire-joining two
power-symbol pins shorts `power_output↔power_output` (the mcu `pin_to_pin` regression
the first cut hit, now fixed).

**Result: all 8 fixtures emit ERC-clean (0 errors).** The scaffold ERC test
(`test_self_emit_is_erc_error_clean`) is extended from 3 → all 8 fixtures to lock it
in. The repair is a standing safety net: any future pass that disconnects a pin is
silently repaired rather than shipping a broken schematic. (Shipped: commit `59038a1`.)

---

## 10. IMPLEMENTED — R-A: honest reported signal (`res.score` / `res.legibility`)

Refined finding while implementing: the pipeline's *decision* gates are already
honest — `legibility_refine` scores `build_pool_from_sch` +
`area_weighted_legibility_cost` (refine.py:145), and the wire-hygiene gates call
`score_schematic`. **The one blind signal is the final *reported* `res.score` /
`res.legibility`** (glue ~2110, built from the light `_to_pool`). That is what the
scorecard's "fidelity gap" measured, what `res.legibility` reported as `0.0`, and
what an agent / MCP tool reading the `RunResult` would trust.

**Change:** in `run_on_spec`'s `do_score` block, serialize the final geometry →
`build_pool_from_sch` → `score_pool(detect_net_merge=True)` and compute
`legibility_score` from that full pool (fall back to the light pool only if
serialize/parse throws, so the run never crashes).

**Result (measured):** the gate **fidelity gap collapses from `(0,0,10–14,4–9)` to
≈`(0,0,0,0)`** (residual ±1 on 3 fixtures is only the `driven_power_nets`
serialization nuance between this path and the scorecard's), and `res.legibility`
goes `0.0` → honest (e.g. bq25622 `total=10.7, soft=10, cosmetic=7`). The reported
signal now matches the artifact that ships. This is the substrate for the
honest-AREA-gated per-fixture lever selector (next step) and for agent/operator
steering — both need a truthful `res.score`/`res.legibility`.

Cost: one extra serialize+parse+score per `run_on_spec(do_score=True)`; bounded (the
pipeline already serialize+scores several times in the hygiene/flag gates).
(Shipped: commit `81a276f`. `RunResult` also now carries `area_cost` — the honest
area-weighted `LegibilityCost` — for consumers.)

---

## 11. IMPLEMENTED — honest-area-gated per-fixture lever selector (step 3)

`glue.select_best_levers(spec, …)` builds the spec under several lever combos
(default, `power_avoid_wires`, `decap_anchor`, `align_decaps`,
`joint_power_annotation`, + pairs) and returns the `RunResult` with the lowest
honest `area_cost.total`, **subject to lethal/HARD not regressing past the default**.
The opt-in levers each help SOME layouts but cascade on others (no safe global
default); the blind light-pool gate that disabled them couldn't see their wins. With
the honest `res.area_cost` (R-A) the right combo can now be chosen PER BUILD. Opt-in
(one `run_on_spec` per candidate), not on the default path; `run_on_spec` unchanged.

**Validated (default → selected, area cost):**
```
bq25622_charger   (0,0,10,7) 44.4 -> (0,0,10,6) 16.3   joint_power_annotation   (-28)
opamp_inverter    (0,0,8,3)  19.6 -> (0,0,5,2)  19.3   decap_anchor+align_decaps (soft 8->5)
dual_ldo          (0,0,8,8)  62.1 -> (0,0,6,9)  52.2   decap_anchor+align_decaps (-10)
mcu_quad_decoup   (0,0,13,4)  0.4 -> (0,0,13,4)  0.4   DEFAULT (rejects the decap_anchor mirage)
four_sided        (0,0,12,4) 92.6 -> (0,0,12,4) 92.6   DEFAULT
```
The mcu row is the proof the **area** ruler (not the lex count) is the right gate:
the lex ruler would pick `decap_anchor` for mcu (lex 14,5→11,4) but it DOUBLES the
honest area (0.4→78, EXP-B2 mirage); the selector correctly keeps default. Test
`test_select_best_levers_never_regresses` locks the no-regression invariant.

Next per the plan: R-B (serializer-stage label/glyph placement on the honest signal)
and R3 (region locks + `refine_region`, the operator's steerability goal).

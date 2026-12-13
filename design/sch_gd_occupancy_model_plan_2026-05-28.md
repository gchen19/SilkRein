# sch_gd — Unified Occupancy Model (implementation plan)

**Date:** 2026-05-28
**Branch:** `schematic-gd` (worktree)
**Status:** PLANNED — not started. This doc is a handoff so another session can
execute without re-deriving the analysis.
**Companion docs:** `sch_gd_status_and_orchestration_2026-05-26.md` (§3b names this
as the deepest root cause), `sch_gd_measurement_redesign_2026-05-26.md` (the
per-stage scorecard that gates this work).

---

## 1. Why (the problem this fixes)

The schematic generator keeps showing "**1 step forward, 2 steps back**": each fix
adds one more *partial* boundary checker, and that checker is blind to some other
stage's output, so closing one collision opens another. Concrete instances this
session:

- GND/VCC short ×3 (power stubs collide) — fixed piecewise.
- cap-through-own-body (crystal_rotated Cvcc) — fixed by a router patch.
- **power symbols + PWR_FLAGs land on routed wires** (crystal_rotated, user-reported
  2026-05-28) — STILL OPEN; the trigger for this plan.

Root cause: **boundary detection is fragmented across ~7 placement-time checkers,
none of which sees the whole picture, while the only complete checker (the scorer)
runs last and is never consulted during placement.**

| # | placer / repositioner (file) | checks against | blind to |
|---|---|---|---|
| 1 | `solve_layout` (layer1_geometry/placement.py) | body keepout rects | wires, symbols, labels |
| 2 | `_spread_decoupler_caps` (glue.py) | cap & IC bodies (annotation-aware) | wires, symbols, labels |
| 3 | router obstacles — `_rail_power_net` + wire loop (glue.py ~373, ~727) | bodies + foreign pin-tips (+ small-2pin member bodies) | **power symbols, labels, other nets' wires** |
| 4 | `_place_power_keepout` (glue.py ~186) | bodies, foreign pins, other power symbols, titles | **wires** ← live defect |
| 5 | **PWR_FLAG** (serialize.py ~94–117) | *nothing* — coincident with its net's symbol | everything |
| 6 | `_annotation_overrides` (serialize.py) | power, labels, wires, bodies, titles | (fairly complete — annotations only) |
| 7 | no-connects / junctions (serialize.py) | nothing | — |
| ★ | **`boundary_score`** (sch/boundary_score.py) | **everything**, but only at the END | — |

The goal: **one live occupancy model that every placer/repositioner queries and
updates**, so "placement respects boundaries" and "repositioning respects other
boundaries" hold *by construction*, not by adding the Nth partial checker.

---

## 2. Design — the live `_Occupancy`

A glue-owned object accumulated through `run_on_spec`. Each entry is a
**net- and ref-tagged bbox** (wires/stubs are thin axis-aligned rects). A placer
asks `collides()` against the WHOLE set, with two exemptions, then `add()`s its
result so the next placement/reposition respects it.

```python
@dataclass
class _Occupancy:
    items: list = field(default_factory=list)  # (bbox, net|None, ref|None, kind)

    def add(self, bbox, *, net=None, ref=None, kind=""): ...
    def add_segment(self, a, b, *, net=None, kind="wire", pad=0.15): ...  # thin rect

    def collides(self, bbox, *, net=None, own_ref=None) -> bool:
        for bb, n, r, _k in self.items:
            if net is not None and n is not None and n == net:
                continue                      # same-net: the glyph connects to it
            if own_ref is not None and r is not None and r == own_ref:
                continue                      # own part's body/pin/annotation
            if _bboxes_overlap(bbox, bb):
                return True
        return False
```

**Exemption semantics (the crux — get these right):**

| entry kind | net | ref | a placer on net N / part R may overlap it? |
|---|---|---|---|
| body | None | owner ref | only if R == owner (its own body / stub root) |
| pin tip | pin's net | owner ref | if N == pin net (own net) OR R == owner |
| wire | wire's net | None | if N == wire net (connects to it) |
| label | label's net | None | if N == label net |
| power symbol / stub | symbol net | — | if N == symbol net |
| subsystem title | None | None | never (fixed glyph) |
| annotation (Ref/Value) | None | owner ref | only if R == owner |

Why net-exempt: a VCC symbol *must* touch VCC wires/pins/labels. Why ref-exempt:
a part's own power-symbol stub starts at its own pin on its own body edge.
Foreign everything is avoided — this single rule subsumes the body check, the
foreign-pin check, AND the cross-net-bridge check (a stub crossing a foreign
pin/symbol now simply collides).

**Wires as thin rects:** axis-aligned (grid-snapped), so a padded bbox + bbox
overlap is accurate and matches the scorer's ~0.1 mm wire padding.

**Reuse vs new:** the production `ObstaclePool` (sch/obstacle_pool.py) is the
*final-scoring* view and names bodies by lib_id (the §3c coupling). Do NOT retrofit
it for live placement. Keep `_Occupancy` glue-owned (it needs net+ref tags and
the two exemptions the scorer's pool doesn't express). Both derive from the same
final geometry, so they stay consistent; the scorer remains the end check.

---

## 3. What goes in the occupancy, and WHEN

Critical ordering insight: **annotations (Ref/Value) are placed LAST, in the
serializer, and they YIELD to power symbols.** So they are NOT in the occupancy
at power-placement time. Do not add annotation defaults to the power-placement
occupancy — that re-introduces the dual_ldo GND `dense_anchor_cluster` (verified
this session: any cap-annotation avoidance clusters the GND bank). Titles ARE
fixed, so they belong in it.

At power-symbol placement time the occupancy contains: **bodies, pin tips
(net-tagged), wires (template + routed + rail, net-tagged), net labels, subsystem
titles.** Power symbols then add their footprints + stubs as they place.

---

## 4. Migration plan (incremental, each phase guarded by the scorecard)

Run the scorecard (`scripts/sch_gd_scorecard.py`) + `tests/test_sch_gd_scorecard.py`
+ solar regression after EACH phase. Update `_GD_FLOOR` only on intentional
improvement (the ratchet is the safety net). Never regress a closed-to-0 fixture
(bq25622, dual_ldo) without surfacing it.

**Phase 0 — scaffold.** Add `_Occupancy` to glue.py with unit tests
(collides/add/segment, same-net & own-ref exemptions). No behavior change.

**Phase 1 — power symbols (fixes the live defect).** Rewrite `_place_power_keepout`
to take an `_Occupancy` instead of `(body_bboxes, pin_tips, avoid_bboxes)`. Build
the occupancy at the call site (glue ~788) from bodies + net-tagged pins + wires +
labels + titles. The candidate search becomes: footprint clear via
`occ.collides(fp, net=ps.net, own_ref=own_ref)` AND each stub seg clear; on place,
`occ.add` the footprint (net=ps.net) + stub segments. Acceptance: crystal_rotated
GND symbols no longer cross XTAL wires (the user report); add a scorecard metric
`power_symbol_on_foreign_wire == 0` to the power stage + invariant test.
*(PWR_FLAGs are coincident with their net's symbol, so a wire-clear symbol gives a
wire-clear flag — Phase 1 fixes the flag report too. If flags later need
independent placement, give them their own occupancy query.)*

**Phase 2 — router (stage 3).** `_rail_power_net` + the wire loop already thread an
obstacle list; replace their ad-hoc `[bb for r,bb … if r not in member …]` +
pin-keepout construction with occupancy queries (foreign-net wires + foreign
symbols become obstacles too, so a rail won't cross another net's wire/symbol).
Keep the small-2pin-member-body rule (already shipped, dca4284). Watch for
label-fallback increases (more obstacles → harder routes); accept fallbacks over
crossings.

**Phase 3 — annotations (stage 6).** Fold `_annotation_overrides` (serialize.py)
onto the same model so it shares one boundary set with power symbols (today it
rebuilds its own pwr/label/wire/title lists). Thread the occupancy from glue into
the serializer, or have the serializer build it from geometry (it has everything
by then). Co-optimize the power-symbol ↔ annotation tension noted in the status
doc (mcu wants symbols to dodge cap captions; dual_ldo clusters if they do) — one
shared model lets a single pass arbitrate instead of two stages fighting.

**Phase 4 — placement/cap-spread (stages 1–2).** Lower priority (these rarely
cause the late collisions). Optional: feed the occupancy as soft constraints so
`solve_layout` / `_spread_decoupler_caps` leave room for wires/symbols. Likely
DEFERRED — the gains are smaller and the solver is tuned.

---

## 5. Gotchas / decisions already settled (don't re-litigate)

- **Same-net contact is correct**, not a bridge. Only CROSS-net coincidence shorts.
  The net-exemption encodes this; don't add a separate bridge check.
- **Own-ref body exemption is mandatory** or no power symbol can place (its stub
  starts at its own pin on its own body edge).
- **Annotations are NOT in the power occupancy** (placed later, they yield). Adding
  them clusters dual_ldo's GND bank — verified regression this session.
- **2-pin/small-body discriminator** (`pins ≤ 2 and max body dim < 8 mm`) already
  exists for the router (glue) and the `wire_through_own_body` metric (scorecard).
  Reuse the same predicate; don't invent a third.
- **Determinism**: iterate `items` in insertion order; sort any set-derived inputs.
  Guarded by `test_pipeline_is_deterministic_across_hash_seeds`.
- **Shared-scorer surgery is risky** (this session: tightening the body-stub
  exemption broke a test and didn't even detect the tiny-body graze). Prefer
  sch_gd-owned metrics in the scorecard over editing `boundary_score.py`; run the
  solar regression whenever `sch/*` is touched.

---

## 6. Validation protocol (per phase)

1. `python3 scripts/sch_gd_scorecard.py` — no HARD regression; targets bq25622 &
   dual_ldo stay at 0 HARD; intended improvements lower `_GD_FLOOR`.
2. `pytest tests/test_sch_gd_scorecard.py tests/test_sch_gd_scaffold.py` — golden +
   invariants + ERC-clean(8) + determinism. **89–90 currently pass.**
3. `pytest tests/test_solar_charger_regression.py tests/test_boundary_score.py
   tests/test_obstacle_pool.py` — shared-path safety.
4. `python3 scripts/sch_gd_eval_report.py` — regenerate per-fixture reports + PNGs;
   eyeball crystal_rotated (the live defect) and four_sided (densest).
5. New invariant(s) per phase, e.g. `power_symbol_on_foreign_wire == 0`.

---

## 7. Acceptance for "done"

- crystal_rotated: no power symbol / flag / wire mutual overlaps (the user report).
- The occupancy is the SINGLE source consulted by power placement (Phase 1),
  routing (Phase 2), and annotations (Phase 3); the partial checkers #3/#4/#5/#6
  in the §1 table are gone, replaced by `occ.collides(...)`.
- A new collision in any of those stages is now impossible without it being a bug
  in `_Occupancy` itself (one place to fix), not an inter-stage blind spot.

---

## 8. Code map (where to work)

- `kicad_mcp/authoring/sch_gd/glue.py`: `_place_power_keepout` (~186),
  `_rail_power_net` (~357), router obstacle lines (~373, ~727), the
  `_place_power_keepout` call site (~788), `_pwr_footprint`/`_title_bboxes`,
  `small_2pin` computation (~610).
- `kicad_mcp/authoring/sch_gd/serialize.py`: PWR_FLAG emission (~94–117),
  `_annotation_overrides`, `_pwr_glyph_bbox`, `_seg_through_bbox`.
- `kicad_mcp/authoring/sch_gd/scorecard.py`: add per-phase metrics next to
  `wire_through_own_body` (route stage); the gold/floor ratchet.
- `kicad_mcp/authoring/sch/boundary_score.py`: the END scorer — reference only;
  avoid editing (solar risk).
- Tests: `kicad_mcp/tests/test_sch_gd_scorecard.py` (invariants + golden),
  `test_sch_gd_scaffold.py` (ERC/determinism).
- Memory pointer: `[[project_sch_gd_measurement_arc]]` (the arc this continues).

---

## 9. Phase 0 + 1 results (2026-05-28) — model SHIPPED, wire-avoidance is opt-in

**Phase 0 — `_Occupancy` (glue.py): DONE.** A net- and key-tagged bbox set with
`collides` / `segment_collides` / `count` / `segment_count`, restricted by a
`kinds` set, with two exemptions: **same-net** (a glyph on net N may overlap an
entry on net N) and **exempt-key** (the placer's own element — a power symbol's
own pin, tagged `key=(ref,pad)`). 6 unit tests in `test_sch_gd_scaffold.py`.

**Design correction vs §2:** the plan's `own_ref` body exemption is NOT needed and
was dropped. The legacy placer never exempted the own body and placed fine — a
pin tip sits *outside* its body, the stub goes outward, the footprint lands well
clear. Exempting bodies (or net-exempting pins) instead *relaxed* the hard
constraints, which **moved anchor positions and regressed dual_ldo 0→1 and
four_sided 4→5 HARD even with NO wire-avoidance**. The fix: avoid ALL bodies, and
avoid ALL pins except the exact own pin (the `exempt_key`). With that, flag-OFF
reproduces every fixture's floor lex **exactly** — a behaviour-preserving refactor.

**Phase 1 — `_place_power_keepout` rewired onto `_Occupancy`: DONE, behaviour-
preserving.** The partial checker #4 (and its ad-hoc body/pin/title/placed-stub
lists) collapsed into `occ` queries with an fp/seg HARD split that mirrors the old
asymmetry (fp vs {body,power,title}; seg vs {body,pin,pwrstub}). This is the
architectural win: one source, not N. `git`-diff is large but lex-identical.

**Wire-avoidance (`power_avoid_wires`, default FALSE): NET-NEGATIVE on this corpus
— shipped opt-in.** Adding routed wires + labels to the occupancy as a SOFT
tiebreaker (prefer, within the same stub tier, the lateral that crosses fewest
foreign wires) measured as:

| fixture | OFF lex | ON lex | pow-on-wire OFF→ON | verdict |
|---|---|---|---|---|
| opamp_inverter | (0,1,10,5) | (0,1,10,5) | 1→0 | **clean win** (lex-neutral) |
| crystal_load / dual_ldo / four_sided / mcu / signal_bus | = floor | = floor | unchanged | boxed-in, no improvement |
| crystal_rotated | (0,4,6,7) | (0,**6**,6,9) | 2→1 | **WORSE** (+2 HARD) |
| bq25622_charger | (0,**0**,18,12) | (0,**1**,18,12) | 1→1 | **WORSE** (+1 HARD) |

The ON-regression HARDs are `label_over_annotation` + `dense_anchor_cluster` —
**pure cross-stage cascade**: a power glyph nudged to dodge a wire shifts the
serializer annotation that *yields* to it (Phase 3 territory) and pulls same-net
anchors within the 15 mm `dense_anchor_cluster` window. Wire-avoidance only pays
off where there's no annotation tension (sparse opamp). **So Phase 3 (fold
annotations onto the same occupancy + co-optimize power↔annotation in one pass)
is a PREREQUISITE for Phase 1's win, not a follow-on.** Flipping
`power_avoid_wires=True` is the validation switch once Phase 3 lands.

**Also added:** scorecard power-stage metric `power_symbol_on_foreign_wire`
(measurement, not an invariant — flag-OFF carries 1–3 per fixture) so the defect
is per-fixture visible. `_GD_FLOOR` unchanged (flag-OFF == floor). 97 sch_gd
tests pass; solar/boundary/obstacle_pool regressions clean.

---

## 10. Phase 3 results (2026-05-28) — annotation placer on the shared model: CLEAN WIN

`_Occupancy` moved to a shared module `sch_gd/occupancy.py` (glue's power placer +
the serializer's annotation placer both import it; glue keeps the `_Occupancy`
alias). `_annotation_overrides` (serialize.py) rewired onto it — same 4-side
search + fewest-overlap fallback, but the obstacle set is now one `Occupancy`.

**The actual lever was a geometry-model bug, not the data structure.** The
annotation placer modelled power symbols with `_pwr_glyph_bbox` (text along the
pin `outward`, ~5.5 mm), but the SCORER uses `bboxes_for_power_symbol_rotations`:
**GND text is hidden** (2.6×4.0, triangle only) and **rail text renders
LATERALLY**, not along outward. The placer dodged a phantom box and "cleared"
spots the scored file flagged — the dominant `label_over_annotation` HARD
generator. New `occupancy.power_symbol_bbox()` returns the scorer's exact rot-0
footprint; the annotation placer now uses it, so clear-here == clear-in-the-file.

Result (flag OFF; floor → new, all improvements, **zero regressions**):

| fixture | floor lex | Phase-3 lex | Δ |
|---|---|---|---|
| **mcu_quad_decoupling** | (0,3,15,8) | **(0,0,15,9)** | −3 HARD — **beats gold (0,2,…)** |
| **four_sided_chip** | (0,4,14,7) | **(0,2,14,10)** | −2 HARD |
| crystal_load_caps | (0,2,7,8) | (0,2,7,7) | −1 cosmetic |
| others | — | = floor | unchanged |

`label_over_annotation` was the dominant residual HARD corpus-wide (ALL of
four_sided's 4, ALL of mcu's 3, opamp's 1, signal_bus's 3); this halved/cleared it
on the IC-heavy fixtures. Residuals are (a) genuinely boxed-in cap `[Value]`
vs its own GND symbol (the hand refs carry these too) and (b) net-label-over-
annotation (a separate label-bbox-fidelity question).

**Re-tested `power_avoid_wires=True` with the faithful annotation placer — STILL
net-negative.** Phase 3 removed the *annotation* half of the cascade, but moving a
power glyph to dodge a wire still (i) clusters same-net anchors
(`dense_anchor_cluster`, crystal_rotated) and (ii) creates a new annotation
tension the SEQUENTIAL placer can't resolve (bq25622 +1 `label_over_annotation`,
because power places before annotations). So the flag stays OFF. **The remaining
lever is JOINT power↔annotation placement (one pass that trades off both) +
anchor-spread modelling — genuinely bigger than the sequential pipeline; the
wire-avoidance win waits on it.** Phase 3's annotation-fidelity win stands
independently.

**Not done (deliberate):** glue's power PLACER still scores candidate positions
with `_pwr_footprint` (the old model), not `power_symbol_bbox` — kept as-is to
preserve the behaviour-preserving floor; aligning it is future consistency work.
168 tests pass (sch_gd + solar/boundary/obstacle_pool); `_GD_FLOOR` lowered for
the 3 improved fixtures.

---

## 11. Joint power↔annotation placement (2026-05-28) — annotation-adapts WINS, power-moves CASCADES

Tried both directions of the co-optimization. Decision: **the ANNOTATION adapting
to power is the productive, cascade-free direction; the POWER moving to annotations
cascades and is net-negative.** This is the same asymmetry as `power_avoid_wires`:
annotations are the LAST stage (nothing reacts to them → no cascade), power is
upstream (everything downstream reacts → cascade).

**Step A — tier-aware annotation fallback (SHIPPED, always on).** The fallback in
`_annotation_overrides` ranked candidate sides by `(body_hits, tot_hits, k)` —
counting a fat power-symbol overlap (a real `label_over_annotation` HARD) the same
as a thin-wire graze (usually sub-threshold cosmetic). Diagnosis: a cap Value with
a power-CLEAR side available was put on its own GND symbol because that side had
fewer *total* hits. Fix: insert a `fat_hits` term (overlaps with body+power+label,
the big-box HARD generators) → `(body_hits, fat_hits, tot_hits, k)`, so a Value
escapes onto a power-clear side even if it grazes a wire (HARD → cosmetic). **Clean
win, zero regressions:**

| fixture | before | after | Δ |
|---|---|---|---|
| **opamp_inverter** | (0,1,10,5) | **(0,0,10,5)** | −1 HARD — **matches gold (0,0,…)** |
| **four_sided_chip** | (0,2,14,10) | **(0,1,14,10)** | −1 HARD — **matches gold's HARD (1)** |
| **crystal_rotated** | (0,4,6,7) | **(0,3,6,6)** | −1 HARD −1 cosmetic |

After Step A, **4/8 fixtures match-or-beat gold on HARD** (mcu 0 vs 2, crystal_load
beats, opamp 0=0, four_sided 1=1). Remaining power-over-annotation HARDs are GND
symbols on an IC's Value (crystal_rotated, four_sided) — the IC is ringed by power
on all sides so its Value has no power-clear side; the hand refs carry these too.

**Step B — power yields to annotation defaults (`joint_power_annotation`, default
OFF).** Add each part's DEFAULT Ref/Value boxes to the power occupancy as SOFT
obstacles so a power glyph steps aside (within its stub tier) for the annotation.
Measured **net-negative**: didn't clear the target GND-over-IC-Value cases (the GND
can't clear them within its tier either) AND **regressed mcu 0→1 HARD** + bq25622
+3 cosmetic — the now-familiar cascade (moving a power anchor changes what the
serializer's annotation placer then does). Kept opt-in OFF, like `power_avoid_wires`.

**Conclusion on "true joint":** a SEQUENTIAL pipeline can't move power for
annotations without cascade. A genuine joint optimizer would place each part's
power stub + annotation TOGETHER (small per-part combinatorial search) while
holding the cross-symbol power constraints (dense_anchor / shorts) — a per-cluster
joint pass, materially bigger than the current two-stage flow. The cascade-free
half (annotation-adapts, Step A) is shipped and captured most of the available
HARD. `_GD_FLOOR` lowered for opamp/four_sided/crystal_rotated; 169 tests pass.

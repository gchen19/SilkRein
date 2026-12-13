# sch_gd — Measurement Redesign (per-stage scorecards vs the reference corpus)

**Date:** 2026-05-26
**Branch:** `schematic-gd`
**Companion to:** `sch_gd_status_and_orchestration_2026-05-26.md` (the root-cause doc)
**Decision taken:** of the two forks the status doc posed — *small optimizations*
(better occupancy/bbox) vs *rethink how we measure each component* — we are doing
**measurement-first**. This doc is that rethink.

---

## 0. TL;DR

The "1 forward, 2 back" churn is a **measurement** problem before it is an
architecture problem. Today there is exactly **one** quality signal (the lex
tuple), it is **global**, it is evaluated **only at the end**, and — the finding
that reframes everything — **the gate scores a weaker artifact than the one that
ships.** Fix the measurement and the churn becomes attributable; then the
occupancy fix and the pipeline refactor can proceed with a net under them.

---

## 1. The core finding: the gate scores a different artifact than ships

`glue.run_on_spec` gates on `score_pool(_to_pool(...))` — a **light internal
pool** containing only bodies + wires + subsystem regions + pin tips. It omits
labels, power-symbol glyphs, no-connects, and most real geometry. The production
scorer `score_schematic(<serialized .kicad_sch>)` sees all of it.

Measured on sch_gd's **own** output (2026-05-26):

| fixture | light pool (gated on) | serialized (ships) | hand ref |
|---|---|---|---|
| bq25622_charger | `(0, 0, 0, 7)` | **`(0, 12, 17, 26)`** | `(0, 0, 10, 3)` |
| dual_ldo_power_tree | `(0, 2, 0, 1)` | **`(0, 23, 9, 17)`** | `(0, 0, 7, 3)` |
| opamp_inverter | `(0, 0, 1, 7)` | `(0, 3, 9, 13)` | `(1, 3, 10, 17)` |
| signal_bus_crossing | `(0, 0, 3, 2)` | `(2, 3, 19, 19)` | `(7, 36, 22, 21)` |
| mcu_quad_decoupling | `(0, 0, 0, 5)` | `(0, 9, 12, 18)` | `(8, 13, 25, 29)` |

The pipeline believes bq25622 is clean (`0` HARD); the shipped artifact has
**12 HARD**. The lex tuple is not "blind to legibility" so much as **blind to its
own output** — it is scoring a model of the schematic, not the schematic.

**Implication:** the highest-leverage measurement fix is not a new legibility
term. It is to **gate on the serialized artifact's production score**. That alone
surfaces the 12–23 HARDs the pipeline currently cannot see (almost certainly the
label / power-glyph collisions the light pool drops).

## 1b. Two corollary findings

- **The reference carries HARDs by design.** On opamp / signal_bus / mcu, the
  hand reference has more lethals+hards than sch_gd's serialized output. "Drive
  the lex to zero" is therefore the *wrong universal target*: good schematics
  accept 2–4 HARDs for tight clustering (project memory: *hand_wired vs
  autoplacer findings*). The gate target must be **reference-relative**.
- **`ws_net` is inert.** The net-aware whitespace term is `0.00` on all 8
  fixtures — computed, reported, gating nothing, non-discriminating on this
  corpus. It is dead weight in the current scorecard until calibrated or cut.

---

## 2. The per-stage measurement model

The objective is not one number — it is a **scorecard**: one metric vector per
pipeline stage, each comparable to the reference. A regression then localizes to
the *stage whose metric drifted*, not to "the render looks worse."

`run_on_spec` executes this actual stage order (per the status doc §3a):

| # | Stage (glue) | Output it owns | Per-stage metric(s) | Reference target |
|---|---|---|---|---|
| 1 | `group` (Step 8) | LayoutPlan: blocks, flow | n_blocks; partition agreement | spatial-cluster partition of hand refs |
| 2 | `place` (Step 6) | part positions | HPWL; body-overlap count; aspect | hand HPWL (ratio), 0 overlaps |
| 3 | `pack/snap/recenter` | final positions | on-grid %; off-page count; block-bbox overlaps | 100% on-grid, 0 off-page |
| 4 | `templates` (Step 5) | motif re-place + wires | #applied vs expected; pins still connected | motifs present in hand ref |
| 5 | `classify` (Step 4) | wire/label/power/port | the 4 counts; wire↔label split | hand ref wire/label split |
| 6 | `route` (Step 7) | wire segments | %clean-routed vs label-fallback; unroutable; wire-through-body | 0 wire-through-body |
| 7 | `power/complete` | power syms, no-connects | **cross-net bridges (the short)**; flow side; #no-connect | 0 bridges, flow-correct |
| 8 | `serialize+score` | the artifact | **production `score_schematic` lex** (NOT light pool) | reference lex (relative) |

Reference targets come from the `hand_wired.kicad_sch` final state: positions →
HPWL & spatial grouping; wire/label split → classify target; power placement →
flow side; final lex → the reference-relative gate. Each terminal quantity maps
back to the stage that owns it, which is what makes attribution work.

Most of these are already computable **from `RunResult.diag` + `RunResult.counts`
+ a serialize-and-score pass** — the diagnostics layer already records
`placement/nonoverlap_residual`, `grouping/block_pack`, `routing/clear`, etc. The
scorecard is a structured read over the trace the pipeline already emits, plus
one real serialize+score pass.

---

## 3. What this is NOT

- Not a new objective function for the optimizer (yet). It is **observability**:
  measure each stage truthfully against the reference, so we can *see* which
  stage regresses. Re-weighting the gate comes after we trust the measurements.
- Not the pipeline refactor (status doc rec #1). But it is its precursor: once
  each stage has a typed metric vector + a golden snapshot, converting the
  in-place stages to immutable hand-offs is mechanical and regression-safe.
- Not per-fixture cosmetic polish. That resumes only on top of a gate that
  doesn't lie.

---

## 4. Implementation plan

1. **`sch_gd/scorecard.py`** — `StageScore` dataclass + `score_stages(res, spec,
   hand_sch=None) -> list[StageScore]`. Computes the §2 metrics from
   `res.diag`/`res.counts`/`res.score`, performs one serialize→`score_schematic`
   pass for the *real* final lex, and joins reference targets when `hand_sch` is
   given. Pure, no behavior change to `run_on_spec`.
2. **`scripts/sch_gd_scorecard.py`** — runs `score_stages` over the 8 fixtures,
   prints a per-stage table with reference deltas + a verdict per stage. Replaces
   the "trust the lex row" view of `run_sch_gd_pipeline.py`.
3. **Golden regression test, anchored on the hand-wired references.** The golden
   is NOT a snapshot of sch_gd's own output — it is the **hand-wired layout**
   (`_HAND_GOLD`), the authoritative "what good looks like". sch_gd is judged by
   its *gap to gold*. A ratcheting floor (`_GD_FLOOR` = where sch_gd sits today)
   guards against backsliding and forces the floor *down* toward the gold as the
   pipeline improves. Plus absolute invariants (on-grid, on-page, no body/pin
   crossings, **no cross-net bridges**) and a `test_hand_gold_is_clean` guard so a
   bad fixture regen can't corrupt the target. *(Implemented: `scorecard.py`'s
   `hand_reference_metrics`, `tests/test_sch_gd_scorecard.py`. Post-merge the hand
   references are electrically clean on all 8; sch_gd meets gold on 0/8 today —
   gaps from 3 hard (opamp) to 23 hard (dual_ldo), plus 2 real bridges in
   signal_bus, now an xfail'd tracked bug.)*
4. **Fix #1 (gate on the real artifact)** — once the scorecard exists, switch the
   pipeline's accept signal from the light pool to the serialized score, with the
   scorecard watching so we can prove it doesn't regress other stages.

`run_sch_gd_pipeline.py` and `corpus_discriminator.py` stay (sweep + old-autoplacer
calibration), but note: **the discriminator's "machine" column is the OLD
`cluster_autoplacer`+`build_sch`, not sch_gd** — it motivated the redesign and
does not measure the new path. A follow-up points it at sch_gd's serialized output.

---

## 5. What this de-risks

- The recurring GND/VCC short (status doc §3b) becomes a **named metric** (stage 7
  cross-net bridges) that a test guards — it can no longer reappear silently.
- The "improved the render but failed the test" inversions (§3d) stop, because the
  gate scores the artifact the eye sees, reference-relative.
- The occupancy-model unification and the pipeline refactor both proceed against a
  scorecard that attributes any regression to its stage.

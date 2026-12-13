# Next-session kickoff — SR-192 dense-IC label crowding + the SR-107/SR-112 label-quality re-baseline

**Status 2026-07-11 (ralph-loop close-out):** the tractable enhancement backlog is
merged (PRs SR-199–SR-209/SR-211; 21 issues closed — see memory
`issue_sweep_ralph_20260711`). What remains on the sch_gd legibility arc is the
**research pair** this doc scopes: the placement-bound dense-IC label bulk
(SR-192, 69% of the honest floor) and the label-quality defects that today's
session root-caused to three specific code sites (SR-107, feeding SR-112). They are
one session because they share one instrument: a **golden re-baseline + full
gate train**, run against the now-merged held-out corpus (SR-190) as the honesty
check.

Read this before touching the label/placement code. Every claim below is
grounded in a measurement from 2026-07-11 (commands included), not a grep.

---

## 0. Why these two together

- Both change emitted geometry ⇒ **neither is byte-safe** ⇒ both pay the same
  price: golden re-records + per-fixture lex evidence + the full train
  (~70–80 min). Paying it once for the pair beats paying it twice.
- The SR-107 fixes are the *small, fully-located* half — they de-risk the session
  (guaranteed landings) while SR-192 is the open-ended half.
- The re-baseline was already shelved once (2026-07-08, S7/S8 — see
  `sch_gd_remaining_slices_20260707`) *because* it wasn't worth doing for one
  lever. It is worth doing for: 9 fixtures' horizontalizer wins + the SR-107
  lever unblock + whatever SR-192 lands.

**Precondition (check first):** SR-194 (golden/deselect sync across
greenfield / main) — a parallel session was actively working
`fix/194-sync-greenfield-deselect` on 2026-07-11. **Do not start re-recording
goldens until SR-194's landing state is known**, or you will re-baseline against
a tree whose baseline set is about to change under you. Also decide the branch
question in §5 first.

## 1. SR-192 — what the 69% actually is (and is not)

From the 2026-07-05 detector-gaps session (memory
`sch_gd_detector_gaps_20260705`): honest floor = **215**, of which ~69% is
`label_over_pin_text` on **dense real ICs** (adp5052, tps59124, tps546c25
class). What it is NOT: placeholder pin-number noise — fix A + S4 already hide
those (61 → 10, shipped via PR SR-198).

The residual is **placement-bound**: a 40-pin regulator's left edge has more
net labels than the pin pitch has room for; no label-side lever can fix a
column that physically lacks lateral space. The issue's two sketched directions
(deliberately "explore, not prescribe"):

1. **Label-lane gutters in the placer** — reserve pitch-aware lateral space
   per dense pin side as a first-class constraint in `solve_layout`, so
   companions/wires don't occupy the lane the labels need.
2. **Outward label lanes** — route net labels to a per-side lane (stub +
   aligned column outside the congestion), i.e. accept longer stubs to buy
   legibility.

Acceptance is now REAL: the held-out corpus is on `main`
(`tests/datasets/held_out/`, PR SR-199) with dense-IC boards the levers were
never tuned on. A SR-192 lever that only helps the tuning corpus is a Goodhart
result — the held-out scorecard (`scripts/pcb_to_spec.py validate`) is the
honesty check, per `run_diag_detectors_before_clean_claim`.

**Start here (measurement before design):** for adp5052/tps59124/tps546c25 +
2 held-out dense boards, dump per-pin-side counts: pins, labels, available
lateral mm, overlap area. That table decides gutter-vs-lane (or both). No lever
until the table exists.

## 2. SR-107 fix 1 — the R3 horizontalizer flips clean verticals INTO overlaps

`layer1_geometry/wire_label.py::_horizontalize_net_labels` (R3,
gold-validated 2026-05-31) forces every vertical net label horizontal,
choosing rot 0 vs 180 by overlap cost — **but never compares against keeping
the vertical**. Measured on bjt_current_mirror (lever ON): a slide-cleared
vertical label was flipped into a 3.25 mm² body overlap
(`c0=3.25 c180=3.25` vs `c90=0.00`).

The guard (drafted 2026-07-11, reverted — keep vertical iff
`min(c0,c180) > c_keep and min(c0,c180) > 0`) is correct but **fires on 9
corpus fixtures**, i.e. those goldens *currently carry* labels R3 rotated into
measured overlaps:

```
back_to_back_fet, bq25622_charger, indicator_not_anchored,
instrumentation_amp, mosfet_gate_drive, mosfet_low_side_switch,
rc_lowpass, rc_snubber, regulator_with_fb_and_indicator
```

Re-baseline protocol per fixture: re-record golden under
`SCH_GD_UPDATE_GOLDENS=1`, prove `lex_non_regression` (invariants (B):
new ≤ old componentwise), and **render + eyeball** each (a vertical label is
only a win when the horizontal genuinely overlapped — verify with the
annotate-defects overlay, not the lex alone, per `dont_trust_lex_tuple_alone`).
Note the combo re-record pays the slow selection sweep — re-record emit goldens
only where the combo is unchanged.

## 3. SR-107 fixes 2+3 — the two remaining HARD generators (both located)

**Fix 2 — pin-tip label connection pad reaches back over the body.**
The Qref.B label anchors AT the pin tip (rot 0, justify left — outward is
correct; `pin_outward_unit` is mirror-aware), but its faithful bbox includes
`LABEL_CONNECTION_PAD_MM` reaching BACK over the body's edge → 2.83 mm²
`label_inside_body` HARD. The slide pass cannot fix it because
`_LABEL_HARD_KINDS` **deliberately excludes bodies** (the graze rationale in
`wire_label.py`) while `diagnose` scores over-graze body overlap as HARD.
Fix: a **thresholded** own-body trigger — slide the anchor outward along
`_LABEL_SLIDE_MM` only when own-body overlap exceeds the graze threshold.
This is different from the rotation-choice concern the exclusion comment
guards against; keep sub-graze contact exempt (opamp_inverter's
zero-penalty pin-graze precedent).

**Fix 3 — power-glyph placer is annotation-blind.** The GND glyph lands on
Qout's `[Value] MMBT3904` text (1.23 mm² `label_over_annotation` HARD). The
`label_slide` pass slides *labels* off annotations; nothing does it for
*glyphs*. Fix: add part-annotation bboxes (Reference/Value, subsystem titles)
to `_place_power_keepout`'s obstacle set (or extend the slide pass to
`PowerSym`).

**Then the payoff:** enroll `current_mirror` as the rank-14 trigger-only Lever
(declaration already drafted in the 2026-07-11 session — modeled on
`coupled_mirror`; strict trigger fires on bjt_current_mirror alone, decoys
pinned in `test_current_mirror.py`). Gate: lever-ON must reach
`(0,0,·,·)` from today's `(0,2,4,4)` (OFF = `(0,0,6,6)`), else the guard keeps
rejecting it. Re-measure with:

```
_build_candidate(spec, circuit, {'port_labels': True, 'current_mirror': True})[3]
```

Renders for both defects: `kicad_mcp/renders/schematic/2026-07-11/issue107-current-mirror/`
(moved to the main checkout; issue-comment paths are stale).

## 4. SR-112 — the aesthetics measuring stick already exists

The 26 hand-authored `good_placement.kicad_sch` references sit on branch
`motif-good-placement-refs` @ `9064e797` (off greenfield, unpushed per the
issue comment). Fixes 1–3 above are exactly the defect classes those refs
never exhibit. After landing them, re-run the emit-vs-ref comparison
(`MOTIF_SPRINT_LOG.md` 2026-07-01 method) and record movement on SR-112 — no
new mechanism needed, just the measurement.

## 5. Decisions to make BEFORE coding

1. **Branch.** `wire_label.py`/`occupancy.py` have diverged between `main`
   and `greenfield-sch-motif-library`; the SR-107 measurements were made on
   greenfield (where the motif fixtures live), SR-192's dense-IC fixtures live
   on main-based corpora. Recommendation: do SR-107 fixes on greenfield (its
   fixtures gate them), SR-192 on main — but confirm the R3 pass hasn't drifted
   between the two before porting anything.
2. **SR-194 landing state** (see §0) — re-baseline only against a settled
   golden set.
3. **Train budget.** Full tier (~70–80 min) at least twice: once after the
   SR-107 trio + re-records, once after any SR-192 lever. Don't edit product
   files while a train runs; don't wrap it in `timeout`; the /tmp flock
   queues box-wide.

## 6. Session lessons that bit on 2026-07-11 (do not repeat)

- **Byte-identity is measured, not assumed**: run the emit-golden fast gate
  and DIFF the failure set against the 21 documented golden-gap fixtures
  (`ci_deselect` group 1) before attributing failures to your change. Don't
  pipe the run through `tail -3` — you lose the failure list.
- **Perf claims**: controlled interleaved same-process A/B only
  (`controlled_interleaved_ab_not_cross_load`) — box load dominates
  cross-load comparisons.
- The early-snap idea for on-grid work is dead: `snap(snap(x)+dx) ≠
  snap(x+dx)` (differential rounding) — the invariant gate from PR SR-203 is the
  guard; don't resurrect the snap.

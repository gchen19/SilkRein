# T5a — AGND/PGND split + single-point tie · ✅ SHIPPED (Phase 17 session 5, C2)

**Status: SHIPPED.** The grader gap that deferred this is closed and the lever +
beats-baseline gate are built. Sibling of the **T5b between-pins** lever.

> **Re-measured 2026-12-20 (#391).** The percentages below are **old-solver
> numbers**: the DC solver then modelled a track over its own pour as a separate
> wire joined to the sheet only at its ends (fixed in #347). With the fixed solver
> (outline mesh, `grade_ground_coupling`, same references):
>
> | board | solid | notched slot | necktie before #391 | necktie after #391 | two-region split |
> |---|---|---|---|---|---|
> | single-IC fixture (`phase17_slot_ground`, U1.4 → U1.5, ref C2.2) | 0.218 mOhm | 0.158 (−27 %) | 0.239 (**+10 %, worse than solid**) | **0 (−100 %)** | — |
> | TPS61235 `tps61235_split` (U1.1 → U1.5, ref C2.2) | 0.262 | — | 0.063 (−76 %) | **0 (−100 %)** | — |
> | two-IC fixture (`phase17_split_ground`, U1.2 → U2.4, ref C2.2) | 0.079 | — | — | — | 0.0079 (−90 %); **0 since #444** |
> | same, `tie_pad` C1.2 (behind the regulator, ref C1.2) | 0.159 | — | — | — | 0.288 (**+81 %, worse than solid**); **0 since #444** |
>
> The necktie's tie track used to run over the power half, so the halves met where
> it left that copper (beside the PGND pad), not at the star pad. Since #391 the
> power half's pour is cut back round the tie (`pcb/necktie_channel.py`) and the
> analog half meets it only at the star pad: a current-free dead branch, `Z_t = 0`
> whatever the star pad's distance from the slot line. A tie pad no channel can
> isolate is refused and poured as the notched slot, with a warning. The
> two-region `split` tie had the same flaw — it crossed its main island to the
> island's edge — and since #444 uses the same channel: the main island is cut back
> round the tie, which runs straight to the isolated island, or out of the main
> island and along its edge. A tie it cannot isolate keeps the old track and is
> reported (`pour_skipped` reason `split-tie-not-isolated`, plus a warning).


- **C2 slice 1** (`f2d2c1e`) — the DC transfer-impedance **coupling grader**
  (`recipes/coupling_grader.py`), the metric this was waiting on (below, "What
  would unblock it").
- **C2b** (`979f02a`) — `PourSpec(shape="split")` + `_emit_pour_specs`: two
  same-net island regions + a single-point **tie** track; refuses overlapping
  regions (the single-IC AGND/PGND case — see "Why it doesn't drop in", point 1).
- **C2c+d** (`48b301e`) — `tie_pad` anchor + compiler passthrough + the
  purpose-built mixed-signal star-ground fixture
  (`tests/datasets/phase17_split_ground`) + the **beats-baseline acceptance gate**
  (`tests/test_coupling_split_acceptance.py`): split `Z_t=0` (the analog region is
  a current-free dead branch off the grounded tie) vs solid plane `Z_t>0` →
  `compare_coupling.isolation_improved`, ~100% reduction. DRC-clean; expressible
  via the recipe path.

- **Pin-role isolate binding** (`74e13a6`) — `PourSpec.isolate_signal_roles`: a
  recipe declares the isolated region by the analog sub-circuit's net roles
  (IN/FB/CC); the binder resolves them to the ground pads of the bound IC + every
  part on those nets ("isolate the ground of the analog domain") and fills
  `isolate_pads` at compile time. Board-agnostic. (`tie_pad` stays a concrete
  declaration — the tie is to the power-side star, not the analog IC's domain.)

- **Single-IC slot split** (`82b13cb`) — `PourSpec.shape="slot"`: when AGND/PGND are
  pins on one IC their bbox islands overlap, so `"split"` refuses. `"slot"` pours ONE
  plane with a slot between the isolate cluster and the rest, leaving a tie neck.
  Beats the solid plane on `Z_t` (~14% on the single-IC fixture, `isolation_improved`)
  — milder than the two-region split's ~100% (the neck still conducts), but it covers
  the single-IC datasheet topology the two-region split can't. ⚠ Win is
  geometry/reference-sensitive (neck placement heuristic; reference = a power-side
  star pad); role-based isolate on a single IC with two ground pads can't pick AGND
  alone yet → slot recipes use explicit `isolate_pads`.

- **Role-based isolate for the single-IC slot** (`dd6ab80`) —
  `PourSpec.isolate_ground_role` (e.g. `"AGND"`): the binder resolves `pin_map[role]`
  to the IC's analog-ground pad for the isolated region, leaving the PGND pad in the
  main region. On the single-IC fixture `isolate_signal_roles=["OUT"]` +
  `isolate_ground_role="AGND"` → `{U1.5, R1.2, C3.2}` (PGND `U1.4` excluded),
  board-agnostic; the role-derived slot still beats the solid plane.

- **Necktie-anchored slot** (`31a1603`) — `shape="slot"` + `tie_pad`: fully sever
  the plane into a power half + an analog half along the inter-cluster line and join
  them with ONE tie track anchored at the star pad (L-routed to a clear plane edge so
  it clears the single IC's pads). The analog half becomes a current-free dead branch
  → ~30% Z_t reduction on the single-IC fixture (2× the notched neck's ~14%). Not the
  two-region split's ~100%: the star pad sits a few mm off the slot line (the IC), so
  the analog half ties into the power copper at the slot, not at the reference — an
  honest geometric limit (a star on the slot line → ~0). *(Old-solver numbers; the
  ~30 % was the solver's artefact — the fixed solver read +10 %, worse than solid. The
  "geometric limit" was the tie track running over the power half, fixed in #391:
  now 0, see the note at the top.)*

## Visual proof — F.Cu top copper (the GND pour)

⚠ **Synthetic demonstration fixtures**, not real parts: generic **SOIC-8 / SOT-23-5
/ 0805 / 0402** footprints with placeholder values (`REG-3V3`, `OPA`) — NOT the
RWL0009A or any specific IC. Pin roles (VIN / PGND / AGND / VOUT) are assigned to the
generic footprints to exercise the coupling grader on a clean, legible geometry. Red
= the GND copper pour; white outlines = pads. The Z_t numbers are real measurements
on these boards — they prove the *mechanism + grader*, not datasheet fidelity. (A
real-part demonstration is an open follow-up.)

The single-IC isolation spectrum (one IC carrying both AGND + PGND) plus the two-IC
star split, top copper:

| Solid plane — baseline (finite Z_t) | Notched slot — neck at top edge, ~14% (old solver; 27 % now) |
|---|---|
| ![solid plane](renders/t5a_split_pours_20260607/1_single_solid_plane.png) | ![notched slot](renders/t5a_split_pours_20260607/2_single_notched_slot.png) |
| **Necktie slot — two halves + bottom tie, ~30% (old solver; pre-#391 render, the pour now stops short of the tie)** | **Two-IC region split — two islands + tie, ~100% (old solver; 90 % now)** |
| ![necktie slot](renders/t5a_split_pours_20260607/3_single_necktie_slot.png) | ![two-region split](renders/t5a_split_pours_20260607/4_twoIC_region_split.png) |

Open follow-ups (not blocking): a solar_charger U3 real-board demonstration; openEMS
AC cross-check (not installed). Original scope follows.

---

This is the *structural* half of T5 the kickoff flagged "high · longer-horizon";
the investigation below is why it was deferred, and exactly what unblocked it.

## What the datasheet asks for

The TPS61235 / BQ25622 layout guidelines separate the **analog ground** (around
the AGND pin + the FB/CC sense parts) from the **power ground** (around the PGND
pin + the hot-loop caps), joined at a **single point near the IC**. The goal is
*noise isolation*: the high-di/dt power-return current never flows through the
quiet analog-ground copper, so it can't modulate the feedback reference.

## Why it doesn't drop into the current pipeline

1. **It's split *copper*, not split *nets*.** On the worked fixtures AGND (pin 5)
   and PGND (pin 1) are **separate IC pins on the same `GND` net** — the board
   merges them (`{"name":"GND","nodes":[["U1","1"],["U1","5"],…]}`), and the
   binder's ground fallback (`GROUND_ROLE_ALIASES`) resolves both AGND and PGND to
   that one net by design. So the split is a *layout* construct (two GND copper
   regions tied at one point), not two nets. Realizing it needs the pour generator
   to emit **two islands on one net** + a single bridging tie — new machinery
   (today a net gets one pour outline; `_emit_pour_specs` keys zones by `(net,
   layer)`), plus a rule that keeps the two islands apart *except* at the tie.

2. **⭐ The benefit isn't gradeable with the shipped tools — this is the real
   blocker.** T5b ships because its win is a *geometric distance* the placement
   grader already measures (the bridge span). T5a's win is **AC noise isolation**:
   keeping power-return current density out of the analog region. The repo's
   graders are DC / geometric:
   - `pour_grader` (DC current-spreading R) and `analyze_reference_plane_continuity`
     (C5) would both score a split GND **worse** — less continuous copper, higher
     spreading R — the *opposite* of the intended win.
   - `mounting_loop_inductance` is per-cap loop, blind to ground-region coupling.
   There is no current-flow / impedance-coupling metric that would show the split
   beating a solid plane. Shipping it would violate the cardinal rule (untested
   against its oracle) or, worse, regress the existing pour grades.

## What would unblock it (concrete)

- ✅ **A coupling grader — BUILT (Phase 17 session-4 C2).**
  `authoring/recipes/coupling_grader.py` realizes option (a): a DC nodal solve on the
  existing `analysis.pdn` resistor mesh (`_node_voltages`). It injects the hot-loop
  return current at the PGND pad, grounds the board at the single-point tie/star, and
  reads the **DC transfer impedance** `Z_t = V_victim/I` at the analog (AGND/FB) pad.
  A split + single-point tie keeps the AGND region a current-free branch off the
  grounded tie → `Z_t → 0`; a solid plane spreads the return current under the analog
  pad → finite `Z_t`. **Lower is better isolation** — the opposite of what the
  DC-spreading / continuity graders reward, which is exactly why this one can grade
  T5a. `compare_coupling` is the anti-Goodhart gate (split must beat solid on `Z_t`).
  Validated in `tests/test_coupling_grader.py` (synthetic split << solid + real-PCB
  smoke). The openEMS field path (option b) remains a future cross-check.
- **Split-copper pour modeling.** A `PourSpec` that emits two regions for one net
  (keyed by pin-group, not just net) + a single-point tie (one via/bridge at a
  declared location), and a keep-apart rule between the two regions.
- **A fixture where it's demonstrable.** The current 4-layer boost has merged GND
  copper; the split needs the analog parts (FB/CC) clustered away from the power
  caps so the two regions are physically distinct — solar_charger's full U3, or a
  purpose-built split-ground fixture.

Until the coupling grader exists, T5a is a proxy with no oracle — exactly the
sch_gd / RUDY failure mode the discipline guards against. **T5b (between-pins)
carries the shippable T5 win;** T5a waits on the grader.

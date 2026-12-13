# Result: density-driven back-side relocation — algorithm built, routing hypothesis REFUTED

**Date:** 2026-06-24 · **Branch:** pcb-pipeline-dev
**Scope:** `design/auto_backside_density_scope_2026-06-23.md` (the plan this tests).
**Goal driver:** max38641's inductor connection won't route; hypothesis (user +
scope doc) = it's "largely because some components aren't put on the bottom", and
the fix is to **algorithmically** decide which non-critical parts move to the back,
by priority of importance.

> **Correction (2026-12-10, SR-3506).** Reason 2 below has the mechanism wrong.
> KiCad does not mirror a `B.Cu` footprint on export or on read: the flip is
> stored in the file (footprint-local `y` negated), and the emitter was writing
> front-side offsets for a back-side part — the land pattern's mirror image.
> The fix is in the emitter and in `catalog_entry(part)`, not a negated pad-x;
> a two-pad chip part's pads sit on the local x axis and do not move at all, so
> the `side="opposite"` boot-cap path and the bq orientation metric are
> unaffected. See `LIMITATIONS.md` ("A back-side part is stored the way KiCad's
> flip stores it").

## What shipped (the algorithm — solid, tested, default-OFF)

`authoring/pcb/backside.py`:
- **`classify_backside(bound, circuit)`** — per-part criticality verdict. Critical
  (stay top): IC, inductor (SW node), hot-loop decaps, output caps, AC-sensitive
  feedback/sense passives (FB/SET/SENSE/COMP/REF/soft-start). Eligible (may move):
  config/strap/pull-up resistors and bulk reservoirs. Role comes from the recipe
  companion binding; for parts the recipe never declared (a stray EN pull-up), it's
  inferred from the ref prefix. A DC config strap that is a keepout *victim* (RSEL)
  is still eligible — moving it to the back only *increases* its SW isolation.
- **`select_backside_relocations(...)`** — eligible parts ordered least-critical-first.
- **`preservation_via_count(current_a)`** — 1 via for a signal/strap, IPC-derived N
  for a current rail (monotonic).
- Wired into the placer (`BoardPlacerConfig.backside_relocate_refs`) + build
  (`build_project(relocate_backside=True)`), flag-gated, default OFF (byte-identical;
  89 corpus/placement/intent tests green). Unit tests: `tests/test_backside.py` (5).

Verdicts are correct: on max38641 the classifier keeps U1/L1/C1/C2/C3 top and
selects exactly the two non-critical resistors (R1 RSEL, R2 EN) for the back.

## Why the routing hypothesis is REFUTED (the honest finding)

Relocating the eligible parts does **not** reliably improve routing, and on a
congested board it makes it **worse**:

| board | eligible parts | unrouted relocate=OFF | unrouted relocate=ON |
|---|---|---|---|
| max38641 | R1, R2 | 1 | 1 (was 0 once — **FR noise**, see below) |
| tps65263 | R10, R11 (of 33) | 16, 16 | **19, 19 (worse)** |
| adp5052  | R11 (of ~30)      | 18, 18 | 18, 18 (no change) |

Three independent reasons, each measured:

1. **The eligible set is small on real boards.** The congestion comes from the
   *critical* parts (FB dividers, output caps, multi-rail decaps), which correctly
   stay top. tps65263 has 33 companions but only 2 are non-critical; adp5052 only 1.
   Moving 1–2 strap resistors can't relieve congestion the critical parts create.

2. **The B.Cu emitter emits the routed copper as the MIRROR of the intended
   layout.** KiCad mirrors a `B.Cu` footprint across X on DSN export (you view it
   through the board), but `pcb_writer._emit_pad` leaves the pad-local x un-negated
   and `analysis.pdn._parse_pads` doesn't mirror either. So the placer/scorer and
   the autorouter disagree on where a back part's pads are: the routed copper lands
   at the mirror of where the algorithm placed the part → relocated parts add
   detours instead of clearing lanes. Negating pad-x in the emitter fixes the
   inconsistency BUT shifts the proven `side="opposite"` boot-cap path and regresses
   bq's orientation metric (m3_orient 1.0→0.909) — so it needs its own scoped change
   + gold re-baseline. **This is the prerequisite: relocation can't pay off until
   back-side copper is emitted where the placer intends.**

3. **Freerouting is non-deterministic on a marginal net.** max38641's VOUT trace
   runs from the inductor's pad (far left) to the output cluster (far right) — a
   full-board crossing. The same copper routed 0 unrouted on one FR run and 1 on
   another (identical board, different run). The relocation signal is below this
   noise floor on this board.

## The real max38641 residual

The inductor's VOUT pad faces **away** from the output cluster (L1 pad2 at the far
left, the VOUT cluster on the right), so VOUT must cross the whole board. That is an
inductor **orientation/placement** problem, not a back-side problem — the robust fix
is to orient/place the inductor so its output pad faces the output cluster (short
VOUT), which the compactness work (`node`/loop terms) is the right lever for.

## Corrected next steps

1. **Fix the B.Cu mirror emission** (negate pad-x for back parts) as a scoped change
   WITH the gold re-baseline (the bq m3_orient metric is measuring the un-mirrored
   fiction — re-baselining it to the true mirrored geometry is the correct move).
   Relocation is inert/harmful until this lands.
2. **Inductor output-pad orientation** for max38641 (the actual inductor-route fix).
3. Only then re-test density relocation on the congested boards, and gate it on a
   real top-congestion signal (it must not fire when the eligible set is too small
   to help — today it can only hurt).

The classifier/priority algorithm is the reusable deliverable; the relocation flag
stays OFF until (1) lands.

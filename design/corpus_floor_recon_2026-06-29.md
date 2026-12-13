# No-gold corpus floor recon — FR-free placement+DRC map (2026-06-29)

**Branch:** pcb-pipeline-dev. **Companion to:** `placer_next_session_kickoff_2026-06-29-spoke.md`.
**Purpose:** before chasing the tps65263 routing frontier, map the *whole* no-gold
corpus for cheap deterministic (non-FR) placement wins. Harness:
`scratch/_corpus_recon_2026-06-29.py` (best-seed build on the real route plan →
KRT `diagnose_routability` + DRC violation-type histogram; read-only, no Freerouting).

## The map (best seed, `route_nets=["*","!GND"]`, unrouted board)

| board | score | KRT failed | pl_bound | DRC (non-expected) | read |
|---|---|---|---|---|---|
| tlv70033 | 0.672 | 0 | 0 | — | clean |
| tps59124 | 0.806 | 2 | 0 | **annular_width×12, drill_out_of_range×12, via_diameter×12**, silk_overlap×1 | via-geom cluster (⚠ owned by parallel session) |
| lt3045 | 0.989 | 2 | 1 (PG) | — | frontier (FR-gated) |
| adp5052 | 0.818 | 3 | 1 (BST1) | silk_overlap×1 | frontier + placement-bound silk |
| max38641 | 0.953 | 0 | 0 | — | clean |
| tps546c23 | 0.749 | 0 | 0 | shorting_items×2, solder_mask_bridge×4, clearance×2 | **footprint-intrinsic — NOT a placement win** |
| stm32l451 | 0.928 | 0 | 0 | — | clean |
| tps22917 | 0.800 | 0 | 0 | — | clean |
| lt7826 | 0.876 | 9 | 5 | — | frontier (KRT over-reports; FR-gated) |

`via_dangling` is omitted above — it is **expected** on an unrouted board (the
placer's strategic return/wide-net/sense vias dangle until the route + refill ties
them). Not a defect.

## Verdicts (what is and isn't a cheap win)

- **tps546c23 is a dead end for the placer.** Every DRC violation is *intra-U1*:
  adjacent QFN pads (SW↔GND pad12/13, GND↔VIN pad20/21) at `actual 0.0000 mm`, plus
  clearance/mask-bridge against U1's **unnetted thermal pads** (pad 32, 40 `<no net>`).
  These are footprint-definition geometry, not placement — the placer can't move
  individual IC pads. KRT reports `failed=0` (routable). The kickoff's hope that
  tps546c23 had "cheaper placement wins" does **not** pan out.

- **adp5052 silk (R1 ref ↔ R11 ref) is placement-bound, not a pass gap.** The
  ref-silk de-overlap (`_resolve_ref_silk_offsets`) already fans candidates out to a
  **7.0 mm** radial ring; R11 keeping the default means its *entire* fan collides with
  already-committed boxes (a saturated quad-buck neighborhood). Closing it needs
  *moving R1/R11* in the placement — a placement change with routability fallout →
  FR-gated, not a deterministic floor fix.

- **adp5052 BST1 / lt3045 PG / lt7826 (9 failed, 5 pl-bound) are the routability
  frontier**, same class as tps65263's residual. KRT `placement_bound` is a *hint*,
  not ground truth — the standing lesson is **KRT 0-failed ≠ FR win** and KRT
  over-reports (lt7826's "9 failed" almost certainly shrinks under a real FR route).
  None of these can be validated or fixed without a full build→route→refill→count FR
  loop on a **quiet box** ([[feedback_no_concurrent_freerouting]]).

- **tps59124 via-geometry cluster (annular/drill/via_diameter ×12)** is the *only*
  deterministic non-FR floor signal that might be real (strategic fan-out vias whose
  drill/diameter may violate the `jlcpcb_4layer` fab profile's min annular ring).
  **NOT investigated to conclusion** — a parallel session is actively running
  `tps59124` netlist-equivalence tests in the main checkout, so tps59124 is hands-off
  this session. Re-confirm it's not expected-pre-refill before treating as a bug.
  *Box-free code read (done):* the **generic** stitch via is `0.6 mm size / 0.3 mm
  drill` → 0.15 mm annular, **within** `jlcpcb_4layer` limits (min annular 0.13 mm,
  min drill 0.3 mm — `board_spec.py:27`), and tps546c23 (same 4-layer buck plan) shows
  **no** via-geom flags. So the 12-via cluster is **tps59124-board-specific** (a
  recipe-declared via array with custom geometry, not the generic stitcher) — it needs
  a build to dump the offending via stanzas, which can't be done while the parallel
  session owns the board.

## Bottom line

The no-gold corpus placement *floor* is essentially clean. The remaining work is:
(a) the **routability frontier** (tps65263 wide-net escapes + the KRT-flagged nets on
lt7826/lt3045/adp5052) — all FR-gated, quiet-box-only; and (b) one possible
deterministic via-geom bug on tps59124 — owned by another session right now. There is
**no FR-free placement win sitting unclaimed**. tps546c23 is explicitly off the table.

## Ralph-loop fit (assessed, see kickoff request)

A ralph loop needs a deterministic self-verifying oracle + bounded per-iteration
progress. For this frontier:

- **Routability is NOT ralph-safe.** The only fast oracle (KRT) misleads (lesson:
  judge a lever by FR, never KRT/eyeball+DRC alone); FR is ground truth but can't run
  concurrent/unattended and needs a quiet box (~3 min/route). A loop optimizing on KRT
  would ship placements that look good and silently regress FR — the exact
  session-failure mode the lessons document.
- **The deterministic floor is nearly exhausted** — residuals are placement-bound
  (honest dead-ends) or owned elsewhere. Not enough surface for a sustained loop.
- **The one defensible loop shape is a watchdog, not an optimizer:** a corpus
  DRC-floor *regression sweep* that per-board rebuilds and asserts (DRC-clean modulo
  `via_dangling`) ∧ (corpus `(at xyz)` hash stable) ∧ (tests green), and *reports* any
  new floor defect for human triage — never mutating on a proxy oracle. Low value
  until the box is quiet; overlaps the existing gate train. Recommend only if a
  tps59124-style via-geom bug turns out to be systemic across boards.

**Recommendation:** the genuine next work (tps65263 escapes + confirming the FR-gated
nets) waits for a quiet box. Do not stand up a routability ralph loop.

## Quiet-box execution checklist (tps65263 wide-net escapes — kickoff item #1)

User chose: wait for quiet box → do the FR frontier. Quiet = 1-min load < 1.2, no
`freerouting|fr_bench`, no foreign `pytest` ([[feedback_no_concurrent_freerouting]]).
Run from `kicad_mcp/` with `.venv/bin/python`. FR ~3 min/route — sample ≥3×.

1. **Baseline the residual:** `scratch/_fr_count_only.py 3` → expect unrouted≈11, hardDRC
   clean. Confirm stable across the 3 samples (tps59124-style hashseed nondeterminism).
2. **Dump the residual detail:** `scratch/_residual_detail.py` → the per-net unconnected
   breakdown (which IC pad each wide net stops short of).
3. **Diagnose the escape path coverage** — the crux: does tps65263's `bound.wide_nets`
   carry `width_mm`? `generate_wide_net_escapes` **skips `width_mm=None`**
   (`hot_loop.py:431`) — those are inner-link rails routed DOWN to inner copper, not out
   on F.Cu. If LX/VIN/VOUT are width_mm=None, the existing escape never fires for them →
   the fix is a NEW tps65263-specific escape geometry (narrow F.Cu stub or via-in-pad),
   NOT re-enabling `wide_net_escapes` (which REGRESSED 13→29 +7 shorts — dead lever,
   `tps65263_routing_residual_2026-06-29.md`).
4. **Each candidate escape must be DRC-oracle-filtered against the spoke companions** and
   validated by the **full build→route→refill→count FR loop** — a stamp-clean probe is
   blind to router displacement (session-14 BQ lesson). Gold-safe: recipe-scoped to
   tps65263, prove via corpus `(at xyz)` hash that only tps65263 changes
   (`scratch/_hash_placed_corpus.py`).
5. Before deep investment, optionally re-confirm the 11 across FR jar 1.9.0 vs 2.2.4
   (1.9.0 routes some dense nets 2.2.4 refuses — `freerouting` skill).

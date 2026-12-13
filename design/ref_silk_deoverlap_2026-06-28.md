# Ref-des silk de-overlap — designators nudged off a collision (2026-06-28)

**Branch:** pcb-pipeline-dev. **Change:** `pcb_writer._resolve_ref_silk_offsets`
(+ `_ref_text_box` / `_ref_candidate_offsets` helpers) and an `ref_at` override
on `_emit_footprint`; called once in `build_pcb`'s emission loop, gated on
`place_board`. Closes the *measurable* silk symptom of the multi-rail
over-stuffing frontier (kickoff item #1) and the cluster-clearance cosmetic cost
(item #2). Follows the manufacturability-guard pattern of
`design/pad_short_guard_2026-06-28.md` + `design/cluster_clearance_2026-06-28.md`.

## The bug (measured)

Silk Reference designators are emitted at a fixed footprint-local offset
`(0, -1.5)` above the body. On a tightly-packed multi-rail board the recipe fans
a whole channel's companions onto one IC edge; their **courtyards** clear (the
pad-short + cluster-clearance guards see to that) but the designator **text
boxes** — wider than the 0402/0603 bodies they label — collide, tripping KiCad's
`silk_overlap` DRC. Measured, all "Reference field of X || Reference field of Y":

| board | silk_overlap before | after |
|---|---|---|
| tps65263 (triple buck) | **15** | **0** |
| adp5052 (quad buck) | 10 | 1 |
| tps59124 (dual buck) | 4 + **1** from the cluster-clearance nudge | 1 |
| ams1117 / lmr33630 (golds) | 1 each | **0** |

(tps65263 = the calibration board, fully cleared. Two boards keep one honest
placement-bound residual — see below.)

The cluster-clearance nudge's "+1 silk_overlap" cosmetic cost (item #2) is one of
these — and it is now resolved, not just accepted.

## The fix

`_resolve_ref_silk_offsets(parts) -> {ref: (dx, dy)}` is a greedy, **default-first**
pass over the final part poses: for each part in spec order, keep the default
`(0, -1.5)` if its designator box clears every already-committed box, else take
the first candidate offset that does. Candidates are expanding radial rings
(vertical-biased — a designator reads best directly above/below its part) out to
~7 mm for the genuinely boxed-in case. It returns only the **non-default**
offsets; `_emit_footprint` writes the byte-identical literal `0 -1.5` for any ref
absent from the dict.

The designator box is modelled deliberately a touch **larger** than KiCad's
actual stroke extent (per-glyph advance + thickness, width/height swapped at
90/270° body rotation, plus a 0.4 mm clearance margin) so "clears in our
geometry" implies "clears in KiCad's silk DRC". The 0.4 mm margin is calibrated,
not arbitrary: tps65263's stubborn R5/C10 pair sit 2.0 mm apart with a rotated
cross-extent of 1.3 mm, so detection needs `1.3 + 2·margin > 2.0` ⇒ margin > 0.35.

## Gold / no-op safety

The pass runs **only on the placed path** (`place_board=True`) — the hand-emission
path is byte-identical by construction (every `(at 0 -1.5 0)` literal preserved).
On the placed path it is a no-op when no designator collides (empty dict ⇒ literal
default), so a sparse board is byte-identical across runs (`build_pcb` twice ⇒
identical bytes — tested). Where designators *do* collide it improves the board,
**including the golds**: ams1117 and lmr33630 each carried a real KiCad
`silk_overlap` that the pass now clears (0). `validate_placer_vs_golds` is
score-based on footprint anchors — unaffected, since the pass moves only silk
*text* offsets, never part positions. No committed test byte-compares a placed
gold PCB; the full non-freerouting PCB suite passes (the one
`test_solar_rerun_gerber...` blip was environmental — that test exports an
on-disk board and never builds — confirmed passing un-contended and with the
change stashed).

## The honest residual

tps65263 (the calibration board, 15→0) and both golds clear fully. One
`silk_overlap` survives on adp5052 and tps59124: a designator pair my AABB model
clears but KiCad's stroke-polygon DRC still grazes. Chasing it with an
ever-larger margin is whack-a-mole (the model differs from KiCad's exact
geometry) and over-nudges clean boards farther than legibility wants. 15→0 /
10→1 / 5→1 is the manufacturability floor; the remaining defects are
**placement-bound** — the real fix is item #1's multi-session per-channel spoke
placement (the edges shouldn't be over-stuffed in the first place), not more silk
reflow. Reported honestly, matching the guards' "honest boxed-in residual"
philosophy.

## What this does NOT do

This is the silk *legibility* floor, not the placement fix. The 7 transient
`via_dangling` (unrouted strategic vias the router reworks) and the underlying
edge over-stuffing (`side_hint row … overflows the courtyard corners`) are
untouched — that is kickoff item #1 proper, still research-grade / multi-session.

## Self-review follow-ups (`f23e89ef`)

Two correctness/cleanliness fixes after the initial `88a2c297`:
- **Per-silk-side overlap.** KiCad's `silk_overlap` is per-layer, so a back-side
  component's designator can never overlap a front one. The pass now commits boxes
  into per-side buckets (`F`/`B`); an all-front board (the whole corpus + every
  gold) uses one bucket ⇒ byte-identical, but a mixed-assembly board no longer
  over-nudges a back designator off a front one.
- **No negative zero.** `cos/sin` of 90/270° rounds to IEEE `-0.0`, which `:g`
  emits as `-0` (`(at -0 2.6 0)`). The candidate generator now collapses it (`+
  0.0`) so offsets read `0`. Verified: 0 `-0` Reference fields on tps65263, silk
  still 0. (2 new tests: back-side independence, no `-0.0` in the candidate ring.)

## Harnesses (gitignored, `kicad_mcp/scratch/`)

- `_drc_silk_batch.py` — placed-board `silk_overlap` count for golds + the 3
  crowded multi-rail boards (the ground-truth before/after).
- `_diag_silk_residual.py <part>` — the offsets the pass chose + KiCad's residual
  silk pairs for one board.
- `_calib_refbox.py` / `_sim_marg.py` — dump a board's ref centres and calibrate
  the box margin offline against KiCad's known overlap set (fast, no rebuilds).

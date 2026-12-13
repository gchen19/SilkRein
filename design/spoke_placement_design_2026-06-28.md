# Per-channel spoke placement — design notes (item #1, 2026-06-28)

**Status:** DESIGN ONLY (no code). Written while the box was contended (couldn't
build/route). Grounds the kickoff's item #1 frontier in the actual packer
mechanics so implementation can start from a plan, not a blank page.
**Read with:** `design/placer_next_session_kickoff_2026-06-28-silk.md`.

## The problem is geometric, not cosmetic

tps65263 = a 5×5 mm QFN-32 with **33 companions**. Perimeter ≈ 20 mm (4 edges ×
5 mm). 33 parts at ~1–2 mm body each = 33–66 mm of parts to seat against 20 mm of
edge. A **1-D row per edge physically cannot hold them** — every edge overflows:

| edge | row (measured) | overflow |
|---|---|---|
| N | C12 R3 R4 R8 C7 C11 R1 R2 R7 (9) | 9.12 mm |
| E | C8 C4 C5 C6 L1 C1 (6) | 7.64 mm |
| S | C13 C3 R5 R6 R9 C10 L3 (7) | 7.00 mm |
| W | C9 L2 C2 R11 R10 (5) | 3.72 mm |

The silk de-overlap pass (`88a2c297`) cleaned the *legibility* fallout (15→0
silk_overlap) but the parts are still crammed; the routability cost (the 7
transient `via_dangling`, fine-pitch escape congestion) is the real residue.

## Current mechanics (board_placer.py, the per-edge packing pass)

- Each `side_hint` companion is grouped by `(ic_ref, escape_normal u)` into
  `edge_groups` (~line 1353). `u` = the outward edge normal nearest the anchor
  pin (or the hinted octant).
- **Pass 2** (~line 1366) sorts each edge's caps by tangential position and packs
  them **1-D** along the edge: `_pack_row_bounded` assigns each a `lateral` offset
  (along the edge, ⟂ to `u`); the **radial** distance outboard is fixed at `gap`
  for *every* cap in the group (one rank). `_pin_local_target(..., lateral=…)`
  (~line 1442) turns `(lateral, gap)` into a world pose.
- When the hinted row's `need = Σ2·perp_half + gap·(n-1)` exceeds the edge span
  `t_hi - t_lo`, it **relaxes** (`warnings.warn("…overflows the courtyard corners
  …row relaxed")`, ~line 1398) and crams them past the corners. That cram is the
  over-stuffing.

So today: **one outboard rank, unlimited lateral → overflow.**

## Proposed: rank-wrapping (the tractable first lever)

When a hinted row overflows, **wrap the overflow into a 2nd (and 3rd) rank
further outboard** instead of cramming laterally. Each rank sits at radial
`gap + k·rank_depth` (k = 0,1,2…), `rank_depth ≈ max body depth + channel`.
Within `_pack_row_bounded`'s overflow branch:

1. Compute how many caps fit one rank between the corners (`span // pitch`).
2. Split the sorted group into ⌈n/per_rank⌉ ranks; assign each cap a
   `(lateral_within_rank, rank_index)`.
3. Thread a per-cap **radial depth** into `_pin_local_target` (today the radial
   is the scalar `gap`; add `gap + rank_index·rank_depth`).

This keeps every cap on its datasheet edge (the side_hint is honoured) but uses
**depth** instead of overflowing length. Directly removes the overflow warning
and un-crams the board.

### Channel-aware ranking (the better version)

A blind wrap by tangential order splits a channel arbitrarily. Better: rank by
**role priority** so the hot-loop stays tight — rank 0 (innermost, on the pin):
`decouple` + `boot`; rank 1: `inductor` (on the switch node); rank 2: `output`
cap. The companion `role` is already on the anchor (`a.role`), and the recipe
groups parts per channel via `side_hint`. This realises the `_multi_rail_note`'s
"one tight buck cluster per channel edge" — a genuine **spoke** (radial stack),
not a row.

## Gold-safety (the no-op contract, same as the guards)

The wrap fires **only in the overflow branch** (`need > span`) — which only
multi-rail boards hit (tps65263, adp5052; the kickoff's overflow warnings are
emitted nowhere else). A board whose hinted row fits keeps the exact 1-D pack ⇒
**every gold + every single-rail board is byte-identical.** Prove it with a
corpus scan of which boards emit the overflow warning before/after (must be the
same set, and only those change).

## Verification (NEEDS A QUIET BOX — this is why it's deferred)

Placement changes routability, so the signal is the **full placed-board DRC +
the @freerouting route**, not the scorer:
- `scratch/diag_resnap_drc.py tps65263` — overflow gone? vias down?
- `scratch/_drc_silk_batch.py` — silk should *improve* further (less cramming).
- `validate_placer_vs_golds` — unchanged (golds byte-identical).
- `pytest -m freerouting` on a quiet box — adp5052 / heavy boards still route.
- Eyeball: `scripts/review_board.py` + the `annotate-defects` skill.

## Risks / open questions

- `rank_depth` vs board area: 3 ranks × ~2.5 mm = 7.5 mm of radial growth per
  edge — the Edge.Cuts bbox grows. Fine (auto-sized), but check the keep-out /
  pour passes downstream don't assume a 1-rank ring.
- Inter-rank routing: rank-2 parts escape *over/around* rank-1 — the inductor
  (rank 1) on the switch node is wide; make sure rank-2 output caps don't trap
  the rank-1 escape. May want rank-1 = the WIDEST (inductor) so nothing escapes
  past it.
- The N-edge pile is FB/COMP/SS + I2C from *two* channels hinted N. Consider
  whether the recipe should hint each channel's FB to *its* channel edge (FB1/
  COMP1/SS1 = pins 22-24, adjacent to LX1/PVIN1 on the same edge) — but that
  loads the already-full power edges, so 2-D ranking is still required regardless.

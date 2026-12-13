# SR-197 S6 next session — re-wall checkpoint, then S6-b (revised) → c+d → e

Branch `feat/sch-gd-heldout-corpus` (worktree
`~/SilkRoute/.claude/worktrees/agent-a55fa591f7e7e80a1`, HEAD
`17983163` at write time, PUSHED). Prereq reading, in order:

1. `design/sch_gd_197_s6_impl_kickoff_2026-07-12.md` — the slice plan this
   continues. Its S6-a0/S6-a sections are DONE; its **S6-b section is
   REVISED below** (translate-only pool maintenance proven unsound).
2. `design/sch_gd_197_s6_a0_a_landed_2026-07-12.md` — what shipped
   (`c9998303` a0 + `c50e082f` a), the gates that proved it, and the
   "S6-b scoping findings" section this kickoff builds on.
3. `kicad_mcp/authoring/sch/score_cache.py` — the substrate S6-b/c/d plug
   into. Entry layout + `connectivity_globals()` contract + shadow mode.

## 0. Step ZERO — the deferred re-wall (run BEFORE any edits)

The a0+a interf_u checkpoint never ran: the box sat above load 20 all
session (CI + siblings). The script is COMMITTED and ready:

    cd <worktree>/kicad_mcp
    # quiet box only: load < 8, pgrep -c 'pytest|kicad-cli|freerouting' == 0
    .venv/bin/python scratchpad/s6_interfu_rewall.py

ABAB same-process A/B (forced-miss arm IS the pre-change instruction path),
byte-compares artifacts per pair. Expectation from the research: ~521 s →
≤ ~390 s (globals ≈25–30 % of wall at 92.1 % hit). Run it on the committed
tree FIRST — S6-b edits in the tree would contaminate the base arm. If the
box is busy again, don't wait more than ~30 min: proceed to S6-b in a
SEPARATE commit-clean stash cycle and re-wall whenever a window opens
(`git stash` → run → `git stash pop`).

Optional same-window bonus: sonde_u fast sanity
(`s6a0_e2e_ab.py sonde_u` walls are indicative but the rewall script's ABAB
on interf_u is the number the doc trail expects).

## 1. S6-b REVISED — split the pool build; cache only what's pure-local

The 07-12 audit (landed doc §S6-b) kills the original "apply the undo
list's translation to the maintained pool" design:

- `_annotation_overrides` (serialize.py:684) is GLOBAL **and SEQUENTIAL** —
  one shared `Occupancy` seeded with all bodies + power glyphs, and each
  part's placed Reference/Value accumulates into it before the next part
  reads it. A cap nudge can flip a LATER part's override. ~30 % of the
  build share (interf_u t0: 67 s / 6 252 calls).
- `_expanded_subsystem_boxes` resizes with member parts → box rect +
  textbox obstacles are not translation-stable.
- `_joint_relocate_boxed_ics` mutates power symbols' sym_at/stub based on
  overlap tests → same problem.

Cost split to beat (interf_u t0 pstats, 6 130 calls, 223 s cum ≈ 36 ms/call):
`_register_symbol` ~70 s / `_annotation_overrides` ~67 s / rest ~86 s
(subsys boxes, wires/labels/nc registration, lib lookups, node building).

### S6-b1 — per-part registration memo (sound by purity; do first)

`_register_symbol(node, pool, …)` output for one part is a pure function of
(lib_id, at, rot, ref/value texts, override positions, justify, lib tables).
Cache, per descent (a new field on `ScoreCache` or a sibling `PoolCache`
threaded the same way): `part_key → [Obstacle, …]` where
`part_key = (ref, lib_id, at, rot, (rx, ry, rj), (vx, vy, vj))`. On hit,
re-ADD the cached obstacles to the fresh pool instead of re-parsing the
synthetic node. Two correctness musts:

- **Obstacles must be re-inserted in the exact order and with the exact
  uuids** a fresh registration would produce — uuids embed `sym_idx`, which
  changes only if the part ORDER changes (sorted refs — stable). Store the
  obstacles uuid-less? No: store the full obstacle list from a build at the
  same sym_idx; assert sym_idx match on reuse, full-recompute on mismatch.
- **Obstacles are mutable dataclasses** — pool consumers don't mutate them
  today (score_pool reads bbox/anchor/kind/name), but re-sharing one object
  across pools couples frames. Copy-on-hit (`dataclasses.replace` or
  a shallow copy per obstacle) unless a scan of consumers proves read-only;
  measure both, copying ~20 obstacles/part is still ≪ re-parsing.

Same memo shape for power symbols (`(net, lib, sym, rot, flag_pos)` key)
and — cheaper but same pattern — labels/wires/nc if profiles say they
matter. Wires are two-line nodes; probably not worth it.

Gate: the existing pool-equivalence surface — `test_pool_from_geometry`
contract (16), `inmem_score_validate.py` 17/17, plus a NEW env-var-gated
per-Nth-call assert `pool_from_cache == fresh build_pool_from_geometry`
(obstacle multiset + order + uuids), the S6 shadow-mode pattern.

### S6-b2 — `_annotation_overrides` incremental (research; separate slice)

Do NOT bundle with b1. The sequential-occupancy structure is the same shape
as the S6 union-find problem and may be locality-testable the same way:
a candidate whose moved glyphs change no part's COLLISION SET (the
default-anchor collision test each part runs, plus the search-slot
collision tests of parts that DID override) leaves every override fixed.
Research step: instrument `_annotation_overrides` during a real descent
(mcu + interf_u), log per part (collides_default?, chosen slot), measure
across consecutive frames how often ANY part's answer changes (expected:
almost never for cap nudges — the pass is per-part-local in practice even
though it's sequential in code). If the invariance rate is ≥90 %, design
the O(k) test; else keep it fresh and move on — b1 + c + d are the bulk.

## 2. S6-c + S6-d (unchanged from the original kickoff §1)

Pairwise-violation delta keyed on ascending (i, j) + canonical re-sum for
bit-exact float totals. Read the original kickoff's S6-c/S6-d sections
verbatim — nothing this session changed them. They need S6-b1's stable
obstacle identity only if obstacles are SHARED across frames; with
copy-on-hit b1, identity = uuid (stable) — design c's cache keys on uuid,
not object id.

## 3. Byte gates (identical discipline to a0/a — non-negotiable)

1. Unit tests per slice (test_score_cache.py grew to 15 — extend).
2. `test_boundary_score` + `test_pool_from_geometry` + `test_incremental_score`.
3. `scratchpad/inmem_score_validate.py` 17/17.
4. Shadow/equivalence soak N=1 on tps61235 + mcu + sonde_u.
5. `scratchpad/s6a0_e2e_ab.py` 5-board artifact byte-diff.
6. Golden set-compare (21 known reds — the set, not the count).
7. Gate train fast before push.

## 4. Session-start checklist

1. `git -C <worktree> pull`; check PR SR-228 state (base = this branch;
   merge would touch glue.py's tail — no overlap with score_cache work).
2. Gate-train lock (`/tmp/kicad_mcp_gate_train.lock`) — check holder alive
   (`ps -p $(awk '{print $2}' lock)`); stale locks happen (07-12 had one).
3. Box load for step 0; `pgrep -af 'pytest|freerouting|kicad-cli'`.
4. Slice order: **re-wall → b1 → (re-wall again if b1 ships) → b2 research
   probe → c+d → e**.
5. Stall rule unchanged: ship what's green, record failing frames as
   scratchpad repros, never weaken a gate.

## 5. Success criteria

- Re-wall: interf_u ≤ ~390 s from a0+a alone (record in the doc trail
  whatever the honest number is, including a regression).
- b1: interf_u build_pool share (14.5 % of `_score`) → measurably down;
  bit-identical by construction, default-ON.
- b2: a MEASURED invariance rate + go/no-go, not a hunch.
- After c+d: the 5–15× `_score` ceiling should start showing on
  sonde_u/interf_u e2e; kit re-wall stays LAST and py-spy-only.

# Kickoff — L2 step-2: final-stage geometry-level pin-stub rake reroute

**Branch:** `greenfield-sch-motifs` (worktree `~/SilkRoute-greenfield`, own `.venv`).
**Tracking:** GitHub issue SR-102. **Builds on:** L2 step-1 commit `80171ba4`.
**Scope doc:** `design/sch_gd_motif_failure_legibility_scoping_2026-06-29.md`.

## TL;DR

L2 step-1 shipped a **hop-scoped** pin-stub rake reroute (`resolve_pin_stub_rakes`) that cleared
`tps546c25` (lethal 15→4). But the two biggest rake masses survive:

- **tps7h4012: 22 lethal `wire_over_pin_stub`** (net **RT**, a signal net — *not* the GND rail)
- **tps59124: 24** (bulk; likely the same shape)

The step-1 pass cannot see them: it runs **only over `routed_hops`** and **before** the actors that
introduce the raking wires. The fix is a **final-stage rake reroute over ALL emitted wires**, run after
every geometry-mutating actor, reusing the step-1 acceptance contract. This is the next item.

## What was already proven (don't re-investigate)

1. **The raker is a signal net, not a rail.** tps7h4012's 22 rakes are net **RT**, a vertical trunk at
   x≈148.6 raking U1's pin column (tips ~149.86). GND's wires are at x=138.4 with 20 per-pin glyphs at
   x=146 — GND is *not* the raker. (The original "lex-gated rail reroute" framing was wrong.)
2. **The detector is correct and surface-agnostic.** Scoring the *final* tps7h4012 artifact with
   `score_schematic(detect_wire_over_pin_stub=True, faithful_pin_text=False)` **and** `=True` both report
   **22**. So there is no detector/`faithful_pin_text` mismatch — the rake genuinely exists in the final
   geometry.
3. **The step-1 pass sees 0 faithful rakes** on tps7h4012 (monkeypatch-confirmed: `resolve_pin_stub_rakes`
   gets 6 hops, 2 coarse-flagged, faithful `before=0`). So RT's raking trunk is **not a `_RoutedHop` when
   the pass runs** — it is introduced/shifted by a later actor.
4. **Prime suspect: `_repair_floating_pins`** (`glue.py:1841`) — the connectivity safety net that wires a
   floating net-member to the nearest network point. It runs *after* the resolver block (`:1382`),
   `refine_for_legibility` (`:1411`), and `wire_hygiene` (`:1462`). A repair wire connecting RT's pin to
   U1 along the column would rake. (Confirm this is the source first thing — see Step 0 below.)

## The actor pipeline (current order, `glue.py`)

```
... per-net route → routed_hops (with .obstacles + .strict_obstacles)        ~:965
hop wires emitted into geometry.wires                                        ~:1010
per-net power/label loop → _rail_power_net, glyphs, labels                   ~:1045
resolver block (only if hops):
    resolve_pin_stub_rakes(routed_hops, score_fn=_score_fn_rake)   <-- step-1  :1382
    resolve_inter_net_crossings(routed_hops, score_fn=_score_fn)              :1392
refine_for_legibility (moves caps, score-gated)                              :1411
wire_hygiene (LAST wire actor today)                                         :1462
_repair_floating_pins (adds connecting wires!)                               :1841   <-- runs LAST
serialize                                                                    (end)
```

The step-1 pass is at `:1382`; the raking wire is born at `:1841`. That ordering is the whole bug.

## The fix (design)

Add a **final-stage, geometry-level rake reroute** that runs **after `_repair_floating_pins`** (the last
wire-adding actor) and operates on **`geometry.wires` directly**, not `routed_hops`.

Reuse, don't reinvent — all of these landed in step-1 (`80171ba4`):

- **`routing.pin_stub_keepout(tip, outward)`** (`:524`) — the stub-band (tip→root) keepout box.
- **`routing._hop_rakes` / `_is_clear`** — the coarse AABB rake pre-filter pattern.
- **The acceptance contract** (THE load-bearing invariant): accept a reroute iff the **FAITHFUL
  `wire_over_pin_stub` count strictly drops AND the lexicographic `(lethal,hard,soft,cosmetic)` tuple does
  not rise.** Gating on the *real* rake-count drop (not just lex) is what makes it byte-safe — a coarse
  over-flag on a rake-free wire can never churn emission because its rake count can't drop. **This is the
  bug that bit four_sided_chip in step-1 review; do not regress it.**
- **`_score_fn_rake`** (`glue.py:1347`) — already returns `(lex_tuple, rake_count)` via
  `score_schematic(detect_wire_over_pin_stub=True, detect_wire_body_lethal=False)`. Generalize it to
  re-serialize the *whole* `geometry` (not just rebuild hop wires).
- **Per-tier floor** (`legibility_floor.KIND_TIER` / `tier_lex` / `regressions`, `:38/:50/:93`) — already
  per-tier lexicographic; no change needed. New rake reductions just ratchet the baseline down.

### The hard part

A `_RoutedHop` has clean endpoints + an obstacle list, so step-1 could re-route it with `router.route`.
A raw `geometry.wires` rake has **no hop structure**: you must (a) identify the maximal axis-aligned
*wire run* that rakes, (b) find its two connection endpoints (where it joins the rest of the net), (c)
re-route between them against a stub-aware obstacle set (foreign `pin_stub_keepout` boxes, own-net pins
excluded — derive own-net from the wire's net), (d) splice the new polyline back into `geometry.wires`
preserving connectivity, (e) score-gate the whole geometry. Connectivity reconstruction is the bulk of
the work; `_repair_floating_pins` already builds a union-find over `geometry.wires` (`routing.py:~498`) —
reuse that machinery to find a wire run's endpoints and to verify the reroute doesn't strand a pin.

### Cheaper alternative to evaluate first

If Step 0 confirms `_repair_floating_pins` is the sole source, the **minimal** fix may be to make
**`_repair_floating_pins` itself rake-aware**: it already routes with `router.route` against `obstacles`
that include the **tip-only** `pin_keepout` (`routing.py:602`). Swapping those for `pin_stub_keepout`
boxes (the stub band) for the repair routes — gated so a repair that can't clear falls back to the
current behavior (connectivity must still win) — would push repair wires beyond the tips at birth, with
far less machinery than a general geometry post-pass. **Try this first**; fall back to the general
post-pass only if repair isn't the only source (tps59124 may differ).

## Validation plan (reuse step-1's harness)

Box is **heavily contended** — every cold buck build is 1–3 min and long runs get SIGTERM-killed (143).
Use single-fixture `_run_once` probes with incremental `flush=True` output to a file (they survive).

1. **Step 0 — confirm the source.** Build tps7h4012, and bisect: does the rake exist *before*
   `_repair_floating_pins`? Temporarily early-return repair, or log `wire_over_pin_stub` count right
   before `:1841`. If 0 before / 22 after → repair is the source → take the cheaper alternative.
2. **Per-fixture probe.** `_run_once(spec)` (uncached, = shipped default for golden-less bucks) →
   `serialize_to_file` → `corpus_render.diagnose`; assert `wire_over_pin_stub` drops on
   tps7h4012/tps59124 and the lex tuple doesn't rise.
3. **Full-corpus regression sweep.** For each of the 33 baseline fixtures, `_run_once(**combo)` →
   diagnose → compare `tier_lex(new)` vs baseline; **require ZERO per-tier regressions**. (This is the
   exact script used in step-1 — recreate it; ~20 min.) Then write the new baseline.
4. **Byte-identity.** `pytest tests/test_golden_harness.py` must stay at **21 pre-existing failures**
   (golden-less/missing-lib env) with **no new golden break**. four_sided_chip MUST still pass — it is
   the canary for the coarse-over-flag churn bug.
5. **Re-baseline** `tests/goldens/sch_gd_emit/legibility_floor_baseline.json` to the new lows
   (ratchet test demands it).
6. **Gate train** `scripts/sch_gd_gate_train.sh fast` — expect 0 *new* failures. Known pre-existing on
   greenfield: the 2 `indicator_not_anchored` scorecard fails (hand-gold, confirmed on `40b80f85`), the
   21 golden-harness env fails, 21 corpus_lethal_floor env fails, 37 lever_invariants env fails. Don't
   edit product files while it runs; don't wrap in `timeout`.
7. **Commit + push**, update issue SR-102 + memory `project_sch_gd_legibility_fault_handling_20260629.md`.

## Acceptance criteria

- tps7h4012 `wire_over_pin_stub` 22→(small); tps59124 24→(small).
- Corpus floor drops further from 163; **zero per-tier regressions**.
- Every golden byte-identical (golden harness back to 21 env failures; four_sided_chip passes).
- New baseline ratcheted; gate train 0 new failures.

## Gotchas / lessons (from step-1)

- **Gate on the SPECIFIC defect count, not just lex.** A coarse strict-obstacle pre-filter over-flags;
  without the "faithful rake count must strictly drop" condition it churns byte-identical fixtures
  (four_sided_chip golden broke this way in step-1; fixed by `cand_rake < current_rake AND cand_lex <=
  cur_lex`).
- **Match the score surface to the floor.** Step-1's pass surface agreed with `corpus_render.diagnose`;
  keep `detect_wire_over_pin_stub=True, detect_wire_body_lethal=False`.
- **`git checkout HEAD~1 -- <path>` to compare pre-change** — always restore with a `trap` so a timeout
  can't leave the tree reverted (this happened once in step-1).
- **Per-tier floor is a USER decision** (2026-06-29): net-positive trades (remove N lethal rakes at the
  cost of one lower-tier defect) are allowed; never silently relax further.

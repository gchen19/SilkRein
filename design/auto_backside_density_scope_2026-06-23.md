# Scope: automatic back-side placement for density (with via-preservation)

**Date:** 2026-06-23 · **Branch:** pcb-pipeline-dev · **Status:** SCOPED (not started)
**Origin:** review of the no-gold placement/wiring gallery — "there is no logic to move
components to the bottom side of the board (is that intended?)." Today: intentional. A
component goes to the back ONLY when its recipe companion is marked `side: opposite`
(used for BTST boot caps on the gold corpus). There is **no automatic, density-driven
back-side relocation.** This doc scopes adding it.

## The concept (user guidance, verbatim intent)

> Conceptually low-risk items like pull-up / pull-down components that don't need short
> traces are usually put on the other side; **or** if moved to the other side, **multiple
> via holes are used to reduce resistance so that trace thickness / length is preserved.**

Two coupled ideas:

1. **Eligibility by criticality.** Relocate the parts whose nets do NOT need a short,
   tight, single-layer path — they can afford the layer transition. Keep the critical
   parts top-side, beside the IC.
2. **Via-preservation when relocated.** When a part DOES move to the back, the net now
   crosses layers. To keep its electrical character (resistance / inductance / ampacity)
   equivalent to the unbroken top trace, stitch the transition with **multiple parallel
   vias** sized so the via resistance is negligible versus the trace — i.e. the via count
   is chosen to *preserve the net's trace-thickness/length budget*, not a single via.

## Why it matters

- **Routability / density:** the no-gold gallery's congested boards (tps65263, adp5052,
  tps59124) crowd everything on one layer around one die. Moving non-critical parts to the
  back frees top-side channels for the nets that must stay short — the single biggest
  lever after per-rail clustering.
- **It's standard practice**, and the codebase already has the primitive (`side: opposite`
  + `backside_opposite` mirror/via handling, DRC-clean per the gold corpus) — this is a
  *selection policy* + a *via-sizing rule* on top of an existing mechanism.

## Eligibility rule (which parts may move)

A part is **back-side-eligible** iff ALL of its nets are *non-critical*:

- ✅ **Eligible:** pull-up / pull-down resistors, config/strap resistors, status-LED
  series resistors, slow RC / filter passives, bulk reservoir caps far from the hot loop,
  I2C/control-line passives — nets with no short-loop requirement.
- ❌ **NOT eligible (must stay top-side, beside the IC):**
  - hot-loop / commutation members (input & output decaps on `hot_loop` nets, the
    inductor, SW-node parts) — short-loop is the whole point;
  - `keepout` victims / sensitive high-impedance nets (FB, SET, COMP, REF) — a layer
    hop + via stubs add pickup;
  - wide / current-bearing nets above a threshold UNLESS the via-preservation rule
    (below) fully compensates;
  - anything the recipe pins top-side.

Mechanically this is computable from data already in the bound recipe: a net is critical
if it's in `hot_loop`, is a `keepout` aggressor/victim, has `current_a`/`wide_nets`, or is
a companion whose role is `decouple`/`inductor`/`output` on a hot net. Everything else
(pull-ups, straps, slow passives) is eligible.

## Via-preservation rule (how to move it without changing the net)

When a relocated part's net crosses to the back, stitch the transition with **N parallel
vias** where N preserves the net's budget:

- **Signal / pull-up / strap nets** (no current spec): **1–2 vias** — resistance is
  irrelevant, 1 is electrically fine; a 2nd is a cheap reliability/assembly hedge.
- **Current-bearing / wide nets** (`current_a` set): **N = ceil(via-count so that
  N · 1/R_via ≥ trace ampacity / equivalent width)** — i.e. enough parallel vias that the
  via array's resistance ≤ the trace's per-equal-length resistance, so the effective
  "trace thickness" is preserved across the hop. Reuse the existing IPC-2221 width →
  ampacity math (`current_a` already drives `wide_nets`); a via's effective copper area
  sets its share, so N scales with the rail's width. (This is exactly the user's "multiple
  via holes to reduce resistance so trace thickness/length is preserved.")
- Place the via cluster AT the part's pad transition (via-near-pad), DRC-clean (no
  via-in-pad unless allowed); the existing `gnd_stitch` / return-via stamping is the
  same primitive — generalize its via-count from 1 to N(current).

## Where it plugs in

- A **placer post-pass** (after the top-side floorplan, before final emit): score
  top-side congestion (reuse `diagnose_routability` / the placement congestion signal),
  pick the highest-relief eligible parts, flip them to the back (existing
  `backside_opposite` mirror path), and request N-via stitching for each relocated net.
- A **build flag**, default OFF (conservative, matches today's behavior). Gold corpus
  stays byte-identical with the flag off. Opt-in per build / per recipe.

## Slices

1. **Eligibility classifier** — `backside_eligible(bound, net) -> bool` from the bound
   recipe (hot_loop / keepout / current / role). Unit-test against the corpus: hot decaps
   & inductors NOT eligible, pull-ups/straps eligible. (Pure function, no placer change.)
2. **Via-count rule** — `preservation_via_count(net, current_a) -> N` (signal→1-2,
   current→IPC-derived). Unit-test the monotonicity (more current → more vias).
3. **Relocation post-pass** (flag-gated) — congestion score → pick eligible relievers →
   flip via `backside_opposite` → stamp N-via stitch. Render the no-gold congested boards
   (tps65263 / adp5052) before/after; expect top-side channels freed + route completion up.
4. **Verify** — golds byte-identical (flag off); routed unconnected count on the congested
   boards drops; DRC-clean (the relocated vias + backside parts pass `kicad-cli drc`).

## Risks / open questions

- **Assembly cost:** back-side parts force double-sided reflow — fine for the dense boards
  that need it, overkill for a 4-part LDO. The congestion gate should only fire when
  top-side genuinely can't absorb the parts (don't relocate when it routes clean top-only).
- **Via-in-pad vs via-near-pad** — keep DRC-clean; the existing stitch primitive already
  does near-pad.
- **GND-plane interaction** — relocating GND-return parts must respect the
  pour/stitch-via gating just fixed (only stamp plane vias when a GND plane exists).
- **Interaction with the per-rail clustering work** — back-side relocation should run
  AFTER per-rail clustering (move the leftover non-critical parts off the top, don't break
  a rail cluster).

## Relation to existing work

Generalizes the `side: opposite` companion + `backside_opposite` mirror (today: hand-
specified, BTST caps) into an **automatic density-driven policy** + the **via-count
preservation rule**. Reuses: `gnd_stitch`/return-via stamping (generalize via-count),
the IPC-2221 width/ampacity math, `diagnose_routability` congestion signal.

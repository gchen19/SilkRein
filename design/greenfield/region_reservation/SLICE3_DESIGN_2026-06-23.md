# Slice 3 — saturated-edge 2D fan-out (design + diagnosis)

**Status:** designed 2026-06-23, implementation NOT started (it is the largest slice; the SPEC
flags it "optional"). Slices 1–2 are shipped (`c3a7e04`, `fd49ab6`). Read `SPEC_2026-06-22.md` §5
and `NEXT_SESSION_2026-06-23.md` first.

## The data — why u3's left edge is the hard case

Measured per-edge appendage demand on u3 (`analyze` plan, 7.62 mm clean spacing per appendage):

| edge | appendages | pin span | room needed | oversubscribed |
|------|-----------:|---------:|------------:|---------------:|
| **left** `(-1,0)` | **10** (decap×3, pull×3, fb_divider, bootstrap, indicator + buck SYS) | **20.3 mm** | **~76 mm** | **3.75×** |
| right `(+1,0)` | 3 (indicator, pull×2) | 20.3 mm | ~23 mm | 1.1× |

10 appendages cannot fit on a 20 mm edge in ONE column, OR in TWO. Even 2 columns of 5 need
~38 mm/column — still ~2× the pin span. The appendages MUST fan into the open 2D area to the
left, spread over ~40–76 mm of vertical space (well beyond the pin rows), with their connection
wires forming a routed fan from the 10 clustered pins out to the spread bodies.

## Why Slices 1–2 mechanisms cannot fix it (verified)

The residual u3 left-edge LETHALS are all "an outer-lane appendage's connection wire runs at its
pin-Y straight through an inner-lane sibling's body":

- `Net-(C5-Pad1)` decap leg crosses R9; `Net-(R2-Pad1)` leg crosses R1; the **TS fb_divider tap**
  (`Net-(J7-Pad1)`, R2/R3 on pin 6) runs **48 mm** from the TS pin across R1 **and** R11.

- **`free_band` (Slice 1)** stacks bands *below* the cluster — orthogonal to an edge cram.
- **`is_free` step-out (Slice 2)** can't help: stepping an appendage further OUT makes its leg
  LONGER, crossing MORE inner siblings. And the divider tap can't dogleg — R2/R3 flank the
  junction, so it can only be reached horizontally at the junction's Y, which is the crossing Y.
- There is **no clear Y near any pin** to route through: every one of the 9 left pins already
  carries an appendage, so the pin rows are wall-to-wall bodies. Local routing is out of room.

The only fix is to REDUCE the density on the edge — move appendages OFF the pin rows into the open
area and route a clean fan. That is the 2D spreader.

## Algorithm (proposed)

A new `place_edge_fan(canvas, …)` for an edge flagged saturated by the demand estimate:

1. **Demand + reservation (SPEC §5 step 1).** `edge_appendage_demand(parts, cat, anchor)` →
   per-edge `(count, needed_height)`. `saturated_edges(...)` → edges where `needed > span`.
   `canvas.reserve` a fan region per saturated edge up front (width = N columns, height = needed),
   so the below-cluster band passes (buck/indicator/K1) already see it.
2. **Spread bodies in Y.** Lay the N appendages in `ceil(N / rows_per_col)` columns, each column's
   appendages at `vpitch` (7.62) spacing, centred on the edge mid-Y and EXPANDED past the pin span
   (the fan is taller than the IC). Order-preserving (sorted by pin-Y) to keep legs short.
3. **Route the fan as channels, not straight legs.** Each appendage connects to its IC pin via an
   L/Z that enters a per-appendage CHANNEL lane (a distinct X just outside the pins) then rises/
   drops to the body row — `canvas.first_free` picks a channel X + clear Y so no two legs and no
   leg-through-body collide. This is the piece Slices 1–2's primitives (`is_free`/`first_free`)
   were built to serve.
4. **Keep every connection a real wire** (force-wire rule) — no label relocation. GND glyphs and
   rail markers ride the spread bodies as today.

## Risk + gating

- Re-positions every left-edge appendage → **net-merge risk** (the Slice-1 lesson: a moved body/
  glyph landing on a foreign pad merges nets). MUST verify netlist-whole per variant after every
  step; the `is_free` channel router is what keeps glyph/pin coincidences from forming.
- Blast radius: `place_single_edge_spread` is invoked ONLY by the 4 real clusters (no synthetic),
  so golden + synthetic floors are safe; u2/u4 edges are NOT saturated (gate on `saturated_edges`
  so they keep the byte-stable staircase). Re-baseline the u3 clutter/oracle floors with renders.
- Effort: this is the long-standing "wired 2D spreader for dense edges" (greenfield
  `NEXT_SESSION_2026-06-18` item #1), a multi-iteration build, not a one-shot edit.

## First-pass attempt (2026-06-23) — REVERTED; it proved the ordering requirement

Built `place_edge_fan` (nested centre-deepest channel router for decap/pull/fbdiv) + an
`edge_appendage_demand`/saturation gate in `place_single_edge_spread`, and ran it on u3.
**Result: netlist BROKE (shorts=5).** Not a router bug — a **pass-ordering interdependency**:

- The fan spreads its 6 appendages ±23 mm about the edge centre (6 × 7.62 needs ~46 mm). That
  invades the zones the **buck** (inductor/SYS, bottom of the edge) and **bootstrap** (BTST, top)
  occupy. But in the spread path those motifs run AFTER `place_single_edge_spread`
  (`auto.py` ~856/860/864), so they land ON TOP of the fanned bodies → net merges
  (e.g. `[C6, C7, C8, L1, R11, U3.7/8/9]` bonded).
- It's circular: the **buck cap band** (Slice 1) places itself BELOW the spread via
  `free_band` (which syncs the live geom), so the buck wants the spread done first; the **fan**
  wants the buck/bootstrap done first so it can avoid them. Sequential placement can't satisfy
  both.

**Conclusion (the first pass earned this):** the fan CANNOT be wired in isolation. Slice 3 step 1
(**up-front per-edge reservation**) is a hard PREREQUISITE, not an optional nicety: before any
motif draws, reserve each one's region (buck band, bootstrap zone, indicator lane, AND the fan
column) on the `Canvas`, then every pass places strictly within its reservation and routes around
the others' reservations via `is_free`. Only then can the fan spread without colliding. The
`place_edge_fan` channel router itself looked geometrically sound where it didn't overlap a
reserved zone — it's the reservation/ordering layer that must land first. Reverted `placer.py` to
the green Slice-2 state; this finding is the concrete spec for the next build.

## Recommendation (revised after the first pass)

Order is now fixed by the finding above — reservation FIRST:
1. **Up-front reservation pass** in `_place_anchor` (before any motif draws): for each anchor,
   estimate every motif's region (buck band, bootstrap zone, indicator lane, each edge's fan
   column) and `canvas.reserve` them. This is the load-bearing step the first pass was missing.
2. **Make each placer reservation-aware:** buck band / bootstrap / indicators / the fan each place
   within their own reservation and treat the others' reservations as occupied (`is_free`).
3. **Then wire `place_edge_fan`** (re-implement from §Algorithm + §First-pass below — the draft was
   reverted with `git checkout`, not committed, so it must be rebuilt; it's ~80 lines: nested
   centre-deepest channels + `_fan_leg` + per-kind decap/pull/fbdiv connectivity) behind the gate.
4. Measure u3 lethals + netlist each iteration; re-baseline the u3 clutter/oracle floors with
   renders. Gate the fan to saturated edges so u2/u4/u5 + the byte-stable synthetics are untouched.

Until then, Slices 1–2 stand (committed, green): the buck region is clean, the labels are guarded,
and the u3 cram + its ordering constraint are precisely characterised here.

---

# Expanded scope (2026-06-23, after the first pass + render review)

The first pass proved the architecture must be **reserve-then-draw**. This section specs that
architecture in enough detail to implement, and breaks Slice 3 into independently-shippable
sub-slices so a reflow/net-merge can be caught early instead of at the end.

## A. Reservation model

Extend `Canvas` with a typed reservation that carries its owner so a placer can ignore its own:

```
reserve(box, owner)            # already exists (Slice 1)
reservations_except(owner)     # NEW: the boxes to treat as occupied when placing `owner`
```

A build reserves, up front, one box per motif region around the anchor (geom-local mm):

| owner | region estimate (side edge, outward o, tangent t = ⟂o) |
|-------|--------------------------------------------------------|
| `edgefan:<o>` | the saturated edge's fan: width = `ch_base + maxd*ch_step + body_gap + body_w`; height = `n*vpitch` centred on the edge's pin centre (TALLER than the IC — this is the whole point) |
| `buck` | the cut-SW output band: from Slice-1 `free_band`, but reserved BEFORE the spread so the fan sees it (resolves the circular dep) |
| `bootstrap` | a `~2*body` box off the BTST pin, fanning away from the pin stack |
| `indicator:<ref>` | the remote/​local LED chain column (R+LED+glyph ≈ 3.81 × 21 mm) |
| `decap-staircase` / `pull` (UNsaturated edge) | the existing staircase extent (so a fan on the *other* edge doesn't reach in) |

Estimates may over-reserve (a too-big box only pushes neighbours out, never overlaps) — keep them
generous. `body_w`/`body_h` come from `body_world_bbox` of the part at rot 0.

## B. Two-phase `_place_anchor` (the reorder)

Today `_place_anchor` is one pass that draws as it goes. Split it:

```
# PHASE 1 — RESERVE (no geometry drawn)
for each recognised motif group on this anchor:
    canvas.reserve(estimate_region(group), owner=group.id)
# the below-cluster band (buck/​indicator/​K1) reserves via free_band as today, but CALLED HERE

# PHASE 2 — DRAW (each placer places within its own reservation, is_free vs the rest)
buck_output_stage(... canvas ...)        # already Slice-1-aware
bootstrap_cap(... canvas ...)
place_edge_fan(... canvas ...)           # saturated edge → fan into its reserved column
place_single_edge_spread(...)            # UNsaturated edges → staircase as today
_place_indicator(... canvas ...)
```

Phase 1 makes the draw order irrelevant — every placer sees every reservation. This is the literal
fix for the "fan spreads into the buck/​bootstrap zone" break. Keep Phase 2's *relative* order
stable where placers are byte-sensitive (unsaturated edges must stay identical).

## C. Per-placer reservation-awareness

- **`place_edge_fan`** places bodies/legs only inside `edgefan:<o>` and rejects any row/channel
  that overlaps `reservations_except("edgefan:<o>")` (the buck band below, the bootstrap above) —
  shrinking its fan height to the reserved column so it never reaches into them.
- **`buck` / `bootstrap` / `indicator`** already place in open lanes; add an `is_free` check so they
  stay out of `edgefan` (mutual exclusion, both directions).
- **Unsaturated `place_single_edge_spread`** is left byte-identical (gated off when not saturated).

## D. Fan channel-router — refinements the first pass surfaced

1. **Bounded height.** With a reservation, the fan must fit `n` rows in the reserved height. If
   `n*vpitch` > reserved height (because the buck/​bootstrap took the top/​bottom), shrink `vpitch`
   toward `body_h` (min clean) or spill a low-priority appendage to the below-band (see Open Qs).
2. **Channel ordering = centre-deepest** (drafted): the centre appendage (row ≈ its pin) turns just
   before the body; ends take shallow channels + long row-horizontals at the fan extremes. Verify
   planarity by the detector, not by proof — if a row-horizontal still crosses a deeper vertical,
   try **edge-deepest** instead and keep whichever measures cleaner (measure-and-choose).
2b. **Fan UP and DOWN, not one centred column (user review 2026-06-23).** The first-pass fan put
   all `n` rows in ONE column centred on the edge — which is why it collided with the buck (below)
   and bootstrap (above). The space actually available is the OPEN AREA above the top pin and below
   the bottom pin. Split the appendages into an UPWARD group (rows climbing above the pin cluster)
   and a DOWNWARD group (rows descending below it), each fanning into its own open region — leaving
   the mid-edge clear and using the real free space. This both halves each group's height (so the
   reserved column is shorter) and is how a human lays out a saturated edge. The up/down split is
   the primary spreading axis; the channel nesting (point 2) then routes each group. Reconcile with
   the buck band (down) + bootstrap (up) reservations so the groups stop where those begin.
3. **Body orientation / GND glyph side.** Decap GND-down, pull rail away from the IC, divider
   rail-up/​GND-down — same as the staircase. Watch the GND glyphs at the BOTTOM fan row colliding
   with the buck band directly below (reservation gap must include the glyph, +2.54 mm).
4. **Co-pin decaps** (two caps on one power pin, e.g. VBUS×2): keep the Slice-rule of ONE rail glyph
   per `(net,pin)` so they merge — the fan must replicate `seen_pin_net`, already drafted.

## E. Generalisation beyond u3 (don't overfit)

- The saturation gate (`demand > 1.5×span AND n≥5`) is generic; run it on **all four clusters**.
  u3 left is the only TRUE saturation today, but a future spec with a packed edge should fan
  automatically. Confirm u2/u4/u5 stay UNsaturated (no fan, byte-stable staircase).
- **Right-edge i2c (separate, smaller fix):** u3's `SDA`/`SCL` exit labels run right and cross R8
  (`wire_through_foreign_pin` R8.1 + the SDA/​SCL crossings). This is NOT the fan — it's the
  exit-port label routing crossing the pull bank. Fixable with the Slice-2 `is_free` guard on the
  exit-port stub (route the SDA/​SCL label around R8). Track as **Slice 3d** (independent of the
  left-edge fan; clears the one RIGHT-side lethal).

## F. Sub-slicing (ship + gate each)

- **3a — reservation pass (no behaviour change).** Add `reservations_except` + Phase-1 estimates +
  reserve calls, but no placer consumes them yet. MUST be byte-identical everywhere (pure
  bookkeeping). Gate: golden + all floors unchanged.
- **3b — reservation-aware buck/​bootstrap/​indicator.** Each checks `is_free` vs reservations; on
  u3 this should be a no-op or a small clean shift. Gate: netlist-whole, floors not regressed.
- **3c — the fan.** Wire `place_edge_fan` behind the saturation gate, bounded by its reservation.
  Gate: u3 netlist-whole, left-edge lethals ↓, re-baseline u3 clutter/​oracle with renders.
- **3d — right-edge i2c exit-label route-around (independent).**

3a is the safety net: if it isn't byte-identical, the estimate logic is wrong and must be fixed
BEFORE any drawing changes — exactly the discipline the first pass lacked.

## G. Validation & a new gate

- Per sub-slice: `erc_floor` (netlist-whole), `clutter_floor` + `oracle_floor` (ratchets, re-baseline
  u3 with renders proving improvement), `pytest tests/test_golden_harness.py` (18 synthetic
  byte-identical — the fan is gated off for them), the 13 `build_*.py` toys netlist-whole, and
  **eyeball u3/​u4/​u5** (the lex is blind to fan legibility).
- **New oracle rule candidate:** `leg_through_sibling_body` — a placement (not routing) wire from an
  IC pin to its own appendage that crosses ANOTHER appendage's body. It is the precise signature of
  the u3 cram; making it a ratcheted oracle rule would have caught the staircase crossings as a
  first-class defect (today they only show as the generic measure `wire_through_body`). Add it so
  Slice 3's win is gate-visible and can't silently regress.

## H. Open questions

- **Fan vs below-band.** With 10 appendages even a fan column is tall (~76 mm). Should the
  LOWEST-priority appendages (e.g. a lone bulk decap) spill into the Slice-1 below-cluster band
  instead of the side fan? That trades a tall side fan for a wider bottom band — measure both.
- **1 column vs 2.** A single tall fan column (this design) vs two shorter columns: 2 columns halve
  the height but double the channel-crossing risk. Start with 1 tall column (simpler, planar); only
  split if the reserved height can't be met.
- **auto_build_best interaction.** The fan runs inside each of the 4 variant builds; confirm the
  measure-and-choose still picks a netlist-whole variant (the lazy netlist veto from Slice-1 already
  guards this) and that the fan doesn't make a previously-losing variant win for the wrong reason.
- **Exit-port labels (3d) vs the fan.** On u3 the SDA/​SCL labels are on the RIGHT edge and the fan
  is on the LEFT, so they're independent — but a future cluster could fan a right edge that also has
  exit ports; the reservation model should cover exit-port stubs too (add an `exitport` owner).

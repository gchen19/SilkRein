# Next-session kickoff — oracle-searched fanout ASSIGNMENT (the placement bottleneck)

**Read `MOTIF_BLOCKS.md` (STATUS + session log) and `../prior_art_and_codebase_eval_2026-06-25.md`
(§1 headline + §7b) first.** This scopes the lever the data says is highest-leverage: the oracle
searching *which block fans to which half / lane* — not the router, not the labeler.

## Current state (HEAD `2f0f44a`, branch `greenfield-sch-motifs`)

Corpus oracle **14 lethal / 7 hard**, all 5 clusters netlist-whole; default path byte-identical; toy
gate PASS. Built this session: the 2-D leg router (`_route_leg_2d`), the honest production-lex oracle,
and **slice A1 (`lane_order` knob) — LANDED.** A1 result: the oracle picks `lane_order=pin` on U5
(**cosmetic 15→11**); `reach_desc` scored worse and was correctly ignored. **A1 did NOT reduce the
both-short LETHAL crossings** — and the diagnosis below explains exactly why, and redirects the
remaining work.

## ⚑ Keystone finding (diagnosed 2026-06-26 — read before picking a slice)

The both-short lethal crossings are NOT a within-half lane-order problem. **They are vconf pull-up
legs crossing their neighbours**, and `route_legs` (the 2-D router integration) *deliberately skips
vconf legs* — so neither A1 nor the router touches them. Measured, both targets are the SAME pattern:

| cluster | crossing | the blocks |
|---|---|---|
| U3-left | `QON × +BATT` | **R11** (pull-up on pin7, net QON) — in the DOWN half so its UP gravity opposes the fan → **VCONF**, routed by `_leg_around`; its Z crosses **C6** (decap pin8, +BATT) |
| U5-right | `LD_DET_N × UFP_N × CC_POL` | **R23/R24/R25** (pull-ups on pins 20/19/18) all in the DOWN half → all **VCONF**; their `_leg_around` Z legs cross each other |

`_leg_around` draws a FIXED Z (inboard lane → stub) that is blind to siblings, so stacked vconf pulls
on one edge-half cross. **The lever is to route vconf legs with the 2-D router** (against the full
obstacle set, sibling legs included), OR to un-vconf them via the half-split. See A2 below.

## The finding that motivates this (measured, not guessed)

`_probe_assignment.py` (run `cd kicad_mcp && .venv/bin/python ../experiments/greenfield_sch/_probe_assignment.py`)
classifies every inter-net wire crossing in the oracle-best corpus by the length of the two crossing
legs. Result: **66% of crossings are between SHORT legs (both < 20 mm).** A short leg can't be routed
around (no room) and a short local net can't sensibly be labelled — so the crossing exists *only*
because the two blocks were **assigned** to pins/sides whose short legs cross. The router (W0, built
session 7) and labeler (W1) are mop-up for the long-leg minority. **The lethal mass is placement.**

The both-short crossings, located (the search targets):

| cluster | edge | crossing | note |
|---|---|---|---|
| U3 | left (`-`) | `BQ25622_QON × +BATT` (×2) | two single-pin blocks, legs cross in-half |
| U4 | left (`-`) | `+BATT × Net-(L3-Pad1)` | |
| U5 | right (`+`) | `TPS25810 LD_DET_N × UFP_N` | control-net cluster on one edge |
| U3 | right (`+`) | `Net-(U3-Pad17) × SW` (×2) | the DEFERRED buck (old motif) — *not* block fanout; out of scope |

Also placement, not routing: the **4 `cluster_bbox_overlap`** hard defects (the comb / cluster
grouping) — same lever.

## What's FREE to search (and what isn't)

- **FIXED by spec:** each block anchors a specific IC pin (the netlist says C9 decouples pin 3). Don't
  move pins.
- **FREE (placer choices, currently deterministic):**
  1. **How a vconf leg is ROUTED** — `_leg_around` (fixed Z) vs the 2-D router (dodges siblings).
     *(PRIMARY lever — the keystone above; this is where the lethal crossings live.)*
  2. **Half assignment** — the pin-half split sends a block up/down by pin position vs the edge
     midline; a pull-up landing in the down-half becomes vconf. A gravity-aware split avoids that
     entirely. *(secondary lever — A2b.)*
  3. **Lane order within an edge-half** — A1, landed; a cosmetic lever (it can't reorder vconf legs).
  4. **Per-block reach/depth** — a body's reach forces its leg across a neighbour; small depth boosts
     can uncross.

## The mechanism (composes with the honest oracle — improvement-or-no-op)

The session-7 oracle now scores the **full production lex** + clutter tiebreaker, so `best_strategy`'s
tuple-compare is guaranteed improvement-or-no-op against the real gate. That makes assignment a clean
**searchable dimension**: enumerate a FEW candidate assignments per cluster as `strategy` knobs, let
the oracle score each and keep the lowest lex. No annealing, no hand-tuning — same pattern as
`divider_lane` / `array_origin` / `route_legs`.

## Scoped slices

**A1 — `lane_order` knob.** ✅ DONE (HEAD `2f0f44a`). `lane_order ∈ {conflict_inner (default,
byte-identical), pin, reach_desc, net_priority}` searched by the oracle; U5 picks `pin` → cosmetic
15→11. Keep it — it's a real cosmetic lever and `net_priority` folds in the doc's W2. It does NOT
address the lethal crossings (those are vconf — see keystone).

**A2 — route VCONF legs with the 2-D router (PRIMARY — this is where the lethal mass is).** Today
`fanout_place` routes a vconf leg with `_leg_around` (a fixed inboard-lane Z, blind to siblings); only
NON-vconf legs go through the deferred `route_legs` → `_route_leg_2d` path. **Extend the deferred path
to vconf legs**: collect them into `pending_legs` too and route each with `_route_leg_2d` against the
full obstacle set (the other vconf legs' bodies/pins/wires included), behind a knob
(`route_vconf`/extend `route_legs`). The router already dodges bodies+pins+wires and is netlist-safe
(rejects any foreign-wire contact). ACCEPTANCE: U3-left `QON×+BATT` and U5-right `LD_DET_N×UFP_N×CC_POL`
crossings drop; corpus lethal < 14; netlist-whole; default byte-identical.
- **WATCH (session-4 finding, MEMORY):** the vconf machinery is load-bearing — `_GRAV['pull']=-1` is a
  deliberate (buggy-looking) constant the fan/lane tuning is calibrated around; **do NOT "fix" `_GRAV`
  or re-tune `_GAP`/`_STEP`** (a full 24-config sweep already proved net-negative). Keep the placement;
  only route the leg smarter. The router is improvement-or-no-op via the oracle, so this is safe.
- **Risk:** a vconf leg's port sits on a body that grew back across the pin row; `_route_leg_2d` already
  auto-exempts the body containing an endpoint, but verify the routed vconf leg doesn't reintroduce a
  short (the oracle's lex won't catch a short — re-run `electrical`/`_eval_corpus` which does).

**A2b — half-midline nudge (SECONDARY, if A2 leaves residue).** Add `half_split ∈ {midline (current),
balanced, pin_gap, gravity}` — `gravity` puts a pull-up in the UP half (gravity-aligned, NOT vconf) even
if its pin is below the midline, eliminating the vconf leg entirely instead of routing around it.
Oracle-searched. ACCEPTANCE: borderline vconf pulls that clear by moving halves are taken; no regression.

**A3 — `cluster_bbox_overlap` (4 hard).** The comb/cluster grouping overlap. Re-check after A2 whether a
tighter assignment or the `array_origin` search clears it; if structural (cross-cluster), note for W6
(seam stitching). Lower priority than A2.

**A4 — re-validate + renders + doc.** `_eval_corpus.py oracle`; confirm corpus lethal drop, all
netlist-whole, default byte-identical (U3 standalone diff empty), toy PASS; renders under
`kicad_mcp/renders/schematic/<date>/assignment-search/`; update `MOTIF_BLOCKS.md` + this file; re-run
`_probe_assignment.py` (update its `BEST` dict to the new oracle picks) to confirm the both-short count
fell.

## Guardrails (same as the router work)

- **Every assignment is SCORED via `score_placement` (full production lex).** No eyeballing; the oracle
  picks. A candidate that looks better but scores worse IS worse.
- **Default path BYTE-IDENTICAL.** All knobs default to the current deterministic behaviour; verify the
  U3 standalone build diffs empty and the toy gate passes.
- **Ties keep the earlier (default) candidate** — a search is always improvement-or-no-op.
- **Don't touch pins.** The spec fixes block→pin; only half/lane/depth are free.
- **Keep the candidate set SMALL** (a handful of heuristic orderings, not permutations) — the search is
  per-cluster × per-strategy and must stay cheap (~0.2 s/candidate).

## Files

`experiments/greenfield_sch/`: `motif_blocks.py` (`fanout_place` L/R lane/half logic — the search site),
`_oracle.py` (lex+clutter fitness — already honest), `_eval_corpus.py` (`STRATEGIES` list),
`_probe_assignment.py` (the grounding probe — re-run to measure progress). Branch
`greenfield-sch-motifs`.

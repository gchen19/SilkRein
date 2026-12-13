# Motif-Block Fanout — living design doc

**This is a multi-session working doc. Update the STATUS line + SESSION LOG (newest last) every
session. Keep the contract / invariants sections current as the code evolves.**

**▶ NEXT SESSION: `NEXT_SESSION_2026-06-27.md`** — U5 is now FULLY clean except the structural
`cluster_bbox_overlap` (W6 seam); the only oracle LETHALs left are U3's 4 out-of-scope-buck crossings.
Session 9 (2026-06-27) shipped THREE wins: **(A3) U4's 3 `label_over_annotation`** (band captions to the
clear left gap), **(item #1) U5's 3 `wire_through_own_power_body`** by RE-ORIENTING the pierced glyph
perpendicular to the corridor wire (`_reorient_pierced_glyphs`), and **U5's residual LETHAL
`inter_net_wire_overlap`** by SNAPPING relocation lane candidates to the emit grid (two legs were scored
as distinct lanes but serialized onto the same grid line → collinear short). → **default corpus
lethal/hard 14/7 → 14/4; oracle 6/10 → 5/4** (U5 oracle now `(0,1,8,19)`; every residual HARD is the W6
`cluster_bbox_overlap`). U2/U3/U4-default/toy byte-identical, all eyeball-confirmed. Session 8 shipped
the block-relocation placer (corpus lethal 14→6) — pushed `3ba87bc`.

**▶ A2/A2b RESULT (2026-06-26): BOTH REFUTED — `A2_vconf_routing_result_2026-06-26.md`.** The keystone
hypothesis (route/re-halve the vconf legs to drain the both-short crossings) is wrong by measurement:
A2 (route_vconf via the 2-D router) drops U3 lethal 7→3 but SHORTS on deferred copper, and is
net-negative on U5 (router detours cross MORE than `_leg_around`'s lane-ordered Z); A2b (gravity
half-split) is catastrophic (U3 7→30). **What SHIPPED instead** = a NETLIST-AWARE oracle: the geometric
lex was BLIND to net-merge (a leg touching foreign copper shorts with no geometric defect), so the
oracle had been free to pick a shorted board — now `score_placement` gates on an in-process netlist
term + `build_cluster` backstops the winner with kicad-cli (falls back to default if broken). Corpus
unchanged **14/7 all netlist-whole**, default byte-identical, toy PASS. Deferred-copper-aware routing
(`route_vconf="last"`, route legs after ALL motif copper is down) was ALSO tried — STILL SHORTS: the
dense regions are copper-saturated AND the router's same-net exclusion is by unreliable net-NAME. The
whole A2 routing family is dead; the crossings need a PLACEMENT change. A geometric NET-ID
(`_geo_foreign_wires`, coincidence union-find — the foundational fix) was then BUILT: correct (frees
the genuinely same-net wires) but proof-of-value NEGATIVE. ⚠ CORRECTED diagnosis (an earlier "hits a
foreign PIN / saturation" read was a self-endpoint diagnostic BUG): with the router's exemptions applied,
3/6 U3 deferred legs route CLEAN; the shorting ones run COLLINEARLY over a foreign wire on the port's own
column (U3.7 QON over +3V0; U3.17 over SW = the out-of-scope deferred buck). KiCad bonds collinear/T but
NOT perpendicular crossings — so `_leg_around` crosses +3V0 perpendicularly (lethal-but-WHOLE) while the
router's plain-L overlaps it (short). The lethal mass is PERPENDICULAR crossings (netlist-whole); the fix
is PLACEMENT (don't share the column), not routing. NEXT = **targeted block/lane RELOCATION** (global
`_GAP`/`_STEP` spread is already refuted session-4); biggest in-scope target = U5-right control-net
cluster; U3-right ~4 crossings = out-of-scope buck. Cheaper alt = A3 hards. See result doc.

**▶ BLOCK-RELOCATION PLACER (`route_vconf="relocate"`) — GLOBAL, eyeball-CONFIRMED:** jointly assign every
vconf leg's vertical lane (post-pass, full geometry) to minimise total shorts+crossings+pierces, leg-vs-leg
included (`_relocate_vconf_legs_global`; exhaustive per edge group, else ICM) → **corpus lethal 14→6 hard
7→10 netlist-whole** (U3 (7,1,5,13)→(4,1,5,13) hard UNCHANGED; U5 lethal 6→1), default byte-identical, toy
PASS. The global form beats the greedy per-leg one (8/13) on BOTH axes: it counts mutual vconf-leg crossings
(U5 3→1) and the power-pierce term is a safe global tie-break (no greedy +1-lethal perturbation). EYEBALL
CONFIRMS (U5 control nets route clean down the right edge, no crossing) — a genuine legibility win, not a lex
artifact. Oracle-gated, default-OFF. Renders `renders/schematic/2026-06-26/relocation/`.

**▶ PRIOR NEXT (superseded by the A2 result): `NEXT_ASSIGNMENT_SEARCH_KICKOFF.md`** — the oracle searching
fanout ASSIGNMENT (which block → which half / lane). `_probe_assignment.py`: **66% of lethal crossings
between SHORT legs** = placement, not routing. Slice A1 (`lane_order`) landed (U5 cosmetic 15→11). The
keystone's A2/A2b prescription is now refuted (above); the underlying SHORT-leg-crossing diagnosis still
holds — it just needs a different lever than the two tried.

**▶ STRATEGY / PRIOR ART: `../prior_art_and_codebase_eval_2026-06-25.md`** — why the spring solver
deadlocked (provable), how the motif approach matches the field's consensus, the scoped backlog
(W0–W6: wire-vs-label policy, connection-priority wiring, recognizer, CP-SAT escape hatch, seam
stitching), and an evaluation protocol for ELK/tscircuit/netlistsvg/SKiDL (build-vs-borrow).

> STATUS (2026-06-25, session 7): **2-D leg router BUILT + the oracle made HONEST.** New
> `_route_leg_2d(T,P,obstacles)` routes an axis-aligned pin->port path that dodges bodies (bboxes),
> foreign pins (points) and foreign-net wires (segments) — plain-L first, then LIFT the blocked run
> over the obstacle span on a clear track (sweeping tracks outward). Wired in twice: (S2) the
> decap-array TIE — the plain tie ran straight THROUGH C19.1 and bonded +5V↔+3V0 (a real SHORT the
> wire-score never saw); the routed tie dodges it and the comb is now netlist-whole. (route_legs knob)
> place-then-route the deferred L/R legs against the fully-placed edge → **U3 cosmetic 13→10**, no new
> defect, netlist-whole. THE BIG FIX: `score_placement` now scores the **full PRODUCTION lex
> `(lethal,hard,soft,cosmetic)`** (from the same in-memory `diagnose` the gate uses) with glyph-clutter
> as a pure TIEBREAKER — replacing the hand-weighted 4-kind wire subset. This GUARANTEES the oracle
> never picks a layout the gate scores worse (improvement-or-no-op against the real detector), and
> brought the ORACLE corpus hard 8→7 (== the default corpus — the old wire-score oracle wrongly picked
> the U2 comb, which carries +1 hard the subset couldn't see). Also the +5V comb rail-marker now stubs
> off the bus (cleared 2 lethal `wire_over_power_glyph` on the U5 comb) and the comb origin is
> oracle-searched (`array_origin` ∈ outboard/near/far). HONEST FINDING (deviates from the kickoff's
> literal S2 "flip u5 to the array"): under production-lex scoring the comb does NOT beat the fan on
> u2/u5 — it carries an intrinsic GND-bus-termination graze + far-cap (`critical_attach_far`) +
> cluster-bbox/remnant stacking, all REAL (if minor) defects; the kickoff's expected flip was written
> under the misleading wire-score. The comb IS netlist-whole + 2 lethals cleaner WHEN chosen, but it is
> genuinely not lower-lex, so the oracle correctly keeps the fan (no regression). R0 RESIDUAL (u3
> divider tap, `wire_through_body`=1): the tap clips its OWN top-R body — the port pad sits ON that
> body, so it can't be excluded-and-avoided; needs a divider-motif top-exit stub, NOT obstacle routing.
> Corpus oracle: toy `(0,0,18,6)` / U2 `(0,1,1,5)` / U3 `(7,1,5,10)` / U4 `(1,4,2,3)` / U5
> `(6,1,7,15)`, all netlist-whole, **lethal=14 hard=7**. DEFAULT (non-oracle) path BYTE-IDENTICAL (U3
> standalone diff empty); toy gate PASS. Files: `motif_blocks.py` (`_route_leg_2d` + `_seg_hits_*` +
> `_route_obstacles`, `route_legs`, `array_origin`), `_oracle.py` (lex+clutter score), `_eval_corpus.py`
> (strategy list). Renders `kicad_mcp/renders/schematic/2026-06-25/2d-router-and-honest-oracle/`.

> STATUS (2026-06-25): **whole corpus (toy + u2/u3/u4/u5) now builds NETLIST-WHOLE** via the block
> path. Session-5 added motif coverage so u2/u4/u5 (which the block system left with net gaps) close:
> `pin_bridge` + `control_cap` wired into a shared `place_deferred`; `_place_loose_connectors` now also
> binds a connector whose signal net has no wire tap (U2 J3 +BATT, by name); new `bind_rail_remnants`
> binds dangling named-rail nodes (bare IC rail pins like U5.6/U5.15/U4.5, and 1-pad TestPoints like
> U4 TP1/TP6, U5 TP2). Corpus: toy `(0,0,18,6)` / U2 `(0,1,1,5)` / U3 `(7,1,5,13)` / U4 `(1,4,2,3)` /
> U5 `(6,1,7,15)`, **all netlist_ok=True, 0 shorts / 0 unconnected**; corpus lethal/hard held at 14/7
> (binding adds only soft/cosmetic labels). U3 byte-IDENTICAL (the binder is a no-op on it). Corpus eval
> harness: `experiments/greenfield_sch/_eval_corpus.py` (`[diag]` prints per-cluster netlist gaps).
> Earlier session wins (still in): (item 2) IC GND-pin glyphs orient OUTWARD; (item 3) J7
> connector wired → u3 netlist WHOLE; (item 1) divider gets the DEEPEST lane on its edge.
> Toy (all 4 motifs, 4 sides) PASSES `(0,0,18,6)` — netlist whole, 0 lethal, **0 hard** (was
> `(0,4,19,5)`; the 4 `wire_through_own_power_body` were the IC side-pin GND glyphs hanging into the
> horizontal leg lanes — orienting them outward cleared all 4). u3 builds end-to-end `(7,1,5,13)`,
> **netlist WHOLE, 0 shorts / 0 unconnected** (was `(11,2,6,12)` netlist-INCOMPLETE: J7 never placed).
> u3 lethal 11→7, hard 2→1: the LEFT-edge block fanout dropped from 8 geometric defects (7 lethal + 1
> hard) to 2 by giving the tall multi-port divider the DEEPEST lane — the fanned neighbours (R1@pin4,
> R11@pin7) no longer reach OUT across the R2/R3 stack. Residual 2: the now-deep divider's own
> top-tap leg is a long horizontal that crosses R1's body (R1 = the vconf pull-DOWN on pin 4, whose
> GND-down body extends into the pin-5 row). A pure leg-router was tried for this and REVERTED
> (net-negative — detours short or cut the divider's own R3; see session-3-cont): the residual is a
> PLACEMENT problem (nudge R1's body off the tap row), now NEXT-item #1.
> The 4 right-side crossings are the deferred buck (SW↔Pad17), not the fanout. Branch
> `greenfield-sch-motifs`, sandbox `experiments/greenfield_sch/`. Files: `motif_blocks.py`,
> `build_blocks_toy.py`, `build_u3_blocks.py`, `motifs.py` (`ic_power_glyphs`, `connector_2pin`).
> Renders `kicad_mcp/renders/schematic/2026-06-25/motif-blocks-divider-deep/`.

---

## Thesis — two decoupled phases

The user's correction to the old `edge_fan` tangle (which fused motif-drawing + body-placement +
leg-routing into one shared-column channel router). Split them:

- **Phase 1 — MOTIF SYNTHESIS.** Each sub-circuit (decap, pull, voltage divider, LED indicator,
  bootstrap, crystal, …) is a `synth_*` function that draws a **clean, conventional, gravity-locked**
  block at a given attach point and returns a `MotifBlock` describing its ports + extent. Correct
  and legible **in isolation**; knows nothing about placement.
- **Phase 2 — FANOUT PLACEMENT.** `fanout_place` packs blocks around the IC by pin EDGE/CORNER,
  sees only each block's **ports + reach + gravity** (never its internals), routes **one L-wire per
  port → IC pin**, and **never rotates a block out of its gravity lock** (move the body, keep the
  orientation). Collisions are block-vs-block; legs are simple Ls.

This makes invariants (GND-down, VDD-up, divider-stack, LED-chain) properties the placer *cannot*
violate, and reduces phase 2 to "pack blocks, wire ports."

## The `MotifBlock` contract (`motif_blocks.py`)

```
MotifBlock:
  refs       : part refs the block owns
  kind       : "decap" | "pull" | "fb_divider" | ...
  ports      : list of (net, world_xy, ic_pin) — each PAD that wires to a specific IC pin
  reach      : body extent along the gravity axis (mm), for packing
  grav       : +1 body grows DOWN from the port (GND end), -1 grows UP (rail end)
  gnd_glyphs : GND power-syms emitted (for the GND-down invariant check)
```

A **port** is a pad that wires to a named IC pin. Rail/GND ends that bind by a glyph (a power
symbol or a by-name rail marker) are NOT ports. `ports` is a LIST: decap/pull have one (the anchor
pin); the divider has TWO (mid tap → anchor pin, top tap → the sampled pin); GND stays a glyph.
`fanout_place` wires EVERY port to its own IC pin, picking the knee orientation from that pin's edge.

## Invariants (the placer must preserve these)

1. **Decap GND glyph points global-DOWN.** Always. The toy gate asserts it.
2. **Pull rail glyph points global-UP** (VDD-up convention).
3. **Gravity-lock:** a block is only ever TRANSLATED, never rotated, so its glyph orientation is
   fixed. When clearance forces a move, move the BODY.
4. **One L-wire per port**, exact endpoints (the QFN symbol is off-grid — snapping a wire endpoint
   slides it off the pin and breaks the connection; wire to the exact pin tip + exact pad).
5. **Netlist == spec** and **0 lethal** gate every toy.

## The fanout placer — current rules (`fanout_place`)

- Group items by IC edge.
- **L/R edges — PIN-HALF SPLIT (replaced the corner-drain):** split the edge's SINGLE-PORT blocks by
  PIN POSITION about the edge midline — pins above fan UP, below fan DOWN — and pack each half outward
  from `mid_y` by body reach, each block in its own DEPTH LANE. Splitting by pin position (not
  gravity) is what kills the dense-edge interleave: a low pin's block always fans down, so its leg
  never crosses the upper pins' legs (the corner-drain's gravity split forced exactly that crossing).
- **GRAVITY-VS-FAN conflict:** gravity is locked (a pull's rail glyph must point up, a decap's GND
  down), so a block can land in the half that fans AGAINST its gravity (its body grows back across the
  pin row). Flagged `vconf`: push the body an extra reach OUTWARD (clears the pin row in X) and route
  EVERY leg with `_leg_around` (a Z in a clear lane inboard of the body, then a stub across to the
  port — beside the body, never through it).
- **DIVIDER (multi-port):** placed ALIGNED with its two adjacent pins (mid tap straight out from
  `mid_pin`), held OUT of the up/down fan. Its stack already spans the pin region; fanning it pushes
  an arm back across the pins and self-shorts. Its DEPTH lane is assigned AFTER the fan, at the
  DEEPEST lane on the edge (`deepest + i·_STEP`), so a fanned neighbour on an adjacent pin doesn't
  reach OUT across the divider stack (u3: this dropped the left edge 8→2 geometric defects). The
  trade is that the divider's own top-tap leg lengthens — when an adjacent vconf body sits on that
  tap's Y row it still crosses (the open 2-D-router residual).
- **TOP/BOTTOM edges:** fan to the SIDE (the user's "top/bottom fan left/right") — offset toward
  the near corner, leg routed vertical-first so it runs BESIDE the block, plus a depth boost when
  gravity points back at the IC.
- **KNOWN LIMIT:** u3's left edge (pins 4-8, a tight pull cluster at ~2.54 mm pitch) still leaves
  8 `inter_net_wire_crossing` + a few foreign-pin/body. Per-pin lanes / minimal-spread / a pull-bank
  block is the open polish (NEXT item 1).

## Toy + gate (`build_blocks_toy.py`)

QFN16 with a decap + pull on ALL FOUR sides. Gate: `netlist == spec`, 0 lethal, GND-down. Run:
```
cd kicad_mcp && .venv/bin/python ../experiments/greenfield_sch/build_blocks_toy.py [label]
```
IC center must be ON the 1.27 grid (`[109.22, 95.25]`) — the QFN16 symbol's pin offsets are
1.27-multiples, so an off-grid center makes pins off-grid and power glyphs/wires fail to bind.

## Built / planned synthesizers

| motif | synth | status |
|---|---|---|
| decap | `synth_decap` | ✅ green (GND-down, optional rail glyph) |
| pull (up/down) | `synth_pull` | ✅ green (rail-up) |
| fb_divider | `synth_fb_divider` | ✅ green — multi-port (mid tap + top tap), GND-down stack |
| LED indicator | `synth_indicator` | ✅ green — R+LED chain; rail-anode (grav-up) + gnd-cathode (grav-down) |
| bootstrap cap | — | ⬜ (BTST↔SW; the u3 loop-back lives here) |
| crystal | — | ⬜ |
| voltage divider (LM317 ADJ) | — | ⬜ |

## Backlog / open problems

1. **General corner-drain placer** — arbitrary pin→motif assignment (not the toy's hand-picked
   pins): split each edge at the midline, fan toward corners, respect gravity-lock. The hand-authored
   u3 reference (`design/greenfield/region_reservation/u3_reference/`) is the tuning oracle for
   lane pitch + corner bias.
2. **2 residual hards** on the toy (`wire_through_own_power_body`) — a VCC glyph grazes on a tight
   side; needs a small clearance pass.
3. **Multi-port packing** — a divider/indicator occupies multiple pins; the placer must reserve the
   span and not collide with single-pin blocks on the same edge.
4. **Wire the REAL recognisers into `fanout_place`** (replace `edge_fan` for the corpus) and re-run
   u3 / the clusters. This is the payoff step.
5. **Block bbox packing** — currently depth-staircase; a real bbox packer would tighten it.

## Session log (newest last)

- **2026-06-24 (session 1):** Built the two-phase foundation. `MotifBlock` + `synth_decap` +
  `synth_pull` + `fanout_place` (depth-staircase, L/R straight, T/B side-fan, corner-drain pin
  order). Four-sided toy PASSES `(0,2,17,4)`. Key bugs fixed: wire to exact off-grid pin tip; place
  pad exactly at the port; on-grid IC center; T/B leg routed beside the block (was through the cap).
  Commit `7b63628`. Render `kicad_mcp/renders/schematic/2026-06-24/four-sided-block-fanout/`.
- **2026-06-24 (session 1 cont.):** `synth_fb_divider` — the MULTI-PORT case. Refactored
  `MotifBlock.port_net/port_at` → `ports` LIST; `fanout_place` wires every port to its own IC pin.
  Divider = `top_net(top)-Rtop-mid-Rbot-GND(down)` stack, mid tap → anchor pin, top tap → sampled
  pin; pad-aware (`rtop_mid_pad`/`rbot_mid_pad`). Toy now adds a divider owning the LEFT edge;
  PASSES `(0,3,17,5)`. Lesson: stack order must match pin order (top tap → UPPER pin) else legs
  cross; a tall multi-pin block wants its edge to itself (don't stack a decap under it).
  3 residual hards (`wire_through_own_power_body`, a VCC-glyph graze) still open — clearance pass.
- **2026-06-24 (session 1 cont.):** `synth_indicator` — the LED+R chain. Two variants via
  `rail_anode`: rail-anode (`pin→R→LED→rail`, grav-UP, the u3 PG/STAT active-low LEDs) and
  gnd-cathode (`pin→R→LED→GND`, grav-DOWN). Pad-aware (R + LED). Generalised `_vertical_2pin` to
  pick a base rotation so a horizontal-default part (Device:LED) stands vertical. Toy now shows ALL
  four motif types — divider (L), indicator (R), decap+pull (T/B) — PASSES `(0,4,19,6)`. 4 residual
  hards (VCC-glyph graze on a tight side).
- **2026-06-24 (session 1 cont.):** REAL-RECOGNISER INTEGRATION (first cut). `synth_pull` gained
  pull-DOWN (rail=GND → GND-down, grav+1). `build_u3_blocks.py` maps u3's `analyze` plan →
  `fanout_place` (decap/pull/divider/indicator), buck_out + bootstrap_cap drawn by the OLD motifs.
  Builds u3 end-to-end: ALL motifs synthesized + wired, block GND glyphs all DOWN. But the dense
  LEFT edge piles (7 appendages, no vertical spread) → `(11,8,6,13)`, 2 shorts. Render
  `kicad_mcp/renders/schematic/2026-06-24/u3-via-blocks/`. CONFIRMS: synthesis + wiring + the
  contract all hold on the real cluster; the gap is purely PHASE-2 placement on a dense edge.
  The depth-staircase must become a corner-drain (split at midline, vertical spread ≥ reach).
- **2026-06-24 (session 1 cont.):** CORNER-DRAIN placer (the dense-edge unlock). `fanout_place` L/R
  edges now split blocks by gravity → rail-up fan UP, GND-down fan DOWN, packed by body reach, own
  depth lanes. Tried 3 variants: depth-staircase (toy pass, u3 11 lethal + 2 SHORTS), centred
  pin-order spread (toy FAIL), up/down corner-drain (KEPT — toy pass `(0,6,19,7)`, u3 spreads into a
  vertical fan, NO shorts/unconnected, GND-down). u3 residual = long mid-pin legs CROSS (visual, 26
  `inter_net_wire_crossing`, netlist whole). Render
  `kicad_mcp/renders/schematic/2026-06-24/u3-via-blocks/u3_via_blocks_cornerdrain.png`. The fanout
  LOGIC is complete (structural placement + gravity-lock + connectivity); the open piece is a 2D
  leg-router / minimal-spread to clear the crossings on the densest edges.
- **2026-06-24 (session 1 cont.):** LEG-ROUTER attempt — NEGATIVE, reverted. Built a river/channel
  router (`_route_legs`: split up/down, nest each leg in its own channel by pin order). It made u3
  WORSE (42 vs ~22 crossings) — channels near the pins create long final horizontals that cross.
  Root finding: u3's crossings come from TWO sources a single pass can't fix: (1) up-fan vs down-fan
  legs INTERLEAVE at the shared pin column (a low pin's up-leg must cross the down-fan legs on the
  pins above it); (2) some crossings are the BOOTSTRAP loop-back (drawn by the OLD bootstrap_cap, not
  the block system) — the documented-intentional u3 crossings. Clearing them needs a real 2D channel
  router (edge_fan-class) OR a PIN-HALF split (top-half pins fan up, bottom-half down — the user's
  original idea, NOT the gravity split) so up/down don't interleave; pin-half + per-block depth lanes
  is the most promising untried combo (keeps legs short like the staircase, separates up/down like
  the corner-drain). Reverted to the committed corner-drain (netlist-whole, electrically correct).
  NEXT: try the pin-half split; if that leaves body-blocks-leg crossings, the full channel router.
- **2026-06-24 (session 1 cont.):** PIN-HALF SPLIT — CONFIRMED the answer (not yet gate-clean).
  Split a dense edge by PIN POSITION (pins above the mid fan UP, below fan DOWN) instead of by
  gravity. u3 crossings **22 -> ~5** — a dramatically cleaner, legible schematic (render
  `kicad_mcp/renders/schematic/2026-06-24/u3-via-blocks/u3_pinhalf_split_PROMISING.png`). THE lever:
  each block stays in its half near its pin, no up/down interleave, short legs. REMAINING before it
  lands (reverted for now — it FAILS the toy gate + leaves 2 u3 shorts): (1) MULTI-PORT port offset —
  a divider's anchor (mid tap) is the body CENTRE, not an end pad, so `port = slot - grav*reach/2`
  shifts it half a reach and its legs cross R5/R6. Fix: expose the port-to-centre offset on
  MotifBlock (decap/pull = +/-reach/2, divider = 0, indicator = its R-drive offset). (2) 2 u3 shorts
  from tight packing near the mid — needs a min-clearance push off the IC/siblings. The mid_y fan
  gave fewer crossings than top_y. Committed state stays the corner-drain; PIN-HALF is the clear,
  evidence-backed continuation — finish (1)+(2) and it replaces the corner-drain.

- **2026-06-24 (session 2):** PIN-HALF SPLIT + GRAVITY-VS-FAN FIX SHIPPED — replaces the corner-drain
  in `fanout_place`. The committed corner-drain baseline actually measured `(26,5,4,24)` + 4 shorts on
  u3 (the session-1 "netlist whole" claim was optimistic). Built it in four moves, each measured:
  (1) **pin-half split** — L/R edges split by PIN POSITION about the edge midline (`mid_y` fan, pack
  outward by reach), not by gravity; this kills the up/down leg interleave on the dense left edge (u3
  crossings 19 → ~5). (2) **gravity-vs-fan** (next-session item #1, THE fix) — a block whose gravity
  opposes its assigned fan (`_GRAV[kind] == -fan`) is flagged `vconf`: its body is pushed an extra
  reach OUTWARD (clears the pin row in X) and EVERY leg routes via new `_leg_around` — a Z that runs
  the vertical part in a clear lane inboard of the body (`pin_x + o*lane`, past the pin tips, before
  the body) then stubs across to the port, BESIDE the body. First tried vertical-first along the pin's
  own column → ran the leg through the neighbouring IC pins (`wire_through_foreign_pin`); the
  `_leg_around` lane is the fix. (3) **divider alignment** (item #2 reframed) — the tall multi-port
  divider can't be fanned: its stack always reaches an arm back across the pins (a `top_pin` that sits
  BETWEEN the mid pin and the body), so fanning it up OR down self-shorts (R5.1≡R5.2). Place it ALIGNED
  with its two pins (mid tap straight out from `mid_pin`, lane = base depth), held out of the fan;
  both legs run straight. This + routing all conflict legs took the toy 6 lethal → 0. (4) cleanup.
  RESULT: toy PASSES `(0,4,19,5)` netlist-whole/0-lethal/GND-down; u3 `(13,5,5,16)`, lethal 26→13,
  **shorts 4→0**. Residual u3 = 8 crossings + foreign-pin/body on the tight left pull cluster (pins
  4-8). The J7/U3.6/U3.15 netlist gap is PRE-EXISTING (deferred buck_output/connector motifs — the
  corner-drain baseline had it too), NOT the block fanout. Renders
  `kicad_mcp/renders/schematic/2026-06-24/pinhalf-gravity-fan/{toy,u3}_pinhalf.png`.

- **2026-06-24 (session 2 cont.):** CLUSTER-THINNING (next-item 1, partial). Detected the actual u3
  crossing pairs with a segment-intersection sweep (`/tmp/dbg_cross.py` pattern): 7 measure-crossings
  = 3 block-fanout (C6↔R11, divider↔R1) + 2 deferred buck (SW↔Pad17) + glyph stubs. ROOT of the
  fanout ones: a gravity-vs-fan block packed LAST in its half got the DEEPEST lane, so its
  `_leg_around` approach ran a long horizontal at pin-Y that crossed every shallower block's leg (C5
  on the up half crossed both pin-3 appendages). FIX: decouple lane from slot order — conflict blocks
  get the INNERMOST lanes (`sorted(half, key=lambda it: id(it) not in vconf)`), so their Z stays short.
  u3 `(13,5,5,16)` → `(11,2,6,12)`: lethal 13→11, hard 5→2, `wire_through_own_power_body` 3→1. The 3
  residual fanout crossings are a deep NON-conflict leg crossing an inner conflict/divider vertical —
  inherent to the 1-D lane heuristic (a deep leg's pin-Y horizontal must cross any inner vertical in
  its Y span). Needs a real 2-D channel router. Renders refreshed.

## Session log (cont.)

- **2026-06-25 (session 3):** Knocked down the three remaining NEXT-SESSION items, each measured.
  (item 2, ✅) `wire_through_own_power_body` — the toy's 4 HARD were NOT block glyphs (those were all
  clean) but the IC GND-PIN glyphs from `ic_power_glyphs`, stubbed outward yet rendered rot-0 (DOWN),
  so on the L/R edges their triangles hung into the horizontal block-leg lanes. Fix: orient each IC
  glyph body along its pin's outward axis via `_glyph_rotation_along` (exactly as `gnd_pin_glyph`
  already does; the doc explicitly exempts IC-pin glyphs from GND-down). `ic_power_glyphs` is toy-only
  so no corpus golden risk. Toy `(0,4,19,5) → (0,0,18,6)`, all 4 HARD gone, netlist whole.
  (item 3, ✅ — parallel agent) J7 connector netlist gap: J7 was only the divider's mid-net, never
  emitted as its own appendage, so neither pad was placed/wired. New `connector_2pin` (motifs.py) +
  `_place_loose_connectors` (build_u3_blocks.py) place any unplaced 2-pin connector in the open left
  lane and wire its signal pad onto the net's tap via a geometric junction (a by-NAME label does NOT
  bond — the netlister names the tap after a non-J7 member). u3 `netlist_ok=False → True`, shorts=0,
  lethal/hard held, +3 cosmetic (J7 text grazes). (item 1, ✅ partial) Dense LEFT edge: the pull-bank
  alt does NOT fit (u3's left edge is 8 appendages of 5 kinds — indicator+pull on pin 3, pull-down,
  divider, pullup, decaps, bootstrap — not a uniform bank). Tried + measured: slot-order lanes (WORSE,
  8→11 — confirms the vconf-inner heuristic earns its keep), depth/step sweep (NO change — the
  crossings are topological not spacing). WIN: give the tall multi-port divider the DEEPEST lane on
  its edge (assigned after the fan) so fanned neighbours don't reach across the R2/R3 stack. u3 LEFT
  8→2, total lethal 11→7, hard 2→1; toy byte-stable (its divider is alone on the edge → `deepest`
  default keeps lane=`_DEPTH`). Residual 2 = the deep divider's own top-tap long horizontal crossing
  R1's GND-down body (vconf pull-down on the adjacent pin) — the 2-D channel-router case still open.
  Renders `kicad_mcp/renders/schematic/2026-06-25/motif-blocks-divider-deep/`.

- **2026-06-25 (session 3 cont.):** 2-D LEG-ROUTER first cut — NEGATIVE, reverted (clean tree stays at
  the divider-deepest `(7,1,5,13)`). Built a place-then-route refactor: collect every leg, then route
  each L/R leg with `_route_leg_2d` — straight L when its horizontal is body-clear, else a detour that
  drops into a near-pin vertical channel and runs the long horizontal at a body-FREE Y track (the port's
  Y or just clear of each body). Findings, each measured:
  (a) the bare detour CUT NETLIST — 2 shorts: threading the channel UP past pins 3-4 to reach pin 5
      merged the divider top-tap net into the pin-3 net. A pure leg-router MUST avoid pins + foreign
      wires, not just bodies. Added hazard (every part's pin/pad) + foreign-wire (collinear-overlap +
      endpoint-pierce) rejection.
  (b) STILL shorted, because the only leg that detours (the divider top-tap) threads the pin column,
      where a foreign pin's own outward leg crosses the channel. Added a guard: reject any detour whose
      channel spans a same-edge foreign pin's Y. Now netlist-WHOLE but `(8,1,5,11)` — the detour cut the
      divider's OWN R3 (my body-exempt was per-BLOCK; only the connected PART should be exempt).
  (c) fixed the exempt to per-part → `(7,3,5,12)`: lethal back to 7 but **hard 1→3**. Every "safe"
      detour the router can take trades one defect for another (a crossing or a glyph graze), and the
      ONE case that matters — the divider top-tap vs R1 — has no safe route at all (up = short, around =
      cut R3). CONCLUSION: a pure leg-router is the wrong tool for this residual; it's a net regression.
  The residual is a PLACEMENT problem: R1 is the pull-DOWN on pin 4 whose GND-down body grows INTO pin 5's
  row, sitting squarely in the deep divider's tap corridor.

- **2026-06-25 (session 3 cont. #2):** PLACEMENT-NUDGE shot — also NEGATIVE, reverted, but it found the
  ROOT CAUSE. Built a pass that, after lane assignment, pushes a block whose predicted body-centre lands
  on a divider tap row further along its fan. Measured: `(7,1,5,13) → (10,2,5,13)` — WORSE. Pushing R1 up
  collides with the crowded pin-3 region (indicator R29/D5 + pull R9 both stack on pin 3, fanned up), so
  there is nowhere clean to put it. **ROOT CAUSE found:** `_GRAV['pull'] = −1` (hardcoded UP) mis-handles
  pull-DOWNs — `synth_pull` grows a GND-rail pull DOWN (`grav=+1`) but the PLACER computes its port offset
  and its gravity-vs-fan (`vconf`) flag with `−1`. So every pull-down is mis-placed: R1's body lands
  centred EXACTLY on pin 5's tap row (measured body-centre 33.02 == pin-5 Y 33.02). Fixing `_GRAV` to the
  actual grav (`_item_grav`: pull-down→+1) regresses u3 HARD `(7,1,5,13) → (14,5,5,10)` — the whole
  fan/lane/vconf tuning is calibrated AROUND the bug. So the real fix is a two-parter, NOT a quick shot:
  (1) make the placer pull-down-aware (actual grav in vconf + port offset), THEN (2) re-tune `_GAP`/`_STEP`/
  `_DEPTH`/the conflict-inner ordering against the corpus. Only after that is the nudge (or any tap-corridor
  fix) meaningful. Both shots reverted; tree stays at the clean divider-deepest `(7,1,5,13)` netlist-whole.

- **2026-06-25 (session 4):** TWO-PART FIX (pull-down grav + re-tune) — done IN FULL, NET-NEGATIVE,
  reverted. Built a CORPUS eval (`_eval_corpus.py`: toy + u2/u3/u4/u5 through `fanout_place`) — the first
  multi-cluster scoring harness; baseline corpus **lethal=14 hard=7** (toy `(0,0)`✓ + U3 `(7,1)`✓
  netlist-whole; U2/U4/U5 partial coverage, not netlist-whole). Part 1: `_item_grav` in the `vconf` test +
  port offset. CONFIRMED CORRECT where it bites — **U4 `hard 4→1`** (its pull-downs now placed right) — but
  **U3 `(7,1)→(14,5)`**: the now-correctly-vconf pull-downs (R1@4, R8@14) route with `_leg_around` (→ +6
  crossings) and their GND glyphs get pierced (`wire_through_own_power_body` 1→4). Part 2: a 24-config grid
  sweep of `_DEPTH`×`_STEP`×`_GAP`×`_CONFLICT_INNER` (made `_GAP` + the conflict-inner toggle module
  constants). **NO config recovers U3** — best is `D13.97 S6.35 G3.81 C1` at corpus lethal=20 / U3=13, still
  ~2× the buggy baseline's U3=7. Plan-B (correct port offset but keep pull-downs OUT of `vconf`) → U3
  `(9,6)`: keeps U4's gain but trades crossings for HARD body-overlaps (the un-pushed body grows into the
  pin row). VERDICT: the `_GRAV` bug is genuinely LOAD-BEARING — correcting it helps U4 but hurts U3 more,
  and the regression is STRUCTURAL (vconf pull-down handling: `_leg_around` crossings + GND-glyph pierce),
  which constant tuning cannot fix. The grav fix only pays off WITH a part-3 redesign of how a vconf
  pull-down is drawn/routed (clear its GND glyph; route its leg without crossings) — a bigger build than a
  re-tune. Reverted to the clean `(7,1,5,13)`. Side finding: the corpus eval shows U2/U4/U5 are NOT
  netlist-whole (missing motif coverage) — completing that (old next-item #2) is higher-value than U3's
  last 2 defects.

- **2026-06-25 (session 5):** MOTIF COVERAGE — U2/U4/U5 → NETLIST-WHOLE. Rebuilt the corpus eval
  (`_eval_corpus.py`, `[diag]` mode prints each cluster's analyze plan + spec_only/emit_only netlist
  partitions). Diagnosed + closed each gap, measured at every step: (a) `pin_bridge` (U5 R6 across
  REF/REF_RTN) and `control_cap` (U4 C23 on EN, drawn `decap_vertical(rail_marker_on=False)` + the
  `_control_cap_gap` clear-step) were produced by `analyze` but handled NOWHERE in the block path — wired
  both into a shared `place_deferred(geom,parts,cat,ic,deferred)` (also de-duplicates the buck/bootstrap/
  gnd loop that build_u3 + the eval each had). (b) `_place_loose_connectors` SKIPPED a connector whose
  signal net has no on-board wire tap (U2 J3 on +BATT, a 1-node net) — now places it in the open lane and
  binds the signal pad BY NAME (the net IS a real rail name, unlike J7's mis-named tap). (c) new
  `bind_rail_remnants` binds named-rail nodes the motifs leave dangling: a bare IC rail pin no decap
  anchored (U5.6/+5V, U5.15/VBUS, U4.5/+3V0 — the buck `bridge=True` output) gets an outward rail glyph;
  a 1-pad TestPoint on a named rail or GND (U4 TP1→GND glyph-down, TP6→+3V0; U5 TP2→VBUS) is placed in an
  open lane + by-name marker. Only UNBOUND nodes are touched, so whole nets are untouched — `bind_rail_
  remnants` is a verified NO-OP on U3 (geom element counts identical; U3 `.kicad_sch` BYTE-IDENTICAL to the
  pre-coverage build). RESULT: toy `(0,0,18,6)` / U2 `(0,1,1,5)` / U3 `(7,1,5,13)` / U4 `(1,4,2,3)` / U5
  `(6,1,7,15)` — **all 5 netlist_ok=True, 0 shorts/unconnected**; corpus lethal/hard HELD at 14/7 (binding
  is soft/cosmetic-only). Eyeballed U4/U5 (renders `kicad_mcp/renders/schematic/2026-06-25/corpus-netlist-
  whole/`): bindings land correctly. NOTE U4 has pre-existing floating TestPoints (TP3/TP4/TP5) on non-U4
  nets — cosmetic, not counted, not introduced here.

- **2026-06-25 (session 6):** ORACLE PLACEMENT SOLVER (the user's ask: the fanout doesn't check for
  wire-on-wire to find an optimal placement). Plus a decap-array first cut (reverted, see below).
  FRAMEWORK (`_oracle.py`): `score_placement(geom,parts,cat,diag_spec)` serializes + runs the production
  `diagnose` detector pass IN MEMORY (pure Python, NO kicad-cli — ~0.2 s/candidate) and returns a weighted
  WIRE-placement score (`inter_net_wire_crossing` 1.0, `wire_through_body`/`_foreign_pin` 2.0,
  `_own_power_body` 0.25); `best_strategy(build, strategies, …)` runs each candidate, scores, keeps the
  lowest (ties → the earliest = the current default, so a search is improvement-or-no-op). `fanout_place`
  gained a `strategy` knob (first: `divider_lane` deepest|base); default path BYTE-IDENTICAL (U3 sch
  unchanged, toy PASS). `_eval_corpus.py oracle` runs the search per cluster. VALIDATION: the oracle
  REPRODUCES the hand-found divider-deepest automatically — U3 `deepest`=8.00 vs `base`=15.25 → picks
  deepest; U2/U4/U5 have no divider so both score equal → default. Oracle corpus == default corpus (no
  regression). The framework is the foundation: each new placement choice (decap array, fan direction,
  remnant origin) becomes a searchable knob. DECAP-ARRAY MOTIF (`synth_decap_array`) — BUILT + correct,
  gated behind the `decap_array` strategy knob (OFF by default; default path BYTE-IDENTICAL). It draws N
  same-named-rail decaps as a clean comb (rail bus + GND bus, ONE marker + ONE GND glyph, pitch 7.62) and
  TIES into the rail partition by a real leg from the bus to the nearest anchor pin — this fixes the v1
  break (pure name-bind lost u2's UNNAMED +VSYS buck output; the tie-leg now merges it). u2 + u5 stay
  netlist-WHOLE with the array on. BUT it does NOT auto-win on wire-score: (1) its open-space placement
  below the IC COLLIDES (u5 array `cluster_bbox_overlap` + GND-bus grazes → hard 1→5, score 6.0→7.0); (2)
  CRUCIALLY u5's 6 crossings are ELSEWHERE (the +5V fan causes none), so even a perfectly-placed array
  only MATCHES the fan's score — the array's win is LEGIBILITY (de-staircase), which the wire-score does
  not measure. So the oracle (ties→default) keeps the fan. FINDING: the array is a legibility motif, not a
  crossing-reducer.

- **2026-06-25 (session 6 cont.):** LANDED the decap array via ORIGIN SEARCH + a LEGIBILITY TERM. (1)
  Origin: extract the array groups before the fan but PLACE them AFTER, OUTBOARD of their own rail edge
  (`_clear_array_origin` — beyond the placed extent, at the rail pins' tangential centre, tie-leg to the
  nearest pin), so the comb sits in clear space (killed the below-IC `cluster_bbox_overlap`). (2) Legibility
  term in `score_placement`: a sub-unit clutter cost (`0.4 × (power_symbols + labels)`) — the staircase fan
  draws N rail markers + N GND glyphs, the comb draws ONE + ONE, so the comb scores lower; weighted so it
  only tips otherwise-close candidates, never overrides a real crossing. (3) `decap_array` is now an oracle
  STRATEGY. RESULT: the oracle PICKS PER-CLUSTER — U2 takes the array (5.45 < 6.00 fan: the +VSYS/+5V output
  caps become a clean comb) and U5 KEEPS THE FAN (array 16.25 > 15.60: u5's far-left +5V comb makes its
  tie-leg cross the intervening +3V0, a real wire cost the oracle correctly refuses). U3/U4 unchanged (no
  named-rail decap groups). DEFAULT (non-oracle) path BYTE-IDENTICAL — the array only appears under
  `_eval_corpus.py oracle`; standalone U3 sch unchanged. Renders
  `kicad_mcp/renders/schematic/2026-06-25/oracle-decap-array/` (U2_oracle_array = the comb the oracle chose;
  U5_array_rejected = the comb it refused, showing the +3V0 crossing). RESIDUAL: u2's comb adds 2 minor
  `wire_through_own_power_body` grazes (hard 1→3 in oracle mode) — the legibility win outweighs them but a
  perfectly-clean comb (no grazes, better label pack) + a crossing-free u5 connection are the polish.

- **2026-06-25 (session 6 cont. #2):** Tried to fully clean the comb residuals (user ask: fix u2 grazes +
  route u5 tie crossing-free). PARTIAL: bumping `_clear_array_origin`'s margin 10.16→20.32 (stand the comb
  well clear of the IC) cleared u2's `label_over_annotation` (oracle u2 hard 3→2; corpus hard 9→8; default
  + U3 byte-IDENTICAL). The OTHER residuals RESIST simple repositioning — all the SAME 2-D class as issue
  SR-79: (1) u2 `cluster_bbox_overlap` persists at ANY margin (the comb-cluster vs the IC-cluster grouping,
  not distance); (2) the u2 GND-glyph graze is an EXTERNAL cluster wire passing where the glyph lands —
  every reposition (perpendicular stubs, vertical pin-side stub) just moved the glyph INTO another wire
  (grazes 1→2); (3) u5's +5V comb tie inherently crosses the adjacent +3V0 (C19) net. These need the 2-D
  channel router (route the tie around obstacles; collision-aware comb placement), NOT a tweak — folded
  into issue SR-79. The oracle already handles the tradeoff right: array for u2, fan for u5.

- **2026-06-25 (session 7):** 2-D LEG ROUTER + HONEST ORACLE (issue SR-79). Built `_route_leg_2d(T,P,*,
  outward, boxes, pins, wires)` — axis-aligned pin->port routing that dodges three obstacle classes
  matching the three lethal wire detectors (`wire_through_body`/bboxes, `wire_through_foreign_pin`/
  points, `inter_net_wire_crossing`+`_overlap`/segments): plain-L first (both knee orders), else LIFT
  the blocked dominant-axis run over the union obstacle span on a clear track (sweep tracks outward).
  Plus `_seg_hits_box/_point/_wire` + `_route_obstacles` (collect from placed geom). KEY correctness
  lesson (reproduces session-3's): a foreign-net wire bonds on ANY touch (proper crossing, collinear
  overlap, OR T-junction/shared endpoint), so the wire test rejects ALL contact — the plain
  decap-array tie ran THROUGH C19.1 and shorted +5V↔+3V0 (a real short the wire-score never measured);
  the routed tie lifts over C19 and is netlist-whole. (S2 ✅ tie routed, short gone.)
  THE BIG FIX — HONEST ORACLE: `score_placement` returned a hand-weighted 4-kind wire subset + a 0.4
  glyph-clutter term; that subset is BLIND to `wire_over_power_glyph`, `cluster_bbox_overlap`,
  `dense_anchor_cluster`, `critical_attach_far`, so it ranked the U2/U5 comb BELOW the fan while the
  PRODUCTION lex ranked it ABOVE (picking the comb regressed the gate). Replaced the score with the
  **full production lex `(lethal,hard,soft,cosmetic)`** (same in-memory `diagnose` the gate uses) +
  clutter as a pure tiebreaker — so `best_strategy`'s tuple-compare is improvement-or-no-op against
  the real detector. Immediately dropped the ORACLE corpus hard 8→7 (== default; U2 stops wrongly
  picking the comb). (route_legs knob ✅) place-then-route the deferred non-vconf L/R legs via
  `_route_leg_2d` after the edge's bodies are down → **U3 cosmetic 13→10** (cleaner cross-legs), no new
  defect, netlist-whole, oracle picks it. (S3 ✅ mechanism) comb origin is an oracle knob `array_origin`
  ∈ {outboard, near, far} + the +5V rail-marker stubs off the bus (cleared 2 lethal
  `wire_over_power_glyph` on the U5 comb). HONEST FINDING (overrides the kickoff's literal S2/S3 "flip
  u5/u2 to the comb"): under production-lex the comb does NOT beat the fan on u2/u5 — residual GND-bus-
  termination graze (every horizontal bus terminating at a down GND glyph reads as side-approach;
  stub-down made it WORSE 1→2; it's a glyph-ROTATION case the production `refine_glyph_pierce` also
  declines in dense spots) + `critical_attach_far` (far cap; the `near` origin collides) +
  cluster-bbox/remnant-stacking — all REAL defects. The comb is netlist-whole + 2 lethals cleaner WHEN
  chosen but genuinely not lower-lex, so the oracle keeps the fan (the kickoff's flip was an artifact of
  the misleading wire-score). R0 RESIDUAL (u3 `wire_through_body`=1): the divider top-tap clips its OWN
  top-R body — the port pad is ON that body so it can't be excluded-and-routed-around; the real fix is a
  divider-motif top-exit stub (expose the top port a grid above the stack), NOT the obstacle router.
  Corpus oracle 14/7 (toy `(0,0,18,6)`/U2 `(0,1,1,5)`/U3 `(7,1,5,10)`/U4 `(1,4,2,3)`/U5 `(6,1,7,15)`,
  all netlist-whole). DEFAULT path BYTE-IDENTICAL (U3 standalone diff empty), toy gate PASS. Renders
  `kicad_mcp/renders/schematic/2026-06-25/2d-router-and-honest-oracle/`. NEXT: divider top-exit stub
  (closes R0); remnant-glyph de-stacking (would let the comb win on lex where it's actually cleaner).

## NEXT-SESSION ITEMS

DONE so far (✅): gravity-vs-fan, conflict-inner lanes, divider port-offset, u3 shorts, re-validate,
**item 2 IC-glyph outward orientation (toy 4 HARD → 0)**, **item 3 J7 connector (u3 netlist WHOLE)**,
**item 1 divider-deepest-lane (u3 LEFT 8 → 2, lethal 11 → 7, hard 2 → 1)**,
**session-5 motif coverage (U2/U4/U5 → netlist-WHOLE)**,
**session-6 oracle placement solver (`_oracle.py` score + search; `fanout_place(strategy=)`; reproduces
divider-deepest automatically)**. Remaining:

0. **Land the decap array (motif is BUILT + correct; placement + legibility scoring remain).** `synth_
   decap_array` + the tie-leg ship (u2/u5 netlist-whole with `decap_array` on), but it doesn't auto-select:
   (a) its open-space origin COLLIDES below the IC — add a clear-spot ORIGIN search (a few candidate
   origins, pick lowest wire-score) to kill the `cluster_bbox_overlap` + GND grazes; (b) wire-score can't
   see the de-staircase win (u5's crossings are elsewhere) — add a LEGIBILITY term (penalise the fan's
   diagonal / per-cap rail glyphs) so the comb beats the fan, OR just make the array the DEFAULT for
   named-rail ≥2 groups once (a) lands clean (the user explicitly wants the comb). Validate U3/U4 unchanged
   (no named-rail decap groups → untouched).
1. **Legibility pass on the now-whole corpus (the binding added soft/cosmetic clutter).** U5 went
   `(6,1,3,12)→(6,1,7,15)` and U4 `(1,4,0,2)→(1,4,2,3)` — the remnant labels/stubs are correct but add
   `label`/`graze` clutter; `bind_rail_remnants` places TestPoints in a crude stacked lane. Tidy the
   remnant placement (pack test points, orient labels) and re-measure. Also U4's pre-existing floating
   TP3/TP4/TP5 (non-U4 nets) should be parked/hidden. Low-risk, lex is already gated.
2. **Pull-DOWN grav fix — needs a part-3 vconf redesign, NOT just a re-tune (session-4 finding).** The
   two-part fix (grav + 24-config corpus sweep) is DONE and net-NEGATIVE: `_item_grav` is correct (U4
   `hard 4→1`) but makes U3's pull-downs vconf → `_leg_around` crossings + pierced GND glyphs (`7→14`), and
   NO constant config recovers U3 (best sweep = corpus lethal 20, U3=13). The `_GRAV['pull']=−1` bug is
   LOAD-BEARING. To ship the grav fix you must ALSO redesign how a vconf pull-down is drawn/routed: clear
   its GND glyph (it lands in the leg lane) and route its leg without the extra crossings. Bigger than a
   re-tune; do it only if pull-down-heavy clusters (U4-like) become the priority. (The reverted
   `_route_leg_2d` obstacle machinery + the `_GAP`/conflict-inner module-constant refactor are the
   starting points.)
3. **Right-edge deferred buck/bootstrap (4 crossings + the cluster_bbox_overlap hard).** Port the buck
   output stage + bootstrap into the block system, or clean the old-motif legs — these are the only
   remaining non-fanout lethals on u3.

- **2026-06-26 (session 8):** A2/A2b (the keystone's vconf-crossing levers) — **BOTH REFUTED**, and the
  attempt exposed + fixed a real oracle-safety hole. Full writeup: `A2_vconf_routing_result_2026-06-26.md`.
  * **A2 `route_vconf`** (defer vconf legs to the 2-D router instead of `_leg_around`): clears U3-left
    `QON×+BATT` (lethal 7→3) BUT the routed leg **shorts** — it touches net-QON copper placed by the
    DEFERRED motifs that run after `fanout_place` returns (the router only dodges obstacles present at
    routing time). Net-negative on U5 (6→10): the generic lift-over-span router crosses MORE than
    `_leg_around`'s lane-ordered Z, which is actually well-suited to stacked vconf.
  * **A2b `half_split=gravity`** (assign each block to its gravity half so it's never vconf): badly
    net-negative (U3 7→30, U5 6→20) — a low-pin pull's body goes to the top of the edge, its leg runs
    the whole pin column. Trades one crossing for many. Both knobs KEPT default-off/byte-identical.
  * **SHIPPED — netlist-aware oracle.** A2-on-U3 revealed the oracle scored only the GEOMETRIC lex,
    which is BLIND to net-merge (a leg touching foreign copper shorts two nets with no geometric
    defect) — so it had been free to pick the lethal-3 SHORTED U3 board over the lethal-7 whole one.
    Fix: `score_placement(netlist_spec=)` prepends a dominant `netlist_broken` term (in-process
    `emitted_netlist_inprocess` union-find, no kicad-cli); `build_cluster` backstops the WINNER with
    the authoritative kicad-cli netlist and falls back to default if broken (the in-process gate has a
    known blind spot — it missed a label/coincidence short on the A2b boards that kicad-cli caught).
    Now genuinely improvement-or-no-op against the REAL gate, protecting every knob. Corpus unchanged
    **14/7 all netlist-whole**, default byte-identical, toy gate PASS. `route_vconf,route_legs` stays
    in STRATEGIES as the live regression case the gate must reject as BROKEN.
  * **LESSON** (schematic echo of the PCB Metropolis-Goodhart refutation): never validate a
    routing/placement lever on the geometric scorer alone — gate on the connectivity signal it can't
    see. **NEXT:** deferred-copper-aware routing (makes A2-on-U3's 7→3 reachable without the short) OR
    a lane-aware multi-leg vconf router OR pivot to A3 `cluster_bbox_overlap`.
  * **FOLLOW-ON (same session): deferred-copper-aware routing ALSO REFUTED.** Added
    `route_vconf="last"` (+ `route_deferred_legs`): stash vconf legs, route them after EVERY motif's
    copper is down so the router sees the full obstacle set. STILL shorts (U3 shorts 1->2). Root cause
    is deeper than build order — the U3-left region is copper-saturated and the router's same-net
    exclusion is by net NAME (`w.net`), which is unreliable (template names collide, the same reason
    `emitted_netlist_inprocess` refuses to trust `wire.net`). The crossings can't be routed away at all
    there; they need a PLACEMENT change. The in-process gate now catches it (nlbroken=1); one
    `route_vconf="last"` candidate kept as the live regression case. Corpus still 14/7, toy PASS.
  * **FOLLOW-ON #2 (same session): geometric NET-ID built, proof-of-value NEGATIVE.** Per the user's
    pick, built `_geo_foreign_wires` + `_leg_net_pins` (coincidence union-find over placed copper + every
    spec pin tip, like `emitted_netlist_inprocess`) and wired it into `route_deferred_legs(circuit)` to
    replace the unreliable `wire.net` same-net check. It is CORRECT (U3.7 leg: 35 foreign of 36, vs the
    name check's 36 — it frees the truly same-net wire). But it does NOT close the U3 short: instrumenting
    the router shows every U3 deferred leg's plain-L fallback HITS a foreign PIN (`clean=False HITS pin`)
    — no clean axis-aligned path exists. The constraint is PLACEMENT SATURATION (the leg's net has 2-3
    pins, ~35/36 surrounding copper is foreign and boxes it in), not net identity. Third independent
    confirmation the dense-edge vconf crossings are unroutable by any leg router. Kept as the foundation
    that becomes useful once placement de-densifies. REAL NEXT = placement-side de-densification of the
    over-packed edge-half. Corpus 14/7 all netlist-whole, default byte-identical, toy PASS.
  * **FOLLOW-ON #3 (same session): CORRECTED diagnosis + de-densification STARTED.** The net-id
    proof-of-value's "hits a foreign PIN / saturation" read was a diagnostic BUG (self-endpoint not
    exempted). Accurate: 3/6 U3 deferred legs route CLEAN; the shorting ones run COLLINEARLY over a wire
    on the port's own column (U3.7 QON over +3V0; U3.17 over SW = out-of-scope buck). KiCad bonds
    collinear/T but NOT perpendicular crossings, so `_leg_around` crosses +3V0 perpendicularly
    (lethal-but-WHOLE) while route_vconf's plain-L overlaps it (short). Lethal mass = PERPENDICULAR
    crossings; fix = PLACEMENT. STARTED de-densification lever #1: `lane_order=conflict_outer` (vconf
    legs to OUTERMOST lanes) — small oracle-gated U3 win (7,1,5,10)->(7,1,4,9) soft/cosmetic, netlist-
    whole; U5 net-negative (oracle keeps default). Lane ORDER can't move the lethal (collinear-column +
    out-of-scope buck) — needs block RELOCATION (next build). Default byte-identical, toy PASS.

- **2026-06-27 (session 9): U4 `label_over_annotation` CLEARED (kickoff item #3 cheap win) + U5
  body-pierce diagnosed.** Two of the kickoff's NEXT items, one shipped one scoped:
  * ✅ **U4 output-cap captions (DEFAULT path):** the buck's two 22µF output caps stand vertical in
    `_crowded_vout_cap_band` with a `+3V0` rail marker above the last cap and a GND glyph below each.
    The inner cap (C22) is boxed by C21 (left), R12 (right), the marker (above) and its GND (below), so
    the generic autoplacer stranded its Reference/Value VERTICALLY — onto the marker and the GND glyph
    (3 HARD `label_over_annotation`). Fix: pin every band cap's captions into the clear gap to its LEFT
    (`geom.annotation_hints[cref]`, offset `-_LEFT_CAP_ANN_DX`, justify right) at mid-body height where
    neither vertical glyph reaches. **U4 default `(1,4,2,3) → (1,1,2,4)`** (all 3 HARD gone, +1 cosmetic
    graze), netlist-whole, eyeball-CONFIRMED (captions read cleanly in the inter-cap gap). **Corpus
    default lethal/hard 14/7 → 14/4; oracle 6/10 → 6/7.** U2/U3/U5/toy BYTE-IDENTICAL (only U4 hits the
    crowded-VOUT band), toy gate PASS. Residual U4 HARD = the structural `cluster_bbox_overlap` (the
    W6 seam-stitching concern, unchanged). Renders `experiments/.../renders/diag-U4-default/`.
  * ✅ **U5 3× `wire_through_own_power_body` CLEARED — item #1, the BODY move (RE-ORIENT, not relocate).**
    First confirmed the structural diagnosis: the 3 pierces are SAME-NET `+5V` rail wires running through
    `+5V` glyphs that sit in the CORRIDOR between a relocated leg's lane and its port. The leg's
    horizontal stub ALWAYS reaches the port, so no lane (any `_LANE_FRACS`) dodges a glyph between lane
    and port — the leg lane is the wrong DOF (a body-aware lane-cost probe was a measured no-op,
    discarded). The serializer's stub-relocation only fires on FOREIGN-net crossings, so the same-net
    pierce survived. **Fix: don't move the leg — turn the GLYPH.** The serializer draws the `+5V` arrow at
    `rotation` but places the "+5V" TEXT along `outward`; with `outward=(-1,0)` the text sat LEFT, in-line
    with the horizontal rail wire → pierce. `_reorient_pierced_glyphs` (relocate-path post-pass, after the
    global solver) re-orients each pierced in-place glyph perpendicular to the offending wire — first axis
    whose body box is wire-clear AND collides with no body/other glyph — keeping the SAME anchor pin (the
    connection point is rotation-invariant). U5 relocate `(1,4,8,20) → (1,1,8,19)` (all 3 HARD gone),
    netlist-whole, **eyeball-CONFIRMED** (the +5V markers near IN1/IN2/EN now stub up/down off the rail,
    no wire through a glyph). RELOCATE-PATH ONLY (gated `mode=="relocate"`) so default byte-identical.
  * ✅ **U5 residual LETHAL `inter_net_wire_overlap` CLEARED — lane-snap (model↔artifact consistency).**
    Two right-edge legs (LD_DET_N / CC_POL etc.) were scored as DISTINCT lanes but serialized onto the
    SAME grid line → collinear different-net overlap. ROOT CAUSE: `_relocate_vconf_legs_global` scored
    candidate lanes at UNSNAPPED `lane_x = T.x + f·(P.x−T.x)`, but the serializer grid-snaps (`GRID=1.27`)
    every wire — so the exhaustive solver (right group = 4 legs, 2401 combos = optimal) genuinely found a
    0-short assignment in ITS model that the snap collapsed into a short. Fix: `lane_x = _snap(...)` in
    the candidate loop (+ dedupe collapsed fractions). The solver now sees the real post-snap geometry
    and spreads the legs to distinct grid lanes. U5 relocate `(1,1,8,19) → (0,1,8,19)`, eyeball-confirmed
    (the status legs route to R23/R24/R25 in distinct lanes). Default + U3-relocate byte-identical (U3's
    lethals are perpendicular out-of-scope-buck crossings, not lane collisions, so snap is a no-op there).
    Renders `experiments/.../renders/diag-U5-snap/`. U5 oracle is now `(0,1,8,19)` — lethal-free except W6.

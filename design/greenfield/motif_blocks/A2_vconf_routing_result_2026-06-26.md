# A2/A2b (the vconf-crossing levers) — RESULT: both refuted; netlist-aware oracle SHIPPED

**Date:** 2026-06-26 · **Branch:** greenfield-sch-motifs · **Kickoff:**
`NEXT_ASSIGNMENT_SEARCH_KICKOFF.md` (A2 = route vconf legs with the 2-D router;
A2b = gravity half-split). **Baseline:** corpus lethal **14** / hard **7**, all
netlist-whole (U3 7, U4 1, U5 6).

## TL;DR

The keystone hypothesis — that the both-short LETHAL crossings are vconf pull
legs that the 2-D router (A2) or a gravity half-split (A2b) can cheaply uncross —
is **refuted by measurement**. Both levers make the corpus worse or break the
netlist. What shipped instead is the safety fix the failure exposed: a
**netlist-aware oracle** (+ an authoritative kicad-cli backstop) so the search is
genuinely improvement-or-no-op against the *real* gate, not just the geometric
lex. Corpus stays at the safe **14/7, all netlist-whole**; default path
byte-identical; toy gate PASS.

## What was measured

Both knobs are real, default-off, byte-identical, and oracle-searchable. Per the
two keystone targets (electrical = kicad-cli netlist, the real oracle):

| cluster | default | A2 `route_vconf` | A2b `half_split=gravity` |
|---|---|---|---|
| U3 | (7,1,5,13) whole | **(3,…) lethal↓ but SHORT** | (30,…) whole — catastrophic |
| U5 | (6,1,7,15) whole | (10,…) — router detours cross *more* | (20,…) **SHORT** |

- **A2 on U3** clears the `QON×+BATT` crossing (lethal 7→3) — the crossing *is*
  the vconf leg, as diagnosed. But the routed leg **shorts**: it touches net-`QON`
  copper (R11.1/D5.2/D6.2/R7.2/R9.1) placed by the **deferred motifs that run
  after `fanout_place` returns**, bonding R11's two pads. The 2-D router only
  dodges obstacles present at routing time; it is structurally blind to
  later-placed deferred copper.
- **A2 deferred-copper-aware (`route_vconf="last"`)** — the obvious fix: stash the
  vconf legs and route them in a final pass (`route_deferred_legs`) *after* every
  motif's copper is down, so the router sees the full obstacle set. **Still shorts**
  (U3 shorts 1→2, lethal 4). Root cause is deeper than build order: the U3-left
  region is **copper-saturated**, and the router's same-net exclusion is by net
  *name* (`w.net != net`) — which is **unreliable**, because the emitter's template
  nets reuse internal name strings (the same reason `emitted_netlist_inprocess`
  refuses to trust `wire.net`). So a leg for net X routes "cleanly" through a wire
  *labelled* X that is actually a different spec net, and bonds them. No build-order
  change fixes this; the crossing can't be routed away in that region at all.
- **A2 on U5** is net-*negative*: the 2-D router's lift-over-span detours for the
  three stacked R23/R24/R25 vconf legs cross **more** than `_leg_around`'s
  lane-ordered Z (lethal 6→10). `_leg_around` is actually well-suited to stacked
  vconf (each leg gets its own depth lane); the generic router isn't lane-aware.
- **A2b (gravity half-split)** is badly net-negative everywhere (U3 7→30, U5
  6→20): forcing a pull to its gravity half regardless of pin position sends a
  low-pin pull's body to the top of the edge, so its leg runs the full height of
  the pin column and crosses everything. Eliminating the vconf condition trades
  one crossing for many.

**Conclusion:** the lethal mass really is these vconf legs, but the entire routing
family is dead — neither per-edge routing (A2), deferred-copper-aware routing
(`route_vconf="last"`), nor re-halving (A2b) wins. The dense regions are
copper-saturated and routing-by-net-name is unreliable, so the crossings **cannot
be routed away** there; they need a **placement/assignment change** (fewer blocks
on the dense edge — but the spec fixes block→pin) or to be **accepted**. The
kickoff's A2-as-primary framing is wrong.

## What shipped — netlist-aware oracle (the safety fix the failure exposed)

A2-on-U3 revealed a latent hole: the oracle scored only the **geometric** lex
(`diagnose`'s crossing/through-body counts), which is **blind to net-merge** — a
leg touching foreign copper shorts two nets with *no* geometric defect. So the
oracle happily picked the lethal-3 **shorted** U3 board over the lethal-7 whole
one. The search was *not* "improvement-or-no-op against the real gate" as claimed.

Fix (both in `_oracle.py` + wired through `_eval_corpus.py`):

1. **`score_placement(..., netlist_spec=spec)`** prepends a **dominant
   `netlist_broken` term** to the score triple `(netlist_broken, lex, clutter)`,
   computed in-process via `emitted_netlist_inprocess` (pure union-find, no
   kicad-cli — fast enough for per-candidate scoring). A net-broken candidate can
   now never beat a whole one regardless of geometry. `netlist_spec=None` ⇒
   legacy behaviour (term pinned 0), so standalone scoring is unchanged.
2. **Authoritative backstop in `build_cluster`.** The in-process gate has a known
   blind spot (it missed a label/coincidence short on the A2b boards that
   kicad-cli caught — `oracle_nlbroken=0` vs `electrical shorts=4`). So the
   oracle's *winner* is verified with the kicad-cli netlist (one call) and, if
   broken, **falls back to the default strategy** (always whole). An oracle build
   can therefore never *ship* a shorted board even where the fast gate is fooled.

This protects **every** knob (route_legs/decap_array could short too), not just
the refuted `route_vconf`. The `route_vconf,route_legs` candidate stays in
`STRATEGIES` as a live **regression case**: it is the board the gate must — and
does — reject as `BROKEN`.

## Lesson (a schematic echo of the PCB Goodhart lesson)

Same shape as the placer's Metropolis-annealing refutation on the PCB side:
**never validate a placement/routing lever on the geometric scorer alone — check
the connectivity signal the scorer doesn't encode.** Here the geometric lex
couldn't see a net-merge; there the placement_mean couldn't see a DRC short. The
fast in-process proxy is a pre-filter; the authoritative gate (kicad-cli netlist
/ DRC) must backstop the winner.

## State

- Corpus: **14/7, all netlist-whole** (unchanged — both levers correctly
  no-op via the now-honest oracle). Default path byte-identical; toy gate PASS.
- New knobs `route_vconf`, `half_split` in `motif_blocks.py` (default-off,
  measured net-negative, documented in-line).
- Files: `_oracle.py` (netlist term + `_netlist_broken`), `_eval_corpus.py`
  (`netlist_spec` + backstop + STRATEGIES note), `motif_blocks.py` (the two
  knobs).

## Geometric net-id (the foundational lever) — BUILT, proof-of-value NEGATIVE

The result doc's foundational option was a **reliable geometric net-id** to replace the
router's unreliable `wire.net` name check (`_geo_foreign_wires` + `_leg_net_pins`,
coincidence union-find over placed copper + every spec pin tip, like
`emitted_netlist_inprocess`). Built and wired into the deferred-leg path
(`route_deferred_legs(circuit)`). It is **correct** — it reliably frees the genuinely
same-net wires the name check would mis-handle (e.g. U3.7 leg: 35 foreign of 36 wires,
vs the name check's 36).

**It does NOT close the U3 short — but ⚠ CORRECTING the earlier read of WHY** (a buggy
diagnostic first said "hits a foreign PIN / placement saturation"; that was the
`_route_leg_2d` self-endpoint artifact — the re-check didn't apply the router's own
`_close(pt,T)/_close(pt,P)` exemption). The accurate diagnosis, with the exemptions
applied:

- **3 of the 6 U3 deferred legs route CLEAN** (U3.2, both U3.10 hit nothing). It is NOT
  global saturation.
- The shorting legs cross foreign **WIRES**, not pins. **U3.7 (QON)** runs collinearly
  over a **+3V0** wire that sits in the *same vertical column as its port* (x=120.7):
  the port is fixed at that x, the +3V0 wire spans the pin→port run, so no lift avoids
  it — a **collinear overlap = short**. **U3.17** crosses **SW** = the deferred buck
  (Pad17↔SW), explicitly **out of fanout scope**.
- Why `_leg_around` (default) is whole but `route_vconf` shorts: KiCad only bonds
  **collinear overlaps and T-junctions**, NOT perpendicular crossings. The default Z
  crosses +3V0 *perpendicularly* → a lethal *visual* `inter_net_wire_crossing` but
  netlist-WHOLE; the 2-D router's plain-L runs *collinear* down the port column → a
  short. `route_vconf` traded a clean perpendicular crossing for a collinear short —
  *that* is why it's worse, not saturation.

So the lethal mass is **perpendicular wire crossings (all netlist-whole)**, and the fix
is to stop the legs needing to cross — a **placement** change. The net-id is correct
foundation (it reliably classifies the foreign wires) and is kept for when the routing
is worth retrying post-de-densification; it just wasn't the binding constraint.

## De-densification — first lever STARTED (`lane_order="conflict_outer"`)

First measured de-densification move (no global spacing change — `_GAP`/`_STEP` tuning is
refuted): push the **vconf legs to the OUTERMOST lanes**, deep outboard and off the fan's
shallow plain-L legs (`_lane_sort_key` `conflict_outer`). Oracle-searched, netlist-gated.

| cluster | before | conflict_outer | verdict |
|---|---|---|---|
| U3 | (7,1,5,10) | **(7,1,4,9)** | small WIN — soft 5→4, cosmetic 10→9, netlist-whole; oracle picks it |
| U5 | (6,1,7,11) | (8,1,8,12) | net-negative; oracle keeps default |

So lane reordering buys a **small soft/cosmetic** improvement on U3 but **does not move the
lethal mass** — exactly as the corrected diagnosis predicts: U3's in-scope lethal is the
*collinear-column* QON crossing (the port is pinned to +3V0's column — no lane order helps)
plus the *out-of-scope* deferred buck. Moving those needs **block RELOCATION** (a different
position so the port leaves the shared column), not lane *order*. That's the next build.
Corpus 14/7 unchanged on lethal; default byte-identical; toy PASS.

## Block-relocation placer — BUILT (`route_vconf="relocate"`): corpus lethal 14→6, eyeball-CONFIRMED

The relocation placer per the corrected scope, in its **global (non-greedy)** form. It keeps
the gravity-locked `_leg_around` Z but, in the post-pass (full geometry visible), **jointly
assigns every vconf leg's vertical lane** (`_relocate_vconf_legs_global`, lane fractions
0.2–0.8) to minimise the *total* `(shorts, crossings, pierces)` over the whole set —
**leg-vs-leg interaction included**. `_seg_touch` separates a collinear/T overlap (= short,
bonds nets) from a perpendicular crossing (= lethal-but-whole); foreign identity is the
geometric net-id. Legs group by IC edge (distant edges don't interact) and each group is solved
**exhaustively** when small (≤20k combos), else by ICM/coordinate descent.

| | default | greedy per-leg | **global (shipped)** |
|---|---|---|---|
| U3 | (7,1,5,13) | (4,2,5,14) | **(4,1,5,13)** — lethal 7→4, hard UNCHANGED |
| U5 | (6,1,7,15) | (3,6,9,16) | **(1,4,8,20)** — lethal 6→1 |
| corpus | 14 / 7 | 8 / 13 | **6 / 10** |

**Corpus lethal 14 → 6, netlist-whole** (kicad-cli confirmed), default byte-identical, toy PASS.

**Why global beats greedy** (the two greedy failures, both fixed): (1) greedy scored each leg
only against the legs emitted *before* it, missing the **mutual vconf-leg crossings** — global
counts every pair, so U5's three stacked control-net legs (R23/R24/R25) now de-conflict jointly
(lethal 3→1). (2) The **power-glyph-pierce** term is now a pure *global* tie-break (third in the
lex), so it lowers `wire_through_own_power_body` **without** ever perturbing a neighbour into +1
lethal — the greedy coupling that cost a lethal is gone (U3 hard 2→1, U5 hard 6→4).

**EYEBALL CONFIRMS it** (rendered U5 default vs global, `renders/schematic/2026-06-26/relocation/`):
U5's right-side control nets route cleanly down the right edge with no crossing (the 5 default
crossings → 1), and the left decap stack stays clean. U3 is an unambiguous win (lethal 7→4, hard
and cosmetic both unchanged). The residual hard (U5 +3 `wire_through_own_power_body`, cosmetic
+5) is a small, real cost of routing the dense control cluster — minor next to the lethal drop,
and visibly cleaner. **This is a genuine legibility win, not a lex artifact.** Oracle-gated,
default-off; the oracle picks it where it's lex-best (everywhere it applies).

**Further upside (next):** the remaining U5 hard/cosmetic could close by moving the BODY (not just
the leg lane) so the glyph leaves the corridor, or widening the lane-fraction grid; the global
solver is the right substrate for both.

## Next (redirect — placement, not routing)

The whole A2 routing family is a dead end *as a router lever*. The real target is the
**perpendicular crossings**, addressed by placement. Scope (corrected):

1. **Placement-side de-densification / relocation (the real fix).** The U3-left QON
   cluster's legs cross because blocks share lanes/columns; relocating a colliding block
   (or its lane) so legs don't intersect removes the *visual* crossing directly. NOTE
   global `_GAP`/`_STEP` spread is already REFUTED (session-4, 24-config sweep
   net-negative) — the lever is **targeted block/lane RELOCATION**, not uniform spacing.
   Biggest in-scope target is the **U5-right control-net cluster** (R23/R24/R25); the
   U3-right crossings (~4 of 7) are the **out-of-scope deferred buck**, so U3's
   fanout-addressable lethal is only ~2-3. *Medium; structural placement change.*
2. **Accept the vconf residual; shift defect class (A3).** The 4
   `cluster_bbox_overlap` HARD defects are structural to the fan topology (the
   fanned-block cluster overlaps the IC cluster bbox — a W6 seam-stitching concern);
   the 3 U4 `label_over_annotation` HARDs (bulk cap C22's glyphs on its own
   annotation) are local and `_io_label_far_end`-addressable. *Cheaper, bounded, no
   lethal movement.*
3. ~~Reliable geometric net-id~~ — **DONE this session, proof-of-value NEGATIVE**
   (above): correct but not the constraint. Kept as foundation for (1).

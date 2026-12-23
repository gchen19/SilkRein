# Router gap review: what the four routers cannot do, which dials matter, and what to build (2026-12-22)

**Question.** Look at placement and at the routers we ship (Freerouting, KRT,
Trouting, and the topological pair GridLess and Topola). Where does each fall short?
Is there room for another router? Which parameters are worth exposing, and how should
package type, density, layer count and via technology change them? Would GPU help? How
do PDN and EM results get into the router, and what should the MCP tools look like?

Tracking issue: [#140](https://github.com/gchen19/silkroute-public/issues/140).
"Toprouter" is read as the topological routers. gEDA's old `toporouter` is dead and was
never deployed here.

Evidence labels: **[bench]** a committed record in this repo; **[new]** measured for this
review (rows and scripts in `router_gap_review_2026-12-22/`); **[code]** read in source at the pinned
commit; **[inferred]** reasoning, not measured.

Words used here:

- **D3 / PCBench boards**: public hobby designs, stripped and re-routed as a test set. D3 is almost all 2-layer.
- **Clean**: nothing open and no DRC error that the stripped board did not already have.
- **Derived rules** (#446): two rules our wrapper adds for the router: keep out of other pads' solder-mask openings, and respect the minimum via ring.
- **DSN**: the file Freerouting reads. **Pour**: a filled copper zone, usually ground.
- **Jitter runs** and **noise band**: the same board routed again with a change too small to matter, and the spread of those results.
- **Neck floor**: the narrowest a track may get when it squeezes past a pad.

## 1. Short answer

1. **There is a gap, but it is not a missing copper router.** On ordinary boards the engines already cover each other. None of them
   plans before laying copper, searches blind, buried or microvias, uses electrical limits, or gives one cause per open net across
   engines. Build that layer around the engines (section 8), not a fifth engine.
2. **Change the default first.** `autoroute` starts with Freerouting and lets KRT finish. On eight 4-layer boards that left 201 connections
   open; Trouting, already integrated, left 6 for about the same processor time. It is weaker on fine-pitch ball grids.
3. **Each engine does steer one way.** Freerouting saves vias and pays in length. KRT and Trouting spend vias to finish. GridLess goes for
   short copper and breaks rules on dense boards.
4. **Choosing the engine matters far more than tuning it.** Of 405 dial trials, 51 were cleaner than run-to-run noise and 76 dirtier. The two
   best-looking quality dials failed on boards they had not seen. Via price is the one cost dial with a dependable effect, and it trades
   vias for length.
5. **Expose seven things**, in this order: engine order, rules per pad and net, plane and pour handling, escape and via-in-pad, via price,
   time budget, net order and corridors.
6. **Package and via technology should pick the setup.** SOIC and through-hole need no tuning. QFN needs an escape ring. A 0.8 mm BGA is decided by
   the via and the escape order. At 0.4 mm only laser microvias in the pads fit, and our routers cannot use them alone.
7. **A GPU router is not the next step.** On four boards Trouting routes in under 30 s, a free search would make it 1.1 to 3.2 times
   faster. Slow boards may gain more, but most failures are about rules, escape order and pours. Field simulation is the better use of a GPU.
8. **PDN and EM results should set rules before routing and trigger small repairs after it.** Full EM stays at sign-off. Some checks pass
   when they should not, so fix those first.
9. **The MCP should offer a dial catalogue, a recommendation, and a cause for each failure**, not a page of raw knobs. Today the agent cannot reach a
   single router cost through `autoroute`, and the other engine names are cut off from its view.

## 2. Where each router steers, and where it stops

| router | method | steers toward | where it stops |
|---|---|---|---|
| **Freerouting 2.5.0** | shape-based maze search over free-space rooms, one connection at a time, rip-up | few vias, long tracks | No congestion plan. Treats a pour as solid copper, so pads the fill does not reach are never routed. No per-pad clearance in the DSN ([#489](https://github.com/gchen19/silkroute-public/issues/489)). Weak on dense multilayer boards |
| **KRT 0.22.1** | weighted A\* on a 0.05 mm grid, 8 directions, nets in order, rip-up, then rescue | completion; many vias | The result depends on net order. Copper-to-plated-hole clearance is not modelled, so holes get grazed. Most of its time is not search (section 6) |
| **Trouting 0.5.1** | PathFinder negotiation: all nets routed, only the ones that fight are re-routed, prices rise | zero DRC errors and completion | Via and congestion costs are set in the source; only plane cost and the number of setups are options. It writes nothing if it is killed. No coupled pairs or length matching. Minutes on 40+ part boards |
| **GridLess** | topological: triangulated free space, then rubber-band tracks with arcs | shortest copper, few vias, coupled pairs | Rule errors on dense boards: clearance, mask openings, hole clearance |
| **Topola** | topological rubber-band over a navigation mesh, one connection at a time | short any-angle copper | Not usable yet: 103 open / 1059 errors over 10 boards, and two runs of one commit differ [bench]. Not re-run here; its host is blocked on this machine |

### New runs, including the 4-layer boards the bench lacks

One route per cell, with the derived rules on, graded by KiCad's DRC after a refill. Cells are open connections / new DRC errors; bold is clean.
The budget was 240 s and four routes ran at once, except the default Freerouting and shipped Trouting columns, which had our 600 s default. Trouting's
TLPHnode result was run without naming the plane layers, to get past defect 1.

| board, connections | Freerouting alone | Freerouting + KRT finish (today's default) | KRT | Trouting, 1 setup | Trouting, 4 setups (as shipped) | GridLess |
|---|---|---|---|---|---|---|
| TLPHnode, 4 layers, 89 | 11 / 42 | 0 / 38 | 0 / 1 | no board | **0 / 0** | 0 / 88 |
| FMCW radar, 4 layers, 74 | 17 / 9 | 2 / 7 | 0 / 10 | 0 / 3 | 0 / 3 | 0 / 6 |
| arf154, 4 layers, QFN-48, 90 | 10 / 8 | 8 / 6 | 4 / 36 | 0 / 3 | 0 / 3 | 0 / 35 |
| icehat, 4 layers, 119 | 31 / 17 | 12 / 17 | 8 / 0 | 2 / 1 | **0 / 0** | 47 / 24 |
| TinyTracker, 4 layers, 159 | 22 / 121 | 0 / 117 | 1 / 11 | **0 / 0** | **0 / 0** | 0 / 141 |
| 1Bitsy, 4 layers, 160 | 22 / 50 | 14 / 23 | 17 / 388 | 1 / 2 | 0 / 2 | 2 / 738 |
| pocketbone, 4 layers, 1.27 mm BGA, 196 | 59 / 1 | 56 / 5 | 6 / 278 | 0 / 2 | 0 / 2 | 0 / 158 |
| f4fc, 4 layers, 208 | 109 / 9 | 109 / 9 | no board | 18 / 1 | 6 / 5 | no board |
| rp2040_min, 2 layers, QFN-56, 144 | 18 / 0 | 3 / 0 | 1 / 8 | **0 / 0** | **0 / 0** | 6 / 14 |
| daq_node, 4 layers, 89 parts, 245 | 2 / 0 | not run | no board | no board | not run | 9 / 23 |
| LFBGA-100, 0.8 mm, 4 layers, 103 | 18 / 0 | not run | 2 / 0 | no board | not run | 6 / 107 |
| UFBGA-81, 0.5 mm, 6 layers, 94 | 28 / 0 | not run | 11 / 7 | no board | not run | 10 / 299 |

On the last three boards Trouting returned nothing in 240 s. With 900 s and one setup it left 12 / 0 on the LFBGA-100, still nothing on the UFBGA-81, and
closed daq_node **0 / 0** in 182 s. No other engine got that longer budget.

What this shows:

- **Trouting is the only engine that holds up on 4 layers.** Over the eight 4-layer hobby boards the shipped setup left 6 open and 15 errors.
  Today's default left 201 open and 222 errors. Both used about the same processor time (2,791 s and 2,533 s); Trouting spreads it over four cores. KRT left 36 open and 724 errors on the seven boards it returned.
- **The KRT finish helps, but does not rescue the default.** It cut open connections from 281 to 201 and never made a board clean.
- **Freerouting trusts pours too much.** On three boards most of its open connections are pads it believes the pour already joined: it reports 1, 2
  and 1 open where KiCad counts 17, 10 and 22.
- **On sixteen 2-layer D3 boards**, clean boards are Trouting 14 (one setup), KRT 13, Freerouting 8 (with or without the finish), GridLess 7. Most Freerouting misses
  are mask-opening errors, which open PR [#533](https://github.com/gchen19/silkroute-public/pull/533) is meant to remove.
- **Fine-pitch ball grids reverse the order.** On the 0.8 mm LFBGA-100, KRT left 2 open and Trouting 12. On the coarse 1.27 mm BGA, Trouting was
  the best by far. No engine is good at the 0.5 mm part.
- **Style is stable.** On the 2-layer set Freerouting lays the fewest vias (304, against 572 for KRT and 524 for Trouting). GridLess and Trouting lay about 6 to 7 % less
  track than Freerouting and KRT.

### Gaps that no router we have fills

1. **No via span in the search.** In normal use every engine lays F.Cu-B.Cu through vias. Two partial paths exist. An
   escape stage stamps F.Cu-In1 microvias on two recipes and lets Freerouting route around them. Freerouting 2.5.0 also places blind vias if
   the DSN offers them; we strip them because they broke one board's hole rule [bench: 2026-10-30-2117]. Freerouting still needs a free
   drill site through the whole stack, so it will miss sites. KRT, Trouting and GridLess do not search spans.
2. **No joint escape plan.** On the LFBGA-100, ordinary rules leave room for every
   ball. The routers fail on the *order* in which adjacent balls escape [bench:
   2026-11-27-2995]. `fanout_repair.py` solves this inside a ball field only, for through vias.
3. **No plan before copper that binds.** Nothing decides layer and corridor per net first.
   KRT has an experimental global plan, off by default; section 4 reports what it did here.
4. **No electrical term.** No engine takes current, via count per pad, return-path
   continuity or a coupling budget. Trouting may thin a power net to the Default width.
5. **Only part of a verdict of "cannot".** `diagnose_routability` already says whether a net is boxed in or crowded out, and names
   the blocking copper. But it runs its own KRT route, so it does not explain the board another engine returned, and it
   does not cover rule gaps, pour gaps or time. Trouting can print where nets are crowded and test part moves that would
   help; we call it with `--no-suggest`.
6. **Rules are lost in translation, differently per engine.** 61 to 98 % of new errors on the
   50-board set were rules the router was never given [bench: 2026-12-20-434]. Handing over
   two of them took Trouting from 39 to 45 clean boards of 50 and KRT from 33 to 38 [bench: 2026-12-20-446]. 

## 3. Placement: the part that decides how hard the routing is

`place_board` seeds clusters, legalizes, and stops. The default build optimises nothing
for routability, and layer count, via technology and package class never enter it [code].

- **It sees boxes, not packages.** Every part gets the same one-track channel. The LFBGA-100
  fixture gets identical positions at 2, 4, 6 and 8 layers [new, placer only]. The QFN escape ring
  exists (`pin_order.py`) but cannot trigger at defaults: the mode needs an outline, and
  the derived ring needs no outline [code].
- **Three legality holes** [new, placer only]: mounting holes are ignored (parts were placed over a
  3.2 mm hole with a perfect score); a polygon outline is reduced to its bounding box; and
  parts on B.Cu still block F.Cu space. Fixed since in [#633](https://github.com/gchen19/SilkRoute-public/issues/633) and [#634](https://github.com/gchen19/SilkRoute-public/issues/634).
- **It breaks ties on total estimated wire length, which picks the harder board more often than chance** (rank correlation
  -0.20; 1 is perfect, 0 is random). The mean gap between pads predicts better (+0.33) [bench: 2026-09-27-1723].
- **Decap distance and escape room compete, and nothing prices one against the other.** Moving decaps closer
  ([#162](https://github.com/gchen19/silkroute-public/issues/162)) failed the routed guard twice. The first try made two of four boards worse. The second helped two
  and hurt two, one of them a board too noisy to judge.
- **Router or placement first?** Both are large and board-specific. At a fixed placement,
  solar_charger goes from 121 open on Freerouting to 0 on Trouting [bench: 2026-12-07-3323]. At a
  fixed router, picking among 16 near-identical placements took four boards from 26 to 11
  open [bench: 2026-09-23-1722, Freerouting 2.2.4]. No controlled placement-by-router study exists.

So placement needs an escape-room input per part, driven by package, pitch, layers and
via type. It does not need more weights: spacing knobs act like noise on recipe boards [bench].

## 4. Which dials matter

### Method

- **Six boards**: three 2-layer D3 boards and three 4-layer PCBench boards (38 to 90 connections). One dial moved at
  a time, everything else at our settings. 556 routes on these six boards, about 800 in the whole review.
- **A no-op control.** Each engine also routed each board with the net-class clearance raised by 1, 2 and 3 µm. That
  is far below anything a fab can hold, so whatever moves is router chaos. A dial counts only when it lands
  outside the band those runs and the default span.
- Score = open connections + new DRC errors, under the board's original rules.

### Result

**Choosing the engine matters far more than tuning it.** On the same six boards the default scores run 0 to 11, 0 to 9, 0 to 3,
3 to 26, 1 to 88 and 3 to 40 across engines.

| engine | trials (settings x boards) | cleaner than the noise band | dirtier | inside it | default score per board, and the noise band |
|---|---|---|---|---|---|
| KRT | 135 | 23 | 30 | 82 | 0 (0-0), 0 (0-0), 0 (0-0), 10 (9-10), 1 (1-1), 40 (36-40) |
| Freerouting | 84 | 19 | 19 | 46 | 11 (9-11), 9 (9-14), 3 (0-5), 26 (26-26), 53 (53-56), 18 (18-24) |
| Trouting (5 boards) | 90 | 2 | 16 | 72 | 0 (0-0), 0 (0-0), 1 (1-1), 3 (3-4), 3 (1-3) |
| GridLess | 96 | 7 | 11 | 78 | 0 (0-0), 9 (5-13), 0 (0-3), 6 (6-9), 88 (64-104), 35 (21-60) |

- **71 settings, 405 trials: 51 landed cleaner than the band and 76 dirtier.** In 151 trials the engine already reached zero, so there was
  nothing to win; of the other 254, 51 were cleaner and 53 dirtier.
- **The band is only four runs wide**, so a run with nothing changed can also land outside it, up to 1 time in 5 on each side. Freerouting's
  19 and 19 of 84 is about what chance gives.
- **Layer count matters.** On the 2-layer boards, 9 of 213 trials were cleaner and 33 dirtier: leave the dials alone. On the 4-layer boards it
  was 42 against 43 of 192: a dial can help one board, but it is a coin toss, so try several and keep the best by DRC.
- **Trouting's defaults are hard to beat.** 2 of 90 trials helped.
- **A change of 1 to 3 µm moves Freerouting by up to 6 and GridLess by up to 40 on these boards**; KRT by 4, Trouting by 2. On a denser board
  (rp2040_min) the same change moves Freerouting between 2 and 24 and KRT between 0 and 9. Any tuning claim needs this control.

**The two best-looking quality dials failed a second test.** Freerouting's rip-up cost of 10 beat the noise band on three of the six boards
and KRT's heuristic weight 3.5 on two. On boards they had not seen, against the default and the jitter runs:

| dial | unseen boards | cleaner | dirtier | same |
|---|---|---|---|---|
| Freerouting rip-up cost 10 | 11 | 1 | 4 | 6 |
| KRT heuristic weight 3.5 | 9 | 1 | 4 | 4 |
| GridLess five times the iterations | 9 | 0 | 0 | 9, identical boards |
| Trouting via cost 40 | 11 | 0 | 0 | 11, with 23 % fewer vias and 2 % more length |

Only the via price repeated: -23 % vias on the first five boards and -23 % on the eleven new ones, against a single setup at cost 8.

**What the dials do control is the trade between vias and length.** Totals over the boards, against the mean of the default and its three jitter runs:

| dial | vias | length | cleanliness |
|---|---|---|---|
| KRT via cost 20 / 50 / 300 (default 75) | +57 % / +8 % / -18 % | -2 % / -6 % / +9 % | 20 wrecked one board (40 to 139); 300 neutral |
| Trouting via cost 4 / 15 / 40 (default 8) | +13 % / -8 % / -24 % | 0 / +1 % / +3 % | 40 took one board from 3 to clean |
| Freerouting via cost 10 / 250 (default 50) | +37 % / -27 % | -3 % / +1 % | mixed |
| GridLess `center_gap` 1.0 | -4 % | -30 % | noise |

**Geometry is not a cost dial, and it matters more often.** It left the noise band in 42 of 92 trials, against 85 of 313 for the
others. Raising clearance 20 % took one clean KRT board to 36. The smallest legal via took the 4-layer QFN board from 40 to 21 on
KRT, but took one Freerouting board from 53 to 102.
There is no safe global value. Geometry has to be set per net and per pad, from the rules.

**Dead or harmful at our settings**, so do not expose them:

- No change at all, six of six boards: Freerouting pass count above 25 and clearance tolerance; GridLess `seed`; KRT
  `max_ripup` 3 against our 8. Five of six: KRT blocker choice, Freerouting bend cost.
- KRT's coarser 0.1 mm grid: dirtier on three of six and no faster. Our 0.05 mm is right.
- KRT with a cut iteration limit: twice the time, dirtier on three of six. Switching off its via proximity or
  direction costs badly hurt one board each.

**KRT's own global plan is not a clear win.** It can plan every net first, price the corridors, steer layers and lay escapes
(`KICAD_GLOBAL_PLAN`, off by default). On the six sweep boards it was one point
cleaner on two, unchanged on two, dirtier in some variants on one, and dirtier in every variant on the 4-layer QFN board. On three harder boards, four runs each with and without it: slightly better on rp2040_min (scores 9, 2, 2, 0 without, 0, 1, 1, 1 with),
worse on icehat (8 every time, against 9 or 10) and on the LFBGA-100 (2 every time, against 2 or 3).

### Dials to expose, in order

| rank | dial | why | today |
|---|---|---|---|
| 1 | **Engine and hand-over order** | Largest effect measured | `engine`, `best_arms`; names hidden from the agent |
| 2 | **Rules per pad and net**: clearance, width, via, neck floor | +5 and +6 clean boards of 50 from two rules | derived rules on; net classes through intent |
| 3 | **Plane layers and pours**: which layers are planes, may signals use them, trust the pour or not | Named planes cut Trouting's plane tracks from 413 to 7 [bench]. `confirm_pour` closed 17 of 17 pour opens on one board, 3 of 7 on another and none on two more, so it is not yet dependable [new] | `allow_plane_layer_routing`, `confirm_pour` |
| 4 | **Escape**: fanout method, via-in-pad consent, order | The main lever on BGA; its sign depends on the engine | `fanout`; consent does not reach the routers |
| 5 | **Via price** | The one cost dial with a clean, repeatable effect: fewer vias against longer tracks. A taste dial, not a repair | KRT through intent (wrong base value). Trouting races four fixed prices (8, 11, 6, 10) and keeps the best, so expose the centre of that range. Freerouting and GridLess not at all |
| 6 | **Time budget and number of tries** | Decides board or no board on dense parts | `timeout_s` |
| 7 | **Net order, corridors, keep-outs** | Measured to move copper on KRT; not shown to make boards cleaner | intent, KRT only |

Everything else belongs in a tuning runner, not in front of an agent.

## 5. Package, density, layers and via technology

### What fits between the balls

Arithmetic [new], for one track between two lands / between two vias, and how a ball can get a
via. Land sizes assumed: 0.60, 0.45, 0.40, 0.30, 0.25, 0.20 mm.

| pitch (mm) | 0.20/0.15, via 0.60/0.30 (our JLC default) | 0.127/0.127, via 0.56/0.30 (profile floor) | 0.10/0.10, via 0.45/0.20 | 0.09/0.09, via 0.30/0.15 (HDI profile) | 0.09/0.09, laser microvia 0.20/0.10 |
|---|---|---|---|---|---|
| 1.27 | 1 / 1, dogbone | 2 / 2, dogbone | 2 / 3, dogbone | 3 / 4, dogbone | 3 / 4, dogbone |
| 1.0 | 1 / 0, dogbone | 1 / 1, dogbone | 2 / 2, dogbone | 2 / 3, dogbone | 2 / 3, dogbone |
| 0.8 | 0 / 0, via-in-pad only | 1 / 0, via-in-pad only | 1 / 1, dogbone | 1 / 1, dogbone | 1 / 2, dogbone |
| 0.65 | none | none | 1 / 0, none | 1 / 1, dogbone | 1 / 1, dogbone |
| 0.5 | none | none | none | 0 / 0, via-in-pad only | 0 / 0, via-in-pad only |
| 0.4 | none | none | none | none | 0 / 0, via-in-pad only |

Hole-to-hole 0.50 mm in the first three columns and 0.25 mm in the last two; hole to copper 0.20 mm (`escape_table.py`).
"None" is about inner balls: the outer row always escapes on the top layer.

- **Do not turn this into a layer count.** `report_bga_escape` counts the balls that carry a net. Our 100-ball and 216-ball test boards both
  reached zero at the default rules, but no router did it alone. Both needed escapes planned by hand with vias in the pads, and
  the 216-ball board also needed the two inner signal layers [bench: 2026-11-27-2995, -3014].
- **A smaller via alone is not enough at 0.8 mm.** At 0.15 mm clearance a 0.45/0.20 via still misses a dogbone by 0.009 mm. At the 0.127 mm
  floor it fits by 0.014 mm, on a 0.40 mm land only; our LFBGA-100 has 0.50 mm lands. `jlcpcb_4layer` cites that via as standard
  price but refuses a spec that asks for the 0.20 mm hole. Worth one test on a part with 0.40 mm lands.

### How the router setup should change

| case | setup | status |
|---|---|---|
| Through-hole or SOIC, smallest pitch 1.27 mm or more, 2 layers | Any engine connects it: 38 or 39 of 39 bench boards. Clean on Trouting 32, KRT 29, Freerouting 28, before the derived rules. Run Trouting with the derived rules; no dial needs tuning | measured |
| Any 2-layer board, dense (above 2 connections per cm²) | Trouting first. On the denser half of the bench it stays clean on 18 of 24 boards, KRT and Freerouting on 13. On the sparser half all three get 20 or 21 of 26. No sign that density changes the best value of any dial | measured |
| QFN/QFP at 0.4 to 0.65 mm, 2 layers | Trouting, then KRT for what is open. Reserve an escape ring in placement. Use the board's smallest legal via for the fine-pitch nets | engine choice measured, ring and via inferred |
| 4 layers with planes | Trouting first, planes named and priced, then KRT on what is open. Not Freerouting alone: it over-trusts pours | measured here, few boards |
| BGA at 1.0 mm or more | Trouting | measured on 1 board |
| BGA at 0.8 mm | Choose the via first, then planned fanout, then Freerouting around it; KRT for the last nets | measured on 2 boards |
| BGA at 0.65 mm | A 0.30/0.15 via makes a dogbone fit. No microvia needed | arithmetic |
| BGA at 0.5 mm | Via-in-pad on an HDI profile. Most opens today are escape order; only one ball of our test part truly needs a microvia | measured on 1 board |
| BGA at 0.4 mm | Fits only with laser microvias in the pads. No router of ours can do that alone, so say so and stop | arithmetic |
| 8+ layers | Untested. No bench board has more than 4 routed layers except one 6-layer BGA | gap |
| High-current nets | Width from current for the *inner* layer, via count from current, neck-down floor | designed, section 7 |

HDI has its own rule defects to fix first [code]: `hdi_via_escape` relaxes the annular-ring and via
floors for every via, not only microvias; `validate_against_fab` judges a legal
0.15 mm microvia by the mechanical drill floor; one 0.50 mm hole-to-hole number covers via holes
and pad holes.

## 6. GPU

**A GPU router is not the next step. Two already exist upstream and nobody has measured them here.**

Where the time goes, one route per board on a quiet 4-core machine [new]. The last two columns are the best
possible speed-up: what is left if the search cost nothing at all.

| router, board | wall | A\* search | if search were free | if only Trouting's large windows were free |
|---|---|---|---|---|
| Trouting, 38 connections | 3.7 s | 8 % | 1.1x | 1.0x |
| Trouting, 79 connections | 8.3 s | 39 % | 1.7x | 1.3x |
| Trouting, 4-layer QFN-48 | 20 s | 51 % | 2.0x | 1.5x |
| Trouting, dense QFN-56 | 27 s | 68 % | 3.2x | 1.8x |
| KRT, 38 connections | 13 s | 43 % | 1.8x | |
| KRT, 79 connections | 20 s | 41 % | 1.7x | |
| KRT, 4-layer QFN-48 | 115 s | 14 % | 1.2x | |

KRT was timed under a profiler, which inflates its Python part, so its search shares read low.

- **The rest is Python geometry checks, KiCad start-up, refill and DRC.** On KRT's 115 s board one clearance function
  in the plane connector costs as much as the whole search. That is a CPU fix.
- **Trouting 0.5.1 already ships an OpenCL guide** (`TR_GPU=1`). It is used only for windows of 250,000 cells or more, about 25 x 25 mm.
  Nobody has measured it here, and this machine has no GPU. Expect the last column at best.
- **OrthoRoute** is the open GPU router. It targets backplanes: thousands of nets, 18 or more layers, blind vias. On ordinary
  boards its published clean rate is about 2 %. Offer it as an opt-in external engine, never as a `best` arm.
- **The gain may be larger on slow boards.** The search share rises with size, and the slowest boards (LFBGA-100 at 529 s, solar_charger)
  were not profiled. Time does cost boards: three Trouting results in section 2 stopped on the clock at the short budget.
- **But most failures are not about speed.** They are rules, escape order and pours. Nets also depend on each other, so
  routing them in parallel changes the answer.
- **Cheaper speed first:** `engine="best"` runs its arms one after another. Running them side by side is worth about 2x on 4 cores [inferred]. A longer
  budget and the Python hot spots come next. Then measure `TR_GPU=1` on solar_charger and the LFBGA-100.
- **GPU does fit two other jobs.** openEMS gained a GPU engine and a faster CPU engine after the version we pin, and field solving has no
  such dependence. Scoring thousands of placements would also suit it, once there is a score worth computing.

## 7. PDN and EM results as router inputs

Part of this works today, before routing. A net's stated current sets its track width, an impedance target sets a width that
reaches Freerouting, and `build_project(crosstalk_rules=True)` writes spacing rules. Three things are missing: a via count
from current, the wider track an inner layer needs, and any way back. No check on a routed board produces a change the router can use.

| tier | when | what runs | what it sets | time | today |
|---|---|---|---|---|---|
| 0 | before routing | current to width, current to via count, impedance to width, crosstalk to spacing | net-class width, clearance, **via count per pad (new field)** | milliseconds | width, impedance and spacing exist; via count does not |
| 1 | inside the search | nothing is solved; the router reads fixed per-cell prices | keep signal off plane gaps, away from switch nodes, off narrow plane necks | none | not built |
| 2 | between rounds, at most 3 | `analyze_pdn`, `check_ampacity`, `check_via_ampacity`, reference-plane crossings | wider class on a hot segment, stitch vias at a hot via, a soft keep-out where a net crosses a split | 0.02 to 1.3 s per check, plus the re-route | checks exist, no link back |
| 3 | sign-off | openEMS on one cropped net | accept, or correct the tier 0 formula | 6 to 38 min per net | run by hand |

openEMS does not belong inside a search. A round is kept only if KiCad's open count and
DRC errors do not get worse. Prefer local edits (add vias, widen in place, pour) to a full
re-route, because a re-route moves everything else.

**Impedance against frequency is a placement input, not a router input.** `analyze_ac_pdn_tool` compares a rail with its target
impedance. If it fails, the answer is more or different capacitors, or one closer to the pin. That is the spec and the placer. The
router gets only the last step: a short, wide connection with its via next to the pad. Run it after placement, before routing.

**Fix these before closing any loop**, or an agent will optimise against a wrong signal:

1. `check_ampacity` returns `all_within_budget: true`, and `analyze_reference_plane_continuity` returns
   `all_continuous: true`, for a net name that does not exist. Only a warning says nothing was checked [new, reproduced].
2. On a half-routed board, the current of unreachable loads is dropped, so it reads cooler [code].
3. Current-sized widths assume outer copper. An inner layer needs more [code].
4. The mounting-inductance model says more return vias make it worse (1.71 to 1.83 nH from
   1 to 4 vias) [new, computed].
5. Net classes overwrite each other. Current, impedance, isolation, crosstalk and intent each
   replace the net's class. They must merge: widest width, largest via, pairwise clearance.
   In the DSN, a net with both crosstalk and impedance rules loses the crosstalk rule.
6. The via temperature model ignores heat spreading into planes. Use it to rank vias, and cap the count.

[#259](https://github.com/gchen19/silkroute-public/issues/259) is the first case to close: a via count from current fixes a real defect and needs no solver.

## 8. The alternative: a planner over the engines, not a fifth copper-layer

**Do not write a fifth router that lays copper.** On ordinary boards the engines already cover
each other: 46 of 50 real 2-layer boards are clean on Trouting or KRT [bench]. What is missing sits
before and after the copper. Working name: `route_plan`.

| stage | job | starts from | fills gap |
|---|---|---|---|
| 1. Rule compiler | One table of rules per net, pad, pair and layer, written out for each engine. An engine that cannot hold a rule is told apart, not trusted | `derived_rules`, `not_held` | 6 |
| 2. Can it route? | Escape fit and channel capacity per part. Refuses with a reason, before minutes are spent | `report_bga_escape`, placement preflight | 5 |
| 3. Escape plan | Choose the escape of neighbouring pads together, for BGA, QFN and dense connectors. Lay it and lock it | `fanout_repair.py`, KRT's fanouts | 2 |
| 4. Global plan | Coarse map, about 1 mm cells per layer. Capacity from pitch and rules, a price per via *type*, negotiation between nets. PDN and EM findings enter as cell prices. Output: a layer, a corridor and an order per net | KRT `global_plan.py`; tscircuit's MIT-licensed capacity mesh as prior art | 1, 3, 4 |
| 5. Copper | Existing engines, picked by board class, run side by side, handing over locked copper | `engine="best"`, `hybrid.py` | |
| 6. Repair by cause | Sort failures by cause, rip only those nets, give them to a different engine. At most 3 rounds | `hybrid.py`, #143 | 5 |
| 7. Electrical check | Tier 2 of section 7, then back to stage 1 as a patch | #259 | 4 |

Stage 4 is small: a 100 x 100 mm, 8-layer board at 1 mm cells is 80,000 nodes. That is
CPU work.

**The plan has to bind.** A weak pull does nothing in KRT: by its own notes nets followed their corridor 37 % of the time with it and 38 %
without. A strong price does work: soft keep-outs at 5 mm per cell were respected on 4 of 4 boards [bench: 2026-12-18-220]. So use locked escapes,
allowed layers and keep-outs where the plan must hold, strong prices elsewhere, and check afterwards that each net followed the plan.

**One place may justify new search code: vias between layer pairs.** Try the cheap paths first. Run the escape plan (stage 3) on the
0.5 mm UFBGA-81: with through vias only one signal ball (E5) is truly walled in, and the other opens are order failures. Then stamp a microvia
for that ball, or leave the blind vias in the DSN where the profile allows them, and let Freerouting finish. Only if that fails,
add layer-pair vias to a search core. Both candidates are MIT-licensed: our KRT fork has a baseline on this board (11 open, 7 errors); Trouting
returned no board even in 900 s. Stop rule: E5 connected, no more opens than the escape plan alone, zero errors.

**GridLess as a finisher.** Its copper is the shortest or close to it on most boards, and its layer, width and per-net settings are rich. It is not
safe as a first router: 88 and 141 errors on two of the 4-layer boards. Try it on finished boards, keeping its result only
if DRC stays clean.

## 9. The MCP surface

### What an agent meets today

- `autoroute` has 20 parameters and none is a router cost. Its description is 15,744
  characters; the client shows the first 2,048. The values `"krt"`, `"best"`, `trouting` and
  the verdict field `drc_clean` all come after the cut, and `engine` is a plain string with no
  list of values [new, checked on the live server].
- An argument the tool does not declare is dropped without a word. `via_cost=120` is accepted and ignored.
- `route_with_intent` is the right pattern: it refuses unknown fields and reports
  `intent_applied` and `intent_ignored`. Everything below extends it.

### Proposed tools

| tool | reads or writes | job |
|---|---|---|
| dials in `router_backends` | read | Extends the existing tool with the catalogue: name, unit, range, default, which engines honour it, measured effect, and the symptom it treats. Generated from one table in code, so it cannot drift |
| `recommend_route(pcb)` | read | New. Board features (packages, pitch, density, layers, via types, pours, currents) to engine order, via, fanout and dials, each with its reason and evidence label. Says "refuse" for an escape that cannot fit. Calls `report_bga_escape`, and points to `recommend_stackup` when the board needs other layers or vias |
| `route_with_intent(pcb, intent)` | write | Existing. Add `dials`, `via_count` per pad, `min_width_mm` as a neck floor, `via_in_pad`, `via_types` |
| `explain_route(result)` | read | Extends `diagnose_routability` to any engine's board, and adds rule, pour and time causes. One row per open net or error: cause class, blockers with coordinates, and the dial or tool that treats that class |
| `sweep_route(pcb, dials, budget)` | write | New. Background job over dials and engines. Always runs the no-op jitter control. Returns the best board and the noise band. Status and cancel |
| `intent_from_analysis(results)` | read | New. PDN, ampacity and return-path findings to an intent patch, each entry with source field, tier and confidence |

The server already has 227 tools, and each new one makes the right one harder to pick, so only three of these are new.

**Placement.** An agent can already pin a part, an edge or a region, plan without building (`plan_placement`), and count tracks against
gaps before routing (`report_placement_channels`). Add one thing: escape room per part, in tracks per side, filled in from package, pitch,
layers and via, and open to override. Do not expose the placer's weights. When a pad is walled in, point to `route_feedback`,
which moves small parts and checks the result with KRT.

`explain_route` must sort by cause before it suggests a dial, because most failures are not dial problems:

| cause | sign | right move | wrong move |
|---|---|---|---|
| rule gap | error between copper that keeps its class clearance | fix the rule passed to the engine | any cost dial |
| walled pad | open net, one end boxed in | escape plan, smaller via, via-in-pad, move a part | more passes |
| full channel | several open nets share a cut | other layer, corridor, more gap in placement | lower via cost |
| order | a different net is open on each run | another engine around locked copper, re-order | more rip-up |
| pour gap | open pads on a poured net only | `confirm_pour`, stitch vias | re-route signals |
| time | engine stopped on its budget | more time, or fewer nets | any dial |

Rules for the surface, each from a defect found here: refuse unknown keys; echo the value the
engine really used; say `ignored` with a reason per engine; never report a dial's effect
without the jitter band; record every round so an agent can see what it already tried.

## 10. Order of work

1. **Fix the lost arms** (days). Defects 1, 2, 4, 7, 10 and 12 are done. PRs [#533](https://github.com/gchen19/silkroute-public/pull/533) and
   [#560](https://github.com/gchen19/silkroute-public/pull/560) both improve Freerouting, today's default engine, so re-measure once they land.
   *Done when* Trouting runs on renamed layers.
2. **A ruler with layers** (days). *Done in [#658](https://github.com/gchen19/SilkRoute-public/issues/658):* `router_bench.py --corpus pcbench-4l` and the BGA fixtures by name; the first
   baseline is `design/router_bench/2026-12-23-658-four-layer-corpus.md`. The plan was: add 12 to 15 four-layer PCBench boards and the three
   BGA fixtures to the bench, after defect 6, or a clean machine cannot fetch them. The D3 set has 1 board in 119 with more than 2 layers and no poured zones, so it cannot see most of this review.
3. **Dial catalogue, option channel, `explain_route`** (1 to 2 weeks; [#143](https://github.com/gchen19/silkroute-public/issues/143)). Includes defects 3 and 11. *Done when* every dial of section 4 is
   reachable, validated and echoed, and each failure carries a cause.
4. **Via count from current** ([#259](https://github.com/gchen19/silkroute-public/issues/259)) and class merging. Defect 9 is fixed. The first
   closed electrical loop. *Done when* a check on an unknown net fails and the #259 board gets enough vias with no new DRC error.
5. **Escape plan for QFN and BGA** ([#30](https://github.com/gchen19/silkroute-public/issues/30), [#32](https://github.com/gchen19/silkroute-public/issues/32)), and escape room as a placement input. Includes defect 8.
6. **Tuning runner** ([#144](https://github.com/gchen19/silkroute-public/issues/144)), on the boards of step 2, with the jitter control built in.
7. **Run engines side by side** (decision 3), all arms and hybrids, within a core budget. *Done when* `best` on an idle machine
   returns the same board as the serial run, sooner, and on a busy one falls back to fewer at a time.
8. **Global plan**, only if steps 3 to 6 leave "full channel" as the main cause of failure.
9. **Layer-pair vias**, the spike of section 8. In scope (decision 2). Starts after the escape plan of step 5,
   with the cheap paths first.

GPU has no step of its own: measure `TR_GPU=1` once on a machine that has one.

**Decisions for the owner:**

1. **Should Trouting become the default where it is installed, with KRT finishing what is open?** I recommend yes for boards without a fine-pitch
   ball grid. Against it: it needs a separate install, it writes nothing if it runs out of time, and it lays about four times the vias of today's
   default on 4 layers. Re-measure once #533 and #560 land, because both improve Freerouting.
   *Re-measured 2026-12-23 with both in* (`design/router_bench/2026-12-23-658-four-layer-corpus.md`, 15 real 4-layer boards, one route each):
   Trouting is clean on 7, Freerouting and KRT on 2 each, the best of the three on 9. Trouting laid 1.35 times Freerouting's vias, wrote nothing
   on one board, and was last or second on the three BGA boards. The recommendation stands.
2. **Are 0.5 mm BGA and HDI in scope?** *Decided 2026-12-22: yes, to be considered.* So step 9 is planned work, not
   conditional. It still starts with the cheap paths of section 8, after the escape plan of step 5.
3. **May the MCP run several engines at once on a user's machine?** *Decided 2026-12-22: probably yes, hybrids included, when there is compute to
   spare.* This needs a limit from the cores available: Trouting as shipped fills four cores on its own, and an arm that is starved of
   time returns a worse board or none (section 2). Hybrids that start from an engine's board must wait for that engine.

## 11. Defects found on the way

Defects 1 ([#611](https://github.com/gchen19/SilkRoute-public/issues/611)) and 12 ([#616](https://github.com/gchen19/SilkRoute-public/issues/616)) are fixed, and so are
2, 4 and 7 ([#632](https://github.com/gchen19/SilkRoute-public/issues/632)), 10 ([#633](https://github.com/gchen19/SilkRoute-public/issues/633), [#634](https://github.com/gchen19/SilkRoute-public/issues/634)), 3 ([#655](https://github.com/gchen19/SilkRoute-public/issues/655)), 11 ([#656](https://github.com/gchen19/SilkRoute-public/issues/656)), 6 ([#657](https://github.com/gchen19/SilkRoute-public/issues/657))
and 9 ([#636](https://github.com/gchen19/SilkRoute-public/issues/636)). Two are left: defect 5 is the open decision in [#41](https://github.com/gchen19/silkroute-public/issues/41), and
defect 8 is listed as left over in [#32](https://github.com/gchen19/silkroute-public/issues/32).

| # | defect | where | effect |
|---|---|---|---|
| 1 | Trouting is given canonical layer names (`In1.Cu`), but it knows the board's own names. A renamed plane layer makes it exit 1 | `autorouter/external.py` `_trouting_prepare` | The arm is lost, and `best` runs without it. 49 of 123 PCBench boards with 4 or more layers rename a copper layer; on the 119 that load, the arm was lost on 32, where a renamed layer is a plane [new]. Fixed in [#611](https://github.com/gchen19/SilkRoute-public/issues/611) |
| 2 | The intent compiler assumes KRT's via cost is 50; it is 75 | `route/intent_krt.py:41` | A neutral objective makes vias a third cheaper. "4x" is really 2.7x [new]. Fixed in [#632](https://github.com/gchen19/SilkRoute-public/issues/632) |
| 3 | `objective.bends` is reported as impossible on KRT, which has `--turn-cost` | `route/intent_krt.py:139` | A working dial is refused. Fixed in [#655](https://github.com/gchen19/SilkRoute-public/issues/655) |
| 4 | `guide_corridor` draws the guide and never passes `--guide-corridor` | `autorouter/routability_backend.py:474` | An advertised capability does nothing. Fixed in [#632](https://github.com/gchen19/SilkRoute-public/issues/632) |
| 5 | Freerouting counts a pad inside a pour outline as connected, though the fill does not reach it | `confirm_pour` is off by default | FR says 1 open, KiCad says 17 (`ml:Radar`); 2 against 10 (`ml:arf154`), 1 against 22 (`ml:TinyTracker`) [new] |
| 6 | The PCBench fetch clones without checkout, and skips the checkout when HEAD is already the pinned commit | `kicad_mcp/scripts/router_bench_corpus.py:168` | A clean machine converts 0 of 119 boards [new]. Fixed in [#657](https://github.com/gchen19/SilkRoute-public/issues/657) |
| 7 | Setting any `krt_env` turns off the reserve that saves a board on timeout | `autorouter/engines.py:439` | Must go before those knobs are exposed. Fixed in [#632](https://github.com/gchen19/SilkRoute-public/issues/632) |
| 8 | Declaring no via-in-pad binds the fanout stage only | `autorouter/fanout_stage.py` | Routers then put 11 to 13 vias on balls themselves [bench] |
| 9 | Ampacity and reference-plane checks pass on a net that does not exist | `pdn_ampacity.py`, `pdn_reference_plane.py` | An agent reads a typo as success [new]. Fixed in [#636](https://github.com/gchen19/SilkRoute-public/issues/636) |
| 10 | Placer ignores mounting holes, polygon outlines and board side | `placer_legalize.py`, `placer_constraints.py` | Illegal or wasteful placements that score as perfect [new]. Fixed in [#633](https://github.com/gchen19/SilkRoute-public/issues/633) and [#634](https://github.com/gchen19/SilkRoute-public/issues/634) |
| 11 | Undeclared MCP arguments are dropped silently | all tools | An agent believes it turned a dial. Fixed in [#656](https://github.com/gchen19/SilkRoute-public/issues/656) |
| 12 | The Freerouting path has the same name mismatch as defect 1, but silently: the DSN carries user layer names, so no `use_layer` limit is written | `autorouter/plane_layers.py` `restrict_dsn_plane_layers` | On a board with renamed planes Freerouting may route signals through them, while the result says `restricted: true` [new]. Fixed in [#616](https://github.com/gchen19/SilkRoute-public/issues/616) |

## 12. Limits

- **One route per cell**, plus three jitter runs on the six sweep boards. Small differences between single runs mean nothing.
- **Six sweep boards, eight 4-layer hobby boards.** Their human routings carry 72 to 400 DRC errors under the same rules, so zero is a hard target.
- **Freerouting ran 25 passes with our pass caps off.** The pass count above 25 changed nothing, but the capped product path was not timed.
- **Four routes ran at once on 4 cores** for every table except Trouting's shipped column, which ran alone and used four cores itself. Its wall times are therefore flattered, so section 2 compares processor time.
- **Trouting put about 20 signal segments on a plane layer** on two of the eight 4-layer boards: TLPHnode, where planes were not named, and f4fc.
- **Trouting is missing one sweep board** (defect 1). The 0 / 0 in its shipped column on TLPHnode was run without naming the plane layers.
- **The 2-layer comparison used Trouting with one setup**, not the shipped four.
- **Dials were moved one at a time.** Pairs that only work together would be missed.
- **Freerouting on `d3:0203` does not match our committed record** (0 open / 6 errors there, 5 / 6 here). Unexplained.
- **Not run:** Topola, any GPU, openEMS, coupled pairs, placement changes combined with router changes, and any board with more than 6 layers.
- Statements marked [code] were read at the pinned versions. Freerouting 2.6.0 (PR #560) adds net priority, an order seed and
  via-in-pad control, so re-check its row after that lands.

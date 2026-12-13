# Step-4 kickoff — a PARALLEL sprint: datasheet→placement *and* routing steerability

**Written 2026-06-14.** This opens "step 4" of the placement-metric sprint
(`placement_metric_and_architecture_review_2026-06-13.md` §8c). The review framed
step 4 as one task — "drive the placer from the reference." The user split it into
**two independent questions that run in parallel**, because the hand-authored GOOD
board (`tests/datasets/hand_authored_references/tps61235/good_placement.kicad_pcb`)
is ground truth for *both* placement and routing:

> Gold-replay raises a routing question — can we steer the autorouter to the gold
> outcome? Intent-realize is the real design intent: an agent reads a datasheet's
> layout guidelines and *places to match*. Run them as a parallel sprint. And if
> Freerouting proves too rigid, KRT is the other option — mold it, give it more
> input parameters so the agent can steer the result.

Two tracks, one spine. The oracle (`placement_suite.py`, how-to
`placement_oracle_howto_2026-06-14.md`) is the placement gate; this kickoff adds a
*routing* gate and the two drivers.

---

## 1. The two questions (why they're separate)

| | **Track A — Routing steerability** | **Track B — Datasheet→placement** |
|---|---|---|
| question | given a good placement, can the agent **steer the autorouter** to a datasheet-equivalent *route* (floor-0, small hot loop)? | can the agent **read a datasheet's layout figure and place** components to satisfy its intent (abut/column/tight/orient)? |
| input it varies | autorouter parameters (net classes, keep-outs, clearance rules, pre-stamped copper) | placement (positions + rotations) |
| placement | **fixed = the gold board** (gold-replay) | **the thing being produced** |
| router | the variable under study | FR as-is (Track A's job is the router) |
| gate | a new **routing suite** (unconnected / DRC / hot-loop area / critical-net length vs gold) | the **placement suite** M1–M4 + eyeball vs gold |
| north star | the agent dials routing params to a desired result | the agent turns a datasheet into a board that *looks like the datasheet* |

They share the gold board and the "agent steers parameters toward a validated
outcome" philosophy, but touch disjoint code (autorouter vs placer) and disjoint
gates — so they parallelize cleanly with no merge contention.

---

## 2. Shared ground truth + the unifying theme

The GOOD board is **complete**: placement + full route (46 tracks / 45 vias / 7
zones) + B.Cu GND plane, **0 unconnected, 0 DRC errors**. So it is simultaneously:
- Track B's **placement** target (already captured: `derived_reference.json`);
- Track A's **routing/SI** target (to capture: gold copper geometry + SI metrics).

**Unifying theme — agent-steerable parameters with a validated gate.** Both tracks
expose a small parameter surface the agent dials and a score that says "closer to
the datasheet / gold." Neither is a black box: the agent reasons over the
parameters → outcome → score loop. That is the product.

---

## 3. Track A — Routing steerability (gold-replay as the lens)

**Premise, measured (freerouting SKILL.md, 2026-06-09/10):** FR **connects pads**
and **ignores guidance copper** (same-net mid-air fixed traces/vias are dropped or
ignored). What *does* steer it: **placement, net classes, keep-outs, class-class
clearance injection, and pre-stamped copper that terminates at pads/vias** (the
"ground-truth path"). `autoroute()` already exposes these: `si_crosstalk_rules`,
`si_keepout_areas`, `fixed_wires`/`fixed_vias` (`type fix`/`protect`),
`stamp_fixed`, plus net classes in the emitted `.kicad_pro`.

### A0 — Routing ground truth + a routing suite *(lands first; gates the rest)*
Extract from the gold board: the routed copper (tracks/vias per net) and the SI
metrics that make it good — **hot-loop area** (VOUT↔PGND), **critical-net length**
(SW, VOUT), layer usage. Build `route_suite` (sibling of `placement_suite`):
`unconnected_count`, `drc_errors`, `hot_loop_mm2`, `crit_net_mm` — scored against
the gold's values. Reuse `recipes/hot_loop.py` + `route_grader.py` +
`coupling_grader.py` (already measure most of this). The gate: a candidate route is
"gold-equivalent" iff unconnected=0, DRC=0, and hot-loop/crit-length within tol of
gold.

### A1 — Does FR steering reach the gold route on the gold placement?
On the gold *placement* (parts fixed at gold poses, pours/strategic copper
stamped), route with FR and score with `route_suite`. The gold board proves
floor-0 is achievable on this placement; the question is whether **our standard FR
recipe** (jar 1.9.0, threads 1 / passes 25, net classes, clearance margin, pin
escapes, compact islands — SKILL.md "practical recipe") reaches gold-equivalence,
or needs more stamped copper. Sweep the *working* levers; record which move the
routing score. This is the honest "how steerable is FR" measurement, on a board we
KNOW routes.

### A2 — The agent-facing routing-steering API
Define the parameter surface the agent dials toward a desired route, and wire it as
an MCP-visible call: net-class widths/clearances, keep-out regions, class-class
crosstalk rules, the strategic-copper toggles (`hot_loop_wiring`, `inner_links`,
`generate_pin_escape_stubs`, `return_vias`), `stamp_fixed` gold-fragment seeding,
and the **removable waypoint testpad** — measured 2026-06-14 and **already
productized** (MCP `route_through_waypoints` + `autorouter/waypoint_steer.py`,
`tests/test_waypoint_steer.py`): a small pad on a net forces FR to route *through*
a chosen point, then is deleted — the first lever that steers PATH GEOMETRY. Output:
the routing-suite score + the per-net
failure classification from `diagnose_routability` (KRT's *diagnostic* strength —
measured excellent). The agent reads the diagnosis, adjusts a parameter, re-routes
— a closed loop.

### A3 — KRT-as-router: a GATED research fork, with the honest caveat
The user's option: "mold KRT, give it more input parameters." **Measured caveat
that must lead this slice:** KRT is a strictly *worse router* on our dense boards
(BQ floor-one **FR 1/0 vs KRT 4/11**); its gaps are structural (grid-quantized
clearance, no plane-net concept). So "molding KRT" is **not** parameter-tuning —
it's improving its routing core, research-grade. Gate it behind A1/A2: invest in
KRT-as-router **only on a board class where FR steering provably fails** (A1 found
no working lever). KRT's *diagnostics* (`diagnose_routability`) are already in use
and are the right KRT role today. If we do open it: the deliverable is the new KRT
*input parameters* (corridor hints, per-net layer/width directives, plane
awareness) the agent steers — co-developed via the two-step submodule flow
(`krt_submodule_codev_2026-06-13.md`). Co-dev is on the submodule
(`references/KiCadRoutingTools`, branch `silkroute`); don't bump the pointer as a
side effect.

---

## 4. Track B — Datasheet→placement (intent-realize: the design north star)

**The goal in the user's words:** the agent reads a datasheet, and places
components matching the datasheet's layout requirements. Today's driver
(`compiler.py:195` → `datasheet_placement.datasheet_anchor_offsets`) honours the
figure's *angle* and inflates *radius* by `base_scale=2.0` — which is exactly why
the auto board is loose (it pulls the one lever M1/M2 don't reward). Replace it
with an **intent-realizer**.

### B0 — Intent schema + repoint the extractor
Promote `placement_suite`'s derived structure (columns / chains / interchangeable /
poses) into a first-class **`IntentRef`** (abut / cluster-column / chain / tight /
side), per review §8a. Repoint the D2 VLM extractor
(`recipes/datasheet_extract.py`, MCP `extract_datasheet_layout`) to emit *intent*
("the output caps stack in a column beside VOUT; the inductor abuts SW") instead of
angles. `derive_gold` already produces the intent from a board — the extractor
produces it from a *figure*; they must agree on the schema.

### B1 — The intent-realizer placer (swap the driver)
New `intent_anchor_offsets(intent_ref, ic_part, companions, footprints)` replacing
`datasheet_anchor_offsets` at the compiler call site. It realizes the levers from
the how-to §5:
- **abut** → seed the companion so its active pad sits ~pad-gap from the IC pin;
- **column** → stack the cluster members on one axis at the no-overlap pitch;
- **tight** → radius = the no-overlap floor for *these* footprints, not `×2.0`;
- **orient** → rotation that faces the active pad to the pin (reuse `_datasheet_
  anchor`'s `face_pad`; extend to full 0/90/180/270, incl. L1's 90°).
Validated by the suite: M1 pose ↓, M2 tightness ↓, M3 orient =1, M4 arrange =1,
and an **eyeball re-render vs `good.png`**.

**Status — slice 1 LANDED 2026-06-15 (`fc7829d`).** `intent_anchor_offsets`
(recipe `gold_ref` → gold DIRECTION + tight no-overlap-floor radius + column
stacking; compiler precedence over `datasheet_ref`; placer legalizes). **Pose (M1)
improves on all three** vs the current driver — tps61235 2.66→1.13, tps25810
1.52→1.21, bq25622 2.92→1.90; M3=1.0; renders are datasheet-faithful (VOUT column
N, inductor W, control S). Tested in `test_placement_suite.py`.

**Slice 2 — the open problem: M2 to the hand floor.** The realizer's M2 (tps61235
3.74 vs GOOD 2.39) stays loose, and the slice-1 column jitters (M4 0.833 — the
*legalizer* nudges it). Measured root cause (2026-06-15): the realizer places
companions on **rays from the IC**, while the hand packs them in **2-D CLUSTERS**
(the control cap+resistor sit as a tight blob south, not strung along a ray).
- Hard-pinning the tight ray targets tightens M2 (3.06) + M4 (0.95) but leaves DRC
  overlaps (co-directional parts collide) → the kickoff's "legalizer vs tightness".
- A greedy **radial** de-conflict (push co-directional parts outward along their
  ray) was tried and REVERTED: it double-spreads under the soft legalizer and
  can't beat 2-D packing (radial is intrinsically looser than a 2-D blob).
⇒ **Slice 2 = realize the §8a `Cluster` intent: group co-directional / same-region
companions and pack each as a tight 2-D cluster (not a ray), then place the cluster
in its datasheet direction.** Needs the cluster grouping in the IntentRef (B0) +
a small 2-D packer (or a tightness-preserving legalizer that pulls inward). The M1
win is banked; M2-to-floor is the next slice.

### B2 — The anti-Goodhart guard (don't memorize the board)
A realizer that reads `derived_reference.json`'s exact poses wins the suite
trivially and learns nothing. Two guards:
1. the realizer consumes **`IntentRef` (intent), never the pose mm offsets** — it
   *synthesizes* a tight placement from constraints, then the suite (which DOES
   know the gold) checks it landed near gold;
2. **a second reference** — author/obtain a GOOD board for a 2nd part (tps25810 or
   bq) so "realized the intent" is tested where we didn't tune. Until then, mark
   single-part results as such (honest-floor discipline).

### B3 — The agent end-to-end surface
`extract_datasheet_layout(figure)` → `IntentRef` → `place_to_match_datasheet` (now
intent-driven) → `score_suite` → render. One agent loop: read the datasheet PDF,
place, score, eyeball — the "derive layout from a datasheet" north star, now with a
metric that doesn't lie.

---

## 5. Risks & open decisions

- **(A) FR guidance-copper is dead** (measured) — Track A must steer via the
  working levers (placement/classes/keep-outs/stamped-terminating-copper), not by
  baiting FR with hint wires. Don't relitigate; the matrix already settled it.
- **(A) KRT-as-router is measured-worse** — A3 is research, gated behind a proven
  FR-steering failure, not a default. Keep KRT in its diagnostic role meanwhile.
- **(B) the legalizer can loosen tight seeds** — the review's core worry. Decide
  hard-pin vs a tightness-preserving legalizer; M2 in the loop catches regressions.
- **(B) one gold board ≠ generalization** — B2's second reference is what turns
  "matched tps61235" into "realizes datasheet intent." Flag single-part wins.
- **Decision for the user:** which **second part** gets a hand-authored GOOD board
  for B2 — **tps25810** (USB-C power, different topology) or **bq25622** (4-layer,
  the routing-stress capstone, which would also seed Track A's harder routing
  question)? bq doubles as a Track-A board; tps25810 is a cleaner 2nd placement.

---

## 6. Slice order & gates

Parallelizable; A0 and B0 are the only ordering constraints (each gates its track).

```
Track A (routing steerability)         Track B (datasheet→placement)
  A0 route-suite + gold routing GT  ▶   B0 IntentRef + extractor repoint
  A1 FR steerability measurement    ▶   B1 intent-realizer (swap driver)
  A2 agent routing-steering API     ▶   B2 anti-Goodhart guard (+2nd board)
  A3 KRT mold  [gated by A1 fail]       B3 agent end-to-end surface
```

**First green per track:** A — `route_suite` ranks the gold route above a
deliberately-detoured one; B — the intent-realizer makes M1↓/M2↓ vs the current
auto board *and* the re-render visibly tightens toward `good.png`.

**Done when:** B — the agent reads the tps61235 datasheet figure and produces a
board the suite + eyeball rank at/above the current auto board, on intent (not
copied coordinates); A — the agent dials documented routing parameters to reach
gold-equivalence on the gold placement, with the KRT-mold decision recorded
(invest / defer) against A1's measured FR ceiling.

---

## 7. Why this is the right shape

The placement oracle made "looks like the datasheet" *measurable*. Track B closes
the loop the oracle opened — turn the datasheet into placement the oracle blesses.
Track A asks the next question the gold board lets us ask — turn a good placement
into a good *route*, steerably. Both are "agent dials parameters → validated
outcome," which is the through-line of the whole project: not a black-box
autopilot, but a steerable surface with an honest gate.

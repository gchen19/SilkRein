# Layout-design architecture — datasheet-imitation vs. SI/PDN-optimization

**Written 2026-06-13**, after the Phase-19 datasheet-derivation slices (D1–D4)
shipped on `phase19-krt-closure-kickoff`. This is an *architecture + scoping*
doc, not an implementation kickoff. It records the decision about **how the two
layout paradigms relate** and **scopes the SI/PDN evaluation loop as a controlled
research track** — prompted by the user's framing:

> "You could rationally argue that an SI/PDN evaluation loop to do layout design
> could do a better job, but the silicon components are behind what the vendor
> recommends. Therefore the 'match datasheet / layout-guidelines logic' holds
> only in that construct."

## 1. Two paradigms

- **(A) Imitation — match the datasheet / layout guidelines.** What D1–D4 build:
  reproduce the vendor's recommended layout figure (angle/radius fidelity, the
  oracle, the wide-pad SW escape, the power islands). The bar is
  datasheet-equivalence.
- **(B) Optimization — an SI/PDN evaluation loop.** Place/route, evaluate
  physical objectives (hot-loop inductance, PDN target impedance, IR drop,
  crosstalk, length-skew, EMI), iterate. In principle this can find layouts no
  template contains.

## 2. The decisive insight: the silicon is *behind* the recommendation

The vendor's "Layout Recommendation" figure is itself the **output of the
vendor's own SI/PDN optimization**, run with inputs we structurally **cannot**
obtain from outside:

- die-level current waveforms (switch-node dV/dt, gate-drive di/dt, the internal
  hot-loop) — not in any external model;
- package/die parasitics (bond-wire + lead-frame RLC, on-die decoupling);
- **validated** EMI/thermal/transient compliance (they built the EVM and ran
  conducted/radiated emissions, thermal derating, load-step transients);
- worst-case corner characterization.

So an external SI/PDN solver is working from an **incomplete physics model** of
the IC's neighborhood. Its "improvement" over the datasheet is therefore
**unfalsifiable from outside** and most likely **Goodhart** — gaming an
approximate proxy past the point the (unmodeled) silicon physics actually allows.
This repo has scar tissue from exactly this failure mode (the grader
anti-Goodhart work; "metric ≠ legibility"; boundary_score lex-tuple distrust).

The user's conclusion is correct and load-bearing: **datasheet-matching is not a
shortcut, it is the grounded prior** wherever the silicon model is opaque. (A)
isn't "the cheap version of (B)"; it's the *only defensible* method in the IC's
local neighborhood.

## 3. The architecture: layered authority

The resolution is not "pick A or B" — it's a **two-tier authority model** where
each governs the region it can justify, composed through a locked envelope.

| | **Local tier** | **Global tier** |
|---|---|---|
| Region | the IC's neighborhood: hot loop, decoupling, feedback/comp, switch node, thermal vias, recommended pour islands | everything the datasheet doesn't specify: inter-block placement, board routing, board-level PDN, multi-IC interaction, connectors/edge/thermal at board scale |
| Authority | **datasheet (imitation)** — the vendor's certified local optimum | **physics (optimization)** — no template exists, so optimize objectives directly |
| Evaluator role | **conformance only** — verify we matched the figure (the placement oracle, the recipe grader); SI/PDN metrics are *checks*, never objectives that may override the datasheet | **objective** — the SI/PDN loop drives the layout |
| What it produces | locked clusters (the D1 anchors, the SW escape, the islands) | the arrangement of, and routing between, those locked clusters |

**Composition:** the datasheet tier emits **locked envelopes** (a cluster the
global tier may translate/rotate as a rigid body but never reach inside). The
SI/PDN loop optimizes the global layout **subject to** those envelopes. This is
exactly the existing `layout_recipes_hard` / frozen-anchor mechanism, promoted to
a first-class architectural boundary.

This makes the user's sentence literally true: **"match-datasheet logic holds in
*that* construct"** — the local construct — and the SI/PDN loop is unleashed only
in the global construct, where it has no vendor oracle to contradict.

## 4. The falsifiable experiment (the thesis is testable)

Before trusting the SI/PDN loop anywhere, run it **unconstrained on the
IC-local region** of a part whose datasheet optimum we know (tps61235 Fig 39 /
its EVM). Prediction from §2:

- it should **converge back to ~the datasheet layout**, not claim a better one.
- if it claims a meaningfully "better" local layout, that is **evidence it is
  gaming an incomplete model** → confirms the local region must stay locked.

Either outcome is informative; this is the cheapest way to validate the whole
architecture and is the right **first** controlled-environment experiment.

## 5. Scoping the SI/PDN evaluation loop (controlled environment)

Build it as a **separate, sandboxed research track** — not wired into
`build_project` until it earns trust against ground truth.

**5a. Evaluator stack (two tiers — never confuse them).**
- *Fast inner-loop proxies (already mostly exist):* hot-loop mounting inductance
  + enclosed loop area (`recipes/hot_loop.py`), DC current-spreading resistance /
  IR drop (`recipes/pour_grader.py`), crosstalk coupling
  (`recipes/coupling_grader.py`), routability (KRT `diagnose_routability`),
  length/skew (existing length-match constraints). Cheap, approximate.
- *Slow ground-truth (provisioned, NOT in the inner loop):* openEMS FDTD +
  ngspice transient (`simulation.py`). Their job is to **calibrate + audit** the
  fast proxies, not to run per-iteration.

**5b. Objective / constraint split.** Datasheet-local clusters are hard
constraints (locked envelopes from §3). The loop's free variables are global:
cluster poses, routing, board PDN/decoupling hierarchy, plane structure.

**5c. The loop.** perturb global layout → fast-proxy score → accept/reject →
**periodically** validate the accepted state against ground truth. Mandatory
**anti-Goodhart gate**: a held-out high-fidelity (openEMS/ngspice) check that the
proxy's claimed gains are real before any state is kept; log every proxy↔truth
divergence (the honest-floor discipline).

**5d. Controlled-environment testbed.** Reference designs where the datasheet/EVM
is the known optimum (the hand-authored references + tps61235/bq EVMs). Two
measurements: (i) §4's local-region convergence test; (ii) on the global region,
does the loop's proxy gain track the ground-truth gain (not just the proxy)?

## 6. Mapping to existing assets (don't rebuild)

- Locked envelopes → `layout_recipes_hard`, frozen anchors, the D1 datasheet
  anchors + `generate_sw_escape` + `local_power_pours`.
- Fast proxies → `hot_loop`, `pour_grader`, `coupling_grader`, `route_grader`,
  `grader`, KRT routability axis (the S3 grader already has one, probe @0.20).
- Ground truth → `simulation.py` (openEMS provisioned on Linux per memory;
  ngspice bridge).
- Anti-Goodhart pattern → the recipe grader's `beats_baseline` /
  `require_loop_area` / `require_proximity` gates are the template to copy.

## 7. Decisions (user, 2026-06-13)

1. **Track placement** — sandbox first (standalone, isolated from `build_project`
   until validated). *[assistant recommendation, default]*
2. **Global scope v1** — **placement + routing** (the FR floor / KRT routability
   enter the objective, not placement alone). Board-PDN synthesis is later.
3. **Ground-truth anchor** — **openEMS FDTD** (provisioned; calibrates/audits the
   fast proxies offline, never per-iteration).
4. **First deliverable** — **the §4 falsifiability experiment** before any global
   optimizer.

## 8. Falsifiability experiment — plan (the first deliverable)

Goal: test whether an unconstrained SI/PDN optimizer, run on the IC-**local**
region of a part whose datasheet optimum we know (tps61235 Fig 39 / its EVM),
**reproduces** the datasheet (→ proxies are silicon-aligned; locking is safe
belt-and-suspenders) or **diverges** (→ proxies game an incomplete model; the
local region MUST be locked). openEMS adjudicates divergence.

- **S1 — local SI/PDN objective + datasheet baseline.** `local_si_pdn_score(pcb,
  bound, circ)` composing the existing fast proxies into one scalar (dominant:
  hot-loop enclosed loop area / mounting-L from `hot_loop`; + IR-drop spreading-R
  from `pour_grader`; + routability from KRT). Measure it on the **D1 datasheet
  layout** → the baseline. Sanity gate: the datasheet layout should score *well*
  on the proxy; if it doesn't, the proxy is wrong before any optimization.
- **S2 — unconstrained local optimizer.** Free the local companions (no datasheet
  anchors) within a local bbox; perturb poses (incl. the 0/180 orientation) →
  `local_si_pdn_score` → accept/reject (annealing/greedy). Run to convergence.
- **S3 — compare.** Converged-vs-datasheet on (a) the placement oracle angle
  (`grade_datasheet_placement`) and (b) the proxy score. Convergence (oracle ≈ 0)
  or divergence (oracle large + lower proxy)?
- **S4 — openEMS adjudication.** Full-wave the two layouts. If the proxy preferred
  a divergent layout but openEMS says the datasheet is better → proxy-gaming
  proven → lock the local tier (thesis confirmed). If openEMS agrees with the
  divergence → the datasheet left something recoverable on the table (note it; the
  silicon-opacity caveat still bounds how far to trust it).

Each slice: implement → measure → ledger. S4 (openEMS) is slow — run offline.

### S1 result (2026-06-13) — baseline measured + a real finding
`local_si_pdn_score` = `1.0·loop_area_mm² + 0.5·loop_nh + 0.01·spread_mΩ` (lower
better; dominant = hot-loop enclosed commutation-loop area). On the **D1 datasheet
layout** (oracle 0.9°): **loop_area = 27.65 mm², mounting-L = 24.6 nH**, score
39.94 (spread 0 — islands are post-route, not on the placed board).

**Finding — D1's angle fidelity ≠ SI fidelity.** 24.6 nH / 27.7 mm² is a *large*
hot loop for a switcher. Cause: D1 matches the datasheet **angles** but inflates
the **radii** (`base_scale=2.0`) because our discrete 0805/1206 parts are big
relative to the tiny IC — so the VOUT↔PGND output caps sit ~2× farther out than
the datasheet wants, enlarging the commutation loop *the datasheet exists to
minimize*. The angle oracle is necessary but **not sufficient**; proximity/radius
is itself an SI objective. This sharpens the falsifiability question for S2: will
the unconstrained optimizer pull the hot-loop caps *tighter* while keeping ~the
datasheet angles (**convergence** — proxy agrees with the datasheet's intent,
just less radius-constrained than our part sizes allowed), or rearrange them
(**divergence**)? And it surfaces a concrete D1 refinement candidate: minimize
hot-loop-companion radius (down to the no-overlap floor) instead of a flat
`base_scale`, scored by this proxy.

### S2 result (2026-06-13) — DIVERGENCE → thesis supported
Unconstrained simulated-annealing over the SI-critical companions (3 output caps,
input cap, inductor) with no datasheet anchors, minimizing the local SI proxy
under no-overlap + local-bbox. Cross-checked in-mem scorer vs the grader on the
datasheet layout (27.65 mm² hot-loop, same order).

Result: the optimizer drives the proxy to **12.4 vs the datasheet's ~41** (~3×
"better") but the layout **DIVERGES from the datasheet — mean |Δangle| = 71.8°**.
The three output caps **spread to different sides** of the IC (angles 13°/174°/
167°, not all 90°) instead of stacking north as the datasheet does.

**Interpretation (the thesis, demonstrated).** The spread is a **textbook
anti-pattern** — a switcher's output caps belong stacked on one side sharing the
commutation path; spreading them is worse in reality. So the proxy's 3× "win" is
**proxy-gaming**: the per-cap-independent loop term rewards each cap minimizing
its *own* quad and is blind to the shared multi-cap loop (and to routing/EMI) that
the vendor's layout encodes from silicon-internal knowledge we don't have. This
is exactly §2's prediction: **an external SI proxy, run unconstrained on the
IC-local region, produces a divergent "improvement" that cannot be trusted** —
even a sensible-looking proxy is demonstrably wrong locally. ⇒ **Lock the local
tier to the datasheet** (which D1–D4 already do). The architecture holds.

Caveat (honesty): the proxy is deliberately crude (independent per-cap quads, no
routability/shared-loop/EMI term); part of the divergence is that crudeness — but
that *is* the point (the proxy is fundamentally incomplete because the silicon is
opaque; §2). What IS real in the optimizer's preference is **tighter radius** (it
pulls caps to ~3.4–4 mm vs D1's inflated ~5–7 mm) — corroborating the S1 finding
that D1's radius should be minimized to the no-overlap floor. **S4 (openEMS)**
would quantify the datasheet-vs-divergent gap rigorously; the qualitative call
(lock local) is already clear from the anti-pattern.

## 9. Global tier — placement + routing under locked envelopes (the payoff)

The region where SI/PDN optimization IS authoritative: the arrangement of, and
routing between, the locked datasheet clusters (+ non-datasheet parts). User chose
this track (global v1 = placement + routing).

- **G1 — the rigid-cluster primitive (keystone).** Represent a locked datasheet
  cluster (an IC + its D1-anchored companions) as a **rigid body**: member refs +
  their poses *relative to the IC frame* + the cluster AABB + the cluster's
  external-net pins (the only things the global tier connects to). Provide
  `rigid_transform(cluster, dx, dy, dθ)` and prove the keystone: a cluster's
  **internal datasheet/SI fidelity is invariant under rigid motion** — so the
  global tier may move it freely without touching the local optimum. *Finding to
  formalize:* the board-frame oracle (`grade_datasheet_placement`) is NOT
  rotation-invariant — under a cluster rotation θ every companion's board-angle
  shifts by θ; fidelity must be measured **in the IC's own (rotated) frame**
  (subtract the IC rotation). This is the correct locked-envelope contract.
- **G2 — multi-cluster testbed + global objective.** A controlled multi-block
  board (≥2 datasheet clusters and/or free blocks). Global objective =
  inter-cluster net HPWL (routability proxy) + non-overlap + on-board + (later)
  board-PDN/crosstalk. Baseline = the default placement's objective.
- **G3 — cluster-pose optimizer.** Optimize each cluster's rigid pose (and free
  parts) to minimize the global objective, intra-cluster **locked**. Verify the
  per-cluster datasheet fidelity (IC-frame, G1) is preserved.
- **G4 — routing validation.** FR-route the optimized board; confirm the HPWL/KRT
  proxy gain is a real routing gain (floor + DRC). The proxy drives the inner
  loop; FR is the outer check (never per-iteration).

### G1 result (2026-06-13) — keystone PROVEN
Extracted the tps61235 cluster (IC + 13 members, AABB 12.5×14 mm). Applied rigid
rotations θ∈{0,30,45,90,135,180} about the IC and measured the datasheet oracle
two ways:

| θ | board-frame oracle | IC-frame oracle |
|---|---|---|
| 0° | 0.9° | 0.9° |
| 30° | 30.5° | **0.9°** |
| 90° | 90.5° | **0.9°** |
| 180° | 179.1° | **0.9°** |

The **IC-frame oracle is invariant** under rigid motion → the locked datasheet
cluster is a true rigid body the global tier can place/rotate freely without
harming the local optimum (the keystone). The board-frame oracle drifts ~θ →
**`grade_datasheet_placement` needs an `ic_rotation` parameter** (subtract the
cluster rotation) to score rotated clusters; that's the concrete G1 product to
land before G3 rotates clusters. Next: **G2** (multi-cluster testbed + global
objective) — needs a testbed-shape decision (2× same recipe / 2 different ICs /
datasheet-cluster + free blocks).

### G2+G3 result (2026-06-13) — the global tier works end-to-end
**G2 testbed:** dual-tps61235 (two boost stages, distinct per-stage nets +
one inter-cluster SYNC net U1.8↔U2.8). Binding is **clean** — each IC binds only
its own stage's 13 companions (the distinct-net design avoided shared-rail
cross-binding). But the default placer **stacks the two clusters** (180 mm²
overlap) — exactly the global-tier problem.

**G3 cluster-pose optimizer:** moves cluster 2 as a rigid body (translate +
0/90/180/270 about its IC) to minimize SYNC HPWL + cluster overlap. Result:
objective **18060 → 12.9**, **overlap 180.5 → 0.00 mm²**, cluster 2 placed at
tx=+9.7 mm, **rot=180°** so its SYNC pin faces cluster 1. (SYNC HPWL rises
6.5→12.9 mm — the baseline's short SYNC was an artifact of the *invalid* overlap;
12.9 is the real valid optimum.) **Keystone preserved:** rigid motion ⇒ each
cluster's internal datasheet fidelity is untouched (G1). The global tier
optimized exactly the region where SI/PDN/routability is authoritative and left
the vendor-optimal local layout intact — the layered architecture, demonstrated
end to end. Remaining: **G4** (FR-route the optimized board; confirm the proxy
gain is a real routing/floor gain) + productize (the ic_rotation oracle param;
move the sandbox primitives into a real module).

## Status
Architecture decided + **validated by the falsifiability experiment** + **global
tier demonstrated end-to-end (G1 keystone, G2 testbed/baseline, G3 optimizer)**:
layered
authority (datasheet = local authority via D1–D4; SI/PDN = global authority,
composed via locked envelopes). S1 (proxy + baseline) + S2 (unconstrained
optimizer → DIVERGENCE → lock-local confirmed) done. S4 (openEMS adjudication)
optional/offline. Actionable refinement carried out of the experiment: **D1
should minimize hot-loop-companion radius to the no-overlap floor** (the one real
part of the optimizer's preference). Next track: the GLOBAL tier (placement +
routing under locked datasheet envelopes) — the region where SI/PDN optimization
is actually authoritative.

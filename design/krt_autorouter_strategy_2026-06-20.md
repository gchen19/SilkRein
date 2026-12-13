# KRT autorouter strategy — how to modify KRT to improve routing (2026-06-20)

> **RECONCILED 2026-06-21** (PR SR-72). The K1→re-measure→K6 decision loop below is
> now **executed, with a verdict**. Read the per-item ⟦status⟧ annotations and the
> updated Decision section — the original plan text is kept for provenance.
> Outcome in one line: **FR stays the production full-board router at fat *and*
> fine rules; KRT's leverage is fine-pitch escape + diagnosis only.** Findings:
> `krt_fr_router_evaluation_`, `k1_fanout_prepass_`, `n1_n2_netclass_route_`,
> `k4_k5_drc_repair_diagnosis_2026-06-20.md`.
>
> | item | status | result |
> |---|---|---|
> | K1 fanout-first | ✅ done | fanout→**FR** *refuted*; the win is fanout→**KRT** (`fanout_then_krt`, kit 89→35 unrouted) |
> | (N1+N2 net-class) | ✅ done | KRT fine-pitch + FR bulk; on real rules **FR-only still wins** → net-class not a completion win |
> | K2 recipe-aware steering | ⬜ **next** | unchanged — now clearly KRT-targeted |
> | K3 diagnose→placement | ⬜ **next (highest)** | == pipeline P0; unchanged |
> | K4/K5 repair | ❌ wrong tool | dangling vias are 85% incomplete-route, not litter; prune regresses — do not ship |
> | K6 global planner | ❌ not justified | re-measure done: FR wins at fine rules too; sole reopener = AGPL distribution trigger |

## The licensing reality (why this matters)
- **Freerouting is copyleft (AGPL/GPL family)** — we drive it as a subprocess and
  can shape its *inputs* (DSN augmentation in `autorouter/dsn_si.py`), but we
  cannot modify its *code*.
- **KRT is MIT** (`references/KiCadRoutingTools/LICENSE`, © drandyhaas; our fork
  `gchen19/KiCadRoutingTools` branch `silkroute`). We can change anything.

So the only routing **code** we can evolve is KRT. The strategic question is
therefore: *what should KRT do that FR can't, given we own KRT's code and only
own FR's inputs?*

## What KRT actually is
A complete **grid A\* router**: ~Python orchestration (route.py, the loops,
blocking analysis, layer-swap, length-match, plane routing, diff-pairs) over a
**Rust core** (`rust_router/`, 3,600 LOC). The core (`router.rs`) already exposes
the hooks that matter for steering:
- `route_multi` / `route_with_frontier` — A\* with a returnable *blocked frontier*
  (this is what `diagnose` is built on).
- `set_attraction_path` / `set_proximity_heuristic_cost` — bias the search toward
  a guide corridor.
- tunable `via_cost`, `turn_cost`, `via_proximity_cost`, `h_weight`.

KRT capabilities today (`autorouter/routing.py` `BackendCapabilities`):
per-net routing, guide-corridor, diff-pair, plane-stitch, **diagnose
(placement-bound vs congestion)**, respects-locked. Crucially `full_board: False`
— **KRT cannot cleanly route a whole board** (completion gaps).

## The measured verdict (don't relitigate)
- **Head-to-head full-board, FR wins.** bq25622: FR 1 unconnected / 0 DRC vs KRT
  4 / 11. KRT is 15–30× faster (1–2 s vs 15–30 s).
- **The completion-gap levers we tried at fat default rules are NO-GO**:
  push-and-shove (shove-lite recovered 1 net on neo6502, 0 on castor_pollux —
  win condition is narrow); cost-knob tuning (byte-identical on kit); MPS
  layer-swap (zero gain). Root cause is consistent: **at fat default
  track/clearance the binding constraint is the static pad-pitch field, not
  movable committed copper.** Whole-net rip-up already captures the movable gain.
- **The one big win was structural, not algorithmic**: fine-pitch **dogbone
  fanout** took kit 121→184 routed (`597d424`). Escaping pads, not shoving
  tracks, is where KRT moved the needle.

## The conclusion this points to
**Stop trying to make KRT a better *general* router than Freerouting — it isn't,
and the evidence says the generic levers are spent at our rule sizes.** Instead,
invest KRT's code-ownership in the things FR is a black box for:

1. **Escape / fanout** (KRT already wins here; FR is weak at fine-pitch escape).
2. **Recipe-aware steering** (we can teach KRT the datasheet intent; FR only takes
   generic DSN rules).
3. **Diagnosis → placement feedback** (KRT's frontier is the oracle).
4. **Deterministic post-route repair** (orphan prune, self-loops, via defects).

That is: **FR routes the bulk with recipe-derived inputs; KRT does the structured,
board-aware, deterministic work around it.** This is the *cooperative* model that
`autorouter/cooperative.py` already sketches — the strategy is to deepen it, not
to replace FR.

---

## Prioritized modification plan for KRT

### Tier 1 — deepen the cooperative role (highest value, lowest risk)

**K1. Fanout-first pre-pass, productized into the SilkRoute flow.**
⟦✅ DONE / PARTLY REFUTED — see `k1_fanout_prepass_2026-06-20.md`⟧ Built
(`fanout_prepass.py` + `orchestrator.autoroute(fanout_prepass=)`). The premise
below — "KRT escapes, **FR** routes the coarsened board" — **does not hold**: FR
does not exploit pre-placed escape vias (it congests at fat rules, times out at
fine). The dogbone win is *KRT-router-specific*: `fanout_then_krt` (fanout → KRT
routes from the escape vias) cuts kit 89→35 unrouted. So the productized path is
fanout→**KRT**, not fanout→FR.
The dogbone fanout is KRT's proven edge (kit 121→184) and directly attacks
FR's weakness (fine-pitch QFN/BGA escape). Make it a first-class step: *before*
FR routes, KRT escapes every fine-pitch pad to a via/dogbone on an inner layer,
locks that copper, then FR routes the now-coarse problem. FR respects locked
copper via DSN. Files: `qfp_dogbone_fanout.py`, `bga_fanout/`, stamp as locked →
`autorouter/orchestrator.py`. *This is the single highest-leverage KRT change.*

**K2. Recipe-aware steering: recipe → KRT guide-corridors + keepout + locked
force-paths.** We own KRT's `set_attraction_path` + obstacle map, so we can feed
it the datasheet recipe directly: `keepout` (SW↔sensitive) → KRT keepout zones;
hot-loop force-path → locked pre-route copper; `side_hint`/wide-net inner-layer
→ guide corridors + per-net layer assignment. FR can only get the generic
subset via DSN; KRT can honor the full intent. This is also the clean **stage-1↔
stage-4 connection** the pipeline is missing. Files: `escape_clearance.py`
(region rules already exist), `route.py --guide-corridor`, new recipe→KRT adapter
in `autorouter/`.

**K3. Diagnosis → placement loop (the P0 from the pipeline scope).** KRT's
`diagnose_routability` already classifies residuals placement-bound vs
congestion in 1–2 s. Wire that classification into a placement iterator: score a
placement by `n_placement_bound`, perturb offending refs, re-probe. Closes the
3↔4 seam. Files: `blocking_analysis.py` (already names blockers) →
`authoring/pcb/board_placer.py` refine loop.

### Tier 2 — correctness/repair polish (contained, reuse gated-repair pattern)
⟦❌ WRONG TOOL — see `k4_k5_drc_repair_diagnosis_2026-06-20.md`⟧ Fair re-measure
(refill + cosmetic-suppress) of KRT vs FR on kit_n3: FR 17 real defects vs KRT
235. The defects are **not litter**: of 102 nets with a dangling via, 87 are
unrouted/incomplete — ~85% of `via_dangling` are incomplete-route stubs. Built +
tested a connectivity-gated dangling-via prune: net-neutral-to-harmful
(via_dangling 86→73 but track_dangling 3→15). A prune can't fix unfinished
routes. **K4/K5 cannot close the DRC gap — it's a routing-*completion* gap.**
Module preserved as a diagnostic (`renders/.../k4_prune_dangling_vias.py`), not
shipped. (The 133 clearance violations are a tunable grid/margin artifact, but
tightening clearance trades completion — also not a repair win.)
**K4. De-loop / self-intersection pass + the `/MA9`-over-VCC via defect** →
takes interf_u to 0 DRC. `repair_self_loops.py` exists; finish it. Lowest risk.
**K5. Same-net-via-aware reconnect** so shove-lite's DRC-gate rejections become
acceptances (the one cheap follow-up the shove verdict flagged).

### Tier 3 — the big architectural bet (only if we decide to replace FR)
⟦❌ NOT JUSTIFIED (gate closed) — see `n1_n2_netclass_route_2026-06-20.md`⟧ The
K1 re-measurement at fine 0.15/0.15 is **done**: on kit_n3 with real rules
**FR-only wins** (2 connectivity issues / 347 DRC) over both fanout→KRT-whole
(16 / 1054) and the net-class split (FR bulk completes elsewhere; KRT's copper is
dirtier). Residual failures are not the clean congestion-bound profile K6 needs —
KRT sits on a worse completion-vs-cleanliness frontier than FR. **Do not fund
K6.** Sole reopener: the **AGPL distribution trigger** (if SilkRoute must ship
without the copyleft FR dependency), which justifies K6 even at parity.
**K6. Negotiated-congestion global planner (PathFinder-style, doc 05A).** A
coarse capacity grid that assigns corridors before the fine A\*, killing rip-up
cascades. This is the *only* path that could make KRT a credible full-board
router — but it's a second routing model in the Rust core, large, and the
current evidence (pad-pitch-bound failures) says it won't help until fanout (K1)
is solved first. **Defer until K1 lands and we re-measure at fine
(0.15/0.15) rules** where failures are genuinely congestion-bound, not
pad-bound. The shove verdict explicitly calls for this re-measurement.

---

## Decision (2026-06-20, user-confirmed)
## Decision (2026-06-20, user-confirmed) — ✅ EXECUTED 2026-06-21 (PR SR-72)
**Verdict:** the loop ran to completion. K1 built → re-measured at fine 0.15/0.15
→ **(A) cooperative augmentation is the standing answer; (B)/K6 is NOT justified.**
FR remains the production full-board router at every rule size. KRT's banked role:
fine-pitch escape (`fanout_then_krt`) + `diagnose_routability` → placement. The
net-class split (N1+N2) and repair (K4/K5) were both measured and are *not*
completion wins. K6 stays shelved unless the AGPL distribution trigger fires.
The original decision text (the open form) follows for provenance:

**Commit to cooperative augmentation (A) now; build K1 first; re-measure
completion at fine 0.15/0.15 rules; THEN decide whether the FR-replacement bet
(K6 global planner) is justified by the residual failure profile.**

The replacement path (B) is *not* ruled out — it is explicitly gated on K1's
re-measurement. If, after fanout-first, the remaining failures at fine rules are
genuinely congestion-bound (not pad-bound), K6 becomes justified; if they're
still pad/structural, stay cooperative. This is the empirically honest order:
we proved the generic levers fail at fat rules *because of pad pitch*, so we
must remove the pad-pitch constraint (K1) before we can even measure whether a
global planner would help.

The two end-states for reference:
- **(A) Cooperative augmentation — the committed path.** FR stays the production
  full-board router; KRT becomes the fanout + steering + diagnosis + repair layer.
- **(B) KRT as FR replacement — gated on K1 re-measure.** Requires K6; only
  justified if residual fine-rule failures are congestion-bound, or if the AGPL
  dependency itself becomes a distribution problem.

## K1 implementation outline (for the next session — not yet built)
Status: **planned, not started** (user chose plan-only this session).
Status: ✅ **BUILT 2026-06-21** (PR SR-72). Steps 1–4 executed; see
`k1_fanout_prepass_2026-06-20.md`. Note step 2's "let FR route the coarsened
board" is the part that failed — fanout→**KRT** is the working configuration.
1. **Inventory the fanout primitives.** `qfp_dogbone_fanout.py` (the kit 121→184
   win, `597d424`), `bga_fanout/`, `qfn_fanout.py`. Confirm each emits escape
   copper as **locked** segments/vias and a clean inner-layer landing.
2. **Wrap as a pre-route stage in the orchestrator.** New step in
   `autorouter/orchestrator.py` *before* the DSN export: run KRT fanout on
   fine-pitch parts, stamp the escape copper locked, then let FR route the
   coarsened board (FR honors `(locked yes)` via DSN; KRT already parses it,
   `cc96f8e`).
3. **Re-measure** completion + DRC on bq25622 and the corpus at **both** fat
   defaults and fine 0.15/0.15, vs the FR-only baseline. This re-measurement is
   the gate that decides (A) vs (B)/K6.
4. **Validate** with the full `route → check_drc → check_connected →
   check_orphan_stubs` loop on `kicad_files/` — never the targeted metric alone.

## Don't redo (settled on this fork)
Push-and-shove at fat rules; cost-knob tuning on kit; MPS stub layer-swap;
naïve orphan prune (regressed connectivity — detector must consult the full
connectivity model). Judge every change by the full
`route → check_drc → check_connected → check_orphan_stubs` loop on `kicad_files/`,
never by the metric it targets.
connectivity model). **Added 2026-06-21 (PR SR-72):** fanout→**FR** (FR doesn't
exploit escape vias — congests/times out; use fanout→KRT); the **net-class split
with FR-for-bulk** as a completion win (FR-only beats it on real rules);
**dangling-via prune as DRC repair** (defects are incomplete-route, not litter —
prune trades via_dangling for track_dangling); **K6 deliberation** (gate closed,
FR wins at fine rules — only the AGPL trigger reopens it). Judge every change by
the full `route → check_drc → check_connected → check_orphan_stubs` loop on
`kicad_files/`, never by the metric it targets.

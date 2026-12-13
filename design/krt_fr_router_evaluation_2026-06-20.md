# Evaluation — how KRT improvements help Freerouting, and when KRT can replace it (2026-06-20)

Companion review of `design/krt_autorouter_strategy_2026-06-20.md` and
`design/pcb_layout_pipeline_scope_2026-06-20.md`. Adds (a) an evaluation of each
KRT improvement's leverage on the FR-based production flow, (b) an explicit
**replacement-readiness gate** with the conditions that flip cooperative → replace,
and (c) **visual artifacts** of both routers' output for inspection
(`renders/router_comparison-2026-06-20/`).

---

## 1. Verdict in one line

The strategy doc's committed direction is **correct and well-evidenced**: KRT's
improvements are *complementary* to Freerouting, not competitive, at our current
rule sizes. KRT should help FR by **removing work from FR's plate** (escape
fanout), **constraining FR's search** (recipe-derived inputs), and **cleaning up
after FR** (diagnosis + deterministic repair). Replacement is a *future,
conditional* outcome — not a near-term goal — and the gate that decides it is
empirical, not architectural.

What follows refines *which* of the four help-vectors actually move the
production needle, and pins down the replacement trigger more sharply than the
doc's "re-measure then decide."

---

## 2. How each KRT improvement helps Freerouting

FR is a black box we can only feed (DSN inputs) and lock copper for. So every KRT
improvement helps FR through one of exactly two channels:

- **(I) Input channel** — KRT produces copper/constraints *before* FR runs; FR
  honors them via DSN `(locked yes)` + rules. Shrinks or shapes FR's problem.
- **(O) Output channel** — KRT operates *after* FR on the residual; FR's whole
  output is locked. Finishes or repairs what FR left.

| KRT item | Channel | What it does for FR | Leverage | Confidence |
|---|---|---|---|---|
| **K1 fanout-first** | I | Escapes fine-pitch QFN/BGA pads to locked inner-layer dogbones, so FR routes a *coarsened* board where pad-pitch is no longer the binding constraint | **Highest** | High — proven structural win (kit 121→184, `597d424`); attacks FR's measured weakness (fine-pitch escape) directly |
| **K2 recipe-aware steering** | I | Turns datasheet intent (keepout SW↔sensitive, hot-loop force-path, side/layer hints) into KRT guide-corridors + locked pre-route + keepout that FR then routes around | **High** | Med-high — the only path that makes FR honor full intent (DSN exposes only a generic subset); also the missing stage-1↔stage-4 link |
| **K3 diagnose→placement loop** | O→placement | Classifies FR residuals placement-bound vs congestion in 1–2 s and feeds the offending refs back to the placer | **High (structural)** | High mechanism / Med payoff — closes the 3↔4 seam (the pipeline P0); value is *pipeline automation*, not raw completion |
| **K4 de-loop / via-defect repair** | O | Removes self-intersections and the `/MA9`-over-VCC via defect → takes residual DRC to 0 | Medium | High — deterministic, contained, low risk |
| **K5 same-net-via-aware reconnect** | O | Lets shove-lite's DRC-gate rejections become acceptances on the residual | Low–Med | Med — narrow win condition (shove verdict) |
| **K6 negotiated-congestion global planner** | (replacement) | A second routing model (PathFinder-style capacity grid) that could make KRT a credible *full-board* router | Conditional / Large | Low now — the only true FR-replacement path, but current evidence says it won't help until K1 lands |

### Reading the table
- **K1 is the keystone.** It is the only item that changes the *nature* of the
  problem FR sees, and it is the one with a measured structural win. Everything
  else is amplitude; K1 is a phase change. It is correctly the doc's "single
  highest-leverage KRT change."
- **K2 and K3 are the integration payoff.** Their value is not "route more nets"
  — it's "make the four pipeline stages behave as one pipeline." K2 connects
  stage-1 intent to stage-4 copper; K3 connects stage-4 residuals back to
  stage-3 placement. Both are *cooperative-by-construction* and do not require
  KRT to beat FR at anything.
- **K4/K5 are polish**, correctly Tier-2. They make the cooperative output
  *shippable* (0 DRC) rather than *better*.
- **K6 is the bet**, correctly Tier-3 and deferred. See §4.

---

## 3. Visual artifacts (the measured head-to-head + KRT's edge)

Rendered with `renders/router_comparison-2026-06-20/plot_board.py` (self-contained
s-expr → matplotlib; draws Edge.Cuts, copper segments per layer, vias, pads, and
zone/plane fills). Two stories:

### 3a. Full-board head-to-head — FR wins (`bq_*.png`)
Same unrouted **bq25622** (4-layer) routed by each engine:

| File | Result |
|---|---|
| `bq_1_unrouted.png` | start: pads only, no copper |
| `bq_2_freerouting.png` | FR: connectivity carried by the **In2.Cu plane flood** + a few tracks; thermal-relief halos around pads; canonical clean route = **1 unrouted / 0 DRC** |
| `bq_3_krt.png` | KRT: lays down far **more visible track** but **fails 10 nets** and is not plane-aware here |

The renders make the verdict legible: FR's strength is *plane-aware whole-board
completion* — it solves connectivity with copper pours and minimal track. KRT is
*track-centric* and, run as a full-board router, leaves a large residual. This is
exactly why "KRT does more visible work" must not be misread as "KRT did better."

### 3b. KRT's actual edge — fanout + dense routing (`krt_*.png`)
**interf_u** through KRT's own pipeline:

| File | Result |
|---|---|
| `krt_1_unrouted.png` | start |
| `krt_2_fanout.png` | KRT **dogbone fanout pre-pass**: short F.Cu/B.Cu escape stubs off every fine-pitch QFN pad — *this is the K1 mechanism* |
| `krt_3_routed.png` | KRT fully routes the fixture (2033 segments / 127 vias) |

`krt_2_fanout.png` is the single most important picture in the set: it shows the
copper KRT would hand to FR as locked obstacles under K1. The escape stubs are
the "pad-pitch constraint removal" the whole strategy hinges on.

> Reproduction note: the bundled FR board is the 2026-06-09 scratch baseline; a
> fresh `kicad-cli drc` on it reports 3 DRC / 17 unconnected (it predates a
> zone-refill and isn't the canonical clean artifact). The **direction**
> reproduces robustly (FR 3/17 vs KRT 40/26 on an identical fresh pass; KRT's own
> JSON: 10 nets failed). The authoritative head-to-head remains the doc's
> session-measured **FR 1/0 vs KRT 4/11**.

---

## 4. When can KRT start to *replace* Freerouting?

The doc says "re-measure at fine rules, then decide." That is right but
under-specified. Replacement is justified only when **all** of a small set of
conditions hold. State them as a gate:

### The replacement gate (KRT-as-full-board-router)
KRT replaces FR **only if, after K1 lands:**

1. **Residuals become congestion-bound, not pad-bound.** Re-measure completion on
   bq25622 + corpus at **fine 0.15/0.15** rules. If the remaining FR failures are
   *track-congestion* (movable copper), a global planner (K6) can attack them. If
   they're still *pad/structural*, no router — KRT or FR — helps, and replacement
   is pointless. **This is the primary gate and it is empirical.**
2. **K6 (negotiated-congestion global planner) demonstrably beats FR** on those
   now-congestion-bound boards, on the full `route → check_drc →
   check_connected → check_orphan_stubs` loop — not a targeted metric.
3. **KRT becomes plane-aware for completion.** The bq render shows FR wins partly
   by *routing into planes*. A full-board KRT must treat pours as first-class
   routing resource (it already has plane-stitch/`route_planes`, but not as a
   completion strategy). Without this, KRT pays in track + vias what FR gets free
   from copper pours.
4. **Throughput stays acceptable.** KRT is 15–30× faster per net today, so this
   is not expected to bind — but K6's global solve must not erase that margin.

### The independent trigger (orthogonal to quality)
Replacement also becomes *attractive regardless of routing quality* if:

5. **The AGPL dependency becomes a distribution problem.** FR is copyleft; if
   SilkRoute needs to ship a closed or differently-licensed product, the
   MIT-licensed KRT is the only engine we can embed. This can flip the decision
   even at parity — and is the one reason to keep K6 warm rather than abandoned.

### Phasing — what "start to replace" looks like in practice
Replacement is **incremental, not a flag-day**, and K1/K2 already begin it:

- **Now → K1/K2/K3 land:** FR routes the bulk; KRT owns fanout + steering +
  diagnosis + repair. KRT is already replacing FR *for the escape sub-problem*
  (FR is weak there; KRT wins). This is partial replacement by capability.
- **After K1 re-measure (gate §4.1):** decide whether to fund K6. If residuals
  are pad-bound → **stay cooperative indefinitely**; K6 is shelved (kept only as
  AGPL insurance, §4.5). If congestion-bound → fund K6.
- **After K6 proves out (gate §4.2–4.4):** migrate net classes to KRT
  incrementally (e.g. KRT routes everything, FR as fallback for KRT's residual —
  the *inverse* of today's cooperative.py). Full replacement is the limit of that
  migration, not a discrete event.

### Bottom line on timing
KRT is **already replacing FR for fine-pitch escape today** (partial, by
capability). KRT becoming the **whole-board** router is gated on K1's
re-measurement first proving the residual failures are congestion-bound, then K6
beating FR on those boards, then KRT learning plane-completion. Realistic order:
**K1 → re-measure → (conditional) K6 → incremental net-class migration.** Absent
the AGPL trigger, if step-1 shows pad-bound residuals, the honest answer is
**"cooperative indefinitely; FR stays the production full-board router."**

---

## 5. Two small additions to the plan I'd recommend

1. **Make K1's re-measurement a standing benchmark, not a one-shot.** It is the
   single gate that governs the entire A-vs-B decision (and re-runs every time
   rules or fixtures change). Wire `route → check_drc → check_connected →
   check_orphan_stubs` at both fat and 0.15/0.15 rules into a committed
   benchmark script so the gate is reproducible, not a session memory. The
   `autorouter-bench` worktree is the natural home.
2. **Add a "plane-completion" line item to the K6 scope.** The bq render shows
   FR's full-board win is substantially a *plane* win. Any K6 that aspires to
   replace FR must score plane usage as a routing resource, or it will lose the
   completion comparison on every 4-layer board even when congestion is solved.
   This belongs in the K6 design now, before it's built.

---

## 6. Artifact index
```
renders/router_comparison-2026-06-20/
  plot_board.py            self-contained copper plotter (system python + matplotlib)
  bq_1_unrouted.png        bq25622 start
  bq_2_freerouting.png     FR result — plane-aware, ~complete   (the winner)
  bq_3_krt.png             KRT result — track-centric, 10 nets failed
  krt_1_unrouted.png       interf_u start
  krt_2_fanout.png         KRT dogbone fanout pre-pass  (the K1 mechanism)
  krt_3_routed.png         KRT fully routed (2033 seg / 127 via)
  *.svg                    kicad-cli SVG exports (same boards, browser-viewable)
```
Regenerate: `python3 plot_board.py <board.kicad_pcb> <out.png> "<title>"`.

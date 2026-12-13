# Phase 15 Slice 1 — routability proxy validation against the oracle

**Status: COMPLETE.** The empirical gate passed — the cross-net pad-proximity
family (`escape_mean_nearest` / `gap_min`) is a validated routability predictor;
RUDY and the hard-threshold terms are refuted. Branch
`phase-15-placement-routability`. Results + verdict below.

The Phase 15 goal is a placer objective that *predicts routability*, replacing
the bare HPWL tie-breaker. The kickoff
(`design/phase15_placement_for_routability_kickoff.md`) makes one rule
non-negotiable, carried from the schematic side where a position-only forward
proxy died at Spearman ρ=0.059: **a proxy is worthless unless it predicts the
place→route→DRC oracle.** So before writing any objective term, we measure which
candidate proxies actually correlate with routed outcomes. This slice is that
measurement.

## Deliverables in this slice

- `kicad_mcp/authoring/pcb/routability.py` — the candidate proxy library
  (pure, fast, route-free). Terms: `hpwl`, `area` (control), the cross-net
  **pad-gap** family (`gap_min`, `gap_pairs_below`, `gap_deficit_sum`,
  `gap_deficit_max`), the 2-layer **crossing** estimate (`cross_overlap_pairs`,
  `cross_overlap_area`), **RUDY** congestion (`rudy_peak/mean/p95/overflow`),
  and **pin-escape** congestion (`escape_blocked`, `escape_mean_nearest`).
- `kicad_mcp/tests/test_board_routability.py` — fast unit tests pinning the
  filtering/aggregation logic of every term.
- `kicad_mcp/scratch/route_corpus.py` — the fixture corpus + deterministic
  placement-population generator + emit/route-stats helpers.
- `kicad_mcp/scratch/route_corr.py` — the correlation harness (route ×K, median,
  Spearman ρ pooled + per-fixture).

Nothing here is wired into the placer yet — by design. The placer objective
changes only *after* the winning terms are identified.

## Methodology

### Corpus (route-free fixtures that actually stress routing)
14c found buck/dense always route clean on these small SMD boards, so the corpus
adds fixtures built to *fail* under compression:

- **buck** — 8 parts, the easy 14c baseline (routes planar, 0 vias).
- **dense** — 13 parts, two IC clusters + decouplers (14c).
- **crossbar** — two rows of 6 parts with a full-reversal "shuffle" net set
  (signal *i* wires top *i* → bottom *7−i*), so every signal pair must cross. On
  2 layers each crossing forces a via and the centre channel congests — the
  fixture most likely to drop nets when compressed.
- **crossbar4** — identical topology on 4 layers (vias cheap) — a negative
  control: proxies that predict 2-layer failure should predict *less* here.
- **bus** — three IC clusters sharing a 4-bit bus threaded across all three —
  the multi-cluster board the kickoff calls for.

### Placement population (the compaction axis)
For each fixture, `gen_population` produces N deterministic placements:
member 0 is the bare cascade; members 1..N−1 scale the interior parts about
their centroid by a swept factor `s ∈ [s_min, s_max]` (s<1 compresses → tight
channels, s>1 spreads), add seeded jitter + occasional rotation, then **legalize
against the bare courtyard** (physical non-overlap only — so compressed members
keep genuinely tight routing channels) and grid-snap. The study uses
`s ∈ [0.35, 1.4]` so each fixture's tightest members enter the failure regime.

### Oracle (ground truth)
Each member is emitted (`build_pcb(place_board=False)` with the member's poses
injected + a matching `.kicad_pro` carrying the fab net classes) and routed
through Freerouting **×K=3** (non-deterministic → median). Routed outcomes:
`clearance`, `unconnected`, `dirty` (= clearance+unconnected), `drc_total`,
`via_count`, `routed_length_mm`, and `route_failed_frac`.

### The gate
Spearman ρ between every proxy term and every routed outcome, pooled across all
fixtures and per-fixture. A term earns a place in `routability_cost` only if it
predicts the **failure axis** (`dirty` / `via_count` / `route_failed_frac`) —
*not* merely `routed_length`, which HPWL/area predict trivially and which 14c
proved is the treacherous compaction signal.

## Variance probe (pre-study sanity, K=1, n=10) — recorded for the record

Confirmed the oracle moves on the new fixtures before committing to the full run:

- **crossbar**: the tightest member (scale 0.50, min cross-net pad gap
  **1.105 mm**) dropped **3 nets unconnected**; every looser member routed fully
  connected. Tight pad gap → routing failure, reproduced.
- **bus**: the tightest member (gap **0.979 mm**) dropped 1 net; a wildly-spread
  member showed a lone 3-clearance that the K=1 probe can't denoise — motivating
  K=3 median for the real study.

## Results

Study run: 5 fixtures × 16 placements × K=3 routes = 80 members (240 routes).
Raw data: `exp_results/phase15_proxy_data.jsonl`; full ρ tables (pooled +
per-fixture): `exp_results/phase15_proxy_corr.txt`. `route_failed_frac` was 0
everywhere — Freerouting always imports a partial SES, so "failure" shows up as
unconnected nets inside `dirty`, not as a total route failure.

**Pooled Spearman ρ (n=80), sorted by |ρ| vs the failure axis `dirty`:**

| proxy | ρ vs `dirty` | ρ vs `via_count` | ρ vs `routed_length` |
|---|---:|---:|---:|
| `gap_min`             | **−0.58** | +0.15 | +0.49 |
| `escape_mean_nearest` | **−0.56** | +0.00 | +0.46 |
| `area`                | −0.48 | −0.01 | +0.45 |
| `rudy_peak`           | +0.35 | +0.06 | +0.03 |
| `hpwl`                | −0.32 | +0.52 | **+0.71** |
| `cross_overlap_pairs` | +0.24 | +0.25 | +0.11 |
| `rudy_mean`           | +0.10 | +0.50 | +0.59 |
| `gap_pairs_below` / `gap_deficit_*` / `escape_blocked` | +0.19 | −0.14 | −0.02 |

**Per-fixture consistency — ρ(proxy, `dirty`) — the anti-Simpson check:**

| proxy | buck | bus | crossbar | crossbar4 | dense | pooled |
|---|---:|---:|---:|---:|---:|---:|
| `escape_mean_nearest` | −0.57 | −0.50 | −0.59 | −0.76 | −0.56 | −0.56 |
| `gap_min`             | −0.46 | −0.32 | −0.61 | −0.76 | −0.69 | −0.58 |
| `hpwl`                | −0.22 | −0.47 | −0.57 | −0.76 | −0.45 | −0.32 |
| `area`                | −0.49 | −0.46 | −0.57 | −0.76 | −0.38 | −0.48 |
| `rudy_peak`           | −0.12 | +0.03 | **+0.54** | **+0.76** | +0.11 | +0.35 |
| `rudy_overflow`       | −0.28 | −0.42 | **+0.43** | **+0.65** | −0.19 | +0.16 |

## Verdict — gate PASSED: the cross-net pad-proximity family is validated

**Promote (predicts the failure axis, robustly):**
- **`escape_mean_nearest`** (mean nearest cross-net pad distance over all pads) —
  ρ vs `dirty` is negative on *all five* fixtures, tight band [−0.50, −0.76], the
  steadiest of every term. The smooth continuous routability signal.
- **`gap_min`** (tightest cross-net pad gap — the 14c guard) — also negative on
  all five [−0.32, −0.76]; the physically-interpretable worst-case channel.

These are the same physical signal (how close do pads of *different* nets come),
which 14c already fingered as "the predictor." ρ ≈ −0.56/−0.58 is an order of
magnitude past the ρ=0.059 that killed the schematic forward proxy
(`project_sch_gd_R1_nogo_20260530`). **We have validated terms — Phase 15 can
build a real objective**, unlike R1 which had to stop.

**HPWL is treacherous, now quantified:** ρ(hpwl, `routed_length`) = **+0.71**
(pooled; +0.80…+0.99 per fixture) — HPWL nails wire *length*. But ρ(hpwl,
`dirty`) = −0.32 — a *weaker* failure predictor than gap/escape/area. Minimising
HPWL optimises length, **not** routability — exactly the 14c trap, measured. So
HPWL stays only as a **demoted** secondary (length) term; the pad-gap family
supplies the anti-compaction routability force HPWL lacks (the force 14c had to
bolt on as a `_min_cross_net_pad_gap` guard floor).

**Refuted — do NOT build these into the objective:**
- **RUDY congestion** (`rudy_peak/overflow/p95/mean`) — the kickoff's headline
  candidate ("most likely to correlate"). ρ vs `dirty` **flips sign** across
  fixtures (−0.12 buck → +0.76 crossbar4): it only tracks failure where
  congestion is *literal crossing* (the crossbar fixtures), and is ~0 or
  wrong-signed on buck/bus/dense. The pooled +0.35 is a fixture-mix artifact.
  On small SMD boards the bbox wire-smear doesn't capture the pad-level channel
  starvation that actually drops nets — the pad-gap distance does.
- **Hard-threshold pad-gap terms** (`gap_pairs_below`, `gap_deficit_*`,
  `escape_blocked`, all hinged at the 0.5 mm trace channel) — **inert**: bare
  courtyards keep cross-net pads ≳0.7 mm apart, so nothing ever crosses the
  0.5 mm threshold → the terms are near-constant → noise (ρ≈+0.19, carried by a
  couple of dense outliers). **The objective must use the *continuous* gap /
  escape distance with a soft comfort target well above the trace width, not a
  channel-width hinge.**
- **2-layer crossing estimate** (`cross_overlap_*`) — inconsistent and often
  constant (on the crossbar fixtures the net bboxes overlap regardless of
  compaction → no variance → nan).

## What this means for the objective (next slice)

`routability_cost ≈ w_route · escape_term(escape_mean_nearest, gap_min) +
w_len · hpwl`, where:
- `escape_term` **rewards larger** cross-net pad proximity up to a **soft comfort
  target** (≈ the cascade's typical gap, ~2–3 mm) and **saturates** beyond it —
  so it supplies anti-compaction force without spreading the board to infinity
  (the mirror failure of HPWL's collapse).
- `hpwl` stays, **demoted**, as the length term (validated: it predicts length),
  balancing the escape term so the optimum is "spread enough to route, tight
  enough to stay short."
- The `(lex_tuple, …)` HARD tiers (overlap / off-board / keepout) stay on top.
- RUDY and the threshold terms are **dropped**.

Then re-measure against the oracle (the kickoff's part-2 acceptance: does the new
placer route *cleaner / shorter / fewer-vias* than the cascade across runs?)
before shipping. Default-off byte-identical, deterministic, render+eyeball.

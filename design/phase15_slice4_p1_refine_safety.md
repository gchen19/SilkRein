# Phase 15 Slice 4 P1 — making the routability refine safe on large boards

**Status: P1 COMPLETE (opt-in, oracle-validated).** Branch
`phase-15-placement-routability`. Fixes the slice-3 P1 failure (47-part mcu
subset routed **dirty 0→108** under `refine_objective="routability"`) and, as a
bonus, slice-2's honest limitation (dense cascade-seed refine **0→1**).

**The fix is a comfort gate (don't compact a board that already routes). The
ρ-gated channel-congestion term the kickoff asked for was built, passed its gate,
and was then REFUTED by the decisive oracle test — a clean negative result.**

## The failure, precisely

`cascade+routref` on the mcu subset compacts hpwl 1396→1251 (−10 %) while
`escape_deficit(2 mm)` stays **0** and min cross-net pad gap stays **2.98 mm** —
both slice-1/slice-2 guards pinned — yet the routed result goes from clean to
**dirty 108** (the router drops ~108 connections). `refine_w_len=0` ⇒ no moves ⇒
the demoted wirelength term is the sole driver. So the compaction packs the board
in a way *neither* the min-gap floor *nor* the 2 mm escape target can see, and it
kills routing. The cascade is the 14c routing-channel-packed baseline; the
refine's ±0.5 mm shifts erode that **channel structure** even while keeping pad
gaps fine.

## P1-proper attempt: a ρ-gated channel-congestion term — and why it failed

### The acid test the kickoff implies
The two real mcu placements routed here — cascade (**dirty 0**) and the
wirelength-compacted refine (**dirty 108**) — have **identical** `gap_min` (2.98)
and `escape_deficit(2)` (0). A congestion proxy that's going to fix the refine
must rank the compacted board more congested. Measured on that pair:

| term | cascade (0) | compacted (108) | separates? |
|---|---:|---:|:--|
| `hpwl` | 1396.7 | 1251.3 | WRONG (lower) |
| `gap_min` / `escape_deficit(2)` | 2.98 / 0 | 2.98 / 0 | flat |
| **`escape_deficit(4)`** | **64.6** | **75.2** | **YES** |
| `escape_deficit(6)` | 293.0 | 282.6 | WRONG |
| `demand / free_area` | 0.88 | 0.82 | WRONG |
| `foreign_within(4 / 6 mm)` | 153 / 442 | 147 / 422 | WRONG |
| channel-RUDY overflow / peak | 571 / 78 | 512 / 68 | WRONG |

Only `escape_deficit(4)` (crowding in the **2–4 mm channel band just above the
min-gap floor**) separated the pair. A *channel-width-aware* RUDY — RUDY with each
cell's capacity reduced by its courtyard occupancy, the kickoff's "honest
congestion" idea — went the **wrong way**, like plain RUDY in slice 1.

### The ρ gate (free — re-score the slice-1 oracle data)
`gen_population` is deterministic, so the 80 slice-1 members can be re-scored with
new terms and correlated against the *stored* routed `dirty`. `escape_deficit(4)`:
ρ = **+0.60** pooled, same-sign on all five fixtures [+0.48 … +0.76];
`demand/free_area` (+0.07) and channel-RUDY (+0.26) **sign-flip** — refuted. The
discriminating target band is **[3.5, 4.5]** (blind below 3, flips above 5); 4.0
is centred. So `escape_deficit(4)` passed **both** gates.

### The guard, and the decisive oracle that killed it
Implemented as a no-rise ceiling: a length move is accepted only if it doesn't
raise `escape_deficit(4)` above the cascade seed's. In-process it looked perfect —
it *allowed* crossbar's reshuffle (escape_deficit(4) drops) and *blocked*
mcu/dense's cram (rises). Oracle (route ×3 median, cascade vs guarded routref):

| fixture | cascade | guarded routref | verdict |
|---|---|---|:--|
| crossbar (13) | 0 / 2 / 170 | **0 / 0 / 63** | guard preserves the win |
| dense (13) | 0 / 2 / 154 | **0 / 2 / 147** | guard keeps it clean (fixes 0→1) |
| **mcu (47)** | **0** / 100 / 2112 | **108** / 54 / 1229 | **guard FAILS** |

The guarded mcu board keeps `escape_deficit(4)` = 63.0 ≤ the cascade's 64.6 — the
invariant *held* — and **still routes dirty 108**. So `escape_deficit(4)`
*correlated* with the failure on the 2-point acid test but is **not causal**: on
the large board, compaction that respects the channel ceiling still erodes the
cascade's channel topology and breaks routing. The guard works on the 13-part
boards (where small boards route clean almost regardless) and fails on the
47-part one — i.e. it does not deliver the one thing P1 needs. **Refuted, like
RUDY: a route-free pad proxy that passes ρ but not the oracle.**

**Conclusion: the large-board refine failure is structural (channel-topology
erosion), and none of the route-free proxies tested — RUDY, channel-RUDY,
demand-density, foreign-within, escape_deficit(4) — prevent it even when they
correlate.** Don't chase a congestion proxy for this.

## What ships: the comfort gate

The routability objective's job is *routability*, not length. A comfortable
cascade (`escape_deficit(2) ≈ 0`) already routes (it's the 14c channel-packed
baseline), so the escape term has no gradient and `w_len·hpwl` can only compact —
pure downside. So **when the seed's `escape_deficit(2) ≤ refine_comfort_eps`,
`w_len` is forced to 0**: the routability refine makes no length moves and leaves
the clean cascade untouched. Crowded seeds (`escape_deficit(2) ≫ 0` — the slice-2
recovery regime, measured 7…16) keep the demoted `w_len`, so that proven path is
**byte-identical**.

Oracle-validated:

| board | before (routref) | after (comfort-gated routref) |
|---|---|---|
| **mcu (47)** | dirty **108** | == cascade ⇒ dirty **0** |
| dense (13) | dirty 1 (slice-2 limitation) | == cascade ⇒ dirty **0** |
| crossbar/bus/buck | clean | == cascade ⇒ clean |
| crowded-seed recovery | (slice-2 win) | **byte-identical** (w_len kept) |

The one cost: small comfortable boards no longer get the routability refine's
*length* compaction (crossbar stays 0/2/170 instead of the channel-guard's
0/0/63). They stay **clean** — only foregone length, which is what
`refine_objective="hpwl"` is for. Conservative and safe is the right default for a
routability objective. (`hpwl` is the raw 14c length lever and is untouched — it
carries the same large-board landmine, pre-existing and out of P1 scope.)

## What shipped (code)

- `board_placer.py`: `BoardPlacerConfig.refine_comfort_eps = 1e-6`; `_refine`
  computes the seed's `escape_deficit(refine_target_mm)` once and passes
  `w_len=0` to `_refine_once`/`_objective_key` when comfortable. Scoped to
  `refine_objective="routability"`; default path byte-identical (canary green).
- `tests/test_board_placer.py`:
  `test_routability_refine_comfort_gate_skips_length_compaction`.
- Scratch (gitignored): `_p1_mcu_oracle.py` (regression + w_len=0 confirm),
  `_cong_probe.py` (acid test + candidate terms), `_cong_corr.py` (corpus ρ
  re-score), `_p1b_guard_oracle.py` (the guard's refuting oracle).

## Next (P2, deferred — characterised + oracle-diagnosed, ready to implement)

The global placer (`force_directed`) still over-compacts at ~47 parts (slice-3
P2): on the mcu subset it finds a **−64 %** hpwl arrangement (505 vs 1396) but
`gap_min` collapses to 0.36 with 4 courtyard overlaps, and slice-3's
global+routref routed **dirty 118**.

**P2 is viable, and the oracle confirms the fix axis.** Spreading the FD
relaxation (`fd_clearance_mm=3, fd_repel=1`) on the mcu subset (route ×3 median):

| mcu config | dirty | via | len | hpwl | gap_min | ovl |
|---|---:|---:|---:|---:|---:|---:|
| cascade | 0 | 100 | 2112 | 1396.7 | 2.98 | 0 |
| **global spread** (no refine) | **1** | 81 | **1476** (−30 %) | 800.9 | 1.66 | 0 |
| global spread + routability-refine | 2 | 71 | 1356 (−36 %) | 647.0 | 1.98 | 0 |

Just spreading the global placement takes the route from slice-3's **dirty 118 →
dirty 1** at **−30 % length** vs the cascade. The over-compaction *was* the whole
problem; clearance is the lever. (The routability-refine then compacts further —
shorter, but +1 dirty: the same length-erosion, on a *crowded* global seed where
the slice-4 comfort gate doesn't fire. The cleanest is plain global-spread; the
global+refine pairing needs the refine tuned gentler at scale.)

**But a flat `fd_clearance_mm=3` is wrong — it over-spreads small boards** (in-
process: crossbar hpwl 39→102 (+160 %), buck 43→63, dense 77→122), discarding the
slice-3 small-board wins. Clearance must be **adaptive**, not constant. Cleanest
principled form is **self-tuning** (no fitted constant): escalate the FD clearance
band until the relaxation reaches **0 courtyard overlaps** — small boards already
have 0 at the default ⇒ keep their tight win; mcu escalates 4→0 at clearance≈3 ⇒
comfortable. Spring normalisation (bound a part's total attract by its net count)
is a weaker lever: mcu's *mean* degree (3.49) is not unusual vs bus (3.80); the
collapse is driven by max-degree hubs (mcu 31 vs bus 8) + the accumulated spring
*count*, which clearance counters directly.

**To ship P2:** opt-in adaptive clearance (`fd_adaptive`, default off ⇒
byte-identical); in-process bar (0 overlaps + `gap_min` ≥ comfort on
buck/dense/crossbar/bus **and** mcu, small boards unescalated); then oracle-confirm
mcu global-adaptive routes clean and small boards keep the slice-3 win. Harness +
calibration: `scratch/_p2_diag.py`. See `design/phase15_slice3_global_placer.md`.

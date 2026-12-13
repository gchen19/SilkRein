# SR-1013 — pack-order sweep: measured, and why the default did NOT move

**Date:** 2026-08-21 · **Issue:** SR-1013 · **Epic:** SR-1009

## What was swept

`_pack_cluster` shelf-packs each cluster's parts in a fixed sequence:

```python
order = sorted(refs, key=lambda r: (-2 * half[r][1], r))   # tallest first
```

First-fit-decreasing-**height** — a classic packing heuristic, chosen for
*packing density* and never swept for *wirelength*. [PCBAgent (ASP-DAC
'25)](https://dl.acm.org/doi/10.1145/3658617.3697736) Table 4 varies only this
sequence, holding the algorithm fixed, and reports **~30 % HPWL** between the
best and worst key. This lane asked whether that transfers.

`pack_order` now selects the key: `height` (default) · `area` · `width` ·
`nets` · `area_nets`. Default is byte-identical (A/B'd against pristine HEAD
across all 7 corpus boards).

## Result 1 — the corpus sweep looked like a default flip

HPWL, 7 hand-authored corpus boards:

| board | height | area | **width** | nets | area_nets |
|---|---|---|---|---|---|
| tps61235 | 59.24 | 59.24 | **47.36** (−20.0 %) | 59.24 | 59.24 |
| tps25810 | 85.78 | 85.78 | **65.87** (−23.2 %) | 85.78 | 85.78 |
| bq25622 | 160.77 | 160.77 | **137.48** (−14.5 %) | 160.77 | 160.77 |
| max38641 | 52.09 | 52.09 | **41.26** (−20.8 %) | 52.09 | 52.09 |
| ams1117 | 26.57 | — | tie | — | — |
| lm2662 | 29.24 | — | tie | — | — |
| lmr33630 | 67.49 | — | tie | — | — |
| **TOTAL** | **481.19** | 481.19 | **415.28** | 481.19 | 481.19 |

4 wins of 14.5–23.2 %, 3 ties, **no losses**, every board clean on all four hard
tiers. On this evidence alone, `width` is the obvious new default.

**It would have been the wrong call.**

## Result 2 — the frontier sweep refuted it

The same sweep over the *gallery* boards — the frontier set the kickoffs name as
where the auto-vs-hand gap concentrates, and the set `fr_residual_count.py` can
actually route:

| board | height | width | |
|---|---|---|---|
| **tps59124** | 333.55 | **423.85** | **+27.1 % WORSE** |
| max38641 | 52.09 | **41.26** | −20.8 % |
| tlv70033, tps65263, lt3045, adp5052, tps546c23, stm32l451, tps22917, lt7826 | — | tie | — |

`width` is **board-dependent with both signs**, and its largest single effect is
a *regression* on a frontier board absent from the corpus. Sweeping only the
corpus would have shipped a default that badly hurts tps59124.

Same shape as the PR SR-297 lesson: a lever that looks uniformly good on the boards
you happened to measure.

## Result 3 — FR says the HPWL win does not translate

FR ×3 controlled-interleaved (arms alternate per round), `FANOUT=0`:

| board | height | width | verdict |
|---|---|---|---|
| max38641 | 0, 0, 0 unconnected | 0, 0, 0 unconnected | **FR-neutral** |

A **−20.8 % HPWL win bought zero routing improvement** — the board already routes
to floor 0 either way. This is the standing bar (#4) demonstrating itself: score
wins alone prove nothing. It is also a datapoint for SR-1012:
HPWL is a weak routability proxy, which is the whole reason that lane wants
NSLW/RUDY instead.

### tps59124 — UNRESOLVED, not "no effect"

The regression case has **no FR data**. All 6 A/B runs hit a 900 s cap and, because
the harness output was filtered to JSON lines, produced *nothing* to diagnose.

A later unfiltered probe established the board **does** route — it just needs far
longer:

```
{"board": "tps59124", "before": 50, "after": 6, "arm": "fr", "secs": 3039.5}
```

**~51 min per run** ⇒ a ×3 interleaved A/B is ≈ 5 h. That is the outstanding work
to close the question. Do **not** read the +27.1 % HPWL as a routing regression
until it is run — max38641 just demonstrated the two can disagree completely.

Two process errors worth not repeating: the 900 s cap was picked without first
measuring the board's routing time, and filtering the harness to `grep '^{'` meant
the timeout left no diagnostic (`instrument_must_survive_the_failure`).

## Decision

**The default stays `height`.** `pack_order` ships as an opt-in knob,
default-OFF byte-identical.

The right home for it is the issue's own fallback (slice 4): a **candidate-diversity
dimension** for `place_best_by_*`, where the existing rules scorer — or SR-1012's
routability proxy — picks per board. A knob with wins *and* losses of this size is
exactly what a per-board selector is for; a uniformly-good knob would just be a
better constant. Wiring that is follow-up work, gated on SR-1012 so the selector has
a routability-aware key rather than an HPWL one.

## Reproduce

- corpus sweep: `scratchpad/sweep1013.py` → `sweep1013.json`
- gallery sweep: `scratchpad/sweep_gallery.py` → `sweep_gallery.json`
- byte-identity A/B: `scratchpad/bi1013.sh` (arms = parameterized vs pristine HEAD)
- FR A/B: `scratchpad/fr_ab_1013.sh` (per-round arm flip, `EXIT` trap restores)
- tps59124 probe: `scratchpad/tps59124_probe.sh`

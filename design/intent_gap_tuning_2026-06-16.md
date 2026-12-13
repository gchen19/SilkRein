# Tuning `intent_gap_mm` for tps25810 + bq25622

**2026-06-16.** The SR-65 selective-tightness knob (`intent_gap_mm`) loosens *only*
the high-Z taps (resistor/pullup roles) so the datasheet-faithful intent placement
routes to floor 0, while the inductor + hot-loop/decoupler caps stay tight. It was
tuned to 2.0 for `tps61235_2layer`; this records the sweep that tuned the other two
hand-authored corpora. Each row is a real Freerouting route (FR 2.2.4 + JDK 25)
through the recipe flow (`m5_routability`): m5 = unconnected + DRC errors, **0 =
floor 0**. M1 = pose vs the GOOD board (lower better), M2 = tightness (lower =
tighter). Repro: `scratch/_tune_intent_gap_20260616.py`.

## tps25810 — WIRED at `intent_gap_mm = 0.5`

| mode | m5 (unc+drc) | M1 | M2 |
|---|---|---|---|
| D1 baseline (no intent) | **0** (0+0) | 1.52 | 4.09 |
| intent, tight | 1 (0+1) | 0.92 | 4.21 |
| **intent, gap 0.5** | **0** (0+0) | **1.06** | 4.81 |
| intent, gap 0.75 | 0 | 1.20 | 4.89 |
| intent, gap 1.0 | 0 | 1.23 | 4.89 |
| intent, gap 1.5 / 2.0 | 0 | 1.36 / 1.59 | 5.13 / 5.61 |

Fully-tight intent leaves **1 clearance DRC**; **0.5 is the smallest gap that
clears it** and routes to floor 0, with the **best pose** (M1 1.06 vs D1's 1.52 —
a real datasheet-fidelity win) and the least looseness among the floor-0 gaps.
Larger gaps only spread the taps further (worse M1 *and* M2).

**Trade (accepted, user-confirmed):** M2 is looser than D1 (4.81 vs 4.09). This is
the known tps25810 shape — a splayed, *no-column* board whose two bulk caps the
radial intent floor can't tuck against the tall IC the way the hand does (it is
deliberately excluded from the suite's `_M2_WINS`). The datasheet-pose win (M1) is
the point; the board still routes floor 0 and is DRC-clean. Shipped:
`tps25810.json` gains `intent_ref: "tps25810"` + `intent_gap_mm: 0.5`. The D2
between-pins / T1 pin-local FEATURE tests opt out of intent via `_d1_recipe()`
(intent overrides those anchors), mirroring the tps61235 wiring.

> **UPDATE 2026-06-16 — the bq route-flow block was a recipe bug, now fixed.**
> The numbers below were taken with the *broken* `bq25622.json` (a full-board SYS
> plane on F.Cu walling the IC pad ring + SW poured on a nonexistent In3.Cu).
> Porting the validated golden pour strategy drops the **D1 baseline from 34 → 4
> unconnected** (m5 40 → 10). bq still does not reach floor 0 (its 4-layer optimum
> is ~floor 1–4, not 0), so it stays out of `_M5_WIRED`. Full analysis +
> intent-at-fixed-pours sweep: `design/bq25622_route_flow_findings_2026-06-16.md`.

## bq25622 — NOT wired (numbers below are PRE-FIX; see the UPDATE above)

| mode | m5 | unconnected | drc | M1 | M2 |
|---|---|---|---|---|---|
| D1 baseline | 40 | 34 | 6 | 2.92 | 2.64 |
| intent, tight | 40 | 37 | 3 | 1.45 | 2.24 |
| intent, gap 1.0 | 38 | 35 | 3 | 1.39 | 2.33 |
| intent, gap 1.5 | 36 | 33 | 3 | 1.23 | 2.06 |
| intent, gap 2.0 | 36 | 33 | 3 | 1.25 | 2.15 |

**bq25622 does not route at any gap** — the D1 baseline *and* every intent gap
leave ~33–37 nets unconnected. This is **not a gap-tuning problem**: the
single-pass FR flow (`m5_routability`: SW/return-via escapes → FR 25 passes / 1
thread → local power pours → DRC) cannot connect this dense charger (BTST boot +
I²C SCL/SDA + many control nets + the SW/PMID/SYS/BAT power web) regardless of
placement. Notably **intent still improves the *placement*** (M1 2.92→1.39,
M2 2.64→2.06) — the routability ceiling is downstream of placement.

So `intent_gap_mm` is undefined for bq until the routing flow itself can reach
floor 0. **Deferred** (user decision): recipe left unwired; this needs a routing
investigation (layer count / escape strategy / FR pass budget or timeout / DSN), a
separate effort from placement tuning. See `LIMITATIONS.md` (Phase 19).

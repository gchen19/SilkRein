# `pack_order="power_flow"` is not routing-dominant — the default stays `height`

**SR-1154**, closing the item SR-1015 left open. Measured 2026-09-14 on
`main@d0660676`, KRT `krt_pin` (krt 0.18.2), one pre-route board per arm,
graded by `router_bench`'s own `grade()` so the numbers sit on the same
footing as the lane's records.

## Result

Residual after routing — `unconnected` / DRC errors / floor (their sum), each
DRC censused **by type** on the refilled board with the pre-route board's own
violations subtracted:

| board | `height` | `power_flow` | |
|---|---|---|---|
| tps59124 | 2 / 18 / **20** | 3 / 29 / **32** | power_flow **worse** |
| tps546c23 | 3 / 5 / **8** | 3 / 5 / **8** | tie |
| tps65263 | 4 / 16 / **20** | 4 / 11 / **15** | power_flow better |
| adp5052 | 3 / 14 / **17** | 2 / 12 / **14** | power_flow better |

The issue's acceptance is *"flip the default only if `power_flow` is no-worse
on all four and better on at least one"*. It is worse on tps59124, so the
**default stays `height`** and the lever stays opt-in. Two wins and a tie do
not buy the flip, by the rule the epic set before the measurement.

tps59124's loss is not a near-miss and not noise. It reproduces **exactly**
across three reps per arm (re-routing the same pre-route boards; `krt_pin` is
deterministic here — all three reps agree digit for digit):

```
height      unc 2  drc 18  floor 20     x3 identical
power_flow  unc 3  drc 29  floor 32     x3 identical
```

and the kinds it adds are the serious ones: `shorting_items` 2 → 3,
`hole_to_hole` 2 → 7, `clearance` 2 → 4.

## Why this was worth running

This is the third time the epic has measured it. `power_flow` shipped on a
**−35.3 % HPWL** win over 24 boards (21 wins / 3 ties / 0 losses) with a flat
rule-compliance gate, and SR-1012 had already refuted every route-free proxy, so
the router was the only oracle left. The inversion is sharper than "the win did
not transfer": tps59124 carried the **largest** HPWL win in SR-1015's table
(−30.0 %) and is the one board here where routing gets materially worse.

## The regime where it helps

Both wins are **multi-rail** parts — tps65263 (three independent output rails)
and adp5052 (four) — where ordering the pack by power flow groups each rail's
parts together. tps59124 is a single high-current rail with a wide inductor and
a large output bank, where the same ordering spreads the return path. That is a
hypothesis consistent with four boards, not a result: it wants the full
24-board set before anyone leans on it.

## Freerouting on tps65263 — the second oracle agrees

The 2026-09-06 decision asked for FR ×3 on tps65263 as well, that being the
board where SR-1457's review has KRT losing to FR and so where KRT's verdict is
least trustworthy. Run on the same two pre-route boards, FR 2.2.4, three reps:

| arm | unconnected | DRC | floor | route |
|---|---|---|---|---|
| `height` | 11 | 1 (`clearance`) | **12** | 60.0 / 52.8 / 50.9 s |
| `power_flow` | 10 | 1 (`clearance`) | **11** | 37.3 / 39.6 / 38.1 s |

Identical across all three reps on both arms. FR and KRT disagree on the
absolute residual for this board (12 vs 20, 11 vs 15 — the SR-1457 result), but
they agree on the **sign**: `power_flow` is the better placement here, and it
also routes ~28 % faster. That is the strongest evidence in the set for the lever
being real where it helps — and it changes nothing about the default, because
acceptance is decided on a different board.

## Method notes

- The bench **asserts first that the knob changed the board** (`pre_sha` differs
  per arm) before routing anything. `build_pre` goes through the recipe flow and
  `board_emit` applies the recipe's own overrides *on top of* a caller
  `placer=`, so a silently-overridden knob would route two identical boards and
  report a tie for the wrong reason. All four boards passed that check.
- KRT is the oracle per the 2026-09-06 decision on the issue (it routes in
  minutes where the filed FR ×3 bench is box-exclusive and multi-hour). The FR
  ×3 half was run too, and could not have changed the verdict either way:
  acceptance already fails on a different board.
- FR ran with no other Freerouting user on the box, checked through
  `freerouting_busy()` immediately before launch (SR-1611).
- `krt 0.18.2` is this checkout's submodule. The CI runner pins 0.22.0, and KRT
  gates are version-dependent — a re-run there may move the absolute residuals,
  though the arms would move together.
- Scripts: `kicad_mcp/scratchpad/1154/bench_1154.py` (build both arms + route)
  and `reps_1154.py` (re-route only, for reproducibility).

# P1 — decap fan-out validation at scale (2026-06-22)

Validates the default-on per-pin decap fan (`binder.py`, shipped `f1fede0`) across
the corpus, per the placement-lane kickoff §P1. **Result: the fan was over-firing
— inert-to-harmful on every genuine multi-power-pin board, beneficial only on the
synthetic MCU it was tuned on. Fixed by gating it on recipe intent (`side_hint`).**

## Method
- `_validate_decap_fan_p1_2026-06-22.py` — bind-time audit: for every (recipe,
  spec) pair in `tests/datasets/hand_authored_references/` (18 parts) + genuine
  boards, report which decouple groups fan (caps spread over >1 IC power pin) vs
  no-op, plus binder unresolved. Registers each part's vendored footprint.
- `_ab_decap_fan_route_p1_2026-06-22.py` — routability A/B: build each candidate
  on its default (poured) board AND deliberately-tight squares, fan ON (shipped)
  vs OFF (per-pin fan suppressed via a surgical `_net_pins_with_edges` patch =
  the pre-fan behaviour), then run the real KRT placement-bound probe on each.
  Honesty bar: measured on the poured board as it routes, never a bare build.

## What the audit + A/B found
The round-robin fan fired on 10 parts at bind time, but routing told the real
story:

| part      | fan fires on | A/B (default poured) | verdict |
|-----------|--------------|----------------------|---------|
| mcu_decoupling_congestion (synthetic) | +3V3 12 caps / 4 pins | clears 3→0 placement-bound | **HELPS** |
| tps65263 (triple buck) | "VIN" 9 caps / 3 pins | ON pb=2 vs OFF pb=0 | **HURTS** |
| tps7h4012 | PVIN 3 caps / 3 pins | ON pb=0 == OFF pb=0 | inert |
| lmr33630, lt8640(s), ltm4644, tps25810, tps546c25, tps56a37 | hinted VIN/INx | not congested on default board | inert |

The MCU is the *only* board the fan helps, and it is synthetic.

## Root cause
The fan is meant to spread ONE un-localized decouple group across a part's
symmetric power pins (MCU: a single `+3V3` spec, 12 caps, 4 QFN-corner VDD pins,
**no `side_hint`**). But every genuine recipe localizes its decaps with a
`side_hint` — and on a multi-channel regulator several distinct decouple specs
share one physical input net:

- **tps65263**: three decouple specs `PVIN1`/`PVIN2`/`PVIN3` (side_hint `E`/`W`/`S`),
  all resolving to net `VIN`. The fan round-robins channel-1's input caps onto
  channels 2/3's input pins and overrides each spec's `side_hint`, scattering the
  per-channel input decoupling → +2 placement-bound nets on the real route.

`side_hint` is the tell: of all parts where the fan fires, only the MCU fixture
has `side_hint = None`. Every real part already expressed per-edge/per-channel
intent the fan was steamrolling.

## Fix (`binder.py`)
Default-on fan now fires only for an **un-hinted** decouple spec:

```python
fan_default = c.role == "decouple" and c.side_hint is None
if (c.fan_across_pins or fan_default) and len(refs) > 1:
    ...
```

`fan_across_pins` stays an explicit opt-in that overrides the hint (a recipe
author who sets it wants the fan). A hinted decouple spec keeps its localized
anchor — recipe intent wins.

Note: lt8640/lt8640s show two caps on two pins for net VIN, but that is the
**split-rail partition** (two hinted `W`/`E` specs each taking one cap by
position — `binder.py` §"Split-rail partition"), not the round-robin fan; that
path is unchanged and byte-identical.

## Verification
- Bind audit after fix: round-robin fan fires only on the MCU.
- A/B after fix: tps65263 ON == OFF == un-fanned baseline (default pb 2→0; the
  regression is gone), inert at every board size.
- MCU guard `test_fan_across_pins_keeps_congested_mcu_routability_clean` still
  asserts 0 placement-bound → the fan still does its one real job.
- Suites green: layout_recipe_binder/compiler, side_fidelity, datasheet_intent,
  between_pins, coupling_split_acceptance, route_feedback (95 tests);
  placement_suite + bq25622/tps25810/adp5052 genuine + solar_charger regression.
- bq25622/tps61235/adp5052 stay byte-identical (single-pin decouple → fan never
  fired; the `side_hint` gate cannot change them).

## Takeaway
Reinforces the governing thesis from the kickoff — correct upstream placement is
the lever, but "spread the decaps" is not a free generalization: it is only right
for a symmetric, un-localized rail. The route-feedback loop remains the backstop;
the fan is now scoped to the one shape it helps and provably stops fighting
hand-tuned per-channel recipes.
```

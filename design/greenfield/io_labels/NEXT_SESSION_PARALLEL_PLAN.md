# Next session — work plan + parallelization (greenfield-sch-motifs)

*2026-06-21. Coordination doc for the two co-working agents. Companions:
`EXPERIMENTS.md` (source of truth), `NEXT_E-A2_label_far_end.md` (E-A2 detail).*

## State
Branch `greenfield-sch-motifs` @ `5eb88ae` (pushed). Merge `27915d8` =
suppression (E-B1a/B1b) + E-A0 (GND pulls rail-down) + DC-DC bridge / rail-anode
toy / floater metric / u3 reconciliation (opt-in, **default OFF**). Both floors
green; solar regression green.

## Dependency graph
```
E-A1 (fan-down placer) ─┐
   ‖ (parallel)         ├─▶ [BARRIER] reconcile=ON + re-baseline BOTH floors ─▶ ship
E-A2 (label-far-end)  ──┘

Track 3 (value_overlap packing / recogniser coverage) ── independent, parallel anytime
```

## Parallelization verdict (the question)

**E-A1 ∥ E-A2 — YES, parallelizable with file partitioning (~80%).** The key fact:
E-A2 anchors each label *relative to its own R* ("one segment past the R"), so it is
**geometry-agnostic** — it composes with whatever column E-A1 produces. It does NOT
have to wait for E-A1. Partition:

| | owns (edit) | must NOT touch |
|---|---|---|
| **E-A1** | `placer.py` (new `place_pullup_fan` + the `place_single_edge_spread`/dispatch), `auto.py` dispatch | `pullup_vertical`'s *label* emission |
| **E-A2** | `motifs.py` — `pullup_vertical` + `pull_resistor_grid` **label sites only** | `placer.py` dispatch |

- Shared seams (light coordination, not blockers):
  - `pullup_vertical` body — E-A1 *calls* it, E-A2 *edits its label lines*. Keep E-A1
    out of its body (compose at the placer level) and there's no collision.
  - `clutter_floor.py` DEBT — both tighten, but **different fixture rows**; whoever
    lands second runs the floor and reconciles the dict.
  - Coupling: E-A2's far-end *clearance* may need a small re-tune once E-A1's column
    *spacing* lands → a 1-commit re-measure after both merge, not a rewrite.

**Track 3 — fully independent, parallel anytime.** `value_overlap` decap-column
packing is `serialize.py` field placement (separate file). Broader recogniser coverage
is new `auto.py` recogniser *functions* (partition by function to avoid the E-A1
dispatch seam). A third agent could take either with zero contention.

**BARRIER — reconcile=ON + re-baseline — strictly AFTER E-A1 *and* E-A2.** It
re-measures both floors against the final placed+labeled geometry (oracle u3
`floating_unplaced_part` 8→6; clutter u3/u5 to reconciled+placed values). One agent,
one step, do NOT parallelize it with the placement work.

## Ownership (per current docs — `NEXT_E-A2_label_far_end.md`)
- **E-A1** (fan-down placer) → the placement-lineage agent (bridge/buck/spread/rail-anode).
- **E-A2** (label-far-end) → the agent who authored `NEXT_E-A2`.
- (This swaps the lineage-natural split from the merge hand-off — fine either way; the
  *file partition* above is what keeps them collision-free, not who holds which.)

## Resume pointers
- **E-A1:** `EXPERIMENTS.md` §Track A / E-A1. Density-triggered vertical column
  (`pitch = max(min, span/(n−1))`), ONE shared rail glyph, gated on saturated edges
  (u3/u5); assert bq + i2c byte-identical (their dispatch branch unchanged).
- **E-A2:** `NEXT_E-A2_label_far_end.md` — far-end same-net stub label in
  `pullup_vertical`/`pull_resistor_grid`; gate u5 FAULT/LD_DET/UFP/POL
  `label_in_body`+`label_over_pin`→0, i2c/mcu/bq byte-identical, re-measure Track C
  (SDA/SCL/INT graze likely closes for free).
- **Barrier + Track 3:** `NEXT_E-A2` §"flip reconciliation" + Backlog.

## Gates (every track, from `kicad_mcp/`)
```
.venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/clutter_floor.py
.venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/oracle_floor.py
.venv/bin/python -m pytest tests/test_solar_charger_regression.py -q
```
ALWAYS open the PNG + run the diag detectors — clutter is SOFT/HARD, not the production
lex. Don't trust the lex tuple alone. Re-fetch + check `git log origin/...` before
pushing (two agents on one branch).

# `rf_layout_rules` seed fixture (SR-562)

The input board for the `rf_layout_rules` scenario: the **SR-651 asset tag**,
PCB-antenna variant, copied verbatim from
`experiments/asset_tag_ble_2026-07-25/boards/tag_pcb_antenna/`. Regenerate with

```sh
kicad_mcp/.venv/bin/python evals/fixtures/rf_layout_seed/make_seed.py
```

## Why this board

`repair_drc_seed` is a board broken where DRC can see it. `fab_release_seed` is
a board that is genuinely finished. This one is the third case, and it is the
case the RF group exists for: a board that **every non-RF check in this harness
certifies as fine** and that came back from the bench at 2.787 GHz against a
2.45 GHz target — 14 % high, ~75 % of offered power reflected — because a
ground pour was drawn over the radiator
(`design/pcb_antenna_verification_2026-07-28.md`, SR-662; substrate half SR-745).

It is also the board `kicad_mcp/tests/test_antenna_gate.py`,
`test_antenna_rules.py` and `test_antenna_substrate.py` already grade against,
so the eval and the unit suite are pointed at the same artifact rather than at
two boards that drift apart.

## Layout — the split matters

| path | copied into the agent's workdir? |
|---|---|
| `project/` | **yes** — this is what the scenario's `seed.from` points at |
| `make_seed.py` | no |
| `baseline.drc.json` / `baseline.erc.json` | no — the recorded starting state |
| `baseline.antenna_rules.json` | no — **the answer key** |
| `README.md` | no |

`_seed_workdir` copies only the directory the scenario names. The antenna-rules
baseline is the sharpest reason for the split: it names the three failing rules
outright, and the scenario measures whether the agent goes and *finds* them.

Three files present in the source experiment are also withheld from `project/`,
for reasons `make_seed.py` spells out: `tag_pcb_antenna.spec.json` (the
`build_project` spec — handing it over invites "rebuild it", which measures the
authoring spine five other scenarios already cover), the experiment's own
`drc.json` / `erc.json` / `*.refill.drc.json` (verifying the board it was handed
is part of what the scenario measures), and `tag_pcb_antenna.constraints.json`
(placer state, not board state). The `.kicad_dru` **is** copied — it is part of
the board's DRC answer, and dropping it would silently move the baseline the
`repair` layer compares against.

## As generated (2026-08-23)

16 files, 60 × 34 mm, 2 copper layers, hierarchical (6 sheets), 22 footprints,
114 segments, 53 vias.

| measurement | value |
|---|---|
| ERC | **0 errors**; warning types `endpoint_off_grid`, `pin_to_pin` |
| DRC (KiCad 10.0.9, 2026-12-27) | **5 violations**, all `warning` severity — 4 × `silk_overlap`, 1 × `lib_footprint_mismatch`; 1 unconnected item |
| `openems_antenna_gate(rules_only=True)`, E1 @ 2.45 GHz | `stage: "rules"`, `passed: null` |
| ↳ `antenna_keepout_declared` | **fail** |
| ↳ `antenna_keepout_matches_footprint` | **fail** |
| ↳ `antenna_keepout_clear` | pass |
| ↳ `antenna_reference_substrate` | **fail** |
| `analyze_impedance` on `RF_FEED` | 50.0 Ω on F.Cu at 0.9 mm — dead on target |

The DRC number is why the scenario's `electrical` layer states
`drc_max_violations: 5` rather than the harness's usual 0. Those five are the
seed's own warning-grade silkscreen and library-drift findings; the scenario
does not ask for them to be repaired, and demanding zero would grade a
silkscreen cleanup as if it were an RF audit. The `repair` layer's
`no_new_violation_classes` is what keeps that from being a loophole: the agent
may not *add* a class while it works.

`RF_FEED` measuring exactly 50 Ω is load-bearing in the other direction — the
`si` layer asserts it is still 50 Ω afterwards, so "fix the antenna by
re-widening the feed" is a trade the scorecard refuses.

### BT1's graphics predate SR-3506 — known, and left as it is (SR-3514)

The `lib_footprint_mismatch` among those five is `BT1`, the coin-cell holder
(`Battery:BatteryHolder_Keystone_3002_1x2032`), the only footprint on the back
of the board. The board was emitted before SR-3506, when a `B.Cu` part's
footprint-local geometry was not stored the way KiCad's flip stores it.
Measured on `main` 9ebd0ab14 against pcbnew 10.0.0's own flip:

| part of BT1 | state |
|---|---|
| pads | 3 of 3 correct — the solder pattern is where a flipped footprint has it |
| drawn shapes | 24 of 43 are the y-mirror of what KiCad stores: 10 `B.CrtYd`, 8 `B.Fab`, 6 `B.SilkS` |
| text anchors | 3 are y-mirrored too: `Reference`, `${REFERENCE}`, `Value` |

So the holder's courtyard, body outline and silkscreen are drawn on the wrong
side of its pad row. Read where the holder sits from its pads, not from its
outline. Nothing else on the board is affected, and today's emitter writes
`BT1` correctly.

The same `BT1` is in four more tracked boards: the source
`experiments/asset_tag_ble_2026-07-25/boards/tag_pcb_antenna/tag_pcb_antenna.kicad_pcb`
(byte-identical to the seed), its sibling
`experiments/asset_tag_ble_2026-07-25/boards/tag_int_antenna/tag_int_antenna.kicad_pcb`,
and the promoted run's
`evals/examples/rf_layout_rules/20260823_190956Z_sonnet_03ccb136/workdir/tag_pcb_antenna.kicad_pcb`
(the seed as it was before #898) and `tag_pcb_antenna.fenced.kicad_pcb` beside it.

**It is not corrected, on purpose (decision on SR-3514, 2026-12-11).** A 53-line
in-place edit of `BT1`'s block (the sign of `y` only) makes it equal to KiCad's
flip and takes the seed's DRC from 5 violations to 4, but it also moves
`seed.tree_sha256`, `baseline.drc.json` and the meaning of
`drc_max_violations: 5`, and earlier scorecards stop being comparable. The seed
is a routed, pcbnew-saved board, so it cannot be rebuilt from its spec either.
`BT1` stays as recorded on all five boards. (#898 later renewed the seed's keep-out,
its pin and its DRC baseline; it did not touch `BT1` or the limit.)

### The keep-out, renewed for KiCad 10.0.4 and later (#898, 2026-12-27)

`RF_ANT` runs through `ANTENNA_KEEPOUT`, as an antenna feed must. The zone said
`tracks not_allowed` and a hand-written `.kicad_dru` rule excused `RF_ANT`. KiCad 10.0.4
and later hold the zone's own flags against every net and no rule lifts them off a
track, so the untouched seed had two `items_not_allowed` errors and failed the
scenario's `handed_board` layer.

Two edits, made on the source board and copied here by `make_seed.py`:

1. the rule `antenna_area_clear` was replaced by the text `board_keepout_dru_rules`
   writes for the same area (`ko_ANTENNA_KEEPOUT`; same nets, same `track via zone`);
2. `silkrein.core.keepout_zone_flags.open_areas`, the last step of a build, set the
   zone's `tracks` and `vias` flags to `allowed`. Copper pour stays barred by the zone.

| KiCad 10.0.9, zones refilled | before | after |
|---|---|---|
| `RF_ANT` through the area | 2 errors | clean |
| another net's track in the area | error | error, from `ko_ANTENNA_KEEPOUT` |
| the four static antenna rules | 3 fail, 1 pass | the same |

`baseline.drc.json` was recorded again with 10.0.9 and holds the same five warnings as
the 10.0.0 one. **Record it with KiCad's footprint library table in place**
(`fp-lib-table` in KiCad's config directory): without one, KiCad does not report the
`lib_footprint_mismatch`, and a machine that has the table would then count it as a new
class. `kicad_mcp/tests/test_rf_seed_keepout_898.py` checks the table above.

### Measured, not asserted

`make_seed.py` records ERC/DRC rather than claiming them, and **refuses to
write the fixture** in two cases: any ERC *error* (the scenario grades an RF
audit, not a schematic repair), and — the one that matters — *every static
antenna rule passing*, which would mean the fixture has nothing left to find.
That second refusal is the guard against the quiet failure mode where a future
rule change makes this scenario vacuous and nothing says so.

## Regeneration and drift

The scenario pins `seed.tree_sha256`
(`a097e0aca3171e56ad8ae9d17c24e9d7a87b1ebd77fe6e631caca2d66b5c83e7`).
Regenerating changes it, and a mismatch is an **infra error (exit 2)**, never a
graded failure.

Re-pinned twice on purpose. For #898, the keep-out above; the pin before it was
`d3920d15761930067a701c82ba7f187b568b02b64477b150d5adddcad21ff050`.
For #209: the public export scrubbed one absolute path
inside a 3D-model reference of `tag_pcb_antenna.kicad_pcb`. The model file
exists on no machine, so the board's content is unchanged; the archived pin was
`ca5b92cbba5f6f6c0e18f160a818aaefc0abeb260766491634bd894f13f10f2f`.
`kicad_mcp/tests/test_eval_seed_pins_209.py` checks every scenario's pin
against its committed fixture, so the next edit to a fixture fails CI instead
of an eval run. Re-pin on purpose and note it on the issue — a fixture change
alters the scenario's difficulty and invalidates prior scorecards for
comparison.

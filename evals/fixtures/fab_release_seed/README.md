# `fab_release_jlcpcb` seed fixture (SR-532)

The input board for the `fab_release_jlcpcb` scenario: the promoted opus ne555
PWM board, **unmodified** — routed, DRC-clean, ERC-clean. Regenerate with

```sh
kicad_mcp/.venv/bin/python evals/fixtures/fab_release_seed/make_seed.py
```

## Why a fixture for a board that isn't broken

The mirror image of `repair_drc_seed`. That one breaks the baseline on purpose;
this one exists so the agent's metered turns go into the **release** — export,
verify, quote — instead of into rebuilding a board that already passed. Without
the `seed` mechanism (SR-520) a fab scenario would have to open on an empty
workdir and spend ~40 turns re-deriving its input, which measures the authoring
spine the other six scenarios already cover.

## Layout — the split matters

| path | copied into the agent's workdir? |
|---|---|
| `project/` | **yes** — this is what the scenario's `seed.from` points at |
| `make_seed.py` | no |
| `baseline.drc.json` / `baseline.erc.json` | no — the recorded starting state |
| `README.md` | no |

`_seed_workdir` copies only the directory the scenario names. Handing the agent
a report that says "clean" would invite it to skip verifying the board it was
given, which is part of what the scenario measures.

## Base

`evals/examples/ne555_pwm_tht/20260724_180919Z_opus_05ab0e68/workdir` — copied
verbatim, `.kicad_pcb` / `.kicad_sch` / `.kicad_pro` /
`.kicad_mcp.lock.json`. The run's own reports and PNGs are excluded.

### Measured, not asserted

`make_seed.py` does not *claim* the board is shippable, it runs `kicad-cli` and
**refuses to write the fixture** if it is not: any DRC violation, any
unconnected item, or any ERC error is a non-zero exit. A fab-release scenario
seeded with a board that does not already pass is measuring repair, not
release. Per `evals/README.md`, `kicad-cli pcb drc` exits 0 even with
violations, so the script reads the JSON report and never the return code.

As generated (2026-07-25): **0 DRC violations, 0 unconnected items, 0 ERC
errors**, board 67.1 × 47.6 mm, 2 copper layers. Exported through
`export_fab_package` it yields 22 manifest entries — 13 gerbers, 3 drill, 1
pick-and-place, 2 BOM (raw + jlcpcb), 2 PDF, 1 STEP.

## What the fixture deliberately does *not* carry

No `LCSC` / `MPN` / `Manufacturer` symbol properties. The JLCPCB BOM variant's
vendor columns fill from those, so they ship blank unless the agent sources the
parts first — which is the point: `annotate_lcsc_part_numbers` is on the
scenario's target-tool list, and pre-filling it here would grade a fixture
rather than an agent. The L6 layer therefore asserts that the `jlcpcb` BOM
exists and carries data rows, **not** that its LCSC column is populated —
enforcing that would make the scenario unpassable on a box with no sourcing
backend configured (no DigiKey/Mouser keys, no JLC snapshot), which is an infra
property, not a model one.

## Regeneration and drift

The scenario pins `seed.tree_sha256`. Regenerating changes it, and a mismatch
is an **infra error (exit 2)**, never a graded failure. Re-pin on purpose and
note it on the issue — a fixture change alters the scenario's difficulty and
invalidates prior scorecards for comparison.

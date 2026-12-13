# Phase 11 test corpus — datasheet "Typical Application" → schematic template

Ground-truth test data for the LLM-driven extractor that converts a power
component's **Typical Application** circuit (the suggested external-component
schematic in the datasheet) into the Phase-4a `CircuitSpec` JSON that
`build_project()` consumes — see `design/phase_11.md` for the full scope.

## Why this corpus exists (and why it's not phase_10b)

The phase_10b corpus is a **package-diversity** corpus (DIP / TO / SOIC / BGA)
chosen to stress the *footprint / pinout* extractor. Phase 11 needs the
opposite axis: parts chosen for **rich, varied application circuits** — buck,
boost, buck-boost, LDO (fixed + adjustable), charge pump, charger, multi-rail
PMIC.

**Ground truth is the datasheet's own Typical-Application figure**, transcribed
by hand into `ground_truth.json` per part (M1, not yet present). We deliberately
do *not* use solar_charger as the oracle — that board carries intentional design
quirks that would poison the labels.

## Layout

```
phase_11/
  corpus.json                  index (slug, path, topology, tier, tags)
  README.md                    this file
  MANUAL_DROPS.md              parts with no URL resolver + the hints used
  <tier>/<slug>/
    meta.json                  part metadata + datasheet_url_hint
    datasheet.pdf              fetched datasheet
    ground_truth.json          hand-transcribed typical-app circuit (M1, TODO)
```

Tiers (difficulty gradient, mirrors phase_10b):

- **tier_a_canonical** — clean single figure, few passives. AMS1117-3.3,
  TLV70033, MCP73831, MT3608.
- **tier_b_switchers** — external compensation / boot / feedback divider.
  TPS54331, LMR33630, TPS61235P (exit-criterion part), TPS63020, LM317.
- **tier_c_hard** — dense, topology outliers, multi-circuit. LM2662
  (no-inductor charge pump), BQ24074 (power-path charger), TPS62840,
  TPS61088, TPS65263 (multi-figure PMIC → needs `application_hint`).

## Regenerating

```
.venv/bin/python scripts/scaffold_phase11_corpus.py            # fetch missing
.venv/bin/python scripts/scaffold_phase11_corpus.py --rewrite-meta
```

Idempotent — existing PDFs are kept. All 14 datasheets resolve via
`meta.json::datasheet_url_hint`; the 10 TI parts also resolve mechanically
through `kicad_mcp.datasheets.resolvers`. See MANUAL_DROPS.md for the
non-resolver vendors.

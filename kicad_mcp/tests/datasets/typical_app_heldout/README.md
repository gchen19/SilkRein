# Held-out Typical-Application fixtures (SR-3182)

Agent drafts. **Not a gate.**

Each `<slug>/` here is a Phase 4a `CircuitSpec` that
`scripts/gen_typical_app_fixtures.py` produced from a datasheet's Typical
Application figure: `extract_circuit` (11a) + `extract_pinout_table` (for the
pin-name -> number map) -> `circuit_to_spec` (11b) -> `build_project`. A spec
is written here only when the pipeline's own gates accepted it: zero ERC
errors, zero DRC errors, and a checked `netlist_partition` that is `ok` with
nothing `merged`. Rejects are listed with their stage and reason in
`generation_summary.json`.

Passing those gates does not make a circuit right. ERC/DRC-clean is not
legible, and a model can transcribe a figure wrongly and still build
something consistent. So:

* `provenance.json` carries `render_checked: false` on every new fixture.
* **No test may assert against a fixture until a human has run
  `render_schematic` on it, looked at the PNG (CLAUDE.md, authoring step 3:
  VIN at top, GND at bottom, no wires through bodies, power symbols on the
  right pins), compared it with the datasheet figure on the pages named in
  `figure_pages`, and set `render_checked: true` by hand.**
* The generator never overwrites a fixture whose `render_checked` is true.

## Files per fixture

| file | what |
|---|---|
| `spec.json` | the `CircuitSpec` fed to `build_project` |
| `extraction.json` | the raw circuit + pinout extractions it came from |
| `provenance.json` | datasheet path + sha256, figure pages, sliced pages, model id, extraction timestamp, gate results, 11b resolution report, tokens and cost, `render_checked` |

## Regenerating

Every run that calls a model costs money and needs the owner's yes.

```
# estimate only, calls nothing
.venv/bin/python scripts/gen_typical_app_fixtures.py --dry-run --model claude-opus-5-5
# live: refuses when the ceiling estimate is above --max-usd, or kicad-cli is missing
.venv/bin/python scripts/gen_typical_app_fixtures.py --model claude-opus-5-5 --max-usd 10
```

With no inputs it reads every PDF under `tests/datasets/`, de-duplicated by
sha256, skipping the phase_11 parts that already have hand ground truth
(`--include-phase11-gt` keeps them).

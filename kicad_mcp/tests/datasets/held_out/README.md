# Held-out schematic corpus (epic SR-188 / issue SR-190)

Specs reverse-engineered from real, routed `.kicad_pcb` boards by
`kicad_mcp.authoring.sch_gd.pcb_to_spec.extract_spec`. They exist to test the
sch_gd motif-solver's **generalization** to designs it has never seen — the
hand-authored corpus in `../hand_authored_references/` is all ≤30-part
fixtures; these go up to 160 parts / a 144-pin IC.

## HARD RULE — this is the TEST SET

**Never use a held-out fixture to tune a lever, pick a threshold, or record a
golden.** No `emit_golden`, no `selection_golden`, no score floor, no lever
trigger may reference anything under `held_out/`. The moment a fixture informs a
design decision it stops being held out and the generalization signal is gone.
Regression tests here may assert only *extraction* invariants (part/net counts)
and may *report* solver behavior — they must not gate it.

## Contents

One subdir per source board:

- `spec.json` — the extracted sch_gd spec (`_lib_symbols`, `board`, `parts`, `nets`).
- `provenance.json` — source path, origin, part/net/pinfunction counts, fidelity.
- `render/` — (optional) `.kicad_sch` + PNG from a validation run.
- `../SCORECARD.md` — build / ERC / netlist / diagnose results across all boards.

## Fidelity

- **full / partial** — the board carries `(pinfunction ...)` pin names, so ICs
  are emitted as custom `_lib_symbols` symbols with **real pin names** (VIN, SW,
  TDI…). Exercises pin-name legibility.
- **placement-only** — no pin names on the board; every multi-pin part is the
  accepted `Connector_Generic:Conn_01xNN` placeholder. Only placement / wiring
  legibility is exercised, not pin-name text.

Pad numbers are remapped to sequential `1..N` per part (real boards use `A7`,
`P`, `""`), which preserves the net partition exactly while giving the generic
connector placeholder valid numeric pins.

## Regenerate

From `kicad_mcp/` with the venv (requires the `references/KiCadRoutingTools`
submodule checked out):

    .venv/bin/python scripts/pcb_to_spec.py corpus                 # extract only
    .venv/bin/python scripts/pcb_to_spec.py corpus --validate --render --timeout 900

# Kickoff 7 — op-amp multi-gate V± fix (core authoring)

**Goal.** Multi-unit symbols (LM358 dual op-amp, etc.) drop their power pins. The schematic
emitter hard-codes `(unit 1)`, so a placed instance only renders gate-A's pins — V+/V− live
on the power unit (unit 3 in KiCad's LM358) and never get emitted → ERC `power_pin_not_driven`
+ a wrong netlist. Confirmed live.

**Confirmed location:** `kicad_mcp/kicad_mcp/authoring/sch/emit.py` — `emit_part_symbol`
(`emit.py:460`) hard-codes `(unit 1)` at `:535` (the symbol instance) and `:556` (the
lib_symbols pin instance). `Part` has **no `unit` field** today.

**Repro:** `experiments/greenfield_sch/build_opamp_real.py` (real LM358 via `(extends)`) —
the demo lands `(0,0,0,4)` but the V± pins are missing. `build_opamp.py` uses the
connector-stub (netlist-whole) — that's the workaround the gap forced.

## Branch / area
Branch off `greenfield-sch-motifs` (has BOTH `emit.py` and the `build_opamp_real` repro) —
or off `main` and cherry-pick the repro. `emit.py` is **not** touched by agents 1–3
(placer/motifs/serialize), so no collision with the greenfield placement work.

## Approach
1. Reproduce: build `build_opamp_real` (or a minimal LM358 spec), confirm V+/V− absent +
   ERC `power_pin_not_driven`.
2. Add `unit: int = 1` to `Part` (default 1 → existing single-unit parts unchanged).
3. Thread it through `emit_part_symbol` — emit `(unit <n>)` at both sites instead of `1`.
4. For a multi-unit part, the recogniser/builder must place the **power unit as its own
   symbol instance** sharing the same Reference (U1, unit 3) so V+/V− render and tie to the
   rails. (Decide: auto-place the power unit in the op-amp recogniser, or expose it in the
   spec.)
5. Re-run `build_opamp_real` → V± present, netlist-whole, ERC clean.

## CRITICAL guard — this is a schematic-writer change
Per `CLAUDE.md`, **run the sch_gd gate train before committing** (~55 min):
```
cd kicad_mcp && scripts/sch_gd_gate_train.sh        # `fast` for inner loop
```
The change MUST be **additive / default-preserving**: with `unit` defaulting to 1, every
existing fixture + golden stays **byte-identical**. Only opted-in multi-unit parts change.
Don't edit product files while the train runs (it spawns fresh interpreters off the live tree).

## Gate
- LM358 demo: V+/V− pins emitted, netlist-whole, ERC `power_pin_not_driven` clear.
- sch_gd gate train green; all goldens byte-identical (additive change).
- `pytest tests/test_solar_charger_regression.py -q` green.

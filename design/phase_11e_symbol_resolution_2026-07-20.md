# Phase 11e — real stock symbols (Lane A of the motif part-selection arc)

Status: **shipped, opt-in** (`use_real_symbols=False` by default).
Companion to 11d (`footprint_resolver.py`). Fully offline — no network, no keys.

## The defect

`pcb_writer.default_symbol_for` (`pcb_writer.py:1152`) maps every multi-pin
package to a pin-count-matched `Connector_Generic:Conn_01xNN` black box, and
every unrecognized ref prefix to `Device:R`. This was a *deliberate,
documented* Phase-11 decision (`design/phase_11.md:285`, reuse table at `:120`):
11b resolves pin **numbers** via a name→number map, so the symbol never needed
to be right.

It is not harmless. The Layer-2 motif recognizers classify pins by
`SymbolCatalog.pin_name` / `pin_type` (`opamp_buffer.py:40-63`). A `Conn_01x08`
has eight *unnamed, all-passive* pins, so `_opamp_role` returns None for every
pin and every op-amp recognizer silently returns zero matches.

### Measured, on `silkroute_examples/motif_test/afe_spec.json`

| op-amp symbol | recognizers fired | motifs engaged |
|---|---|---|
| `Connector_Generic:Conn_01x08` | **1 / 33** | `decoupler` only |
| `Amplifier_Operational:OPA2196xD` | **4 / 33** | `+ opamp_noninverting`, `instrumentation_amp`, `opamp_summing` |

The same specs also carried wrong *footprints*: J1/J2/J4 (3-pin power headers)
and J3 (4-pin bridge header) were all assigned an **8-pad SOIC-8 land**, and
the emitter accepted it silently — there was no pin-count vs pad-count check.

## What shipped

`authoring/symbol_resolver.py` — `resolve_circuit_symbols(circuit, *,
match_fn=None, resolve_passives=True, warn_multi_unit=True)`, mirroring
`resolve_circuit_footprints` in shape, injectability, and report semantics.

Resolution order per part:

1. explicit `part["symbol"]` — author intent wins
2. two-pin passive → `Device:*` by `type`, else by ref prefix
3. IC → stock-index match on `mpn`, else on `value` when that reads as a part
   number rather than a quantity
4. otherwise **fall back and record a reason** — never a silent guess

Wired into `circuit_to_spec(use_real_symbols=False, symbol_match_fn=None)`;
the report lands at `spec["_phase11"]["symbol_resolution"]`. The symmetric
`real_sym` precedence branch sits beside 11d's `real_fp` branch.

### Reuse, not reinvention

The matcher is **`footprints/kicad_builtin.py`** — an existing `lru_cache`d
index over all 223 installed stock libraries (22,682 symbols) with a 4-tier
wildcard-aware matcher and 19 tests, already used as `generate_part`'s
Tier 1.5. Nothing else in the tree enumerates stock symbols. The one gap it
had: `generate_part` *discards* the lib_id it computes on a symbol-only hit
(`generate_part.py:480-487`). 11e is the consumer that keeps it.

## Two decisions worth preserving

**Never substitute a different part to dodge a rendering bug.** Multi-unit
symbols currently emit their power unit coincident with the gate body
(`sch/emit.py:626`), which reads as a lethal `power_glyph_on_body`. The
tempting fix — prefer a single-unit op-amp — is *wrong*: `OPA2196xD` (dual)
has pinout `1=OUT 2=-IN 3=+IN 4=V- 5=+INb 6=-INb 7=OUTb 8=V+`, which is
exactly what the AFE netlist assumes, whereas the single `OPA196xD` is
`6=OUT 7=V+`. Swapping would have silently mis-wired the circuit. The resolver
therefore **reports** `unit_count > 1` as a warning and leaves the part alone.
Fixing the coincidence is Lane B.

**Decline rather than guess.** Per issue SR-407, `default_symbol_for`
catch-alls an unknown ref prefix to `Device:R` — three corpus ICs resolve that
way today. `_PASSIVE_SYMBOL_BY_REF_PREFIX` returns `None` on unknown instead.
Likewise a `value` that parses as a quantity (`10uF`, `4.7k`) is never used as
a search key: matching on it produces confident nonsense.

## `check_pin_pad_agreement(lib_id, footprint, *, allow_extra_pads=0)`

Returns a reason string when a symbol's pin count disagrees with its
footprint's pad count, else None. Handles all three footprint dialects: a
catalog key (`0402`, `SOIC-8`), a SR-315 TH alias (`PinHeader_1x3`), and a full
`Lib:Footprint` id. An unresolvable side returns None — unknown is not wrong.

Measured across the 79-fixture corpus (913 parts, 550 resolvable to both
sides): **542/550 = 98.5% agree exactly.** All 8 mismatches:

| fixture / ref | symbol | footprint | pins | pads |
|---|---|---|---|---|
| `diff_pair_mirror/U1`, `U2`, `indicator_not_anchored/U1`, `mosfet_gate_drive/U1`, `same_net_doubled_wire/U1` | `Conn_01x04` | SOIC-8 | 4 | 8 |
| `i2c_bidir_ports/U1` | `Conn_01x05` | SOIC-8 | 5 | 8 |
| `signal_chain_3block/U2` | `Conn_01x04` | SOT-23-5 | 4 | 5 |
| `bq25622_charger/U1` | `BQ25622RYKR` | QFN-20 | 18 | 21 |

7 of 8 are the same defect class as the AFE connectors. The 8th is a QFN whose
thermal/EP lands legitimately exceed its pin count — that is what
`allow_extra_pads` is for. Strict equality is therefore a viable default.

### SR-414 — coverage fix (2026-07-23)

`_pad_count` now resolves **bare stock names** (`C_0805_2012Metric`, `SOT-23`,
`PinHeader_1x02_P2.54mm_Vertical`, …) by probing the family's stock libraries
(`R_*` → `Resistor_SMD` then `Resistor_THT`, `C_*`/`CP_*` → `Capacitor_*`,
`L_*`, `LED_*`, `D_*`, `SOT-*`, `DIP-*`, `SOIC/SSOP/TSSOP/MSOP-*`,
`PinHeader_*`, `MountingHole*`, `Crystal*`, `SW_*`). Every candidate is
verified on disk via `resolve_library_footprint_path` — never guessed.

Re-measured on the grown corpus (101 fixtures, 993 parts; the issue's numbers
were 79/913):

```
before:  comparable = 609 (61.3%) -> 600 exact (98.5%),  9 mismatches
after:   comparable = 822 (82.8%) -> 813 exact (98.9%),  9 mismatches
         unresolvable 384 -> 171  (footprint side 356 -> 101)
```

Remaining footprint misses are custom/vendor names with no stock counterpart
(`R_0402_5MIL_DWS`, `SW_PUSH_SMALL`, `SM1206POL`, `WQFN-HR18__RYK_TEX`,
KiCad-9-era `DSUB-9_Female_*`) plus pad-less `MountingHole_*` — legitimately
unknown. The issue's suspected second bug (already-prefixed
`Resistor_SMD:R_0402_1005Metric` counted unresolvable) is **not reproducible**:
the resolution machinery is byte-identical between the measurement base and
main, and prefixed ids resolve correctly today (regression test added) — the
original bucket was an artifact of the measurement environment/script.

### SR-415 — wired into `build_project` as a warning (2026-07-23)

`build_project` now runs `check_pin_pad_agreement` per part
(`_pin_pad_agreement_warnings`, both single- and multi-sheet return paths) and
appends `pin/pad mismatch on <ref>: …` strings to the result's `warnings`
list, alongside the SR-323 sourcing-backend warnings. Warning-only; an
unresolvable side stays silent; a probe crash degrades to one diagnostic
string. A strict-error flag is deferred until the corpus is clean.

**Corpus mismatch triage (9 parts, all warned, none changed):**

- `bq25622_charger/U1` (QFN-20, 18 pins / 21 pads) — **legitimate**: the
  extra lands are the thermal/EP pads; `allow_extra_pads=` exists for exactly
  this. It will warn at build time until a per-part allowance is plumbed.
- The other 8 (`diff_pair_mirror/U1,U2`, `indicator_not_anchored/U1`,
  `mosfet_gate_drive/U1`, `same_net_doubled_wire/U1`, `compensation_network/U1`,
  `i2c_bidir_ports/U1` — `Conn_01x04/05` on an 8-pad SOIC-8 — and
  `signal_chain_3block/U2` — `Conn_01x04` on a 5-pad SOT-23-5) are genuine
  symbol-vs-land disagreements, but **deliberately left as known, warned
  mismatches**: the emitted `.kicad_sch` embeds the footprint string as the
  symbol's `Footprint` property, so even a footprint-side swap churns the
  committed `tests/goldens/sch_gd_emit/<fixture>.canon.sch` goldens and the
  sch_gd floor baselines that in-flight work measures against. Fixing them
  belongs to a dedicated golden-regen pass (regen canons only after
  combo.json — SR-306 replay drift), not this wiring change.

## Known gaps / follow-ups
- **TH aliases aren't auto-registered.** A spec referencing `PinHeader_1x3`
  fails `parse_spec` validation unless `library_footprint.register_th_alias`
  ran first in-process. `build_project` should register on demand.
- **All chip passives emit as `kicad_mcp:R_0402`** regardless of class
  (`pcb_writer.py:508` hardcodes the `R_` prefix). Land geometry and the 3D
  model are correct (`model_3d_for` is ref-prefix aware); only the name lies.
- Tiers 4-5 (vendor `.kicad_sym` via `FetchResult.symbol_path`,
  `generate_part`-built symbols) are deliberately out of this slice — they
  pull network/API cost into the resolver's test surface.

## Relationship to SR-407

SR-407 is the same defect seen from the *passive* side: recognizers gated on
`Device:R`/`Device:C` allow-lists die when `symbol is None`, and its Option B
proposes a shared ref-prefix classifier. That solves passives but **cannot**
solve ICs — you cannot infer `in-`/`in+`/`out`/`vpos` pin roles from a `U`
prefix. 11e is the complementary half: give the IC a real symbol so pin names
and electrical types exist at all. `resolve_circuit_symbols` with
`resolve_passives=True` also happens to satisfy SR-407's passive case for any
spec that runs through it.

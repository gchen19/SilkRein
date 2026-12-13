# Phase 17 session-4 C0 — real-part fidelity for the geometric grades (DONE)

**Status: done.** The session-3 geometric headline numbers (T3 forced-loop
inductance, T5b between-pins bridge span, F2 SW/VOUT island spreading) were all
demonstrated on a **synthetic `QFN9P_ROOMY` fixture** whose 3×3 pad grid did NOT
match the datasheet RWL0009A pinout. The whole point of the RWL0009A fixture is to
test whether recipe-driven placement matches the *datasheet's* layout
recommendations — which a synthetic stand-in cannot — so **`QFN9P_ROOMY` was
invalid and is removed**. All TPS61235 grading now runs on the **genuine part**:
the real `RWL0009A` footprint AND the real `TPS61235PRWLR` symbol.

## What changed

1. **`QFN9P_ROOMY` deleted** — the whole `tests/datasets/phase17_roomy_boost/`
   fixture is gone, along with every test that grided on it. (An earlier attempt to
   "rebuild it faithful" via a scaled similarity transform was the wrong call — a
   synthetic footprint can't test datasheet-match; the real part is right there,
   grades clean, and reproduces every win.)
2. **Real footprint + real symbol everywhere.** The canonical sources the user
   identified:
   - footprint `solar_charger/ul_TPS61235PRWLR/KiCADv6/footprints.pretty/RWL0009A.kicad_mod`
     — already vendored byte-identically at
     `tests/datasets/phase17_tps61235/footprints.pretty/RWL0009A.kicad_mod`.
   - symbol `solar_charger/ul_TPS61235PRWLR/KiCADv6/2025-05-18_22-56-04.kicad_sym`
     — now vendored byte-identically at
     `tests/datasets/phase17_tps61235/TPS61235PRWLR.kicad_sym` and injected via
     `build_project(extra_lib_symbols=…)` with `U1.symbol = "TPS61235PRWLR:TPS61235PRWLR"`.
   Previously the tests faked the IC as a generic `Connector_Generic:Conn_01x09` —
   now they build the genuine part end-to-end.
3. **Production fix — vendor symbols parse.** The UltraLibrarian export is
   2-space-indented and puts each pin on **one line**
   (`(pin power_in line (at …) (length …)`), but `parse_pins_from_symbol_block`'s
   regex required the `(at …)` on a *new* line after the style — so the real symbol
   resolved **zero** pins. Loosened the trailing `\s*\n` to `\s` (non-regressive:
   stock multi-line symbols match identically). Unit test
   `test_parse_pins_single_line_vendor_format`.

## Honest numbers on the genuine part (route-free, deterministic)

| metric | (old synthetic grid) | **real RWL0009A + TPS61235PRWLR** | verdict |
|---|---|---|---|
| **T3** hot-loop inductance reduction | −59.1% | **−60.9%** | reproduces (slightly better) |
| **T3** pre-route DRC errors | 0 | **0** | clean by construction |
| **F2** SW island spreading ratio | 8.89× | **8.25×** | reproduces |
| **F2** VOUT island spreading ratio | 5.44× | **5.14×** | reproduces |
| **T5b** between-pins bridge span | 3.92 mm | **5.66 mm** | larger (diagonal pins) |
| **T5b** vs single-pin anchor | −34% | **−28%** | reproduces (smaller) |
| **T5b** vs free placement | −87% | **−80%** | reproduces |

**Reading.** T3 and F2 are trustworthy exactly as session 3 stated (the forced
return-via loop and the poured islands win regardless of pad arrangement; T3 is even
slightly larger on the real part). **T5b's direction holds** — the between-pins
anchor still balances both C1 pads near their pins, beating the single-pin anchor and
the free placement — but its magnitude is smaller and the bridge is longer, because
the real RWL's VIN(3)/PGND(1) are a diagonal ~1.25 mm apart, **not** edge-adjacent.
The clean "two truly adjacent pins" showcase needs a part where that's real
(TPS25810 VOUT/PGND — kickoff C4). The symbol does not change the PCB grades (they
read placed pads); it makes the *whole build* the genuine part.

## ERC note (expected, not gated)

The real `TPS61235PRWLR` symbol types VIN/SW/VOUT as `power_in` pins. On this minimal
hot-loop sub-circuit (no on-sheet external supply/load/PWR_FLAG) ERC reports **3
`power_pin_not_driven` errors** — the fake passive `Conn_01x09` simply hid them.
Properly driving those pins needs source modeling that would change the netlist (and
the grades), so the fixture keeps the honest hot-loop spec. The PCB grades read the
*placed board* and run DRC with `schematic_parity=False`, so they are unaffected.

## Tests landed

- `tests/datasets/phase17_roomy_boost/` **deleted**;
  `tests/datasets/phase17_tps61235/TPS61235PRWLR.kicad_sym` **added** (real symbol).
- `test_sw_inner_layer.py` — rewritten: shared real-part helpers (`_spec`,
  `_register`, `LIB_SYMBOLS`, `_LIB_ID`), T2/F2 on the real part, QFN9 binder test
  replaced by `test_real_part_binds_recipe_unchanged`.
- `test_force_path_return_vias.py` (T3) + `test_between_pins.py` (T5b) +
  `test_route_grader.py` (E3) — all build the genuine part (real symbol via
  `extra_lib_symbols`), no QFN9.
- `symbol_lib.py` — one-line vendor-pin parsing + `test_parse_pins_single_line_vendor_format`.
- Full phase17 grader suite green (33, freerouting deselected); symbol/authoring
  regression green (103).

## Follow-up (not blocking)

- **C4 TPS25810** is the right home for the "two truly edge-adjacent functional pins"
  between-pins showcase.
- A full grade of the *hand-laid* solar_charger U2 (the same RWL0009A land pattern)
  would be one-sided (no recipe-vs-baseline delta) and needs a schematic→`Circuit`
  extraction the recipe path lacks — deferred.

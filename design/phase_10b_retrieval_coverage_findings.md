# Phase 10b — cross-backend retrieval coverage: findings

First full cross-backend evaluation (2026-05-30), run live via
`scripts/bench_component_retrieval.py --live` over a 15-part corpus spanning
categories. This is the "full evaluation" the coverage review called for —
measuring what each source *actually returns* for real parts, not per-backend
mocks. Regenerate: `.venv/bin/python scripts/bench_component_retrieval.py --live`.

Glyph: `SF3` = symbol / footprint / 3D present (`·` absent, lower-case `f` =
footprint failed validation). `✗` = backend ran but returned nothing. `—` =
backend unavailable (no key).

## Coverage matrix (live, KiCad 10 box, DigiKey key set, no SnapEDA key)

| MPN | category | digikey | kicad_builtin | lcsc | snapeda | ultralibrarian |
|---|---|---|---|---|---|---|
| `MMBT3904` | transistor | ✗ | SF· | SF· | — | ✗ |
| `1N4148W` | diode | ✗ | SF· | SF· | — | ✗ |
| `LM358DR` | opamp | ✗ | S·· | SF· | — | ✗ |
| `TL072CDR` | opamp | ✗ | S·· | SF· | — | ✗ |
| `AMS1117-3.3` | ldo | ✗ | SF· | SF· | — | ✗ |
| `NCP1117ST33T3G` | ldo | ✗ | ✗ | SF· | — | ✗ |
| `NE555P` | timer | ✗ | SF· | SF· | — | ✗ |
| `SN74LVC1G14DBVR` | logic | ✗ | SF· | SF· | — | ✗ |
| `ATMEGA328P-PU` | mcu | ✗ | SF· | SF· | — | ✗ |
| `STM32F103C8T6` | mcu | ✗ | ✗ | SF· | — | ✗ |
| `ADS1115IDGSR` | adc | ✗ | SF· | SF· | — | ✗ |
| `BQ25622RYKR` | charger_ic | ✗ | ✗ | SF· | — | ✗ |
| `CC1101RGPR` | rf | ✗ | ✗ | Sf· | — | ✗ |
| `PJ-102AH` | connector | ✗ | ✗ | SF· | — | ✗ |
| `XC7A35T-1FTG256C` | fpga_bga | ✗ | ✗ | SF· | — | ✗ |

## Per-backend rollup

| backend | attempted | retrieved | complete (S+F) | symbol-only | avg ms |
|---|--:|--:|--:|--:|--:|
| **lcsc** | 15 | **15** | **15** | 0 | 859 |
| **kicad_builtin** | 15 | 9 | 7 | 2 | **31** |
| digikey | 15 | **0** | 0 | 0 | 2581 |
| ultralibrarian | 15 | **0** | 0 | 0 | 1987 |
| snapeda | — unavailable (no key) — | | | | |

## Findings

1. **LCSC is the workhorse — 15/15 complete.** The free, no-key EasyEDA source
   returned a usable symbol+footprint for *every* part in the corpus, from
   jellybean passives to an Artix-7 BGA. ~0.9 s/part. It earns its place as the
   default network tier. (One soft flag: `CC1101RGPR`'s footprint tripped a
   validator warning — `Sf·` — worth a look but it still imports.)

2. **DigiKey delivers ZERO usable CAD — 0/15.** This confirms, at scale, the
   earlier single-part finding: DigiKey's `/media` "EDA Models" link is a gated
   Ultra Librarian *portal page*, not a downloadable bundle, so the CAD `fetch`
   fails for every part (and burns ~2.6 s/part doing it). **DigiKey is a
   metadata source, not a CAD source** — its value is `find_parts`
   (price/stock/datasheet/parametrics), which works well. It should arguably be
   dropped from any *CAD* fallback chain to stop wasting latency/quota.

3. **Ultra Librarian online = 0/15.** The online path delegates to DigiKey's
   gated media link, so it's non-functional without local bundles. UL is only
   useful via the `ul_bundle`/`ul_dir` adopt path (hand-exported), as designed.

4. **KiCad built-in is a strong free/local complement — 7 complete + 2 symbol,
   at 31 ms/part (≈28× faster than LCSC, no network).** It covers the common
   middle (passives, NE555, AMS1117, ATmega328P, 74-logic, ADS1115) for free
   and instant, *before* any network call. Its misses are instructive:
   - `STM32F103C8T6`, `NCP1117ST33T3G` → KiCad names use a variant placeholder
     (`STM32F103C8Tx`) or different suffix; the prefix matcher doesn't bridge
     `…T6` vs `…Tx`. A small matcher improvement (treat a trailing `x` in the
     symbol name as a wildcard) would recover several MCU/regulator families.
   - `LM358DR`/`TL072CDR` → symbol-only (generic op-amp, no default footprint) —
     correctly falls through so LCSC supplies the footprint.
   - Specialty (BQ25622, CC1101, FPGA, connector) → genuine misses, as expected.

5. **SnapEDA — unevaluated** (no key). Wired + key-gated; pending an approved
   key + the live-shape verification in `phase_10b_snapeda_backend.md`.

## Recommended retrieval order (CAD)

The data supports: **kicad_builtin (free/instant, complete-only) → LCSC
(free, near-total coverage) → [user's UL local bundles] → datasheet extraction
(specialty tail)**. DigiKey's role is *selection metadata* (`find_parts`), not
CAD — it does not belong in a CAD fallback chain on this evidence.

**RESOLVED 2026-05-30:** DigiKey tier 5 is now **OFF by default**
(`allow_digikey_fallback=False` in both `generate_part` and the MCP tool) — opt
in per-call if you want to try it. The demotion was gated on a UL-linkage
re-test: after linking a Ultra Librarian account to DigiKey, the `/media`
response is **unchanged** — the "EDA Models" links (UL *and* SnapEDA) still
resolve to interactive portal *pages* (`?ref=digikey`, HTML not ZIP), because
the API uses app-level OAuth with no user context. So DigiKey+UL cannot deliver
CAD through the integration, and tier 5 was demoted (code kept for opt-in;
`find_parts` metadata tool unaffected).

## Caveats

- 15-part corpus — directional, not exhaustive. Widen `CORPUS` in the bench for
  more categories (RF modules, power MOSFETs, crystals, sensors).
- "complete" = symbol + footprint files present + footprint parses; it does not
  yet judge symbol/footprint *correctness* vs the datasheet (pin names, pad
  geometry). A deeper eval would diff against ground truth.
- LCSC/DigiKey results depend on catalog state + network on the run date.

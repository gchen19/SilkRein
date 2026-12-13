# Phase 10b — KiCad built-in library retrieval source

Added 2026-05-30. Closes the gap flagged during the retrieval-coverage review:
KiCad ships ~15k verified symbols + thousands of footprints, and we weren't
using any of them as a retrieval source — only referencing `Device:R`-style
names at *emit* time.

## What it is

`kicad_mcp/footprints/kicad_builtin.py` → `KicadBuiltinBackend`, a
`FootprintBackend` over KiCad's **installed stock libraries**. Free, local,
no network, no API key, no token cost, license-clean (CC-BY-SA + KiCad library
exception). Registered as `kicad_builtin` and wired into `generate_part` as
**tier 1.5** (after the checkpoint, before any token-spending extraction).

## Tier semantics (the important design choice)

`generate_part`'s tier 1.5 **terminates the cascade only for a COMPLETE part**
— a symbol *plus* a resolvable default footprint. KiCad's generic symbols (e.g.
`LM358`) often leave the `Footprint` property empty because the package is the
user's choice; those **symbol-only hits fall through** so a later tier (LCSC /
DigiKey / extraction) can supply a footprint. So tier 1.5 is a pure win:

- `AMS1117`, `NE555P`, `ATmega328P`, `ADP3336ARMZ`, … (symbol names a default
  footprint) → free complete part, no extraction cost, before tier 2+.
- `LM358`, `XC7A35T` (generic / no default footprint) → falls through
  unchanged; behaves exactly as before.

`allow_kicad_lib=True` by default; set `False` to skip (the MCP `generate_part`
tool exposes it). The **backend itself** returns `ok=True` for any symbol match
(footprint optional) — it's the tier wrapper `_try_kicad_builtin` that requires
sym+fp to terminate. That separation lets `fetch_footprint(..., backend=
"kicad_builtin")` retrieve symbol-only when you explicitly want it.

Not in `DEFAULT_BACKEND_ORDER` (the footprint-oriented `fetch_footprint`
default stays LCSC→DigiKey→UL) — kicad_builtin is symbol-primary, so it's
opt-in by name there; in `generate_part` it's the tier-1.5 default.

## Matching

KiCad symbol names fold package suffixes in inconsistently (`NE555P`,
`ATmega328P-AU`) vs an MPN's suffix (`LM358DR`). Matching is normalized
(lower-case, alnum-only), three tiers, closest-length wins, deterministic
tie-break by `lib:name`:

1. exact normalized match,
2. symbol-name is a prefix of MPN (`LM358` ⊂ `LM358DR`),
3. MPN is a prefix of symbol-name (`NE555` ⊂ `NE555P`), min length 4,
4. **wildcard** (lowest priority): KiCad folds variant chars into the name as a
   lowercase `x` placeholder (`STM32F103C8Tx` covers `…T6`/`…T7`); each `x`
   matches any single MPN char, so `STM32F103C8Tx` ↔ MPN `STM32F103C8T6`
   (recovers the STM32/STM8 families the bench flagged as misses — they
   resolve complete, with the LQFP footprint). Guarded (name ≥6 chars, ≤3
   wildcards) and tried only after the literal tiers, so exact names like
   `MAX232` (literal `x`) still match exactly, not via wildcard.

Symbols shorter than 3 normalized chars are ignored (avoid `R`/`C` noise).
The symbol index is built from filenames (KiCad-10 `.kicad_symdir/<sym>.kicad_sym`)
or by reading monolithic legacy libs, cached per root set.

## Footprint pairing

Read the matched symbol's `(property "Footprint" "lib:name")`; resolve to
`<footprint_root>/<lib>.pretty/<name>.kicad_mod` (footprint roots derived from
the symbol roots' sibling `footprints/` dir + `KICAD_FOOTPRINT_DIR`). Copied
verbatim — KiCad's footprint keeps its own `(model …)` 3D reference, so no
3D-attach orchestrator runs for this tier.

## Coverage note (measured live on this box, KiCad 10)

Hits: AMS1117 (→SOT-223-3), NE555P (→DIP-8), ADP3336ARMZ (→MSOP-8) complete;
LM358DR→LM358 symbol-only; BQ25622RYKR miss (specialty — correctly falls to
LCSC/DigiKey). The cross-backend coverage bench quantifies this against the
other sources.

## Tests

`tests/test_kicad_builtin_backend.py` — pure matching/normalization tests run
everywhere; live retrieval + tier-1.5 integration tests guarded by a
skip-if-libs-absent marker (run for real on a KiCad-installed box). Two
pre-existing LCSC/DigiKey cascade tests gained `allow_kicad_lib=False` to keep
isolating the tier they test.

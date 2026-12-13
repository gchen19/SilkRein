# Phase 11d — real footprints into the emitted board (kickoff)

**Status:** NOT STARTED (kickoff). Prereqs all shipped on
`phase-11-datasheet-to-schematic` (PR SR-15 → main): 11a extractor, 11b
name→number resolver + generic-footprint map, 11c `resolve_circuit_mpns`
(generic part → real MPN + package + price/stock, live-verified on DigiKey).

**One-line goal:** make `build_project` emit a PCB whose footprints are the
*real* package land patterns of the resolved MPNs, instead of the generic
placeholder catalog — closing the last gap between "agent drafts a circuit"
and "agent hands over a board you can actually fabricate and stuff."

---

## Why now

The datasheet→board arc is complete *except* the footprints are fake. Today:

- 11c resolves `C1 "10uF"` → `GRM21BR71A106KA73K` (Murata, 0805, $0.11) and
  attaches `mpn`/`package`/`unit_price` to the part.
- But `circuit_to_spec.map_ic_footprint` / `passive_footprint`
  (`authoring/circuit_to_spec.py:190,196`) still map every part to a GENERIC
  catalog key (`_PASSIVE_MAP` :157, `_IC_PACKAGE_MAP` :175) — a stand-in
  2-pad/QFN land pattern, not the chosen part's actual footprint.

So the emitted `.kicad_pcb` builds DRC-clean but the lands don't match the
parts you'd order. The pieces to fix this already exist and just need wiring:

- **The resolved package already flows in.** `circuit_to_spec` accepts
  `packages=` (`circuit_to_spec.py:242`) and, when `resolve_mpn=True`, already
  feeds each resolved part's real `package` string into footprint selection.
  Today that real package only re-picks a *generic* catalog key; 11d makes it
  fetch/select the *real* land pattern.
- **The fetch path exists.** `footprints/registry.py:fetch_footprint(part,
  pretty_dir, backend=…)` (:72) + `adopt_artifact` (:110) already pull a real
  `.kicad_mod`/`.kicad_sym`/`.step` into a user-owned `.pretty` with
  provenance. LCSC (tier 4, free, no key) is the proven CAD source; DigiKey/UL
  is gated (see `phase_10b_retrieval_coverage_findings.md`).
- **build_project already takes external libs.** `strict_footprints` +
  `extra_lib_symbols` + auto-pick `_lib_symbols` (sch_writer `build_project`)
  were added for the solar_charger round-trip — the emitter can already
  consume project-local footprint libraries.

The MPN→footprint mapping is exactly the data 11c surfaces. This is glue +
fallback policy, not new research.

---

## Scope

### In scope (V1)
1. **A footprint-resolution pass** that, given a 11c-annotated circuit (parts
   carrying `mpn` + `package`), obtains a real `.kicad_mod` per resolvable
   part and rewrites that part's `footprint` to the owned library reference.
   - IC + valued passives with an MPN → `fetch_footprint` (LCSC first, the
     free working CAD source) into a project `.pretty`.
   - Reuse `adopt_artifact` so output is user-owned + has provenance.
2. **Graceful fallback to the generic catalog**, per part, when:
   - the part is design-dependent / unresolved (no MPN), or
   - the fetch fails / the part isn't on LCSC, or
   - the fetched footprint fails `find_pad_overlaps` validation.
   Fallback must be *logged per part* (no silent generic substitution — the
   user needs to know which lands are real vs placeholder).
3. **Wire it into `build_project`** behind an opt-in flag
   (`use_real_footprints=False` default) so every existing caller / canary
   stays byte-identical. Mirror the 11c `resolve_mpn=False` default-off
   pattern (network/CAD-dependent → never on by default).
4. **Pad/symbol consistency check:** the fetched footprint's pad count/numbers
   must match the symbol's pins (the resolver already knows pin counts). A
   mismatch → fallback + warning, never a broken emit.

### Out of scope (defer)
- DigiKey/UL online CAD fetch (gated portal — `phase_10b_*` documents why;
  LCSC covers V1).
- 3D model attachment into the emitted board (Phase 10c already does this for
  `generate_part`; revisit once V1 lands real 2D lands).
- Real-package-aware *placement* (the PCB grid in `circuit_to_spec` is a
  naive square; real courtyards could inform spacing — separate slice).
- Re-extraction or any extractor change (this is purely emit-side).

---

## Exit criterion

For a 11c-resolved small regulator (e.g. TPS62840 + its 0805/1008 passives):
`build_project(..., use_real_footprints=True)` emits a `.kicad_pcb` whose
C1/L1 lands are the *actual* LCSC footprints for the chosen MPNs (verified by
diffing pad geometry against the generic catalog and by `kicad-cli pcb drc`
clean), with a per-part report stating real-vs-fallback, and **every existing
build_project test still byte-identical** (flag default off).

---

## Milestones

- **D1 — resolver** `authoring/footprint_resolver.py`:
  `resolve_circuit_footprints(circuit, pretty_dir, fetch_fn=…)` → annotated
  circuit (parts' `footprint` rewritten to owned-lib refs) + report. `fetch_fn`
  injectable → fully offline-testable with a fake (mirror `mpn_resolver`'s
  `search_fn` design; that pattern just worked cleanly for 11c).
- **D2 — fallback + validation:** per-part generic fallback, pad/pin
  consistency check via existing `footprints/validate.find_pad_overlaps`,
  structured per-part report.
- **D3 — build_project wiring:** `use_real_footprints` flag + `extra_lib`
  plumbing; default-off byte-canary test.
- **D4 — exit-criterion test** (`test_phase11d_real_footprints.py`): fake-fetch
  unit tests + one kicad-cli-gated end-to-end on a resolved part. Optional
  live LCSC smoke (network-gated, like the 11c live check).
- **D5 — MCP surface:** either extend `resolve_circuit_mpns` to optionally
  resolve footprints too, or a sibling `resolve_circuit_footprints` tool.

---

## Risks / open questions

- **LCSC footprint quality varies.** 10b already added a validator on tier-4
  fetches; lean on it and fall back rather than trust blindly. (See
  `phase_10b_retrieval_coverage_findings.md` for the cross-backend coverage
  numbers — decide the V1 coverage bar from those.)
- **MPN → LCSC resolution isn't 1:1.** 11c picks a DigiKey MPN; LCSC may carry
  a different distributor PN for the same part. Option A: search LCSC by the
  same MPN string (usually works for jellybeans); Option B: search LCSC
  independently by value+package and accept it may pick a different-but-
  equivalent passive. Decide in D1; A is simpler, B is more robust — measure.
- **Symbol side.** V1 can keep the generic `Device:C/R/L` symbols (electrically
  identical) and only swap the *footprint*, or also adopt the fetched
  `.kicad_sym`. Keeping generic symbols is simpler and lower-risk for V1;
  note it explicitly.
- **Determinism.** Like 11c, keep selection deterministic so the same circuit
  emits the same board. The fetch path writes real files — ensure provenance
  timestamps stay param/`null` (registry already does this) so sidecars are
  byte-reproducible.

## Recipe notes (carried from this session)
- Run anything needing keys with the secret scoped per-process; the Anthropic
  key is file-only on purpose (`~/.secrets/anthropic_key`, NOT a global env
  var — keeps Claude Code on the Max plan). DigiKey creds:
  `~/.secrets/digikey_client_{id,secret}`.
- A concurrent agent has been active on this branch (retrieval backends,
  layout_rules, pdn). Stage paths EXPLICITLY (never `git add -A`); rebase over
  their commits, don't merge; commit via `git commit -F <file>`.
- Verify every result from disk (single-fact files) — sandbox stdout has
  garbled/staled output this session; an Edit returning "string not found"
  means it FAILED, stop and re-read.

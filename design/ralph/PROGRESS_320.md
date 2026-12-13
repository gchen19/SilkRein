# PROGRESS — SR-320 / SR-314 / SR-315: TH emission + library-footprint pass-through + TH catalog

Branch: `feat/320-library-footprint-passthrough` (off origin/main @ 120e7f58)
Repo package root: `kicad_mcp/kicad_mcp/` (working dir for pytest is `kicad_mcp/`).

## Issues read (once)
- SR-320: `PartSpec.footprint` is catalog-only (26 all-SMD keys); `cat = FOOTPRINT_CATALOG[part.footprint]` KeyErrors on anything else. Root constraint. Wants `Lib:Footprint` pass-through sourcing pads from the resolved `.kicad_mod`.
- SR-314: emitter is SMD-only — `_emit_pad` hardcodes `smd roundrect` on F.Cu/F.Paste/F.Mask, no drill, no `*.Cu`. `generate_part`/`generate_connector` already emit real TH `.kicad_mod`s but they can't reach `build_pcb`.
- SR-315: catalog has no header / connector / pot / TH-passive / DIP families.

## Key code map (verified)
- `kicad_mcp/authoring/pcb_writer.py`
  - `FOOTPRINT_CATALOG` def @817; entry shape `{"pads":[(num,(x,y),(w,h)),...], "attr":str, "namespace":str}`.
  - `register_footprint(key, entry)` @824 (idempotent dynamic registration).
  - `_emit_pad` @1545 — hardcodes `smd roundrect`, F.Cu/F.Paste/F.Mask.
  - `_emit_footprint` @1590 — `cat = FOOTPRINT_CATALOG[part.footprint]`; loops `cat["pads"]`, calls `_emit_pad`.
  - `_compute_pad_bbox` @1808 — iterates `cat["pads"]` (3-tuples) for outline.
  - Many other consumers read `FOOTPRINT_CATALOG[part.footprint]["pads"]` as 3-tuples (1377, 1821, 3187, 3233, 3351, 3431...). **Do NOT change pad-tuple arity** — add a parallel `pad_meta` key instead.
  - pad→net map keyed by pad NAME already (`pad_net[(ref, pad)]`, @3726/3738) — name binding is free.
  - `_emit_mounting_hole` @3563 already emits `thru_hole`/`np_thru_hole` circles (net-less) — format reference.
- `kicad_mcp/authoring/footprint_resolver.py`
  - `_UNSUPPORTED_PAD_TYPES = {"thru_hole","np_thru_hole"}` @52 → milestone 3 removes.
  - `footprint_to_catalog_entry(fp)` @72 — adapts parsed `Footprint`→catalog entry (drops TH/drill/silk today).
- `kicad_mcp/footprints/parse.py` — `Pad` carries `pad_type, shape, position_mm, rotation_deg, size_mm, drill_mm, layers`; `Footprint.raw_body` preserves non-pad nodes (courtyard/silk/fab/model) verbatim as parsed lists.
- `kicad_mcp/footprints/registry.py::fetch_footprint` — the resolution path to reuse for `Lib:Footprint` (milestone 2).
- `kicad_mcp/sexpr.py` — parser only (load/loads/find). **No serializer** → milestone 2 needs a small S-expr dumper for raw_body nodes.

## Design decisions
- **Milestone 1**: catalog entries may carry optional `"pad_meta"` = `{pad_num: {pad_type, drill_mm, shape, layers}}`. `_emit_footprint` passes `meta=pad_meta.get(pad_num)` to `_emit_pad`. `meta is None or pad_type=="smd"` → existing SMD text byte-identical. TH → thru_hole/np_thru_hole block with `(drill d)` + `*.Cu *.Mask`.
- **Milestone 2**: `Lib:Footprint` (contains `:`) → resolve via fetch_footprint's resolver, parse, register a catalog entry (pads for geometry consumers) PLUS stash the parsed `Footprint` so `_emit_footprint` can render silk/courtyard/fab/model + `(model)` verbatim via a new S-expr serializer. Nets bind by pad name.

## Milestone checklist
- [x] 1. `_emit_pad` learns thru_hole/np_thru_hole (+ byte-identical SMD regression) — commit 3abfd057. `pad_meta` on catalog entry; `_emit_th_pad`. tests/test_th_pad_emission.py (4 tests).
- [x] 2. Library `Lib:Footprint` pass-through — new `authoring/library_footprint.py` (resolve via kicad_builtin roots, register catalog entry w/ raw text, verbatim `_dump_node` serializer; nets by pad name; rotation on outer `(at)`; 3D model preserved). Wired in `parse_spec` (register before strict check) + `_emit_footprint` (branch on `library_source_text`). tests/test_library_footprint_passthrough.py (6 tests, DRC-clean mixed board). FootprintResolutionError already gives clear "tried paths" message → milestone 5 mostly done here.
- [x] 3. Dropped `thru_hole`/`np_thru_hole` from `_UNSUPPORTED_PAD_TYPES` (now empty) + `footprint_to_catalog_entry` emits `pad_meta`. generate_connector THT header + KiCad DIP-8 board builds → DRC clean of actionable, Excellon drill file carries 12 holes (8×0.8mm + 4×1.0mm). tests/test_th_generator_to_board.py (2) + updated test_phase11d `test_resolver_resolves_thru_hole`.
- [x] 4. TH catalog families (SR-315) — implemented as **ALIASES to the m2 library pass-through** (chosen over hand-rolled geometry: correct pads/drills/silk/3D-model for free, stays in lock-step with installed KiCad libs, zero geometry code). `library_footprint.resolve_th_alias`/`register_th_alias` + parse_spec branch. Parametric `DIP-<N>`, `PinHeader_1x<N>`, `PinHeader_2x<N>`, `ScrewTerminal_1x<N>` (→ Phoenix MKDS-1,5 @5.08) + exact `Potentiometer_3386` (Bourns 3386P), `R_Axial_THT` (DIN0207 P7.62), `C_Radial_THT` (CP_Radial D5 P2.5), `C_Disc_THT` (D5 P5). Unknown size (DIP-9999) → FootprintResolutionError. tests/test_th_catalog_families.py (16).
- [x] 5. Error, not silent substitution. Audited pcb_writer/__init__/project_writer: NO code path silently swaps an unknown footprint for SOIC (the issue's "SOIC stand-ins" were the USER hand-mapping in their spec, not the code). Library/alias misses → `FootprintResolutionError` (tried paths). Plain-unknown → `ValueError` "not in catalog and could not be resolved …" now also hinting the Lib:Footprint id form + the TH family names. Existing `test_parse_spec_rejects_unknown_footprint` still green.
- [x] 6. E2E 555 PWM board (SR-314) — DIP-8 NE555 + 100k pot (Potentiometer_3386) + 2×1N4148 (Diode_THT lib) + timing/CV/decoupling caps (C_Disc/C_Radial) + 4-pin THT header (PinHeader_1x04). VERIFIED end-to-end: schematic **ERC 0 errors / 0 warnings**, PCB **27 real thru_hole lands**, autoroute → **0 unconnected**, final DRC **0 violations / 0 unconnected**, `export_fab_package` ok (23 files), Excellon drill **28 hits** (27 pins + 1 via). Fixture `tests/datasets/pwm555/pwm555_spec.json` + `tests/test_pwm555_e2e.py` (fast tier: ERC/DRC/TH; `freerouting`-marked tier: autoroute+fab). **Key finding:** legacy engine needs explicit grid-snapped schematic `at_mm` (2.54mm multiples) + `honor_spec_positions=True` for ERC-clean (default placement crowds → false PWR_FLAG shorts); `sch_gd` engine also gives ERC0 but takes 210s (too slow for a fixture). PCB uses explicit wide `pcb_at_mm` (large TH courtyards overlap under the auto-placer).
- [x] 7. Full pytest on touched files + solar_charger regression. **Caught + fixed a real regression**: my library/alias registration raised `FootprintResolutionError` unconditionally, breaking the schematic round-trip path (`strict=False`) where solar_charger references external library footprints not installed here. Fix: gate the raise on `strict` — non-strict tolerates a miss (leaves footprint unregistered; sch emission needs no land geometry), strict still raises (milestone 5). Regression guard added (`test_non_strict_tolerates_unresolvable_library_id`). Final: touched suite + test_solar_charger_regression = **99 passed, 1 skipped, 1 deselected** (freerouting tier passes separately, ~31s).
- [x] 8. **PR SR-373 OPEN** → SR-373 (base main). Rebased cleanly onto latest origin/main (7d9b3286) — git 3-way merged the overlapping `_emit_footprint` edits with no conflict; re-verified 100 passed + freerouting tier green post-rebase. Title 'pcb: through-hole emission + KiCad library footprint pass-through (+TH catalog)'; body has `Closes SR-320` / `Closes SR-314` / `Closes SR-315` each on its own line. All 7 commits authored George Chen, zero Claude trailers (verified). No sch_writer geometry changed → sch_gd gate train N/A (noted in PR).

## ✅ ARC COMPLETE — all 8 milestones done, PR SR-373 open, all tests green.

## ⚠️ IMPORTANT — WORKTREE ISOLATION (read every iteration)
The main working dir `~/SilkRoute` is a SHARED contamination zone:
multiple ralph loops (SR-319, SR-325, SR-326, SR-337, SR-349, SR-352…) operate there
concurrently and scramble branch pointers + HEAD. In iteration 1 a `git add -A`
swept SR-337/SR-319 changes into my commits, and a concurrent checkout/branch race
detached my commits from feat/320.

**All SR-320 work now happens in an isolated git worktree:**
`~/SilkRoute/.claude/worktrees/feat-320-clean` (branch
`feat/320-library-footprint-passthrough`, checked out there, off origin/main).
- ALWAYS `cd` into `.claude/worktrees/feat-320-clean/kicad_mcp` for pytest.
- NEVER use `git add -A` — stage explicit paths only.
- Do NOT touch the main working dir's git state.
- feat/passive-package-catalog-352 was left at origin/main (a concurrent loop had
  created it from my in-progress HEAD; origin/main is the correct base for it).

## Log
- Iteration 1: branch created off origin/main @120e7f58. Issues read. Code mapped.
  - Milestone 1 DONE (commit 3abfd057): `pad_meta` on catalog entries + `_emit_th_pad`; SMD byte-identical. 4 tests green.
  - Milestone 2 DONE (commit 5727ad1b): `library_footprint.py` — Lib:Footprint resolve+register+verbatim emit. 6 tests green. Regression sweep (authoring + phase11d + new) = 77 passed, 1 skipped.
  - Milestone 3 DONE. Discovered + recovered from shared-dir contamination (see WORKTREE ISOLATION note above). Rebuilt m1/m2/m3 cleanly in the isolated worktree.
  - Worktree feat/320 commits: `3cdbb51f` (m1+m2 emitter TH + library pass-through), `9ba827a2` (m3 resolver TH flow + progress). Diff vs origin/main = 9 files, 100% SR-320, working tree clean. Full order-independent test run 79 passed / 1 skipped.
  - NEXT (iteration 2): milestone 4 — TH catalog families (SR-315). Prefer implementing DIP-N / PinHeader_1xN,2xN / ScrewTerminal_1xN / Pot 3386 / axial R / radial C as ALIASES to the m2 library pass-through (map a friendly catalog key → a KiCad Lib:Footprint id) rather than hand-rolling geometry — note choice in progress. Then m5 (error clarity — largely done via FootprintResolutionError; audit build_project for any remaining silent SOIC substitution), m6 (E2E 555 PWM: build_project schematic ERC0 + PCB TH + autoroute + export_fab_package + drill sane, save fixture+pytest), m7 (full pytest incl. test_solar_charger_regression), m8 (PR).
  - Milestone 5 status: `register_library_footprint` raises `FootprintResolutionError` with tried-paths on a miss; `parse_spec` calls it so build_project fails loudly for a bad Lib:Footprint. STILL TODO for m5: confirm there is no OTHER silent-substitution path (e.g. a catalog default that swaps an unknown footprint for SOIC) — grep pcb_writer/project_writer.

## Env notes
- pytest: use `python3 -m pytest` from `kicad_mcp/` (the `python` on PATH is system 2.7). Homebrew python3 has pytest 9.0.2.
- KiCad footprint roots on this mac: `/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints` (verified DIP-8, PinHeader, MSOP-8 resolve).
- Commit authorship: `George Chen <4622700+gchen19@users.noreply.github.com>`, NO Claude trailers (global CLAUDE.md + task rule). PR body: one `Closes #N` per line (auto-close reliability — see memory project_stale_open_issues_autoclose).

# Phase 17 kickoff — session 6: T5a ground split (+ recipe layout) on REAL parts

**Status: kickoff (handoff).** Sessions 4–5 are **merged to main** (PR SR-43, merge
`30b64f3`): SR-41 determinism, C2 b–d two-region split + coupling grader, C3
routed-board DRC-clean, pin-role isolate binding, single-IC slot + role-based
isolate + necktie-anchored slot, package-label correction (RWL0009A = **VQFN-HR**,
not QFN), and the visual-proof renders.

Branch: cut a fresh branch off `main` (this kickoff is on `phase17-session6-kickoff`,
off merge `30b64f3`). Worktree `~/SilkRoute-e3`.

> **Discipline (unchanged).** Opt-in / default-off byte-identical. Ships only when it
> **measurably beats the unconstrained build** on a *gradeable* metric (here:
> `grade_ground_coupling` Z_t, beats-baseline). The grader precedes the lever. Report
> findings honestly — if a split isn't realizable on a real package, say so.

---

## The ask

The T5a ground split shipped on **synthetic** fixtures (generic SOIC-8 / SOT-23-5
stand-ins, placeholder values). The user wants it **proven on real parts**:
**TPS61235** (boost), **BQ25622** (buck-boost charger), **TPS25810** (USB-C power
switch). For each: real footprint + symbol + datasheet pinmap → recipe split/slot
pour → `build_project` → coupling grader beats-baseline → DRC-clean → render.

## The enabler: real footprints + symbols are already in `solar_charger`

All three are vendored from UltraLibrarian under `solar_charger/` (same source as the
RWL0009A in C0 `8f22ab1`):

| Part | ul dir | real footprint | pkg |
|---|---|---|---|
| TPS61235PRWLR | `ul_TPS61235PRWLR/` | `RWL0009A.kicad_mod` | VQFN-HR-9, 2.5×2.5 mm **(already vendored** under `tests/datasets/phase17_tps61235/`) |
| BQ25622RYKR | `ul_BQ25622RYKR/` | `WQFN-HR18__RYK_TEX.kicad_mod` | **WQFN-HR-18** (RYK) |
| TPS25810RVCR | `ul_TPS25810RVCR/` | `RVC0020A.kicad_mod` | RVC, 20-pin |

Vendoring pattern (from C0): inject the footprint into `pcb_writer.FOOTPRINT_CATALOG`
via `footprint_resolver.footprint_to_catalog_entry(parse_kicad_mod(...))`, and the
symbol via `extra_lib_symbols` (the `.kicad_sym` in the ul dir; `symbol_lib` already
parses single-line UltraLibrarian pins). See `tests/test_sw_inner_layer.py` for the
worked TPS61235 example to copy.

## Datasheets (local, gitignored, MAIN checkout `kicad_mcp/tests/datasets/`)

`slvsck4a.pdf` (TPS61235), `tps25810.pdf`, `bq25622.pdf`. A quick term-grep confirms
**all three have an analog/signal-ground vs power-ground distinction** — so all three
are legitimate T5a candidates:

- **TPS61235**: "AGND" + "PGND" + "analog ground"/"power ground". pinmap already has
  `AGND=5, PGND=1, FB=6, CC=4`.
- **TPS25810**: "REF_RTN" (the reference/signal-ground return) + "Signal Ground" +
  "Power ground". pinmap has `REF_RTN=9, REF=10, GND=12`.
- **BQ25622**: "PGND" + "AGND" + "power ground" — **but the current recipe pinmap has
  only `GND=15`** (the synthetic fixture's QFN-20 numbering). The real WQFN-HR-18
  pinout must be transcribed (AGND/PGND pin numbers added).

---

## Per-part slices

### A. TPS61235 (boost) — start here; footprint already vendored, clearest split
- AGND=5, PGND=1; analog domain = FB(6) + CC(4) nets. Real RWL0009A vendored.
- Add a split/slot pour to `library/tps61235.json`:
  `{net_role:"GND", shape:"slot", isolate_signal_roles:["FB","CC"],
  isolate_ground_role:"AGND", tie_pad:"<a bulk-cap GND ref.pad>", style:"solid"}`.
  (Use the role-based path shipped this session — the binder resolves the AGND pad +
  FB/CC parts' grounds; `isolate_ground_role` keeps PGND in the main region.)
- ⚠ AGND (5) and PGND (1) are ~2 mm apart on a 2.5 mm package → the **two-region
  split refuses** (bbox overlap); this is a **slot / necktie-slot** case.
- ⭐ **Key feasibility unknown (de-risk FIRST, scratch oracle like
  `c2_slot_oracle_20260607.py`):** the slot (1.5 mm) + tie neck (1 mm) vs the **1.0 mm
  PDN mesh** on a 2.5 mm VQFN-HR — does the slot register in the mesh, and is it
  DRC-clean on 0.4 mm-pitch pads? If the geometry is too tight, the win may not
  resolve. This is the make-or-break for "real parts," so prototype before building.

### B. TPS25810 (USB-C power switch) — REF_RTN / signal-ground isolation
- Vendor `RVC0020A` footprint + `TPS25810RVCR` symbol.
- pinmap: `REF_RTN=9` (signal-ground return), `GND=12` (power). **Confirm from
  `tps25810.pdf`:** is REF_RTN on the GND net (a ground domain to split) or a separate
  reference net? If on GND → T5a slot isolating REF_RTN's domain. If a distinct net →
  T5a doesn't apply (it's split *nets*, not split copper); document, and note T5b
  (between-pins, the C4 REF/REF_RTN showcase) is the relevant lever instead.
- If applicable: add slot pour → build real board → grade → render.

### C. BQ25622 (buck-boost charger) — needs real footprint + pinmap rework
- Vendor `WQFN-HR18__RYK_TEX` footprint + `BQ25622RYKR` symbol; **replace the generic
  `QFN-20`** in `hand_authored_references/bq25622_charger/spec.json` (and any fixture)
  with the real WQFN-HR-18.
- ⚠ The recipe pinmap currently has only `GND=15` (synthetic QFN-20 numbering). The
  datasheet has AGND **and** PGND — **transcribe the real WQFN-HR-18 pinout** (add the
  AGND/PGND/analog-signal pin numbers; re-check VBUS/PMID/SYS/REGN/SCL/SDA too, since
  the real pin numbers differ from the QFN-20 stand-in). ⚠ This is the
  mis-transcription trap the binder warns about — verify pin numbers against the real
  footprint.
- If the part has a usable AGND/PGND split → add slot pour → grade → render. The
  hot-loop + plane-stack recipe should also be re-validated on the real footprint
  regardless (like C0 did for TPS61235).
- **Highest uncertainty** (no real footprint in the recipe today, pinmap incomplete).

---

## Cross-cutting risks / notes

1. ⭐ **Tiny real packages vs the 1.0 mm PDN mesh.** The synthetic demo used a roomy
   1.27 mm-pitch SOIC-8; the real parts are 0.4–0.5 mm-pitch VQFN-HR/WQFN-HR/RVC,
   2.5–3.5 mm. The slot + tie may be too fine to register in the mesh or to route
   DRC-clean. Prototype each before committing; if needed, lower
   `coupling_grader` `resolution_mm` for the tight boards (and note the cost).
2. **Single-IC only → slot / necktie, not two-region.** All three are single ICs with
   close AGND/PGND → use `shape="slot"` (+ `tie_pad` for the necktie/strong variant).
   The two-region split (~100%) needs a star-ground board (separate ICs) — out of
   scope for single-part demos. Expect single-IC numbers (~14–30%), not ~100%.
3. **Keep the synthetic fixtures.** `phase17_split_ground` / `phase17_slot_ground` are
   fast mechanism-proving unit tests — don't delete them. The real-part work ADDS
   real-geometry / integration validation (slower; build + refill + grade per part).
4. **Pin-role binding (shipped this session).** Use `isolate_ground_role` +
   `isolate_signal_roles` so the recipe stays board-agnostic and the binder picks the
   AGND pad (not "first ground pad"). Verify each pinmap matches the **real footprint's**
   pin numbering — the BQ25622 generic-vs-real mismatch is the main trap.
5. **3 expected ERC** on the genuine TPS61235 (`power_pin_not_driven` on real
   `power_in` pins) — same will likely appear on the other genuine parts (minimal
   hot-loop sub-circuits, no external supply/PWR_FLAG). Expected, not a regression.

## Acceptance (per part, where the split applies)
- Real footprint + symbol vendored; recipe binds with the **real** pinmap (zero/expected
  unresolved; no pin-mis-transcription warnings).
- `build_project(layout_recipes=[part])` emits the real board, **DRC error-clean**.
- The slot/necktie pour **beats the solid-plane baseline** on `grade_ground_coupling`
  (`compare_coupling.isolation_improved`), measured on the **real geometry**.
- Render F.Cu top copper (date-stamped `renders/…`) and **look at it** — the real
  package + the split. Commit crop PNGs to `design/renders/…` if they're PR evidence.
- ⭐ **Honest reporting:** if a part has no realizable single-net ground split (tight
  geometry, or the "analog ground" is a separate net), document the finding — don't
  force a proxy that doesn't move the oracle.

## Suggested order
**TPS61235 first** (footprint ready, clearest AGND/PGND) — it de-risks the
tiny-package feasibility question that gates everything. Then **TPS25810** (vendor
footprint, confirm REF_RTN topology). Then **BQ25622** (vendor footprint + transcribe
the real pinmap — most work, most uncertain).

## Environment & commands
Worktree `~/SilkRoute-e3`. Venv `~/SilkRoute/kicad_mcp/.venv`
(install from MAIN checkout → run `PYTHONPATH=<worktree>/kicad_mcp` from the worktree).
Zone refill / renders / pcbnew ground truth: `KICAD_BUNDLED_PYTHON=$HOME/.local/opt/
AppDir/bin/python3.11`. Live route (if needed): `FREEROUTING_JAVA=$HOME/.local/opt/
jdk25/bin/java`. Renders: `refill_zones` → `export_pcb_pdf(layers="F.Cu,F.SilkS,
Edge.Cuts")` → `pdftoppm` (no ImageMagick); crop region `-x 2150 -y 880 -W 1600 -H
760 -r 600` worked for the ~24 mm synthetic boards (re-tune per board). `gh pr merge`
hits a projectCards bug → merge via
`gh api repos/gchen19/SilkRoute/pulls/<N>/merge -X PUT -f merge_method=merge`.
Datasheets: MAIN checkout `kicad_mcp/tests/datasets/{slvsck4a,tps25810,bq25622}.pdf`
(local, gitignored).

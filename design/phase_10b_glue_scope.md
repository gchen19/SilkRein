# Phase 10b glue — FootprintExtraction → .kicad_mod

Scoped 2026-04-23 after the 10b extractor scaffold (commit `a318fd9`) landed.
Kickoff for a dedicated follow-up session.

## Why this is the right next slice

The 10b extractor returns structured `FootprintExtraction` JSON, but nothing
consumes it yet. The whole point of extracting dimensions is to produce a
*footprint* — a `.kicad_mod` that can be dropped into a board. Phase 10a
already has parametric generators (`twopad.py`, `soic.py`, `qfn.py`) that
take dimensions + pincount and emit valid KiCad footprints. The missing
piece is the dispatch layer that maps `FootprintExtraction.package_family`
to the right generator and feeds its fields through.

This slice also unlocks the **visual diff review flow** the 10b rubric
depends on: render the generated footprint as SVG via `kicad-cli fp export
svg`, put it next to the datasheet's land-pattern page image, let a human
decide if the extraction was good. Without this, groundtruth has to be
filled entirely by hand — with it, the reviewer edits a pre-populated
groundtruth based on an extraction they can visually verify.

## Deliverables

### D1 — Package-family dispatch

New module `kicad_mcp/extraction/generate.py`:

```python
def build_footprint_from_extraction(
    extraction: FootprintExtraction,
    out_path: Path,
    *,
    namespace: str = "kicad_mcp_extracted",
) -> BuildResult:
    """Emit a .kicad_mod from extracted dimensions.

    Dispatches on extraction.package_family:
    - "0402" / "0603" / "0805" / "1206" / "0201" / "1210" → twopad.generate
    - "SOIC-N" (N ∈ {8, 14, 16}) → soic.generate_soic
    - "SOP-N", "TSSOP-N", "SSOP-N", "MSOP-N" → soic.generate (same pattern)
    - "QFN-N-1EP" → qfn.generate with exposed_pad
    - "QFN-N" → qfn.generate without exposed_pad
    - "DFN-N-1EP" → qfn.generate (DFN is a 2-row QFN)
    - Anything else → BuildResult(ok=False, error="unsupported family")

    BuildResult carries: ok, path, family_matched, kicad_mod_bytes, error.
    """
```

Each dispatch target is a thin field mapper — pull `extraction.body_mm`,
`extraction.pitch_mm`, `extraction.pads[].size_mm`, `extraction.exposed_pad`,
etc., translate to the generator's named args. Don't re-derive IPC defaults;
trust the extractor's values.

### D2 — Unsupported-family handling

Through-hole (DIP, TO-92, TO-220) and BGAs are out of scope for this slice.
When the package family doesn't match any dispatch target, return
`BuildResult(ok=False, error="unsupported family: <name>")` without crashing.
The sample committed fixtures include NE555 (DIP-8), SN7400 (DIP-14), and
2N3904 (TO-92); all three should surface as unsupported, so the test harness
naturally exercises that path.

### D3 — SVG render + side-by-side HTML

New helper:

```python
def render_footprint_to_svg(kicad_mod_path: Path, out_svg: Path) -> Path:
    """Wrapper around `kicad-cli fp export svg` — pass through, surface
    errors."""

def render_review_sheet(
    extraction: FootprintExtraction,
    pdf_path: Path,
    out_dir: Path,
) -> dict:
    """Generate extraction.svg (from .kicad_mod) + datasheet_page.png
    (from PDF source_page via pdftoppm / PyPDF render) + a review.html
    that lays them side by side with the key extracted dimensions
    annotated. Returns {svg, png, html} paths.
    """
```

The HTML is intentionally static — no JS, just side-by-side images + a
small table of `{body, pitch, pad size, pin count, exposed_pad}` so a
reviewer can approve / reject in seconds.

### D4 — CLI + MCP tool

CLI addition:

```
python -m kicad_mcp.extraction generate <pdf> [--out DIR] [--no-render]
```

Does extract → emit → render in one call. Default out: `./<slug>/`.

MCP tool `build_footprint_from_datasheet(pdf_path, out_dir)`:

```python
{"ok", "footprint_path", "svg_path", "review_html_path", "extraction",
 "family_matched", "error"}
```

### D5 — Tests + committed example

`tests/test_extraction_glue.py`:
- `test_dispatch_soic_from_fixture` — LM358 fixture → valid SOIC-8 .kicad_mod
- `test_dispatch_tssop_from_fixture` — SN74LVC245APWR → TSSOP-20 .kicad_mod
- `test_unsupported_family_returns_structured_error` — NE555 DIP-8 fixture
- `test_generated_mod_validates_via_kicad_cli` — pipe through
  `kicad-cli fp export svg` as structural validator (already used in
  `test_footprints.py`)
- `test_render_review_sheet_produces_html_with_both_images` — smoke test
  the HTML output

Committed artifact at `kicad_mcp/examples/phase_10b_glue/LM358_review.html`
(+ sibling SVG and PNG) showing what a reviewer sees.

## Files to read, in order

1. `design/phase_10b_glue_scope.md` — this doc.
2. `kicad_mcp/kicad_mcp/extraction/models.py` — `FootprintExtraction` schema
   (what the dispatcher consumes).
3. `kicad_mcp/kicad_mcp/footprints/twopad.py`, `soic.py`, `qfn.py` — the
   generators. Note their arg shapes; the dispatcher is a field translator.
4. `kicad_mcp/kicad_mcp/footprints/generators.py` if present — or wherever
   `save_to_pretty` + the family entry points live.
5. `kicad_mcp/tests/test_footprints.py` — shows the `kicad-cli fp export
   svg` roundtrip used as a structural validator; copy the pattern.
6. `kicad_mcp/kicad_mcp/extraction/report.py::SAMPLE_FIXTURES` is actually
   in `tests/test_extraction.py` — reuse those fixtures so the glue tests
   don't need to hand-craft inputs.

## Exit criteria

- `build_footprint_from_extraction(SAMPLE_FIXTURES["LM358"])` emits a valid
  `.kicad_mod` that `kicad-cli fp export svg` renders without errors.
- `build_footprint_from_extraction(SAMPLE_FIXTURES["NE555"])` returns
  `ok=False, error="unsupported family: DIP-8"`.
- `render_review_sheet()` produces HTML + SVG + PNG for LM358. The HTML is
  opened in a browser and shows generated footprint alongside the LM358
  datasheet's land-pattern page; the two should obviously correspond.
- 5 new tests pass; the overall suite stays at 286+ passed.
- Sample review sheet committed under `kicad_mcp/examples/phase_10b_glue/`.

## Out of scope

- BGA / WLCSP generation. Needs a new generator in 10a; defer to Phase 10a
  expansion.
- Through-hole (DIP, TO-92, TO-220) generation. 10a covers SMT families
  only; THT is a separate expansion slice.
- Real LLM bench runs. Still gated on API key setup — tests use the
  `SAMPLE_FIXTURES` dict from `test_extraction.py`, no live API calls.
- Groundtruth filling. Separate slice (maybe D6 of 10b later).
- 3D model emission. That's Phase 10c.

## Known risks

- **Package-family naming drift.** `FootprintExtraction.package_family` is
  free-form string, but the dispatcher needs exact matches. Define a
  canonicalizer (lowercase, strip dashes, collapse spaces) and document
  the expected spellings in the extractor's system prompt. If the
  extractor returns `"SOIC8"` and the dispatcher expects `"SOIC-8"`, add
  a normalization step before dispatch.
- **Pin number vs. pad index mismatch.** `FootprintExtraction.pads[].number`
  is a string (to handle BGAs like `A1`); 10a generators expect integer
  indices for numeric packages. Convert + validate.
- **IPC-7351 density defaults.** When the extractor doesn't populate pad
  size (rare but possible — e.g. mechanical drawing only), the
  dispatcher must decide whether to fall back to IPC defaults or refuse
  to generate. **Pick refuse** — emitting a pad with made-up dimensions
  defeats the point of the extractor.
- **`kicad-cli fp export svg` availability.** The SVG renderer shells out
  to KiCad. Tests gated on `kicad-cli --version` — skip cleanly if KiCad
  isn't installed.

## Testing plan

Six new tests in `tests/test_extraction_glue.py`:

- `test_dispatch_soic_from_fixture` — LM358 (SOIC-8) emits valid .kicad_mod.
- `test_dispatch_tssop_from_fixture` — SN74LVC245APWR (TSSOP-20).
- `test_unsupported_family_returns_structured_error` — NE555 (DIP-8),
  2N3904 (TO-92), and one synthetic BGA fixture.
- `test_generated_mod_validates_via_kicad_cli` — pipe through
  `kicad-cli fp export svg`; structural validator. Skip if kicad-cli
  missing.
- `test_render_review_sheet_produces_html` — smoke test HTML output
  structure (both `<img>` tags present, dimensions table rendered).
- `test_cli_generate_subcommand` — invoke `python -m
  kicad_mcp.extraction generate` against a fixture PDF + mocked
  extractor; confirm artifacts land at expected paths.

## Follow-up phases unlocked

- **UL groundtruth seeder.** Once `build_footprint_from_extraction` works,
  add a variant that takes an UltraLibrarian `.kicad_mod` and produces a
  `FootprintExtraction` (reverse direction). Populates
  `groundtruth.json` for corpus parts that have UL files.
- **Batch visual-diff review flow.** Run the full bench, render a review
  sheet per part, drop them in one folder, reviewer clicks through each
  one and approves / edits / rejects. Much faster than measuring from
  scratch.
- **Phase 11 (datasheet → schematic).** The typical-application circuit
  extraction path can reuse the extract → JSON → emit pattern this slice
  establishes.

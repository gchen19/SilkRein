# Next-session kickoff prompt — Phase 10b glue

Copy the block below verbatim into the first message of the next Claude Code
session. Keep the `▎` prefixes — they render as a callout.

---

▎ Context: kicad_mcp at `~/SilkRoute/kicad_mcp`, current main
▎ HEAD is `a318fd9` (commit: "Phase 10b: LLM extractor + benchmark report
▎ pipeline"). 286/26/2 tests green. Python venv at `.venv/`.
▎
▎ Task: implement Phase 10b glue — `FootprintExtraction` → `.kicad_mod` via
▎ the Phase 10a parametric generators, with SVG render for visual diff
▎ review. Does NOT need an Anthropic API key (tests and dev run against
▎ the committed `SAMPLE_FIXTURES` in `tests/test_extraction.py`).
▎
▎ Read first, in order: `design/phase_10b_glue_scope.md` (self-contained:
▎ dispatch spec, deliverables D1–D5, exit criteria, out-of-scope list,
▎ known risks, testing plan). Then CLAUDE.md + PHASES.md §10b for broader
▎ context.
▎
▎ Then read these to understand the existing 10a generators and the
▎ extractor output:
▎ - `kicad_mcp/kicad_mcp/extraction/models.py` — `FootprintExtraction`
▎   Pydantic schema (input to the dispatcher).
▎ - `kicad_mcp/kicad_mcp/footprints/twopad.py` — two-pad passive generator.
▎ - `kicad_mcp/kicad_mcp/footprints/soic.py` — SOIC/SOP/TSSOP generator.
▎ - `kicad_mcp/kicad_mcp/footprints/qfn.py` — QFN + exposed-pad generator.
▎ - `kicad_mcp/kicad_mcp/footprints/__init__.py::save_to_pretty` — the
▎   emission entry point (how footprint objects become `.kicad_mod` bytes).
▎ - `kicad_mcp/tests/test_footprints.py` — shows the `kicad-cli fp export
▎   svg` structural validator pattern; copy it.
▎ - `kicad_mcp/tests/test_extraction.py::SAMPLE_FIXTURES` — reuse these
▎   for glue tests; don't hand-craft new inputs.
▎
▎ Exit this session with:
▎ - `kicad_mcp/kicad_mcp/extraction/generate.py` with
▎   `build_footprint_from_extraction(extraction, out_path)` dispatching
▎   on `package_family`. Supported: 0402/0603/0805/1206 two-pad, SOIC-N
▎   (8/14/16), TSSOP-N (20/28), QFN-N with exposed pad. Unsupported
▎   (BGA, DIP, TO-92, TO-220) return structured `ok=False` errors.
▎ - `render_footprint_to_svg(kicad_mod_path)` wrapper around
▎   `kicad-cli fp export svg`.
▎ - `render_review_sheet(extraction, pdf_path, out_dir)` producing
▎   `extraction.svg` + `datasheet_page.png` + `review.html` that shows
▎   them side by side with the key extracted dims in a small table.
▎ - CLI: `python -m kicad_mcp.extraction generate <pdf>` does
▎   extract → emit → render in one call.
▎ - `tests/test_extraction_glue.py` with 6 tests from the scope doc's
▎   testing plan.
▎ - `kicad_mcp/examples/phase_10b_glue/LM358_review.html` committed
▎   (plus its SVG + PNG siblings) — reviewer artifact.
▎ - All pre-existing tests green. Sample report at
▎   `tests/datasets/phase_10b/extraction_report_sample.md` regenerates
▎   byte-identical (glue work is additive; extractor behavior unchanged).
▎ - Eyeball the committed review HTML in a browser before declaring done
▎   (CLAUDE.md render-and-eyeball rule applies here — an SVG that
▎   renders is not the same as a footprint that matches the datasheet).
▎
▎ Don't touch: the extractor itself (`extractor.py` / `models.py` /
▎ `report.py`) — stable and tested. Don't try to add BGA or through-hole
▎ support, both are explicit out-of-scope per the scope doc. Don't run
▎ the live Anthropic API — still waiting on key setup, and the test
▎ fixtures cover every dispatch path.
▎
▎ Heads-up on known risks (from the scope doc): `package_family` is
▎ free-form string — add a normalizer (lowercase, strip dashes) before
▎ dispatch so "SOIC8" / "SOIC-8" / "Soic-8" all resolve. When the
▎ extractor's pad dims are None, REFUSE to generate (don't fall back
▎ to IPC-7351 defaults) — fabrication defeats the point of the
▎ extractor.

"""CLI entry for the Phase 10b extractor.

Subcommands:

  python -m silkrein.parts.extraction extract <pdf> [--hint PART_NO]
    Extract a single datasheet's mechanical drawing and print the
    structured JSON.

  python -m silkrein.parts.extraction extract-pinout <pdf> [--hint PN] \\
                                          [--package PKG] [--no-slice]
    Extract the pin/ball → signal-name assignment table. Separate from
    ``extract`` because it's a different LLM pass focused on the pinout
    table — useful for BGAs / large MCUs where the geometry extractor
    doesn't produce a complete pins[] list.

  python -m silkrein.parts.extraction describe <part_number> \\
                                          [--library-dir PATH] [--out-dir DIR] [--mfg M]
    Read-only introspection: print a JSON report of what's cached for a
    part (checkpoint, local PDF, prior generate_part output, library
    catalog entry, next-tier cost estimate). No API calls, no network.

  python -m silkrein.parts.extraction list-corpus \\
                                          [--tier T] [--with-pdf-only] [--with-checkpoint-only]
    List every part in the corpus with metadata + cache-status flags.

  python -m silkrein.parts.extraction inspect-checkpoint <slug-or-mpn>
    Print the full extraction checkpoint JSON for a part — the entire
    cached payload including merged BGA pinout pass if it ran.

  python -m silkrein.parts.extraction render-part <mpn> [--out-dir DIR] \\
                                          [--library-dir PATH] [--review-dir DIR]
    Render a previously-generated part as symbol + footprint SVGs + a
    side-by-side HTML viewer. Uses kicad-cli sym/fp export svg; degrades
    gracefully when only one side is available.

  python -m silkrein.parts.extraction bench [--model MODEL] [--out DIR] \\
                                       [--slug S [--slug S ...]] [--skip-tier T]
                                       [--check-pass] [--dry-run] [--max-usd N]
    Run the extractor across the corpus and write extraction_report.md +
    extraction_report.json. Always prints a cost estimate first;
    --dry-run stops there (no model call), --max-usd refuses a run whose
    estimate is above it, --check-pass adds the land-pattern check pass.

  python -m silkrein.parts.extraction generate <pdf> [--out DIR] [--hint PN]
                                          [--no-render]
    Extract → dispatch → emit .kicad_mod → render SVG + datasheet-page
    side-by-side review HTML. One-stop artifact for the 10b review loop.

  python -m silkrein.parts.extraction generate-part PART_NUMBER \\
                                          [--mfg MANUFACTURER] [--out DIR] \\
                                          [--no-fetch] [--no-extract]
    Compose checkpoint → local PDF → fetch + extract, then build BOTH
    a .kicad_mod and .kicad_sym for the part. The agent-facing tool.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from silkrein.core.module_command import python_m
from silkrein.parts.corpus.phase_10b import load_corpus
from silkrein.parts.extraction import (
    build_footprint_from_extraction,
    extract_footprint_dims,
    render_review_sheet,
    run_benchmark,
    write_reports,
)
from silkrein.parts.extraction.model_config import DEFAULT_EXTRACTION_MODEL


def _cmd_extract(args: argparse.Namespace) -> int:
    result = extract_footprint_dims(
        args.pdf, part_number_hint=args.hint,
    )
    out = result.to_dict()
    print(json.dumps(out, indent=2))
    return 0 if result.ok else 1


def _cmd_list_corpus(args: argparse.Namespace) -> int:
    from silkrein.parts.extraction import list_corpus_parts
    result = list_corpus_parts(
        tier=args.tier,
        with_pdf_only=args.with_pdf_only,
        with_checkpoint_only=args.with_checkpoint_only,
    )
    print(json.dumps(result, indent=2))
    return 0 if result.get("ok") else 1


def _cmd_render_part(args: argparse.Namespace) -> int:
    from silkrein.parts.extraction import render_part
    result = render_part(
        args.part_number,
        out_dir=args.out_dir,
        library_dir=args.library_dir,
        review_dir=args.review_dir,
    )
    print(json.dumps(result, indent=2))
    return 0 if result.get("ok") else 1


def _cmd_inspect_checkpoint(args: argparse.Namespace) -> int:
    from silkrein.parts.extraction import inspect_checkpoint
    result = inspect_checkpoint(args.slug_or_part_number)
    print(json.dumps(result, indent=2))
    return 0 if result.get("ok") else 1


def _cmd_describe(args: argparse.Namespace) -> int:
    """Print a JSON introspection report for the given part number.

    No API calls, no network — just walks the local caches (checkpoint,
    corpus PDF, generated output, HTTP-library catalog) and reports what's
    present.
    """
    from silkrein.parts.extraction import describe_part
    result = describe_part(
        args.part_number,
        library_dir=args.library_dir,
        out_dir=args.out_dir,
        manufacturer=args.mfg,
    )
    print(json.dumps(result, indent=2))
    return 0 if result.get("ok") else 1


def _cmd_extract_pinout(args: argparse.Namespace) -> int:
    """Run the pinout-table extractor on one PDF and print the JSON result.

    Separate from ``extract`` because it's a different LLM pass focused on
    the pin-assignment table — useful for BGAs / large MCUs where the
    geometry extractor doesn't produce a complete pins[] list.
    """
    from silkrein.parts.extraction import extract_pinout_table
    result = extract_pinout_table(
        args.pdf,
        part_number_hint=args.hint,
        package_hint=args.package,
        slice_pdf=not args.no_slice,
    )
    print(json.dumps(result.to_dict(), indent=2))
    return 0 if result.ok else 1


def _cmd_extract_circuit(args: argparse.Namespace) -> int:
    """Run the Phase 11a circuit extractor on one PDF and print the result.

    A third LLM pass (alongside ``extract`` / ``extract-pinout``) that reads
    the Typical-Application schematic + design text and emits a structured
    netlist. Useful for manually checking extraction quality on a new
    datasheet before automating.
    """
    from silkrein.parts.extraction import extract_circuit
    result = extract_circuit(
        args.pdf,
        args.part,
        application_hint=args.application,
        package_hint=args.package,
        slice_pdf=not args.no_slice,
    )
    print(json.dumps(result.to_dict(), indent=2))
    return 0 if result.ok else 1


def _cmd_generate(args: argparse.Namespace) -> int:
    """extract → emit → render review sheet, one call.

    Skips the render step when ``--no-render`` is set OR when kicad-cli /
    pdftoppm are missing (caller still gets the .kicad_mod).

    When ``--from-checkpoint`` is set, loads the FootprintExtraction from
    the named checkpoint JSON instead of calling the API. The checkpoint
    file format matches what ``bench`` writes to
    ``<corpus_root>/extraction_checkpoints/<slug>.extraction.json`` —
    useful for iterating on the footprint-builder side without re-paying
    for vision tokens.
    """
    from silkrein.parts.extraction.models import FootprintExtraction

    pdf_path = Path(args.pdf)

    if args.from_checkpoint:
        ckpt_path = Path(args.from_checkpoint)
        if not ckpt_path.is_file():
            print(json.dumps({
                "ok": False, "stage": "checkpoint",
                "error": f"checkpoint file not found: {ckpt_path}",
            }, indent=2))
            return 1
        ckpt = json.loads(ckpt_path.read_text())
        if not ckpt.get("ok"):
            print(json.dumps({
                "ok": False, "stage": "checkpoint",
                "error": (
                    f"checkpoint marks the extraction as failed: "
                    f"{ckpt.get('error')}"
                ),
            }, indent=2))
            return 1
        ext_dict = ckpt.get("extraction")
        if not ext_dict:
            print(json.dumps({
                "ok": False, "stage": "checkpoint",
                "error": "checkpoint has no 'extraction' payload",
            }, indent=2))
            return 1
        try:
            extraction = FootprintExtraction.model_validate(ext_dict)
        except Exception as e:
            print(json.dumps({
                "ok": False, "stage": "checkpoint",
                "error": f"checkpoint extraction failed schema validation: {e}",
            }, indent=2))
            return 1
    else:
        extract_result = extract_footprint_dims(
            pdf_path, part_number_hint=args.hint,
        )
        if not extract_result.ok or extract_result.extraction is None:
            print(json.dumps({
                "ok": False, "stage": "extract",
                "error": extract_result.error,
            }, indent=2))
            return 1
        extraction = extract_result.extraction

    # Default out_dir: ./<slug>/ where slug is part_number safely encoded.
    slug = "".join(
        c if c.isalnum() or c in ("_", "-") else "_"
        for c in extraction.part_number
    ).strip("_") or "extracted"
    out_dir = Path(args.out) if args.out else Path.cwd() / slug
    out_dir.mkdir(parents=True, exist_ok=True)

    mod_path = out_dir / f"{slug}.pretty" / f"{slug}.kicad_mod"
    build_res = build_footprint_from_extraction(extraction, mod_path)
    if not build_res.ok:
        print(json.dumps({
            "ok": False, "stage": "build",
            "error": build_res.error,
            "family_canonical": build_res.family_canonical,
            "extraction": extraction.model_dump(),
        }, indent=2))
        return 3

    artifacts: dict[str, object] = {
        "ok": True,
        "footprint_path": str(build_res.path),
        "family_canonical": build_res.family_canonical,
        "family_matched": build_res.family_matched,
        "extraction_source": str(pdf_path),
        "warnings": list(build_res.warnings),
    }
    if not args.no_render:
        review = render_review_sheet(extraction, pdf_path, out_dir)
        artifacts["review"] = review

    print(json.dumps(artifacts, indent=2))
    return 0


def _cmd_generate_part(args: argparse.Namespace) -> int:
    """Four-tier resolution → footprint + symbol from just a part number."""
    from silkrein.parts.extraction import generate_part as _generate_part
    result = _generate_part(
        args.part_number,
        manufacturer=args.mfg,
        out_dir=args.out,
        allow_fetch=not args.no_fetch,
        allow_extract=not args.no_extract,
        allow_lcsc_fallback=not args.no_lcsc,
        allow_cern=not args.no_cern,
        cern_part=args.cern_part,
        allow_digikey_fallback=not args.no_digikey,
        allow_pinout_pass=not args.no_pinout_pass,
    )
    print(json.dumps(result.to_dict(), indent=2))
    return 0 if result.ok else 1


def _cmd_bench(args: argparse.Namespace) -> int:
    from pathlib import Path as _Path

    from silkrein.parts.extraction.bench_cost import (
        estimate_bench,
        format_estimate,
        load_recorded_tokens,
        preflight,
    )
    from silkrein.parts.extraction.report import bench_parts
    corpus = load_corpus(args.corpus_root)
    parts = list(corpus)
    if args.slug:
        wanted = set(args.slug)
        parts = [p for p in parts if p.slug in wanted]
    parts = bench_parts(parts, skip_tiers=args.skip_tier)
    out_root = _Path(args.out or corpus.root)
    model = args.model or DEFAULT_EXTRACTION_MODEL
    estimate = estimate_bench(
        parts, model=model, check_pass=args.check_pass,
        recorded=load_recorded_tokens(out_root, corpus.root),
    )
    print(format_estimate(estimate))
    stop = preflight(estimate, dry_run=args.dry_run, max_usd=args.max_usd)
    if stop is not None:
        return stop
    checkpoint_dir = out_root / "extraction_checkpoints"
    bench = run_benchmark(
        corpus=corpus, parts=parts,
        model=model,
        checkpoint_dir=checkpoint_dir,
        check_pass=args.check_pass,
    )
    paths = write_reports(bench, out_root)

    print(f"Model: {bench.model}")
    print(f"Check pass: {'on' if bench.check_pass else 'off'}")
    print(f"Parts run: {bench.total_parts}")
    print(f"Pass rate: "
          f"{bench.pass_rate:.0%}" if bench.pass_rate is not None else "Pass rate: N/A")
    print(f"  PASS:                   {bench.count('PASS')}")
    print(f"  FAIL:                   {bench.count('FAIL')}")
    print(f"  NO_GROUNDTRUTH_PARTIAL: {bench.count('NO_GROUNDTRUTH_PARTIAL')}")
    print(f"  NO_GROUNDTRUTH:         {bench.count('NO_GROUNDTRUTH')}")
    print(f"  EXTRACT_FAILED:         {bench.count('EXTRACT_FAILED')}")
    print(f"Wall time: {bench.wall_seconds}s")
    print(f"Reports: {paths['md']}")
    print(f"         {paths['json']}")
    return 0 if bench.count("EXTRACT_FAILED") == 0 else 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=python_m("silkrein.parts.extraction"),
        description="Datasheet PDF → footprint JSON extractor (Phase 10b).",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    extract = sub.add_parser("extract", help="extract one PDF")
    extract.add_argument("pdf", help="path to datasheet PDF")
    extract.add_argument("--hint", help="part number hint for multi-variant datasheets")
    extract.set_defaults(func=_cmd_extract)

    list_p = sub.add_parser(
        "list-corpus",
        help="list every part in the Phase 10b corpus with cache-status flags",
    )
    list_p.add_argument("--tier", help="filter to parts with this tier")
    list_p.add_argument("--with-pdf-only", action="store_true",
                        help="only show parts whose datasheet.pdf is on disk")
    list_p.add_argument("--with-checkpoint-only", action="store_true",
                        help="only show parts that have an extraction checkpoint")
    list_p.set_defaults(func=_cmd_list_corpus)

    render = sub.add_parser(
        "render-part",
        help="render previously-generated part as symbol+footprint SVGs + HTML",
    )
    render.add_argument("part_number", help="MPN to render")
    render.add_argument("--out-dir",
                        help="override the search root for generated files")
    render.add_argument("--library-dir",
                        help="optional HTTP-library directory to scan")
    render.add_argument("--review-dir",
                        help="where to write the SVGs + HTML (default: "
                             "<out_dir>/<slug>/review/)")
    render.set_defaults(func=_cmd_render_part)

    insp = sub.add_parser(
        "inspect-checkpoint",
        help="print the full extraction checkpoint JSON for a part",
    )
    insp.add_argument("slug_or_part_number",
                      help="slug (e.g. LM358_SOIC8) or MPN (e.g. LM358)")
    insp.set_defaults(func=_cmd_inspect_checkpoint)

    describe = sub.add_parser(
        "describe",
        help="introspect what's cached for a part (no API calls / network)",
    )
    describe.add_argument("part_number", help="MPN to look up")
    describe.add_argument("--library-dir", help="HTTP-library directory to query")
    describe.add_argument("--out-dir",
                          help="override the generated-output search root")
    describe.add_argument("--mfg",
                          help="manufacturer override for next-tier prediction "
                               "(skips prefix-based guess)")
    describe.set_defaults(func=_cmd_describe)

    pinout = sub.add_parser(
        "extract-pinout",
        help="extract pin/ball → signal-name table (separate from mechanical extract)",
    )
    pinout.add_argument("pdf", help="path to datasheet PDF")
    pinout.add_argument("--hint", help="part-number hint for multi-variant datasheets")
    pinout.add_argument(
        "--package",
        help="package hint when PDF describes multiple (e.g. 'UFBGA64', 'LQFP48')",
    )
    pinout.add_argument(
        "--no-slice", action="store_true",
        help="send the full PDF — bypass slice_for_pinout's outline/text-marker pre-slice",
    )
    pinout.set_defaults(func=_cmd_extract_pinout)

    circuit = sub.add_parser(
        "extract-circuit",
        help="extract the Typical-Application circuit -> netlist (Phase 11a)",
    )
    circuit.add_argument("pdf", help="path to datasheet PDF")
    circuit.add_argument("part", nargs="?", help="part number (disambiguates family datasheets)")
    circuit.add_argument(
        "--application",
        help="which application circuit when several are shown (e.g. 'voltage inverter')",
    )
    circuit.add_argument(
        "--package", help="package hint when PDF describes multiple pinouts",
    )
    circuit.add_argument(
        "--no-slice", action="store_true",
        help="send the full PDF — bypass the application-page pre-slice",
    )
    circuit.set_defaults(func=_cmd_extract_circuit)

    bench = sub.add_parser("bench", help="run corpus benchmark + write report")
    bench.add_argument("--corpus-root", help="override corpus root path")
    bench.add_argument(
        "--model",
        help=f"override Claude model (default: {DEFAULT_EXTRACTION_MODEL})",
    )
    bench.add_argument("--out", help="output directory for reports (defaults to corpus root)")
    bench.add_argument("--slug", action="append",
                       help="only this slug (may repeat); default: all parts with a PDF")
    bench.add_argument("--skip-tier", action="append",
                       help="skip this tier (may repeat)")
    bench.add_argument(
        "--check-pass", action="store_true",
        help="after each extraction, run the land-pattern check pass and "
             "score the corrected extraction (report keeps the pre-check score)",
    )
    bench.add_argument(
        "--dry-run", action="store_true",
        help="print the estimated cost and exit; calls no model",
    )
    bench.add_argument(
        "--max-usd", type=float,
        help="refuse to start when the estimated cost is above this",
    )
    bench.set_defaults(func=_cmd_bench)

    generate = sub.add_parser(
        "generate",
        help="extract → emit .kicad_mod → render SVG + review HTML",
    )
    generate.add_argument("pdf", help="path to datasheet PDF (used for review-sheet source rendering even when extraction comes from --from-checkpoint)")
    generate.add_argument("--hint", help="part-number hint for multi-variant datasheets")
    generate.add_argument("--out",
                          help="output directory (default: ./<part_number>/)")
    generate.add_argument(
        "--no-render", action="store_true",
        help="emit the .kicad_mod but skip SVG / PNG / HTML review artifacts",
    )
    generate.add_argument(
        "--from-checkpoint",
        help=(
            "load the extraction from this JSON checkpoint instead of calling "
            "the Claude API. Path is typically "
            "tests/datasets/phase_10b/extraction_checkpoints/<slug>.extraction.json"
        ),
    )
    generate.set_defaults(func=_cmd_generate)

    gpart = sub.add_parser(
        "generate-part",
        help="part_number → .kicad_mod + .kicad_sym (checkpoint → local → fetch)",
    )
    gpart.add_argument("part_number",
                       help="part number, e.g. LM358 / 2N3904 / STM32F407VET6")
    gpart.add_argument("--mfg", help="manufacturer override (skip prefix-based guess)")
    gpart.add_argument("--out", help="output directory (default: ./kicad_mcp_generated/<slug>/)")
    gpart.add_argument(
        "--no-fetch", action="store_true",
        help="refuse to download a fresh datasheet — use only what's cached locally",
    )
    gpart.add_argument(
        "--no-extract", action="store_true",
        help="refuse to spend API tokens — use only existing extraction checkpoints",
    )
    gpart.add_argument(
        "--no-cern", action="store_true",
        help="Do not ask CERN's KiCad libraries.",
    )
    gpart.add_argument(
        "--cern-part",
        help="Use this entry of CERN's index, as a refusal of it names them.",
    )
    gpart.add_argument(
        "--no-lcsc", action="store_true",
        help="refuse the tier-4 LCSC/EasyEDA fallback — only checkpoint / local PDF / manufacturer-URL extraction",
    )
    gpart.add_argument(
        "--no-digikey", action="store_true",
        help="refuse the tier-5 DigiKey + Ultra Librarian fallback — caps out at LCSC",
    )
    gpart.add_argument(
        "--no-pinout-pass", action="store_true",
        help="skip the BGA pin-assignment second LLM pass — geometry-only pins[]",
    )
    gpart.set_defaults(func=_cmd_generate_part)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

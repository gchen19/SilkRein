"""Phase 10b extractor — datasheet PDF → footprint JSON via Claude.

Top-level imports are cheap: the ``anthropic`` SDK is lazy-imported inside
:func:`extract_footprint_dims` so this module can be imported without an
API key and without the ``extract`` optional dependency installed.
"""
from __future__ import annotations

from silkroute.parts.extraction.circuit_extractor import (
    CircuitExtractionResult,
    extract_circuit,
)
from silkroute.parts.extraction.extractor import (
    DEFAULT_MAX_TOKENS,
    DEFAULT_MODEL,
    ExtractionResult,
    extract_footprint_dims,
)
from silkroute.parts.extraction.generate import (
    BuildResult,
    build_footprint_from_extraction,
    render_footprint_to_svg,
    render_review_sheet,
)
from silkroute.parts.extraction.generate_part import (
    GeneratePartResult,
    generate_part,
    infer_manufacturer,
)
from silkroute.parts.extraction.inspect import (
    describe_part,
    inspect_checkpoint,
    list_corpus_parts,
    render_part,
)
from silkroute.parts.extraction.model_config import DEFAULT_EXTRACTION_MODEL
from silkroute.parts.extraction.models import (
    BallGrid,
    BodyDimensions,
    CircuitExtraction,
    CircuitNode,
    ExposedPad,
    ExtractedNet,
    ExtractedPart,
    FootprintExtraction,
    Pad,
    Pin,
    PinoutExtraction,
)
from silkroute.parts.extraction.pinout_extractor import (
    PinoutExtractionResult,
    extract_pinout_table,
)
from silkroute.parts.extraction.report import (
    BenchmarkResult,
    PartReport,
    render_json,
    render_markdown,
    run_benchmark,
    write_reports,
)
from silkroute.parts.extraction.symbol_build import (
    SymbolBuildResult,
    build_symbol_from_extraction,
    infer_ref_prefix,
)

__all__ = [
    "BallGrid", "BodyDimensions", "BuildResult", "DEFAULT_EXTRACTION_MODEL",
    "DEFAULT_MAX_TOKENS",
    "DEFAULT_MODEL", "ExposedPad", "ExtractionResult", "FootprintExtraction",
    "BenchmarkResult", "GeneratePartResult", "Pad", "PartReport", "Pin",
    "PinoutExtraction", "PinoutExtractionResult",
    "CircuitExtraction", "CircuitExtractionResult", "CircuitNode",
    "ExtractedNet", "ExtractedPart", "extract_circuit",
    "SymbolBuildResult",
    "build_footprint_from_extraction", "build_symbol_from_extraction",
    "describe_part",
    "extract_footprint_dims", "extract_pinout_table", "generate_part",
    "infer_manufacturer", "infer_ref_prefix", "inspect_checkpoint",
    "list_corpus_parts", "render_part",
    "render_footprint_to_svg", "render_json", "render_markdown",
    "render_review_sheet", "run_benchmark", "write_reports",
]

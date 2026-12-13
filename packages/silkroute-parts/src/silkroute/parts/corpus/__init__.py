"""Test corpora for kicad_mcp phases that need real-world data to stress.

Today this is just Phase 10b (datasheet → footprint extraction). The shared
helpers live here so future corpora (11 circuit-template extraction, 12b LLM
classification) can reuse the loader pattern instead of reinventing it.
"""
from silkroute.parts.corpus.phase_10b import (
    Corpus,
    Part,
    corpus_root,
    load_corpus,
    load_part,
    parts_by_tier,
)
from silkroute.parts.corpus.score import (
    BODY_DIM_TOL_MM,
    EP_DIM_TOL_MM,
    PAD_DIM_TOL_MM,
    PAD_POSITION_TOL_MM,
    PASS_THRESHOLD,
    PITCH_TOL_MM,
    GeometricDiff,
    PinVerdict,
    ScoreCard,
    score_extraction,
)
from silkroute.parts.corpus.seed import SeedResult, seed_pads_from_ultralibrarian

__all__ = [
    "Corpus", "Part", "SeedResult",
    "load_corpus", "load_part", "parts_by_tier", "corpus_root",
    "seed_pads_from_ultralibrarian",
    "GeometricDiff", "PinVerdict", "ScoreCard", "score_extraction",
    "PAD_DIM_TOL_MM", "PAD_POSITION_TOL_MM", "PITCH_TOL_MM",
    "BODY_DIM_TOL_MM", "EP_DIM_TOL_MM", "PASS_THRESHOLD",
]

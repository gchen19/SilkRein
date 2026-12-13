"""Compose datasheet acquisition + extraction + dispatch + symbol building.

One entry point — :func:`generate_part` — that an agent calls with just a
part number (and optionally a manufacturer hint). Five-tier resolution:

  1. **checkpoint hit** — ``<corpus_root>/extraction_checkpoints/<slug>.extraction.json``
     already has the paid-for extraction. Zero API cost; immediate build.
  2. **local PDF hit** — corpus has a ``datasheet.pdf`` for the slug
     (committed manually or by a prior ``populate_corpus`` run). Calls the
     extractor once, saves the result as a fresh checkpoint, then builds.
  3. **fetch + extract** — no local PDF; resolve the manufacturer's URL,
     download the PDF to ``<out_dir>/<slug>/datasheet.pdf``, then extract +
     build. Highest cost.

When the manufacturer isn't given, :func:`infer_manufacturer` guesses from
the part-number prefix (TI's ``LM``/``SN``/``TPS``, ST's ``STM``, ON Semi's
``MMBT``/``NCP``, etc.). Wrong guesses surface as fetch failures, not silent
mismatches — caller can retry with an explicit ``manufacturer`` override.

The tool emits BOTH a ``.kicad_mod`` (via the existing dispatcher) AND a
``.kicad_sym`` (via :func:`build_symbol_from_extraction`) so the agent can
drop the part into a schematic immediately. Symbol generation is best-effort
— if the extraction has no ``pins[]`` (geometry-only flow), the footprint
still ships and ``kicad_sym_path`` comes back ``None``.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from silkroute.parts import datasheets
from silkroute.parts.corpus.phase_10b import corpus_root as default_corpus_root
from silkroute.parts.extraction.generate import (
    _footprint_name,
    _normalize_family,
    build_footprint_from_extraction,
)
from silkroute.parts.extraction.models import FootprintExtraction
from silkroute.parts.extraction.symbol_build import build_symbol_from_extraction

__all__ = [
    "GeneratePartResult",
    "PREFIX_MANUFACTURERS",
    "generate_part",
    "infer_manufacturer",
]

# SR-1788: the implementation moved VERBATIM into sibling modules, cut along this
# file's dependency seams (result -> threed -> checks -> build -> sources ->
# entry). Every name it used to define is re-exported so ``generate_part.X``
# keeps resolving for every import site. Rebinding a name HERE changes nothing
# the code calls: each sibling binds what it uses at import, so a monkeypatch
# must target the module whose code makes the call (e.g.
# ``generate_part_checks._resolve_reference_footprint``).
# ruff: noqa: F401
from silkroute.parts.extraction.generate_part_build import (
    _build_outputs,
    _estimate_ball_count,
    _extract_and_build,
    _extract_first_symbol_name,
    _find_checkpoint,
    _find_corpus_pdf,
    _run_pinout_pass,
    _should_run_pinout_pass,
    _upgrade_legacy_footprint_format,
)
from silkroute.parts.extraction.generate_part_checks import (
    _COMPLIANCE_VALIDATOR_KINDS,
    _attach_compliance,
    _attach_fidelity,
    _register_extraction_with_library,
    _resolve_reference_footprint,
    build_footprint_compliance,
)
from silkroute.parts.extraction.generate_part_entry import (
    generate_part,
)
from silkroute.parts.extraction.generate_part_result import (
    _OPUS_47_CACHE_CREATE_USD_PER_MTOK,
    _OPUS_47_CACHE_READ_USD_PER_MTOK,
    _OPUS_47_INPUT_USD_PER_MTOK,
    _OPUS_47_OUTPUT_USD_PER_MTOK,
    PREFIX_MANUFACTURERS,
    GeneratePartResult,
    _estimate_cost_usd,
    _slugify_part_number,
    infer_manufacturer,
)
from silkroute.parts.extraction.generate_part_sources import (
    _find_ul_bundle_in_dir,
    _register_digikey_with_library,
    _register_kicad_builtin_with_library,
    _register_lcsc_with_library,
    _register_ultralibrarian_with_library,
    _try_digikey,
    _try_kicad_builtin,
    _try_lcsc,
    _try_ultralibrarian,
    _ul_norm_token,
    _validate_fetched_footprint,
)
from silkroute.parts.extraction.generate_part_threed import (
    _attach_3d_to_result,
    _attach_and_validate,
    _mirror_to_library_3dshapes,
)

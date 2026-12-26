"""Compose part databases, datasheet extraction, dispatch and symbol building.

One entry point — :func:`generate_part` — that an agent calls with just a
part number (and optionally a manufacturer hint). It asks the databases first
(an Ultra Librarian export, KiCad's stock libraries, LCSC) and builds the part
from its datasheet when none has it; the order and the reasons are in its
docstring. Every part is verified before it is returned or registered.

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

from silkrein.parts import datasheets
from silkrein.parts.corpus.phase_10b import corpus_root as default_corpus_root
from silkrein.parts.extraction.generate import (
    _footprint_name,
    _normalize_family,
    build_footprint_from_extraction,
)
from silkrein.parts.extraction.models import FootprintExtraction
from silkrein.parts.extraction.symbol_build import build_symbol_from_extraction

__all__ = [
    "GeneratePartResult",
    "PREFIX_MANUFACTURERS",
    "generate_part",
    "infer_manufacturer",
]

# SR-1788: the implementation moved VERBATIM into sibling modules, cut along this
# file's dependency seams (result -> threed -> checks -> register -> build ->
# sources -> entry). Every name it used to define is re-exported so ``generate_part.X``
# keeps resolving for every import site. Rebinding a name HERE changes nothing
# the code calls: each sibling binds what it uses at import, so a monkeypatch
# must target the module whose code makes the call (e.g.
# ``generate_part_checks._resolve_reference_footprint``).
# ruff: noqa: F401
from silkrein.parts.extraction.generate_part_build import (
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
from silkrein.parts.extraction.generate_part_checks import (
    _COMPLIANCE_VALIDATOR_KINDS,
    _attach_compliance,
    _attach_fidelity,
    _resolve_reference_footprint,
    build_footprint_compliance,
)
from silkrein.parts.extraction.generate_part_entry import (
    generate_part,
)
from silkrein.parts.extraction.generate_part_register import register_result
from silkrein.parts.extraction.generate_part_result import (
    PREFIX_MANUFACTURERS,
    GeneratePartResult,
    _estimate_cost_usd,
    _slugify_part_number,
    infer_manufacturer,
)
from silkrein.parts.extraction.generate_part_sources import (
    Adopted,
    PartRequest,
    _find_ul_bundle_in_dir,
    _try_cern,
    _try_digikey,
    _try_kicad_builtin,
    _try_lcsc,
    _try_ultralibrarian,
    _ul_norm_token,
    _validate_fetched_footprint,
    finish_part,
)
from silkrein.parts.extraction.generate_part_threed import (
    _attach_3d_to_result,
    _attach_and_validate,
    _mirror_to_library_3dshapes,
)

"""Single source of truth for the datasheet-extraction LLM model and effort.

All extraction passes (footprint / pinout / circuit / pin-function, the
footprint land-pattern check pass and the pin-limit pass) and the CLI bench
default to one model id and one effort level, so bumping either is a one-line
change here rather than a hunt across modules. Override per-run without editing code via the
``KICAD_MCP_EXTRACTION_MODEL`` and ``KICAD_MCP_EXTRACTION_EFFORT`` environment
variables.

Why Opus 5.6 (#680): models up to 5.5 compile the answer's JSON schema into a grammar
with a size limit of its own, and ``claude-opus-5-5`` refused every footprint reading
("The compiled grammar is too large") although the schema has no optional field and
no union. The limits on 5.6 are higher, at the same price.

Request surface (SR-3176): ``claude-opus-5-6`` rejects ``temperature`` /
``top_p``, ``budget_tokens``, ``thinking: {"type": "disabled"}``, assistant
prefill and a forced ``tool_choice`` with a 400, and its default effort is
``medium``, one level below the ``high`` the 4.x bench ran at. So every pass
sends ``thinking={"type": "adaptive"}`` and
``output_config={"effort": DEFAULT_EXTRACTION_EFFORT}`` explicitly and nothing
from that list.

⚠ Bench parity: the Phase 10b extraction bench has NOT been re-run against
``claude-opus-5-6``. The last recorded run
(``tests/datasets/phase_10b/rebench_3199.md``) is Opus 5.5 with the answer format
before #576, 5/6 PASS. Re-run ``python -m silkrein.parts.extraction bench``
(``--dry-run`` first for the cost) before relying on those numbers.
"""
from __future__ import annotations

import os

# Top-tier extraction model. Bump this one line when a newer Opus lands (and
# re-run the bench — see module docstring). ``KICAD_MCP_EXTRACTION_MODEL``
# overrides it for a single process without a code change.
DEFAULT_EXTRACTION_MODEL: str = os.environ.get(
    "KICAD_MCP_EXTRACTION_MODEL", "claude-opus-5-6"
)

# Effort sent as ``output_config={"effort": ...}`` by every extraction pass.
# Set explicitly because Opus 5.6 defaults to ``medium``. One of low / medium /
# high / xhigh / max; ``KICAD_MCP_EXTRACTION_EFFORT`` overrides it per process.
DEFAULT_EXTRACTION_EFFORT: str = os.environ.get(
    "KICAD_MCP_EXTRACTION_EFFORT", "high"
)


__all__ = ["DEFAULT_EXTRACTION_EFFORT", "DEFAULT_EXTRACTION_MODEL"]

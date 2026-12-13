"""Vias drilled through a foreign-net pad — see the module this now delegates to.

SR-1324 landed this checker here, under ``tests/``. SR-1353 moved the rule into
product code as :mod:`kicad_mcp.authoring.pcb.via_pad_shorts`, because the E2
ground-truth rubric has to apply the *same* rule: a candidate filter and a
board audit that disagree about what counts as a short would let exactly the
class of defect SR-1324 found slip between them.

This shim keeps the existing `from .util.via_pad_shorts import _pad_shorts`
call sites working and re-exports the one rule.
"""
from __future__ import annotations

from kicad_mcp.authoring.pcb.via_pad_shorts import via_pad_shorts

#: The name SR-1324's tests import.
_pad_shorts = via_pad_shorts

__all__ = ["_pad_shorts", "via_pad_shorts"]

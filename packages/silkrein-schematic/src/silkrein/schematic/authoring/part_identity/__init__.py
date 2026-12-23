"""What each part of a spec is, what each of its pins does, and whether its symbol says so (#366).

    found = identify_parts(spec)
    found.parts["U1"].kind                  # "linear_regulator"
    found.parts["U1"].pins["3"].role        # "input"
    found.violations                        # parts whose symbol does not express them

The single source for that question: the spec check reports the violations, and the rule
layout places by the kinds, the roles and :data:`CONVENTIONS`. See :mod:`.identify` for the
order of evidence, :mod:`.symbol_rules` for owner rule O13 and :mod:`.conventions` for O14.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from silkrein.parts.authoring.stock_symbols import StockIndex, stock_index

from .conventions import CONNECTOR, CONVENTIONS, Convention, convention_for, pin_sides
from .identify import PartIdentity, PinIdentity, identify
from .symbol_rules import RULES, Violation, symbol_violations

__all__ = ["CONNECTOR", "CONVENTIONS", "RULES", "Convention", "Identified", "PartIdentity",
           "PinIdentity", "Violation", "convention_for", "identify_parts", "pin_sides"]


@dataclass(frozen=True)
class Identified:
    """``parts``: ``{ref: PartIdentity}`` in the spec's order. ``violations``: the symbol
    rules the spec breaks."""

    parts: Mapping[str, PartIdentity]
    violations: tuple[Violation, ...]


def identify_parts(spec: Mapping, index: StockIndex | None = None) -> Identified:
    """Identify every part of ``spec`` and check its symbols. ``index`` is the stock library
    to compare with; the installed one by default."""
    index = stock_index() if index is None else index
    parts = identify(spec, index)
    return Identified(parts, tuple(symbol_violations(parts, spec, index)))

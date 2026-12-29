"""Whole projects drawn as titled blocks on several sheets (#719).

    circuit = Circuit(spec)
    division = repaired(circuit, division)          # which part stands where
    report = compose_pages(spec, division, out, project="amp")

The rule layout (:mod:`..rule_layout`) draws a circuit of up to some 24 parts. This package divides
a project into such blocks, tells each what goes on around it, and makes pages of the drawings."""

from __future__ import annotations

from .by_rule import blocks_by_rule
from .circuit import Circuit
from .division import MOST, repaired
from .project import Options, compose_pages
from .store import Store

__all__ = ["MOST", "Circuit", "Options", "Store", "blocks_by_rule", "compose_pages", "repaired"]

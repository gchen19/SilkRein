"""SR-3119 — width and gap of an edge-coupled microstrip section from the even-
and odd-mode impedances it has to have.

The code moved into :mod:`silkroute.core.analysis.line_models`, next to the
forward model it inverts (SR-3156). The names here are those functions:

* :func:`pair_modes` is ``line_models.microstrip_pair_modes`` — ``Z0e``,
  ``Z0o`` and each mode's effective permittivity;
* :func:`solve_pair` is ``line_models.solve_microstrip_pair`` — the
  ``(width, gap)`` that gives a required ``(Z0e, Z0o)``, or a structured
  refusal: ``below_clearance_floor``, ``below_width_floor``,
  ``outside_model_range`` or ``unreachable``;
* :func:`masked_modes` is ``line_models.microstrip_pair_masked_modes`` — the
  two mode impedances under a declared solder mask;
* :func:`model_block` is ``line_models.microstrip_pair_model_block`` and
  :data:`MODEL` is ``line_models.DIFF_MICROSTRIP_MODEL``.
"""
from __future__ import annotations

from silkroute.core.analysis.line_models import DIFF_MICROSTRIP_MODEL as MODEL
from silkroute.core.analysis.line_models import microstrip_pair_masked_modes as masked_modes
from silkroute.core.analysis.line_models import microstrip_pair_model_block as model_block
from silkroute.core.analysis.line_models import microstrip_pair_modes as pair_modes
from silkroute.core.analysis.line_models import solve_microstrip_pair as solve_pair

__all__ = ["MODEL", "masked_modes", "model_block", "pair_modes", "solve_pair"]

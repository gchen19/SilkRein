"""sch_gd Phase-0 verification toolkit.

Reusable helpers behind the streamline's verification ladder. Promoted from
``scratch/phase0`` (tasks 0a/0b/0c) into the package so the test suite imports
them as a real module instead of via a ``sys.path`` shim.

  * :mod:`.netlist`    — netlist-equivalence harness (spec oracle, in-process
    geometric tier, kicad-cli authoritative tier, partition compare).
  * :mod:`.canonical`  — canonicalizer for ``.kicad_sch`` golden comparison
    (UUID + wire/label/junction order + wire-direction normalization).
  * :mod:`.invariants` — the (B)-(F) invariant helpers + single-sourced scoring
    adapters (lex non-regression, differential run, order independence,
    cross-consumer lethal, score equivalence).
  * :mod:`.golden`     — the two-tier golden harness (fast fixed-combo emit
    golden + slow auto-select selection golden) with an ``--update`` path.
"""

from __future__ import annotations

from . import canonical, golden, invariants, netlist  # noqa: F401

__all__ = ["canonical", "golden", "invariants", "netlist"]

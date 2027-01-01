"""#1234: a terminal block that ends on a board edge opens off it, whichever way it got there.

An edge connector of the spec (``edge``, ``role: edge_connector``, ``placement_prefs``) is
turned where its anchor is made, and one the edge plan seats by
:func:`.connector_edges.facing_rotation`. Two ways to an edge kept the rotation the spec
gave the symbol: the default left column, and an ``edge`` of the ``.constraints.json``
sidecar or of a layout recipe that names no rotation. :func:`face_terminals` turns the
terminal blocks on those two before anything is measured, so the column's length, the
packing and the legalizer see the box as it will lie.

Only terminal blocks: whether other side-entry connectors in the column should turn too is
not settled here. A rotation that a constraint names stands, and so does the spec's
``pcb_rotation_deg``, which the build hands to the placer as such a constraint.
"""
from __future__ import annotations

from dataclasses import replace

from .mating_side import facing_warnings, is_terminal, mating_rotation, opening_of
from .placer_constraints import _EDGE_OUTWARD, _edge_connector_constraints
from .silk_labels import is_connector_class

#: Where the default column stands.
COLUMN_EDGE = "left"


def is_connector(part, infer: bool) -> bool:
    """Does the placer arrange ``part`` on an edge? By its role, or, with ``infer``, also by
    its ``J`` reference: SR-1327, the predicate the silk labels use."""
    return part.role == "connector" or (infer and is_connector_class(part))


def face_terminals(parts: list, by_ref: dict, rotations: dict, constraints, infer: bool) -> None:
    """Turn the terminal blocks bound for the column or for the edge of a constraint so that
    their openings face off the board. One whose opening is not known keeps its rotation.
    Changes ``parts``, ``by_ref`` and ``rotations``."""
    said = constraints.fixed if constraints is not None else {}
    for i, part in enumerate(parts):
        # only a listed family: a terminal's pins say nothing of its wire side, so the
        # guess from pad offsets that serves other connectors could turn one inward
        if not is_terminal(part.footprint) or opening_of(part.footprint) is None:
            continue
        edge = _edge_of(said.get(part.ref), is_connector(part, infer))
        rot = mating_rotation(part, _EDGE_OUTWARD[edge]) if edge else None
        if rot is not None:
            parts[i] = by_ref[part.ref] = replace(part, rotation_deg=rot)
            rotations[part.ref] = rot


def edge_facing_warnings(circuit, constraints, report: dict) -> list[str]:
    """The warning that names the terminal blocks the placer put on an edge, by any way, and
    whose side for the wires is not known. One that the user turned or posed stands as it is."""
    own = _edge_connector_constraints(circuit)
    said = constraints.fixed if constraints is not None else {}
    if (block := circuit.placement) is not None:
        # there the block has the last word, and a part on an edge is turned for it, also one
        # the floorplan sent there itself (#162)
        sent = (report.get("connector_arrangement") or {}).get("edges") or {}
        asked = {*own, *sent, *(r for r, c in said.items() if c.edge)} - {
            r for r, c in said.items() if _at_a_point(c)}
        edges = (asked | set(block.get("edges") or {})) - set(block.get("fixed") or {})
    else:
        column = set(report.get("connectors") or ())
        edges = {r for r in {*own, *said, *column}
                 if (r in own and r not in said) or _edge_of(said.get(r), r in column)}
    return facing_warnings(circuit.parts, edges)


def _edge_of(constraint, connector: bool) -> str | None:
    """The edge the placer puts a part on with its rotation left open: that of its
    ``constraint``, else the column's for a ``connector``. ``None`` for a part whose
    constraint names a rotation or another place."""
    c = constraint
    if c is not None:
        if c.rotation_deg is not None or _at_a_point(c):
            return None
        if c.edge is not None:
            return c.edge
        if c.region is not None or c.relative_to is not None:
            return None
    return COLUMN_EDGE if connector else None


def _at_a_point(c) -> bool:
    return c.x_mm is not None and c.y_mm is not None

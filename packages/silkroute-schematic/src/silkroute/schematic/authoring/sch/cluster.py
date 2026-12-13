"""Cluster + PortSpec — first-class layout objects (Seam B).

Today the placer treats every part as an independent point and patches
overlap residuals with K-series push-out passes; ``subsystem`` is a soft
grouping label. The architectural shift (see
~/.claude/plans/investigation-design-a-spicy-moonbeam.md) promotes a
subsystem to a packaged layout artifact: each ``Cluster`` carries its
internal layout, a bounding box, and the list of perimeter ports
(cross-cluster nets that become labels by construction).

**Seam B scope** — this file ships only the dataclass + a
mutation-free wrapper ``Cluster.pack`` around the existing
:func:`~.placement.two_phase.place_within_slot`. It does not change the
schematic emitter pipeline yet; nothing imports ``Cluster`` from the
production path. Seams C and D wire it in.

The ``Cluster.pack`` wrapper accepts the exact same inputs as
``place_within_slot``, deep-copies the seeded ``positions`` so the
caller's dict is left untouched, and returns a ``Cluster`` whose
``parts`` map carries fresh ``PartSpec`` instances with ``at_mm``
filled from the converged positions. The behavior of the underlying
slot packer is unchanged — a byte-equivalent regression test
(``tests/test_cluster_pack.py``) locks this in.

``Cluster.ports`` is an empty list in Seam B; perimeter-port computation
arrives in Seam D once cross-cluster net topology has the right
machinery.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field, replace
from typing import Literal, Optional

from silkroute.core.authoring.pcb.spec_model import PartSpec
from silkroute.parts.authoring.sch.symbol_catalog import SymbolCatalog

from .placement.two_phase import Slot, place_within_slot

PortEdge = Literal["N", "S", "E", "W"]
PortLabelKind = Literal["label", "hier", "global", "power"]


@dataclass(frozen=True)
class PortSpec:
    """One perimeter port: a net that crosses the cluster boundary.

    Seam D will populate these. Until then the field is reserved on the
    Cluster API so downstream consumers can be written against the final
    shape.
    """
    net_name: str
    pin_ref: str
    edge: PortEdge
    offset_mm: float
    label_kind: PortLabelKind


@dataclass(frozen=True)
class Cluster:
    """A packaged subsystem layout.

    Coordinates are **absolute sheet coords** as produced by
    ``place_within_slot``. Seam C will introduce ``.translated(origin)``
    callers when the sheet placer re-locates cluster rectangles; for now
    the wrapper is a faithful repackaging, no transform.
    """
    name: str
    refs: tuple[str, ...]
    parts: dict[str, PartSpec]
    bbox: tuple[float, float, float, float]   # (x_lo, y_lo, x_hi, y_hi)
    ports: tuple[PortSpec, ...] = ()

    # ----------------------------------------------------- construction

    @classmethod
    def pack(
        cls,
        *,
        name: str,
        slot: Slot,
        positions: dict[str, list[float]],
        parts_by_ref: dict[str, PartSpec],
        nets: list,
        catalog: SymbolCatalog,
        edges: list[tuple[str, str, float]],
        half_extents: dict[str, tuple[float, float]],
        pinned_positions: dict,
        high_crit_refs: set[str],
    ) -> "Cluster":
        """Mutation-free wrapper around ``place_within_slot``.

        Returns a ``Cluster`` carrying a converged ``PartSpec`` for
        every ref in ``slot.refs``. ``positions`` is deep-copied
        internally so the caller's dict is untouched — by design, this
        is the property Seam C will lean on when packing many clusters
        in parallel.

        The wrapper preserves every aspect of the underlying slot
        packer's behavior; only the *handoff* changes (returned object
        vs. mutated dict). ``tests/test_cluster_pack.py`` locks this in
        with a deep equality check against a direct ``place_within_slot``
        call on identical inputs.
        """
        local_positions = deepcopy(positions)

        place_within_slot(
            slot,
            local_positions,
            parts_by_ref,
            nets,
            catalog,
            edges,
            half_extents,
            pinned_positions,
            high_crit_refs,
        )

        # Re-package per-ref final positions as PartSpec snapshots.
        packed: dict[str, PartSpec] = {}
        for ref in slot.refs:
            base = parts_by_ref[ref]
            x, y = local_positions[ref][0], local_positions[ref][1]
            packed[ref] = replace(base, at_mm=(x, y))

        return cls(
            name=name,
            refs=tuple(slot.refs),
            parts=packed,
            bbox=_bbox_from_positions(slot.refs, local_positions, half_extents),
            ports=(),
        )

    # ----------------------------------------------------- transforms

    def with_ports(self, ports: tuple["PortSpec", ...]) -> "Cluster":
        """Return a copy carrying ``ports`` — Seam D's port computation
        happens after ``Cluster.pack`` because port assignment needs the
        full per-sheet cluster topology, not just the cluster's own
        layout. Cluster is frozen, so swap via dataclass replacement."""
        from dataclasses import replace as _replace
        return _replace(self, ports=ports)

    def translated(self, dx: float, dy: float) -> "Cluster":
        """Return a copy shifted by ``(dx, dy)`` — for Seam C sheet packing.

        Mutation-free: builds new ``PartSpec`` instances and a new
        ``Cluster``. Used when the sheet-level BSP picks a new origin for a cluster
        rectangle.
        """
        if dx == 0.0 and dy == 0.0:
            return self
        x_lo, y_lo, x_hi, y_hi = self.bbox
        new_parts = {
            ref: replace(p, at_mm=(p.at_mm[0] + dx, p.at_mm[1] + dy))
            for ref, p in self.parts.items()
        }
        return Cluster(
            name=self.name,
            refs=self.refs,
            parts=new_parts,
            bbox=(x_lo + dx, y_lo + dy, x_hi + dx, y_hi + dy),
            ports=self.ports,
        )

    # ----------------------------------------------------- accessors

    @property
    def dims(self) -> tuple[float, float]:
        x_lo, y_lo, x_hi, y_hi = self.bbox
        return (x_hi - x_lo, y_hi - y_lo)

    @property
    def aspect(self) -> float:
        w, h = self.dims
        return w / h if h > 0 else float("inf")


def _bbox_from_positions(
    refs: list[str],
    positions: dict[str, list[float]],
    half_extents: dict[str, tuple[float, float]],
) -> tuple[float, float, float, float]:
    """Union of body keepout rectangles over ``refs``."""
    if not refs:
        return (0.0, 0.0, 0.0, 0.0)
    x_lo = y_lo = float("inf")
    x_hi = y_hi = float("-inf")
    for r in refs:
        x, y = positions[r][0], positions[r][1]
        hw, hh = half_extents.get(r, (5.0, 5.0))
        x_lo = min(x_lo, x - hw)
        y_lo = min(y_lo, y - hh)
        x_hi = max(x_hi, x + hw)
        y_hi = max(y_hi, y + hh)
    return (x_lo, y_lo, x_hi, y_hi)

"""#365 — the spec's top-level ``clusters`` block: a declared cluster, as the author wrote it.

A cluster names a set of parts that belong together on the schematic page. Before this
block the only way to say so was the per-part ``subsystem`` string, which also groups the
board (``placement_prefs.group_by: "function"``) and could carry nothing else. A
declared cluster is AUTHOR intent; :attr:`PartSpec.layout_group` (SR-1992) is the
writer's record of where its grouping put a part, and is not this.

What ``parse_spec`` does with one (``silkrein.parts.authoring.pcb.cluster_parse``):

* every member's ``subsystem`` becomes the cluster's ``name``, so the sch_gd grouping
  (``layer3_judgment/grouping.py``), the sub-sheet partitioner and the real-estate sheet
  planner (``sch/cluster_sheet_planner.py``) — all of which key on ``subsystem`` — treat
  the cluster as one block and one atom;
* a member with no ``sheet`` takes the cluster's sheet (the ``sheet`` key, else the one
  sheet a member declares).

A member whose own ``subsystem`` names something else keeps that value for the BOARD:
:attr:`ClusterSpec.board_subsystems` records it, and the board tail puts it back
(:func:`board_subsystems_restored`). For such a member the cluster wins on the page only
and the board placer reads the part's own ``subsystem`` as before the block existed.

A member with NO ``subsystem`` of its own is different (#406, found in #367): the
cluster name is its effective ``subsystem`` everywhere, the BOARD included, so a cluster
over such parts DOES group them on the board (``placement_prefs.group_by: "function"``).
That is deliberate: moving a spec's ``subsystem`` strings into a ``clusters`` block is a
no-op for the page and the board alike (``test_spec_clusters_365``'s byte-identity
build). A cluster that should not group the board must list parts that each name their
own ``subsystem``.

``motif`` / ``anchor`` declare the Layer-2 motif the author expects on the parts. Stage 1
(``sch_gd/declared_motif_check.py``) checks the declaration against the engagement report;
Stage 2 (#406, ``sch_gd/declared_motif_steer.py``) makes it steer the build — or refuse it
with ``motif_not_applicable``.
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field


@dataclass
class ClusterSpec:
    """One entry of the spec's ``clusters`` list (#365)."""

    name: str
    #: member refs, in the order the author listed them
    parts: tuple[str, ...]
    #: the sheet every member lands on; ``None`` ⇒ the members' own (at most one)
    sheet: str | None = None
    #: caption for the cluster box (#406: drawn in place of ``name`` on the shipped sheet)
    title: str | None = None
    #: a registered Layer-2 motif the author expects on these parts
    motif: str | None = None
    #: the part the motif hangs on; one of ``parts``; only with ``motif``
    anchor: str | None = None
    #: ``{unit: title}``, such as ``{"U1B": "Port B"}``: what a gate of a multi-gate part does.
    #: Read by the block sheets (``silkrein.authoring.sheets``, #719), which caption it so
    sections: dict[str, str] = field(default_factory=dict)
    #: ``{ref: subsystem}`` for members whose own ``subsystem`` differs from ``name``:
    #: what the board placer keeps reading. A member with no ``subsystem`` is not here —
    #: it takes ``name`` on the board too (module docstring)
    board_subsystems: dict[str, str] = field(default_factory=dict)


def cluster_of(clusters) -> dict[str, str]:
    """``{ref: cluster name}`` over every declared cluster."""
    return {ref: c.name for c in clusters or () for ref in c.parts}


def board_subsystems_restored(circuit):
    """``circuit`` with each cluster member's OWN ``subsystem`` back where the cluster
    replaced it — the view the board placer reads. The same object when no member had
    one that differed (every spec without a ``clusters`` block)."""
    own = {ref: sub for c in getattr(circuit, "clusters", ()) or ()
           for ref, sub in c.board_subsystems.items()}
    if not own:
        return circuit
    parts = [dataclasses.replace(p, subsystem=own[p.ref]) if p.ref in own else p
             for p in circuit.parts]
    return dataclasses.replace(circuit, parts=parts)

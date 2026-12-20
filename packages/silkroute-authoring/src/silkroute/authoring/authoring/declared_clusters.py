"""#365 — the build's side of the spec's ``clusters`` block.

``parse_spec`` (in the parts package) folds the block into the members' ``subsystem`` /
``sheet`` and keeps the declaration on ``CircuitSpec.clusters``. Three things it cannot do
there are done here:

* :func:`refuse_unknown_motifs` — a declared ``motif`` must name a registered Layer-2
  motif. The registry is in the schematic package, which the parser's package may not
  import, so ``build_project`` checks the name right after the parse, before any file is
  written, and lists the registered names in the refusal.
* the board view — ``_emit_board`` hands the board tail
  ``cluster_spec.board_subsystems_restored(circuit)``: a member whose own ``subsystem``
  differs from its cluster is grouped on the board by its own (the cluster wins on the
  page only).
* :func:`stamp_declared_motifs` — the Stage-1 check (``sch_gd/declared_motif_check.py``)
  rides each sheet's result as ``declared_motifs``; this puts it on the build result,
  merged over the sub-sheets of a hierarchy, and warns for every declaration that did not
  come out ``matched``, and for a re-lay that could not clear the IC pin-label strips
  (#427). Absent when the spec declares no motif.
"""
from __future__ import annotations

import dataclasses


def refuse_unknown_motifs(circuit) -> None:
    """Raise ``ValueError`` when a cluster declares a motif nobody registered."""
    declared = [(i, c) for i, c in enumerate(getattr(circuit, "clusters", ()) or ())
                if c.motif is not None]
    if not declared:
        return
    from silkroute.schematic.authoring.sch_gd.declared_motif_check import (
        registered_motif_names,
    )
    names = registered_motif_names()
    for i, c in declared:
        if c.motif not in names:
            msg = (f"clusters[{i}] ({c.name!r}) declares motif {c.motif!r}, which is not a "
                   f"registered motif; registered: {', '.join(names)}")
            raise ValueError(msg)


def keep_declared_clusters(circuit, clusters):
    """``circuit`` with ``clusters`` back on it. The sub-sheet partitioner and the sheet
    planner rebuild ``CircuitSpec`` from its parts and nets and drop the field; without
    it the board tail could not give a member its own ``subsystem`` back. The same
    object when nothing was dropped (every spec without the block)."""
    if not clusters or getattr(circuit, "clusters", ()) == clusters:
        return circuit
    return dataclasses.replace(circuit, clusters=clusters)


def stamp_declared_motifs(result: dict, *, single: dict | None = None,
                          sub_sheets: list | None = None) -> None:
    """Hoist the per-sheet ``declared_motifs`` rows onto ``result`` (module docstring)."""
    from silkroute.schematic.authoring.sch_gd.declared_motif_check import (
        declared_motif_warnings,
    )
    from silkroute.schematic.authoring.sch_gd.declared_motif_steer import relay_warnings
    rows: list[dict] = list((single or {}).get("declared_motifs") or ())
    for sub in sub_sheets or ():
        rows += [{**r, "sheet": sub.get("name")} for r in sub.get("declared_motifs") or ()]
    if not rows:
        return
    result["declared_motifs"] = rows
    result.setdefault("warnings", []).extend(declared_motif_warnings(rows))
    for sheet in (single, *(sub_sheets or ())):
        result["warnings"].extend(relay_warnings((sheet or {}).get("lever_selection")))

"""#365 — parse the spec's top-level ``clusters`` block and fold it into the parts.

Shape (every key but ``name`` and ``parts`` optional)::

    "clusters": [
      {"name": "buck_3v3", "parts": ["U2", "L1", "C5", "C6"],
       "sheet": "power", "title": "3V3 buck",
       "motif": "lc_output_filter", "anchor": "U2"}
    ]

Refused here: a cluster that is not an object, an unknown key, a missing / empty
``name`` or ``parts``, a duplicate ``name``, a ref listed twice, an unknown ref, a ref in
two clusters, a member whose own ``sheet`` disagrees with the cluster's (or, with no
cluster ``sheet``, members declaring two different sheets), an ``anchor`` that is not a
member, and an ``anchor`` without a ``motif``.

NOT checked here: that ``motif`` names a registered Layer-2 motif. The registry lives in
the schematic package, which this one may not import (``.github/layer_ratchet.py``); the
build checks the name before anything is written
(``silkrein.authoring.authoring.declared_clusters.refuse_unknown_motifs``).

Folding (``spec_model``'s ``cluster_spec`` module says why): each member's ``subsystem``
becomes the cluster's ``name`` — the member's own value, when it differs, is recorded on
``ClusterSpec.board_subsystems`` for the board placer; a member with none takes the
cluster name on the board too (``cluster_spec``'s docstring, #406) — and a member with no
``sheet`` takes the cluster's. A spec without the key returns ``()`` and touches no part.
"""
from __future__ import annotations

import dataclasses
import re
from typing import NoReturn

from silkrein.core.authoring.pcb.cluster_spec import ClusterSpec

CLUSTER_KEYS = frozenset({"name", "parts", "sheet", "title", "motif", "anchor", "sections"})


def _refuse(msg: str) -> NoReturn:
    """A malformed block is a spec error: ``ValueError``, like every other parse refusal
    (callers catch that, not ``TypeError``)."""
    raise ValueError(msg)


def _opt_str(c: dict, key: str, i: int) -> str | None:
    val = c.get(key)
    if val is None:
        return None
    if not isinstance(val, str) or not val.strip():
        msg = f"clusters[{i}].{key} must be a non-empty string, got {val!r}"
        raise ValueError(msg)
    return val


def _sections(c: dict, i: int, refs: list[str]) -> dict[str, str]:
    """``{unit: title}``: a unit is the ref of a member and the letters of its gate."""
    raw = c.get("sections")
    if raw is None:
        return {}
    if not isinstance(raw, dict) or not all(isinstance(t, str) and t.strip() for t in raw.values()):
        _refuse(f"clusters[{i}].sections must be an object of unit names and titles")
    stray = [u for u in raw if not any(re.fullmatch(re.escape(r) + "[A-Z]+", u) for r in refs)]
    if stray:
        _refuse(f"clusters[{i}].sections names {stray}; a unit is one of its parts {refs} and the "
                "letter of the gate, such as 'U1B'")
    return dict(raw)


def _one_cluster(c, i: int, known_refs: set[str], claimed: dict[str, str]) -> ClusterSpec:
    if not isinstance(c, dict):
        _refuse(f"clusters[{i}] must be an object, got {type(c).__name__}")
    unknown = sorted(set(c) - CLUSTER_KEYS)
    if unknown:
        msg = (f"clusters[{i}] has unknown key(s) {unknown} "
               f"(accepted: {sorted(CLUSTER_KEYS)})")
        raise ValueError(msg)
    name = _opt_str(c, "name", i)
    if name is None:
        msg = f"clusters[{i}] missing required field 'name'"
        raise ValueError(msg)
    refs = c.get("parts")
    if not isinstance(refs, list) or not refs or not all(isinstance(r, str) for r in refs):
        msg = f"clusters[{i}] ({name!r}).parts must be a non-empty list of part refs"
        raise ValueError(msg)
    for ref in refs:
        if ref not in known_refs:
            msg = f"clusters[{i}] ({name!r}) names {ref!r}, which is not a part in the spec"
            raise ValueError(msg)
        if ref in claimed:
            where = ("twice" if claimed[ref] == name
                     else f"in two clusters, {claimed[ref]!r} and {name!r}")
            msg = f"clusters[{i}]: part {ref!r} is listed {where}"
            raise ValueError(msg)
        claimed[ref] = name
    motif, anchor = _opt_str(c, "motif", i), _opt_str(c, "anchor", i)
    if anchor is not None and motif is None:
        msg = f"clusters[{i}] ({name!r}) has an 'anchor' but no 'motif' for it to anchor"
        raise ValueError(msg)
    if anchor is not None and anchor not in refs:
        msg = f"clusters[{i}] ({name!r}) anchor {anchor!r} is not one of its parts {refs}"
        raise ValueError(msg)
    return ClusterSpec(name=name, parts=tuple(refs), sheet=_opt_str(c, "sheet", i),
                       title=_opt_str(c, "title", i), motif=motif, anchor=anchor,
                       sections=_sections(c, i, refs))


def _cluster_sheet(cluster: ClusterSpec, i: int, members: list) -> str | None:
    """The one sheet every member lands on, or ``None`` when nobody names one."""
    own = sorted({p.sheet for p in members if p.sheet is not None})
    if cluster.sheet is not None:
        clash = sorted({p.ref for p in members
                        if p.sheet is not None and p.sheet != cluster.sheet})
        if clash:
            msg = (f"clusters[{i}] ({cluster.name!r}) puts its parts on sheet "
                   f"{cluster.sheet!r}, but {clash} declare(s) another sheet "
                   f"({sorted({p.sheet for p in members if p.ref in clash})})")
            raise ValueError(msg)
        return cluster.sheet
    if len(own) > 1:
        msg = (f"clusters[{i}] ({cluster.name!r}) members declare different sheets {own}; "
               "a cluster stays on one page — give the cluster a 'sheet' or drop the "
               "members' own")
        raise ValueError(msg)
    return own[0] if own else None


def parse_clusters(raw, parts: list) -> tuple[tuple[ClusterSpec, ...], list]:
    """``(clusters, parts)`` — the parsed block and the part list with it folded in.

    ``raw`` absent (``None``) ⇒ ``((), parts)`` with ``parts`` the same list object."""
    if raw is None:
        return (), parts
    if not isinstance(raw, list):
        _refuse(f"'clusters' must be a list, got {type(raw).__name__}")
    known = {p.ref for p in parts}
    claimed: dict[str, str] = {}
    names: set[str] = set()
    clusters: list[ClusterSpec] = []
    for i, c in enumerate(raw):
        cluster = _one_cluster(c, i, known, claimed)
        if cluster.name in names:
            msg = f"clusters[{i}]: cluster name {cluster.name!r} is used twice"
            raise ValueError(msg)
        names.add(cluster.name)
        clusters.append(cluster)
    folded = list(parts)
    out: list[ClusterSpec] = []
    for i, cluster in enumerate(clusters):
        members = set(cluster.parts)
        sheet = _cluster_sheet(cluster, i, [p for p in folded if p.ref in members])
        board = {p.ref: p.subsystem for p in folded
                 if p.ref in members and p.subsystem not in (None, cluster.name)}
        folded = [dataclasses.replace(
            p, subsystem=cluster.name, sheet=p.sheet if p.sheet is not None else sheet)
            if p.ref in members else p for p in folded]
        out.append(dataclasses.replace(cluster, sheet=sheet, board_subsystems=board))
    return tuple(out), folded


def clusters_on_sheet(raw, local_refs) -> list:
    """The raw ``clusters`` block narrowed to the parts of one sub-sheet's slice of the spec
    (the hierarchy emitter's ``_subset_spec_dict_for_sheet``): a cluster with no member
    here is dropped, and one whose ``anchor`` is elsewhere loses ``motif`` / ``anchor``
    so the slice still parses. A declared cluster is one atom, so normally it is either
    whole on the sheet or absent."""
    out = []
    for c in raw if isinstance(raw, list) else ():
        if not isinstance(c, dict):
            out.append(c)          # malformed: left for the parse to refuse
            continue
        refs = [r for r in c.get("parts") or () if r in local_refs]
        if not refs:
            continue
        narrowed = {**c, "parts": refs}
        if c.get("anchor") is not None and c["anchor"] not in local_refs:
            narrowed.pop("anchor")
            narrowed.pop("motif", None)
        out.append(narrowed)
    return out

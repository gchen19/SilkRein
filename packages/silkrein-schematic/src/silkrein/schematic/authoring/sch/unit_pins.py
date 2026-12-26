"""Schematic pins on a multi-unit part: one pin per placed unit (#716).

A multi-unit part in the per-unit form is one spec entry per placed unit, all sharing
a ref, and every entry may carry its own ``sch_at_mm`` / ``sch_rotation_deg``. The
pipeline keys each unit's body by its placement alias ``<ref>#u<unit>``
(``multi_unit_instances``), so that is the name ``sch_pins`` pins it by. This module is
the translation, both ways:

* :func:`pin_names` names each spec entry as the pipeline will.
* :func:`with_unit_nodes` gives the re-pose a circuit whose net nodes name the same
  bodies; read with the real ref, a unit owns no pad and its wires stay behind.
* :func:`emitted_poses` reads the written sheet, where every unit carries the shared
  Reference and its own ``(unit N)``, back into those names.
* :func:`unit_spec_poses` is what the lock records of a pinned unit, so a changed unit
  pose releases the previous build's poses as a changed part pose does.
* :func:`unit_box` is what a pinned unit covers on the sheet: its own drawing, not the
  whole symbol's.
* :func:`drawn_as_one` is the one overlap two pinned units may have.

A circuit with no per-unit part comes back as the same object from
:func:`with_unit_nodes` and is named by ref everywhere, so nothing else changes.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Collection
from pathlib import Path

from silkrein.core import sexpr

from .multi_unit_instances import _expand_multi_unit_instances, bond_common_pin_renderings

__all__ = [
    "changed_units",
    "drawn_as_one",
    "emitted_poses",
    "pin_names",
    "unit_box",
    "unit_name",
    "unit_refs",
    "unit_spec_poses",
    "with_unit_nodes",
]

_SAME_MM = 0.05
#: ``parse_body_bbox``'s box for a drawing with no geometry in it.
_NOTHING_DRAWN = (-1.27, -1.27, 1.27, 1.27)


def unit_name(ref: str, unit) -> str:
    """The placement alias of one unit, as ``draw`` spells it."""
    return f"{ref}#u{int(unit or 1)}"


def unit_refs(circuit) -> frozenset[str]:
    """The refs the circuit places as one entry per unit."""
    count = Counter(p.ref for p in circuit.parts)
    return frozenset(r for r, n in count.items() if n > 1)


def pin_names(circuit) -> list[tuple[str, object]]:
    """``[(name, part)]`` in spec order: the ref, or the alias of a per-unit entry."""
    multi = unit_refs(circuit)
    return [(unit_name(p.ref, p.unit) if p.ref in multi else p.ref, p)
            for p in circuit.parts]


def unit_spec_poses(circuit) -> dict[str, str]:
    """``{alias: pose key}`` of the pinned units (``lockfile.spec_pose_keys``'s form).
    A unit without a ``sch_*`` key is absent: its lock entry stays as it was."""
    from ..lockfile import spec_pose_keys
    return {name: next(iter(spec_pose_keys([p]).values())) for name, p in pin_names(circuit)
            if name != p.ref and (getattr(p, "sch_at_mm", None) is not None
                                  or getattr(p, "sch_rotation_keyed", False))}


def changed_units(prior_parts: dict, circuit) -> list[str]:
    """The units whose pin was added, moved or dropped since the lock was written."""
    now = unit_spec_poses(circuit)
    units = {name for name, p in pin_names(circuit) if name != p.ref}
    return sorted(u for u in units & set(prior_parts)
                  if prior_parts[u].spec_pose != now.get(u))


def with_unit_nodes(circuit, catalog):
    """``circuit`` with its per-unit entries and their net nodes under the aliases, a
    pin common to every unit on each of them. The same object with no per-unit part."""
    expanded, alias = _expand_multi_unit_instances(circuit, catalog)
    return bond_common_pin_renderings(expanded, catalog, alias) if alias else circuit


def emitted_poses(sch_path: Path | str, multi: Collection[str]) -> dict:
    """``{name: ((x, y), rotation)}`` of the placed parts of a ``.kicad_sch``, a unit of
    a ref in ``multi`` under its alias. ``{}`` for a file that cannot be read."""
    try:
        root = sexpr.load(Path(sch_path))
    except Exception:
        return {}
    out = {}
    for node in root:
        if not isinstance(node, list) or sexpr.tag_of(node) != "symbol":
            continue
        at = sexpr.first(node, "at")
        ref = next((str(p[2]) for p in node
                    if isinstance(p, list) and sexpr.tag_of(p) == "property"
                    and len(p) >= 3 and p[1] == "Reference"), "")
        if at is None or len(at) < 3 or not ref or ref.startswith("#"):
            continue
        unit = sexpr.first(node, "unit")
        name = unit_name(ref, unit[1] if unit is not None else 1) if ref in multi else ref
        out[name] = ((float(at[1]), float(at[2])), float(at[3]) if len(at) >= 4 else 0.0)
    return out


def _tips(part, at, rot, catalog) -> list[tuple[float, float]]:
    from dataclasses import replace

    from ..sch_gd._util import _lib_id
    from .geometry import pin_world_position
    lib = _lib_id(part)
    posed = replace(part, at_mm=at, rotation_deg=rot)
    return [pin_world_position(posed, pad, catalog)[:2]
            for pad in catalog.pin_numbers(lib)
            if catalog.pin_unit(lib, pad) == int(part.unit or 1)]


def unit_box(part, at, rot, catalog) -> tuple[float, float, float, float] | None:
    """World box of the body of the ONE unit ``part`` (an alias ref) places at
    ``(at, rot)``; the span of its pins for a unit with nothing drawn (an op-amp's
    supply pins). ``None`` when ``part`` is not one unit of a multi-unit symbol."""
    from ..sch_gd._util import _lib_id
    from .geometry import _apply_mirror, rotate_2d, unit_body_extent
    if "#u" not in part.ref:
        return None
    try:
        lib = _lib_id(part)
        ext = unit_body_extent(catalog, lib, int(part.unit or 1)) \
            if catalog.is_multi_unit(lib) else None
        if ext is None:
            return None
        if tuple(ext) == _NOTHING_DRAWN:
            points = _tips(part, at, rot, catalog)
        else:
            points = []
            for lx, ly in ((ext[0], ext[1]), (ext[0], ext[3]), (ext[2], ext[1]),
                           (ext[2], ext[3])):
                mx, my = _apply_mirror(lx, ly, getattr(part, "mirror", None))
                x, y = rotate_2d(mx, -my, rot)
                points.append((at[0] + x, at[1] + y))
        xs, ys = zip(*points, strict=True)
    except Exception:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def drawn_as_one(a, b, pose_a, pose_b, catalog) -> bool:
    """May pinned units ``a`` and ``b`` share a pose? Only as the usual drawing of an
    op-amp's supply unit on one of its gates: one position, one rotation, and no pin of
    one on a pin of the other. ``a`` / ``b`` are the pipeline's parts (alias refs)."""
    if pose_a != pose_b or a.ref.rpartition("#u")[0] != b.ref.rpartition("#u")[0] \
            or "#u" not in a.ref:
        return False
    try:
        tips_a, tips_b = (_tips(p, *pose_a, catalog) for p in (a, b))
    except Exception:
        return False
    return not any(abs(ax - bx) <= _SAME_MM and abs(ay - by) <= _SAME_MM
                   for ax, ay in tips_a for bx, by in tips_b)

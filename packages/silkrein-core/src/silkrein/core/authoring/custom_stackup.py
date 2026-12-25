"""#704 — say that a stackup is custom, and that it is lopsided.

The controlled-impedance height solve, a copper weight or a thickness target can
move a published stackup's layers. What is then written into the board is no
stackup the fab lists, so "select <entry> when ordering" is the wrong instruction:
the entry is a different laminate. :func:`custom_stackup` says which layers moved
and :func:`custom_order_note` what to do about it instead.

:func:`stackup_asymmetry` compares the layers with their mirror image. A height
solve moves the dielectric under the target's layer only, so a 4-layer board gets
one thick and one thin outer prepreg. Every published table here is symmetric,
and a board that is not can bow as it cools from lamination.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Sequence

    from .board_spec_model import StackupLayer

#: Two mirrored layers this far apart (of the thicker one) are reported. A choice,
#: not a fab's figure: published tables are at 0, a height solve is far above it.
ASYMMETRY_MIN_REL = 0.05

_BY_HEIGHT_SOLVE = "controlled_impedance"


def heights_moved(base: Sequence[StackupLayer], emitted: Sequence[StackupLayer]) -> bool:
    """True when a layer height differs by more than the catalog comparison's
    tolerance: a board whose targets are all differential back-solves nothing."""
    from .fab_stackup_catalog import _THICKNESS_EQ_MM
    return len(base) != len(emitted) or any(
        abs(a.thickness_mm - b.thickness_mm) > _THICKNESS_EQ_MM
        for a, b in zip(base, emitted, strict=False))


def custom_stackup(base: Sequence[StackupLayer], emitted: Sequence[StackupLayer],
                   entry: str | None, source: str, changed_by: list[str]) -> dict:
    """``{entry, source, changed_by, changes: [{layer, from_mm, to_mm}]}``: how the
    emitted layers differ from the stackup they started as (``entry`` is ``None``
    when that was the spec's own list or the generic table)."""
    from .fab_stackup_catalog import _THICKNESS_EQ_MM
    return {"entry": entry, "source": source, "changed_by": list(changed_by),
            "changes": [
                {"layer": a.name, "from_mm": round(a.thickness_mm, 4),
                 "to_mm": round(b.thickness_mm, 4)}
                for a, b in zip(base, emitted, strict=False)
                if abs(a.thickness_mm - b.thickness_mm) > _THICKNESS_EQ_MM]}


def _base_name(custom: dict) -> str:
    return custom["entry"] or ("board.stackup" if custom["source"] == "explicit"
                               else "the generic stackup")


def _changes_text(custom: dict) -> str:
    moved = ", ".join(f"{c['layer']} {c['from_mm']:g} -> {c['to_mm']:g} mm"
                      for c in custom["changes"])
    return f"{' and '.join(custom['changed_by'])} changed {_base_name(custom)}" + (
        f" ({moved})" if moved else "")


def custom_order_note(custom: dict, fab_profile: str) -> str:
    """What to order when no published stackup is the board's."""
    knobs = [k for k in custom["changed_by"] if k != _BY_HEIGHT_SOLVE]
    steps = [f"drop {' and '.join(knobs)}"] if knobs else []
    if _BY_HEIGHT_SOLVE in custom["changed_by"]:
        steps.append("set board.impedance_solve: 'width' to solve trace widths instead of heights")
    base = _base_name(custom)
    not_as = f"Do not order it as {base}: ask" if custom["entry"] else "Ask"
    return (f"this is a custom stackup: {_changes_text(custom)}, and {fab_profile}'s fab "
            f"lists no stackup with these layers. {not_as} the fab whether it can build "
            f"these heights, or keep {base} ({' and '.join(steps)})")


def stackup_asymmetry(stackup: Sequence[Any]) -> dict | None:
    """The mirrored layer pairs whose heights differ by more than
    :data:`ASYMMETRY_MIN_REL`, worst first; ``None`` for a symmetric stackup."""
    layers = [lay for lay in stackup if lay.kind in ("copper", "dielectric")]
    pairs = []
    for top, bottom in zip(layers[:len(layers) // 2], reversed(layers), strict=False):
        a, b = float(top.thickness_mm), float(bottom.thickness_mm)
        thicker = max(a, b)
        if top.kind == bottom.kind and thicker > 0 and (
                abs(a - b) / thicker > ASYMMETRY_MIN_REL):
            pairs.append({"layers": [top.name, bottom.name],
                          "thickness_mm": [round(a, 4), round(b, 4)],
                          "difference_pct": round(100.0 * abs(a - b) / thicker, 1)})
    pairs.sort(key=lambda p: -p["difference_pct"])
    return {"pairs": pairs} if pairs else None


def asymmetry_warning(asymmetry: dict) -> str:
    said = "; ".join(
        f"{p['layers'][0]} is {p['thickness_mm'][0]:g} mm and its mirror "
        f"{p['layers'][1]} is {p['thickness_mm'][1]:g} mm" for p in asymmetry["pairs"])
    return (f"the stackup is not symmetric about the board's centre: {said}. A lopsided "
            f"laminate can bow and twist, and a trace width solved on one outer layer has "
            f"another impedance on the other")


def stackup_warnings(provenance: dict) -> list[str]:
    """The build warnings for a :func:`.board_spec_rules.stackup_provenance`."""
    out = []
    custom = provenance.get("custom_stackup")
    if custom:
        out.append(f"stackup: {custom_order_note(custom, provenance['fab_profile'])}")
    if provenance.get("asymmetry"):
        out.append(f"stackup: {asymmetry_warning(provenance['asymmetry'])}")
    return out

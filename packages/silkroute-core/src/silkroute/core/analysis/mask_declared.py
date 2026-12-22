"""SR-3305 — a solder mask a caller DECLARES, and the stackup text that carries it.

The synthesis paths that build their own board (the IFA, the distributed
elements) take the mask as a small dict and write it into the ``(stackup)``
they emit, in the form :func:`.tline.parse_stackup` reads back — so the board
declares what its copper was solved under, and every reader and every openEMS
export of that file sees the same coat.
"""
from __future__ import annotations

from typing import Any

from silkroute.core import sexpr

from .tline import SolderMask, declared_mask, mask_material

__all__ = ["mask_dict", "mask_of", "stackup_mask_layers", "stackup_mask_lines"]


def mask_of(spec: Any) -> SolderMask | None:
    """A :class:`SolderMask` from what a caller declares: ``None``, a
    ``SolderMask``, or ``{"thickness_mm", "epsilon_r" | "eps_r"[,
    "over_laminate_mm"]}``. A dict that does not give both a positive
    thickness and a dielectric constant of at least 1 raises: a half-declared
    mask is never read as bare copper."""
    if spec is None or isinstance(spec, SolderMask):
        return spec
    if not isinstance(spec, dict):
        msg = f"a solder mask is a dict or None, got {type(spec).__name__}"
        raise TypeError(msg)
    eps = spec.get("epsilon_r", spec.get("eps_r"))
    found = declared_mask(spec.get("thickness_mm"), eps,
                          over_laminate_mm=spec.get("over_laminate_mm"))
    if found is None or found.eps_r < 1.0:
        msg = ("a declared solder mask needs thickness_mm > 0 and epsilon_r >= 1 "
               f"(got {spec!r})")
        raise ValueError(msg)
    return found


def mask_dict(mask: SolderMask | None) -> dict | None:
    """``mask`` as the dict :func:`mask_of` takes (``epsilon_r`` spelling)."""
    if mask is None:
        return None
    out = {"thickness_mm": mask.thickness_mm, "epsilon_r": mask.eps_r}
    if mask.over_laminate_mm is not None:
        out["over_laminate_mm"] = mask.over_laminate_mm
    return out


def stackup_mask_lines(mask: SolderMask | None, indent: str = "\t\t\t"
                       ) -> tuple[list[str], list[str]]:
    """``(the F.Mask entry, the B.Mask entry)`` of a hand-built ``(stackup)``,
    each a list of zero or one line: put the first before ``F.Cu`` and the
    second after ``B.Cu``. Empty lists when no mask is declared, so an
    undeclared board's text does not change."""
    if mask is None:
        return [], []
    material = mask_material(mask)
    tail = (f'(thickness {mask.thickness_mm:g}) '
            + (f'(material "{sexpr.escape(material)}") ' if material else "")
            + f'(epsilon_r {mask.eps_r:g}))')
    return ([f'{indent}(layer "F.Mask" (type "Top Solder Mask") {tail}'],
            [f'{indent}(layer "B.Mask" (type "Bottom Solder Mask") {tail}'])


def stackup_mask_layers(mask: SolderMask | None, indent: str = "\t\t") -> list[str]:
    """The ``(layers …)`` table rows for the two mask layers; ``[]`` when no
    mask is declared."""
    if mask is None:
        return []
    return [f'{indent}(38 "B.Mask" user)', f'{indent}(39 "F.Mask" user)']

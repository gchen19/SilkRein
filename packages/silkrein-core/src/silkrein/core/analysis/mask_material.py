"""SR-3151 — a solder-mask ``material`` that no longer states the second thickness.

KiCad's ``(stackup)`` holds one ``(thickness)`` per mask layer; a fab such as
JLCPCB publishes two (over the copper, over the laminate). The second rides in
the layer's free-text ``(material "solder mask, 0.03048 mm over laminate")``
(:func:`.tline.mask_material`) and is read back with a pattern. That string is
shown in KiCad's Board Setup and can be edited there; until SR-3151 a board
whose string no longer matched was read as a one-thickness mask and nothing
said so.

The storage did not change. What changed is the read: when the string gives no
second thickness and the board itself says there should be one, the mask
carries a ``material_warning`` — the layer, the string found, and the figure
used instead — and every reader that reports the mask reports it.

**When a board "should have one".** Only the ``.kicad_pcb`` is read, so the
evidence is what the file holds:

* ``fab_catalog`` — the board's copper and dielectric layers equal a published
  catalog stackup whose fab publishes a separate over-laminate thickness, and
  either the mask layer carries SOME material string (the emitter writes none
  on a one-thickness mask, so a string that is not ours was put there by hand),
  or its thickness and dielectric constant are exactly the fab's published
  ones (the layer is what the emitter writes, minus the string);
* ``other_mask_layer`` — the other mask layer of the same board still states
  one;
* ``material_text`` — the string is a near miss: it names the laminate or the
  substrate, or gives a length "over" something.

A mask with none of these never had a second thickness as far as the file can
show, and stays quiet. **Blind spot:** a board whose two-thickness mask came
from a spec on a stackup no fab publishes, with BOTH strings replaced by text
that names neither a laminate nor a length, is indistinguishable from a board
that declared one thickness; it is read as one thickness without a warning.
"""
from __future__ import annotations

import dataclasses
import re
from collections.abc import Mapping, Sequence
from typing import Any

#: ``code`` of the structured warning.
CODE = "mask_material_unparsed"
#: The key a result carries the structured warnings under, when there are any.
RESULT_KEY = "solder_mask_warnings"

_NEAR_MISS_RE = re.compile(
    r"laminate|substrate|[0-9]\s*(?:mm|um|µm|mil|mils)\b.*\bover\b", re.IGNORECASE)
_EQ_MM = 5e-4       # the catalog comparison's own thickness tolerance
_EQ_EPS = 5e-3      # … and its dielectric-constant tolerance


def _published(stack: Sequence[Any]) -> tuple[str, Any] | None:
    """``(entry name, published SolderMask)`` of the first catalog stackup the
    board's layers equal whose fab publishes an over-laminate thickness."""
    from ..authoring.fab_stackup_catalog import (
        CatalogError,
        compare_with_catalog,
        load_catalog,
    )
    n = sum(1 for ly in stack if ly.kind == "copper")
    if n < 2 or not all(ly.eps_r for ly in stack if ly.kind == "dielectric"):
        return None
    try:
        catalog = load_catalog()
    except CatalogError:
        return None
    for entry in catalog.values():
        mask = entry.mask() if entry.layers == n else None
        if (mask is not None and mask.over_laminate_mm is not None
                and compare_with_catalog(stack, [entry])["status"] == "exact"):
            return entry.name, mask
    return None


def _evidence(name: str, mask: Any, material: str | None, published: tuple[str, Any] | None,
              others: Mapping[str, Any]) -> tuple[str, str, float | None] | None:
    """``(evidence, in words, the expected over-laminate mm)`` — why the layer
    should state a second thickness — else ``None``."""
    if published is not None:
        entry, pub = published
        as_published = (abs(mask.thickness_mm - pub.thickness_mm) <= _EQ_MM
                        and abs(mask.eps_r - pub.eps_r) <= _EQ_EPS)
        if material or as_published:
            why = (f"the board's layers equal {entry}, whose fab publishes "
                   f"{pub.over_laminate_mm:g} mm over the laminate")
            return "fab_catalog", why, pub.over_laminate_mm
    for other, m in others.items():
        if other != name and m.over_laminate_mm is not None:
            why = (f"{other} of the same board states {m.over_laminate_mm:g} mm "
                   f"over the laminate")
            return "other_mask_layer", why, m.over_laminate_mm
    if material and _NEAR_MISS_RE.search(material):
        why = ("the string reads like a second thickness that the reader's "
               "pattern does not match")
        return "material_text", why, None
    return None


def _warning(name: str, mask: Any, material: str | None,
             found: tuple[str, str, float | None]) -> dict:
    evidence, why, expected = found
    t = mask.thickness_mm
    shown = "no (material)" if not material else f'(material "{material}")'
    fix = ("" if expected is None else
           f' Restore it with (material "solder mask, {expected:g} mm over laminate").')
    return {
        "code": CODE, "layer": name, "material": material or None,
        "evidence": evidence, "expected_over_laminate_mm": expected,
        "using": {"over_copper_mm": t, "over_laminate_mm": t,
                  "basis": "the layer's one (thickness), over the copper and "
                           "over the laminate"},
        "message": (
            f"{name}: {shown} does not state the solder-mask thickness over "
            f'the laminate ("<x> mm over laminate"), and {why}. Using '
            f"{t:g} mm — the layer's (thickness) — over the laminate as well "
            f"as over the copper, which changes the masked impedance of a "
            f"narrow outer-layer line (1-3 % on JLCPCB's coat).{fix}"),
    }


def flag_unparsed(masks: dict[str, Any], materials: Mapping[str, str | None],
                  parsed: Mapping[str, bool], stack: Sequence[Any]) -> dict[str, Any]:
    """``masks`` (mask layer name -> declared ``SolderMask``) with a
    ``material_warning`` on each layer whose ``material`` gave no second
    thickness (``parsed[name]`` false) on a board that should state one.
    ``stack`` is the board's copper + dielectric layers."""
    pending = [n for n in masks if not parsed.get(n)]
    if not pending:
        return masks
    published = _published(stack)
    out = dict(masks)
    for name in pending:
        material = str(materials.get(name) or "").strip() or None
        found = _evidence(name, masks[name], material, published, masks)
        if found is not None:
            out[name] = dataclasses.replace(
                masks[name], material_warning=_warning(name, masks[name], material, found))
    return out


def mask_warnings(stackup: Sequence[Any]) -> list[dict]:
    """The structured warnings of a parsed stackup's masks, top layer first."""
    return [ly.mask.material_warning for ly in stackup
            if ly.kind == "copper" and getattr(ly, "mask", None) is not None
            and ly.mask.material_warning is not None]


def mask_warning_messages(stackup: Sequence[Any]) -> list[str]:
    """:func:`mask_warnings` as the sentences a ``warnings`` list carries."""
    return [w["message"] for w in mask_warnings(stackup)]


def mask_warning_keys(stackup: Sequence[Any]) -> dict:
    """``{"solder_mask_warnings": [...]}`` for a result, ``{}`` when quiet."""
    found = mask_warnings(stackup)
    return {RESULT_KEY: found} if found else {}

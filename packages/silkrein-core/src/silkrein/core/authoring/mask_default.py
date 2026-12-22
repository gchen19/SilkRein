"""SR-3500 — which solder mask an antenna or a distributed element is solved under.

The 12-11 decision. An antenna ships under mask (bare or thinly tinned copper
corrodes and wears), and SR-3305 made the rigs and the width solves follow a
DECLARED mask — but nothing declared one unless the caller did. The rule every
surface that builds its own board now follows, through :func:`choose_mask`:

1. **the caller's mask wins** — a ``{"thickness_mm", "epsilon_r"[,
   "over_laminate_mm"]}`` dict (or a ``SolderMask``) is the coat; ``False`` (or
   ``"none"`` / ``"bare"``) states that the copper is bare, and is believed;
2. else, with a **``fab_profile``**, the coat is the one that fab PUBLISHES —
   thickness and dielectric constant from the stackup catalogue
   (``analysis/data/fab_stackups.json``), as ``build_project`` reads it since
   SR-3120. Nothing is assumed for a profile whose fab publishes none;
3. else the copper is **bare, and every result says so** in ``warnings``.

A surface that reads a board somebody else wrote (the antenna gate, the
chip-antenna check) does not choose: the board's stackup is the declaration.
:func:`board_bare_warning` is the same warning for a board that declares no
mask — including the one KiCad writes by default, a mask layer with a
thickness and no ``epsilon_r``, which is solved as bare copper.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..analysis.mask_declared import mask_dict, mask_of
from ..analysis.tline import SolderMask

__all__ = ["BARE", "MASKED", "RESULT_KEY", "MaskChoice", "board_bare_warning",
           "board_bare_warnings", "choose_mask", "half_declared_masks", "is_explicit_bare"]

#: The key a result carries the choice under (``MaskChoice.to_dict``).
RESULT_KEY = "solder_mask_basis"
MASKED, BARE = "masked", "bare_copper"

#: How a caller states "no mask" where ``None`` means "not stated".
_BARE_WORDS = ("none", "bare", "bare_copper", "no_mask")

_WHY = ("An antenna or a distributed element ships under solder mask, and the "
        "coat lowers its resonance: an untuned 2.9 GHz IFA read 1.6 % lower "
        "under JLCPCB's coat.")
_HOW = ("Pass fab_profile=<a list_fab_profiles key> for that fab's published "
        "coat, or the mask itself (thickness_mm + epsilon_r); state "
        "solder_mask=False if the copper really is bare.")


def is_explicit_bare(spec: Any) -> bool:
    """``True`` when ``spec`` is a caller's explicit "no mask"."""
    if spec is False:
        return True
    return isinstance(spec, str) and spec.strip().lower() in _BARE_WORDS


@dataclass(frozen=True)
class MaskChoice:
    """What :func:`choose_mask` settled, and why."""
    mask: SolderMask | None
    #: ``"caller"`` | ``"caller_bare"`` | ``"fab_catalog"`` | ``"undeclared"``
    source: str
    fab_profile: str | None = None
    #: The catalogue entry the published coat was read from.
    entry: str | None = None
    published: dict | None = None
    #: Why an undeclared mask stayed undeclared.
    reason: str | None = None

    @property
    def basis(self) -> str:
        return BARE if self.mask is None else MASKED

    @property
    def warning(self) -> str | None:
        """The sentence a result's ``warnings`` carries; ``None`` unless the
        copper is bare because nobody declared anything."""
        if self.source != "undeclared":
            return None
        return f"BARE COPPER — no solder mask is modelled: {self.reason}. {_WHY} {_HOW}"

    def as_dict(self) -> dict | None:
        """The mask as the dict a ``solder_mask`` argument takes."""
        return mask_dict(self.mask)

    def to_dict(self) -> dict:
        out: dict = {"basis": self.basis, "source": self.source,
                     "solder_mask": self.as_dict()}
        if self.fab_profile is not None:
            out["fab_profile"] = self.fab_profile
        if self.entry is not None:
            out["entry"] = self.entry
        if self.published:
            out.update(self.published)
        if self.reason is not None:
            out["reason"] = self.reason
        return out

    def label(self, result: dict) -> dict:
        """Put the choice on ``result`` (:data:`RESULT_KEY`) and, when the
        copper is bare by default, its warning — once."""
        result[RESULT_KEY] = self.to_dict()
        warning = self.warning
        if warning and warning not in result.setdefault("warnings", []):
            result["warnings"].append(warning)
        return result


def _published(profile) -> tuple[Any, Any] | None:
    """``(catalogue entry, its published SolderMask)`` for ``profile``: the
    first of its default, then offered, catalogue stackups whose fab publishes
    a coat. A fab's mask is one record for all its stackups."""
    from .fab_stackup_catalog import get_stackup
    names = [*profile.default_stackup_names.values(),
             *(n for offered in profile.offered_stackups.values() for n in offered)]
    for name in dict.fromkeys(names):
        entry = get_stackup(name)
        mask = entry.mask()
        if mask is not None:
            return entry, mask
    return None


def choose_mask(solder_mask: Any = None, fab_profile: str | None = None) -> MaskChoice:
    """The solder mask to solve under (module docstring). ``solder_mask`` is
    the caller's: ``None`` (not stated), a mask dict / ``SolderMask``,
    ``False`` / ``"none"`` (bare, stated), or a :class:`MaskChoice` already
    made (returned as is, so an outer entry point's choice reaches the inner
    ones unchanged). Raises ``ValueError`` on an unknown ``fab_profile`` and on
    a mask that is not one or is half declared."""
    if isinstance(solder_mask, MaskChoice):
        return solder_mask
    if is_explicit_bare(solder_mask):
        return MaskChoice(None, "caller_bare", fab_profile)
    if solder_mask is not None:
        try:
            return MaskChoice(mask_of(solder_mask), "caller", fab_profile)
        except TypeError as exc:      # one error type for every entry point
            raise ValueError(str(exc)) from exc
    if fab_profile is None:
        return MaskChoice(None, "undeclared", reason=(
            "none was declared and no fab_profile was given"))
    from .board_spec_fabs import get_fab_profile
    profile = get_fab_profile(fab_profile)
    found = _published(profile)
    if found is None:
        return MaskChoice(None, "undeclared", profile.key, reason=(
            f"fab_profile {profile.key!r} has no catalogue stackup with a "
            f"published solder-mask thickness and dielectric constant, and "
            f"none is assumed"))
    entry, mask = found
    record = entry.solder_mask or {}
    return MaskChoice(mask, "fab_catalog", profile.key, entry.name, {
        k: record[k] for k in ("source_url", "retrieved", "published_as") if k in record})


def half_declared_masks(doc: list) -> dict[str, float]:
    """``{mask layer: thickness_mm}`` for the mask layers of a loaded board's
    ``(stackup)`` that give a thickness and NO ``epsilon_r`` — what KiCad and
    the minimal emitter write. Such a layer declares no mask (SR-3120)."""
    from .. import sexpr
    setup = sexpr.first(doc, "setup")
    stackup = sexpr.first(setup, "stackup") if setup is not None else None
    out: dict[str, float] = {}
    for child in stackup or ():
        if sexpr.tag_of(child) != "layer" or len(child) < 2:
            continue
        name = str(child[1]).strip('"')
        thickness = sexpr.value_of(child, "thickness")
        if (name in ("F.Mask", "B.Mask") and thickness is not None
                and sexpr.value_of(child, "epsilon_r") is None):
            out[name] = float(thickness)
    return out


def board_bare_warnings(pcb_path: Any) -> list[str]:
    """:func:`board_bare_warning` as the zero or one sentence a report's
    ``warnings`` list takes."""
    found = board_bare_warning(pcb_path)
    return [found] if found else []


def board_bare_warning(pcb_path: Any) -> str | None:
    """The bare-copper warning for a check or a solve of a board FILE:
    ``None`` when its stackup declares a solder mask on an outer layer, else
    why nothing is read or solved under one — a stackup with no mask, or one
    whose mask layers state a thickness and no ``epsilon_r``."""
    from .. import sexpr
    from ..analysis.tline import stackup_from_doc
    doc = sexpr.load(pcb_path)
    if any(ly.kind == "copper" and ly.mask is not None for ly in stackup_from_doc(doc)):
        return None
    half = half_declared_masks(doc)
    if half:
        layers = ", ".join(f"{n} (thickness {t:g} mm)" for n, t in sorted(half.items()))
        reason = (f"the board's stackup gives {layers} no epsilon_r — what KiCad "
                  f"writes by default — and a mask with no dielectric constant "
                  f"declares nothing a solve can draw")
    else:
        reason = "the board's stackup declares no solder mask"
    return (f"BARE COPPER — no solder mask is modelled: {reason}. {_WHY} Declare "
            f"the fab's coat on F.Mask / B.Mask (a thickness and an epsilon_r) "
            f"and run this again.")

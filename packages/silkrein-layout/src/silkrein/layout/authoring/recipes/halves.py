"""SR-1488 — a recipe is at least two levers: the PLACEMENT half and the COPPER half.

SR-1362's 21-recipe census showed the two halves earn very differently — `adp5052`
is placement −8.9 % / area −14.0 % but raw **+16.5 %** (its whole advantage is
the pours and stitching it declares), and `tps546c25` is the mirror
(placement +21.4 %, raw +5.8 %). Scoring a recipe as one number hides that, and
a recipe whose placement half loses to inference cannot be demoted without a way
to name which half lost.

This module is the *view* SR-1488 item 1 asks for: a declared classification of
every ``LayoutRecipe`` field, plus :func:`split_recipe` to materialise either
half with the other's fields cleared.

## The classification is DECLARED, and each entry cites its consumer

A generated split would bake in whichever grep the author happened to run —
and that grep is wrong. ``conditional`` looks unconsumed to
``grep -rn '\\.conditional\\b'`` (it appears only in ``schema.py``), but
``datasheet_intent.py:788`` reads it as
``getattr(bound.recipe, "conditional", None)``. Field-name greps miss ``getattr``
access, so the mapping below is reviewed rather than derived, in the shape SR-766's
``intent_consumers`` uses for the same reason.

⚠ ``BOTH`` is not a hedge. ``hot_loop`` is read by ``recipes/placement_suite.py``
(placement) AND ``pcb/stitching.py`` + ``pcb/via_pad_shorts.py`` (copper); a
census that assigned it to one half would credit the wrong lever. The census
(item 2) must treat a BOTH field as present in both arms, not split between them.
"""
from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from .schema import LayoutRecipe

#: Which lever each declared field belongs to.
#:
#:   "placement" — constrains where parts GO
#:   "copper"    — declares copper that is stamped/poured/stitched
#:   "both"      — genuinely read by both halves (see the module note)
#:   "identity"  — selects/labels the recipe; not a lever at all
RECIPE_HALVES: dict[str, str] = {
    # --- identity: what this recipe IS, not what it asks for ---------------
    "part_match": "identity",       # recipes/selector — which parts match
    "name": "identity",
    "pin_map": "identity",          # pin-function keying; every consumer needs it
    "datasheet_ref": "identity",    # ⚠ see below — a REF, resolved per half
    "intent_ref": "identity",       # ⚠ same
    # --- placement ----------------------------------------------------------
    "companions": "placement",      # recipes/compiler, considerations_grader
    "keepout": "placement",         # pcb/board_emit — rule areas that bar placement
    "keepouts": "placement",
    # --- copper -------------------------------------------------------------
    "pours": "copper",              # recipes/compiler, pour_grader
    "local_power_pours": "copper",  # recipes/binder — post-route F.Cu islands
    "guard_ring": "copper",         # its own docstring: "A copper feature"
    # --- placement (cont.) --------------------------------------------------
    "intent_gap_mm": "placement",       # recipes/compiler — the tight radius
    "rank_wrap_overflow": "placement",  # compiler + pcb/board_placer (SR-1372)
    "loop_orient_trial": "placement",   # compiler + pcb/board_placer (SR-1511) —
                                        # re-places the board per candidate cap
                                        # rotation; touches no copper
    "tight_decaps": "placement",        # compiler + pcb/board_placer
    "split_cap_roles_by_value": "placement",  # recipes/binder — which cap takes
                                        # which companion slot (SR-1226 / SR-1436)
    # --- copper (cont.) -----------------------------------------------------
    "thermal_via_field": "copper",      # authoring/recipe_stamps — stamped vias
    # --- both (cont.) -------------------------------------------------------
    "electricals": "both",              # binder + considerations_grader +
                                        # datasheet_intent — feeds placement
                                        # limits AND copper sizing
    "layout_considerations": "both",    # project_builder drives the
                                        # considerations objective (placement)
                                        # and considerations_grader scores copper
    # --- both ---------------------------------------------------------------
    "hot_loop": "both",             # placement_suite AND stitching/via_pad_shorts
    "wide_nets": "both",            # compiler (widths at place) + route/pour graders
    "conditional": "both",          # datasheet_intent.py:788, via getattr — scores
                                    # a placement predicate about copper separation
}

#: TRY003 keeps long messages out of the raise, but the guidance here IS the
#: feature — a future author who adds a lever needs to be told *why* guessing
#: from the field name is unsafe. So the text lives here and the raise cites it.
_UNCLASSIFIED = (
    "LayoutRecipe.{name} has no entry in RECIPE_HALVES — classify it "
    "(placement / copper / both / identity) with the consumer that reads it. "
    "Do NOT guess from the name: `conditional` reads as unconsumed "
    "to a field-name grep and is read via getattr."
)
_BAD_HALF = "half must be one of {halves}, got {got!r}"
_NO_DEFAULT = (
    "LayoutRecipe.{name} has no default, so the {half!r} arm cannot clear it — "
    "it must be identity or {half}, not the other half."
)

#: The halves a caller may ask :func:`split_recipe` for.
HALVES = ("placement", "copper")


def classify(field_name: str) -> str:
    """The half ``field_name`` belongs to. Raises on an unclassified field so a
    new lever cannot silently join whichever arm the census happens to build."""
    try:
        return RECIPE_HALVES[field_name]
    except KeyError:
        raise KeyError(_UNCLASSIFIED.format(name=field_name)) from None


def fields_for(half: str) -> tuple[str, ...]:
    """Declared fields that the given half's arm carries — its own plus BOTH
    plus identity (a recipe with no ``part_match`` matches nothing)."""
    if half not in HALVES:
        raise ValueError(_BAD_HALF.format(halves=HALVES, got=half))
    return tuple(sorted(
        f for f, kind in RECIPE_HALVES.items()
        if kind in (half, "both", "identity")))


def split_recipe(recipe: LayoutRecipe, half: str) -> LayoutRecipe:
    """``recipe`` with the OTHER half's fields reset to their defaults.

    Identity and BOTH fields are kept in both arms — that is the point of the
    classification. The result is a real ``LayoutRecipe``, so it binds, compiles
    and grades through the ordinary path with no census-only code path.
    """
    keep = set(fields_for(half))
    defaults = {}
    for f in dataclasses.fields(recipe):
        if f.name in keep:
            continue
        if f.default is not dataclasses.MISSING:
            defaults[f.name] = f.default
        elif f.default_factory is not dataclasses.MISSING:  # type: ignore[misc]
            defaults[f.name] = f.default_factory()          # type: ignore[misc]
        else:
            raise TypeError(_NO_DEFAULT.format(name=f.name, half=half))
    return dataclasses.replace(recipe, **defaults)

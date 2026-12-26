"""``FAB_PROFILES`` and its lookups.

The figures are data: ``fab_data/<manufacturer>.toml``, read by
:mod:`.fab_profile_data`, each with its page, its date and, where a build is more
careful than the manufacturer, both values. ``$SILKREIN_FAB_PROFILES`` names a
directory of further files (:mod:`.fab_user_profiles`).

Split out of :mod:`board_spec` (SR-1684); re-exported there.
"""
from __future__ import annotations

from typing import Optional

from .board_spec_profiles import (
    FabProfile,
)
from .fab_capabilities import data_age, fab_floor, looser_than_published, published_figures
from .fab_data_fields import PACKAGES
from .fab_profile_data import DATA_DIR, FabFile, load_fab_file, model_values
from .fab_stackup_catalog import get_stackup

_BUILT_IN = ("jlcpcb", "generic", "oshpark", "pcbway")


def _load_built_in() -> dict[str, FabFile]:
    return {name: load_fab_file(DATA_DIR / f"{name}.toml", built_in=True)
            for name in _BUILT_IN}


_FILES = _load_built_in()

#: Every known profile by key. One dict for the life of the process: a user file's
#: profiles are added to it in place, so every module that imported it sees them.
FAB_PROFILES: dict[str, FabProfile] = dict(sorted(
    ((key, p) for f in _FILES.values() for key, p in f.profiles.items()),
    key=lambda kp: next(f.order[kp[0]] for f in _FILES.values() if kp[0] in f.order)))


def _group(maker: str, *names: str) -> dict:
    """Capability groups of a built-in file as ``FabProfile`` keyword arguments."""
    groups = _FILES[maker].groups
    return model_values({k: cap for name in names for k, cap in groups[name].items()})


_JLC_PANEL = _group("jlcpcb", "panel")
_JLC_FLOORS = _group("jlcpcb", "standard", "panel")
_JLC_ADVANCED_FLOORS = _group("jlcpcb", "microvia", "advanced", "panel")
_PCBWAY_HDI_FLOORS = _group("pcbway", "hdi")

_DEFAULT_PROFILE_KEY = "generic_2layer"

# Imperial passive package sizes, LARGEST → SMALLEST — the axis the assembly
# capability (``FabProfile.min_component_size_metric``) is ordered on (SR-371).
# The min-passive assembly check tracked in SR-352 keys on this ordering.
_PASSIVE_SIZE_ORDER: tuple[str, ...] = PACKAGES


def can_assemble_package(profile: FabProfile, package: str) -> Optional[bool]:
    """Can ``profile``'s assembly line place an imperial passive ``package``?

    Returns ``True``/``False`` by comparing against
    its ``min_component_size_metric``, the published one where the profile has
    one, on :data:`_PASSIVE_SIZE_ORDER`
    (a fab can place any package no smaller than its floor). ``None`` when the
    profile makes no assembly claim (``min_component_size_metric is None``) or
    ``package`` is not a recognized imperial size — the caller decides how to
    treat an unknown (the SR-352 min-passive check surfaces it rather than
    silently passing). Assembly capability is deliberately distinct from the
    copper-clearance floor: a fab may etch an 01005 land yet not place the part.
    """
    floor = fab_floor(profile, "min_component_size_metric")
    if floor is None or package not in _PASSIVE_SIZE_ORDER \
            or floor not in _PASSIVE_SIZE_ORDER:
        return None
    return _PASSIVE_SIZE_ORDER.index(package) <= _PASSIVE_SIZE_ORDER.index(floor)


def list_fab_profiles(profile: str | None = None, *,
                      stackup_rows: bool = True) -> list[dict]:
    """JSON-friendly catalog of fab profiles for the MCP surface.

    ``profile`` narrows the listing to one key (unknown raises, like
    :func:`get_fab_profile`). ``stackup_rows=False`` keeps each offered
    stackup's name, thickness, copper weights and source but drops its
    per-layer rows (SR-2553).

    The attributes are what a build uses; ``published`` is what the manufacturer
    states, ``looser_than_published`` the minimums a build may go under. With one
    ``profile``, ``figures`` has every figure with its page, date and conditions."""
    out: list[dict] = []
    for p in ([get_fab_profile(profile)] if profile is not None
              else FAB_PROFILES.values()):
        out.append({
            "key": p.key,
            "display_name": p.display_name,
            "supported_layers": list(p.supported_layers),
            "min_track_width_mm": p.min_track_width_mm,
            "min_clearance_mm": p.min_clearance_mm,
            "min_via_diameter_mm": p.min_via_diameter_mm,
            "min_via_drill_mm": p.min_via_drill_mm,
            "min_annular_ring_mm": p.min_annular_ring_mm,
            "min_via_annular_ring_floor_mm": p.min_via_annular_ring_floor_mm,
            "min_hole_mm": p.min_hole_mm,
            "min_pad_hole_mm": p.min_pad_hole_mm,
            "copper_weight_oz": p.copper_weight_oz,
            "controlled_impedance": p.controlled_impedance,
            "min_silk_text_height_mm": p.min_silk_text_height_mm,
            "min_silk_stroke_mm": p.min_silk_stroke_mm,
            "min_silk_clearance_mm": p.min_silk_clearance_mm,
            # HDI / advanced-technology + assembly axes (SR-371).
            "min_microvia_diameter_mm": p.min_microvia_diameter_mm,
            "min_microvia_drill_mm": p.min_microvia_drill_mm,
            "supports_via_in_pad": p.supports_via_in_pad,
            "min_hole_clearance_mm": p.min_hole_clearance_mm,
            "min_hole_clearance_floor_mm": p.min_hole_clearance_floor_mm,
            "min_component_size_metric": p.min_component_size_metric,
            # Electrical-test axis (SR-761). Empty ``test_methods`` = no claim.
            "test_methods": list(p.test_methods),
            "default_test_method": p.default_test_method,
            # Panelization minimums (SR-759) — what a PanelSpec is checked against.
            "min_panel_rail_mm": p.min_panel_rail_mm,
            "min_panel_gap_mm": p.min_panel_gap_mm,
            "min_panel_tab_mm": p.min_panel_tab_mm,
            "min_panel_edge_clearance_mm": p.min_panel_edge_clearance_mm,
            "vscore_min_board_thickness_mm": p.vscore_min_board_thickness_mm,
            "vscore_max_board_thickness_mm": p.vscore_max_board_thickness_mm,
            "mouse_bite_hole_mm": p.mouse_bite_hole_mm,
            "mouse_bite_pitch_mm": p.mouse_bite_pitch_mm,
            "panel_tooling_hole_mm": p.panel_tooling_hole_mm,
            "max_panel_size_mm": (list(p.max_panel_size_mm)
                                  if p.max_panel_size_mm else None),
            **_component_hole_listing(p),
            **_stackup_listing(p, rows=stackup_rows),
            "published": published_figures(p),
            "looser_than_published": looser_than_published(p),
        })
        if profile is not None and p.capabilities is not None:
            out[-1]["figures"] = {n: c.to_dict() for n, c in
                                  sorted(p.capabilities.entries.items())}
    return out


def _component_hole_listing(p: FabProfile) -> dict:
    """The minimums a build writes for component holes, on a profile that has them."""
    return {name: value for name in ("min_pth_annular_ring_mm", "min_pth_hole_to_track_mm")
            if (value := getattr(p, name)) is not None}


def _stackup_listing(p: FabProfile, *, rows: bool = True) -> dict:
    """The stackup half of a ``list_fab_profiles`` row (SR-2553): the default
    per layer count (and whether it is a published fab stackup or the generic
    table), plus every offered catalog entry with its per-layer rows and its
    source."""
    offered: dict[str, list[dict]] = {}
    for n, names in sorted(p.offered_stackups.items()):
        offered[str(n)] = [
            get_stackup(name).to_dict() if rows else get_stackup(name).summary()
            for name in names]
    defaults: dict[str, dict] = {}
    for n in p.supported_layers:
        name = p.default_stackup_names.get(n)
        defaults[str(n)] = {"source": "fab_catalog" if name else "generic",
                            "entry": name, "published_stackup": bool(name)}
    # SR-2556: a fab-named profile that emits the generic table for a count
    # says so here, not only in its display_name.
    unpublished = [n for n in p.supported_layers
                   if n not in p.default_stackup_names]
    return {"default_stackups": defaults, "offered_stackups": offered,
            "published_stackup": not unpublished,
            "unpublished_layer_counts": unpublished,
            "names_a_fab": p.names_a_fab}


def get_fab_profile(key: Optional[str], *, layers: int | None = None) -> FabProfile:
    """Resolve a profile key; ``None`` → the generic default. Unknown → error.

    A fab's own name (``"jlcpcb"``) resolves to its profile for ``layers``
    (:mod:`.fab_profile_name`, the one resolver every tool shares).
    """
    from .fab_profile_name import resolve_fab_profile_name
    return FAB_PROFILES[resolve_fab_profile_name(key, layers).key]


def fab_data_ages(profile: str | None = None) -> dict[str, dict | None]:
    """:func:`.fab_capabilities.data_age` per profile. Apart from the listing
    because it changes every day and the listing is hashed (design records)."""
    keys = [get_fab_profile(profile).key] if profile is not None else list(FAB_PROFILES)
    return {key: data_age(FAB_PROFILES[key]) for key in keys}


from .fab_user_profiles import register_user_profiles  # noqa: E402  (needs FAB_PROFILES)

register_user_profiles()

"""Design-rule resolution for a ``BoardSpec`` against a fab profile, and the un-solved base
stackup.

Split out of :mod:`board_spec` (SR-1684); re-exported there.
"""
from __future__ import annotations

from typing import Optional

from .board_spec_fabs import (
    _DEFAULT_PROFILE_KEY,
    FAB_PROFILES,
    get_fab_profile,
)
from .board_spec_model import (
    BoardSpec,
    DesignRules,
    StackupLayer,
)
from .board_spec_stackup import (
    _resolve_copper_weights,
    _stackup_nlayer,
    solve_target_thickness,
)


def point_in_polygon(polygon: list[tuple[float, float]],
                     x: float, y: float) -> bool:
    """True if ``(x, y)`` lies inside ``polygon`` (ray-casting, even-odd rule).

    A point exactly on an edge may read either way — fine for the coarse
    placement-containment checks this supports (it is NOT a robust geometric
    predicate). Handles convex and concave polygons alike; the outline is
    treated as implicitly closed.
    """
    n = len(polygon)
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = polygon[i]
        xj, yj = polygon[j]
        if (yi > y) != (yj > y):
            x_cross = (xj - xi) * (y - yi) / (yj - yi) + xi
            if x < x_cross:
                inside = not inside
        j = i
    return inside


def resolve_design_rules(board: BoardSpec) -> DesignRules:
    """Merge the board's explicit rules over the fab profile floors/defaults.

    Returns a fully-populated :class:`DesignRules` (no ``None`` fields) — the
    floors come from the profile, the emitted ``default_*`` geometry from the
    board override or the profile default.
    """
    profile = get_fab_profile(board.fab_profile)
    dr = board.design_rules or DesignRules()

    def pick(override: Optional[float], floor: float) -> float:
        return floor if override is None else override

    return DesignRules(
        min_track_width_mm=pick(dr.min_track_width_mm, profile.min_track_width_mm),
        min_clearance_mm=pick(dr.min_clearance_mm, profile.min_clearance_mm),
        min_via_diameter_mm=pick(dr.min_via_diameter_mm, profile.min_via_diameter_mm),
        min_via_drill_mm=pick(dr.min_via_drill_mm, profile.min_via_drill_mm),
        min_annular_ring_mm=pick(dr.min_annular_ring_mm, profile.min_annular_ring_mm),
        min_hole_mm=pick(dr.min_hole_mm, profile.min_hole_mm),
        min_hole_to_hole_mm=pick(dr.min_hole_to_hole_mm, profile.board_hole_to_hole_mm),
        min_hole_clearance_mm=pick(dr.min_hole_clearance_mm, profile.min_hole_clearance_mm),
        default_track_width_mm=pick(dr.default_track_width_mm, profile.default_track_width_mm),
        default_clearance_mm=pick(dr.default_clearance_mm, profile.default_clearance_mm),
        default_via_diameter_mm=pick(dr.default_via_diameter_mm, profile.default_via_diameter_mm),
        default_via_drill_mm=pick(dr.default_via_drill_mm, profile.default_via_drill_mm),
    )


def consistent_min_via_diameter(dr: DesignRules) -> float:
    """The smallest via diameter the resolved floors permit together (SR-2093):
    the diameter floor, raised to the smallest drill a via may have (the
    stricter of the via-drill and through-hole floors — KiCad checks a via's
    drill against the latter) plus the annular ring on both sides."""
    drill = max(dr.min_via_drill_mm, dr.min_hole_mm)
    return round(max(dr.min_via_diameter_mm,
                     drill + 2.0 * dr.min_annular_ring_mm), 4)


def board_design_rules(board: BoardSpec) -> dict:
    """The ``.kicad_pro`` ``design_settings.rules`` dict for ANY board (SR-1256):
    the resolved fab floors, in KiCad's key names, so ``kicad-cli pcb drc``
    checks the board against the fab it is going to instead of KiCad's
    built-in defaults. Merged under :func:`hdi_design_rules` (which relaxes the
    via floors for a microvia escape) by the project builder.

    SR-2093: ``min_via_diameter`` is emitted as the smallest via the OTHER floors
    allow, ``max(diameter floor, drill floor + 2 x annular floor)``. The JLC
    profile's 0.45 diameter with a 0.30 drill and a 0.13 annulus cannot all
    hold (a 0.45 / 0.30 via has a 0.075 ring), and KRT steps a via down to the
    board's ``min_via_diameter`` raised field-by-field — it laid 0.45 / 0.30
    vias that DRC then reds for ``annular_width``. The derived floor is what
    the annulus rule already enforces, so it forbids no legal via."""
    dr = resolve_design_rules(board)
    return {
        "min_clearance": dr.min_clearance_mm,
        "min_track_width": dr.min_track_width_mm,
        "min_via_diameter": consistent_min_via_diameter(dr),
        "min_via_annular_width": dr.min_annular_ring_mm,
        "min_through_hole_diameter": dr.min_hole_mm,
        "min_hole_to_hole": dr.min_hole_to_hole_mm,
        # SR-1455: explicit, so a router that reads the project (KRT) enforces
        # the same copper-to-hole rule KiCad's DRC applies by default.
        "min_hole_clearance": dr.min_hole_clearance_mm,
    }


def hdi_design_rules(board: BoardSpec) -> Optional[dict]:
    """The ``.kicad_pro`` ``design_settings.rules`` dict for an HDI/microvia board,
    or ``None`` when the board's fab profile has no microvia capability.

    The via-in-pad escape stamps a laser microvia (``(type micro)``, 0.30 mm Ø /
    0.15 mm drill). KiCad's *default* DRC constraints (min_via_annular_width 0.1,
    min_through_hole_diameter 0.3) reject it, so the HDI board must declare its real
    fab limits explicitly: the microvia min-geometry from the profile, a microvia
    annular floor (the via's own 0.075 mm annulus), and a microvia-compatible
    via-diameter floor. Emitted only for HDI boards ⇒ a standard board's .kicad_pro
    is unchanged. The microvia is checked against ``min_microvia_*``; the relaxed
    ``min_via_annular_width``/``min_via_diameter`` still pass every standard via this
    board carries (return/wide/sense vias at 0.6/0.3 mm → 0.15 mm annulus)."""
    profile = get_fab_profile(board.fab_profile)
    if profile.min_microvia_diameter_mm is None or profile.min_microvia_drill_mm is None:
        return None
    # Microvia annular floor: half the (diameter − drill) the escape produces.
    # ``min_via_annular_width`` is board-wide in KiCad, so use this finer floor.
    micro_annulus = round((0.30 - 0.15) / 2.0, 4)   # the escape via's annulus = 0.075
    return {
        "min_microvia_diameter": profile.min_microvia_diameter_mm,
        "min_microvia_drill": profile.min_microvia_drill_mm,
        "min_via_annular_width": micro_annulus,
        "min_via_diameter": min(profile.min_microvia_diameter_mm, profile.min_via_diameter_mm),
        "min_through_hole_diameter": profile.min_hole_mm,
    }


def _base_stackup(board: BoardSpec) -> list[StackupLayer]:
    """The explicit board stackup, or the fab profile's default for this layer
    count — *before* any controlled-impedance height solving, but *after* the
    SR-92 copper-weight resolution and target-thickness solve (copper weights
    change the copper heights the thickness solver must budget around, so the
    order matters). Raises if neither stack source is available (e.g.
    unsupported layer count) or the thickness target is infeasible.

    When none of the new knobs are set, this returns the source stack object
    unchanged (the byte-identity fast path)."""
    if board.stackup:
        stack = board.stackup
    elif board.fab_stackup is not None:
        stack = _named_fab_stackup(board).to_layers()
    elif (selected := _selected_entry_name(board)) is not None:
        # SR-2556: the knobs picked the fab's own table for this copper weight /
        # thickness — emit it as published, never re-weighted or re-scaled.
        from .fab_stackup_catalog import get_stackup
        return get_stackup(selected).to_layers()
    else:
        profile = get_fab_profile(board.fab_profile)
        stack = profile.default_stackups.get(board.layers)
        if stack is None:
            # Fall back to the generic profile's stack for the layer count.
            stack = FAB_PROFILES[_DEFAULT_PROFILE_KEY].default_stackups.get(
                board.layers)
        if stack is None:
            # No hand-tuned stack for this count: build the symmetric generic
            # one (N >= 8 — the 2/4/6 stacks above are always found first).
            stack = _stackup_nlayer(board.layers)
    stack = _resolve_copper_weights(board, stack)
    if board.target_thickness_mm is not None:
        stack = solve_target_thickness(stack, board.target_thickness_mm)
    return stack


def _selected_entry_name(board: BoardSpec) -> str | None:
    """The offered entry ``target_thickness_mm`` / ``copper_weight_oz`` /
    ``inner_copper_weight_oz`` select (SR-2556), else ``None``."""
    from .fab_stackup_select import select_catalog_entry

    sel = select_catalog_entry(board)
    return sel["entry"] if sel else None


def _named_fab_stackup(board: BoardSpec):
    """The catalog entry ``board.fab_stackup`` names (SR-2553). It must be one
    the board's fab profile offers for this layer count — a name is a claim
    about what the fab will build."""
    from .fab_stackup_catalog import get_stackup

    profile = get_fab_profile(board.fab_profile)
    offered = profile.offered_stackups.get(board.layers, ())
    if board.fab_stackup not in offered:
        msg = (f"board.fab_stackup {board.fab_stackup!r} is not a "
               f"{board.layers}-layer stackup {profile.key} offers "
               f"(offered: {list(offered)})")
        raise ValueError(msg)
    return get_stackup(board.fab_stackup)


def stackup_provenance(board: BoardSpec) -> dict:
    """Where the board's stackup comes from (SR-2553) — reported next to
    ``board_thickness_mm`` on the build result.

    ``source`` is ``"explicit"`` (the spec's own ``stackup`` list),
    ``"fab_catalog"`` (a published fab stackup: the profile's default, or the
    one ``fab_stackup`` names — ``entry`` names it, ``source_url`` /
    ``retrieved`` cite it, and ``assumed`` lists every emitted value the fab
    did not publish) or ``"generic"`` (the repo's generic table: no published
    stackup is behind it).

    ``order_note`` is present when the entry is NOT what the fab builds for an
    order that names no stackup: the board's numbers hold only if that entry
    is selected at order time. On an entry a knob modified it says instead that
    the stackup is custom and must not be ordered by the entry's name (#704).

    ``modified_by`` names the spec knobs that then changed the layers
    (``copper_weight_oz``, ``target_thickness_mm``, ``controlled_impedance``);
    a catalog entry modified by one is no longer the stackup the fab
    published, and ``catalog_match`` says how far it moved.
    ``custom_stackup`` (on a profile that names a fab) lists the layers that
    moved, and ``asymmetry`` the mirrored layers that differ
    (:mod:`.custom_stackup`); each is present only when there is something to say.
    ``catalog_match`` compares the stackup that is actually emitted with the
    profile's offered entries (see
    :func:`fab_stackup_catalog.compare_with_catalog`); ``None`` when the
    profile offers none.

    ``solder_mask`` (SR-3120) is the mask the board DECLARES — its thickness
    over the copper, dielectric constant, the over-laminate thickness when the
    fab states one, and ``source`` (``"spec"`` | ``"fab_catalog"`` with the page
    and retrieval date) — or ``None``. A declared mask is written into the
    board's mask layers, and outer-layer impedance is then read and solved
    under it; with ``None`` every outer-layer figure is bare copper.

    ``published_stackup`` (SR-2556) is ``True`` when a catalog entry is
    emitted as published, ``False`` for the generic table or an entry a knob
    then modified, ``None`` for an
    explicit one (``catalog_match`` judges that). ``catalog_selection`` is
    present when ``target_thickness_mm`` / copper weights were set on a
    catalog profile: the entry they SELECTED (emitted as published) or, with
    ``entry: None``, why none matched and the default was re-derived
    (:func:`fab_stackup_select.select_catalog_entry`).
    """
    from .board_spec_impedance import resolve_stackup  # cycle: impedance -> rules
    from .custom_stackup import (
        custom_order_note,
        custom_stackup,
        heights_moved,
        stackup_asymmetry,
    )
    from .fab_stackup_catalog import compare_with_catalog, get_stackup
    from .fab_stackup_select import select_catalog_entry
    from .impedance_width import back_solves_heights

    profile = get_fab_profile(board.fab_profile)
    selection = select_catalog_entry(board)
    selected = selection["entry"] if selection else None
    entry_name = None
    if not board.stackup:
        entry_name = (board.fab_stackup or selected
                      or profile.default_stackup_names.get(board.layers))
    base = (board.stackup
            or (get_stackup(entry_name).to_layers() if entry_name
                else profile.default_stackups.get(board.layers)))
    out: dict = {
        "source": ("explicit" if board.stackup
                   else "fab_catalog" if entry_name else "generic"),
        "entry": entry_name,
        "fab_profile": profile.key,
        # SR-2556: false = the generic table, which no fab published.
        "published_stackup": (None if board.stackup
                              else entry_name is not None),
    }
    # SR-3120: the solder mask the board declares (the spec's, or the one the
    # catalog entry's fab publishes) — ``None`` = undeclared, bare copper.
    from .board_spec_mask import mask_declaration
    out["solder_mask"] = mask_declaration(board)
    if selection is not None:
        out["catalog_selection"] = selection
    offered = [get_stackup(n)
               for n in profile.offered_stackups.get(board.layers, ())]
    if entry_name:
        entry = get_stackup(entry_name)
        out["source_url"] = entry.source_url
        out["retrieved"] = entry.retrieved
        out["assumed"] = entry.assumed_summary()
        fab_default = next((e.name for e in offered if e.fab_default), None)
        if not entry.fab_default and fab_default:
            out["order_note"] = (
                f"select {entry_name} when ordering: {profile.key}'s fab "
                f"builds {fab_default} for an order that names no stackup")
    modified: list[str] = []
    if selected is None:   # a selected entry is emitted as published
        if (base is not None
                and _resolve_copper_weights(board, base) is not base):
            modified.append("copper_weight_oz")
        if board.target_thickness_mm is not None:
            modified.append("target_thickness_mm")
    emitted = resolve_stackup(board)
    if back_solves_heights(board) and heights_moved(_base_stackup(board), emitted):
        modified.append("controlled_impedance")
    out["modified_by"] = modified
    if entry_name is not None and modified:   # moved off the published table
        out["published_stackup"] = False
    out["catalog_match"] = (
        compare_with_catalog(emitted, offered)
        if profile.offered_stackups else None)
    if modified and profile.names_a_fab:
        custom = custom_stackup(base or _base_stackup(board), emitted, entry_name,
                                out["source"], modified)
        out["custom_stackup"] = custom
        if entry_name is not None:
            out["order_note"] = custom_order_note(custom, profile.key)
    lopsided = stackup_asymmetry(emitted)
    if lopsided:
        out["asymmetry"] = lopsided
    return out

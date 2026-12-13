"""Phase 17 D3 — compile a bound datasheet recipe into the shipped emitters.

The binder (:mod:`.binder`) resolves a generic recipe to a design's refs/nets;
this compiler fans a :class:`~.binder.BoundRecipe` out to the Phase-16/17
emitters that already exist:

* **companions → relative placement anchors** (D2): each companion becomes a
  ``Constraint`` that pins it near its IC power pad.
* **keepout → switcher keep-out + crosstalk clearance** (C2/C3): the SW↔I2C rule
  is already turnkey (SW auto-detected by net name), so the compiler just *flags*
  that the existing emitters should run.
* **pours → GND/power planes** (B′.2): flags the pour emitter; the full
  per-net/per-layer stack (PGND on In2, SW island on In3, …) is **D5** — until
  then this maps onto the shipped GND-return + power-plane pour.
* **gnd_stitch → stitch/return vias** (B′.3): flags the stitch emitter.

The compiler is the orchestration seam: it produces a ``Constraints`` object
(merged into placement) plus a set of *flags* the caller OR-s with its explicit
`build_project` arguments. ``wide_nets`` (ampacity widening of SW) is **deferred**
— it needs a per-net width override the current current-driven path doesn't
expose; the compiler reports it as a warning rather than silently dropping it.

Relative anchors are emitted **soft** by default (``hard_anchors=False``): several
companions hug one IC, and hard-pinning caps on adjacent pins collides (the D2
packing caveat), whereas soft anchors seed tight and let the legalizer resolve —
overlap-free, DRC-clean. Pass ``hard_anchors=True`` for the tightest single-pin
pin-down.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from silkroute.core.constraints import SCHEMA_VERSION, Constraint, Constraints

from .binder import BoundRecipe, bind_recipe
from .schema import GROUND_ROLE_ALIASES, LayoutRecipe, library_recipe, load_recipe

# The inner copper an ``inner_layer`` wide-net drops onto (the datasheet's
# "second inner layer"). In2 is the standard 4-layer choice (In1 is the GND
# return plane); on a 2-layer board the island pour skips + reports the missing
# layer (graceful) and the via array no-ops.
# SR-92 audit note: this is a *recipe* constant tuned to the datasheets' golden
# 4-layer stack, deliberately NOT derived from ``board_spec.assign_planes``
# (recipes emit explicit ``pour_specs``, which bypass the N-layer plane
# policy). On an N≥8 policy stack In2.Cu is the power slot — revisit if
# recipes ever target high-layer-count boards.
_WIDE_INNER_LAYER = "In2.Cu"


@dataclass
class CompiledRecipes:
    """The result of compiling every recipe bound to a circuit."""
    constraints: Constraints                  # relative-anchor placement anchors
    wants_keepout: bool = False               # emit switcher keep-out + crosstalk
    wants_pours: bool = False                 # recipe declares pours
    wants_power_plane: bool = False           # a non-ground pour is present
    wants_stitch: bool = False                # emit GND stitch / return vias
    # Phase 17 D5: resolved per-net/per-layer pour list (the datasheet plane
    # stack) — ``[{net, layers, style}]`` for build_pcb's ``pour_specs``.
    pour_specs: list[dict] = field(default_factory=list)
    # Phase 17 wide-traces: resolved per-net trace-width overrides (the datasheet
    # "wide SW / VOUT trace") — ``{net: width_mm | None}``; ``None`` ⇒ the
    # net-class emitter picks a wide default (a multiple of the fab track).
    width_overrides: dict = field(default_factory=dict)
    # Phase 17 T2: nets to drop to a second inner layer — ``[{net, top, inner,
    # min_vias}]``. The island pours are already in ``pour_specs``; this records
    # where ``generate_wide_net_vias`` should stitch F.Cu↔inner with a via array.
    wide_via_specs: list[dict] = field(default_factory=list)
    # Phase 17 session 7: resolved keep-out specs — ``[(aggressor_net,
    # [victim_nets])]`` from each recipe's ``keepout``. Threaded into build_pcb so
    # the switcher keep-out zone bars the recipe's *explicit* victims (e.g. an
    # IC's SDA/SCL away from SW), not only the generic board-sensitive set (which
    # omits a digital I2C bus → the recipe keepout would otherwise emit nothing).
    keepout_specs: list = field(default_factory=list)
    bound: list[BoundRecipe] = field(default_factory=list)
    anchored_refs: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    # SR-1011: which placement reference actually DROVE each bound IC's companions.
    # ``place_to_match_datasheet``'s headline precise-angle mode engages only for
    # ``datasheet_ref``, and exactly ONE bundled recipe declares one — every other
    # recipe silently degrades to ``side_hint``. Without this the caller cannot
    # tell the two apart: it gets a ``datasheet_grade`` either way.
    # ``[{ic_ref, part, mode, offset_anchored, side_hint_anchored, degraded_from}]``
    # with ``mode`` in {"intent_ref", "datasheet_ref", "side_hint"}.
    placement_modes: list[dict] = field(default_factory=list)


def _as_recipe(src: "LayoutRecipe | dict | str | Path") -> LayoutRecipe:
    """Resolve a recipe source: object, dict, bundled-library name, or file path."""
    if isinstance(src, LayoutRecipe):
        return src
    if isinstance(src, dict):
        return load_recipe(src)
    s = str(src)
    # A bare name (no path separator / .json) → try the bundled library first.
    if "/" not in s and not s.endswith(".json") and not Path(s).exists():
        return library_recipe(s)
    return load_recipe(src)


def _companion_net_pad(circuit, ref: str, net: str) -> "Optional[str]":
    """The companion's pad number on ``net`` — the one to face the IC pin (E2)."""
    for n in circuit.nets:
        if n.name == net:
            for (r, pad) in n.nodes:
                if r == ref:
                    return str(pad)
    return None


def _anchor_for(bc, *, hard: bool, face_pad: "Optional[str]", on_hot_loop: bool = False,
                loop_orient: bool = False,
                face_pad2: "Optional[str]" = None,
                tight: bool = False, tuck_bare: bool = False,
                rank_wrap: bool = False) -> Constraint:
    """A relative placement Constraint pinning a bound companion to its IC pin,
    with E2 connection-aware orientation (rotate so ``face_pad`` faces the pin).

    T5: when the companion declares a ``between`` role *and* it resolved to a
    second IC pin + a pad on that net, emit a *between-pins* anchor (the cap
    bridges ``ic_pin`` and ``between_pin``); otherwise the single-pin D2 anchor.

    ``tight`` (recipe ``tight_decaps``) legalizes this side_hint companion at the
    BARE courtyard — no routing-channel inflation — so the legalizer keeps it at
    its bare pin-local target instead of spreading it off the pin. Decouples the
    bare-pack tightness from the intent-realizer's *direction* (intent_ref), so a
    flexible decaps-close board reaches the hand's tucked gaps (M6→0) without
    committing to a datasheet figure."""
    between = bc.between_pin if face_pad2 else None
    reason = (f"recipe: {bc.role} on {bc.net_role} between "
              f"{bc.ic_ref}.{bc.ic_pin}+{between}" if between
              else f"recipe: {bc.role} on {bc.net_role} near {bc.ic_ref}.{bc.ic_pin}")
    return Constraint(
        ref=bc.ref,
        relative_to=bc.ic_ref,
        relative_pin=bc.ic_pin,
        max_dist_mm=bc.max_dist_mm,
        side=bc.side,
        lock=hard,
        orient=True,
        face_pad=face_pad,
        relative_pin2=between,
        face_pad2=face_pad2 if between else None,
        relative_order=bc.order,
        side_hint=bc.side_hint,
        role=bc.role,
        tight=tight,
        tuck_bare=tuck_bare,
        rank_wrap=rank_wrap,
        on_hot_loop=on_hot_loop,
        loop_orient=loop_orient,
        reason=reason,
    )


def _datasheet_anchor(bc, offset: tuple[float, float], *, hard: bool,
                      face_pad: "Optional[str]", tight: bool = False,
                      on_hot_loop: bool = False) -> Constraint:
    """A datasheet-slot offset anchor (Phase 19 D1) that drives a companion to its
    slot's precise angle. The offset (from :func:`datasheet_anchor_offsets`) is
    pin-relative but resolves to the IC pad-centroid + (angle, radius) — the
    oracle's angle origin — so the angle is exact (vs the octant side_hint
    packer). ``relative_pin`` is kept set so the placer also picks the
    trace-length-optimal orientation (``orient=True``): the companion's
    ``face_pad`` (its pad on its net) faces the IC pin.

    ``tight`` (Track B slice 2, the intent-realizer / gold-replay path) tells the
    placer to legalize this companion at the BARE courtyard — the gold board is a
    tightly-tucked routed reference, so the routing-channel inflation that floors
    auto-placement tightness must not loosen the realized cluster."""
    return Constraint(
        ref=bc.ref,
        relative_to=bc.ic_ref,
        relative_pin=bc.ic_pin,
        relative_offset_mm=offset,
        max_dist_mm=bc.max_dist_mm,
        side=bc.side,
        lock=hard,
        orient=True,
        face_pad=face_pad,
        tight=tight,
        side_hint=bc.side_hint,
        role=bc.role,
        on_hot_loop=on_hot_loop,
        reason=f"datasheet: {bc.role} on {bc.net_role} @offset from {bc.ic_ref}",
    )


def compile_recipes(
    circuit: Any,
    recipes: "list[LayoutRecipe | dict | str | Path]",
    *,
    hard_anchors: bool = False,
) -> CompiledRecipes:
    """Bind every recipe to ``circuit`` and compile to placement anchors + flags.

    Returns a :class:`CompiledRecipes`. Recipes that match no IC contribute
    nothing (the normal "this board doesn't use that part" case). Companions
    without a resolved IC pin (name-only binding) can't be anchored to a pad and
    are reported in ``warnings``.
    """
    fixed: dict[str, Constraint] = {}
    anchored: list[str] = []
    bound_all: list[BoundRecipe] = []
    warnings: list[str] = []
    pour_specs: list[dict] = []
    seen_pour: set[tuple[str, str]] = set()
    width_overrides: dict[str, "float | None"] = {}
    wide_via_specs: list[dict] = []
    keepout_specs: list = []
    wants_keepout = wants_pours = wants_power_plane = wants_stitch = False

    placement_modes: list[dict] = []
    for src in recipes:
        recipe = _as_recipe(src)
        for bound in bind_recipe(circuit, recipe):
            bound_all.append(bound)
            warnings.extend(bound.warnings)

            # Phase 19: drive companions to a datasheet figure via offset anchors.
            # intent_ref (Track B intent-realizer B0: a registered IntentRef →
            # per-slot DIRECTION + TIGHT no-overlap-floor radius, packed bare via the
            # ``tight`` anchor) takes precedence over datasheet_ref (D1: figure angle
            # + inflated radius). The placer legalises residual overlap at the bare
            # (intent) courtyard. ``gold_ref`` is the deprecated alias (read in
            # schema.from_dict).
            ds_offsets: dict[str, tuple[float, float]] = {}
            intent_mode = False     # intent-realizer ⇒ bare-courtyard (tight) anchors
            _degraded_from = None   # SR-1011: the ref that was declared but didn't fire
            ic_part = next((p for p in circuit.parts
                            if p.ref == bound.ic_ref), None)
            if getattr(recipe, "intent_ref", None) and ic_part is not None:
                from .datasheet_placement import intent_anchor_offsets, resolve_intent
                intent = resolve_intent(recipe.intent_ref)
                if intent is None:
                    _degraded_from = "intent_ref"
                    warnings.append(
                        f"intent_ref {recipe.intent_ref!r} did not resolve — "
                        f"falling back to side_hint placement")
                else:
                    fp_of = {p.ref: p.footprint for p in circuit.parts}
                    # the SELECTIVE tightness knob (mm): loosen the high-Z taps only
                    # (the inductor + hot-loop caps stay tight). None ⇒ uniform tight.
                    gap = getattr(recipe, "intent_gap_mm", None)
                    kw = {"tap_gap_mm": gap} if gap is not None else {}
                    try:
                        ds_offsets = intent_anchor_offsets(
                            intent, ic_part, bound.companions, fp_of, **kw)
                        intent_mode = True
                    except KeyError as e:
                        # IC footprint not in the geometry catalog (e.g. a synthetic
                        # stand-in) — can't compute pad-relative offsets. Degrade to
                        # the octant side_hint anchor instead of crashing compilation.
                        _degraded_from = "intent_ref"
                        warnings.append(
                            f"intent_ref {recipe.intent_ref!r}: footprint geometry "
                            f"{e} unavailable — falling back to side_hint placement")
            elif getattr(recipe, "datasheet_ref", None) and ic_part is not None:
                from .datasheet_placement import datasheet_anchor_offsets, get_ref
                ds_ref = get_ref(recipe.datasheet_ref)
                if ds_ref is None:
                    _degraded_from = "datasheet_ref"
                    warnings.append(
                        f"datasheet_ref {recipe.datasheet_ref!r} not registered "
                        f"— falling back to side_hint placement")
                else:
                    try:
                        ds_offsets = datasheet_anchor_offsets(
                            ds_ref, ic_part, bound.companions)
                    except KeyError as e:
                        _degraded_from = "datasheet_ref"
                        warnings.append(
                            f"datasheet_ref {recipe.datasheet_ref!r}: footprint geometry "
                            f"{e} unavailable — falling back to side_hint placement")

            # NO-GOLD pin-tight tuck: a recipe with NO validated layout reference of
            # any kind — no intent_ref, no datasheet_ref, no tight_decaps, AND no
            # ``layout_considerations`` (the switcher golds tps25810/tps61235 carry
            # validated considerations and no other ref, so they MUST be excluded) —
            # describes a part the placer has never seen a hand layout for. Its plain
            # side_hint companions get the pin-tight tuck + GND-bridge + DRC-slide
            # (un-frozen) instead of the loose channel-inflated placement. Any recipe
            # that carries a reference (the whole gold corpus) keeps its offset /
            # tight / considerations-calibrated path ⇒ byte-identical.
            _tight_decaps = bool(getattr(recipe, "tight_decaps", False))
            _rank_wrap = bool(getattr(recipe, "rank_wrap_overflow", False))
            # SR-1511 — per-recipe opt-in to the SR-1404 orientation trial.
            _loop_orient = bool(getattr(recipe, "loop_orient_trial", False))
            # TRANSCRIBED considerations only (SR-1014): a datasheet-cited rule IS a
            # validated layout reference; a *derived* rule is the recipe restating
            # its own companions/keepout/pours metadata and is no evidence at all.
            # Counting derived rules here would silently flip every recipe the
            # SR-1014 derivation touches off the tuck_bare path — i.e. derivation
            # would move placements it was explicitly required not to move.
            _cited_cons = [c for c in (getattr(recipe, "layout_considerations", None) or [])
                           if not getattr(c, "derived", None)]
            _no_gold = not (intent_mode or getattr(recipe, "datasheet_ref", None)
                            or _tight_decaps or _cited_cons)
            # SR-1404 — the grader's own hot-loop membership (``bc.net in
            # bound.hot_loop_nets``, grader.py:493), carried to the placer so its
            # orientation trial optimises the SAME sum the grade reports.
            _hot = set(getattr(bound, "hot_loop_nets", None) or ())
            for bc in bound.companions:
                if bc.ic_pin is None:
                    warnings.append(
                        f"{bc.ref}: no resolved IC pin for {bc.net_role!r} — "
                        f"cannot place relatively (name-only bind)")
                    continue
                if bc.ref in fixed:
                    continue  # first recipe wins a contested companion
                if bc.ref in ds_offsets:
                    fixed[bc.ref] = _datasheet_anchor(
                        bc, ds_offsets[bc.ref], hard=hard_anchors,
                        face_pad=_companion_net_pad(circuit, bc.ref, bc.net),
                        tight=intent_mode, on_hot_loop=bc.net in _hot)
                else:
                    fixed[bc.ref] = _anchor_for(
                        bc, hard=hard_anchors,
                        face_pad=_companion_net_pad(circuit, bc.ref, bc.net),
                        face_pad2=(_companion_net_pad(circuit, bc.ref, bc.between_net)
                                   if bc.between_pin and bc.between_net else None),
                        tight=_tight_decaps, tuck_bare=_no_gold,
                        rank_wrap=_rank_wrap, on_hot_loop=bc.net in _hot,
                        loop_orient=_loop_orient)
                anchored.append(bc.ref)
                if bc.gnd_stitch:
                    wants_stitch = True

            # SR-1011: record which reference actually drove THIS IC's companions,
            # counted per companion — a ref can fire for some slots and not others
            # (a companion absent from the ref's slot table falls back on its own),
            # so a single boolean would over-report. ``mode`` names the path the
            # anchors came from; ``degraded_from`` names a ref that was DECLARED
            # but did not fire (unresolved / unregistered / no footprint geometry).
            _placed = [bc for bc in bound.companions
                       if bc.ic_pin is not None and bc.ref in anchored]
            _off = sum(1 for bc in _placed if bc.ref in ds_offsets)
            placement_modes.append({
                "ic_ref": bound.ic_ref,
                "part": getattr(recipe, "name", "") or "",
                "mode": ("intent_ref" if intent_mode
                         else "datasheet_ref" if ds_offsets
                         else "side_hint"),
                "offset_anchored": _off,
                "side_hint_anchored": len(_placed) - _off,
                "degraded_from": _degraded_from,
            })

            for ko_pair in (bound.keepout_nets_all or
                            ([bound.keepout_nets] if bound.keepout_nets else [])):
                wants_keepout = True
                if ko_pair not in keepout_specs:
                    keepout_specs.append(ko_pair)
            if bound.pours:
                wants_pours = True
                for pour_spec, net in bound.pours:
                    role = pour_spec.net_role.rsplit("/", 1)[-1].upper()
                    if role not in GROUND_ROLE_ALIASES:
                        wants_power_plane = True
                    # D5: resolved per-net/per-layer pours, deduped by (net, layer)
                    # so two matched ICs sharing a recipe don't double a plane.
                    fresh = [ly for ly in pour_spec.layers
                             if (net, ly) not in seen_pour]
                    if not fresh:
                        continue
                    for ly in fresh:
                        seen_pour.add((net, ly))
                    resolved = {"net": net, "layers": fresh,
                                "style": pour_spec.style,
                                "shape": pour_spec.shape,
                                "margin_mm": pour_spec.margin_mm}
                    # T5a split/slot: carry the isolation fields through to the
                    # emitter (the isolated analog-ground pads + the single-point tie).
                    if pour_spec.shape in ("split", "slot"):
                        resolved["isolate_pads"] = list(pour_spec.isolate_pads)
                        resolved["tie_width_mm"] = pour_spec.tie_width_mm
                        resolved["tie_pad"] = pour_spec.tie_pad
                    pour_specs.append(resolved)
            # Wide traces: each wide_net → a per-net width override the net-class
            # emitter realises (FR honours net-class width — verified).
            for w, net in bound.wide_nets:
                # session 13 — a PURE inner-link designation (no width, no
                # inner-layer drop) is orthogonal to widening: it must not
                # spawn a Wide_<NET> class (that would silently change the
                # net's routed width) nor pours. ``generate_inner_links``
                # reads it straight off ``bound.wide_nets``.
                if w.inner_link and w.width_mm is None and not w.inner_layer:
                    continue
                # an explicit width wins; first writer wins on a shared net
                if net not in width_overrides or width_overrides[net] is None:
                    width_overrides[net] = w.width_mm
                # Phase 17 T2 — ``inner_layer``: drop the (wide) net to a second
                # inner copper. Pour it as an island on F.Cu (the top wide copper)
                # AND on the inner layer, then bridge them with a via array
                # (``min_vias``) — the datasheet's "wide trace + multiple vias to a
                # second inner layer". The two islands give a parallel low-R / low-L
                # path; ``generate_wide_net_vias`` stitches them (DRC-filtered).
                if w.inner_layer:
                    for ly in ("F.Cu", _WIDE_INNER_LAYER):
                        if (net, ly) not in seen_pour:
                            seen_pour.add((net, ly))
                            pour_specs.append({"net": net, "layers": [ly],
                                               "shape": "island", "style": "solid",
                                               "margin_mm": None})
                    wide_via_specs.append({"net": net, "top": "F.Cu",
                                           "inner": _WIDE_INNER_LAYER,
                                           "min_vias": w.min_vias or 2})
                elif w.min_vias:
                    warnings.append(
                        f"wide_net {net}: min_vias without inner_layer — "
                        "nothing to via down to (ignored)")

    constraints = Constraints(version=SCHEMA_VERSION, path=None, fixed=fixed)
    return CompiledRecipes(
        constraints=constraints,
        wants_keepout=wants_keepout,
        wants_pours=wants_pours,
        wants_power_plane=wants_power_plane,
        wants_stitch=wants_stitch,
        pour_specs=pour_specs,
        width_overrides=width_overrides,
        wide_via_specs=wide_via_specs,
        keepout_specs=keepout_specs,
        bound=bound_all,
        anchored_refs=sorted(anchored),
        warnings=warnings,
        placement_modes=placement_modes,
    )

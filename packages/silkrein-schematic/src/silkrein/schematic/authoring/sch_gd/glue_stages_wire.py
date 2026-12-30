"""_run_once stages 9-12, the wiring half: declash seed and pin tips, wire-vs-label classification,
wire routing, and completing the Geometry with labels, power symbols and no-connects. Each is
extracted verbatim from _run_once and reads its knobs off a _RunOptions.

Split out of :mod:`glue` (SR-1669); re-exported there.
"""
from __future__ import annotations

from dataclasses import replace

from silkrein.core.authoring.pcb.spec_model import layout_group_of

from ..sch.geometry import body_world_bbox
from ..sch.multi_unit_instances import bond_common_pin_renderings
from ..sch.oscillator_case_pad import keepout_boxes, reserved_rooms
from ..sch.placement.decoupler_snap import _looks_like_decoupler
from ..sch.power_symbols import power_symbol_for
from . import motif_cost, posed_wire_report
from . import open_lanes as _open_lanes
from ._util import (
    _XY,
    _BBox,
    _emitted_pads,
    _is_unconnected_pseudo_net,
    _lib_id,
    _net_refs,
    _snap_grid,
)
from .finish_occupancy import build_finish_occupancy
from .glue_occupancy import _title_bboxes
from .glue_options import _RunOptions
from .ir import Geometry, LabelGlyph
from .layer0_invariants.legibility import build_ref_nets
from .layer1_geometry.maze_router import hop_wire_segs, route_net_hops
from .layer1_geometry.power_glyph_refine import _place_power_keepout
from .layer1_geometry.routing import (
    _PIN_KEEPOUT_MM,
    _rail_power_net,
    _RoutedHop,
    make_router,
    pin_stub_keepout,
    route_off_foreign_tracks,
    segments_touch_foreign,
)
from .layer1_geometry.wire_label import NetFeatures, NetRender, classify_net
from .layer2_templates.comb import _emit_comb_teeth
from .occupancy import justify_for_label_outward as _justify_for_label_outward
from .occupancy import rotation_for_label_outward as _rotation_for_label_outward


def _stage_complete_geometry(
    opts: _RunOptions,
    *,
    geometry,
    parts,
    catalog,
    comb_plan,
    circuit,
    router,
    ref_bboxes,
    pin_keepout,
    diag,
    net_render,
    pin_xy,
    pin_outward,
    small_2pin,
    decap_refs,
    pin_tips,
    cm_moved,
) -> tuple:
    """Complete the Geometry so the serializer can emit a full sheet: turn each net's render
    decision into glyphs (per-pin labels, per-pin power symbols, no-connects on pins on no net),
    emit the co-planned comb teeth first, and place the power symbols keepout-aware against the
    live occupancy (bodies, foreign pins, other nets' wires and labels, subsystem titles, comb
    rails).

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    label_outward_justify = opts.label_outward_justify
    comb_planner = opts.comb_planner
    # --- Complete the Geometry so the serializer can emit a full sheet --------
    # Turn each net's render DECISION into glyphs: per-pin labels (label/port),
    # per-pin power symbols (power), and no-connects for any pin on no net.
    # (wire/template nets already have their segments in geometry.wires.)

    # SR-192 S0 lever: the justify a pin-anchored plain label is CREATED with
    # (all three creation sites — per-pin emit, crossing-trunk convert,
    # derake/uncross convert). OFF ⇒ "" (serializer default left) everywhere ⇒
    # byte-identical; the justify-aware bbox models degrade to the legacy
    # justify-left footprint on "" so every pass decision is unchanged too.
    def _lab_justify(ow) -> str:
        return _justify_for_label_outward(ow) if label_outward_justify else ""
    # SR-192 S0: carry the lever into the SERIALIZER's power-stub relocate passes
    # (they run outside _run_once, on the final emit — see ir.Geometry docstring).
    geometry.own_stub_pierce_guard = bool(label_outward_justify)
    on_net: set[tuple[str, str]] = set()
    pwr_pin_owner: dict[int, tuple[str, str]] = {}
    label_pin_owner: dict[int, tuple[str, str]] = {}  # id(LabelGlyph) → its (ref, pad)
    pin_count = {}
    for ref, part in parts.items():
        try:
            pin_count[ref] = len(catalog.pin_numbers(_lib_id(part)))
        except Exception:
            pin_count[ref] = 99
    # comb_planner: emit the co-planned comb teeth (rails + outboard glyphs) and
    # claim their pins, so the per-net power loop below skips them (it would
    # otherwise re-route the same pins, un-planning the comb). The leftover power
    # pins (an unclaimed IC gnd pin, the pull-up resistors) fall through normally.
    comb_handled: set = set()
    comb_rail_wires: list = []
    if comb_planner and comb_plan:
        _net_pins = {n.name: {(r, pad) for r, pad in n.nodes} for n in circuit.nets}
        _lo = len(geometry.wires)
        comb_handled = _emit_comb_teeth(
            geometry, comb_plan, pwr_pin_owner, router=router,
            ref_bboxes=ref_bboxes, pin_keepout=pin_keepout,
            net_pins=_net_pins, parts=parts, diag=diag)
        comb_rail_wires = geometry.wires[_lo:]   # the comb's emitted rails
    _stage_net_glyphs(
        opts,
        circuit=circuit,
        net_render=net_render,
        on_net=on_net,
        pin_xy=pin_xy,
        comb_handled=comb_handled,
        pin_outward=pin_outward,
        _lab_justify=_lab_justify,
        geometry=geometry,
        label_pin_owner=label_pin_owner,
        pwr_pin_owner=pwr_pin_owner,
        pin_count=pin_count,
        router=router,
        ref_bboxes=ref_bboxes,
        pin_keepout=pin_keepout,
        diag=diag,
        small_2pin=small_2pin,
        decap_refs=decap_refs,
    )

    for ref, part in parts.items():
        try:
            pads = _emitted_pads(part, catalog)
        except Exception:
            continue
        for pad in pads:
            if (ref, pad) not in on_net:
                xy = pin_xy(ref, pad)
                if xy is not None:
                    geometry.no_connects.append(xy)

    _stage_place_power_glyphs(
        opts,
        ref_bboxes=ref_bboxes,
        pin_tips=pin_tips,
        parts=parts,
        catalog=catalog,
        comb_rail_wires=comb_rail_wires,
        cm_moved=cm_moved,
        geometry=geometry,
        pwr_pin_owner=pwr_pin_owner,
    )

    return _lab_justify, pwr_pin_owner, label_pin_owner, pin_count


def _stage_place_power_glyphs(
    opts: _RunOptions,
    *,
    ref_bboxes,
    pin_tips,
    parts,
    catalog,
    comb_rail_wires,
    cm_moved,
    geometry,
    pwr_pin_owner,
):
    """Keepout-aware power-symbol placement against the live occupancy: bodies, foreign pin tips,
    subsystem titles and the comb rails as obstacles, plus (per lever) part annotations and
    other nets' wires and labels; then stub every power symbol and PWR_FLAG to a clear spot.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    joint_power_annotation = opts.joint_power_annotation
    power_avoid_wires = opts.power_avoid_wires
    # Keepout-aware power-symbol placement, against the LIVE occupancy: stub each
    # symbol to a spot that clears bodies, foreign pins, OTHER NETS' WIRES +
    # LABELS, other power symbols, AND subsystem titles. Adding wires here fixes
    # power symbols + PWR_FLAGs landing on a foreign net's routed wire
    # (crystal_rotated). Part Reference/Value annotations are NOT in this
    # occupancy: they're placed LAST in the serializer and YIELD to power symbols,
    # so making symbols dodge the many cap captions in a tight decoupler bank just
    # clusters them (the dual_ldo GND dense_anchor) — verified regression.
    # SR-2230: the shared finish map, restricted to the kinds this placer may SEE
    # — bodies (every one avoided; a pin tip sits outside its body), pin tips
    # (only the placer's own exact pin exempt), legacy narrow titles. Glyphs are
    # added as they are placed (``_place_power_keepout``); the comb rails, and
    # the lever-carried annotation/wire/label sets, are added below.
    occ = build_finish_occupancy(
        geometry, bodies=ref_bboxes, pin_tips=pin_tips,
        titles=_title_bboxes(parts, catalog),
        include=frozenset({"body", "pin", "title"}))
    # comb_planner: the comb's emitted rails are HARD for power-symbol placement, so
    # a LEFTOVER IC pin's standalone glyph (an unclaimed in-band gnd pin) is not
    # jogged onto a foreign-net comb rail (mcu pin3's GND glyph landing on C4's VDD
    # rail — the residual wire_over/through). Net-tagged ⇒ same-net rails stay exempt.
    for w in comb_rail_wires:
        occ.add_segment(w.a, w.b, net=w.net, kind="pwrstub")
    # SR-107 fix 3: the current_mirror twin ALWAYS gets the annotation obstacles.
    # The mirrored pair packs a transistor's Value text and its emitter GND
    # glyph into the same below-body slot, and neither downstream rescuer
    # applies (the annotation placer has no glyph-clear side to pick;
    # _joint_relocate_boxed_ics is scoped to >=5-pin ICs) — measured 5.14 mm²
    # 'GND overlaps [Value] MMBT3904' HARD on bjt_current_mirror. Reuse the
    # regression-vetted joint_power_annotation obstacle set (SOFT tiebreak —
    # the unconditional default was measured NET-NEGATIVE: dual_ldo GND
    # dense_anchor, see the comment above) scoped to the lever's own geometry,
    # so every non-lever build stays byte-identical by construction.
    if joint_power_annotation or cm_moved:
        # Each part's DEFAULT Reference/Value boxes — where its annotation lands
        # if unobstructed. As SOFT obstacles a power glyph yields (within its stub
        # tier) so the serializer can keep the annotation at that clear default
        # (the GND-symbol-vs-IC-Value HARD). Defaults don't depend on power, so no
        # chicken-egg; they're spread (one per part), so no anchor clustering.
        from ..sch.text_layout import annotation_text_bbox, property_offsets
        for ref, part in parts.items():
            try:
                (roff, rj), (voff, vj) = property_offsets(
                    part.rotation_deg, catalog.body_bbox(_lib_id(part)))
            except Exception:
                continue
            rdef = (part.at_mm[0] + roff[0], part.at_mm[1] + roff[1])
            vdef = (part.at_mm[0] + voff[0], part.at_mm[1] + voff[1])
            occ.add(annotation_text_bbox(part.ref, rdef, font_size_mm=1.27, justify=rj),
                    kind="ann")
            occ.add(annotation_text_bbox(str(part.value), vdef, font_size_mm=1.27, justify=vj),
                    kind="ann")
    if power_avoid_wires:
        for w in geometry.wires:
            occ.add_segment(w.a, w.b, net=w.net, kind="wire")
        for lab in geometry.labels:
            try:
                from ..sch.text_layout import annotation_text_bbox
                lb = annotation_text_bbox(
                    lab.net, lab.at, font_size_mm=1.27,
                    justify=getattr(lab, "justify", "") or "left",
                    rotation_deg=int(lab.rotation))
            except Exception:
                lb = (lab.at[0] - 0.5, lab.at[1] - 0.8, lab.at[0] + 0.5, lab.at[1] + 0.8)
            occ.add(lb, net=lab.net, kind="label")
    _place_power_keepout(geometry.power_symbols, occ, pwr_pin_owner,
                         avoid_wires_hard=power_avoid_wires)


def _stacked_on_listed_pin(listed, ref, xy) -> bool:
    """SR-2753: is ``ref``'s pin tip ``xy`` the tip of a pin of the SAME part already in
    ``listed`` (same net by construction — the list is one net's)?

    A symbol may stack several same-net pins on one point (KiCad's USB-C receptacle:
    GND A1/A12/B1/B12). KiCad joins pins that share a point, so one glyph there is the
    whole connection. One glyph PER pin stacked up to four on the tip, and the finish
    passes then moved the copies apart — solar_charger_full drew three of J2's four
    GND glyphs off the far side of the SHIELD pin, their leader straight through its tip.

    #455: labels take the same rule — the receptacle's four VBUS pins printed ``VBUS``
    four times on one point. SAME part only: two PARTS meeting on a point may still be
    nudged apart, and each then needs its own label (SR-845).
    """
    return any(r == ref and abs(p[0] - xy[0]) < 1e-6 and abs(p[1] - xy[1]) < 1e-6
               for r, _pad, p in listed)


def _stage_net_glyphs(
    opts: _RunOptions,
    *,
    circuit,
    net_render,
    on_net,
    pin_xy,
    comb_handled,
    pin_outward,
    _lab_justify,
    geometry,
    label_pin_owner,
    pwr_pin_owner,
    pin_count,
    router,
    ref_bboxes,
    pin_keepout,
    diag,
    small_2pin,
    decap_refs,
):
    """Turn each net's render decision into glyphs: per-pin labels for label / port nets, and
    per-pin power rails (``_rail_power_net``) for power nets, skipping the pins the comb planner
    already claimed; records which pins are on a net and which pin each glyph belongs to.
    Pins one part stacks on one tip share one label / glyph (:func:`_stacked_on_listed_pin`).

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    decap_power_hop = opts.decap_power_hop
    lane_pairing = opts.lane_pairing
    _pose_wired = getattr(geometry, "posed_wired_pins", frozenset())
    for net in circuit.nets:
        render = net_render.get(net.name)
        # Netlist-safety (SR-196): a single-pin net named by KiCad's
        # ``unconnected-(...)`` convention is a genuinely-unconnected pad, not a
        # signal. Rendering it as a LABEL invites a silent short — the label-slide
        # pass tucks it off the pin with a connectivity stub, and that stub's far
        # end can land on a FOREIGN net's connecting wire (sonde_u: J1 pad 10's
        # slid label stubbed onto the Net-(J1-Pad11) collapse bus, bonding
        # 8/10/11/12 into one net). Skip it here (don't add to on_net) so the
        # trailing loop emits an explicit (no_connect) at the pin — netlist-exact
        # (an isolated singleton, matching the spec) and stub-free. Named
        # single-pin interface labels (test points, edge pins) are untouched.
        if _is_unconnected_pseudo_net(net):
            continue
        power_pins: list[tuple[str, str, _XY]] = []
        label_pins: list[tuple[str, str, _XY]] = []
        for r, pad in net.nodes:
            on_net.add((r, pad))
            xy = pin_xy(r, pad)
            if xy is None:
                continue
            if (r, pad) in comb_handled:
                continue                       # owned by a comb tooth (above)
            if (str(r), str(pad)) in _pose_wired:
                continue                       # SR-1857: on a posed, labelled run
            if render in ("label", "port"):
                if _stacked_on_listed_pin(label_pins, r, xy):
                    continue                   # #455: the tip is named already
                label_pins.append((r, pad, xy))
                # Orient the label so its text grows AWAY from the owning body
                # (along the pin's outward axis). A default rot=0 left-justify
                # label on a left-side pin grows +X straight into the body —
                # the dominant source of structural_pin_label cosmetics.
                # SR-192 S0: rotation alone can't flip a horizontal label (KiCad
                # collapses rot 180→0; direction comes from justify), so a
                # left-side pin also gets justify=right — text extends −X,
                # outward, instead of across its own pin text.
                _ow = pin_outward(r, pad)
                lab_rot = _rotation_for_label_outward(_ow)
                # SR-845: stamp the owning pin ON the glyph. ``label_pin_owner``
                # below is id()-keyed and function-local, so it cannot reach the
                # later movers (refine_for_legibility) and does not survive the
                # serializer's rebuild; the field does both.
                lab = LabelGlyph(at=xy, net=net.name, rotation=float(lab_rot),
                                 justify=_lab_justify(_ow), owner=(r, pad))
                geometry.labels.append(lab)
                label_pin_owner[id(lab)] = (r, pad)
            elif render == "power":
                # SR-2753: pins of ONE part stacked on one tip (a USB-C receptacle's
                # four GND pins) are one connection point — one glyph serves them.
                if _stacked_on_listed_pin(power_pins, r, xy):
                    continue
                power_pins.append((r, pad, xy))
        if power_pins:
            _rail_power_net(
                net, power_pins, geometry, pwr_pin_owner, pin_count, pin_outward,
                router, ref_bboxes, pin_keepout, diag,
                keep_obstacle_refs=small_2pin,
                decap_power_hop=decap_power_hop, decap_refs=decap_refs,
                lane_pairing=lane_pairing,
            )


def _stage_route_wire_nets(
    opts: _RunOptions,
    *,
    pin_tips,
    pin_outward,
    parts,
    template_wires,
    template_power_symbols,
    template_labels,
    template_annotation_hints,
    fanned_indicator_hints,
    lane_hints,
    net_wire_pins,
    circuit,
    ref_bboxes,
    small_2pin,
    diag,
    pin_xy,
    net_render,
    _l2_engaged=(),
) -> tuple:
    """Step 7: route the wire nets. Build the foreign-pin keepouts (tip boxes, and the stub-wide
    variant the rake post-pass uses), start the Geometry with the template wiring / glyphs /
    labels / caption hints, and route every WIRE net's pin-pair hops against the live track
    ledger (the SR-249 different-net touch ban), recording the hop wires and routing counts.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    avoid_foreign_pins = opts.avoid_foreign_pins
    router_strategy = opts.router_strategy
    hex_label_nets = opts.hex_label_nets
    # --- Step 7: route the wire nets -----------------------------------------
    # Foreign-pin keepouts: a wire passing through a pin NOT on its own net is a
    # LETHAL short (wire_through_foreign_pin / net merge). Model every pin tip as
    # a small keepout so the router steers off foreign pin lines (the pin-raking
    # problem). The wire's own-net pins are excluded per-net below.
    pin_keepout = {
        key: (xy[0] - _PIN_KEEPOUT_MM, xy[1] - _PIN_KEEPOUT_MM,
              xy[0] + _PIN_KEEPOUT_MM, xy[1] + _PIN_KEEPOUT_MM)
        for key, xy in pin_tips.items()
    } if avoid_foreign_pins else {}
    # STUB-wide variant: each foreign pin's keepout grown from a tip box to its full
    # drawn stub (tip→root). The default per-hop router uses the TIP boxes (above) so
    # emission is unchanged; the rake post-pass (resolve_pin_stub_rakes) reroutes a
    # hop that rakes a stub band against these, pushing the trunk beyond the pin tips.
    pin_keepout_stub = {
        key: pin_stub_keepout(xy, pin_outward(*key))
        for key, xy in pin_tips.items()
    } if avoid_foreign_pins else {}
    router = make_router(router_strategy)
    geometry = Geometry(part_poses={r: (p.at_mm, p.rotation_deg) for r, p in parts.items()})
    # SR-1293: carried on the geometry so every downstream pass sizes a promoted
    # label with its chevron. Set here (not at serialize) because the placer
    # runs to completion before ``global_nets`` is ever consulted.
    geometry.hex_label_nets = frozenset(hex_label_nets or ())
    geometry.wires.extend(template_wires)  # Layer-2 motif wiring (e.g. XTAL nets)
    # SR-1855: from here on the wire passes know which nets a ``draw`` pose drew.
    posed_wire_report.snapshot(geometry, _l2_engaged, template_wires)
    geometry.motif_nets = motif_cost.motif_nets(_l2_engaged, template_wires, circuit)  # SR-3431
    # Layer-2 motif power symbols (op-amp V± PWR_FLAGs) + labels. Empty unless a
    # motif emitted them ⇒ byte-identical for every existing fixture.
    geometry.power_symbols.extend(template_power_symbols)
    geometry.labels.extend(template_labels)
    # Layer-2 motif caption hints (SR-586) — a pose that claimed a corridor also owns
    # where its parts' Reference/Value land, instead of leaving them to the
    # serializer's generic occupancy search (which is blind to the corridor). Applied
    # FIRST so the two lever hint dicts below keep their existing last-writer-wins
    # precedence on a contested ref. Empty for every registered motif ⇒
    # byte-identical.
    if template_annotation_hints:
        geometry.annotation_hints.update(template_annotation_hints)
    # stat_fanout caption hints (computed at template time, applied now that the
    # geometry exists) — tuck the relocated indicator's Reference/Value off the
    # cathode→GND glyph column.
    if fanned_indicator_hints:
        geometry.annotation_hints.update(fanned_indicator_hints)
    # lane-arbiter caption hints (same mechanism): bank-cap captions below the
    # row wire, chain-end captions clear of the rail glyph column.
    if lane_hints:
        geometry.annotation_hints.update(lane_hints)
    # SR-2434: the outline each single-pin FLAG (a hex-labelled net with one pin
    # here) will occupy, reserved so a neighbour's escape does not run through
    # it; the port label itself is placed after the hops. Empty ⇒ unchanged.
    from .layer1_geometry.flag_keepout import single_pin_flag_keepouts
    flag_keepouts = single_pin_flag_keepouts(
        circuit, net_render, geometry.hex_label_nets, pin_xy, pin_outward)
    if template_annotation_hints:     # SR-3000: so is a reserved group's room, by every net
        flag_keepouts |= keepout_boxes(_l2_engaged, parts, template_annotation_hints)
        geometry.reserved_rooms = reserved_rooms(_l2_engaged, parts)
        geometry.framed_rooms = reserved_rooms(
            [e for e in _l2_engaged if e.get("template") == "opamp_network"], parts)
    geometry.flag_keepouts = flag_keepouts
    routed_hops, _pre_hop_wires, _hop_wires_end = _stage_route_hops(
        opts,
        geometry=geometry,
        net_wire_pins=net_wire_pins,
        circuit=circuit,
        ref_bboxes=ref_bboxes,
        small_2pin=small_2pin,
        pin_keepout=pin_keepout,
        router=router,
        diag=diag,
        pin_keepout_stub=pin_keepout_stub,
        pin_xy=pin_xy,
        pin_outward=pin_outward,
        net_render=net_render,
        flag_keepouts=flag_keepouts,
    )

    # Counts reflect the post-routing decisions (label-fallback included).
    counts = {}
    for v in net_render.values():
        counts[v] = counts.get(v, 0) + 1
    return (
        pin_keepout,
        router,
        geometry,
        routed_hops,
        _pre_hop_wires,
        _hop_wires_end,
        counts,
    )


def _stage_route_hops(
    opts: _RunOptions,
    *,
    geometry,
    net_wire_pins,
    circuit,
    ref_bboxes,
    small_2pin,
    pin_keepout,
    router,
    diag,
    pin_keepout_stub,
    pin_xy,
    pin_outward,
    net_render,
    flag_keepouts: dict | None = None,
) -> tuple:
    """Route every WIRE net's pin-pair hops against the live track ledger (every already-emitted
    segment, net-tagged, so the SR-249 ban keeps a hop off a different net's track), falling back
    to labels where a net cannot be routed cleanly; then append the hop wires, remembering where
    they start and end so the R2-3 crossing pass can rebuild them.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    wire_mst_order = opts.wire_mst_order
    # Route every WIRE net's pin-pair hops first, collecting the cleanly-routed
    # ones so a crossing-aware post-pass (R2-3) can flip elbows to remove
    # different-net wire crossings BEFORE we emit. The hop points are pre-snapped
    # so the resolver sees exactly the geometry the scorer will (on-grid bends).
    # SR-249: live track ledger — every already-emitted wire segment (template
    # wires + previously accepted hops), net-tagged, so each new hop can be
    # BANNED from sharing a collinear track with a DIFFERENT net (KiCad's
    # netlister fuses touching collinear wires → a silent net merge). Nets with
    # no overlap take today's route untouched (byte-identical by construction).
    hop_track_segs: list[tuple[_XY, _XY, str]] = [
        (w.a, w.b, w.net) for w in geometry.wires]
    routed_hops: list[_RoutedHop] = []
    for name, pins in net_wire_pins.items():
        net = next(n for n in circuit.nets if n.name == name)
        member = set(_net_refs(net))
        own_pins = {(r, pad) for r, pad in net.nodes}
        obstacles = [bb for r, bb in ref_bboxes.items()
                     if r not in member or r in small_2pin]
        obstacles += [kbb for key, kbb in pin_keepout.items() if key not in own_pins]
        # SR-2434: another net's single-pin flag outline (see flag_keepout.py).
        flag_obstacles = [fbb for fnet, fbb in (flag_keepouts or {}).items() if fnet != name]
        obstacles += flag_obstacles
        hop_ends, routes = route_net_hops(  # SR-1636: legacy chain unless opted in
            router, pins, obstacles, net=net, diag=diag, mst=wire_mst_order,
            ledger=hop_track_segs, ref_bboxes=ref_bboxes, member=member, small_2pin=small_2pin,
            stub_keepout=pin_keepout_stub, pin_xy=pin_xy, pin_outward=pin_outward)
        # The reroute pass must NOT flip an elbow through ANY body (incl. this
        # net's own member parts — those produce wire_through_body HARDs the
        # bendmin route happened to dodge). So its clearance set adds back every
        # body the per-net obstacle list excluded.
        reroute_obstacles = list(obstacles) + [
            bb for r, bb in ref_bboxes.items()
            if r in member and r not in small_2pin
        ]
        # Strict variant for the rake post-pass: same set but foreign pin keepouts
        # widened to full STUB bands. A hop NOT clear of these rakes a pin stub.
        strict_obstacles = [bb for r, bb in ref_bboxes.items()
                            if r not in member or r in small_2pin]
        strict_obstacles += [kbb for key, kbb in pin_keepout_stub.items()
                             if key not in own_pins]
        strict_obstacles += [bb for r, bb in ref_bboxes.items()
                             if r in member and r not in small_2pin]
        strict_obstacles += flag_obstacles
        snapped_routes = None
        if all(rt.clear for rt in routes):
            snapped_routes = [
                [(_snap_grid(p[0]), _snap_grid(p[1])) for p in rt.points]
                for rt in routes
            ]
            # SR-249 overlap ban: a hop landing on a DIFFERENT-net track is
            # rerouted onto the next free track (nudged channel candidates).
            # Checked on the SNAPPED polyline — snapping is what aligns two
            # near-miss channels onto one grid track.
            for i, sn in enumerate(snapped_routes):
                if not segments_touch_foreign(sn, hop_track_segs, net=name):
                    continue
                alt = route_off_foreign_tracks(
                    *hop_ends[i], obstacles, hop_track_segs, name,
                    snap=_snap_grid, diag=diag, subject=name)
                if alt is None:
                    # No free track exists → the net becomes a LABEL (a label
                    # can't short); never ship the merged-track wire.
                    snapped_routes = None
                    break
                snapped_routes[i] = alt
        if snapped_routes is not None:
            for sn in snapped_routes:
                routed_hops.append(
                    _RoutedHop(net=name, points=sn, obstacles=reroute_obstacles,
                               strict_obstacles=strict_obstacles))
                hop_track_segs += [(sn[j], sn[j + 1], name)
                                   for j in range(len(sn) - 1)]
        else:
            # Label-fallback: no clean route exists (body/pin-crossing, or SR-249
            # every candidate shares a different-net track), so emit a LABEL
            # rather than a wire that would cross a body, short a foreign pin,
            # or merge nets at the netlister. (The router-driven "give up to
            # label", replacing the legacy length bail.)
            net_render[name] = "label"
            diag.record(
                component="wire_label", subject=name, decision="label",
                rule="label_fallback_unroutable",
                rationale="router found no clean path → label, not a body/pin-crossing wire",
            )

    # R2-3: emit the routed-hop wires now (so power/label placement below sees
    # them). Record the index range + the wires BEFORE the hops so a deferred
    # crossing-aware reroute pass (run at the end, once the full schematic
    # geometry exists and can be score-gated) can rebuild just this block.
    _hop_wires_start = len(geometry.wires)
    _pre_hop_wires = list(geometry.wires)
    geometry.wires.extend(hop_wire_segs(routed_hops, dedup=wire_mst_order))  # SR-1636
    _hop_wires_end = len(geometry.wires)
    return routed_hops, _pre_hop_wires, _hop_wires_end


def _stage_classify_nets(
    opts: _RunOptions,
    *,
    circuit,
    handled_nets,
    part_sub,
    merged_coupled,
    cm_moved,
    mcr_merged,
    ref_bboxes,
    pin_xy,
    diag,
    template_label_nets,
) -> tuple:
    """Step 4: wire vs label. Classify every net as template-owned, WIRE (with its resolvable pin
    points) or LABEL, from its span across subsystems, the mirror-merged pairs and the
    multi-channel blocks.

    ``PartSpec.sheet`` is not read (#916): this engine draws ONE page, and a hierarchy calls it
    once per page with that page's parts, so no net here crosses sheets. Parts that name
    different sheets mean a spec drawn flat; ports between pages are ``build_sch``'s
    ``hierarchical_nets`` / ``global_nets``.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    # --- Step 4: wire vs label -----------------------------------------------
    net_render: dict[str, str] = {}
    net_wire_pins: dict[str, list[_XY]] = {}
    for net in circuit.nets:
        if net.name in handled_nets:
            # Drawn by a Layer-2 template (e.g. the oscillator's XTAL nets) —
            # don't classify or route it; the template owns its geometry.
            net_render[net.name] = "template"
            continue
        refs = _net_refs(net)
        subs = {part_sub.get(r) for r in refs if part_sub.get(r) is not None}
        # Scope E: a net wholly INSIDE a coupled mirror-merged pair (its two ICs +
        # series-R column) is internal to one system — wire it directly, never label
        # it as cross-cluster, even though the two ICs keep distinct subsystem boxes.
        if merged_coupled and refs and all(r in merged_coupled for r in refs):
            subs = {next(iter(subs), None)} if subs else set()
        # current_mirror: the pair's internal signal nets (IREF base rail, IOUT) sit
        # wholly on the mirrored twin's parts — wire them directly (no exposed labels
        # piling on the transistor bodies), same intra-cluster treatment as Scope E.
        if cm_moved and refs and all(r in cm_moved for r in refs):
            subs = {next(iter(subs), None)} if subs else set()
        # multi_channel_repeat (SR-402): a FEEDBACK net wholly between the PMIC
        # and one channel block is wired directly — the WIRED FB tap is what
        # clears divider_as_floaters; a labelled one is still a floater. Only
        # FB nets: wiring every channel-internal net (LX/VOUT/SS/BST) draws a
        # dozen long runs that criss-cross the blocks, and the crossing-trunk
        # cleaner demotes them straight back to labels (measured, v9).
        if mcr_merged and refs and all(r in mcr_merged for r in refs):
            from .layer2_templates.fb_divider import _FB_STEM
            if _FB_STEM.match(net.name.strip()):
                subs = {next(iter(subs), None)} if subs else set()
        endpoints = None
        span = None
        member_bboxes = tuple(
            bb for r, bb in ref_bboxes.items() if r not in set(refs)
        )
        pin_pts: list[_XY] = []
        for r, pad in net.nodes:
            p = pin_xy(r, pad)
            if p is not None:
                pin_pts.append(p)
        if len(net.nodes) == 2 and len(pin_pts) == 2:
            endpoints = (pin_pts[0], pin_pts[1])
            span = abs(pin_pts[0][0] - pin_pts[1][0]) + abs(pin_pts[0][1] - pin_pts[1][1])
        elif len(pin_pts) >= 2:
            xs = [p[0] for p in pin_pts]
            ys = [p[1] for p in pin_pts]
            span = (max(xs) - min(xs)) + (max(ys) - min(ys))

        feats = NetFeatures(
            name=net.name,
            fanout=len(net.nodes),
            is_power=bool(power_symbol_for(net.name)),
            crosses_cluster=len(subs) > 1,
            span_mm=span,
            endpoints=endpoints,
            body_bboxes=member_bboxes,
        )
        render = classify_net(feats, diag=diag)
        # SR-1207: a pose ended on a label. SR-1967: not a RAIL — its power symbols
        # ARE its name (``+3V3``); per-pin local labels would rename it ``/+3V3``.
        if net.name in template_label_nets and render is not NetRender.POWER:
            render = NetRender.LABEL
        net_render[net.name] = render.value
        if render is NetRender.WIRE and len(pin_pts) >= 2:
            net_wire_pins[net.name] = pin_pts
        elif render is NetRender.WIRE:
            # Classified wire but <2 resolvable pins → can't draw it; name it
            # so the pin isn't left floating (ERC pin_not_connected).
            net_render[net.name] = "label"
    return net_render, net_wire_pins


def _stage_declash_seed(
    opts: _RunOptions,
    *,
    parts,
    diag,
    catalog,
    circuit,
    pin_xy,
    _mu_alias,
) -> tuple:
    """SR-1125 declash seed (applied by the final-frame gate's re-run): nudge the parts whose pin
    tips the previous round found coincident with a foreign pin, then compute the pin tips,
    keepout bboxes and per-ref net sets every later stage reads.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    _declash_seed = opts._declash_seed
    # --- SR-1125 declash seed (applied by the final-frame gate's re-run) -------
    # The gate at the tail of this function measures pin-tip coincidence on the
    # FINAL frame and re-enters _run_once with the offsets that separate it.
    # Nudging here — the last point where a part can move without geometry
    # surgery — is what makes the repair a plain placement fact that routing,
    # the refiners and the serializer all see. Empty seed ⇒ byte-identical.
    for _dref, (_ddx, _ddy) in sorted((_declash_seed or {}).items()):
        if _dref in parts:
            _dx0, _dy0 = parts[_dref].at_mm
            parts[_dref] = replace(parts[_dref], at_mm=(_snap_grid(_dx0 + _ddx),
                                                        _snap_grid(_dy0 + _ddy)))
            if diag is not None:
                diag.record(component="placement", subject=_dref,
                            decision="declashed", rule="coincident_pin_tips",
                            rationale=f"final-frame declash seed "
                                      f"({_ddx:+.2f},{_ddy:+.2f}) → "
                                      f"{parts[_dref].at_mm}")

    # SR-3166: the lane-opening seed moves through the same door, for the same reason.
    _open_lanes.apply(opts.open_lanes, parts, diag, _snap_grid)

    ref_bboxes: dict[str, _BBox] = {}
    for ref, part in parts.items():
        try:
            ref_bboxes[ref] = body_world_bbox(part, _lib_id(part), catalog)
        except Exception:
            x, y = part.at_mm
            ref_bboxes[ref] = (x - 2.5, y - 2.5, x + 2.5, y + 2.5)

    part_sub = {r: layout_group_of(p) for r, p in parts.items()}
    ref_nets = build_ref_nets(circuit)

    # Small 2-terminal parts (caps/resistors): their bodies STAY obstacles for a
    # net's own router so a rail/wire approaches their pin from OUTSIDE instead
    # of cutting through the tiny body (the Cvcc wire_through_own_body). Multi-pin
    # ICs are NOT included — their pins ring a large body and excluding them is
    # needed for the router to reach those pins.
    small_2pin: set[str] = set()
    for r, p in parts.items():
        bb = ref_bboxes.get(r)
        if bb is None:
            continue
        try:
            npins = len(catalog.pin_numbers(_lib_id(p)))
        except Exception:
            continue
        if npins <= 2 and max(bb[2] - bb[0], bb[3] - bb[1]) < 8.0:
            small_2pin.add(r)
    # Decoupling caps among the small 2-pin parts — the only refs the opt-in
    # local-power-hop wires to their consumer pin (a pull-up resistor keeps its
    # conventional rail glyph, so the hop stays scoped to the Finding-C defect).
    decap_refs = {r for r in small_2pin if _looks_like_decoupler(r, circuit.nets)}

    # Net-pin world coords → registered as PIN_TIP obstacles in the pool so the
    # scorer can apply its body-stub exemption (a wire ending at a body's own pin
    # may cross that body — it's the body's own wiring, not a foreign crossing).
    # Without these, every pin-attachment wire was mis-counted as wire_through_body.
    pin_tips: dict[tuple[str, str], _XY] = {}
    for net in circuit.nets:
        for r, pad in net.nodes:
            if (r, pad) not in pin_tips:
                p = pin_xy(r, pad)
                if p is not None:
                    pin_tips[(r, pad)] = p
    # UNCONNECTED pins are foreign-pin hazards too. A wire (esp. a power rail
    # climbing a multi-pin part's pin column to reach a corner supply pin) that
    # crosses an unconnected pin's connection point silently bonds it to the
    # wire's net — KiCad's connect-by-coord rule — and the scorer flags it
    # wire_through_foreign_pin. The keepout above only covered net-member pins,
    # so the router routed straight through no-connect pins (the signal_bus
    # U1.7/U2.7 VCC-rail shorts). Register EVERY part pin so the router/rail
    # router and power-symbol placement steer clear of all of them.
    for ref, part in parts.items():
        try:
            pads = _emitted_pads(part, catalog)
        except Exception:
            continue
        for pad in pads:
            if (ref, pad) not in pin_tips:
                p = pin_xy(ref, pad)
                if p is not None:
                    pin_tips[(ref, pad)] = p

    # SR-1042: a unit-0 COMMON pin (a quad buffer's VCC/GND) is drawn by KiCad on
    # EVERY placed unit, but ``_expand_multi_unit_instances`` bound it to the
    # lowest alias only, so the sibling renderings came out unlabelled and each
    # became its own ``unconnected-(U2D-VCC-Pad14)`` net — 6 different_unit_net
    # ERC errors on pic_programmer (the SAME defect legacy has; both engines
    # share the expansion). Give every alias its own node so each rendering
    # gets a label / power glyph. Placed HERE — after the placer, block packing,
    # sheet-centering and the Step-5 motifs, before any wire/label decision —
    # because the fan-out is a rendering fact, not connectivity: one physical
    # pin drawn N times. Feeding it to the placer instead re-arranged the sheet
    # and fused three nets on the legacy engine. ``_mu_alias`` is empty for
    # every spec without a SR-229 multi-unit group ⇒ byte-identical corpus-wide.
    circuit = bond_common_pin_renderings(circuit, catalog, _mu_alias)
    return (
        ref_bboxes,
        part_sub,
        ref_nets,
        small_2pin,
        decap_refs,
        pin_tips,
        circuit,
    )

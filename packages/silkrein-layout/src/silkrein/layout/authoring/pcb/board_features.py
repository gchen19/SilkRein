"""Parametric layers, stackup, mounting holes, keepouts and fiducials.

Moved verbatim out of :mod:`kicad_mcp.authoring.pcb_writer` (SR-604); the
original module re-exports every name defined here.
"""
from __future__ import annotations

from silkrein.core import sexpr
from silkrein.core.authoring.board_spec import (
    Fiducial,
    get_fab_profile,
)
from silkrein.core.authoring.pcb.spec_model import CircuitSpec
from silkrein.core.keepout_corridor import (  # moved to core in SR-3091; re-exported
    KEEPOUT_ALLOW_CORRIDOR_MM as _KEEPOUT_ALLOW_CORRIDOR_MM,
)
from silkrein.core.keepout_corridor import corridor_rect as _corridor_rect
from silkrein.parts.authoring.pcb.footprint_catalog import FOOTPRINT_CATALOG

from .board_shape import off_board_boxes
from .board_walls import circle_outline
from .emit_geom import (
    _copper_layer_names,
    _effective_pose,
)
from .fiducial_search import place_globals, site_test
from .sexpr_emit import (
    _LAYER_BLOCK,
    _deterministic_uuid,
    _escape,
)
from .zones import _emit_keepout_zone

# --- Phase 14a: parametric layers + stackup + mounting holes ----------------

# Inner-copper ordinals follow KiCad-10's even-numbered scheme:
# F.Cu=0, B.Cu=2, In_k.Cu = 2+2k (In1=4, In2=6, In3=8, In4=10, …). The
# 4-layer pair matches solar_charger.kicad_pcb; In3/In4 were read back from
# a real pcbnew 10.0.0 6-layer board (tests/datasets/kicad10_layer_reference/)
# — NOT guessed. Higher counts extend the same arithmetic (KiCad 9+ renumbered
# copper to even IDs precisely so inner layers continue this progression);
# the N-layer boards are verified loadable by kicad-cli in
# tests/test_nlayer_stackup.py.
_FCU_LINE = '\t\t(0 "F.Cu" signal)\n'


def _inner_layer_lines(layer_count: int) -> str:
    """The ``(ordinal "InK.Cu" signal)`` lines for ``layer_count`` copper."""
    return "".join(
        f'\t\t({2 + 2 * k} "In{k}.Cu" signal)\n'
        for k in range(1, layer_count - 1)
    )


def _emit_layers(layer_count: int) -> str:
    """Layer table for ``layer_count`` copper layers.

    2-layer returns ``_LAYER_BLOCK`` verbatim (byte-identical with the
    historical emitter). Higher counts *insert* the In*.Cu lines after F.Cu,
    keeping B.Cu at ordinal 2 and the non-copper tail unchanged (4-/6-layer
    output is byte-identical with the old hand maps — see the regression
    canary in tests/test_nlayer_stackup.py).
    """
    if layer_count == 2:
        return _LAYER_BLOCK
    if layer_count < 2 or layer_count % 2 != 0:
        raise ValueError(
            f"unsupported layer_count {layer_count} (even counts only)")
    assert _FCU_LINE in _LAYER_BLOCK
    return _LAYER_BLOCK.replace(
        _FCU_LINE, _FCU_LINE + _inner_layer_lines(layer_count), 1)


def _emit_stackup_layer(layer) -> str:
    """One ``(layer …)`` entry inside a ``(stackup …)`` block (4-tab body)."""
    lines = [f'\t\t\t(layer "{layer.name}"']
    if layer.kind == "copper":
        lines.append('\t\t\t\t(type "copper")')
        lines.append(f'\t\t\t\t(thickness {layer.thickness_mm:g})')
    else:
        lines.append(f'\t\t\t\t(type "{layer.dielectric_type or "core"}")')
        lines.append(f'\t\t\t\t(thickness {layer.thickness_mm:g})')
        if layer.material:
            lines.append(f'\t\t\t\t(material "{sexpr.escape(layer.material)}")')
        if layer.epsilon_r is not None:
            lines.append(f'\t\t\t\t(epsilon_r {layer.epsilon_r:g})')
        if layer.loss_tangent is not None:
            lines.append(f'\t\t\t\t(loss_tangent {layer.loss_tangent:g})')
    lines.append("\t\t\t)")
    return "\n".join(lines)


def _emit_mask_layer(name: str, kind: str, thickness: str, mask) -> str:
    """One solder-mask ``(layer …)``. An undeclared mask is a thickness and
    nothing else — the pre-SR-3120 text. A declared one (``mask``, an
    ``analysis.impedance.SolderMask``) adds its ``epsilon_r`` and, when the
    coat over the laminate differs, the ``material`` string that carries it."""
    lines = [f'\t\t\t(layer "{sexpr.escape(name)}"', f'\t\t\t\t(type "{sexpr.escape(kind)}")']
    if mask is None:
        lines.append(f"\t\t\t\t(thickness {thickness})")
    else:
        from silkrein.analysis.analysis.impedance import mask_material
        lines.append(f"\t\t\t\t(thickness {mask.thickness_mm:g})")
        material = mask_material(mask)
        if material:
            lines.append(f'\t\t\t\t(material "{sexpr.escape(material)}")')
        lines.append(f"\t\t\t\t(epsilon_r {mask.eps_r:g})")
    return "\n".join(lines) + "\n\t\t\t)"


def _emit_setup_with_stackup(stackup: list, *, copper_finish: str = "None",
                             mask_thickness_mm: float = 0.01, mask=None) -> str:
    """A ``(setup …)`` block carrying a full ``(stackup …)``.

    Wraps the resolved copper+dielectric ``stackup`` with the standard
    silk/paste/mask entries (top + bottom), mirroring solar_charger's
    DRC-clean shape so the result round-trips through ``impedance.parse_stackup``.

    ``copper_finish`` is emitted verbatim as ``(copper_finish "<v>")`` and
    ``mask_thickness_mm`` sets the F/B solder-mask thickness. The defaults
    (``"None"`` / 0.01) reproduce the pre-SR-92 hard-coded emit byte-for-byte.

    ``mask`` (SR-3120) is the solder mask the board DECLARES
    (:func:`..board_spec_mask.resolve_mask`): the mask layers then carry its
    thickness and dielectric constant, which is what makes every reader of the
    file compute outer-layer impedance under it. ``None`` writes the thickness
    alone, as before.
    """
    mask_text = f"{mask_thickness_mm:g}"
    body: list[str] = ["\t(setup", "\t\t(stackup"]
    body.append('\t\t\t(layer "F.SilkS"\n\t\t\t\t(type "Top Silk Screen")\n\t\t\t)')
    body.append('\t\t\t(layer "F.Paste"\n\t\t\t\t(type "Top Solder Paste")\n\t\t\t)')
    body.append(_emit_mask_layer("F.Mask", "Top Solder Mask", mask_text, mask))
    for layer in stackup:
        body.append(_emit_stackup_layer(layer))
    body.append(_emit_mask_layer("B.Mask", "Bottom Solder Mask", mask_text, mask))
    body.append('\t\t\t(layer "B.Paste"\n\t\t\t\t(type "Bottom Solder Paste")\n\t\t\t)')
    body.append('\t\t\t(layer "B.SilkS"\n\t\t\t\t(type "Bottom Silk Screen")\n\t\t\t)')
    body.append(f'\t\t\t(copper_finish "{sexpr.escape(copper_finish)}")')
    body.append('\t\t\t(dielectric_constraints no)')
    body.append("\t\t)")
    body.append("\t\t(pad_to_mask_clearance 0)")
    body.append("\t\t(allow_soldermask_bridges_in_footprints no)")
    body.append("\t)")
    return "\n".join(body)


def _emit_mounting_hole(ref: str, mh) -> str:
    """One mounting-hole footprint. NPTH (drilled, no copper) by default; PTH
    with an annular pad when ``plated`` + ``pad_diameter_mm`` are set. ``board_only`` is
    KiCad's "not in schematic": its parity test passes the footprint over (#1163)."""
    x, y = mh.at_mm
    fp_uuid = _deterministic_uuid(f"mountinghole:{ref}:{x}:{y}")
    pad_uuid = _deterministic_uuid(f"mountinghole:{ref}:pad")
    if mh.plated and mh.pad_diameter_mm:
        pad = (
            f'\t\t(pad "" thru_hole circle\n'
            f"\t\t\t(at 0 0)\n"
            f"\t\t\t(size {mh.pad_diameter_mm:g} {mh.pad_diameter_mm:g})\n"
            f"\t\t\t(drill {mh.diameter_mm:g})\n"
            f'\t\t\t(layers "*.Cu" "*.Mask")\n'
            f'\t\t\t(net 0 "")\n'
            f'\t\t\t(uuid "{pad_uuid}")\n'
            f"\t\t)"
        )
    else:
        pad = (
            f'\t\t(pad "" np_thru_hole circle\n'
            f"\t\t\t(at 0 0)\n"
            f"\t\t\t(size {mh.diameter_mm:g} {mh.diameter_mm:g})\n"
            f"\t\t\t(drill {mh.diameter_mm:g})\n"
            f'\t\t\t(layers "*.Cu" "*.Mask")\n'
            f'\t\t\t(uuid "{pad_uuid}")\n'
            f"\t\t)"
        )
    return (
        f'\t(footprint "kicad_mcp:MountingHole"\n'
        f'\t\t(layer "F.Cu")\n'
        f'\t\t(uuid "{fp_uuid}")\n'
        f"\t\t(at {x:.4f} {y:.4f})\n"
        f"\t\t(attr board_only exclude_from_pos_files exclude_from_bom "
        f"allow_missing_courtyard)\n"
        f'\t\t(property "Reference" "{_escape(ref)}"\n'
        f"\t\t\t(at 0 0 0)\n"
        f'\t\t\t(layer "F.Fab")\n'
        f'\t\t\t(uuid "{_deterministic_uuid(f"mountinghole:{ref}:ref")}")\n'
        f"\t\t\t(effects (font (size 1 1) (thickness 0.15)))\n"
        f"\t\t)\n"
        f"{pad}\n"
        f"\t\t(embedded_fonts no)\n"
        f"\t)"
    )


def _board_keepout_layers(keepout, board_layers: int) -> tuple[str, ...]:
    """Copper layers a declared keep-out covers (SR-496)."""
    spec = (keepout.layers or "all_copper").strip()
    if spec in ("all_copper", "*.Cu", "all"):
        return tuple(_copper_layer_names(board_layers))
    return tuple(s.strip() for s in spec.split(",") if s.strip())


def _keepout_orphaned_pad_warnings(circuit, keepouts: list) -> list[str]:
    """SR-547 ask 2 — a keep-out that swallows a pad of the thing it protects.

    A pour-barring keep-out around a PCB antenna exists so the ground plane
    stops short of the radiator. Draw the rectangle a couple of millimetres
    too wide and it also covers the antenna's **counterpoise** — the monopole's
    ground pad — and the pour can no longer reach it. The only symptom is one
    ``Zone [GND] <-> PTH pad 2 [GND] of E1`` line in a DRC report full of
    unconnected items, i.e. an antenna with no ground reference reported as
    unremarkable. Worth saying out loud at emit time.

    Reported for any pad whose centre lies inside a keep-out barring
    ``copperpour``, when that pad's net is not in the keep-out's
    ``allow_nets``. Pads on nets that were never going to be poured still
    warn: the author asked for a region with no copper and put a pad in it,
    which is worth a second look either way. Never raises — a geometry miss
    must not sink an emit.
    """
    out: list[str] = []
    if not keepouts:
        return out
    from .footprint_geom import pad_world_positions
    pad_net: dict[tuple[str, str], str] = {}
    for net in getattr(circuit, "nets", ()) or ():
        for ref, pad in getattr(net, "nodes", ()) or ():
            pad_net[(str(ref), str(pad))] = net.name
    for ko in keepouts:
        if getattr(ko, "copperpour", "allowed") != "not_allowed":
            continue
        x0, y0, x1, y1 = ko.rect_mm
        lo_x, hi_x = min(x0, x1), max(x0, x1)
        lo_y, hi_y = min(y0, y1), max(y0, y1)
        allowed = set(getattr(ko, "allow_nets", ()) or ())
        for part in circuit.parts:
            try:
                bx, by, brot = _effective_pose(part)
                centres = pad_world_positions(part, at=(bx, by), rot_deg=brot)
            except Exception:
                continue
            for num, (px, py) in (centres or {}).items():
                if not (lo_x <= px <= hi_x and lo_y <= py <= hi_y):
                    continue
                net = pad_net.get((part.ref, str(num)))
                if net is None or net in allowed:
                    continue
                out.append(
                    f"keepout {ko.name!r} bars copper pour but contains pad "
                    f"{num} of {part.ref} on net {net!r} at "
                    f"({px:.2f}, {py:.2f}) mm — the pour cannot reach that pad. "
                    f"Shrink the region, or add {net!r} to its allow_nets."
                )
    return out


def _pad_net_index(circuit) -> dict[tuple[str, str], str]:
    """``(ref, pad) → net name`` for every node in the circuit."""
    idx: dict[tuple[str, str], str] = {}
    for net in getattr(circuit, "nets", ()) or ():
        for ref, pad in getattr(net, "nodes", ()) or ():
            idx[(str(ref), str(pad))] = net.name
    return idx


def _net_pad_centres(circuit) -> dict[str, list[tuple[float, float]]]:
    """``net name → [(x, y) mm]`` pad centres, in board coordinates.

    Best-effort: a part whose pad geometry can't be resolved is skipped rather
    than sinking the emit (same contract as the orphaned-pad warning).
    """
    from .footprint_geom import pad_world_positions
    pad_net = _pad_net_index(circuit)
    out: dict[str, list[tuple[float, float]]] = {}
    for part in circuit.parts:
        try:
            bx, by, brot = _effective_pose(part)
            centres = pad_world_positions(part, at=(bx, by), rot_deg=brot)
        except Exception:
            continue
        for num, (px, py) in (centres or {}).items():
            net = pad_net.get((part.ref, str(num)))
            if net is None:
                continue
            out.setdefault(net, []).append((float(px), float(py)))
    return out


def _keepout_allow_corridors(
    circuit, keepouts: list, *, corridor_mm: float = _KEEPOUT_ALLOW_CORRIDOR_MM,
) -> dict[str, list[list[float]]]:
    """SR-547 ask 1c — per-keep-out corridor rectangles that let ``allow_nets`` in.

    A declared keep-out reaches the autorouter only as the Specctra ``(keepout
    …)`` polygon KiCad's DSN export writes from the zone, and **that polygon is
    net-blind**: Freerouting 2.2.4 inserts it via
    ``BasicBoard.insert_obstacle(area, layer, clearance_class, fixed)``, an
    overload with no net array at all (verified by ``javap`` against
    ``freerouting-2.2.4.jar``; the ``(plane <net> …)`` scope is the only DSN
    construct that carries a net, and it is inserted with ``is_obstacle=false``,
    so it bars nothing). The consequence is issue SR-547's report: the antenna
    feed is walled out of the region it must enter and comes back
    ``needs_placement``, even though a hand-drawn track there is DRC-clean.

    Since the router cannot be told "everyone but RF_ANT", it is told *where*
    RF_ANT may pass: for each allowed net with a pad inside the region, an
    axis-aligned corridor of width ``corridor_mm`` from that pad out to the
    nearest region edge, aimed at the rest of that net's copper. The DSN
    keep-out is then emitted as the region **minus** those corridors
    (:func:`autorouter.dsn_si.rewrite_board_keepouts`). Nothing about
    enforcement changes — the ``.kicad_dru`` ``insideArea`` rule still bars
    every other net from the whole region, corridor included — so a stray net
    that routes through is still a DRC error, it just stops being *impossible*
    for the net that was invited.

    Returns ``{keepout name: [[x0, y0, x1, y1], …]}``, omitting keep-outs with
    no allowed net inside them. Never raises.
    """
    out: dict[str, list[list[float]]] = {}
    if not keepouts:
        return out
    try:
        net_pads = _net_pad_centres(circuit)
    except Exception:
        return out
    half = max(float(corridor_mm), 0.0) / 2.0
    if half <= 0.0:
        return out
    for ko in keepouts:
        allowed = list(getattr(ko, "allow_nets", ()) or ())
        if not allowed:
            continue
        x0, y0, x1, y1 = ko.rect_mm
        lo_x, hi_x = min(x0, x1), max(x0, x1)
        lo_y, hi_y = min(y0, y1), max(y0, y1)
        rects: list[list[float]] = []
        for net in allowed:
            centres = net_pads.get(net) or []
            inside = [(px, py) for px, py in centres
                      if lo_x <= px <= hi_x and lo_y <= py <= hi_y]
            if not inside:
                continue
            outside = [(px, py) for px, py in centres
                       if not (lo_x <= px <= hi_x and lo_y <= py <= hi_y)]
            for px, py in inside:
                rects.append(_corridor_rect(
                    px, py, (lo_x, lo_y, hi_x, hi_y), outside, half))
        if rects:
            out[ko.name] = rects
    return out


def _emit_board_keepout_zones(keepouts: list, board_layers: int) -> list[str]:
    """Rule areas for the spec's ``board.keepouts`` (SR-496).

    Emitted alongside the switcher keep-outs but with the spec's own flags, so
    ``copperpour: "not_allowed"`` actually voids the pour — the constraint an
    on-board antenna needs and that no spec key could express before.
    """
    zones: list[str] = []
    for ko in keepouts:
        x0, y0, x1, y1 = ko.rect_mm
        pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
        zones.append(_emit_keepout_zone(
            ko.name, pts, _board_keepout_layers(ko, board_layers),
            tracks=ko.tracks, vias=ko.vias, pads=ko.pads,
            copperpour=ko.copperpour, footprints=ko.footprints))
    return zones


def _emit_mounting_holes(holes: list) -> list[str]:
    return [_emit_mounting_hole(mh.ref or f"MH{i + 1}", mh)
            for i, mh in enumerate(holes)]


def _emit_hole_keepout_zones(holes: list, board_layers: int) -> list[str]:
    """A rule area on every copper layer round each hole with a ``keepout_diameter_mm``.

    KiCad enforces the area's own flags with no ``.kicad_dru`` rule (measured on
    10.0.9: ``items_not_allowed`` for a track, a via and a footprint on either
    side), and the router's DSN carries it as a keep-out. ``pads`` stays allowed:
    barring them reports the hole's own pad, and a foreign pad is reported as its
    footprint. A board-level area, the form ``board.keepouts`` already has."""
    layers = tuple(_copper_layer_names(board_layers))
    return [_emit_keepout_zone(f"{mh.ref or f'MH{i + 1}'} keepout",
                               circle_outline(mh.at_mm, mh.keepout_diameter_mm), layers,
                               copperpour="not_allowed", footprints="not_allowed")
            for i, mh in enumerate(holes) if mh.has_keepout]


def _emit_fiducial(ref: str, fid) -> str:
    """One fiducial footprint (SR-760): bare copper dot, oversized mask opening.

    Modelled on KiCad's own ``Fiducial:Fiducial_1mm_Mask2mm`` and on
    :func:`_emit_mounting_hole` for the synthetic-footprint shape. Three
    details are load-bearing:

    * **No paste.** The pad layers are ``F.Cu`` + ``F.Mask`` only. A fiducial
      with ``F.Paste`` gets a stencil aperture and comes back with a solder
      blob on it, which is exactly the reflective dome the camera cannot read.
    * **Empty pad number + net 0.** It carries no net, and the blank number is
      what keeps it out of the netlist and out of the footprint validator's
      mask-expansion check (that check grades slivers between real lands; a
      deliberate 2 mm aperture is not one).
    * **``solder_mask_margin``** expresses the opening as a per-side expansion
      — ``(mask_dia - copper_dia) / 2``. This is the first place the writer
      emits that token.
    """
    x, y = fid.at_mm
    margin = (fid.mask_dia_mm - fid.copper_dia_mm) / 2.0
    fp_uuid = _deterministic_uuid(f"fiducial:{ref}:{x}:{y}")
    pad_uuid = _deterministic_uuid(f"fiducial:{ref}:pad")
    # Keep the pour off the dot by the same distance the mask clears it, so a
    # fiducial dropped into a ground plane keeps its contrast ring in copper
    # as well as in mask.
    clearance = margin + 0.1
    pad = (
        f'\t\t(pad "" smd circle\n'
        f"\t\t\t(at 0 0)\n"
        f"\t\t\t(size {fid.copper_dia_mm:g} {fid.copper_dia_mm:g})\n"
        f'\t\t\t(layers "F.Cu" "F.Mask")\n'
        f"\t\t\t(solder_mask_margin {margin:g})\n"
        f"\t\t\t(clearance {clearance:g})\n"
        f'\t\t\t(net 0 "")\n'
        f'\t\t\t(uuid "{pad_uuid}")\n'
        f"\t\t)"
    )
    return (
        f'\t(footprint "kicad_mcp:Fiducial"\n'
        f'\t\t(layer "F.Cu")\n'
        f'\t\t(uuid "{fp_uuid}")\n'
        f"\t\t(at {x:.4f} {y:.4f})\n"
        f'\t\t(descr "Fiducial, {fid.copper_dia_mm:g}mm copper, '
        f'{fid.mask_dia_mm:g}mm mask opening ({fid.kind})")\n'
        f'\t\t(tags "fiducial")\n'
        f"\t\t(attr smd board_only exclude_from_pos_files exclude_from_bom "
        f"allow_missing_courtyard)\n"
        f'\t\t(property "Reference" "{_escape(ref)}"\n'
        f"\t\t\t(at 0 0 0)\n"
        f'\t\t\t(layer "F.Fab")\n'
        f'\t\t\t(uuid "{_deterministic_uuid(f"fiducial:{ref}:ref")}")\n'
        f"\t\t\t(effects (font (size 1 1) (thickness 0.15)))\n"
        f"\t\t)\n"
        f"{pad}\n"
        f"\t\t(embedded_fonts no)\n"
        f"\t)"
    )


def _emit_fiducials(fiducials: list) -> list[str]:
    return [_emit_fiducial(f.ref or f"FID{i + 1}", f)
            for i, f in enumerate(fiducials)]


def _fiducial_obstacles(circuit: CircuitSpec, board) -> list[tuple[float, float, float, float]]:
    """AABBs a fiducial must not land on: part courtyards, holes, keep-outs.

    Courtyards (not just pads) because the dot has to be visible to a camera
    looking straight down — a fiducial under a part body is not a fiducial.
    """
    from .footprint_geom import courtyard_rect_world  # lazy: import cycle

    out: list[tuple[float, float, float, float]] = []
    for part in circuit.parts:
        if part.footprint not in FOOTPRINT_CATALOG:
            continue
        bx, by, brot = _effective_pose(part)
        try:
            out.append(courtyard_rect_world(part, at=(bx, by), rot_deg=brot))
        except Exception:  # a geometry miss must not sink an emit
            continue
    if board is not None:
        for mh in board.mounting_holes:
            r = max(mh.diameter_mm, mh.keepout_diameter_mm or 0.0) / 2.0
            x, y = mh.at_mm
            out.append((x - r, y - r, x + r, y + r))
        out.extend(tuple(ko.rect_mm) for ko in board.keepouts)  # type: ignore[misc]
    return out


def _resolve_fiducials(
    circuit: CircuitSpec,
    board,
    edge_rect: tuple[float, float, float, float] | None,
) -> tuple[list, list[str], dict]:
    """Auto-place global + local fiducials (SR-760). Returns (sites, warnings, report).

    Runs AFTER page-centring and outline resolution, so ``edge_rect`` is the
    final board edge and the placed coordinates need no later shift — unlike
    ``board.mounting_holes``, which ``_center_on_page`` has to re-offset.

    Any fiducials already declared on the BoardSpec are kept as-is and counted;
    auto-placement only fills in what the author did not pin.
    """
    # lazy: keeps the emitter's imports flat
    from silkrein.core.authoring.pcb import fiducials as _fid

    from .footprint_geom import courtyard_rect_world  # lazy: import cycle

    declared = list(board.fiducials) if board is not None else []
    warnings_out: list[str] = []
    report: dict = {"declared": len(declared), "auto_global": 0,
                    "auto_local": 0, "fine_pitch_parts": []}
    if edge_rect is None:
        warnings_out.append(
            "fiducials requested but the board has no resolvable outline — "
            "none placed")
        return declared, warnings_out, report

    profile = get_fab_profile(board.fab_profile if board is not None else None)
    obstacles = _fiducial_obstacles(circuit, board)
    keepout_r = profile.fiducial_mask_dia_mm / 2.0 + profile.fiducial_copper_clearance_mm

    sites: list = list(declared)
    # Globals — only when the author pinned none. Mixing auto-placed globals
    # into a hand-authored pattern would silently change its asymmetry.
    if not any(f.kind == "global" for f in declared):
        placed, warn = place_globals(
            board, edge_rect, obstacles,
            edge_margin_mm=profile.fiducial_edge_clearance_mm, keepout_radius_mm=keepout_r)
        warnings_out.extend(warn)
        for i, s in enumerate(placed):
            sites.append(Fiducial(
                at_mm=s.at_mm, ref=f"FID{i + 1}",
                copper_dia_mm=profile.fiducial_copper_dia_mm,
                mask_dia_mm=profile.fiducial_mask_dia_mm,
                kind="global"))
        report["auto_global"] = len(placed)

    # Locals — one beside each fine-pitch part that has none nearby.
    existing_pts = [f.at_mm for f in sites]
    obstacles += off_board_boxes(board)
    on_board = site_test(board, edge_rect, keepout_r, keepout_r)
    local_idx = 0
    for part in circuit.parts:
        if part.footprint not in FOOTPRINT_CATALOG:
            continue
        cat = FOOTPRINT_CATALOG[part.footprint]
        centers = [(px, py) for (_n, (px, py), _s) in cat["pads"]]
        if not _fid.is_fine_pitch(centers, profile.local_fiducial_pitch_mm):
            continue
        report["fine_pitch_parts"].append(part.ref)
        bx, by, brot = _effective_pose(part)
        near = _fid.nearest_distance((bx, by), existing_pts)
        if near is not None and near <= profile.local_fiducial_radius_mm:
            continue
        try:
            court = courtyard_rect_world(part, at=(bx, by), rot_deg=brot)
        except Exception:
            continue
        pt = _fid.place_local_fiducial(
            court, edge_rect=edge_rect,
            gap_mm=profile.fiducial_copper_clearance_mm + 1.0,
            keepout_radius_mm=keepout_r, obstacles=obstacles, fits=on_board)
        if pt is None:
            warnings_out.append(
                f"fine-pitch part {part.ref} has no clear spot for a local "
                f"fiducial — place one by hand or move the part")
            continue
        local_idx += 1
        sites.append(Fiducial(
            at_mm=pt, ref=f"FIDL{local_idx}",
            copper_dia_mm=profile.fiducial_copper_dia_mm,
            mask_dia_mm=profile.fiducial_mask_dia_mm,
            kind="local", owner=part.ref))
        existing_pts.append(pt)
        obstacles.append((pt[0] - keepout_r, pt[1] - keepout_r,
                          pt[0] + keepout_r, pt[1] + keepout_r))
    report["auto_local"] = local_idx
    return sites, warnings_out, report



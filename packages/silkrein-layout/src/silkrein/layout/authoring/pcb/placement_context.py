"""SR-1892 item 1 — what an agent needs BEFORE its first placement, from the spec alone.

SR-1883 measured six agents placing ``rp2040_min``. Six of six spent their first
build discovering footprint geometry (where the origin sits, where the pads
are, how big the courtyard is), six of six asked for the design rules and the
pour layers, and three were misled by "GND is poured" into leaving no room for
a via — the pour is B.Cu only on a 2-layer board, so every SMD GND pad needs
one. None of that needs a board: it is all a function of the spec.

Everything here is read through the same functions the build uses, so it is
what the build would emit:

* geometry — :func:`footprint_registry.catalog_entry` pads and
  :func:`footprint_geom.courtyard_offset_rect` (SR-1804/SR-1891: the real, offset
  box — a 1x20 header is ``(-2, -3.6, 2, 50.3)`` about pin 1, not symmetric);
* net classes — :func:`net_settings._board_net_settings`, i.e. AFTER the
  SR-1895/SR-1908 fab-floor clamp;
* pours — :func:`board_spec.assign_planes` + :func:`zones._pour_nets`, the two
  calls ``generate_pours`` makes.

The result is sized for a context window: one entry per distinct footprint
(with the refs that use it), numbers rounded to 1 µm, no prose except the
``consequences`` lines, which exist because the facts they state were misread.
"""
from __future__ import annotations

from silkrein.core.netclass_patterns import holds_net
from silkrein.parts.authoring.pcb.footprint_registry import catalog_entry

from .footprint_geom import (
    COURTYARD_CLEARANCE_MM,
    _is_through_hole,
    courtyard_offset_rect,
    library_courtyard_rects,
)
from .placement_board import KICAD_DEFAULT_EDGE_CLEARANCE_MM

FRAME = ("footprint-local mm at rotation 0, y down, relative to the footprint origin "
         "(the x,y you place); world = at + R(-rot)*local, i.e. +rot turns the part "
         "counter-clockwise on screen")
_CENTRED_MM = 0.05
_MIN_ROW = 4
_KICAD_DEFAULT_CLASS = {"track": 0.2, "clearance": 0.2, "via": [0.6, 0.3]}
# SR-2042: three of three agents could not tell from the output whether the
# boxes already carried the clearance, and one built a pre-checker that added
# it a second time. They do; say so next to the number.
COURTYARD_BOX_NOTE = (
    "footprints[].courtyard ALREADY INCLUDES courtyard_clearance_mm on every side (smd: "
    "never inside the drawn courtyard; tht: plus silk and reference text): do not add it "
    "again, boxes that touch are legal. "
    "kicad_courtyard is the drawn outline check_placement and KiCad DRC grade for overlap.")


def _r(v: float) -> float:
    v = round(float(v), 3)
    return 0.0 if v == 0 else v


def _origin(rect, pads) -> tuple[str, list[float]]:
    """Where the origin sits relative to the body: ``center`` | ``pad<N>`` |
    ``offset``, plus the body (courtyard) centre in footprint-local mm."""
    cx, cy = (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2
    centre = [_r(cx), _r(cy)]
    if abs(cx) <= _CENTRED_MM and abs(cy) <= _CENTRED_MM:
        return "center", centre
    for num, (px, py), _size in pads:
        if abs(px) <= 1e-6 and abs(py) <= 1e-6 and str(num):
            return f"pad{num}", centre
    return "offset", centre


def _pad_rows(pads) -> tuple[list[dict], dict]:
    """Split a pad list into regular ``rows`` and the ``rest``.

    A row is >= 4 consecutively numbered pads of one size on a constant step —
    one side of a QFN, a pin header. ``{"pads": "1-14", "at": [x, y] of the
    first, "step": [dx, dy], "size": [w, h]}`` says what 14 four-number entries
    would, in a tenth of the tokens. Everything else stays ``{number: [x, y,
    w, h]}``; a repeated pad number (shield tabs) keeps each land as ``N#k``.
    """
    rows: list[dict] = []
    rest: dict[str, list[float]] = {}
    run: list = []

    def flush() -> None:
        if len(run) >= _MIN_ROW:
            (n0, (x0, y0), size), (_n1, (x1, y1), _s) = run[0], run[1]
            rows.append({"pads": f"{n0}-{run[-1][0]}", "at": [_r(x0), _r(y0)],
                         "step": [_r(x1 - x0), _r(y1 - y0)], "size": [_r(size[0]), _r(size[1])]})
        else:
            for num, (px, py), (pw, ph) in run:
                key = str(num)
                k = 2
                while key in rest:
                    key = f"{num}#{k}"
                    k += 1
                rest[key] = [_r(px), _r(py), _r(pw), _r(ph)]
        run.clear()

    def continues(pad) -> bool:
        num, (px, py), size = pad
        pnum, (qx, qy), psize = run[-1]
        if not (str(num).isdigit() and str(pnum).isdigit() and int(num) == int(pnum) + 1):
            return False
        if max(abs(size[0] - psize[0]), abs(size[1] - psize[1])) > 1e-6:
            return False
        if len(run) == 1:
            return True
        (_n, (ax, ay), _s) = run[-2]
        return abs((px - qx) - (qx - ax)) < 1e-6 and abs((py - qy) - (qy - ay)) < 1e-6

    for pad in pads:
        if run and not continues(pad):
            flush()
        run.append(pad)
    flush()
    return rows, rest


def _drilled_pads(cat) -> dict[str, float]:
    """``{pad number: drill mm}`` for the through pads of a catalog entry."""
    meta = cat.get("pad_meta") or {}
    out = {str(n): float(m["drill_mm"]) for n, m in meta.items() if m.get("drill_mm")}
    if not out and str(cat.get("attr", "")) == "through_hole":
        out = {str(p[0]): 0.0 for p in cat["pads"]}
    return out


def _footprint_entry(part) -> dict:
    cat = catalog_entry(part)
    pads = cat["pads"]
    rect = courtyard_offset_rect(part, rot_deg=0.0)
    origin, centre = _origin(rect, pads)
    rows, rest = _pad_rows(pads)
    out: dict = {
        "refs": [],
        "mount": "tht" if _is_through_hole(cat) else "smd",
        "origin": origin,
        "body_center": centre,
        "courtyard": [_r(v) for v in rect],
    }
    drawn = library_courtyard_rects(part, 0.0)
    if drawn:
        out["kicad_courtyard"] = [_r(min(r[0] for r in drawn)), _r(min(r[1] for r in drawn)),
                                  _r(max(r[2] for r in drawn)), _r(max(r[3] for r in drawn))]
    if rows:
        out["pad_rows"] = rows
    if rest:
        out["pads"] = rest
    drills = {n: _r(d) for n, d in _drilled_pads(cat).items() if d}
    if drills:
        # One number when every pad is drilled alike (a header), a map otherwise.
        same = len(set(drills.values())) == 1 and len(drills) == len({str(p[0]) for p in pads})
        out["drill"] = next(iter(drills.values())) if same else drills
    return out


def _fill_nets(classes: dict, ns: dict, names: list[str]) -> None:
    """Each net of ``names`` into ``classes[...]["nets"]`` as KiCad will class it: a net named
    ``VBAT+`` is a pattern that holds ``VBAT`` too (#1266). Two classes of one net: the lower
    ``priority`` number, then the name."""
    rank = {c["name"]: (c.get("priority", -1), c["name"]) for c in ns.get("classes") or []}
    rows = [(p.get("pattern"), p.get("netclass")) for p in ns.get("netclass_patterns") or []]
    rows = [row for row in rows if row[1] in classes and row[1] != "Default"]
    placed: set[str] = set()
    for pattern, cname in sorted(rows, key=lambda row: rank[row[1]]):
        # the net the pattern is named for first, as the build lists them
        for net in [pattern, *names] if pattern in names else names:
            if net not in placed and holds_net(pattern, net):
                placed.add(net)
                classes[cname]["nets"].append(net)


def _net_classes(circuit) -> tuple[dict, list, str]:
    """``(classes, clamps, source)`` — the build's own net-settings block."""
    from ..net_settings import _board_net_settings
    clamps: list = []
    ns = _board_net_settings(circuit, clamps_out=clamps)
    if not ns:
        return {"Default": dict(_KICAD_DEFAULT_CLASS, nets="*")}, [], "kicad_default"
    classes: dict[str, dict] = {}
    for cls in ns.get("classes") or []:
        entry = {"track": _r(cls["track_width"]), "clearance": _r(cls["clearance"]),
                 "via": [_r(cls["via_diameter"]), _r(cls["via_drill"])]}
        if "diff_pair_gap" in cls:
            entry["diff_pair"] = [_r(cls.get("diff_pair_width", cls["track_width"])),
                                  _r(cls["diff_pair_gap"])]
        entry["nets"] = "*" if cls["name"] == "Default" else []
        classes[cls["name"]] = entry
    _fill_nets(classes, ns, sorted(n.name for n in circuit.nets))
    return classes, clamps, "build"


def _outline_entry(board) -> dict:
    """:func:`_outline_shape`, with ``cutouts`` ``[{name, polygon}]`` on a board that
    has holes milled through it."""
    entry = _outline_shape(board)
    if board is not None and board.cutouts:
        entry["cutouts"] = [{"name": c.name, "polygon": [[_r(x), _r(y)] for x, y in c.polygon]}
                            for c in board.cutouts]
    return entry


def _outline_shape(board) -> dict:
    """The outline the spec fixes, as the build will draw it (SR-2042).

    ``board.outline_polygon`` wins over ``size_mm`` in the emitter, and
    ``size_mm`` is laid from ``origin_mm`` — so ``size_mm`` alone gave ``null``
    for a polygon board and never said where the rectangle sits. ``source`` is
    ``size_mm`` | ``outline_polygon`` | ``none``; ``rect_mm`` is ``[x0, y0,
    x1, y1]`` in board coordinates (the polygon's bounding box for a polygon,
    which also carries ``polygon``). ``none`` is a statement, not a gap: the
    spec fixes no outline and Edge.Cuts follows the placement (``consequences``
    says so in words)."""
    if board is not None and board.outline_polygon:
        pts = [(float(x), float(y)) for x, y in board.outline_polygon]
        xs, ys = [q[0] for q in pts], [q[1] for q in pts]
        rect = (min(xs), min(ys), max(xs), max(ys))
        return {"size_mm": [_r(rect[2] - rect[0]), _r(rect[3] - rect[1])],
                "source": "outline_polygon", "rect_mm": [_r(v) for v in rect],
                "polygon": [[_r(x), _r(y)] for x, y in pts]}
    if board is not None and board.size_mm:
        (ox, oy), (w, h) = board.origin_mm, board.size_mm
        return {"size_mm": [_r(w), _r(h)], "source": "size_mm",
                "rect_mm": [_r(ox), _r(oy), _r(ox + w), _r(oy + h)]}
    return {"size_mm": None, "source": "none"}


def _board_entry(circuit, *, pour_power_planes: bool, generate_stitching: bool) -> dict:
    from silkrein.core.authoring.board_spec import (
        assign_planes,
        copper_layer_names,
        get_fab_profile,
    )
    from silkrein.core.authoring.board_spec_rules import board_design_rules, resolve_design_rules

    from .zones import _pour_nets
    board = circuit.board
    layers = board.layers if board is not None else 2
    names = copper_layer_names(layers)
    outline = _outline_entry(board)
    out: dict = {"layers": names, "size_mm": outline.pop("size_mm"), "outline": outline,
                 "fab_profile": board.fab_profile if board is not None else None}
    if board is not None:
        rules = board_design_rules(board)
        dr = resolve_design_rules(board)
        from silkrein.core.authoring.fab_capabilities import rule_floor
        profile = get_fab_profile(board.fab_profile)
        out["min"] = {
            "track": _r(rules["min_track_width"]), "clearance": _r(rules["min_clearance"]),
            "via": [_r(rules["min_via_diameter"]),
                    _r(rule_floor(profile, "min_via_drill_mm",
                                  max(dr.min_via_drill_mm, dr.min_hole_mm)))],
            "annular": _r(rules["min_via_annular_width"]),
            "hole_to_hole": _r(rules["min_hole_to_hole"]),
            "hole_clearance": _r(rules["min_hole_clearance"]),
            "edge_clearance": _r(rules.get("min_copper_edge_clearance",
                                           KICAD_DEFAULT_EDGE_CLEARANCE_MM)),
        }
    else:
        out["min"] = {"edge_clearance": KICAD_DEFAULT_EDGE_CLEARANCE_MM}
    ground, power = _pour_nets(circuit)
    plan = assign_planes(layers, want_power=bool(pour_power_planes and power))
    power_layer = plan.power_layers[0] if plan.power_layers else None
    gnd_layers = ([ly for ly in names if ly != power_layer] if generate_stitching
                  else list(plan.gnd_layers))
    pours = [{"net": g, "layers": gnd_layers} for g in ground if gnd_layers]
    if power_layer is not None and power:
        pours.append({"net": power[0], "layers": [power_layer]})
    out["pours"] = pours
    out["power_nets"] = power
    return out


def _consequences(circuit, board: dict, classes: dict, part_layer: dict,
                  smd_lands: dict) -> list[str]:
    """The facts SR-1883's agents misread, stated once each. ``smd_lands[ref]``
    is ``{pad number: how many undrilled lands carry it}`` — a tact switch has
    two lands per pin, and each needs its own way to the pour."""
    lines: list[str] = []
    net_of_class = {n: c for c, v in classes.items() if isinstance(v["nets"], list)
                    for n in v["nets"]}
    for pour in board["pours"]:
        net, layers = pour["net"], pour["layers"]
        nodes = next((n.nodes for n in circuit.nets if n.name == net), [])
        need = sum(smd_lands.get(r, {}).get(str(p), 0) for r, p in nodes
                   if part_layer.get(r, "F.Cu") not in layers)
        cls = classes.get(net_of_class.get(net, "Default"), classes["Default"])
        if need:
            lines.append(
                f"{net} is poured on {'+'.join(layers)} only: each of the {need} SMD "
                f"{net} pads needs a via ({cls['via'][0]}/{cls['via'][1]} mm) and room for "
                "one next to the pad")
        else:
            lines.append(f"{net} is poured on {'+'.join(layers)}: every {net} pad reaches it")
    poured = {p["net"] for p in board["pours"]}
    unpoured = [n for n in board.get("power_nets", []) if n not in poured]
    if unpoured:
        lines.append("not poured, must be routed as tracks: " + ", ".join(unpoured))
    if len(board["layers"]) == 2 and board["pours"]:
        lines.append(f"signal layer is F.Cu; a track on {board['pours'][0]['layers'][0]} "
                     "cuts the return pour")
    edge = board["min"].get("edge_clearance")
    if board["outline"]["source"] == "none":
        lines.append("the spec fixes no outline (board.size_mm / board.outline_polygon): "
                     "Edge.Cuts will be drawn round the placed parts")
    if edge:
        lines.append(f"copper (pads, tracks, vias) must stay {edge} mm inside the outline")
    return lines


def describe_placement_context(
    spec: dict,
    *,
    pour_power_planes: bool = False,
    generate_stitching: bool = False,
) -> dict:
    """Footprint geometry, routing rules and pour layers for ``spec`` — no board.

    Returns ``{ok, frame, courtyard_clearance_mm, courtyard_box, footprints,
    parts, net_classes, net_classes_source, board, consequences}``:

    * ``courtyard_box`` — ``{includes_clearance: True, note}``:
      ``footprints[].courtyard`` already carries ``courtyard_clearance_mm`` on
      every side; touching boxes are legal (SR-2042).

    * ``footprints[name]`` — ``refs`` using it, ``mount`` (``smd``/``tht``),
      ``origin`` (``center`` / ``pad<N>`` / ``offset``: where the footprint
      origin — the point a placement positions — sits relative to the body),
      ``body_center`` (courtyard centre, footprint-local), ``courtyard``
      ``[x0, y0, x1, y1]`` relative to the origin (the placer's box: pads +
      ``courtyard_clearance_mm`` or, for an SMD part, the drawn courtyard
      where that reaches further (SR-2828); for a through-hole part the drawn
      courtyard grown by the clearance, plus its silk and reference text),
      ``kicad_courtyard``
      (the drawn outline's bounding box, no clearance — what KiCad and
      ``check_placement`` grade for overlap; absent when the footprint draws
      none), ``pad_rows``
      (regular runs: ``{pads: "1-14", at, step, size}``), ``pads``
      ``{number: [x, y, w, h]}`` for the rest, and ``drill`` for through pads.
    * ``parts[ref]`` — ``{pad: net}`` (unconnected pads omitted).
    * ``net_classes[name]`` — ``track``, ``clearance``, ``via``
      ``[diameter, drill]``, ``nets`` (``"*"`` for Default), as the build emits
      them after the fab-floor clamp; ``netclass_fab_clamps`` when it clamped.
    * ``board`` — ``layers``, ``size_mm`` (``[w, h]``; a polygon's bounding
      box; ``None`` only when the spec fixes no outline), ``outline``
      (``{source: size_mm | outline_polygon | none, rect_mm: [x0, y0, x1,
      y1]}`` in board coordinates, plus ``polygon`` for a polygon; ``none``
      has no ``rect_mm`` and a ``consequences`` line says so),
      ``fab_profile``, ``min`` (fab floors incl.
      ``edge_clearance``), ``pours`` (what ``generate_pours`` would pour:
      ``[{net, layers}]``), ``power_nets``.
    * ``consequences`` — short statements of what the pours and rules imply.
    * ``bga_escape`` — only when the spec has an area array (SR-2550): per part
      which escape (dogbone via, via-in-pad, channel) fits each net class's
      rules, the binding rule and margin, and ``warnings`` naming the rule
      that blocks a dogbone and the rule change or fab profile that would
      not. Its messages are repeated in ``consequences``.

    ``ok: False`` with a ``reason`` when the spec cannot be parsed. A part
    whose footprint is not registered is listed under ``unresolved`` rather
    than failing the whole description.
    """
    from ..pcb_writer import parse_spec
    try:
        circuit = parse_spec(spec)
    except Exception as exc:
        return {"ok": False, "reason": f"{type(exc).__name__}: {exc}"}
    footprints: dict[str, dict] = {}
    unresolved: list[dict] = []
    part_layer: dict[str, str] = {}
    smd_lands: dict[str, dict] = {}
    for part in circuit.parts:
        if part.ref in part_layer:              # a multi-unit part is one footprint
            continue
        part_layer[part.ref] = part.layer
        try:
            entry = footprints.get(part.footprint) or _footprint_entry(part)
        except Exception as exc:
            unresolved.append({"ref": part.ref, "footprint": part.footprint,
                               "reason": type(exc).__name__})
            continue
        footprints[part.footprint] = entry
        entry["refs"].append(part.ref)
        cat = catalog_entry(part)
        holes = _drilled_pads(cat)
        lands: dict[str, int] = {}
        for pad in cat["pads"]:
            if str(pad[0]) not in holes:
                lands[str(pad[0])] = lands.get(str(pad[0]), 0) + 1
        smd_lands[part.ref] = lands
    parts: dict[str, dict] = {ref: {} for ref in part_layer}
    for net in circuit.nets:
        for ref, pad in net.nodes:
            if ref in parts:
                parts[ref][str(pad)] = net.name
    try:
        classes, clamps, source = _net_classes(circuit)
        board = _board_entry(circuit, pour_power_planes=pour_power_planes,
                             generate_stitching=generate_stitching)
    except Exception as exc:
        return {"ok": False, "reason": f"{type(exc).__name__}: {exc}"}
    out = {
        "ok": True,
        "frame": FRAME,
        "courtyard_clearance_mm": COURTYARD_CLEARANCE_MM,
        "courtyard_box": {"includes_clearance": True, "note": COURTYARD_BOX_NOTE},
        "footprints": footprints,
        "parts": parts,
        "net_classes": classes,
        "net_classes_source": source,
        "board": board,
        "consequences": _consequences(circuit, board, classes, part_layer, smd_lands),
    }
    from .bga_escape import spec_bga_escape, summarize
    escape = spec_bga_escape(circuit, classes, board)
    if escape is not None:
        out["bga_escape"] = summarize(escape)
        out["consequences"] += [w["message"] for w in escape["warnings"]]
    if clamps:
        out["netclass_fab_clamps"] = [
            {k: c.get(k) for k in ("netclass", "field", "requested", "clamped_to")}
            for c in clamps]
    if unresolved:
        out["unresolved"] = unresolved
    return out

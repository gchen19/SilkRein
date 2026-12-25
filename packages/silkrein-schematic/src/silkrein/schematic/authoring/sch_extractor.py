"""Extract a circuit spec (parts + nets) from an existing ``.kicad_sch``.

Round-trip the solar_charger testbed: parse a real human-authored schematic
into the same ``{parts, nets}`` shape :func:`build_project` consumes, so we
can replay it through the authoring pipeline and compare the rendered output
to the original.

Approach:
- **Parts.** Walk top-level ``(symbol …)`` instances, skipping the
  ``lib_symbols`` definition block. Pull ``Reference`` / ``Value`` /
  ``Footprint`` properties, ``lib_id``, ``at (x y rot)``, ``mirror``, and the
  pin UUIDs.
- **Nets.** Parse ``(wire …)``, ``(label …)``, ``(hierarchical_label …)``,
  and power-symbol instances. Build a connectivity graph keyed by quantized
  (x, y) position: pins, wire endpoints, and labels all become nodes; wire
  segments merge the two endpoints into the same component; a label joins the
  wire it sits on, at an end or along it, and same-name labels merge their
  components across the sheet. The resulting
  components are named by label text, power net, or auto-generated
  ``Net-(RefX-PadY)`` when unnamed.

Limitations the extractor deliberately leaves on the table:
- **Hierarchical labels** surface as net names but cross-sheet unification
  is not implemented — each sheet is parsed independently.
- **Sub-units** of multi-unit symbols (Op-amps with unit A/B/C) are flattened
  by reference; currently we just record the outer instance and its own pins.
- **No_connect** markers are treated as sinks; a pin with a no_connect is
  dropped from the net list, which matches how ERC interprets them.
- **Bus wires and bus entries** are not parsed; the solar_charger sheets we
  care about use plain wires + labels only.
- **A junction in the middle of a wire** does not join it. KiCad splits a wire
  at a junction when it saves, so this needs a file something else wrote.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import sexpdata
from silkrein.core import sexpr
from silkrein.core.authoring.sch.support_pins import marked_texts
from silkrein.core.schematic_upgrade import current_format_text
from silkrein.parts.authoring.symbol_lib import lib_symbols_body_style

from .sch import spec_net_names
from .sch.emit import (
    parse_net_intent_property_name as _parse_net_intent_property_name,
)

# --- coord quantization ---

_QUANT = 0.01  # mm — KiCad saves coords at 4 decimals; 0.01 mm is far tighter than any real tolerance


def _q(xy: tuple[float, float]) -> tuple[int, int]:
    return (int(round(xy[0] / _QUANT)), int(round(xy[1] / _QUANT)))


# --- helpers ---


def _at_coords(node: list) -> tuple[float, float, float]:
    """Return ``(x, y, rot)`` from a node's ``(at …)`` child.

    Rotation defaults to 0 when absent. Raises if there's no ``(at …)`` — the
    KiCad format always carries it on anything positioned.
    """
    at = sexpr.first(node, "at")
    if at is None:
        raise ValueError(f"node {sexpr.tag_of(node)!r} missing (at …)")
    vals = [v for v in at[1:] if not isinstance(v, list)]
    x = float(vals[0])
    y = float(vals[1])
    rot = float(vals[2]) if len(vals) >= 3 else 0.0
    return (x, y, rot)


def _prop_value(sym_node: list, name: str) -> Optional[str]:
    """Return the string value of the named ``(property NAME VAL …)`` child."""
    for child in sym_node:
        if sexpr.tag_of(child) != "property":
            continue
        # property's 1st and 2nd children (after the tag) are name and value.
        literals = [c for c in child[1:] if not isinstance(c, list)]
        if len(literals) < 2:
            continue
        if str(literals[0]) == name:
            return str(literals[1])
    return None


def _canonical_footprint(footprint: str) -> str:
    """Map an emitted ``Footprint`` property back to what a spec calls it.

    Issue SR-316: the schematic emitter stamps the PCB-resolved land-pattern id
    (``FOOTPRINT_CATALOG[key]["namespace"]``, e.g.
    ``kicad_mcp:SOIC-8_3.9x5.08mm_P1.27mm``) onto each symbol so the BOM's
    Footprint column is populated. On re-extract:

    * the name of a SHIPPED family becomes its short key (``"SOIC-8"``,
      ``"0402"``). ``kicad_mcp:`` is no library on disk, so the key is the only
      form ``parse_spec`` / ``build_pcb`` can resolve;
    * everything else is returned verbatim. A KiCad library id stays the full
      id (``Package_DIP:DIP-8_W7.62mm``), also when the spec said ``"DIP-8"``:
      the id resolves in any process and names one footprint, while an alias
      is one of several spellings (``PinHeader_1x4`` / ``PinHeader_1x04``).

    The answer depends on ``footprint`` alone (#668). It used to search the
    live ``FOOTPRINT_CATALOG``, so it named whichever key an earlier call in
    the process had registered. A footprint registered at runtime under a key
    of its own (``11d:<mpn>``) therefore comes back as the name on the sheet,
    as it always did in a fresh process.
    """
    from silkrein.parts.authoring.pcb.footprint_catalog import (
        _PASSIVE_FAMILIES,
        STATIC_KEY_FOR_NAMESPACE,
    )
    from silkrein.parts.authoring.pcb.footprint_registry import _PASSIVE_3D_LIB
    key = STATIC_KEY_FOR_NAMESPACE.get(footprint)
    if key is not None:
        return key
    # SR-417: chip passives emit class-correct names (kicad_mcp:C_0402,
    # kicad_mcp:L_0603, …) that all share the one size-keyed catalog entry —
    # strip the class letter back to the catalog key.
    if footprint.startswith("kicad_mcp:"):
        letter, sep, size = footprint[len("kicad_mcp:"):].partition("_")
        if sep and letter in _PASSIVE_3D_LIB and size in _PASSIVE_FAMILIES:
            return size
    return footprint


def _is_power_ref(ref: str) -> bool:
    """Power symbol refs are the auto-generated ``#PWR…`` / ``#FLG…`` family."""
    return ref.startswith("#")


def _rotate_2d(x: float, y: float, rotation_deg: float) -> tuple[float, float]:
    """Mirror of :func:`kicad_mcp.authoring.sch.geometry.rotate_2d` —
    KiCad screen-CCW convention. See that docstring for why we negate
    the angle (math-CCW in Y-down = screen-CW = wrong direction)."""
    import math
    rad = math.radians(-rotation_deg)
    c, s = math.cos(rad), math.sin(rad)
    return (x * c - y * s, x * s + y * c)


def _instance_mirror(sym_node: list) -> str | None:
    """``"x"`` / ``"y"`` from a placed symbol's ``(mirror …)``, else ``None``."""
    node = sexpr.first(sym_node, "mirror")
    axis = str(node[1]) if node is not None and len(node) > 1 else ""
    return axis if axis in ("x", "y") else None


def _pin_offset(
    pin: dict, rotation_deg: float, mirror: str | None,
) -> tuple[float, float]:
    """Sheet offset of a library pin from its symbol's ``(at …)``.

    The library's Y is flipped, then KiCad rotates the symbol, then mirrors it in
    SCREEN space — the order ``sch.geometry.pin_world_position`` uses. Mirroring
    first gives the same answer at 0 / 180 degrees and the wrong one at 90 / 270
    (#571, measured on kicad-cli 10)."""
    rx, ry = _rotate_2d(pin["x_local"], -pin["y_local"], rotation_deg)
    if mirror == "x":
        return rx, -ry
    if mirror == "y":
        return -rx, ry
    return rx, ry


# --- lib_symbols → pin position table ---


def _parse_lib_symbol_pins(
    lib_symbols_node: list,
) -> dict[str, list[dict]]:
    """Return ``{lib_id: [{number, x_local, y_local}, …]}`` for each library symbol.

    The ``lib_symbols`` block in an emitted schematic embeds a copy of every
    referenced library symbol, each with an outer ``(symbol "LibName:PartName" …)``
    and inner sub-unit blocks carrying the pins. Pin positions are library-local
    coords (Y-up); the caller is responsible for flipping + rotating to world.
    """
    out: dict[str, list[dict]] = {}
    if not lib_symbols_node:
        return out
    for top in lib_symbols_node[1:]:
        if not isinstance(top, list) or sexpr.tag_of(top) != "symbol":
            continue
        literals = [c for c in top[1:] if not isinstance(c, list)]
        if not literals:
            continue
        lib_id = str(literals[0])
        pins: list[dict] = []
        # Walk sub-units, which are also named ``(symbol …)`` nested inside top.
        for sub in top:
            if not isinstance(sub, list) or sexpr.tag_of(sub) != "symbol":
                continue
            for pin in sub:
                if not isinstance(pin, list) or sexpr.tag_of(pin) != "pin":
                    continue
                at = sexpr.first(pin, "at")
                num = sexpr.first(pin, "number")
                if at is None or num is None:
                    continue
                at_vals = [v for v in at[1:] if not isinstance(v, list)]
                num_vals = [v for v in num[1:] if not isinstance(v, list)]
                if len(at_vals) < 2 or not num_vals:
                    continue
                pins.append({
                    "number": str(num_vals[0]),
                    "x_local": float(at_vals[0]),
                    "y_local": float(at_vals[1]),
                    # SR-2621: the electrical type (``no_connect``, ``passive`` …).
                    "etype": str(pin[1]) if len(pin) > 1 and not isinstance(pin[1], list) else "",
                })
        out[lib_id] = pins
    return out


# --- part extraction ---


def extract_parts(sch_tree: list) -> list[dict]:
    """Return one dict per top-level instance symbol in the sheet.

    Skips ``lib_symbols`` definitions and power-symbol instances (refs
    starting with ``#``), since power symbols are plumbing KiCad auto-emits
    rather than BOM entities. Each returned dict carries enough fields to
    build a :class:`PartSpec` directly.
    """
    out: list[dict] = []
    for sym in sch_tree[1:]:
        if not isinstance(sym, list) or sexpr.tag_of(sym) != "symbol":
            continue
        # Skip lib_symbols definitions — those are inside a (lib_symbols …) parent,
        # so we only want direct children of the root here. Validate by presence
        # of (instances …) block — instance symbols have it, library ones don't.
        if sexpr.first(sym, "instances") is None:
            continue
        ref = _prop_value(sym, "Reference")
        if ref is None or _is_power_ref(ref):
            continue
        lib_id_node = sexpr.first(sym, "lib_id")
        lib_id = None
        if lib_id_node is not None:
            vals = [v for v in lib_id_node[1:] if not isinstance(v, list)]
            if vals:
                lib_id = str(vals[0])
        x, y, rot = _at_coords(sym)
        value = _prop_value(sym, "Value") or ""
        footprint = _canonical_footprint(_prop_value(sym, "Footprint") or "")
        # R21 (Phase 4c-annotate): round-trip the agent-readable Purpose
        # property if present. Role + Subsystem are also surfaced for
        # downstream describe_part queries; the schematic round-trip
        # already restores them via _emit_custom_properties on re-emit.
        purpose = _prop_value(sym, "Purpose")
        role = _prop_value(sym, "Role")
        subsystem = _prop_value(sym, "Subsystem")
        # R22 (Phase 4c-text-1): round-trip placement_hint from its
        # MCP_-prefixed property. The prefix marks it as agent-only
        # (Decision #5); the property exists for the placer / self-
        # review loop, not for human BOM readers.
        placement_hint = _prop_value(sym, "MCP_PlacementHint")
        # R23 (Phase 4c-text-2): same MCP_ prefix story for
        # criticality.
        criticality = _prop_value(sym, "MCP_Criticality")
        # Explicit decoupling target (documentation + orientation hint).
        decouples = _prop_value(sym, "MCP_Decouples")
        record = {
            "ref": ref,
            "value": value,
            "footprint": footprint,
            "lib_id": lib_id,
            "at_mm": (x, y),
            "rotation_deg": rot,
        }
        mirror = _instance_mirror(sym)
        if mirror:
            record["mirror"] = mirror
        if purpose:
            record["purpose"] = purpose
        if role:
            record["role"] = role
        if subsystem:
            record["subsystem"] = subsystem
        if placement_hint:
            record["placement_hint"] = placement_hint
        if criticality:
            record["criticality"] = criticality
        if decouples:
            record["decouples"] = decouples
        out.append(record)
    return out


def extract_net_intent_properties(sch_tree: list) -> dict[str, dict[str, str]]:
    """``{net_name: {"driver": …, "consumers": …, "purpose": …}}`` read from the
    hidden ``MCP_NetDriver:<net>`` / ``MCP_NetConsumers:<net>`` /
    ``MCP_NetPurpose:<net>`` properties on symbol instances (SR-1102/SR-1411 —
    see ``sch.emit.net_intent_properties`` for the carrier rule).

    Every instance symbol is scanned, power symbols included, so the reader
    does not depend on WHICH symbol the writer chose as carrier. A net named
    on two symbols merges first-wins for driver/purpose and by UNION for
    consumers (the SR-1307 stance, applied within one sheet).
    """
    out: dict[str, dict[str, str]] = {}
    for sym in sch_tree[1:]:
        if not isinstance(sym, list) or sexpr.tag_of(sym) != "symbol":
            continue
        if sexpr.first(sym, "instances") is None:
            continue
        for child in sym:
            if not isinstance(child, list) or sexpr.tag_of(child) != "property":
                continue
            literals = [c for c in child[1:] if not isinstance(c, list)]
            if len(literals) < 2:
                continue
            parsed = _parse_net_intent_property_name(str(literals[0]))
            if parsed is None:
                continue
            kind, net_name = parsed
            value = str(literals[1])
            slot = out.setdefault(net_name, {})
            if kind == "consumers":
                have = [c for c in slot.get("consumers", "").split(",") if c]
                for raw in value.split(","):
                    ref = raw.strip()
                    if ref and ref not in have:
                        have.append(ref)
                slot["consumers"] = ",".join(have)
            elif kind not in slot:
                slot[kind] = value
    return out


# --- nets ---


def _union_find() -> tuple:
    """Tiny UF over hashable keys. Returns (find, union, all_roots)."""
    parent: dict = {}

    def find(k):
        parent.setdefault(k, k)
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    def all_roots():
        return {find(k) for k in parent}

    return find, union, all_roots


_SHAPE_TO_DIRECTION = {
    "input": "in", "output": "out",
    "bidirectional": "bidir", "tri_state": "tri",
    "passive": "bidir",  # passive is a valid hier_label shape, but it has no
                          # direction info — bias toward bidir for safety.
}


def _shape_to_direction(shape: str) -> str:
    return _SHAPE_TO_DIRECTION.get(shape, "bidir")


def _join_wires_under(xy: tuple[float, float], segments, union) -> None:
    """Union the point ``xy`` with every wire it lies on, ends included."""
    x, y = xy
    for a, b in segments:
        if (min(a[0], b[0]) - _QUANT <= x <= max(a[0], b[0]) + _QUANT
                and min(a[1], b[1]) - _QUANT <= y <= max(a[1], b[1]) + _QUANT
                and abs((b[0] - a[0]) * (y - a[1]) - (b[1] - a[1]) * (x - a[0]))
                <= _QUANT * max(abs(b[0] - a[0]), abs(b[1] - a[1]), _QUANT)):
            union(_q(xy), _q(a))


def _netclass_flags(sch_tree: list, segments, union) -> list[tuple[tuple[int, int], str]]:
    """``[(quantized position, class)]`` for every ``(netclass_flag …)`` (SR-1799).

    KiCad reads the class from the flag's ``Netclass`` field; the pre-SR-1799
    legacy writer put it in the label text instead (KiCad ignores that), so the
    text is the fallback. A flag dropped mid-wire (KiCad connects a label
    anywhere along a wire) is unioned onto that wire."""
    out: list[tuple[tuple[int, int], str]] = []
    for flag in sexpr.find_all(sch_tree, "netclass_flag"):
        cls = _prop_value(flag, "Netclass")
        if not cls:
            literals = [v for v in flag[1:] if not isinstance(v, list)]
            cls = str(literals[0]) if literals else ""
        if not cls:
            continue
        x, y, _r = _at_coords(flag)
        pos = _q((x, y))
        union(pos, pos)
        _join_wires_under((x, y), segments, union)
        out.append((pos, cls))
    return out


def _prune_lone_nc_type_pins(comp_pins: dict, comp_labels: dict, parts: list[dict],
                             lib_pins: dict[str, list[dict]]) -> None:
    """SR-2621 — drop, in place, a pin whose electrical type is ``no_connect`` and that
    sits alone and unlabelled in its component: an unused NC pin, with or without a
    marker. KiCad names it ``unconnected-(U6-NC-Pad3)`` and will not join it to a
    label (measured: a label on it is ``label_dangling`` and the netlist still says
    ``unconnected-…``), so the ``Net-(U6-Pad3)`` this used to invent was a name no
    schematic can give that pin. Dropped, it is the un-netted pad the writer draws a
    ``(no_connect)`` on — exactly as an NC marker is treated above."""
    etype = {(p["ref"], pin["number"]): pin.get("etype", "")
             for p in parts for pin in lib_pins.get(p["lib_id"], [])}
    for root, pins in comp_pins.items():
        if len(pins) == 1 and not comp_labels.get(root) and etype.get(pins[0]) == "no_connect":
            comp_pins[root] = []


def extract_nets(
    sch_tree: list,
    parts: list[dict],
    lib_pins: dict[str, list[dict]],
    *,
    graph_out: dict | None = None,
) -> list[dict]:
    """Build ``[{name, nodes: [(ref, pad)]}]`` from wires + labels + power symbols.

    ``graph_out`` (SR-1799), when given, is filled with the connectivity this
    builds — ``find`` (quantized point or ``(ref, pad)`` -> component root),
    ``segments``, ``pin_world``, ``label_at``, ``nc_positions`` and
    ``root_of`` (net name -> root) — for a caller that has to place something
    ON a net (``sch.netclass_flags``).

    Nodes of the connectivity graph are quantized (x, y) coords. Edges come
    from three sources:
    1. ``(wire (pts (xy ...) (xy ...)))`` segments merge the two endpoints.
    2. Part pins at position P join that pin's ``(ref, pad)`` to position P.
    3. Labels at position P join any wire passing through P and tag the
       component of P with their text. A pin does NOT join a wire it merely
       touches between the ends, a power symbol's included: that is KiCad's
       rule (#571, measured on kicad-cli 10).

    After union-find, each connected component maps to a net. Name priority:
    power-symbol value > regular label > hierarchical label > auto-generated
    ``Net-(ref-pad)`` from the first pin in the component.
    """
    find, union, _ = _union_find()
    segments: list[tuple[tuple[float, float], tuple[float, float]]] = []

    # --- wires ---
    for wire in sch_tree:
        if not isinstance(wire, list) or sexpr.tag_of(wire) != "wire":
            continue
        pts = sexpr.first(wire, "pts")
        if pts is None:
            continue
        xys: list[tuple[float, float]] = []
        for xy in pts:
            if isinstance(xy, list) and sexpr.tag_of(xy) == "xy":
                vals = [v for v in xy[1:] if not isinstance(v, list)]
                if len(vals) >= 2:
                    xys.append((float(vals[0]), float(vals[1])))
        for a, b in zip(xys[:-1], xys[1:]):
            union(_q(a), _q(b))
            segments.append((a, b))

    # --- part pins: compute world coords per pin ---
    # Mapping: (ref, pad) → world (x, y). Used when we need to name unnamed nets.
    pin_world: dict[tuple[str, str], tuple[float, float]] = {}
    for p in parts:
        lib_id = p["lib_id"]
        pins = lib_pins.get(lib_id, [])
        px, py = p["at_mm"]
        rot = p["rotation_deg"]
        for pin in pins:
            rx, ry = _pin_offset(pin, rot, p.get("mirror"))
            wx, wy = px + rx, py + ry
            pin_world[(p["ref"], pin["number"])] = (wx, wy)
            union((p["ref"], pin["number"]), _q((wx, wy)))

    # --- labels & hierarchical labels: tag the component at that position ---
    label_at: dict[tuple[int, int], str] = {}
    # Phase 4c-3b K16: round-trip the source primitive into a per-net
    # ``net_style`` and ``direction`` tag. Priority when one net has
    # multiple primitives: hierarchical > global > local (the more
    # constrained primitive wins, since it's also the more author-intentional
    # choice). Direction comes from the (shape …) sub-list on the
    # hierarchical/global label.
    label_style: dict[str, str] = {}      # net_name → "hierarchical" | "global" | "local"
    label_direction: dict[str, str] = {}  # net_name → "in" | "out" | "bidir" | "tri"
    _STYLE_RANK = {"hierarchical": 3, "global": 2, "local": 1}
    _TAG_TO_STYLE = {
        "label": "local",
        "hierarchical_label": "hierarchical",
        "global_label": "global",
    }
    for tag in ("label", "hierarchical_label", "global_label"):
        for lbl in sexpr.find_all(sch_tree, tag):
            literals = [v for v in lbl[1:] if not isinstance(v, list)]
            if not literals:
                continue
            name = str(literals[0])
            x, y, _r = _at_coords(lbl)
            label_at[_q((x, y))] = name
            _join_wires_under((x, y), segments, union)
            style = _TAG_TO_STYLE[tag]
            existing = label_style.get(name)
            if existing is None or _STYLE_RANK[style] > _STYLE_RANK[existing]:
                label_style[name] = style
                if tag in ("hierarchical_label", "global_label"):
                    shape_node = sexpr.first(lbl, "shape")
                    if shape_node is not None:
                        shape_lits = [v for v in shape_node[1:]
                                      if not isinstance(v, list)]
                        if shape_lits:
                            shape_str = str(shape_lits[0])
                            label_direction[name] = (
                                _shape_to_direction(shape_str)
                            )

    # --- power symbols: the Value property is the power net name, and the
    # symbol's (at x y) is the pin-1 location. Same treatment as labels.
    for sym in sch_tree[1:]:
        if not isinstance(sym, list) or sexpr.tag_of(sym) != "symbol":
            continue
        if sexpr.first(sym, "instances") is None:
            continue  # lib def
        ref = _prop_value(sym, "Reference")
        if ref is None or not _is_power_ref(ref):
            continue
        if ref.startswith("#FLG"):
            continue  # PWR_FLAG is driver plumbing, not a real net
        net_name = _prop_value(sym, "Value")
        if not net_name:
            continue
        x, y, _rot = _at_coords(sym)
        label_at[_q((x, y))] = net_name
        # Also ensure the power-symbol position is a node in the graph, so it
        # gets merged with whatever pin/wire meets it.
        union(_q((x, y)), _q((x, y)))

    # --- merge components that share a label name ---
    # In KiCad, two pieces of wire carrying labels with the same text are the
    # same electrical net even if they never geometrically touch — same with
    # power symbols, hierarchical labels, and global labels. Union every
    # position that carries the same name before we materialize components.
    by_name: dict[str, list[tuple[int, int]]] = {}
    for pos, name in label_at.items():
        by_name.setdefault(name, []).append(pos)
    for name, positions in by_name.items():
        base = positions[0]
        for p in positions[1:]:
            union(base, p)

    # --- netclass flags (SR-1799) — ``length_class`` rides on the net they sit on ---
    flag_classes = _netclass_flags(sch_tree, segments, union)

    # --- gather components ---
    # Collect every pin that should appear in a net (i.e. pins whose positions
    # are in the graph). Then group by connected component.
    comp_pins: dict = {}  # root → [(ref, pad), …]
    comp_labels: dict = {}  # root → set[str]
    for (ref, pad), (wx, wy) in pin_world.items():
        root = find(_q((wx, wy)))
        comp_pins.setdefault(root, []).append((ref, pad))
    for (pos, name) in label_at.items():
        root = find(pos)
        comp_labels.setdefault(root, set()).add(name)

    # --- no_connect markers prune pins from their net ---
    nc_positions: set[tuple[int, int]] = set()
    for nc in sexpr.find_all(sch_tree, "no_connect"):
        x, y, _r = _at_coords(nc)
        nc_positions.add(_q((x, y)))
    for root in list(comp_pins.keys()):
        comp_pins[root] = [
            (r, p) for (r, p) in comp_pins[root]
            if _q(pin_world[(r, p)]) not in nc_positions
        ]
    _prune_lone_nc_type_pins(comp_pins, comp_labels, parts, lib_pins)

    # --- assemble named nets ---
    nets: list[dict] = []
    root_of: dict[str, object] = {}
    for root, pin_list in comp_pins.items():
        if not pin_list:
            continue
        names = comp_labels.get(root, set())
        if names:
            # Prefer the shortest name (labels beat hierarchical-label suffixes in
            # real designs when multiple match; shortest-first is a stable tiebreak).
            name = sorted(names, key=lambda s: (len(s), s))[0]
        else:
            ref, pad = sorted(pin_list)[0]
            name = f"Net-({ref}-Pad{pad})"
        # Dedup nodes in case the same (ref, pad) appears twice in the graph.
        nodes = sorted(set(pin_list))
        net_dict: dict = {"name": name, "nodes": [list(n) for n in nodes]}
        root_of[name] = root
        # Phase 4c-3b K16: surface source-primitive metadata.
        style = label_style.get(name)
        if style and style != "local":
            net_dict["net_style"] = style
        direction = label_direction.get(name)
        if direction:
            net_dict["direction"] = direction
        classes = sorted({c for pos, c in flag_classes if find(pos) == root})
        if classes:
            net_dict["length_class"] = classes[0]
        nets.append(net_dict)
    # Sort nets for deterministic output: power/ground first, then by name.
    nets.sort(key=lambda n: (0 if n["name"].upper() in ("GND", "VCC", "VDD")
                             or n["name"].startswith("+") else 1, n["name"]))
    if graph_out is not None:
        graph_out.update(find=find, segments=segments, pin_world=pin_world,
                         label_at=label_at, nc_positions=nc_positions, root_of=root_of)
    return nets


# --- top-level ---


def _extract_lib_symbol_blocks(sch_text: str) -> dict[str, str]:
    """Extract the inlined ``(symbol "Lib:Name" …)`` blocks from ``(lib_symbols …)``.

    Needed because solar_charger parts reference project-local libraries
    (``TPS25810RVCR``, ``BQ25622RYKR:BQ25622RYKR``, custom UL/SnapEDA libs)
    that aren't in the stock KiCad install. The round-trip grabs those
    inlined library blocks and feeds them back to ``build_sch`` via
    ``extra_lib_symbols`` so the emitter doesn't have to re-find them on
    disk.

    Implemented as a text scan (not sexpdata) so we preserve the original
    formatting byte-for-byte, which is what ``_SymbolCatalog.ensure`` consumes.
    """
    import re
    # Find start of lib_symbols block.
    start_m = re.search(r'^\t\(lib_symbols\b', sch_text, re.MULTILINE)
    if start_m is None:
        return {}
    # Find matching close paren.
    i = start_m.start()
    depth = 0
    in_string = False
    escape = False
    while i < len(sch_text):
        ch = sch_text[i]
        if escape:
            escape = False
        elif ch == "\\" and in_string:
            escape = True
        elif ch == '"':
            in_string = not in_string
        elif not in_string:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    break
        i += 1
    lib_block = sch_text[start_m.start():i + 1]

    # Parse each `\t\t(symbol "Lib:Name" ...)` block inside lib_symbols.
    out: dict[str, str] = {}
    for m in re.finditer(r'^\t\t\(symbol\s+"([^"]+)"', lib_block, re.MULTILINE):
        lib_id = m.group(1)
        block_start = m.start()
        # Walk to matching close.
        j = block_start
        d = 0
        in_str = False
        esc = False
        end = None
        while j < len(lib_block):
            ch = lib_block[j]
            if esc:
                esc = False
            elif ch == "\\" and in_str:
                esc = True
            elif ch == '"':
                in_str = not in_str
            elif not in_str:
                if ch == "(":
                    d += 1
                elif ch == ")":
                    d -= 1
                    if d == 0:
                        end = j + 1
                        break
            j += 1
        if end is None:
            continue
        # Shift indent from `\t\t…` (nested in lib_symbols) to `\t…` (standalone,
        # which is what _SymbolCatalog.ensure expects from extract_symbol_block).
        block = lib_block[block_start:end]
        dedented = "\n".join(
            line[1:] if line.startswith("\t") else line
            for line in block.splitlines()
        )
        out[lib_id] = dedented
    return out


def _extract_rectangles(tree: list) -> list[dict]:
    """Walk top-level ``(rectangle …)`` blocks; return their bbox + uuid.

    Each entry: ``{"bbox": (x0, y0, x1, y1), "uuid": str}``. Rectangles
    inside ``(symbol …)`` blocks are skipped (those are part of the
    symbol body, not document-layer).
    """
    out: list[dict] = []
    for node in tree[1:]:
        if not isinstance(node, list) or sexpr.tag_of(node) != "rectangle":
            continue
        start = sexpr.first(node, "start")
        end = sexpr.first(node, "end")
        if start is None or end is None:
            continue
        try:
            x0, y0 = float(start[1]), float(start[2])
            x1, y1 = float(end[1]), float(end[2])
        except (IndexError, TypeError, ValueError):
            continue
        uuid_node = sexpr.first(node, "uuid")
        uuid_str = str(uuid_node[1]) if uuid_node is not None and len(uuid_node) > 1 else ""
        out.append({
            "bbox": (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)),
            "uuid": uuid_str,
        })
    return out


def _extract_junctions(tree: list) -> list[dict]:
    """Walk top-level ``(junction (at x y) …)`` blocks; return positions.

    Each entry: ``{"at": (x, y)}``. Used to round-trip explicit junction
    dots from the source. The full R5 (compute junctions from wire
    endpoints during fresh emit) is deferred — round-trip preserves
    author intent and that's enough for current MLX90640 work.
    """
    out: list[dict] = []
    for node in tree[1:]:
        if not isinstance(node, list) or sexpr.tag_of(node) != "junction":
            continue
        at = sexpr.first(node, "at")
        if at is None:
            continue
        try:
            x, y = float(at[1]), float(at[2])
        except (IndexError, TypeError, ValueError):
            continue
        out.append({"at": (x, y)})
    return out


def _extract_top_level_texts(tree: list) -> list[dict]:
    """Walk top-level ``(text "..." …)`` and ``(text_box "..." …)`` blocks.

    Returns ``[{"text": str, "at": (x, y), "kind": "text"|"text_box",
    "hide": bool}]``. ``hide`` reflects ``(hide yes)`` inside
    ``(effects …)`` — used by the net-purpose round-trip (Phase 4c-text-1
    Decision #4) to distinguish hidden agent-only prose from the rare
    ``show_purpose=True`` legend case.
    """
    out: list[dict] = []
    for node in tree[1:]:
        if not isinstance(node, list):
            continue
        tag = sexpr.tag_of(node)
        if tag not in ("text", "text_box"):
            continue
        # First literal child after the tag is the text string.
        literals = [c for c in node[1:] if not isinstance(c, list)]
        text_str = str(literals[0]) if literals else ""
        try:
            x, y, _rot = _at_coords(node)
        except (ValueError, IndexError):
            continue
        # Detect (hide yes) inside (effects …). KiCad accepts both
        # ``(hide yes)`` and the legacy bare ``hide`` token; we only
        # emit the keyword form, but tolerate either on the read path.
        hide = False
        effects = sexpr.first(node, "effects")
        if effects is not None:
            for child in effects[1:]:
                if isinstance(child, list) and sexpr.tag_of(child) == "hide":
                    vals = [c for c in child[1:] if not isinstance(c, list)]
                    hide = (not vals) or (str(vals[0]).lower() == "yes")
                    break
                if not isinstance(child, list) and str(child).lower() == "hide":
                    hide = True
                    break
        out.append({"text": text_str, "at": (x, y), "kind": tag, "hide": hide})
    return out


def _label_for_rectangle(
    rect: dict, texts: list[dict],
) -> tuple[Optional[str], int]:
    """Find the text/text_box best matching a subsystem rectangle.

    Heuristic: KiCad authors place subsystem titles in two common styles:
      1. Just *above* the rectangle (header floats outside the top edge).
      2. Just *inside* the top of the rectangle (header lives inside).
    Both are accepted; we look for any text/text_box whose anchor sits
    within ~10 mm of the rectangle's top edge AND whose x falls within
    the rectangle's horizontal span. Score by distance from top-left.

    text_box and text are weighted equally now — MLX90640 uses plain
    text for headers, complex_hierarchy uses text_box; either signals
    a chapter header.

    Multi-line text (``"USB - UART\\nProgramming"``) keeps its newlines
    in the returned label; the emitter normalizes for display.

    Returns ``(label, source_text_index)`` so the caller can exclude
    title texts from the free-annotation pool. ``index = -1`` when no
    match was found.
    """
    x0, y0, x1, y1 = rect["bbox"]
    candidates: list[tuple[float, dict, int]] = []
    for idx, t in enumerate(texts):
        tx, ty = t["at"]
        # Vertical: title sits within 10 mm above OR within the top 12 mm of
        # the rectangle. Reject if below the top portion.
        if ty < y0 - 10.0 or ty > y0 + 12.0:
            continue
        if ty > y1:
            continue
        # Horizontal: text must sit within the rectangle's span (small slop).
        if tx < x0 - 2.0 or tx > x1 + 2.0:
            continue
        vertical_dist = abs(ty - y0)
        horizontal_dist = max(0.0, tx - x0)
        score = vertical_dist + horizontal_dist
        candidates.append((score, t, idx))
    if not candidates:
        return None, -1
    candidates.sort(key=lambda c: c[0])
    label = candidates[0][1]["text"].split("\n")[0].strip()
    return (label or None, candidates[0][2])


def _infer_part_subsystems(
    parts: list[dict], rectangles: list[dict], texts: list[dict],
) -> tuple[dict[str, str], set[int]]:
    """Map each part ref to the subsystem name of the smallest containing rect.

    Smaller rect wins when nested (a sub-block box inside a subsystem box
    should claim the parts it contains; the outer box only claims parts
    NOT inside any inner box). Unmatched parts get no subsystem.

    Returns ``(part_ref -> subsystem, set_of_text_indices_used_as_titles)``
    so callers can exclude title texts from the annotations pool — without
    this, every chapter header would also become a duplicate annotation
    (K3 in the 4c known-issues table).
    """
    rect_labels: list[tuple[dict, str, int]] = []  # (rect, label, text_idx)
    used_text_ids: set[int] = set()
    for rect in rectangles:
        label, text_idx = _label_for_rectangle(rect, texts)
        if not label:
            continue
        rect_labels.append((rect, label, text_idx))
        if text_idx >= 0:
            used_text_ids.add(text_idx)

    out: dict[str, str] = {}
    for part in parts:
        px, py = part["at_mm"]
        # Pick smallest containing rectangle by area.
        containing: list[tuple[float, str]] = []
        for rect, label, _idx in rect_labels:
            x0, y0, x1, y1 = rect["bbox"]
            if x0 <= px <= x1 and y0 <= py <= y1:
                area = (x1 - x0) * (y1 - y0)
                containing.append((area, label))
        if containing:
            containing.sort(key=lambda c: c[0])
            out[part["ref"]] = containing[0][1]
    return out, used_text_ids


def _extract_title_block(tree: list) -> Optional[dict]:
    """Extract ``(title_block …)`` fields. Returns None if absent or empty."""
    tb = sexpr.first(tree, "title_block")
    if tb is None:
        return None
    out: dict[str, object] = {}
    for child in tb[1:]:
        if not isinstance(child, list):
            continue
        tag = sexpr.tag_of(child)
        literals = [c for c in child[1:] if not isinstance(c, list)]
        if not literals:
            continue
        if tag in ("title", "date", "rev", "company"):
            out[tag] = str(literals[0])
        elif tag == "comment" and len(literals) >= 2:
            # (comment N "text") — slot index then text.
            try:
                idx = int(literals[0])
            except (TypeError, ValueError):
                continue
            out.setdefault("comments", {})[idx] = str(literals[1])
    if not out:
        return None
    if "comments" in out:
        # Convert sparse {idx: text} dict to dense [c1, c2, c3, c4] list.
        c_dict = out["comments"]
        max_slot = max(c_dict)
        out["comments"] = [c_dict.get(i, "") for i in range(1, max_slot + 1)]
    return out


def extract_spec(sch_path: Path | str) -> dict:
    """Extract a ``{parts, nets, _lib_symbols, metadata}`` spec from an existing ``.kicad_sch``.

    Returns a dict shaped like the JSON ``build_project`` consumes, plus:
    - ``"_meta"``: extractor diagnostics.
    - ``"_lib_symbols"``: ``{lib_id: block_text}`` from the source sheet's
      inlined ``(lib_symbols …)``, for passing to ``build_sch`` as
      ``extra_lib_symbols``. Project-local UL/SnapEDA parts resolve without
      needing a disk-backed library path.
    - ``"metadata"`` (R10): the source's ``(title_block …)`` fields if present.
    - Each part may carry ``"subsystem"`` if its position falls inside a
      labeled ``(rectangle …)`` block on the source (R1/R2 round-trip).
    """
    sch_path = Path(sch_path)
    tree = sexpr.load(sch_path)
    lib_block = sexpr.first(tree, "lib_symbols")
    # SR-1785: pins of the body style the instances draw, not every style's.
    lib_pins = (_parse_lib_symbol_pins(lib_symbols_body_style(lib_block))
                if lib_block is not None else {})
    parts = extract_parts(tree)
    nets = extract_nets(tree, parts, lib_pins)
    spec_net_names.restore(nets, sch_path, tree, parts)

    # 4c-1a + 4c-1b: round-trip document-layer primitives.
    rectangles = _extract_rectangles(tree)
    texts = _extract_top_level_texts(tree)
    notes = marked_texts(t["text"] for t in texts)      # #743: the build writes them anew
    texts = [t for t in texts if t["text"] not in notes]
    junctions = _extract_junctions(tree)
    part_subsys, title_text_indices = _infer_part_subsystems(parts, rectangles, texts)
    metadata = _extract_title_block(tree)

    # SR-1102/SR-1411: R25 net intent — ``driver`` / ``consumers`` / ``purpose`` —
    # rides as HIDDEN symbol-instance properties (``MCP_NetDriver:<net>`` …),
    # the one carrier KiCad genuinely does not draw. Read those FIRST; the
    # prefixed free-text forms below are accepted as a FALLBACK for one
    # release so the legacy-emitted references already checked in
    # (``tests/datasets/hand_authored_references/*/{initial,hand_wired}``)
    # keep round-tripping. A property wins over a text for the same net.
    net_names = {n["name"] for n in nets}
    intent_props = extract_net_intent_properties(tree)
    net_purposes: dict[str, str] = {}
    net_drivers: dict[str, str] = {}
    net_consumers: dict[str, list[str]] = {}
    for name, slot in intent_props.items():
        if name not in net_names:
            continue
        if slot.get("purpose"):
            net_purposes[name] = slot["purpose"]
        if slot.get("driver"):
            net_drivers[name] = slot["driver"]
        if slot.get("consumers"):
            net_consumers[name] = [c for c in slot["consumers"].split(",") if c]

    # R21 (Phase 4c-annotate): texts that start with ``"Purpose: <name>: "``
    # are net-purpose annotations. Strip them out of the regular annotation
    # pool and bind their bodies onto the matching NetSpec. A VISIBLE one is
    # the ``show_purpose=True`` legend (still emitted by design); a hidden
    # one is the pre-SR-1411 legacy carrier (fallback read).
    purpose_text_indices: set[int] = set()
    # Round-trip ``show_purpose=True`` only when a visible Purpose text is
    # present for the net (the property carrier is hidden by construction).
    net_show_purposes: dict[str, bool] = {}
    # Phase 4c-text-2 R24 / SR-1799: ``length_class`` is read off the net's
    # ``(netclass_flag …)`` by ``extract_nets``; the visible ``LengthClass:``
    # legend the legacy writer drew is the fallback read for older files.
    # Driver / Consumers text below is the legacy fallback read.
    net_length_classes: dict[str, str] = {}

    def _split_tagged(body: str, tag: str) -> Optional[tuple[str, str]]:
        """Match ``"<tag>: <net_name>: <value>"``; return (name, value)
        or None. Net-name resolution scans known names longest-first
        because net names can contain colons (rare)."""
        prefix = f"{tag}: "
        if not body.startswith(prefix):
            return None
        rest = body[len(prefix):]
        for cand in sorted(net_names, key=len, reverse=True):
            if rest.startswith(cand + ": "):
                return cand, rest[len(cand) + 2:]
        return None

    for idx, t in enumerate(texts):
        body = t["text"]

        purpose_match = _split_tagged(body, "Purpose")
        if purpose_match is not None:
            name, value = purpose_match
            net_purposes.setdefault(name, value)
            if not bool(t.get("hide", False)):
                net_show_purposes[name] = True
            purpose_text_indices.add(idx)
            continue

        driver_match = _split_tagged(body, "Driver")
        if driver_match is not None:
            name, value = driver_match
            net_drivers.setdefault(name, value)
            purpose_text_indices.add(idx)
            continue

        consumers_match = _split_tagged(body, "Consumers")
        if consumers_match is not None:
            name, value = consumers_match
            net_consumers.setdefault(
                name, [c.strip() for c in value.split(",") if c.strip()])
            purpose_text_indices.add(idx)
            continue

        length_class_match = _split_tagged(body, "LengthClass")
        if length_class_match is not None:
            name, value = length_class_match
            net_length_classes[name] = value
            purpose_text_indices.add(idx)
            continue

    # Attach round-tripped purposes / driver / consumers / length_class
    # onto their nets.
    for net in nets:
        name = net["name"]
        if name in net_purposes:
            net["purpose"] = net_purposes[name]
            # Only emit show_purpose when True — keep the default-False
            # case implicit so existing extracted specs stay clean.
            if net_show_purposes.get(name, False):
                net["show_purpose"] = True
        if name in net_drivers:
            net["driver"] = net_drivers[name]
        if name in net_consumers:
            net["consumers"] = net_consumers[name]
        if name in net_length_classes and "length_class" not in net:
            net["length_class"] = net_length_classes[name]

    # R3: every text/text_box NOT used as a subsystem title or net-purpose
    # binding becomes an annotation. Excluding titles avoids duplicate
    # emission (the title would re-appear via R1/R2 + a redundant text in
    # R3); excluding purpose texts avoids re-emitting them as both a
    # NetSpec.purpose and a free-floating text.
    annotations: list[dict] = []
    for idx, t in enumerate(texts):
        if idx in title_text_indices or idx in purpose_text_indices:
            continue
        annotations.append({
            "text": t["text"],
            "at_mm": [t["at"][0], t["at"][1]],
            "style": "callout" if t["kind"] == "text_box" else "note",
        })

    spec: dict = {
        "_meta": {
            "source": str(sch_path),
            "part_count": len(parts),
            "net_count": len(nets),
            "rectangle_count": len(rectangles),
            "subsystem_count": len(set(part_subsys.values())),
            "annotation_count": len(annotations),
            "junction_count": len(junctions),
            "net_purpose_count": len(net_purposes),
        },
        "_lib_symbols": _extract_lib_symbol_blocks(current_format_text(sch_path)),
        "parts": [
            {
                "ref": p["ref"],
                "value": p["value"],
                "footprint": p["footprint"],
                "symbol": p["lib_id"],
                "at_mm": list(p["at_mm"]),
                "rotation_deg": p["rotation_deg"],
                # R21: surface agent-readable fields when present.
                **({"subsystem": p["subsystem"]} if p.get("subsystem")
                   else ({"subsystem": part_subsys[p["ref"]]}
                         if p["ref"] in part_subsys else {})),
                **({"role": p["role"]} if p.get("role") else {}),
                **({"purpose": p["purpose"]} if p.get("purpose") else {}),
                # R22 (Phase 4c-text-1): MCP_PlacementHint round-trip.
                **({"placement_hint": p["placement_hint"]}
                   if p.get("placement_hint") else {}),
                # R23 (Phase 4c-text-2): MCP_Criticality round-trip.
                **({"criticality": p["criticality"]}
                   if p.get("criticality") else {}),
                # MCP_Decouples round-trip (explicit decoupling target).
                **({"decouples": p["decouples"]}
                   if p.get("decouples") else {}),
            }
            for p in parts
        ],
        "nets": nets,
    }
    if metadata is not None:
        spec["metadata"] = metadata
    if annotations:
        spec["annotations"] = annotations
    if junctions:
        spec["junctions"] = [[j["at"][0], j["at"][1]] for j in junctions]
    return spec


# --- Phase 4b-8: multi-sheet extract -----------------------------------------


def _discover_sub_sheets(sch_tree: list) -> list[dict]:
    """Return ``[{name, filename}]`` for each ``(sheet …)`` block on the root.

    Reads the ``Sheetname`` / ``Sheetfile`` properties inside each block;
    KiCad keys the sheet-to-file binding off ``Sheetfile``, so that's what
    we recurse on. Sheets without either property are skipped with no error.
    """
    out: list[dict] = []
    for node in sch_tree[1:]:
        if not isinstance(node, list) or sexpr.tag_of(node) != "sheet":
            continue
        name = _prop_value(node, "Sheetname")
        filename = _prop_value(node, "Sheetfile")
        if name is None or filename is None:
            continue
        out.append({"name": name, "filename": filename})
    return out


def _buckets_to_nets(unified: dict) -> list[dict]:
    """Turn the cross-sheet merge buckets into spec net dicts.

    Optional keys are emitted only when set, so a net that declares nothing
    extra stays a bare ``{name, nodes}`` — a spec round-trip must not sprout
    empty ``driver`` / ``consumers`` / ``purpose`` keys that were never
    declared (SR-1102).
    """
    out: list[dict] = []
    for (_sheet, name), bucket in unified.items():
        net_dict: dict = {
            "name": name,
            "nodes": sorted([list(n) for n in bucket["nodes"]]),
        }
        for key, spec_key in (("style", "net_style"), ("direction", "direction"),
                              ("purpose", "purpose"), ("driver", "driver"),
                              ("length_class", "length_class")):
            if bucket.get(key):
                net_dict[spec_key] = bucket[key]
        if bucket.get("consumers"):
            net_dict["consumers"] = sorted(bucket["consumers"])
        out.append(net_dict)
    return out


def _merge_r25_endpoints(bucket: dict, driver, consumers) -> None:
    """Fold one sheet's R25 endpoint declarations into a cross-sheet bucket.

    ``consumers`` UNION, not last-writer-wins (SR-1102). A net whose consumers are
    split across two fragments used to keep only the last fragment's, silently
    deleting real declared intent — and
    :func:`~.sch.hierarchy._narrow_net_endpoints` partitions consumers per sheet
    precisely so they can be re-unioned here.

    ``driver`` is first-wins: R25 allows exactly one, and narrowing keeps it on
    the single fragment owning the driving pin, so a second one is a conflict
    this extractor does not try to reconcile — the same stance it already takes
    for ``purpose``.
    """
    if consumers:
        bucket["consumers"].update(str(c) for c in consumers)
    if driver and bucket["driver"] is None:
        bucket["driver"] = str(driver)


def extract_multi_sheet_spec(root_sch_path: Path | str) -> dict:
    """Extract a full multi-sheet project as a single spec dict.

    Walks ``(sheet …)`` blocks on the root, recursively extracts each
    sub-sheet's parts + nets, and unifies cross-sheet connectivity:

    * Parts from each sub-sheet get ``sheet=<sheet_name>`` tagged on.
    * Nets carrying the same hierarchical-label / global-label name across
      multiple sub-sheets merge into one net with the union of their nodes.
    * Power nets (``GND`` / ``+3V0`` / ``+5V`` / …) merge the same way —
      KiCad treats ``power:*`` symbols as global, so a pin on ``GND`` in
      stage_a is on the same net as a pin on ``GND`` in stage_b.
    * Unnamed auto-generated nets (``Net-(R1-Pad2)``) stay per-sheet; they
      can't safely be cross-sheet by definition.

    If the target file has no ``(sheet …)`` blocks (i.e. it's a flat
    single-sheet project), falls through to :func:`extract_spec` so callers
    can use this function unconditionally.

    Returns the same shape as ``extract_spec`` but with ``parts`` carrying
    the ``sheet`` field and nets merged across sub-sheets.
    """
    root_sch_path = Path(root_sch_path)
    root_tree = sexpr.load(root_sch_path)
    sub_sheets = _discover_sub_sheets(root_tree)
    if not sub_sheets:
        # Flat project — delegate to the single-sheet extractor.
        return extract_spec(root_sch_path)

    root_dir = root_sch_path.parent

    # Collect per-sheet extractions. If the root itself has parts (unusual
    # for hierarchical projects but legal), tag them with ``sheet=None`` so
    # the orchestrator treats them as root-level.
    all_parts: list[dict] = []
    all_lib_symbols: dict[str, str] = {}
    # Each net appears as (sheet_name_or_None, name, [(ref, pad)],
    # net_style or None, direction or None, purpose or None, driver or None,
    # consumers or None). Keeps the source-primitive metadata visible per-sheet
    # so the merge step can pick the most constrained variant (Phase 4c-3b K16).
    #
    # SR-1102: driver/consumers used to stop at the single-sheet `extract_spec`
    # and were never carried here, so a multi-sheet round-trip lost the R25
    # endpoint intent entirely — and `_narrow_net_endpoints` (hierarchy.py)
    # justified its design by asserting a union merge that did not exist.
    per_sheet_nets: list[
        tuple[str | None, str, list[tuple[str, str]],
              str | None, str | None, str | None,
              str | None, list[str] | None, str | None]
    ] = []  # (sheet, name, nodes, style, direction, purpose, driver, consumers,
    #          length_class — SR-1799)

    root_extract = extract_spec(root_sch_path)
    for part in root_extract["parts"]:
        part_copy = dict(part)
        part_copy["sheet"] = None
        all_parts.append(part_copy)
    for net in root_extract["nets"]:
        per_sheet_nets.append((None, net["name"],
                               [tuple(n) for n in net["nodes"]],
                               net.get("net_style"), net.get("direction"),
                               net.get("purpose"), net.get("driver"),
                               net.get("consumers"), net.get("length_class")))
    all_lib_symbols.update(root_extract.get("_lib_symbols", {}))

    for sub in sub_sheets:
        sub_path = root_dir / sub["filename"]
        if not sub_path.is_file():
            continue
        sub_extract = extract_spec(sub_path)
        for part in sub_extract["parts"]:
            part_copy = dict(part)
            part_copy["sheet"] = sub["name"]
            all_parts.append(part_copy)
        for net in sub_extract["nets"]:
            per_sheet_nets.append((sub["name"], net["name"],
                                   [tuple(n) for n in net["nodes"]],
                                   net.get("net_style"), net.get("direction"),
                                   net.get("purpose"), net.get("driver"),
                                   net.get("consumers"), net.get("length_class")))
        all_lib_symbols.update(sub_extract.get("_lib_symbols", {}))

    # Unify nets by name across sheets. Rules:
    # * Auto-generated ``Net-(…)`` names stay per-sheet (same name on a
    #   different sheet is a coincidence, not the same electrical net).
    # * All other named nets merge across sheets — they're either explicit
    #   labels (promoted globally by power_sym or hier_label) or power
    #   rails that KiCad treats as global.
    def _is_auto_name(name: str) -> bool:
        return name.startswith("Net-(")

    unified: dict[tuple[Optional[str], str], dict] = {}
    _STYLE_RANK = {"hierarchical": 3, "global": 2, "local": 1, None: 0}
    for (sheet_name, net_name, nodes, style, direction, purpose,
         driver, consumers, length_class) in per_sheet_nets:
        if _is_auto_name(net_name):
            key = (sheet_name, net_name)
        else:
            # Global: drop the sheet from the key so same-name nets merge.
            key = (None, net_name)
        bucket = unified.setdefault(key, {"nodes": set(),
                                           "style": None, "direction": None,
                                           "purpose": None, "driver": None,
                                           "consumers": set(),
                                           "length_class": None})
        bucket["nodes"].update(nodes)
        # Keep the strongest style and matching direction across sheets.
        if _STYLE_RANK[style] > _STYLE_RANK[bucket["style"]]:
            bucket["style"] = style
            bucket["direction"] = direction
        elif style == bucket["style"] and bucket["direction"] is None:
            bucket["direction"] = direction
        # First non-empty purpose wins. Cross-sheet purposes for the same
        # net should be identical by construction; if they aren't, the
        # extractor doesn't try to reconcile.
        if purpose and bucket["purpose"] is None:
            bucket["purpose"] = purpose
        _merge_r25_endpoints(bucket, driver, consumers)
        if length_class and bucket["length_class"] is None:
            bucket["length_class"] = length_class

    merged_nets: list[dict] = _buckets_to_nets(unified)
    # Sort for determinism: power/ground first, then by name.
    merged_nets.sort(key=lambda n: (
        0 if (n["name"].upper() in ("GND", "VCC", "VDD")
              or n["name"].startswith("+")) else 1,
        n["name"],
    ))

    return {
        "_meta": {
            "source": str(root_sch_path),
            "sheet_count": 1 + len(sub_sheets),
            "sub_sheets": [sub["name"] for sub in sub_sheets],
            "part_count": len(all_parts),
            "net_count": len(merged_nets),
        },
        "_lib_symbols": all_lib_symbols,
        "parts": all_parts,
        "nets": merged_nets,
    }

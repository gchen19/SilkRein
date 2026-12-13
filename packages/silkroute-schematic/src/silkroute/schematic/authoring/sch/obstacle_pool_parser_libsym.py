"""Library-symbol geometry read from ``lib_symbols``: the body bbox, per-unit geometry, the
rectangle / polyline / arc / circle walkers and the pins (with their hidden-name / hidden-number
flags).

Split out of :mod:`obstacle_pool_parser` (SR-1945); re-exported there.
"""
from __future__ import annotations

from typing import Optional

from silkroute.core.sexpr import tag_of

# ----------------------------------------------------------------
# Lib-symbol body geometry
# ----------------------------------------------------------------


def _lib_symbol_body_bbox_local(
    lib_block: Optional[list],
) -> dict[str, tuple[float, float, float, float]]:
    """Return ``{lib_id: (x0, y0, x1, y1)}`` body bbox in lib-local
    coords for every symbol declared in the ``(lib_symbols)`` block.

    Walks each ``(symbol "Device:R" …)`` and unions all body-geometry
    extents: rectangles, polylines, arcs, and circles. Earlier code
    only handled rectangles, so polyline-defined parts (caps, diodes,
    LEDs, transistors), arc-defined parts (inductors), and circle-
    defined parts (test points) had NO body bbox — the audit treated
    them as zero-extent and labels could land directly on the visible
    symbol body without triggering a collision.
    """
    out: dict[str, tuple[float, float, float, float]] = {}
    if lib_block is None:
        return out
    # First pass: index every (symbol "...") node by name AND find any
    # (extends "parent") declarations. Derived symbols (e.g. transistors
    # like 2N7002 that extend Q_NMOS_GSD) carry no geometry of their own
    # — they inherit from the parent. KiCad embeds the parent into the
    # .kicad_sch's (lib_symbols) block whenever a derived symbol is used.
    nodes_by_id: dict[str, list] = {}
    extends_of: dict[str, str] = {}
    for entry in lib_block[1:]:
        if not isinstance(entry, list) or not entry:
            continue
        if tag_of(entry) != "symbol":
            continue
        if len(entry) < 2 or not isinstance(entry[1], str):
            continue
        lib_id = entry[1]
        nodes_by_id[lib_id] = entry
        for child in entry[1:]:
            if (isinstance(child, list) and len(child) >= 2
                    and tag_of(child) == "extends"
                    and isinstance(child[1], str)):
                extends_of[lib_id] = child[1]
                break

    def _bbox_of(entry: list) -> tuple[list[float], list[float]]:
        xs: list[float] = []
        ys: list[float] = []
        for rect in _walk_rectangles(entry):
            (x0, y0), (x1, y1) = rect
            xs.extend([x0, x1]); ys.extend([y0, y1])
        for (px, py) in _walk_polyline_points(entry):
            xs.append(px); ys.append(py)
        for (px, py) in _walk_arc_points(entry):
            xs.append(px); ys.append(py)
        for (cx, cy, r) in _walk_circles(entry):
            xs.extend([cx - r, cx + r]); ys.extend([cy - r, cy + r])
        return xs, ys

    for lib_id, entry in nodes_by_id.items():
        xs, ys = _bbox_of(entry)
        # Follow (extends …) chain up to a parent that has geometry.
        # Bounded chain length to avoid pathological cycles in a malformed
        # library; KiCad's stock libs are 1-deep in practice.
        cur = lib_id
        seen: set[str] = {cur}
        for _hop in range(4):
            parent = extends_of.get(cur)
            if not parent or parent in seen:
                break
            seen.add(parent)
            parent_entry = nodes_by_id.get(parent)
            # KiCad's lib name may include the library prefix or be bare;
            # try both forms.
            if parent_entry is None and ":" in lib_id:
                lib_prefix = lib_id.split(":", 1)[0]
                parent_entry = nodes_by_id.get(f"{lib_prefix}:{parent}")
            if parent_entry is None:
                break
            pxs, pys = _bbox_of(parent_entry)
            xs.extend(pxs); ys.extend(pys)
            cur = parent
        if xs and ys:
            out[lib_id] = (min(xs), min(ys), max(xs), max(ys))
    return out


def _lib_symbol_body_ink_local(
    lib_block: list | None,
) -> dict[str, tuple]:
    """SR-2419: ``{lib_id: shapes}`` — every body stroke of each declared symbol, in
    lib-local coords, as ``body_ink.rect_touches_ink`` reads them: ``("poly",
    pts, closed)`` for a rectangle (closed) or a polyline (closed when it returns
    to its first point), ``("arc", start, mid, end)``, ``("circle", cx, cy, r)``.
    The ``(extends …)`` chain is followed exactly as the bbox does, so the
    strokes are the ones the bbox was taken over. Symbols with no stroke are
    absent (their bbox is too)."""
    out: dict[str, tuple] = {}
    if lib_block is None:
        return out
    nodes_by_id, extends_of = _index_lib_symbols(lib_block)
    for lib_id, entry in nodes_by_id.items():
        shapes: list = []
        for e in _entry_with_parents(lib_id, entry, nodes_by_id, extends_of):
            for (x0, y0), (x1, y1) in _walk_rectangles(e):
                shapes.append(("poly", ((x0, y0), (x1, y0), (x1, y1), (x0, y1)), True))
            for pts in _walk_polylines(e):
                closed = len(pts) >= 4 and pts[0] == pts[-1]
                shapes.append(("poly", tuple(pts), closed))
            for s, m, en in _walk_arcs(e):
                shapes.append(("arc", s, m, en))
            for (cx, cy, r) in _walk_circles(e):
                shapes.append(("circle", cx, cy, r))
        if shapes:
            out[lib_id] = tuple(shapes)
    return out


def _index_lib_symbols(lib_block: list) -> tuple[dict[str, list], dict[str, str]]:
    """``(nodes_by_id, extends_of)`` over the top-level ``(symbol "…")`` forms."""
    nodes_by_id: dict[str, list] = {}
    extends_of: dict[str, str] = {}
    for entry in lib_block[1:]:
        if not isinstance(entry, list) or not entry:
            continue
        if tag_of(entry) != "symbol":
            continue
        if len(entry) < 2 or not isinstance(entry[1], str):
            continue
        lib_id = entry[1]
        nodes_by_id[lib_id] = entry
        for child in entry[1:]:
            if (isinstance(child, list) and len(child) >= 2
                    and tag_of(child) == "extends"
                    and isinstance(child[1], str)):
                extends_of[lib_id] = child[1]
                break
    return nodes_by_id, extends_of


def _entry_with_parents(lib_id: str, entry: list, nodes_by_id: dict,
                        extends_of: dict) -> list[list]:
    """``entry`` followed by its ``(extends …)`` parents (bounded, as the bbox walk)."""
    chain = [entry]
    cur = lib_id
    seen: set[str] = {cur}
    for _hop in range(4):
        parent = extends_of.get(cur)
        if not parent or parent in seen:
            break
        seen.add(parent)
        parent_entry = nodes_by_id.get(parent)
        if parent_entry is None and ":" in lib_id:
            lib_prefix = lib_id.split(":", 1)[0]
            parent_entry = nodes_by_id.get(f"{lib_prefix}:{parent}")
        if parent_entry is None:
            break
        chain.append(parent_entry)
        cur = parent
    return chain


def _walk_polylines(node: list) -> list[list[tuple[float, float]]]:
    """Every ``(polyline (pts …))`` form as its own point list (the per-stroke
    twin of :func:`_walk_polyline_points`, which flattens them)."""
    out: list[list[tuple[float, float]]] = []
    if not isinstance(node, list) or not node:
        return out
    if tag_of(node) == "polyline":
        pts: list[tuple[float, float]] = []
        for child in node[1:]:
            if isinstance(child, list) and tag_of(child) == "pts":
                for pt in child[1:]:
                    if (isinstance(pt, list) and len(pt) >= 3
                            and tag_of(pt) == "xy"):
                        try:
                            pts.append((float(pt[1]), float(pt[2])))
                        except (TypeError, ValueError):
                            continue
        if pts:
            out.append(pts)
    for child in node[1:]:
        if isinstance(child, list):
            out.extend(_walk_polylines(child))
    return out


def _walk_arcs(node: list) -> list[tuple]:
    """Every ``(arc …)`` form as ``(start, mid, end)``."""
    out: list[tuple] = []
    if not isinstance(node, list) or not node:
        return out
    if tag_of(node) == "arc":
        got: dict[str, tuple[float, float]] = {}
        for child in node[1:]:
            if isinstance(child, list) and len(child) >= 3:
                head = tag_of(child)
                if head in ("start", "mid", "end"):
                    try:
                        got[head] = (float(child[1]), float(child[2]))
                    except (TypeError, ValueError):
                        continue
        if len(got) == 3:
            out.append((got["start"], got["mid"], got["end"]))
    for child in node[1:]:
        if isinstance(child, list):
            out.extend(_walk_arcs(child))
    return out


def _subsym_unit(sub_name: str) -> Optional[int]:
    """KiCad sub-symbol naming is ``<root>_<unit>_<bodystyle>`` (e.g. ``LM358_3_1``
    = unit 3). Return the unit integer, or ``None`` if the name doesn't carry the
    two trailing ``_<int>_<int>`` fields (the container symbol itself)."""
    parts = sub_name.rsplit("_", 2)
    if len(parts) == 3:
        try:
            return int(parts[1])
        except ValueError:
            return None
    return None


def _lib_symbol_unit_geometry(
    lib_block: Optional[list],
) -> tuple[dict[str, dict[int, Optional[tuple]]], dict[str, dict[int, list]]]:
    """Per-UNIT body bbox + pins for MULTI-UNIT symbols only.

    Returns ``(unit_bodies, unit_pins)`` where each is ``{lib_id: {unit: …}}``.
    A multi-unit symbol (a dual op-amp's gate units + shared V± supply unit) splits
    its drawing across sub-symbols ``<root>_<unit>_<style>``; a placed ``(symbol …
    (unit N))`` renders only unit N's geometry. The whole-symbol union maps
    (:func:`_lib_symbol_body_bbox_local` / :func:`_lib_symbol_pins`) would give the
    supply-unit instance the GATE's body and ALL 8 pins → phantom ``body_overlap`` /
    ``pin_text_over_pin_text``. SINGLE-unit symbols are deliberately OMITTED here so
    callers fall back to the union (byte-identical with every pre-multi-unit sheet).
    A unit with no body geometry (the supply stub) maps to ``None``."""
    unit_bodies: dict[str, dict[int, Optional[tuple]]] = {}
    unit_pins: dict[str, dict[int, list]] = {}
    if lib_block is None:
        return unit_bodies, unit_pins
    for entry in lib_block[1:]:
        if not (isinstance(entry, list) and entry and tag_of(entry) == "symbol"
                and len(entry) >= 2 and isinstance(entry[1], str)):
            continue
        lib_id = entry[1]
        hidden = _pin_names_hidden(entry)
        body_xy: dict[int, tuple[list, list]] = {}
        pins_by_u: dict[int, list] = {}
        for sub in entry[1:]:
            if not (isinstance(sub, list) and sub and tag_of(sub) == "symbol"
                    and len(sub) >= 2 and isinstance(sub[1], str)):
                continue
            u = _subsym_unit(sub[1])
            if u is None:
                continue
            xs: list[float] = []
            ys: list[float] = []
            for (x0, y0), (x1, y1) in _walk_rectangles(sub):
                xs.extend([x0, x1]); ys.extend([y0, y1])
            for (px, py) in _walk_polyline_points(sub):
                xs.append(px); ys.append(py)
            for (px, py) in _walk_arc_points(sub):
                xs.append(px); ys.append(py)
            for (cx, cy, r) in _walk_circles(sub):
                xs.extend([cx - r, cx + r]); ys.extend([cy - r, cy + r])
            if xs and ys:
                bx, by = body_xy.setdefault(u, ([], []))
                bx.extend(xs); by.extend(ys)
            pins = list(_walk_pins(sub))
            if hidden:
                for p in pins:
                    p["names_hidden"] = True
            pins_by_u.setdefault(u, []).extend(pins)
        nonzero = {u for u in pins_by_u if u} | {u for u in body_xy if u}
        if len(nonzero) <= 1:
            continue   # genuine single-unit symbol → use the union maps
        common_body = body_xy.get(0)
        common_pins = pins_by_u.get(0, [])
        bodies: dict[int, Optional[tuple]] = {}
        pins_out: dict[int, list] = {}
        for u in nonzero:
            xs, ys = [], []
            if u in body_xy:
                xs += body_xy[u][0]; ys += body_xy[u][1]
            if common_body:
                xs += common_body[0]; ys += common_body[1]
            bodies[u] = (min(xs), min(ys), max(xs), max(ys)) if xs and ys else None
            pins_out[u] = list(pins_by_u.get(u, [])) + list(common_pins)
        unit_bodies[lib_id] = bodies
        unit_pins[lib_id] = pins_out
    return unit_bodies, unit_pins


def _walk_rectangles(
    node: list,
) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    """Yield (start, end) pairs from every ``(rectangle …)`` form."""
    out: list[tuple[tuple[float, float], tuple[float, float]]] = []
    if not isinstance(node, list) or not node:
        return out
    if tag_of(node) == "rectangle":
        start = end = None
        for child in node[1:]:
            if not isinstance(child, list):
                continue
            head = tag_of(child)
            if head == "start" and len(child) >= 3:
                start = (float(child[1]), float(child[2]))
            elif head == "end" and len(child) >= 3:
                end = (float(child[1]), float(child[2]))
        if start is not None and end is not None:
            out.append((start, end))
    for child in node[1:]:
        if isinstance(child, list):
            out.extend(_walk_rectangles(child))
    return out


def _walk_polyline_points(node: list) -> list[tuple[float, float]]:
    """Yield every ``(xy x y)`` point inside ``(polyline (pts …))`` forms.

    Caps, diodes, LEDs, GND triangles, +3V3 arrows — all use polylines
    instead of (rectangle …) so their body bbox depends on these.
    """
    out: list[tuple[float, float]] = []
    if not isinstance(node, list) or not node:
        return out
    if tag_of(node) == "polyline":
        for child in node[1:]:
            if isinstance(child, list) and tag_of(child) == "pts":
                for pt in child[1:]:
                    if (isinstance(pt, list) and len(pt) >= 3
                            and tag_of(pt) == "xy"):
                        try:
                            out.append((float(pt[1]), float(pt[2])))
                        except (TypeError, ValueError):
                            continue
    for child in node[1:]:
        if isinstance(child, list):
            out.extend(_walk_polyline_points(child))
    return out


def _walk_arc_points(node: list) -> list[tuple[float, float]]:
    """Yield start / mid / end points of every ``(arc …)`` form.

    Inductors use four chained arcs to draw the coil — the bbox of
    those arcs covers the visible body extent. Approximate the arc
    bbox by the convex hull of its three control points; this slightly
    under-counts curves that swing past the start/end but is sufficient
    for label-collision detection on KiCad library glyphs.
    """
    out: list[tuple[float, float]] = []
    if not isinstance(node, list) or not node:
        return out
    if tag_of(node) == "arc":
        for child in node[1:]:
            if isinstance(child, list) and len(child) >= 3:
                head = tag_of(child)
                if head in ("start", "mid", "end"):
                    try:
                        out.append((float(child[1]), float(child[2])))
                    except (TypeError, ValueError):
                        continue
    for child in node[1:]:
        if isinstance(child, list):
            out.extend(_walk_arc_points(child))
    return out


def _walk_circles(node: list) -> list[tuple[float, float, float]]:
    """Yield (center_x, center_y, radius) from every ``(circle …)`` form.

    TestPoint uses ``(circle (center 0 1.524) (radius 0.508))`` for the
    pad indicator. Some chip footprint outlines also use circles.
    """
    out: list[tuple[float, float, float]] = []
    if not isinstance(node, list) or not node:
        return out
    if tag_of(node) == "circle":
        center = None; radius = None
        for child in node[1:]:
            if not isinstance(child, list):
                continue
            head = tag_of(child)
            if head == "center" and len(child) >= 3:
                try:
                    center = (float(child[1]), float(child[2]))
                except (TypeError, ValueError):
                    pass
            elif head == "radius" and len(child) >= 2:
                try:
                    radius = float(child[1])
                except (TypeError, ValueError):
                    pass
        if center is not None and radius is not None:
            out.append((center[0], center[1], radius))
    for child in node[1:]:
        if isinstance(child, list):
            out.extend(_walk_circles(child))
    return out


def _lib_symbol_pins(lib_block: Optional[list]) -> dict[str, list[dict]]:
    """``{lib_id: [{name, at, rot}, ...]}`` from a ``(lib_symbols)`` tree.

    Each pin's ``at`` is the connection point in lib-local coords;
    ``rot`` is the pin's outward direction in degrees (0 = +X
    outward, 90 = +Y outward, etc.). The pin *name* text sits inside
    the body, slightly past the connection point in the *inward*
    direction.
    """
    out: dict[str, list[dict]] = {}
    if lib_block is None:
        return out
    for entry in lib_block[1:]:
        if not isinstance(entry, list) or not entry:
            continue
        if tag_of(entry) != "symbol":
            continue
        if len(entry) < 2 or not isinstance(entry[1], str):
            continue
        lib_id = entry[1]
        hidden = _pin_names_hidden(entry)
        numbers_hidden = _pin_numbers_hidden(entry)
        pins = list(_walk_pins(entry))
        for p in pins:
            if hidden:
                p["names_hidden"] = True
            if numbers_hidden:
                p["numbers_hidden"] = True
        out[lib_id] = pins
    return out


def _pin_names_hidden(symbol_node: list) -> bool:
    """True iff the symbol's ``(pin_names …)`` directive hides the names — i.e. KiCad does NOT
    render any pin NAME text for this symbol (synthetic stock-chip symbols set ``(pin_names (hide
    yes))`` since their generic ``Pin_N`` names carry no meaning). The scorer must then NOT build
    PIN_TEXT obstacles for those names, or it phantom-flags ``label_over_pin_text`` /
    ``pin_text_over_pin_text`` on text the renderer never draws. Handles both the modern
    ``(hide yes)`` sub-form and the legacy bare ``hide`` atom."""
    for child in symbol_node[1:]:
        if not (isinstance(child, list) and child and tag_of(child) == "pin_names"):
            continue
        for sub in child[1:]:
            if isinstance(sub, str) and sub == "hide":
                return True
            if (isinstance(sub, list) and sub and tag_of(sub) == "hide"
                    and len(sub) >= 2 and str(sub[1]).lower() in ("yes", "true")):
                return True
    return False


def _pin_numbers_hidden(symbol_node: list) -> bool:
    """True iff the symbol's ``(pin_numbers …)`` directive hides the pad NUMBERS — i.e. KiCad does
    NOT render any pin-number text for this symbol. Mirror of :func:`_pin_names_hidden` for the
    number channel. Pin numbers are DEFAULT-VISIBLE (no ``pin_numbers`` block ⇒ shown), so absence
    of the directive means visible; only an explicit ``(pin_numbers hide)`` / ``(pin_numbers (hide
    yes))`` hides them. Used by the faithful score to model the pin-NUMBER text that a placeholder
    connector-as-IC still renders even when it hides its pin NAMES (the SR-181 detector gap:
    ``Connector_Generic:Conn_01xNN`` sets ``(pin_names … (hide yes))`` but leaves numbers visible,
    so a net label parked over a pin number went unflagged)."""
    for child in symbol_node[1:]:
        if not (isinstance(child, list) and child and tag_of(child) == "pin_numbers"):
            continue
        for sub in child[1:]:
            if not isinstance(sub, list) and str(sub) == "hide":   # bare atom (str or Symbol)
                return True
            if (isinstance(sub, list) and sub and tag_of(sub) == "hide"
                    and len(sub) >= 2 and str(sub[1]).lower() in ("yes", "true")):
                return True
    return False


def _walk_pins(node: list):
    """Yield ``{name, number, at, rot, length}`` for every ``(pin …)`` form.

    The ``number`` key carries the pin's electrical pad number as found in
    the ``(number "...")`` sub-form (e.g. ``"1"``, ``"A3"``).  Callers that
    build PIN_TIP violation messages use this so they report the actual pad
    number rather than the 0-based lib order index.  Absent the field (e.g.
    hand-crafted or legacy lib entries), the key is absent from the dict and
    callers fall back via ``.get("number", str(index))``.
    """
    if not isinstance(node, list) or not node:
        return
    if tag_of(node) == "pin":
        at = None
        name = ""
        number: Optional[str] = None
        length = 0.0
        for child in node[1:]:
            if not isinstance(child, list):
                continue
            head = tag_of(child)
            if head == "at" and len(child) >= 4:
                at = (float(child[1]), float(child[2]), float(child[3]))
            elif head == "name" and len(child) >= 2 and isinstance(child[1], str):
                name = child[1]
            elif head == "number" and len(child) >= 2 and isinstance(child[1], str):
                number = child[1]
            elif head == "length" and len(child) >= 2:
                try:
                    length = float(child[1])
                except (TypeError, ValueError):
                    length = 0.0
        if at is not None:
            d: dict = {
                "name": name, "at": at[:2], "rot": at[2], "length": length,
            }
            if number is not None:
                d["number"] = number
            yield d
        return
    for child in node[1:]:
        if isinstance(child, list):
            yield from _walk_pins(child)

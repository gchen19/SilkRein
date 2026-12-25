"""Geometric helpers used across the schematic emission stack.

Stage 1 landed the truly-pure helpers (``rotate_2d``, ``snap``,
``bbox_overlap``, ``segment_crosses_bbox``). Stage 2 adds the
catalog-stateful pin/body helpers, since they consume a
:class:`SymbolCatalog`.
"""
from __future__ import annotations

import math
import re

from silkrein.core.authoring.pcb.spec_model import PartSpec
from silkrein.parts.authoring.pcb.footprint_registry import default_symbol_for
from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog

from .constants import WIRE_GRID


def rotate_2d(x: float, y: float, rotation_deg: float) -> tuple[float, float]:
    """Rotate by ``rotation_deg`` in KiCad's screen-space convention.

    KiCad's schematic ``(at x y rot)`` specifies visual CCW rotation in
    Y-down screen coords. Math CCW in Y-down screen = visually CW —
    opposite of what KiCad means. This function internally negates the
    angle so callers can pass KiCad's ``rotation_deg`` directly and get
    world coords matching KiCad's renderer.

    Pre-2026-05-17 behavior used math-CCW (no negation), which silently
    produced 180°-flipped pin positions for any rotation_deg ∈ {90, 270}.
    Symmetric parts (Device:R, caps) hid this — both pin coords map to
    "a pin at this coord," ERC bonds by coord, no functional bug. The
    bug surfaced on Conn_01x14 at rot=90 (mixed_orientations fixture):
    pin 1 and pin 14 ended up on the wrong sides AND wrong y level.
    Round-trip (emit + sch_extractor) stayed self-consistent because
    both directions used the same wrong math.
    """
    rad = math.radians(-rotation_deg)
    c, s = math.cos(rad), math.sin(rad)
    return (x * c - y * s, x * s + y * c)


def _apply_mirror(lx: float, ly: float, mirror) -> tuple[float, float]:
    """Reflect a library-local ``(lx, ly)`` per a part's ``mirror`` flag.

    KiCad applies ``(mirror y)`` / ``(mirror x)`` in the symbol's LOCAL frame
    BEFORE the placement rotation. ``"y"`` reflects across the vertical axis
    (negate local X — flips a single-row connector's pins from one side to the
    other, keeping pin-number order); ``"x"`` reflects across the horizontal axis
    (negate local Y). ``None`` is identity (byte-identical with the pre-Scope-E
    pipeline). See ``PartSpec.mirror``.
    """
    if mirror == "y":
        return (-lx, ly)
    if mirror == "x":
        return (lx, -ly)
    return (lx, ly)


def snap(value: float, grid: float = WIRE_GRID) -> float:
    return round(value / grid) * grid


def bbox_overlap(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
    margin: float = 0.0,
) -> bool:
    """Axis-aligned bbox overlap test with optional shrink margin.

    ``margin`` shrinks both bboxes inward before the test so two rectangles
    that touch exactly along an edge don't register as overlapping (a
    common edge-of-symbol case where a 0.01 mm tolerance is enough).
    """
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    return (
        ax1 - margin > bx0 + margin
        and bx1 - margin > ax0 + margin
        and ay1 - margin > by0 + margin
        and by1 - margin > ay0 + margin
    )


def segment_crosses_bbox(
    a: tuple[float, float], b: tuple[float, float],
    bbox: tuple[float, float, float, float],
    margin: float = 0.01,
) -> bool:
    """Axis-aligned segment vs axis-aligned rect test.

    Only correct for segments that are strictly horizontal or vertical — which
    is all we emit. For a vertical segment, "crosses" means the segment's x is
    inside the rect's x range AND its y range overlaps the rect's y range.
    Symmetric for horizontal.
    """
    xmin, ymin, xmax, ymax = bbox
    ax, ay = a
    bx, by = b
    if abs(ax - bx) < 1e-6:
        # Vertical segment at x=ax.
        if not (xmin + margin < ax < xmax - margin):
            return False
        seg_ymin = min(ay, by)
        seg_ymax = max(ay, by)
        return seg_ymax > ymin + margin and seg_ymin < ymax - margin
    if abs(ay - by) < 1e-6:
        # Horizontal.
        if not (ymin + margin < ay < ymax - margin):
            return False
        seg_xmin = min(ax, bx)
        seg_xmax = max(ax, bx)
        return seg_xmax > xmin + margin and seg_xmin < xmax - margin
    # Diagonal segments aren't emitted by us; bail conservatively.
    return False


#: Horizontal gap left between separated multi-unit bodies, in mm. A multiple of
#: the 2.54 pin pitch so separated units keep every pin on the emit grid.
UNIT_SEPARATION_GAP = 5.08


def _memo(catalog: SymbolCatalog, slot: str) -> dict:
    """Per-catalog memo dict. Keyed on the catalog instance (not a module global)
    so entries cannot leak between catalogs that preload different blocks for the
    same ``lib_id``, and so the cache dies with the run.

    This matters for speed, not just tidiness: ``pin_world_position`` is one of
    the hottest functions in the stack (placement, orientation search, routing,
    and occupancy all call it in inner loops), and the unit-offset lookup it now
    performs would otherwise re-parse the symbol block on EVERY call.
    """
    cache = getattr(catalog, "_geom_memo", None)
    if cache is None:
        cache = {}
        try:
            catalog._geom_memo = cache
        except Exception:                      # exotic catalog stand-in
            return {}
    return cache.setdefault(slot, {})


def _unit_body_x_extent(catalog: SymbolCatalog, lib_id: str, unit: int):
    """``(min_x, max_x)`` of unit ``unit``'s BODY graphics, or ``None``."""
    bb = unit_body_extent(catalog, lib_id, unit)
    return None if bb is None else (bb[0], bb[2])


def unit_body_extent(catalog: SymbolCatalog, lib_id: str, unit: int):
    """Library-local bbox of unit ``unit``'s BODY graphics, or ``None``.

    Separating multi-unit bodies by pin extent alone is not enough: a unit whose
    pins are one left-edge column has zero pin width, but its body extends well
    to the right, so the next unit would be packed straight on top of it. KiCad
    names sub-symbol blocks ``<NAME>_<unit>_<style>``; unit-0 blocks hold
    graphics common to every unit and so count toward each one's extent.
    """
    from silkrein.parts.authoring.symbol_lib import parse_body_bbox
    memo = _memo(catalog, "unit_body")
    key = (lib_id, int(unit))
    if key in memo:
        return memo[key]
    try:
        block = catalog.block(lib_id)
    except Exception:
        memo[key] = None
        return None
    subs: list[str] = []
    for m in re.finditer(r'\(symbol\s+"([^"]+)"', block):
        tail = re.match(r".*_(\d+)_(\d+)$", m.group(1))
        if not tail or int(tail.group(1)) not in (0, int(unit)):
            continue
        if int(tail.group(2)) not in (0, 1):   # SR-1785: another body style's drawing
            continue
        start = block.index("(", m.start())
        depth = 0
        for j in range(start, len(block)):
            if block[j] == "(":
                depth += 1
            elif block[j] == ")":
                depth -= 1
                if depth == 0:
                    subs.append(block[start:j + 1])
                    break
    if not subs:
        memo[key] = None
        return None
    bb = parse_body_bbox("\n".join(subs))
    memo[key] = bb
    return memo[key]


def unit_world_offsets(
    part: PartSpec, catalog: SymbolCatalog,
) -> dict[int, tuple[float, float]]:
    """World-space offset per EMITTED unit of a multi-unit ``part``.

    KiCad renders one ``(symbol …)`` block per used unit. The historical emit
    places every one of them at the SAME ``at_mm`` — correct for the pattern the
    feature was built for (an op-amp's gate + its shared V± *supply* unit, whose
    library-local pin coords are disjoint, so nothing collides), and the reason
    this returns all-zero offsets for every such part: byte-identical emit.

    It is WRONG for a genuine multi-channel symbol. On ``LTM4644:LTM4644`` (a
    4-channel µModule, one unit per channel) 14 library-local pin positions are
    shared between different units, so stacking the four bodies lands e.g.
    ``unit1.A1`` (VOUT1) exactly on ``unit2.A4`` (GND). KiCad bonds by
    coincidence, so all nine power rails fuse into one 72-pin net — an emitted
    netlist that does not match the spec (SR-658).

    So: return zero offsets unless the emitted units actually COLLIDE, and only
    then separate them left-to-right along screen X by each unit's pin extent.
    Only pads whose own unit is the unit in question count as collisions —
    unit-0 pads are common-to-all-units and are *meant* to render coincidently.

    MEMOIZED per catalog: the result depends only on the SYMBOL and the set of
    emitted units, never on the part's placement, and ``pin_world_position`` calls
    this on every lookup. Without the memo a multi-unit part re-parsed its symbol
    block once per pin per pass, which turned the orientation-search frame on
    ``ltm4644`` from minutes into over an hour.
    """
    lib_id = part.symbol or default_symbol_for(part.ref, part.footprint)
    primary = int(getattr(part, "unit", 1) or 1)
    units = [primary]
    for u in getattr(part, "extra_units", ()) or ():
        if int(u) not in units:
            units.append(int(u))
    if len(units) <= 1:
        return {}

    memo = _memo(catalog, "unit_offsets")
    memo_key = (lib_id, primary, tuple(units))
    if memo_key in memo:
        return memo[memo_key]

    # Per-unit own-pads (excluding the shared unit-0 pads) in library coords.
    own: dict[int, list[tuple[float, float]]] = {}
    has_common = False
    for u in units:
        pts = []
        for pad in catalog.pin_numbers(lib_id, u):
            if catalog.pin_unit(lib_id, pad) != u:
                has_common = True   # unit-0 shared pad
                continue
            pts.append(catalog.pin_local(lib_id, pad))
        own[u] = pts

    # A unit-0 pad is common-to-all-units: KiCad draws it on EVERY unit instance,
    # so those copies MUST stay coincident to remain one net. Separating the
    # bodies would split them, trading one wrong netlist for another — so leave
    # such a symbol on the historical coincident path (no corpus symbol hits
    # this; the guard keeps the failure mode from moving if one appears).
    if has_common:
        memo[memo_key] = dict.fromkeys(units, (0.0, 0.0))
        return memo[memo_key]

    # Do any two emitted units claim the same local point?
    seen: dict[tuple[float, float], int] = {}
    collides = False
    for u in units:
        for x, y in own[u]:
            key = (round(x, 3), round(y, 3))
            if seen.setdefault(key, u) != u:
                collides = True
                break
        if collides:
            break
    if not collides:
        memo[memo_key] = dict.fromkeys(units, (0.0, 0.0))
        return memo[memo_key]

    # Separate along screen X: pack each unit's SHIFTED pin range to the right of
    # the previous one. Offsetting by width alone is not enough — units have
    # different local x origins (the LTM4644's span -15.24..25.4 vs a flat
    # -10.16), so equal-width steps can still leave ranges overlapping.
    # Primary first, then ascending unit order ⇒ placement-independent and
    # deterministic.
    order = units[:1] + sorted(u for u in units[1:])
    spans = {}
    for u in units:
        xs = [x for x, _ in own[u]]
        body = _unit_body_x_extent(catalog, lib_id, u)
        if body:
            xs.extend(body)
        spans[u] = (min(xs), max(xs)) if xs else (0.0, 0.0)
    offsets: dict[int, tuple[float, float]] = {}
    cursor = spans[order[0]][0]          # ⇒ the primary unit's offset is exactly 0
    for u in order:
        lo, hi = spans[u]
        raw = cursor - lo
        # Snap the offset UP to the 2.54 pin pitch so separated pins stay on the
        # emit grid (every corpus symbol's pin coords are 2.54 multiples).
        off = math.ceil(raw / 2.54) * 2.54 if raw else 0.0
        offsets[u] = (off, 0.0)
        cursor = off + hi + UNIT_SEPARATION_GAP
    memo[memo_key] = offsets
    return offsets


def pin_world_position(
    part: PartSpec, pad_num: str, catalog: SymbolCatalog,
) -> tuple[float, float]:
    """World-coord pin tip given part placement + catalog lookup.

    KiCad library symbols use Y-up internally, but the schematic coordinate
    system is Y-down. When a symbol is instanced at ``(x, y, rot)`` the
    renderer flips the library pin's local Y before applying the rotation and
    translation. Matching that here makes our emitted wires/labels/no_connects
    land exactly on the pin tips KiCad renders — misalignment would otherwise
    show up as spurious ``pin_not_connected`` ERC errors.
    """
    lib_id = part.symbol or default_symbol_for(part.ref, part.footprint)
    local_x, local_y = catalog.pin_local(lib_id, pad_num)
    # KiCad applies the placement ROTATION first, then the mirror in SCREEN
    # (Y-down) space — NOT mirror-in-lib-frame-then-rotate. The two orders agree
    # for no-mirror (any rot) and for mirror at rot∈{0,180} (a reflection and a
    # 0/180 rotation commute), but DIVERGE at rot∈{90,270}+mirror: the old
    # local-frame-first order landed those pins reflected off their true tips,
    # floating them in the exported netlist (this is the level_shifter / tl431
    # shunt-ref bug — the only two rot90+mirror parts in the corpus). Empirically
    # verified against kicad-cli: a Q_NMOS at rot=90 (mirror x) bonds pins S/D/G
    # to the rotate-then-mirror positions, not the mirror-then-rotate ones.
    rx, ry = rotate_2d(local_x, -local_y, part.rotation_deg)
    mirror = getattr(part, "mirror", None)
    if mirror == "x":        # reflect across the X axis ⇒ negate screen Y
        ry = -ry
    elif mirror == "y":      # reflect across the Y axis ⇒ negate screen X
        rx = -rx
    # A separated multi-unit body carries a world-space offset (SR-658). Applied
    # AFTER rotation/mirror because ``emit_part_symbol`` offsets the unit's
    # ``at_mm`` in the same screen frame — the two must agree or the labels this
    # feeds would land off the pins KiCad actually renders. Zero (and so
    # byte-identical) for every single-unit part and for the coincident op-amp
    # supply-unit pattern.
    offs = unit_world_offsets(part, catalog)
    if offs:
        dx, dy = offs.get(catalog.pin_unit(lib_id, pad_num), (0.0, 0.0))
        rx += dx
        ry += dy
    return (part.at_mm[0] + rx, part.at_mm[1] + ry)


def part_pin_tips(
    part: PartSpec, lib_id: str, catalog: SymbolCatalog,
) -> tuple[tuple[str, tuple[float, float]], ...]:
    """``((pad, world tip), …)`` of every pad ``pin_world_position`` resolves, in
    ``catalog.pin_numbers`` order; ``()`` when the symbol has none to list.

    Memoized per catalog on the placement the tips are a function of (SR-3044): the
    serializer's frame passes ask for all of them once per pool build, and a refine
    descent builds the pool thousands of times with one part moved."""
    memo = _memo(catalog, "part_pin_tips")
    key = (lib_id, part.symbol, part.ref, getattr(part, "footprint", None),
           part.at_mm[0], part.at_mm[1], part.rotation_deg,
           getattr(part, "mirror", None), getattr(part, "unit", 1),
           tuple(getattr(part, "extra_units", ()) or ()))
    tips = memo.get(key)
    if tips is None:
        try:
            pads = list(catalog.pin_numbers(lib_id))
        except Exception:
            pads = []
        at = [(pad, _tip_or_none(part, pad, catalog)) for pad in pads]
        tips = memo[key] = tuple((pad, xy) for pad, xy in at if xy is not None)
    return tips


def _tip_or_none(part: PartSpec, pad_num: str, catalog: SymbolCatalog):
    try:
        return pin_world_position(part, pad_num, catalog)
    except Exception:
        return None


def pin_outward_unit(
    part: PartSpec, pad_num: str, catalog: SymbolCatalog,
) -> tuple[float, float]:
    """Return the unit vector from body interior to pin tip (world).

    Uses the KiCad lib_symbol pin's declared ``rot`` field. KiCad
    convention: pin's ``rot`` is the direction the pin LINE points
    *into* the body — so the OUTWARD direction (from body to tip)
    is the opposite. The library rotation is composed with the part's
    placement rotation and Y-flipped to land in world coordinates.

    Earlier this function used the geometric center-to-tip vector,
    which was wrong for pins near body corners: a left-side pin
    whose tip happens to sit slightly higher than the body center
    would have ``|dy| > |dx|`` and the snap picked ``-Y`` (up)
    instead of ``-X`` (left). The bbox / power-symbol / label-stub
    pipelines downstream then routed the pin's outward in the wrong
    cardinal. Using the lib rot is the canonical source of truth
    (it's what KiCad's renderer uses to draw the pin line).

    Returns a cardinal unit vector ``(±1, 0)`` or ``(0, ±1)``.
    """
    lib_id = part.symbol or default_symbol_for(part.ref, part.footprint)
    try:
        lib_rot = catalog.pin_lib_rot(lib_id, pad_num)
    except Exception:
        lib_rot = 0.0
    # Inward direction in lib coords (the direction the pin LINE points).
    rad = math.radians(lib_rot)
    in_lib_x = math.cos(rad)
    in_lib_y = math.sin(rad)
    # World inward: Y-flip on the lib vector, apply the part rotation, THEN the
    # mirror in screen space — same rotate-then-mirror order as
    # ``pin_world_position`` (KiCad reflects after rotating). Mirror-then-rotate
    # only diverges at rot∈{90,270}+mirror, but keeping the two functions in
    # lockstep matters: a rot90+mirror pin whose tip lands via the screen-mirror
    # must also have its outward cardinal computed the same way, else power-glyph
    # / annotation stubs point the wrong direction (tl431 shunt-ref anode glyph).
    in_world_x, in_world_y = rotate_2d(in_lib_x, -in_lib_y, part.rotation_deg)
    mirror = getattr(part, "mirror", None)
    if mirror == "x":        # reflect across the X axis ⇒ negate screen Y
        in_world_y = -in_world_y
    elif mirror == "y":      # reflect across the Y axis ⇒ negate screen X
        in_world_x = -in_world_x
    # Outward = -inward.
    ox, oy = -in_world_x, -in_world_y
    # Snap to cardinal so downstream math stays in {0, 90, 180, 270}.
    if abs(ox) >= abs(oy):
        return (1.0 if ox > 0 else -1.0, 0.0)
    return (0.0, 1.0 if oy > 0 else -1.0)


def body_world_y_extent(
    part: PartSpec, lib_id: str, catalog: SymbolCatalog,
) -> tuple[float, float]:
    """Return (min_y_world, max_y_world) covering the part's body AND pins.

    Includes pin tips because 2-pin passives like Device:C have body bboxes
    that are far shorter than the pin extent (body ±0.76mm, pins ±3.81mm). A
    power-symbol detour that only cleared the body would land directly on the
    opposite-side pin; clearing the pin extent avoids that.
    """
    bmin_x, bmin_y, bmax_x, bmax_y = catalog.body_bbox(lib_id)
    _mir = getattr(part, "mirror", None)
    ys: list[float] = []
    for lx, ly in ((bmin_x, bmin_y), (bmin_x, bmax_y),
                   (bmax_x, bmin_y), (bmax_x, bmax_y)):
        mx, my = _apply_mirror(lx, ly, _mir)
        _x, y = rotate_2d(mx, -my, part.rotation_deg)
        ys.append(part.at_mm[1] + y)
    for pad_num in catalog.pin_numbers(lib_id):
        _x, y = pin_world_position(part, pad_num, catalog)
        ys.append(y)
    return (min(ys), max(ys))


def body_world_bbox(
    part: PartSpec, lib_id: str, catalog: SymbolCatalog,
) -> tuple[float, float, float, float]:
    """Return (min_x, min_y, max_x, max_y) world bbox of the body only (no pins).

    Used by the 2-node wire router to detect when a straight path would cross
    another component's body. We intentionally exclude pin tips here: a wire
    ending ON a pin is fine (that's what it connects to), but a wire passing
    through the body rectangle is the visual problem we want to avoid.

    SR-717 — SEPARATED MULTI-UNIT PARTS. ``catalog.body_bbox`` is whole-symbol and
    unit-BLIND, so for a part whose units SR-658 had to separate it describes only
    where unit 1 lands: on ``ltm4644`` it reported the U1 body ending at
    x=200.66 while unit 4 sits at +101.6 mm, i.e. the part really reaches ~302.
    Everything downstream that reserves body space — placement, the keepout
    passes, the label and annotation placers — therefore reserved a box the part
    had already grown out of, and other parts' labels/annotations were placed on
    top of units 2..4 (5 of ltm4644's 7 residual HARDs were exactly that).

    So the reported bbox is the UNION over emitted units of the body shifted by
    that unit's offset. The offsets are world/screen-space and applied AFTER
    rotation+mirror, matching ``pin_world_position`` and ``emit.emit_part_symbol``
    — the three must agree or the reserved box would not be where KiCad draws
    the units. Using the whole-symbol local bbox per unit is a deliberate
    over-approximation (a superset of any one unit's graphics); on the corpus's
    only separated symbol the units nearly abut, so the union is close to exact.

    ``unit_world_offsets`` returns empty/all-zero for every single-unit part AND
    for the coincident op-amp supply-unit pattern, so this is byte-identical
    everywhere except a genuinely separated symbol.
    """
    bmin_x, bmin_y, bmax_x, bmax_y = catalog.body_bbox(lib_id)
    _mir = getattr(part, "mirror", None)
    xs: list[float] = []
    ys: list[float] = []
    try:
        _offs = unit_world_offsets(part, catalog) or {}
    except Exception:
        _offs = {}
    deltas = {(0.0, 0.0)} | {(float(dx), float(dy)) for dx, dy in _offs.values()}
    for lx, ly in ((bmin_x, bmin_y), (bmin_x, bmax_y),
                   (bmax_x, bmin_y), (bmax_x, bmax_y)):
        mx, my = _apply_mirror(lx, ly, _mir)
        x, y = rotate_2d(mx, -my, part.rotation_deg)
        for dx, dy in deltas:
            xs.append(part.at_mm[0] + x + dx)
            ys.append(part.at_mm[1] + y + dy)
    return (min(xs), min(ys), max(xs), max(ys))


def unit_body_world_bboxes(
    part: PartSpec, lib_id: str, catalog: SymbolCatalog,
) -> dict[int, tuple[float, float, float, float]]:
    """SR-717 — ``{unit: world bbox}`` for a part whose units were SEPARATED, else
    ``{}``.

    :func:`body_world_bbox` reports the UNION, which is the right answer for
    "how much space does this part occupy". It is the wrong answer wherever a
    caller exempts the part's OWN body: exempting the union frees the placer to
    put the part's own annotation on top of its sibling units, which the scorer
    (reading the emitted file, where every unit is its own body) then flags as
    ``annotation_over_foreign_body``. Such callers want the units SPLIT — exempt
    the one the glyph belongs to, avoid the rest.

    Returns ``{}`` for every part with no separation, so a caller can keep its
    existing single-box path byte-identical and only branch when there is
    genuinely more than one body to reason about.
    """
    try:
        offs = unit_world_offsets(part, catalog) or {}
    except Exception:
        return {}
    if not any(dx or dy for dx, dy in offs.values()):
        return {}
    bmin_x, bmin_y, bmax_x, bmax_y = catalog.body_bbox(lib_id)
    _mir = getattr(part, "mirror", None)
    corners = []
    for lx, ly in ((bmin_x, bmin_y), (bmin_x, bmax_y),
                   (bmax_x, bmin_y), (bmax_x, bmax_y)):
        mx, my = _apply_mirror(lx, ly, _mir)
        corners.append(rotate_2d(mx, -my, part.rotation_deg))
    out: dict[int, tuple[float, float, float, float]] = {}
    for u, (dx, dy) in offs.items():
        xs = [part.at_mm[0] + x + dx for x, _ in corners]
        ys = [part.at_mm[1] + y + dy for _, y in corners]
        out[int(u)] = (min(xs), min(ys), max(xs), max(ys))
    return out

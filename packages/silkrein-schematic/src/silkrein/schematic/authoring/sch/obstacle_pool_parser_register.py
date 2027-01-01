"""The ``_register_*`` family that turns one emitted node (symbol, sheet rectangle, property text,
no-connect, wire, label, free text, text box) into pool obstacles, plus the world-bbox and trig
helpers they share.

Split out of :mod:`obstacle_pool_parser` (SR-1945); re-exported there.
"""
from __future__ import annotations

import contextlib
from typing import Optional

from silkrein.core.authoring.sch.support_pins import is_erc_marker
from silkrein.core.sexpr import tag_of

from .annotation_collisions import (
    GLOBAL_LABEL_ARROW_LENGTH_MM,
    GLOBAL_LABEL_LATERAL_MM,
    LABEL_CONNECTION_PAD_MM,
    _bboxes_for_label_rotations,
    _bboxes_for_power_symbol_rotations,
)
from .body_ink import world_ink_shapes
from .geometry import rotate_2d
from .label_geometry import faithful_text_bbox, field_glyph_band, oriented_text_bbox
from .obstacle_pool import (
    Kind,
    Mutability,
    Obstacle,
    ObstaclePool,
    make_body_obstacle,
    make_no_connect_obstacle,
    make_pin_stub_obstacle,
    make_pin_text_obstacle,
    make_pin_tip_obstacle,
    make_power_symbol_obstacle,
    make_wire_obstacle,
)
from .obstacle_pool_parser_sexpr import (
    _atom_value,
    _find_atom,
    _symbol_mirror,
    _text_justify,
    _uuid_or,
    _xy,
    _xyr,
)
from .text_layout import CHAR_WIDTH_RATIO

# ----------------------------------------------------------------
# Top-level entry: parse a .kicad_sch into a pool
# ----------------------------------------------------------------


_PIN_TEXT_FONT_MM = 1.27
_PIN_TEXT_INWARD_OFFSET_MM = 1.27   # how far inside the body the name text sits

#: SR-2835: pins a library symbol draws on ONE point with the same name, direction
#: and length (``Connector:USB_C_Receptacle_USB2.0_16P`` GND A1/A12/B1/B12, and
#: its four VBUS) print one word, four times over, pixel on pixel. A reader sees
#: one "GND"; the pool used to hold four identical PIN_TEXT boxes, so a wire that
#: met the word was charged four ``wire_over_pin_text``, a label four
#: ``label_over_pin_text``, and the opt-in pile rule six ``pin_text_over_pin_text``
#: for a word overprinting itself. One obstacle per DRAWN name: the first pin of
#: a stack registers it (so ``…/pin/<i>`` still pairs with a ``…/pintip/<i>``),
#: the rest register tip + stub only. Every pool builder goes through
#: ``_register_symbol``, so the file frame and the in-memory frame cannot split.
#: The switch exists for A/B measurement; False is the pre-SR-2835 ruler.
ONE_PIN_TEXT_PER_DRAWN_NAME = True


def _drawn_name_key(name: str, tip: tuple[float, float],
                    inward: tuple[float, float], length: float) -> tuple:
    """What makes two pin names of one symbol instance the same ink: the string,
    where the pin starts, which way it runs and how long it is. Quantised to the
    ``%.4f`` the file carries."""
    return (name, round(tip[0], 4), round(tip[1], 4),
            round(inward[0], 4), round(inward[1], 4), round(length, 4))


def _register_symbol(
    node: list,
    pool: ObstaclePool,
    *,
    body_bboxes_local: dict[str, tuple[float, float, float, float]],
    pin_table: dict[str, list[dict]],
    unit_bodies: Optional[dict[str, dict[int, Optional[tuple]]]] = None,
    unit_pins: Optional[dict[str, dict[int, list]]] = None,
    sym_idx: int,
    drop_hidden_pin_names: bool = False,
    model_pin_numbers: bool = False,
    body_ink_local: dict[str, tuple] | None = None,
) -> None:
    """Register a placed ``(symbol …)`` — either a real component body
    or a power symbol — plus any pin-name text obstacles inside it.

    ``body_ink_local`` (SR-2419, ``_lib_symbol_body_ink_local``) gives the body
    obstacle its drawn strokes in world coords; absent, the body carries none
    and the ink-pricing label rule reads its bbox as before.
    """
    lib_id_node = _find_atom(node, "lib_id")
    if lib_id_node is None or len(lib_id_node) < 2:
        return
    lib_id = str(lib_id_node[1])
    at_node = _find_atom(node, "at")
    if at_node is None or len(at_node) < 3:
        return
    px, py, rot = _xyr(at_node)
    # Symbol-instance reflection. KiCad applies (mirror x|y) in the symbol's
    # LOCAL frame BEFORE the placement rotation — exactly as emit's
    # pin_world_position does. Omitting it swapped y-symmetric pins on an
    # x-mirrored MULTI-UNIT symbol (a dual op-amp's V± supply unit: pins 4↔8),
    # producing a false critical_attach_far on a correctly-placed bypass cap
    # (issue SR-125).
    #
    # SCOPED to multi-unit symbols. That is where the reported swap manifests and
    # where SR-122's mirrored op-amp gate needs faithful pin coords. Single-unit
    # mirrored parts (e.g. a receiver-side connector emitted (mirror y)) are left
    # at the pre-fix pool for now: their >=3-pin stubs are RIGID keepouts, and
    # correcting the stub side there exposes a SEPARATE, pre-existing
    # wire_over_pin_stub false-positive (it flags a same-net L-route corner that
    # merely TOUCHES a stub at the wire's own endpoint as a rake). Fixing that
    # needs the stub-rake detector, not the pool parser, so it's a follow-up
    # (see MOTIF_SPRINT_LOG). Gating here keeps every single-unit sheet
    # byte-identical and the corpus floor green.
    # SR-399: the single-unit gate above is GONE — it made the scorer disagree with
    # the emitter about where a mirrored pin is, which surfaced as phantom LETHAL
    # `net_merge` on push_pull_output (Q2 E/C swapped) and level_shifter (Q1 S/D
    # swapped): `_detect_lethal_net_merge`'s SR-249 pin_nets coloring attributed each
    # pin's spec net to the WRONG wire component, bonding {GND,OUT} / {SDA_HV,
    # SDA_LV}. Both transistors are single-unit, so the gate dropped their
    # (mirror x|y) entirely and the parser reproduced the mirror=None geometry.
    # The wire_over_pin_stub false-positive the old comment worried about is still
    # real, so it keeps its own narrow guard at `_register_stub` below rather than
    # being bought by lying about pin coordinates.
    _raw_mirror = _symbol_mirror(node)
    _is_multi_unit = (unit_bodies or {}).get(lib_id) is not None
    mirror = _raw_mirror
    uuid = _uuid_or(f"sym/{sym_idx}", node)

    # --- power symbols
    if lib_id.startswith("power:"):
        net_name = _atom_value(node, "property", 0)
        # The Value text actually carries the net name on power
        # symbols — walk the (property "Value" "<net>" …) form.
        net_name = lib_id.split(":", 1)[-1]
        for child in node[1:]:
            if (
                isinstance(child, list)
                and len(child) >= 3
                and tag_of(child) == "property"
                and child[1] == "Value"
                and isinstance(child[2], str)
            ):
                net_name = child[2]
                break
        table = _bboxes_for_power_symbol_rotations(
            net_name, (px, py), lib_id=lib_id,
        )
        # SR-2230: the table models the Value text past the glyph tip along its
        # extent — where ``emit_power_symbol`` now puts it. A file from before
        # that (or a hand edit) can carry the visible text anywhere; with
        # ``SCORE_DRAWN_POWER_VALUE`` on, the scorer prices the ink that is
        # drawn, not the ink the model expects: widen this rotation's box to
        # cover the text's real box when it lies outside. Hidden text
        # (GND / PWR_FLAG) claims nothing.
        _vbox = _power_value_text_bbox(node, rot) if SCORE_DRAWN_POWER_VALUE else None
        if _vbox is not None:
            _bx = table[rot]
            if not (_bx[0] - 0.05 <= _vbox[0] and _vbox[2] <= _bx[2] + 0.05
                    and _bx[1] - 0.05 <= _vbox[1] and _vbox[3] <= _bx[3] + 0.05):
                table = dict(table)
                table[rot] = (min(_bx[0], _vbox[0]), min(_bx[1], _vbox[1]),
                              max(_bx[2], _vbox[2]), max(_bx[3], _vbox[3]))
        table = _boxes_with_name_across(node, net_name, (px, py), lib_id) or table      # #1164
        # KiCad renders the power-symbol body in the rotation
        # direction; pick the entry matching the file's rotation.
        ob = make_power_symbol_obstacle(
            uuid=uuid, net_name=net_name,
            anchor=(px, py), rotation_deg=rot,
            bbox_at_rotation=table,
            lib_id=lib_id,
        )
        try:
            pool.add(ob)
        except ValueError:
            pass  # duplicate uuid — silently skip
        # Power symbols also have an electrical pin at their anchor
        # (rail/GND/PWR_FLAG all expose a ``power_out``-style pin per
        # the lib_symbols block). KiCad bonds wires by coord at that
        # pin too, so register a PIN_TIP so the audit's wire-thru-
        # pin-tip helper catches power-symbol pin shorts (e.g. +3V3
        # wire interior crossing a GND rail's anchor = +3V3 ⇔ GND
        # short on rotated-chip L-detours).
        try:
            pool.add(make_pin_tip_obstacle(
                uuid=f"{uuid}/pwrpin",
                ref=f"#PWR_{net_name}", pin_number="1",
                tip=(px, py),
            ))
        except ValueError:
            pass
        return

    # --- regular component bodies
    # Multi-unit symbols (op-amp gate + shared V± supply): use the geometry of the
    # placed UNIT only — the supply unit has no body rectangle (skip the body
    # obstacle) and only its own pins, so a coincident gate+supply emission isn't
    # double-counted as overlapping bodies / a pin-text pile. Single-unit symbols
    # (``unit_bodies`` has no entry) keep the whole-symbol union → byte-identical.
    mu_bodies = (unit_bodies or {}).get(lib_id)
    if mu_bodies is not None:
        unit_node = _find_atom(node, "unit")
        try:
            unit_n = int(unit_node[1]) if unit_node and len(unit_node) >= 2 else 1
        except (TypeError, ValueError):
            unit_n = 1
        body_local = mu_bodies.get(unit_n)
        pins_for_sym = (unit_pins or {}).get(lib_id, {}).get(unit_n, [])
        body_world = None
        if body_local is not None:
            body_world = _world_bbox(body_local, (px, py), rot)
            try:
                pool.add(make_body_obstacle(
                    uuid, lib_id, body_world, anchor=(px, py)))
            except ValueError:
                pass
    else:
        body_local = body_bboxes_local.get(lib_id)
        if body_local is None:
            # Some lib_symbols (Connector_Generic etc.) declare body via
            # polylines instead of rectangle; fall back to a small bbox.
            # Skipping is safer than guessing wrong here.
            return
        body_world = _world_bbox(body_local, (px, py), rot)
        ink_local = (body_ink_local or {}).get(lib_id)
        body_ob = make_body_obstacle(
            uuid, lib_id, body_world, anchor=(px, py),
            ink_shapes=(world_ink_shapes(ink_local, (px, py), rot, mirror)
                        if ink_local else None))
        try:
            pool.add(body_ob)
        except ValueError:
            pass
        pins_for_sym = pin_table.get(lib_id, [])

    # Ref string for pin_tip obstacle naming. Falls back to the symbol
    # uuid if the Reference property isn't readable.
    ref_str = uuid
    for child in node[1:]:
        if (isinstance(child, list) and len(child) >= 3
                and tag_of(child) == "property"
                and child[1] == "Reference"
                and isinstance(child[2], str)):
            ref_str = child[2]
            break

    # Register the auto-rendered Reference + Value property text as
    # FREE_TEXT obstacles so the classifier can detect labels that
    # bleed into a component's reference annotation (e.g. a VBAT
    # net label whose text bbox crosses the "C8" reference text
    # next to the C8 cap body).
    _register_symbol_property_text(
        node, pool, sym_uuid=uuid, ref_str=ref_str, symbol_rot=rot,
        # SR-1288: the RAW flag, not the (possibly cleared) `mirror` above.
        # That one is deliberately dropped for single-unit parts because the
        # pin geometry did not need it (SR-399); KiCad mirrors a symbol's field
        # TEXT regardless of unit count, so the text path needs the flag the
        # file actually carries.
        symbol_mirror=_raw_mirror,
    )

    # --- pin-name text obstacles. Each pin's name sits *inside* the
    # body, ``_PIN_TEXT_INWARD_OFFSET_MM`` past the pin tip toward
    # the body centre.
    PIN_TEXT_LEAD_GAP_MM = 0.5
    # A pin STUB keepout (body_over_foreign_pin) only makes sense for a real pin
    # COLUMN — a multi-pin chip. A 2-pin passive's (R/C/LED) pins legitimately
    # reach an adjacent part it's wired to, so a neighbor's body grazing them is
    # normal (gold D1↔R3). Register stubs only for parts with >=3 pins.
    _n_pins = len(pins_for_sym)
    # SR-399: single-unit MIRRORED parts keep the pre-fix behaviour for the STUB
    # keepout only. Now that the tip coords above are truthful, registering their
    # stubs exposes a SEPARATE pre-existing wire_over_pin_stub false-positive
    # (a same-net L-route corner that merely TOUCHES a stub at the wire's own
    # endpoint is flagged as a rake) — e.g. signal_bus_crossing's VCC drop down
    # x=111.76 through the (mirror y) Conn_01x08's U1.6/7/8 tips. That is a REAL
    # emit defect the old mirror-dropping hid, but clearing it needs the stub-rake
    # detector, not the pool parser. Scope the guard to the stub keepout so pin
    # TIPS (which the net-merge scorer reads) stay honest.
    _register_stub = _n_pins >= 3 and not (_raw_mirror and not _is_multi_unit)
    _drawn_names: set[tuple] = set()   # SR-2835
    for pi, pin in enumerate(pins_for_sym):
        plx, ply = pin["at"]
        pin_rot = pin["rot"]
        pin_length = pin.get("length", 0.0)
        # Pin TIP world position (electrical connection, OUTSIDE body).
        # ROTATE FIRST, then mirror in SCREEN space — matching
        # emit.pin_world_position (see sch/geometry.py:129-137, changed in
        # b30c1482 for SR-173/SR-174) and what kicad-cli actually renders. The old
        # mirror-then-rotate order diverges at rot in {90,270} with a mirror,
        # which is exactly level_shifter (rot 90, mirror y) and tl431_shunt_ref
        # (SR-399). Fixing the gate above WITHOUT this order change just moves the
        # phantom net_merge onto tl431_shunt_ref.
        wx_tip, wy_tip = rotate_2d(plx, -ply, rot)
        if mirror == "x":
            wy_tip = -wy_tip
        elif mirror == "y":
            wx_tip = -wx_tip
        wx_tip += px; wy_tip += py
        # Register PIN_TIP obstacle at the tip coord — used by the
        # audit's wire-thru-pin-tip helper to detect unintended
        # electrical bonds (wire interior passing through a pin's
        # connection point). Registered for every pin, including
        # un-named ones (``name == "~"``) — those still have
        # connectivity.
        pin_num = pin.get("number", str(pi))
        try:
            pool.add(make_pin_tip_obstacle(
                uuid=f"{uuid}/pintip/{pi}",
                ref=ref_str, pin_number=pin_num,
                tip=(wx_tip, wy_tip),
            ))
        except ValueError:
            pass
        # KiCad pin convention: lib ``rot`` is the direction the pin
        # LINE points — i.e., from tip INTO the body interior. So the
        # inward direction in lib coords is (cos(rot), sin(rot)) and
        # we Y-flip then apply the part rotation to get world coords.
        # Earlier this routine used ``-cos(rot)`` (treating ``rot`` as
        # the outward direction), which placed pin_text bboxes in the
        # *opposite* zone — OUTSIDE the body, on top of the label
        # area — producing the spurious "label × pin_text" overlaps
        # the audit kept reporting.
        in_x_lib = _cos_lib(pin_rot)
        in_y_lib = _sin_lib(pin_rot)
        # Same screen-space order as the tip above (SR-399): rotate, then reflect.
        wix, wiy = rotate_2d(in_x_lib, -in_y_lib, rot)
        if mirror == "x":
            wiy = -wiy
        elif mirror == "y":
            wix = -wix
        # PIN STUB keepout: the pin LINE from its tip to its body-edge root.
        # A FOREIGN body overlapping it is the binary "part sitting on the pin
        # column" defect (bq25622 C2 on PMID/SW). The tip already accounts for
        # the part rotation; the root is one pin_length inward from it.
        if _register_stub:
            try:
                pool.add(make_pin_stub_obstacle(
                    uuid=f"{uuid}/pinstub/{pi}",
                    ref=ref_str, pin_number=pin_num,
                    tip=(wx_tip, wy_tip),
                    root=(wx_tip + wix * pin_length, wy_tip + wiy * pin_length),
                ))
            except ValueError:
                pass
        # MEASUREMENT-ONLY (model_pin_numbers, set by faithful scoring): a symbol that HIDES
        # its pin NAMES still renders the pin NUMBERS — a ``Connector_Generic:Conn_01xNN``
        # placeholder-as-IC does exactly this (``(pin_names … (hide yes))`` + numbers
        # default-visible). With the name dropped, the number is the SOLE text at that pin, so a
        # net label parked over it is the real SR-181 defect. Model it as a PIN_TEXT obstacle at
        # its render location (the pin-LINE midpoint, drawn horizontally) so it flags
        # ``label_over_pin_text``. SCOPED to ``names_hidden`` pins (user decision 2026-07-05):
        # on a VISIBLE-name part the number is drawn beside the name and a label grazing it is
        # routine, not a defect — modeling it there dings clean goldens and produces a spurious
        # same-pin number×name ``pin_text_over_pin_text``. OFF in the placer/selector pool
        # (default) ⇒ emission byte-identical; only the faithful floor / scorecard sees it.
        if (model_pin_numbers and pin_num
                and not pin.get("numbers_hidden") and pin.get("names_hidden")):
            num_w = len(str(pin_num)) * _PIN_TEXT_FONT_MM * 0.85
            half_h = _PIN_TEXT_FONT_MM / 2.0
            mx = wx_tip + wix * (pin_length / 2.0)
            my = wy_tip + wiy * (pin_length / 2.0)
            nbbox = (mx - num_w / 2.0 - 0.1, my - half_h - 0.1,
                     mx + num_w / 2.0 + 0.1, my + half_h + 0.1)
            try:
                pool.add(make_pin_text_obstacle(
                    uuid=f"{uuid}/pinnum/{pi}",
                    name=str(pin_num),
                    bbox=nbbox,
                    anchor=(mx, my),
                ))
            except ValueError:
                pass
        pin_name = pin["name"] or ""
        # "~" is KiCad's convention for "no displayed name" — same as empty.
        if not pin_name or pin_name == "~":
            continue
        # MEASUREMENT-ONLY (drop_hidden_pin_names, set by faithful scoring): the symbol
        # hides its pin NAMES — KiCad renders none, so a faithful score builds no PIN_TEXT
        # obstacle (else net labels phantom-flag label_over_pin_text on text never drawn).
        # OFF in the placer/selector pool ⇒ emission/selection byte-identical. The PIN_TIP /
        # PIN_STUB obstacles above always register (connectivity is real regardless of names).
        if drop_hidden_pin_names and pin.get("names_hidden"):
            continue
        if ONE_PIN_TEXT_PER_DRAWN_NAME:
            _nk = _drawn_name_key(pin_name, (wx_tip, wy_tip), (wix, wiy), pin_length)
            if _nk in _drawn_names:
                continue
            _drawn_names.add(_nk)
        text_w = len(pin_name) * _PIN_TEXT_FONT_MM * 0.85
        # Bbox covers the FULL pin-side visual zone: from the pin tip
        # inward through the pin line + lead gap + pin name. Labels
        # sitting anywhere in this zone visually merge with the pin
        # line / pin number / pin name.
        #
        # Clamp the inward endpoint at the body's far edge — pin name
        # text renders INSIDE the body, never past it. The unclamped
        # formula overshoots when ``pin_length`` exceeds the body's
        # extent in the inward direction (e.g. SOIC-14 rotated 90°:
        # body height 2.54 mm vs pin_length 7.62 mm). Without the
        # clamp the resulting pin_text bbox extends past the body's
        # far edge and overlaps the GND rail emitted one grid past
        # the body (Phase 4g follow-up; mixed_orientations U1 pin 7).
        total_inward = pin_length + PIN_TEXT_LEAD_GAP_MM + text_w
        ax = wx_tip
        ay = wy_tip
        ex = wx_tip + wix * total_inward
        ey = wy_tip + wiy * total_inward
        if body_world is not None:
            bx0, by0, bx1, by1 = body_world
            if wix > 0.5:
                ex = min(ex, bx1)
            elif wix < -0.5:
                ex = max(ex, bx0)
            if wiy > 0.5:
                ey = min(ey, by1)
            elif wiy < -0.5:
                ey = max(ey, by0)
        x0, x1 = sorted([ax, ex])
        y0, y1 = sorted([ay, ey])
        half_h = _PIN_TEXT_FONT_MM / 2.0
        bbox = (x0 - half_h, y0 - half_h, x1 + half_h, y1 + half_h)
        ob = make_pin_text_obstacle(
            uuid=f"{uuid}/pin/{pi}",
            name=pin_name,
            bbox=bbox,
            anchor=((x0 + x1) / 2.0, (y0 + y1) / 2.0),
        )
        try:
            pool.add(ob)
        except ValueError:
            pass


def _register_sheet_rectangle(
    node: list, pool: ObstaclePool, *, rect_idx: int,
) -> None:
    """Register a sheet-level ``(rectangle (start x0 y0) (end x1 y1) …)``
    as a :data:`Kind.SUBSYSTEM_REGION` obstacle. Used to encode the
    cluster boundary boxes emitted by ``emit_subsystem_box`` — the
    cross-cluster-wire HARD detector tests wire endpoints against
    these bboxes.

    Skips degenerate or tiny rectangles (< 100 mm² area) so that
    incidental graphical embellishments don't masquerade as cluster
    regions.
    """
    start_node = _find_atom(node, "start")
    end_node = _find_atom(node, "end")
    if start_node is None or end_node is None:
        return
    try:
        sx, sy = float(start_node[1]), float(start_node[2])
        ex, ey = float(end_node[1]), float(end_node[2])
    except (TypeError, ValueError, IndexError):
        return
    x0, x1 = sorted((sx, ex))
    y0, y1 = sorted((sy, ey))
    if (x1 - x0) * (y1 - y0) < 100.0:
        return  # too small to be a cluster — likely a graphical element
    uuid = _uuid_or(f"rect/{rect_idx}", node)
    ob = Obstacle(
        uuid=uuid, kind=Kind.SUBSYSTEM_REGION,
        name="cluster",
        anchor=((x0 + x1) / 2.0, (y0 + y1) / 2.0),
        bbox=(x0, y0, x1, y1),
        mutability=Mutability.RIGID,
    )
    try:
        pool.add(ob)
    except ValueError:
        pass


#: SR-2230 lever, measured and OFF: widen a power symbol's scorer box to its VISIBLE
#: Value text when that text is drawn outside the rotation model. Emitted sheets
#: put the text inside the model (``power_value_text_anchor``), so for them the
#: lever is a no-op; it only moves files from before SR-2230 — and 48 of the 121
#: visible rail names across the 97 hand-authored references are drawn beside
#: the arrow's base. ON, the honest box changes the frozen frame those files
#: anchor: 13 ``_HAND_GOLD`` lex tuples (test_sch_gd_scorecard), the SR-1639
#: ledger (window_comparator gains a HARD), the calibration ledger (84.6 % of
#: overlap pairs keep a judgment — the crops must be re-judged), four
#: trace_vs_body frozen-legacy toys (the widened VCC box is bisected by its own
#: wire), adjacent_subsystems_share_nets' dense ceiling, two refine_region
#: pins and both SR-1303 population counts. Flipping it is a re-baseline of the
#: hand-reference frame, not a lever on the emitter; it stays off until that
#: decision is taken in its own lane.
SCORE_DRAWN_POWER_VALUE = False


#: Width of a supply glyph whose name lies in its row: one row of pins. The table's 2.6 mm, times
#: the length of a name, overlapped the next row by a sliver; the arrows are 1.5 mm wide, the
#: widest ground bar 2.54.
_ROW_MM = 2.54


def _name_across_glyph(node, lib_id: str) -> bool:
    """Whether a power symbol's name is drawn, and does NOT turn with the glyph as the table takes
    it to (#1164).

    KiCad adds the angle of the field to that of the symbol. The search engine writes 0, so its
    name turns with the glyph and the table is right. The rule layout writes 90 at a lying glyph
    (``value_deg``), so the name reads level: the table then made a box as TALL as the name is long,
    and supplies on neighbouring connector pins were called overlapping. ``GND`` and ``PWR_FLAG``
    have no name in the table, so they keep its box."""
    from .netclass_flags import _hidden

    if lib_id.endswith((":GND", "PWR_FLAG")):
        return False
    for child in node[1:]:
        if (isinstance(child, list) and len(child) >= 3 and tag_of(child) == "property"
                and child[1] == "Value"):
            at = _find_atom(child, "at")
            try:
                turned = at is not None and len(at) >= 4 and float(at[3]) % 180 == 90
            except (TypeError, ValueError):
                return False
            return turned and not _hidden(child)
    return False


def _boxes_with_name_across(node, net_name: str, anchor, lib_id: str) -> dict | None:
    """The table of a power symbol whose name does not turn with the glyph: at each angle the
    symbol can take, the glyph and the name as KiCad would draw it there if only the angle of
    the symbol changed. ``refine_region`` also moves the name (#1167), so it asks for the table
    anew at each angle and reads that one entry. ``None`` when the table of the net's name is
    right."""
    if not _name_across_glyph(node, lib_id):
        return None
    glyphs = _bboxes_for_power_symbol_rotations(
        net_name, anchor, lib_id=lib_id, with_name=False, body_width_mm=_ROW_MM)
    boxes = {}
    for rot, glyph in glyphs.items():
        if (name := _power_value_text_bbox(node, rot)) is None:
            return None
        boxes[rot] = (min(glyph[0], name[0]), min(glyph[1], name[1]),
                      max(glyph[2], name[2]), max(glyph[3], name[3]))
    return boxes


def _power_value_text_bbox(node, symbol_rot: int):
    """The drawn box of a power symbol's VISIBLE Value text, from the property's
    own ``(at x y rot)`` — ``None`` when hidden or absent (SR-2230). Same text
    model as :func:`_register_symbol_property_text`: no ``(justify)`` clause
    renders centred, the text turns with the parent symbol."""
    for child in node[1:]:
        if not (isinstance(child, list) and len(child) >= 3
                and tag_of(child) == "property" and child[1] == "Value"
                and isinstance(child[2], str)):
            continue
        at = _find_atom(child, "at")
        effects = _find_atom(child, "effects")
        if at is None or len(at) < 3:
            return None
        try:
            vx, vy = float(at[1]), float(at[2])
            vrot = float(at[3]) if len(at) >= 4 else 0.0
        except (TypeError, ValueError):
            return None
        font_h = 1.27
        if effects is not None:
            hide = _find_atom(effects, "hide")
            if hide is not None and len(hide) >= 2 and str(hide[1]).lower() in ("yes", "true"):
                return None
            font = _find_atom(effects, "font")
            if font is not None:
                sz = _find_atom(font, "size")
                if sz is not None and len(sz) >= 3:
                    with contextlib.suppress(TypeError, ValueError):
                        font_h = float(sz[2])
        justify_h, justify_v, mirror = _text_justify(
            effects, default_h="center", default_v="center")
        text = child[2]
        # The MODEL's text width (``annotation_text_bbox``'s ratio) and no pad,
        # so a text drawn where the model says is contained exactly and the
        # box of every aligned glyph stays byte-identical; only a displaced
        # text widens it.
        return oriented_text_bbox(
            (vx, vy), text_w=max(len(text), 1) * font_h * CHAR_WIDTH_RATIO,
            perp_up=font_h / 2.0, perp_down=font_h / 2.0,
            rotation_deg=(vrot + symbol_rot) % 360,
            justify_h=justify_h, justify_v=justify_v, mirror=mirror, pad=0.0)
    return None


def _register_symbol_property_text(
    sym_node: list, pool: ObstaclePool, *,
    sym_uuid: str, ref_str: str, symbol_rot: float = 0.0,
    symbol_mirror: str | None = None,
) -> None:
    """Register any visible ``(property "Reference"|"Value" "<text>"
    (at x y rot) (effects …))`` text on a placed symbol as
    :data:`Kind.FREE_TEXT` obstacles.

    KiCad auto-renders the Reference and Value text next to each
    component. They have their own ``(at x y rot)`` so they can be
    anywhere in the sheet, not just at the symbol's anchor. When a
    net label's text bbox crosses one of these annotations the
    rendered schematic shows a confusing mash-up ("VBAT" overlapping
    "C8" becomes visually "VBATB"). The classifier needs an
    obstacle for the annotation to detect the conflict.

    Skips properties with ``(effects (hide yes))`` — those don't
    render.

    The obstacle name encodes the property kind in brackets
    (``"[Reference] C7"``, ``"[Value] 100n"``) so callers grepping
    violations can tell what kind of annotation got overlapped.
    """
    for child in sym_node[1:]:
        if not (isinstance(child, list) and len(child) >= 3
                and tag_of(child) == "property"
                and isinstance(child[1], str)
                and isinstance(child[2], str)):
            continue
        prop_kind = child[1]
        if prop_kind not in ("Reference", "Value"):
            continue
        prop_text = child[2]
        at_node = _find_atom(child, "at")
        if at_node is None:
            continue
        # Check (effects (hide yes)) — skip hidden properties.
        effects = _find_atom(child, "effects")
        if effects is not None:
            hide = _find_atom(effects, "hide")
            if hide is not None and len(hide) >= 2:
                tok = hide[1]
                tok_str = tok.value() if hasattr(tok, "value") else str(tok)
                if tok_str == "yes":
                    continue
        try:
            px, py, rot = _xyr(at_node)
        except (TypeError, ValueError):
            continue
        # Property text in symbol blocks uses justify=left/right center
        # (KiCad's auto-place default), center-aligned vertically. Extract
        # the real horizontal justify + mirror so right-justified Value
        # text (which renders toward -X) and rotated text land on the glyph
        # rather than a full text-width away (the EXP-E defect).
        font_h = 1.27
        if effects is not None:
            font = _find_atom(effects, "font")
            if font is not None:
                sz = _find_atom(font, "size")
                if sz is not None and len(sz) >= 3:
                    try:
                        font_h = float(sz[2])
                    except (TypeError, ValueError):
                        pass
        # SR-1303: a property with NO `(justify …)` clause at all renders
        # CENTERED, not left. MEASURED against kicad-cli's own SVG export,
        # which writes an invisible `<text x= textLength= text-anchor=
        # "middle">` beside every stroked glyph — so the anchor is a number,
        # not an eyeball. One `Device:R`, two properties, everything else
        # held fixed, both properties `(at 110 …)`:
        #
        #   (justify left) -> x=112.7721 textLength=5.5251  => left edge 110.01
        #   no clause      -> x=110.0000 textLength=11.2099 => CENTERED on 110
        #
        # The clause-present-but-no-horizontal-token case already resolves to
        # center below; this is the remaining half, and it put the box half a
        # text-width off its ink on 19 of 1725 corpus properties.
        justify_h, justify_v, mirror = _text_justify(
            effects, default_h="center", default_v="center")
        # KiCad renders a symbol's property text at the symbol's orientation
        # COMBINED with the property's own ``(at … rot)``. Our emitter writes
        # the property rot RELATIVE to the symbol (e.g. ``0`` on a part placed
        # at 270°), and KiCad renders the text vertical. The parser must add
        # the parent symbol's rotation or every property on a rotated part
        # gets a horizontal box where the glyph renders vertical (EXP-E:
        # crystal_load_caps Y1/Cl1/Cl2 at 270° — '12MHz'/'22pF' vertical).
        eff_rot = (rot + symbol_rot) % 360
        # SR-1288: KiCad derives the text's reading direction from the PARENT
        # symbol's `(mirror x|y)`, and writes no `(justify … mirror)` token
        # while doing it — there are zero such tokens in this repo's 25
        # mirrored symbols, including the files KiCad itself saved. So the
        # `mirror` flag `_text_justify` returns is dead on real input, and a
        # mirrored caption's box landed a FULL text-width off its own ink:
        # defending blank canvas while the drawn glyphs went undefended.
        #
        # The rule, MEASURED against kicad-cli's own SVG export (which emits a
        # `<text x= textLength=>` per caption, so the ink is ground truth, not
        # an eyeball) over `(mirror ∈ {none, x, y}) × (reading axis ∈
        # {horiz, vert})` on one symbol with everything else held fixed:
        #
        #   horizontal: none == x, and y differs by exactly -text_w
        #   vertical:   none == y, and x differs by exactly -text_w
        #
        # i.e. `(mirror y)` flips X, `(mirror x)` flips Y, and the reading
        # direction flips exactly when the mirrored axis IS the reading axis.
        # A -text_w shift is precisely the left<->right justification swap,
        # which is what `oriented_text_bbox(mirror=…)` applies.
        #
        # XOR rather than `or`: an explicit `(justify … mirror)` token on a
        # mirrored symbol would mean KiCad already recorded the flip, so
        # applying it twice would put the box back where the bug had it.
        if symbol_mirror is not None:
            _reads_horizontal = eff_rot % 180 == 0
            if ((symbol_mirror == "y" and _reads_horizontal)
                    or (symbol_mirror == "x" and not _reads_horizontal)):
                mirror = not mirror
        text_w = max(len(prop_text), 1) * font_h * 0.85
        # KiCad's rendered text is approximately font_h tall (cap
        # height ≈ font_h). The previous 1.5× multiplier overshot by
        # ~50% — produced bboxes 2.91 mm tall for a 1.27 mm font, so
        # adjacent rows of text 1 mm apart visually registered as
        # bbox overlap. User-flagged 2026-05-20 on hand-wired
        # bq25622_charger (SCL label vs '10K' value) and
        # dual_ldo_power_tree (GND symbol vs '100nF'/'C3' text).
        text_h = font_h * 1.1
        # Smaller pad. The previous 0.5 mm pad on EACH side added
        # 1 mm total to each axis — turning a 0.4 mm gap into a
        # 0.6 mm "overlap". 0.15 mm matches KiCad's pixel-grid
        # snap without flagging clean adjacent text.
        _PROP_PAD_MM = 0.15
        bbox = oriented_text_bbox(
            (px, py),
            text_w=text_w,
            perp_up=text_h / 2.0,
            perp_down=text_h / 2.0,
            rotation_deg=eff_rot,
            justify_h=justify_h,
            justify_v=justify_v,
            mirror=mirror,
            pad=_PROP_PAD_MM,
        )
        glyph_ink = field_glyph_band(
            bbox, (px, py), n_chars=len(prop_text), font_mm=font_h,
            rotation_deg=eff_rot, justify_h=justify_h, justify_v=justify_v,
            mirror=mirror)
        ob = Obstacle(
            uuid=f"{sym_uuid}/prop/{prop_kind.lower()}",
            kind=Kind.FREE_TEXT,
            name=f"[{prop_kind}] {prop_text}",
            anchor=(px, py),
            bbox=bbox,
            rotation_deg=int(round(eff_rot)),
            # SR-1742: ``faithful_text_bbox`` collapses 180->0 / 270->90 (right
            # for free text, which KiCad draws upright with the declared
            # justify). A SYMBOL FIELD is laid out in the symbol's local frame
            # and transformed, so at a combined 180/270 its justification is
            # drawn REVERSED — `oriented_text_bbox` above gets that by rotating
            # the literal angle, the upright collapse must add it explicitly.
            # Measured over 72 fields: 24 render boxes sat a full text width
            # off their ink without this term, 0 with it.
            render_bbox=faithful_text_bbox(
                (px, py), n_chars=len(prop_text), font_mm=font_h,
                rotation_deg=eff_rot, justify_h=justify_h, justify_v=justify_v,
                mirror=mirror != (round(eff_rot) % 360 in (180, 270))),
            glyph_ink_bbox=glyph_ink,
            mutability=Mutability.FULLY_MUTABLE,
        )
        try:
            pool.add(ob)
        except ValueError:
            pass


def _register_no_connect(node: list, pool: ObstaclePool, *, nc_idx: int) -> None:
    """Parse ``(no_connect (at x y) (uuid …))`` and register as RIGID
    keepout centered on the pin tip."""
    at_node = _find_atom(node, "at")
    if at_node is None:
        return
    px, py = _xy(at_node)
    uuid = _uuid_or(f"no_connect/{nc_idx}", node)
    ob = make_no_connect_obstacle(
        uuid=uuid, ref="", pin_number="", pin_pos=(px, py),
    )
    try:
        pool.add(ob)
    except ValueError:
        pass


def _register_wire(node: list, pool: ObstaclePool, *, wire_idx: int) -> None:
    pts_node = _find_atom(node, "pts")
    if pts_node is None:
        return
    pts: list[tuple[float, float]] = []
    for child in pts_node[1:]:
        if isinstance(child, list) and tag_of(child) == "xy" and len(child) >= 3:
            pts.append((float(child[1]), float(child[2])))
    if len(pts) < 2:
        return
    uuid = _uuid_or(f"wire/{wire_idx}", node)
    for si, (p1, p2) in enumerate(zip(pts[:-1], pts[1:])):
        ob = make_wire_obstacle(
            uuid=f"{uuid}/{si}", net_name="", start=p1, end=p2,
        )
        try:
            pool.add(ob)
        except ValueError:
            pass


#: SR-3146 — how far ``(justify … bottom)`` lifts a plain label's ink off its anchor
#: line. Measured on a 900 dpi kicad-cli 10.0.0 render of the same sheet written
#: both ways: glyph tops 1.20 -> 2.07 mm above the wire, baseline 0.19 mm below
#: it -> 0.68 mm above.
LABEL_BOTTOM_LIFT_MM = 0.87


def _flag_shape(node: list) -> str:
    """The ``(shape …)`` token of a global / hierarchical label node ("" without one)."""
    shape = _find_atom(node, "shape")
    if shape is None or len(shape) < 2:
        return ""
    tok = shape[1]
    return tok.value() if hasattr(tok, "value") else str(tok)


def _register_label(
    node: list, pool: ObstaclePool, *, label_idx: int, kind: Kind,
) -> None:
    if len(node) < 2 or not isinstance(node[1], str):
        return
    text = node[1]
    at_node = _find_atom(node, "at")
    if at_node is None:
        return
    x, y, rot = _xyr(at_node)
    uuid = _uuid_or(f"{kind.value}/{label_idx}", node)
    has_hex = kind in (Kind.GLOBAL_LABEL, Kind.HIER_LABEL)
    arrow = GLOBAL_LABEL_ARROW_LENGTH_MM if has_hex else 0.0
    lateral = GLOBAL_LABEL_LATERAL_MM if has_hex else None
    # Extract justify from (effects (font ...) (justify <side>)). KiCad's
    # rotation collapses 180→0 and 270→90 visually; the actual text
    # direction comes from this field. The s-expr parser returns
    # ``sexpdata.Symbol`` atoms for tags, NOT bare strings, so use
    # ``tag_of`` for the head comparison and stringify tokens before
    # matching ``left``/``right``.
    justify = "left"
    lift = 0.0
    effects_node = _find_atom(node, "effects")
    if effects_node is not None:
        for child in effects_node[1:]:
            if isinstance(child, list) and tag_of(child) == "justify":
                toks = [t.value() if hasattr(t, "value") else str(t) for t in child[1:]]
                for tok_str in toks:
                    if tok_str in ("left", "right"):
                        justify = tok_str
                        break
                # SR-3146: a plain label's explicit ``bottom`` lifts its text clear
                # of the anchor line (kicad-cli 10.0.0, 1.27 mm font: the ink
                # moves 0.87 mm toward the glyph tops).
                if "bottom" in toks and kind == Kind.LABEL:
                    lift = LABEL_BOTTOM_LIFT_MM
                break
    table = _bboxes_for_label_rotations(
        text, (x, y),
        font_size_mm=1.27,
        arrow_length_mm=arrow,
        lateral_mm=lateral,
        connection_pad_mm=LABEL_CONNECTION_PAD_MM,
        justify=justify,
    )
    mutability = (
        Mutability.HIER_PINNED if kind == Kind.HIER_LABEL
        else Mutability.ANCHOR_LOCKED
    )
    if lift:
        # The lifted box is the TEXT only: the connection pad stays on the anchor
        # line, where it is the wire's own end, so it is clipped off at the anchor
        # (the split ``boundary_score_api._label_text_zone`` makes).
        def _lifted(r, b):
            if r % 180 == 0:
                x0, x1 = (b[0], min(b[2], x)) if justify == "right" else (max(b[0], x), b[2])
                return (x0, b[1] - lift, x1, b[3] - lift)
            y0, y1 = (max(b[1], y), b[3]) if justify == "right" else (b[1], min(b[3], y))
            return (b[0] - lift, y0, b[2] - lift, y1)
        table = {r: _lifted(r, b) for r, b in table.items()}
    bbox = table.get(rot, table[0])
    ob = Obstacle(
        uuid=uuid, kind=kind, name=text,
        anchor=(x, y), bbox=bbox, rotation_deg=rot,
        mutability=mutability,
        bbox_at_rotation=table,
        justify=justify,
        lift_mm=lift,
        flag_shape=_flag_shape(node) if has_hex else "",
    )
    try:
        pool.add(ob)
    except ValueError:
        pass


def _register_free_text(node: list, pool: ObstaclePool, *, label_idx: int) -> None:
    if len(node) < 2 or not isinstance(node[1], str):
        return
    text = node[1]
    at_node = _find_atom(node, "at")
    if at_node is None or is_erc_marker(text):          # #743: KiCad draws a marker as nothing
        return
    x, y, rot = _xyr(at_node)
    # Extract font size from (effects (font (size W H))). Defaults to
    # 1.27 mm (KiCad's default text size) when missing.
    font_h = 1.27
    effects = _find_atom(node, "effects")
    if effects is not None:
        font = _find_atom(effects, "font")
        if font is not None:
            sz = _find_atom(font, "size")
            if sz is not None and len(sz) >= 3:
                try:
                    font_h = float(sz[2])
                except (TypeError, ValueError):
                    pass
    # Detect justify (default: left bottom — text bottom-at-baseline,
    # extends upward). ``justify=left top`` means anchor at text TOP,
    # text extends downward. ``justify=left center`` centers around
    # anchor. ``justify=right`` flips the text-extend direction; rotated
    # free text (rot 90/180/270) reads vertically / leftward — the old
    # code only special-cased 90/270-extend-down and ignored justify+rot
    # (the EXP-E free-text defect).
    justify_h, v_align, mirror = _text_justify(
        effects, default_h="left", default_v="bottom",
    )
    # Char width 0.85 × font — stroke-font glyph ratio measured in the
    # label sandbox. Cap-height is closer to 1.5 × font for KiCad's
    # actual rendering (sandbox-measured at font=1.27: text height
    # 1.52 mm = 1.20 × font, plus a half-line padding above).
    text_w = max(len(text), 1) * font_h * 0.85
    line_count = max(text.count("\n") + 1, 1)
    full_h = font_h * 1.5 * line_count
    # The full glyph band is ``full_h`` tall; ``oriented_text_bbox`` splits
    # it by ``justify_v`` (top/center/bottom). Pass the whole band as the
    # "up" extent so bottom-baseline (default) extends the band toward the
    # glyph top, matching KiCad's baseline-anchored rendering.
    bbox = oriented_text_bbox(
        (x, y),
        text_w=text_w,
        perp_up=full_h,
        perp_down=0.0,
        rotation_deg=rot,
        justify_h=justify_h,
        justify_v=v_align,
        mirror=mirror,
    )
    uuid = _uuid_or(f"text/{label_idx}", node)
    ob = Obstacle(
        uuid=uuid, kind=Kind.FREE_TEXT, name=text,
        anchor=(x, y), bbox=bbox, rotation_deg=rot,
        # KiCad renders a (text) with no explicit vertical token baseline-default
        # (cap up + descender down); the perceptual ``v_align`` ("bottom") is a
        # keepout choice, not the rendered anchoring. Use the baseline band for
        # the faithful overlay box, honouring only an explicit top/bottom.
        render_bbox=faithful_text_bbox(
            (x, y), n_chars=len(text), font_mm=font_h, rotation_deg=rot,
            justify_h=justify_h,
            justify_v=v_align if v_align == "top" else "center", mirror=mirror),
        mutability=Mutability.FULLY_MUTABLE,
    )
    try:
        pool.add(ob)
    except ValueError:
        pass


def _register_textbox(node: list, pool: ObstaclePool, *, label_idx: int) -> None:
    if len(node) < 2 or not isinstance(node[1], str):
        return
    text = node[1]
    at_node = _find_atom(node, "at")
    size_node = _find_atom(node, "size")
    if at_node is None or size_node is None:
        return
    x, y, _rot = _xyr(at_node)
    w = float(size_node[1])
    h = float(size_node[2])
    # ``(text_box …)`` uses ``(size w h)`` as the explicit rendered extent.
    # KiCad anchors the block at the top-left for text_box (different from
    # plain (text …) which baselines). Keeping the +Y extent here matches
    # how the emitter writes the block — DNP callouts and other text_box
    # uses anchor at top-left and the box body extends downward.
    bbox = (x, y, x + w, y + h)
    uuid = _uuid_or(f"tb/{label_idx}", node)
    # Classify the text_box by its label. The emitter writes:
    #   - "DNP" → DNP callout on do-not-populate parts
    #   - "cluster_<ref>" → subsystem boundary rectangle from
    #     :func:`emit_subsystem_box`. Promoting these to
    #     :data:`Kind.SUBSYSTEM_REGION` lets the cross-cluster-wire
    #     check distinguish "wire stays inside one cluster" (OK)
    #     from "wire crosses cluster boundary" (HARD — should be
    #     a label instead).
    #   - everything else → free text (notes, callouts).
    if text == "DNP":
        kind = Kind.DNP_CALLOUT
    elif text.startswith("cluster_"):
        kind = Kind.SUBSYSTEM_REGION
    else:
        kind = Kind.FREE_TEXT
    # SR-1560: the box is a FRAME. The ink inside it is the text block anchored at
    # the top-left (KiCad lays a text_box's lines from the top edge down); the
    # border is a stroke, not a fill, and a glyph whose bbox reaches inside the
    # frame beside the header touches nothing. Record the text block so the
    # ink-pricing scorer rules measure it instead of the frame (the keepout
    # ``bbox`` stays the whole box — placement must still keep out of it).
    font_h = 1.27
    effects = _find_atom(node, "effects")
    if effects is not None:
        font = _find_atom(effects, "font")
        if font is not None:
            sz = _find_atom(font, "size")
            if sz is not None and len(sz) >= 3:
                with contextlib.suppress(TypeError, ValueError):
                    font_h = float(sz[2])
    lines = text.split("\n")
    ink_w = max(len(ln) for ln in lines) * font_h * 0.85 + _TEXTBOX_INK_PAD_MM
    ink_h = len(lines) * font_h * 1.5 + _TEXTBOX_INK_PAD_MM
    ink_bbox = (x, y, min(x + w, x + ink_w), min(y + h, y + ink_h))
    ob = Obstacle(
        uuid=uuid, kind=kind, name=text,
        anchor=(x, y), bbox=bbox,
        mutability=Mutability.FULLY_MUTABLE,
        ink_bbox=ink_bbox if kind is Kind.FREE_TEXT else None,
    )
    try:
        pool.add(ob)
    except ValueError:
        pass


# KiCad insets a text_box's text from its border by roughly a half-line; the
# header block is padded by this much so a glyph touching the first letter
# still measures as ink (SR-1560).
_TEXTBOX_INK_PAD_MM = 0.5


# ----------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------


def _world_bbox(
    local_bbox: tuple[float, float, float, float],
    anchor: tuple[float, float],
    rotation_deg: int,
) -> tuple[float, float, float, float]:
    """Rotate ``local_bbox`` around (0, 0) and translate to ``anchor``.

    Mirrors :func:`emit.body_world_bbox`'s math: KiCad lib coords are
    Y-up so we flip Y before rotating, then add the world anchor.
    """
    bx0, by0, bx1, by1 = local_bbox
    xs: list[float] = []
    ys: list[float] = []
    for lx, ly in ((bx0, by0), (bx0, by1), (bx1, by0), (bx1, by1)):
        rx, ry = rotate_2d(lx, -ly, rotation_deg)
        xs.append(rx + anchor[0])
        ys.append(ry + anchor[1])
    return (min(xs), min(ys), max(xs), max(ys))


def _cos_lib(rot_deg: float) -> float:
    import math
    return math.cos(math.radians(rot_deg))


def _sin_lib(rot_deg: float) -> float:
    import math
    return math.sin(math.radians(rot_deg))

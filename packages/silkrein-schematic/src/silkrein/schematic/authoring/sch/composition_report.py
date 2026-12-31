"""Composition detectors — REPORT-ONLY (issue #158).

Every kind the boundary scorer prices is an overlap. A sheet whose decouplers
sit in a corner on their own rail glyphs, whose pull-ups hang on labels and
whose value text is drawn beside another part's pins scores ``(0, 0, 0, 0)``.
This module counts eight composition shapes on an emitted (or hand-drawn)
``.kicad_sch``:

``caption_far_from_part``
    A Reference / Value whose glyph band is nearer a foreign part's body, or a
    power glyph that is not wired to its own part, than its own body — by at
    least :data:`CAPTION_NEARER_MARGIN_MM`.
``decoupler_detached``
    A decoupler whose pin is not joined BY WIRE to the pin it decouples and
    sits more than :data:`DECOUPLER_REACH_MM` from it. The pairing comes from
    the spec's ``decouples`` where the spec declares any for a part on the
    sheet (``source: "spec"``), else it is inferred (``source: "inferred"``):
    a two-pin ``C*`` between a ground net and a named net, paired with the
    nearest pin of a ``U*`` / ``IC*`` part on that net. (The scorer's SOFT
    ``critical_attach_far`` is the neighbouring rule: it needs the spec, uses
    20 mm, and does not look at wires — a decoupler 19 mm away on its own
    glyphs passes it, and one wired at 25 mm fails it.)
``pullup_detached``
    A two-pin ``R*`` between a rail (a power-glyph net) and a labelled signal
    net, whose signal pin is wired to no other part while the net has other
    pins on the sheet — it is joined to its signal by name only.
``flow_reversed``
    A connector feeding a regulator's input from the right of it or from below
    it (the dominant displacement, by more than :data:`FLOW_TOL_MM`), or a
    regulator drawn with its output pin left of its input pin. A regulator is
    a part of at most :data:`REGULATOR_MAX_PINS` pins with both a ``power_in``
    and a ``power_out`` pin; a connector is a part whose spec ``role`` is
    ``connector``, or without a spec a ``J*`` / ``P*`` / ``CN*`` / ``X*``.
``label_where_wire_fits``
    A label-carried net of two or three pins (:data:`LABEL_NET_MAX_PINS`),
    with two pins that no wire joins although a straight or one-bend wire
    between them would clear every body, pin, caption, glyph, foreign label
    and foreign wire on the sheet. Count only: it overlaps the wire-vs-label
    work tracked elsewhere and says nothing about which is better.
``text_or_glyph_over_bus``
    A Reference / Value text, or a power glyph or its name, with a bus line or a
    bus entry drawn through it (#73, :func:`bus_ink.text_or_glyph_over_bus`).
``bus_entry_without_wire``
    A bus entry with no wire end on its free end (#73,
    :func:`bus_ink.entry_without_wire`). Both read 0 of 0 on a sheet with no bus.
``label_over_supply_name``
    A net label printed over the visible name of a power symbol, clear of its arrow
    (#1165, :mod:`label_over_supply_name`).

**Nothing here is a scorer kind.** The findings are not ``Violation`` objects,
are in no tier, and are never returned by ``score_schematic`` /
``corpus_render.diagnose`` — so the lever selector, ``refine_region``, the
legibility floors, the rescue ladder and every golden are untouched. The one
consumer is ``schematic_inspect.score_schematic_report(lens="eyeball")``, which
attaches the result under a separate ``composition`` key.

Why report-only: a human ballot found that readers did not see most of what a
legibility ruler scored, and a floor built on such a ruler had to ship OFF
(``experiments/authoring_ab_1792/RESULTS_SALIENCE_3584.md``). Hand-drawn
references are the control here: a detector that fires on them as often as on
emitted sheets measures a drawing convention, not a defect. The control is the
``hand_wired.kicad_sch`` fixtures only; a fixture's ``good_placement.kicad_sch``
is generated output (``scripts/composition_census.py`` labels each group). The
detectors stay report-only until a blind-judge round and a human ballot back a
tier for one of them; neither has been run.
"""
from __future__ import annotations

import itertools
import re
from pathlib import Path

from .bus_ink import entry_without_wire, text_or_glyph_over_bus
from .composition_sheet import (
    SNAP_MM,
    BBox,
    Part,
    Pin,
    Point,
    Sheet,
    band,
    build_sheet,
    gap,
    load_tree,
)
from .label_over_supply_name import label_over_supply_name

KINDS = ("caption_far_from_part", "decoupler_detached", "pullup_detached",
         "flow_reversed", "label_where_wire_fits", "text_or_glyph_over_bus",
         "bus_entry_without_wire", "label_over_supply_name")

#: A caption counts as misplaced when a foreign body / glyph is nearer than its
#: own body by at least this much: half the 2.54 mm grid, i.e. one caption
#: snap step. Below it the two distances are a tie a reader resolves by
#: alignment, which this rule does not model.
CAPTION_NEARER_MARGIN_MM = 1.27

#: Pin-tip to pin-tip distance beyond which an un-wired decoupler no longer
#: reads as sitting at the pin it decouples: five 2.54 mm grid steps. The
#: hand-authoring guide's "decap outboard of its pin, 10-15 mm clear" is the
#: body clearance; a cap drawn that way and WIRED is never counted.
DECOUPLER_REACH_MM = 12.7

#: Centre-to-centre (connector vs regulator) or pin-to-pin (output vs input)
#: displacement below which two things are "level": one grid step.
FLOW_TOL_MM = 2.54

#: A regulator, for ``flow_reversed``, has a ``power_in`` and a ``power_out`` pin
#: and no more pins than this. Without the cap every MCU with an internal LDO
#: and every PMIC or module is a "regulator" whose pin order says nothing about
#: the sheet's flow (4 of 4 hits on a set of human-drawn sheets were those).
REGULATOR_MAX_PINS = 8

#: ``label_where_wire_fits`` reads nets of at most this many pins on the sheet.
LABEL_NET_MAX_PINS = 3

#: A candidate wire must stay this far outside every part body.
BODY_CLEAR_MM = 0.5

#: Carried in every report: the MCP tool's docstring is already past the
#: client's cut, so the block has to explain itself.
NOTE = ("Report-only composition counts: in no tier, never part of lex or summary. "
        "Hand-drawn sheets trip these too (a decoupler bank on rail glyphs is a "
        "convention), so read each finding as a place to look, not a defect to "
        "drive to zero.")

_CAP = re.compile(r"^C\d")
_RES = re.compile(r"^R\d")
_IC = re.compile(r"^(U|IC)\d")
_CONNECTOR = re.compile(r"^(J|P|CN|X)\d")


def _dist(a: Point, b: Point) -> float:
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5


def _mid(a: Point, b: Point) -> list[float]:
    return [round((a[0] + b[0]) / 2.0, 2), round((a[1] + b[1]) / 2.0, 2)]


def _spec_parts(spec) -> dict[str, dict]:
    """``{ref: {"decouples", "role"}}`` from a spec dict (or a parsed spec)."""
    if spec is None:
        return {}
    parts = spec.get("parts", []) if isinstance(spec, dict) else getattr(spec, "parts", [])
    out = {}
    for p in parts or []:
        get = p.get if isinstance(p, dict) else (lambda k, _p=p: getattr(_p, k, None))
        if get("ref"):
            out[str(get("ref"))] = {"decouples": get("decouples"), "role": get("role")}
    return out


# ---------------------------------------------------------------- captions

def _caption_far(sheet: Sheet) -> tuple[list[dict], int]:
    out, examined = [], 0
    for part in sheet.parts.values():
        own_comps = {p.comp for p in part.pins}
        for cap in part.captions:
            examined += 1
            box = band(cap)
            own = min(gap(box, b.bbox) for b in part.bodies)
            near: tuple[float, str, str, str] | None = None
            for other in sheet.parts.values():
                if other.ref == part.ref:
                    continue
                for b in other.bodies:
                    cand = (gap(box, b.bbox), other.ref, "body", b.uuid)
                    near = cand if near is None or cand[0] < near[0] else near
            for g, comp in sheet.glyphs:
                if comp in own_comps:
                    continue            # the glyph on this part's own pin
                cand = (gap(box, g.bbox), g.name, "power glyph", g.uuid)
                near = cand if near is None or cand[0] < near[0] else near
            if near is None or own - near[0] < CAPTION_NEARER_MARGIN_MM - SNAP_MM:
                continue
            fld = cap.uuid.rsplit("/prop/", 1)[1]
            text = cap.name.split("] ", 1)[-1]
            out.append({
                "kind": "caption_far_from_part",
                "refs": [part.ref],
                "items": [cap.uuid, near[3]],
                "location": _mid(box[:2], box[2:]),
                "field": fld, "text": text,
                "own_gap_mm": round(own, 2), "foreign_gap_mm": round(near[0], 2),
                "foreign": near[1], "foreign_kind": near[2],
                "description": (f"{part.ref}'s {fld} '{text}' is {own:.1f} mm from "
                                f"{part.ref} and {near[0]:.1f} mm from {near[1]}'s "
                                f"{near[2]}" if near[2] == "body" else
                                f"{part.ref}'s {fld} '{text}' is {own:.1f} mm from "
                                f"{part.ref} and {near[0]:.1f} mm from a {near[1]} "
                                f"{near[2]} that is not on {part.ref}"),
            })
    return out, examined


# -------------------------------------------------------------- decouplers

def _inferred_decouplers(sheet: Sheet) -> list[tuple[Part, Pin, Pin]]:
    out = []
    for part in sheet.parts.values():
        if not _CAP.match(part.ref) or len(part.pins) != 2:
            continue
        a, b = part.pins
        for hot, cold in ((a, b), (b, a)):
            nh, nc = sheet.nets[hot.net], sheet.nets[cold.net]
            if not nc.is_ground or nh.is_ground or not nh.names:
                continue
            targets = [p for p in nh.pins if _IC.match(p.ref)
                       and len(sheet.parts[p.ref].pins) >= 3]
            if targets:
                out.append((part, hot, min(targets, key=lambda t: _dist(t.xy, hot.xy))))
            break
    return out


def _spec_decouplers(sheet: Sheet, declared: dict[str, dict]) -> list[tuple[Part, Pin, Pin]]:
    out = []
    for ref, row in declared.items():
        part, target = sheet.parts.get(ref), sheet.pin(str(row["decouples"]))
        if part is None or target is None:
            continue            # the cap or its target is on another sheet
        hot = next((p for p in part.pins if p.net == target.net), None)
        if hot is not None:
            out.append((part, hot, target))
    return out


def _decoupler_detached(sheet: Sheet, spec) -> tuple[list[dict], int, str]:
    declared = {r: row for r, row in _spec_parts(spec).items()
                if row["decouples"] and r in sheet.parts}
    source = "spec" if declared else "inferred"
    pairs = _spec_decouplers(sheet, declared) if declared else _inferred_decouplers(sheet)
    out = []
    for part, hot, target in pairs:
        d = _dist(hot.xy, target.xy)
        if hot.comp == target.comp or d <= DECOUPLER_REACH_MM + SNAP_MM:
            continue
        net = sheet.nets[hot.net].name
        out.append({
            "kind": "decoupler_detached",
            "refs": [part.ref, target.name],
            "items": [hot.uuid, target.uuid],
            "location": [round(hot.xy[0], 2), round(hot.xy[1], 2)],
            "target_location": [round(target.xy[0], 2), round(target.xy[1], 2)],
            "net": net, "distance_mm": round(d, 2), "source": source,
            "description": (f"{part.ref} decouples {target.name} ({source}) but its "
                            f"{net} pin is {d:.1f} mm away and joined to it by name "
                            "only, not by a wire"),
        })
    return out, len(pairs), source


# ----------------------------------------------------------------- pull-ups

def _pullup_detached(sheet: Sheet) -> tuple[list[dict], int]:
    out, examined = [], 0
    for part in sheet.parts.values():
        if not _RES.match(part.ref) or len(part.pins) != 2:
            continue
        a, b = part.pins
        for rail_pin, sig in ((a, b), (b, a)):
            rail, net = sheet.nets[rail_pin.net], sheet.nets[sig.net]
            if not rail.is_rail or net.is_rail or not net.label_names:
                continue
            examined += 1
            others = [p for p in net.pins if p.ref != part.ref]
            wired = [p for p in sheet.comp_pins(sig.comp) if p.ref != part.ref]
            if wired or not others:
                break
            near = min(others, key=lambda p: _dist(p.xy, sig.xy))
            d = _dist(near.xy, sig.xy)
            pull = "down" if rail.is_ground else "up"
            out.append({
                "kind": "pullup_detached",
                "refs": [part.ref, near.name],
                "items": [sig.uuid, near.uuid],
                "location": [round(sig.xy[0], 2), round(sig.xy[1], 2)],
                "net": net.name, "rail": rail.name, "pull": pull,
                "nearest_pin_mm": round(d, 2),
                "description": (f"{part.ref} pulls {net.name} {pull} to {rail.name} but "
                                f"reaches {net.name} by label only; the nearest pin on "
                                f"it, {near.name}, is {d:.1f} mm away"),
            })
            break
    return out, examined


# --------------------------------------------------------------------- flow

def _regulators(sheet: Sheet) -> list[Part]:
    return [p for p in sheet.parts.values()
            if len(p.pins) <= REGULATOR_MAX_PINS
            and any(x.etype == "power_in" for x in p.pins)
            and any(x.etype == "power_out" for x in p.pins)]


def _flow_reversed(sheet: Sheet, spec) -> tuple[list[dict], int]:
    roles = {r: row["role"] for r, row in _spec_parts(spec).items()}
    regs = _regulators(sheet)
    out, examined = [], 0
    for reg in regs:
        ins = [p for p in reg.pins if p.etype == "power_in"
               and not sheet.nets[p.net].is_ground]
        outs = [p for p in reg.pins if p.etype == "power_out"]
        examined += 1
        pair = next(((i, o) for o in outs for i in ins
                     if i.net != o.net and o.xy[0] < i.xy[0] - FLOW_TOL_MM), None)
        if pair is not None:
            i, o = pair
            out.append({
                "kind": "flow_reversed", "how": "output_left_of_input",
                "refs": [reg.ref, o.name, i.name], "items": [o.uuid, i.uuid],
                "location": _mid(i.xy, o.xy),
                "description": (f"{reg.ref}'s output pin {o.name} is drawn "
                                f"{i.xy[0] - o.xy[0]:.1f} mm left of its input {i.name}"),
            })
        in_nets = {p.net for p in ins}
        for src in sheet.parts.values():
            is_conn = (roles[src.ref] == "connector" if roles.get(src.ref)
                       else bool(_CONNECTOR.match(src.ref)))
            if not is_conn or src.ref == reg.ref:
                continue
            feed = next((p for p in src.pins if p.net in in_nets), None)
            if feed is None:
                continue
            examined += 1
            dx = src.centre[0] - reg.centre[0]
            dy = src.centre[1] - reg.centre[1]
            how = ("right_of" if abs(dx) >= abs(dy) else "below")
            lead = dx if how == "right_of" else dy
            if lead <= FLOW_TOL_MM:
                continue
            out.append({
                "kind": "flow_reversed", "how": how,
                "refs": [src.ref, reg.ref],
                "items": [src.bodies[0].uuid, reg.bodies[0].uuid],
                "location": [round(src.centre[0], 2), round(src.centre[1], 2)],
                "net": sheet.nets[feed.net].name,
                "dx_mm": round(dx, 2), "dy_mm": round(dy, 2),
                "description": (f"{src.ref} feeds {reg.ref}'s input "
                                f"({sheet.nets[feed.net].name}) from {lead:.1f} mm "
                                f"{how.replace('_', ' ')} it"),
            })
    return out, examined


# ------------------------------------------------------ label where wire fits

def _grow(b: BBox, by: float) -> BBox:
    return (b[0] - by, b[1] - by, b[2] + by, b[3] + by)


def _seg_hits(a: Point, b: Point, rect: BBox, ends: tuple[Point, Point]) -> bool:
    """Does axis-aligned segment ``a-b`` touch ``rect``? Touching it in a single
    point that is one of the path's own end pins does not count."""
    ix0, ix1 = max(min(a[0], b[0]), rect[0]), min(max(a[0], b[0]), rect[2])
    iy0, iy1 = max(min(a[1], b[1]), rect[1]), min(max(a[1], b[1]), rect[3])
    if ix0 > ix1 + SNAP_MM or iy0 > iy1 + SNAP_MM:
        return False
    if ix1 - ix0 <= SNAP_MM and iy1 - iy0 <= SNAP_MM:
        return not any(abs(ix0 - e[0]) <= 2 * SNAP_MM and abs(iy0 - e[1]) <= 2 * SNAP_MM
                       for e in ends)
    return True


def _pin_line(p: Pin) -> BBox:
    b = p.body or (p.xy[0], p.xy[1], p.xy[0], p.xy[1])
    foot = (min(max(p.xy[0], b[0]), b[2]), min(max(p.xy[1], b[1]), b[3]))
    return (min(p.xy[0], foot[0]), min(p.xy[1], foot[1]),
            max(p.xy[0], foot[0]), max(p.xy[1], foot[1]))


def _blockers(sheet: Sheet, net_idx: int) -> list[BBox]:
    """Everything a new wire on net ``net_idx`` must not touch."""
    net = sheet.nets[net_idx]
    out: list[BBox] = []
    for part in sheet.parts.values():
        out.extend(_grow(b.bbox, BODY_CLEAR_MM) for b in part.bodies)
        out.extend(band(c) for c in part.captions)
        for p in part.pins:
            out.append(_pin_line(p))
            if p.net != net_idx:
                out.append((p.xy[0], p.xy[1], p.xy[0], p.xy[1]))
    out.extend(g.bbox for g, comp in sheet.glyphs if comp not in net.comps)
    out.extend(lab.bbox for lab, comp in sheet.labels if comp not in net.comps)
    out.extend((min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
               for a, b, comp in sheet.wires if comp not in net.comps)
    return out


def _free_path(a: Point, b: Point, blockers: list[BBox]) -> tuple[str, list[Point]] | None:
    straight = abs(a[0] - b[0]) <= SNAP_MM or abs(a[1] - b[1]) <= SNAP_MM
    routes = [[a, b]] if straight else [[a, (a[0], b[1]), b], [a, (b[0], a[1]), b]]
    for pts in routes:
        if not any(_seg_hits(p, q, r, (a, b))
                   for p, q in itertools.pairwise(pts) for r in blockers):
            return ("straight" if straight else "one_bend"), pts
    return None


def _label_where_wire_fits(sheet: Sheet) -> tuple[list[dict], int]:
    out, examined = [], 0
    for idx, net in enumerate(sheet.nets):
        if (net.is_rail or not net.label_names
                or not 2 <= len(net.pins) <= LABEL_NET_MAX_PINS
                or len({p.comp for p in net.pins}) < 2):
            continue
        examined += 1
        blockers = _blockers(sheet, idx)
        pairs = sorted(((p, q) for i, p in enumerate(net.pins) for q in net.pins[i + 1:]
                        if p.comp != q.comp and p.ref != q.ref),
                       key=lambda pq: _dist(pq[0].xy, pq[1].xy))
        for p, q in pairs:
            found = _free_path(p.xy, q.xy, blockers)
            if found is None:
                continue
            shape, pts = found
            length = sum(_dist(u, v) for u, v in itertools.pairwise(pts))
            out.append({
                "kind": "label_where_wire_fits",
                "refs": [p.name, q.name], "items": [p.uuid, q.uuid],
                "location": _mid(pts[len(pts) // 2 - 1], pts[len(pts) // 2]),
                "net": net.name, "path": shape, "length_mm": round(length, 2),
                "description": (f"{net.name} joins {p.name} and {q.name} by label; a "
                                f"{shape.replace('_', '-')} wire of {length:.1f} mm "
                                "between them is free"),
            })
            break
    return out, examined


# ----------------------------------------------------------------- the report

def composition_of_sheet(sheet: Sheet, spec=None) -> dict:
    captions, n_cap = _caption_far(sheet)
    decouplers, n_dec, source = _decoupler_detached(sheet, spec)
    pulls, n_pull = _pullup_detached(sheet)
    flow, n_flow = _flow_reversed(sheet, spec)
    labels, n_lab = _label_where_wire_fits(sheet)
    over_bus, n_over = text_or_glyph_over_bus(sheet.pool, sheet.glyph_names, sheet.hidden_fields)
    bare, n_entry = entry_without_wire(sheet.pool, sheet.wires)
    over_name, n_name = label_over_supply_name(sheet.pool, sheet.glyph_names)
    findings = captions + decouplers + pulls + flow + labels + over_bus + bare + over_name
    counts = {k: sum(1 for f in findings if f["kind"] == k) for k in KINDS}
    return {
        "report_only": True,
        "note": NOTE,
        "counts": counts,
        "total": len(findings),
        # the denominators: what each detector had to look at on this sheet
        "examined": {"caption_far_from_part": n_cap, "decoupler_detached": n_dec,
                     "pullup_detached": n_pull, "flow_reversed": n_flow,
                     "label_where_wire_fits": n_lab, "text_or_glyph_over_bus": n_over,
                     "bus_entry_without_wire": n_entry,
                     "label_over_supply_name": n_name},
        "decoupler_source": source,
        "tolerances_mm": {"caption_nearer_margin": CAPTION_NEARER_MARGIN_MM,
                          "decoupler_reach": DECOUPLER_REACH_MM,
                          "flow": FLOW_TOL_MM, "body_clear": BODY_CLEAR_MM,
                          "snap": SNAP_MM},
        "label_net_max_pins": LABEL_NET_MAX_PINS,
        "regulator_max_pins": REGULATOR_MAX_PINS,
        "findings": findings,
    }


def composition_report(sch_path: Path | str, spec=None) -> dict:
    """The composition report of one ``.kicad_sch`` (or canonical golden).

    ``spec`` (the circuit dict) is optional: with it, decouplers are the parts
    that declare ``decouples`` and connectors are the parts whose ``role`` says
    so; without it both are inferred from reference prefixes and nets, and the
    report's ``decoupler_source`` says which was used.
    """
    return composition_of_sheet(build_sheet(load_tree(sch_path)), spec)

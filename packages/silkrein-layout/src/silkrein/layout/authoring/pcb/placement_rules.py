"""#370 — intent rules on a placement PLAN: poses and a spec, no board file.

``check_placement`` grades an emitted ``.kicad_pcb`` for legality. This grades
the step before it: the parsed circuit with every part's pose set
(:func:`placement_plan.plan_placement`), against what the SPEC says the
placement is for. Each rule returns located rows — refs, a distance in mm, the
bound it was held to — and a severity:

* ``stacked`` (error) — two parts on one point, one side;
* ``collisions`` (error) / ``spacing`` (warning) — pairs whose spacing
  envelopes overlap, split the way the placer's own verdict splits them: a
  pair KiCad DRC would report (drawn courtyards overlap, pads short or sit
  inside the clearance rule) is a collision, a pair with only its margins
  overlapping is spacing;
* ``mounting_holes`` (error) — a part on a mounting hole of the board, nearer to
  it than the board's clearance of a hole, or in its keep-out (a plan made from
  a ``placement`` block only, #1207);
* ``keepouts`` (error) — a part whose drawn courtyard is in a rule area that bars
  footprints on its side, as KiCad's DRC has it: of the board (``board.keepouts``),
  of another part, or round a mounting hole where there is no rule for those;
* ``off_outline`` (error for a pad, warning for a courtyard) — parts past a
  REQUESTED outline;
* ``constraints`` (error) — a ``.constraints.json`` pose, edge or region the
  plan does not honour;
* ``decoupler_far`` (warning) — a declared ``decouples`` cap past the far bound
  (an undeclared bypass cap is measured to its rail's nearest IC pin and
  listed, not judged);
* ``crystal_far`` (warning) — a crystal past :data:`CRYSTAL_FAR_MM` from the
  IC pin it oscillates (through one series resistor too);
* ``companion_far`` (warning) — a crystal load cap or a reset / enable cap
  past :data:`COMPANION_FAR_MM` from the pad it serves;
* ``edge_connector`` (warning) — a part the spec puts on an edge that is not
  there; every other connector is listed with its gap, unjudged;
* ``keep_together`` (warning) — a ``placement_prefs.keep_together`` group with
  a member farther than :data:`KEEP_TOGETHER_MM` from every other member.

But for ``keepouts`` the verdict is the PLACER's (spacing envelope: pads + drawn courtyard, grown
0.25 mm a side), stricter than KiCad's drawn courtyard. ``check_placement`` on
the emitted board stays the authority on legality.
"""
from __future__ import annotations

import math

from . import footprint_geom as geom
from .decap_distance import DECOUPLER_FAR_MM, decoupler_distance_rows
from .emit_geom import _effective_pose
from .keepout_field import KeepoutField
from .stacked_guard import find_stacks, touching

#: a crystal's longer pad-to-pin leg past this is a warning. Calibrated on the
#: SR-1792 A/B corpus (#370): 31 agent placements of a 3225 crystal at a QFN
#: measure 8.1-11.4 mm (one outlier 17.6); the default placer leaves it at
#: 15.6 / 16.7 mm on the two boards whose XOUT goes through a series resistor.
#: At 8 mm the rule flagged 20 of those 31 agent boards, which is noise.
CRYSTAL_FAR_MM = 12.0
#: a load / reset cap pad past this from the pad it serves is a warning.
COMPANION_FAR_MM = 5.0
#: a declared edge part whose courtyard is past this from its edge is a warning.
EDGE_GAP_MM = 1.5
#: a ``keep_together`` member this far from every other member is a warning.
KEEP_TOGETHER_MM = 5.0
_MAX_ROWS = 40
#: pairs whose envelopes come this close are judged for a KiCad collision
_NEAR_MM = 0.05
_POSE_TOL_MM = 1e-3


def _r(v: float) -> float:
    return round(float(v), 3)


def _unique(parts) -> list:
    seen: set[str] = set()
    out = []
    for p in parts:
        if p.ref not in seen:
            seen.add(p.ref)
            out.append(p)
    return out


def _poses(parts) -> tuple[dict, dict]:
    positions, rotations = {}, {}
    for p in parts:
        x, y, rot = _effective_pose(p)
        positions[p.ref], rotations[p.ref] = (x, y), rot
    return positions, rotations


def _rect(part, positions, rotations):
    try:
        return geom.courtyard_rect_world(part, at=positions[part.ref],
                                         rot_deg=rotations[part.ref])
    except Exception:            # a footprint the catalog cannot resolve
        return None


def _gap(a, b) -> float:
    """Gap between two rects (0 when they touch or overlap)."""
    dx = max(a[0] - b[2], b[0] - a[2], 0.0)
    dy = max(a[1] - b[3], b[1] - a[3], 0.0)
    return math.hypot(dx, dy)


def _rule(severity: str, rows: list, **extra) -> dict:
    out = {"severity": severity, "count": len(rows), "rows": rows[:_MAX_ROWS], **extra}
    if len(rows) > _MAX_ROWS:
        out["truncated"] = len(rows)
    return out


# ------------------------------------------------------------------ legality
def _overlaps(parts, nets, positions, rotations, clearance, shapes=None):
    """``(collisions, spacing)`` rows. Candidates are every same-side pair whose
    spacing envelopes overlap OR come within :data:`_NEAR_MM`: the placer's score
    lists a pair only past an AREA floor, and KiCad reports a courtyard overlap
    from 0.01 mm of depth — two 0603 courtyards meeting at a corner are a DRC
    error with an overlap area of 1e-4 mm² (#370, measured on an agent board)."""
    from .board_score import OVERLAP_EPS_MM2
    from .outline_fit import placement_collisions
    from .stepped_shape import overlap_area, pieces_world
    rects = {p.ref: _rect(p, positions, rotations) for p in parts}
    back = {p.ref for p in parts if str(getattr(p, "layer", "")).startswith("B.")}
    refs = [p.ref for p in parts if rects[p.ref] is not None]
    pieces = {p.ref: pieces_world(p, positions[p.ref], rotations[p.ref])     # #1152
              for p in parts if rects[p.ref] is not None}
    pairs, area = [], {}
    for i, a in enumerate(refs):
        for b in refs[i + 1:]:
            if (a in back) != (b in back) or _gap(rects[a], rects[b]) > _NEAR_MM:
                continue
            pairs.append((a, b))
            area[(a, b)] = overlap_area(rects[a], pieces[a], rects[b], pieces[b])
    found = placement_collisions(parts, nets, pairs, clearance, drawn=shapes is None)
    if shapes is not None:      # #162: what the build judges, and nothing else
        found = shapes.collisions(shapes.met, found)
        found = [h for h in found if all(rects[r] is not None for r in h["refs"])]
        pairs = [tuple(h["refs"]) for h in found]
        area = {p: geom.aabb_overlap_area(*(rects[r] for r in p)) for p in pairs}
    hits = {frozenset(h["refs"]): h for h in found}
    collisions, spacing = [], []
    for a, b in pairs:
        hit = hits.get(frozenset((a, b)))
        row = {"refs": [a, b], "envelope_overlap_mm2": _r(area[(a, b)])}
        if hit is not None:
            row["kicad"] = hit.get("kind")
            for k in ("gap_mm", "clearance_mm", "pads"):
                if hit.get(k) is not None:
                    row[k] = hit[k]
            collisions.append(row)
        elif area[(a, b)] > OVERLAP_EPS_MM2:
            spacing.append(row)
    return collisions, spacing


def _in_keepouts(circuit, parts, positions, rotations, holes) -> list[dict]:
    """The parts whose courtyard is in a rule area that bars footprints, as rows of
    :meth:`.KeepoutField.intrusions`; ``holes``: mounting holes whose keep-out is one."""
    areas = KeepoutField(parts, circuit.board).rule_areas(holes)
    if not areas:
        return []
    from .floorplan.verdict import Courtyards
    known = {p.ref: p for p in parts if _rect(p, positions, rotations) is not None}
    drawn = Courtyards(known.values(), positions, rotations)
    return areas.intrusions(known, positions, rotations, shapes=drawn)


def _off_outline(parts, outline_bbox, outline_polygon, cutouts=(),
                 shapes=None) -> tuple[list, list]:
    from .outline_fit import check_outline_fit
    fit = check_outline_fit(parts, outline_bbox, outline_polygon, cutouts, shapes)
    errors, warns = [], []
    for row in fit.get("parts") or []:
        keep = {k: row[k] for k in ("ref", "finding", "pads_off_board", "pads_over_edge",
                                    "pad_overhang_mm", "courtyard_overhang_mm", "sides")
                if row.get(k) not in (None, [], {})}
        (warns if row.get("finding") == "courtyard_over_edge" else errors).append(keep)
    return errors, warns


# --------------------------------------------------------------- constraints
def _constraint_rows(parts, positions, rotations, constraints, outline_bbox) -> list:
    rows = []
    by_ref = {p.ref: p for p in parts}
    for ref, c in sorted((getattr(constraints, "fixed", None) or {}).items()):
        part = by_ref.get(ref)
        if part is None:
            rows.append({"ref": ref, "finding": "unknown_ref"})
            continue
        x, y = positions[ref]
        if c.x_mm is not None and c.y_mm is not None and getattr(c, "lock", True):
            off = math.hypot(x - c.x_mm, y - c.y_mm)
            if off > max(float(c.xy_tolerance_mm or 0.0), _POSE_TOL_MM):
                rows.append({"ref": ref, "finding": "pose_not_kept", "off_mm": _r(off),
                             "asked": [c.x_mm, c.y_mm], "got": [_r(x), _r(y)]})
        if c.rotation_deg is not None and getattr(c, "lock", True) and c.x_mm is not None:
            d = abs(((rotations[ref] - c.rotation_deg) + 180.0) % 360.0 - 180.0)
            if d > max(float(c.rot_tolerance_deg or 0.0), 1e-3):
                rows.append({"ref": ref, "finding": "rotation_not_kept",
                             "asked": c.rotation_deg, "got": _r(rotations[ref])})
        rect = _rect(part, positions, rotations)
        if rect is None:
            continue
        if c.region is not None:
            x0, y0, x1, y1 = c.region
            if rect[0] < x0 or rect[1] < y0 or rect[2] > x1 or rect[3] > y1:
                rows.append({"ref": ref, "finding": "outside_region",
                             "region": list(c.region), "courtyard": [_r(v) for v in rect]})
        if c.edge and getattr(c, "lock", True) and outline_bbox is not None:
            gap = _edge_gaps(rect, outline_bbox)[c.edge]
            if gap > EDGE_GAP_MM:
                rows.append({"ref": ref, "finding": "off_edge", "edge": c.edge,
                             "gap_mm": _r(gap)})
    return rows


# -------------------------------------------------------------- intent rules
def _decouplers(parts, nets, positions, rotations) -> tuple[list, list]:
    """``(far, measured)``. A cap with a ``decouples`` target is measured to it.
    An undeclared bypass-shaped cap (``inferred: true``) is measured to the
    NEAREST IC pin on its rail, whichever IC that is, and never warns.

    Not to the pin the placer's inference would assign it: that assignment is a
    round-robin over the rail's pins, right for the placer (it then puts the cap
    there) and arbitrary for a placement somebody else made. Measured against
    it, 43 legal agent boards read 2x farther than the placer's own (#370).
    ``constraints`` is not consulted either: the inference skips a user-fixed
    cap because it may not move it, and a hand placement pins every part."""
    from .decap_infer import infer_decouples
    from .placer_anchor_geom import _is_ground_net
    try:
        inferred = infer_decouples(parts, nets, None)
    except Exception:            # inference reads the symbol catalog; never fatal here
        inferred = {}
    rows = decoupler_distance_rows(parts, positions, rotations, nets)
    measured = [{"ref": ref, **row, "inferred": False} for ref, row in sorted(rows.items())]
    by_ref = {p.ref: p for p in parts}
    net_of = {(str(r), str(pd)): n.name for n in nets for r, pd in n.nodes}
    on_net: dict[str, list[tuple[str, str]]] = {}
    for n in nets:
        on_net[n.name] = [(str(r), str(pd)) for r, pd in n.nodes if str(r).startswith("U")]
    pads_cache: dict[str, dict | None] = {}

    def pads(ref):
        if ref not in pads_cache:
            pads_cache[ref] = _pad_xy(by_ref[ref], positions, rotations) if ref in by_ref else None
        return pads_cache[ref]

    for ref in sorted(inferred):
        if ref in rows or not pads(ref):
            continue
        best = None
        for pad, xy in pads(ref).items():
            net = net_of.get((ref, str(pad)))
            if net is None or _is_ground_net(net):
                continue
            for ic, ic_pad in on_net.get(net, ()):
                ic_pads = pads(ic)
                if ic_pads and ic_pad in ic_pads:
                    d = math.dist(xy, ic_pads[ic_pad])
                    if best is None or d < best[0]:
                        best = (d, f"{ic}.{ic_pad}", str(pad))
        if best is not None:
            measured.append({"ref": ref, "to": best[1], "distance_mm": _r(best[0]),
                             "cap_pad": best[2],
                             "layer": str(getattr(by_ref[ref], "layer", "F.Cu")),
                             "inferred": True})
    for row in measured:
        row["bound_mm"] = DECOUPLER_FAR_MM
    # Only a DECLARED cap past the bound warns. For the undeclared ones the 3 mm
    # bound does not separate placements: all 43 legal agent boards of the
    # corpus have most of theirs past it (median of medians 3.1-9.0 mm against
    # the placer's 3.9-4.2), so they are listed in ``measured`` and not judged.
    far = [r for r in measured if not r["inferred"] and r["distance_mm"] > DECOUPLER_FAR_MM]
    return far, measured


def _pad_xy(part, positions, rotations):
    try:
        return geom.pad_world_positions(part, at=positions[part.ref],
                                        rot_deg=rotations[part.ref])
    except Exception:
        return None


def _crystal_legs(parts, nets) -> dict[str, list[tuple[str, str, str, str | None]]]:
    """``{Y_ref: [(y_pad, ic_ref, ic_pad, via)]}`` — for each signal pad of a
    crystal, the IC pin on its net; or, when the net reaches no IC, the pin one
    two-pin series part away (``via`` names it: the damping resistor on XOUT).
    Wider than :func:`crystal_seat.infer_crystal_anchors`, which seats only a
    crystal wired straight to both pins."""
    from .placer_anchor_geom import _is_ground_net
    by_net = {n.name: n for n in nets}
    nodes: dict[str, list[tuple[str, str]]] = {}
    for n in nets:
        for r, pd in n.nodes:
            nodes.setdefault(str(r), []).append((str(pd), n.name))

    def ics(net_name):
        return sorted((str(r), str(pd)) for r, pd in by_net[net_name].nodes
                      if str(r).startswith("U"))

    out: dict[str, list] = {}
    for p in parts:
        if not p.ref.startswith("Y"):
            continue
        legs = []
        for pad, net in nodes.get(p.ref, []):
            if _is_ground_net(net):
                continue
            direct = ics(net)
            if direct:
                legs.append((pad, *direct[0], None))
                continue
            for node, _pd in by_net[net].nodes:
                r = str(node)
                mine = nodes.get(r, [])
                if r == p.ref or len(mine) != 2 or not r.startswith(("R", "FB", "L")):
                    continue
                far = [nm for _p, nm in mine if nm != net and not _is_ground_net(nm)]
                hit = ics(far[0]) if far else []
                if hit:
                    legs.append((pad, *hit[0], r))
                    break
        if legs:
            out[p.ref] = legs
    return out


def _crystals(parts, nets, positions, rotations) -> tuple[list, list]:
    """``(far, measured)`` — each crystal's longest pad-to-IC-pin leg."""
    by_ref = {p.ref: p for p in parts}
    far, measured = [], []
    for ref, legs in sorted(_crystal_legs(parts, nets).items()):
        y_pads = _pad_xy(by_ref[ref], positions, rotations)
        dists = []
        for y_pad, ic, ic_pad, via in legs:
            ic_pads = _pad_xy(by_ref[ic], positions, rotations) if ic in by_ref else None
            if y_pads and ic_pads and y_pad in y_pads and ic_pad in ic_pads:
                dists.append((math.dist(y_pads[y_pad], ic_pads[ic_pad]), ic, ic_pad, via))
        if not dists:
            continue
        d, ic, ic_pad, via = max(dists)
        row = {"ref": ref, "to": f"{ic}.{ic_pad}", "distance_mm": _r(d),
               "legs": len(dists), "bound_mm": CRYSTAL_FAR_MM}
        if via:
            row["via"] = via
        measured.append(row)
        if d > CRYSTAL_FAR_MM:
            far.append(row)
    return far, measured


def _companions(parts, nets, positions, rotations) -> tuple[list, list]:
    from .companion_infer import companion_report, infer_companion_anchors
    inferred = infer_companion_anchors(parts, nets, None)
    far, measured = [], []
    for ref, row in companion_report(inferred, parts, positions, rotations, nets).items():
        if row.get("distance_mm") is None:
            continue
        out = {"ref": ref, **row, "bound_mm": COMPANION_FAR_MM}
        measured.append(out)
        if row["distance_mm"] > COMPANION_FAR_MM:
            far.append(out)
    return far, measured


def _edge_gaps(rect, outline_bbox) -> dict[str, float]:
    x0, y0, x1, y1 = outline_bbox
    return {"left": rect[0] - min(x0, x1), "right": max(x0, x1) - rect[2],
            "top": rect[1] - min(y0, y1), "bottom": max(y0, y1) - rect[3]}


def _is_connector(part) -> bool:
    role = str(getattr(part, "role", "") or "")
    return role in ("connector", "edge_connector") or part.ref.startswith("J")


def _edges(circuit, parts, positions, rotations, outline_bbox) -> tuple[list, list]:
    """``(off_edge, connectors)`` — declared edge parts off their edge, and
    every connector's gap to its nearest edge (listed, not judged)."""
    prefs = getattr(circuit, "placement_prefs", None)
    listed = set(getattr(prefs, "edge_connectors", None) or ())
    off, conns = [], []
    for p in parts:
        declared = getattr(p, "edge", None) or (
            "any" if p.ref in listed or getattr(p, "role", None) == "edge_connector" else None)
        if not declared and not _is_connector(p):
            continue
        rect = _rect(p, positions, rotations)
        if rect is None:
            continue
        gaps = _edge_gaps(rect, outline_bbox)
        nearest = min(gaps, key=gaps.get)
        row = {"ref": p.ref, "nearest_edge": nearest, "gap_mm": _r(max(gaps[nearest], 0.0)),
               "declared": declared}
        conns.append(row)
        want = gaps[nearest] if declared in (None, "any") else gaps[declared]
        if declared and want > EDGE_GAP_MM:
            off.append({"ref": p.ref, "edge": declared, "gap_mm": _r(want),
                        "bound_mm": EDGE_GAP_MM})
    return off, conns


def _keep_together(circuit, parts, positions, rotations) -> list:
    prefs = getattr(circuit, "placement_prefs", None)
    by_ref = {p.ref: p for p in parts}
    rows = []
    for group in getattr(prefs, "keep_together", None) or ():
        rects = {r: _rect(by_ref[r], positions, rotations) for r in group if r in by_ref}
        rects = {r: v for r, v in rects.items() if v is not None}
        for ref, rect in rects.items():
            others = [_gap(rect, o) for r, o in rects.items() if r != ref]
            if others and min(others) > KEEP_TOGETHER_MM:
                rows.append({"ref": ref, "group": list(group), "gap_mm": _r(min(others)),
                             "bound_mm": KEEP_TOGETHER_MM})
    return rows


# ---------------------------------------------------------------- the checker
def check_plan_rules(circuit, *, outline_bbox, outline_polygon=None,
                     outline_requested: bool = False, constraints=None,
                     clearance=None, shapes=None) -> dict:
    """Every rule in the module docstring on ``circuit`` (a parsed, pin-bound
    :class:`CircuitSpec` whose parts carry their board poses).

    Returns ``{ok, errors, warnings, verdict_basis, rules: {name: {severity,
    count, rows}}, measured: {crystals, companions, connectors}}``. ``ok`` is
    ``errors == 0``. ``measured`` lists what was measured and passed too, so a
    rule that found nothing can be told from a rule that had nothing to look at.
    ``shapes`` as in :func:`.board_score.score_board`.
    """
    parts = _unique(circuit.parts)
    nets = list(circuit.nets)
    positions, rotations = _poses(parts)
    rules: dict[str, dict] = {}
    stacks = [{"refs": g, "at": [_r(v) for v in positions[g[0]]]}
              for g in touching(find_stacks(parts), shapes)]
    rules["stacked"] = _rule("error", stacks)
    collisions, spacing = _overlaps(parts, nets, positions, rotations, clearance, shapes)
    rules["collisions"] = _rule("error", collisions)
    rules["spacing"] = _rule("warning", spacing)
    if shapes is not None:
        rules["mounting_holes"] = _rule("error", shapes.at_holes())
    # the keep-out of a hole is in the rule above, where there is one
    holes = getattr(circuit.board, "mounting_holes", None) or () if shapes is None else ()
    rules["keepouts"] = _rule("error", _in_keepouts(circuit, parts, positions, rotations, holes))
    if outline_requested:
        off_err, off_warn = _off_outline(
            parts, outline_bbox, outline_polygon,
            [c.polygon for c in getattr(circuit.board, "cutouts", None) or ()], shapes)
        rules["off_outline"] = _rule("error", off_err)
        rules["courtyard_over_edge"] = _rule("warning", off_warn)
    rules["constraints"] = _rule("error", _constraint_rows(
        parts, positions, rotations, constraints, outline_bbox))
    decap_far, decaps = _decouplers(parts, nets, positions, rotations)
    rules["decoupler_far"] = _rule("warning", decap_far, bound_mm=DECOUPLER_FAR_MM)
    xtal_far, xtal = _crystals(parts, nets, positions, rotations)
    rules["crystal_far"] = _rule("warning", xtal_far, bound_mm=CRYSTAL_FAR_MM)
    comp_far, comp = _companions(parts, nets, positions, rotations)
    rules["companion_far"] = _rule("warning", comp_far, bound_mm=COMPANION_FAR_MM)
    off_edge, conns = _edges(circuit, parts, positions, rotations, outline_bbox)
    rules["edge_connector"] = _rule("warning", off_edge, bound_mm=EDGE_GAP_MM)
    rules["keep_together"] = _rule("warning", _keep_together(
        circuit, parts, positions, rotations), bound_mm=KEEP_TOGETHER_MM)
    errors = sum(r["count"] for r in rules.values() if r["severity"] == "error")
    warnings = sum(r["count"] for r in rules.values() if r["severity"] == "warning")
    return {"ok": errors == 0, "errors": errors, "warnings": warnings,
            "verdict_basis": ("placer spacing envelope (pads + drawn courtyard + 0.25 mm); "
                              if shapes is None else "courtyards, holes and copper as drawn; ")
                             + "keepouts: drawn courtyards; "
                             + "check_placement on the emitted board is the legality authority",
            "rules": rules,
            "measured": {"decouplers": decaps, "crystals": xtal, "companions": comp,
                         "connectors": conns}}

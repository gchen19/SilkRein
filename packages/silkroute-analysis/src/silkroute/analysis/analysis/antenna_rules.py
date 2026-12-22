"""Issue SR-583 slice C — antenna keepout rules, + SR-745 reference substrate.

Every other RF rule in this package asks whether copper is *continuous*. These
ask the opposite, and that is why they cannot reuse
:func:`~.pdn.analyze_reference_plane_continuity`: for an ordinary net a missing
reference plane is the defect, and for an antenna it is **the feature**. An
inverted-F's ground plane is not background — it is the counterpoise, and its
edge position is part of the resonant structure. Copper where the antenna needs
air does not degrade the antenna, it deletes it.

Three rules, each pinned to a defect that actually shipped on
``experiments/asset_tag_ble_2026-07-25`` and was found only by field-solving it
(``design/pcb_antenna_verification_2026-07-28.md``, issues SR-651/SR-662/SR-664):

* **C1 ``antenna_keepout_declared``** — a rule area barring ``copperpour``
  covers the radiator on **every** copper layer. Without one the ground pour
  fills straight over and under the antenna. ⚠ This is *not* inferable from
  pour outlines: a pour's outline spans the whole board whether or not a rule
  area stops its copper, so "is the antenna inside a pour outline" answers yes
  on a perfectly good board and is useless. The rule area is the only record.
* **C2 ``antenna_keepout_matches_footprint``** — the drawn rule area covers the
  footprint's **own** recommended keepout, which vendors ship on ``Dwgs.User``.
  MEASURED: the asset tag's hand-written rectangle was **5.05 mm too far in −y
  and 1.45 mm short in +x** against the outline TI ships inside
  ``RF_Antenna:Texas_SWRA117D_2.4GHz_Left``. Nothing in the repo read that
  outline, so the deviation was invisible; the antenna resonated 14 % high.
* **C3 ``antenna_keepout_clear``** — no foreign copper actually inside the
  keepout: tracks, vias, pads, or another footprint's graphics. This is the
  "a later routing or pour pass destroyed it" check, and it is separate from C1
  because a board can declare a perfect keepout and then route through it.

**Why a footprint reference, not a net.** The radiator carries **no net** — it
is one continuous ``fp_poly`` from the feed pad to the shorting pad, so
attributing it by pad overlap would report the antenna as a feed-to-ground
short (SR-651). Net-based selection cannot see it at all. These rules take
``antenna_ref`` (the footprint designator) and read its copper graphics + pads.

**Honest limit, inherited and unfixed:** a pour is still read as its *outline*,
not its ``filled_polygon``. For C3 that only matters for the pour term, which
is why C3 reports pour intrusions separately from hard copper (tracks / vias /
pads / graphics) — the latter are exact, the former is an upper bound.

Issue SR-745 adds the fourth rule, which slice C could not write:

* **D1 ``antenna_reference_substrate``** — the board's stackup against the
  substrate the footprint was **drawn for**. Slice C's own closeout named this
  as the gap: ``descr`` is a URL and ``tags`` is ``"PCB antenna"``, so "you are
  using this antenna on a 0.51 mm stack; it was drawn for 1.14 mm" was not a
  check anybody could write. :mod:`~.antenna_substrate` supplies the missing
  half — a footprint-property convention, a parser, and a seeded table for the
  antennas we actually use. Unlike C1–C3 this rule has a fourth status,
  ``unverified``: an antenna whose reference substrate is unrecorded is not a
  pass, and it is not a defect in the board either.
"""
from __future__ import annotations

import math
from itertools import pairwise
from pathlib import Path

from silkroute.core import sexpr
from silkroute.core.analysis.pdn_parse import pad_rect_of

from .antenna_substrate import (
    SEED_PATH,
    board_substrate,
    resolve_reference_substrate,
)
from .pdn import (
    _parse_graphic_polys,
    _parse_pcb,
    _point_in_poly,
)

__all__ = [
    "ANTENNA_CITATIONS",
    "ANTENNA_RULES",
    "antenna_keepout_report",
    "antenna_substrate_report",
]

ANTENNA_CITATIONS = {
    "antenna_keepout_declared":
        "asset-tag field verification: a ground pour drawn over the radiator "
        "left the antenna 14 % high (2.787 GHz vs 2.45), 75 % of offered "
        "power reflected (design/pcb_antenna_verification_2026-07-28.md)",
    "antenna_keepout_matches_footprint":
        "SWRA117D 4.3: 'small changes of the antenna dimensions may have "
        "large impact on the performance'; the footprint ships its "
        "recommended keepout on Dwgs.User and nothing read it (slice C)",
    "antenna_keepout_clear":
        "a keepout is only worth what later passes respect; the same study "
        "found 30 % of the feed running where copper is barred, certified "
        "PASS by the continuity rule that reads pour outlines",
    "antenna_reference_substrate":
        "SWRA117D 4.3: 'it is also recommended to use the same thickness and "
        "type of PCB material as used in the reference design'; the asset tag "
        "put TI's 1.14 mm 4-layer reference IFA on a 0.58 mm 2-layer stack "
        "and measured 2.787 GHz against a 2.45 GHz target",
}

ANTENNA_RULES = tuple(ANTENNA_CITATIONS)

#: Default allowance before a substrate difference is called out, per axis.
#: 10 % is roughly FR4's own lot-to-lot εr spread (4.2–4.6) and comfortably
#: wider than a fab's thickness tolerance, so a board built to the reference
#: passes and a board built to a *different* stack does not.
DEFAULT_SUBSTRATE_TOL_PCT = 10.0

#: Sampling pitch (mm) for the "is this area clear" grid. 0.25 mm is a quarter
#: of the finest gap in SWRA117D's meander (D2/D3 = 0.30 mm), so a keepout
#: shortfall narrower than one real antenna feature cannot slip between samples.
DEFAULT_SAMPLE_MM = 0.25


def _bbox(points) -> tuple | None:
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return (min(xs), min(ys), max(xs), max(ys)) if xs else None


def _merge_bbox(a, b):
    if a is None:
        return b
    if b is None:
        return a
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


#: Inset (mm) applied before sampling an area. A keepout drawn to exactly the
#: recommended outline puts every edge sample ON the rule area's boundary,
#: where ray-casting point-in-polygon is a coin flip — so a perfectly correct
#: board would report a ring of misses. 1 nm is six orders below any real
#: geometry and removes the tie without hiding a genuine shortfall.
_EDGE_EPS_MM = 1e-6


def _grid(box: tuple, step_mm: float):
    """Sample points covering ``box``, inset off its exact edges."""
    x0, y0, x1, y1 = box
    e = min(_EDGE_EPS_MM, (x1 - x0) / 4.0, (y1 - y0) / 4.0)
    x0, y0, x1, y1 = x0 + e, y0 + e, x1 - e, y1 - e
    nx = max(1, math.ceil((x1 - x0) / step_mm))
    ny = max(1, math.ceil((y1 - y0) / step_mm))
    for i in range(nx + 1):
        px = x0 + (x1 - x0) * i / nx
        for j in range(ny + 1):
            yield px, y0 + (y1 - y0) * j / ny


def _point_strictly_in_poly(px: float, py: float, outline, eps: float = 1e-6) -> bool:
    """Inside the polygon AND farther than ``eps`` from every edge — a point
    on the boundary is contact, not intrusion (SR-2195)."""
    if not _point_in_poly(px, py, outline):
        return False
    n = len(outline)
    for i in range(n):
        (ax, ay), (bx, by) = outline[i], outline[(i + 1) % n]
        dx, dy = bx - ax, by - ay
        ll = dx * dx + dy * dy
        t = 0.0 if ll == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / ll))
        cx, cy = ax + t * dx, ay + t * dy
        if (px - cx) ** 2 + (py - cy) ** 2 <= eps * eps:
            return False
    return True


def _seg_hits_area(a, b, box, poly) -> bool:
    """Does the segment ``a``→``b`` enter the rule area ``poly``?

    The bbox is a cheap reject; the polygon is the answer. Testing the bbox
    alone would over-report on any non-rectangular rule area, and a keepout
    drawn around a meandered radiator is exactly the case where that matters.
    Sampled along the segment — the areas here are millimetres and the pitch is
    a fraction of a copper width, so a closed-form intersection would buy
    accuracy nobody can use.
    """
    x0, y0, x1, y1 = box
    (ax, ay), (bx, by) = a, b
    if max(ax, bx) < x0 or min(ax, bx) > x1:
        return False
    if max(ay, by) < y0 or min(ay, by) > y1:
        return False
    n = max(2, int(math.hypot(bx - ax, by - ay) / 0.2) + 1)
    for i in range(n + 1):
        t = i / n
        px, py = ax + (bx - ax) * t, ay + (by - ay) * t
        if _point_in_poly(px, py, poly):
            return True
    return False


def _antenna_geometry(doc, pcb, antenna_ref: str) -> dict:
    """Radiator extent + the footprint's own recommended keepout.

    ``radiator`` is the bbox of every piece of copper the footprint owns —
    graphics **and** pads, because SWRA117D is a 53-point ``fp_poly`` plus two
    small pads and either alone under-states it. ``hint`` is the bbox of the
    footprint's ``Dwgs.User`` graphics, or None when it ships no recommendation.
    """
    copper = pcb["copper_layers"]
    graphics = _parse_graphic_polys(doc, copper)
    hints = _parse_graphic_polys(doc, copper, layers=("Dwgs.User",))

    radiator = None
    for g in graphics:
        if g.owner == antenna_ref:
            radiator = _merge_bbox(radiator, _bbox(g.outline))
    for (ref, _pad_no), pad in pcb["pads"].items():
        if ref == antenna_ref:
            # the pad as it lies on the board, not (size w h) at 0° (SR-3460)
            radiator = _merge_bbox(radiator, pad_rect_of(pad).aabb())

    hint = None
    for g in hints:
        if g.owner == antenna_ref:
            hint = _merge_bbox(hint, _bbox(g.outline))
    return {"radiator": radiator, "hint": hint,
            "n_graphics": sum(1 for g in graphics if g.owner == antenna_ref),
            "min_feature": _narrowest_rectangle(
                g.outline for g in graphics if g.owner == antenna_ref)}


def _narrowest_rectangle(outlines) -> float | None:
    """The shorter side of the narrowest axis-aligned rectangle among the
    radiator's copper graphics, mm — the trace width of a drawn meander or IFA
    arm (SR-2304). Outlines that are not axis-aligned rectangles (SWRA117D's
    53-point poly, arcs) are skipped rather than guessed at; ``None`` when no
    rectangle is drawn, so a caller can tell "unknown" from "wide"."""
    best = None
    for outline in outlines:
        pts = [(round(x, 6), round(y, 6)) for x, y in outline]
        if len(pts) > 4 and pts[0] == pts[-1]:
            pts = pts[:-1]
        xs, ys = {x for x, _ in pts}, {y for _, y in pts}
        if len(pts) != 4 or len(xs) != 2 or len(ys) != 2:
            continue
        side = min(max(xs) - min(xs), max(ys) - min(ys))
        if side > 0 and (best is None or side < best):
            best = side
    return best


def _covered_layers(px: float, py: float, keepouts, copper) -> set:
    """Copper layers on which a copperpour-barring rule area covers (px, py)."""
    got = set()
    for k in keepouts:
        if not k.blocks_copperpour:
            continue
        if _point_in_poly(px, py, k.outline):
            got.update(ly for ly in k.layers if ly in copper)
    return got


def _rule_declared(pcb, geo, keepouts, sample_mm) -> dict:
    box = geo["radiator"]
    copper = set(pcb["copper_layers"])
    if box is None:
        return {"status": "skipped",
                "cite": ANTENNA_CITATIONS["antenna_keepout_declared"],
                "note": "no radiator copper found for that footprint"}
    total = covered = 0
    missing: dict[str, int] = {}
    for px, py in _grid(box, sample_mm):
        total += 1
        got = _covered_layers(px, py, keepouts, copper)
        if got >= copper:
            covered += 1
        else:
            for ly in copper - got:
                missing[ly] = missing.get(ly, 0) + 1
    frac = covered / total if total else 0.0
    return {
        "status": "pass" if covered == total else "fail",
        "cite": ANTENNA_CITATIONS["antenna_keepout_declared"],
        "radiator_bbox": [round(v, 3) for v in box],
        "sampled": total,
        "fully_cleared": covered,
        "coverage": round(frac, 4),
        "uncovered_by_layer": dict(sorted(missing.items())),
        "copper_layers": sorted(copper),
    }


def _rule_matches_footprint(geo, keepouts, sample_mm, overreach_tol_mm) -> dict:
    hint, box = geo["hint"], geo["radiator"]
    cite = ANTENNA_CITATIONS["antenna_keepout_matches_footprint"]
    if hint is None:
        return {"status": "skipped", "cite": cite,
                "note": ("footprint ships no Dwgs.User outline — there is no "
                         "vendor recommendation to compare against. That is a "
                         "gap in the footprint, not a pass")}
    if not keepouts:
        return {"status": "fail", "cite": cite,
                "recommended_bbox": [round(v, 3) for v in hint],
                "drawn_bbox": None,
                "shortfall_mm": None,
                "note": "footprint recommends a keepout; none is drawn"}
    drawn = None
    for k in keepouts:
        if k.blocks_copperpour:
            drawn = _merge_bbox(drawn, _bbox(k.outline))
    # SR-1106: a board can carry rule areas and still bar no copper — a switcher
    # keep-out deliberately keeps ``copperpour allowed`` (SR-496), and that is
    # the ordinary case on any board with both a switcher and an antenna. It
    # is the same verdict as "none is drawn", and it used to raise TypeError
    # here on the unpacking below rather than report it.
    if drawn is None:
        return {"status": "fail", "cite": cite,
                "recommended_bbox": [round(v, 3) for v in hint],
                "drawn_bbox": None,
                "shortfall_mm": None,
                "note": ("footprint recommends a keepout; the board's rule "
                         "areas all leave copperpour ALLOWED, so none of them "
                         "stops the pour reaching the radiator")}
    # Per-edge shortfall: how far the drawn area falls SHORT of the vendor's
    # on each side. Reported per edge, not as one number, because that is the
    # actionable form — "1.45 mm short in +x" names the edge to move.
    hx0, hy0, hx1, hy1 = hint
    dx0, dy0, dx1, dy1 = drawn
    short = {"-x": round(max(0.0, dx0 - hx0), 3),
             "-y": round(max(0.0, dy0 - hy0), 3),
             "+x": round(max(0.0, hx1 - dx1), 3),
             "+y": round(max(0.0, hy1 - dy1), 3)}
    # ⚠ Overreach is a defect too, and this is the counter-intuitive half of
    # the rule: for an IFA, MORE clearance is not safer. The ground plane is
    # the counterpoise, not background — clearing past the vendor's outline
    # moves the plane edge, which is part of the resonant structure, so it
    # retunes the antenna in the opposite direction. MEASURED on the asset
    # tag: the drawn area ran 5.05 mm further in -y than TI's outline.
    over = {"-x": round(max(0.0, hx0 - dx0), 3),
            "-y": round(max(0.0, hy0 - dy0), 3),
            "+x": round(max(0.0, dx1 - hx1), 3),
            "+y": round(max(0.0, dy1 - hy1), 3)}
    # Sampling the hint area is the real test for shortfall — a bbox compare
    # would pass a drawn area that is offset but equally large.
    uncovered = sum(1 for px, py in _grid(hint, sample_mm)
                    if not any(k.blocks_copperpour
                               and _point_in_poly(px, py, k.outline)
                               for k in keepouts))
    worst_over = max(over.values())
    return {
        "status": ("fail" if uncovered or worst_over > overreach_tol_mm
                   else "pass"),
        "cite": cite,
        "recommended_bbox": [round(v, 3) for v in hint],
        "drawn_bbox": [round(v, 3) for v in drawn],
        "shortfall_mm": short,
        "overreach_mm": over,
        "overreach_tol_mm": overreach_tol_mm,
        "uncovered_samples": uncovered,
        "radiator_bbox": [round(v, 3) for v in box] if box else None,
    }


def _feed_connectors(pcb, allow_nets) -> set[str]:
    """The coax connector soldered straight to the radiator (#612: a dipole's u.FL
    sits on the feed gap by design): a ``J*`` with a pad on the radiator's net and
    every other pad there too, or on a net no other part carries. A connector tied
    to the board's ground is neither, and stays an intruder."""
    parts: dict = {}
    for (ref, _n), pad in pcb["pads"].items():
        parts.setdefault(ref, set()).add(pcb["net_names"].get(pad.net_id) or None)
    out = set()
    for ref, nets in parts.items():
        others = set().union(*(n for r, n in parts.items() if r != ref))
        rest = nets - set(allow_nets)
        if ref.startswith("J") and rest != nets and None not in rest and not rest & others:
            out.add(ref)
    return out


def _rule_clear(doc, pcb, geo, keepouts, antenna_ref, allow_nets) -> dict:
    """Foreign copper physically inside the keepout areas.

    ``allow_nets`` is what stops this rule reporting the antenna's own feed.
    The feed **must** cross the keepout to reach the radiator, and once inside
    it it has no reference plane — on the asset tag the last 3.3 mm of feed is
    part of the radiating structure rather than a transmission line. That is
    by design, not an intrusion. A *ground* track through the same area is an
    intrusion, which is why the default allows the antenna's signal nets and
    never its reference net.
    """
    cite = ANTENNA_CITATIONS["antenna_keepout_clear"]
    areas = [k for k in keepouts if k.blocks_copperpour]
    if not areas:
        return {"status": "skipped", "cite": cite,
                "note": "no copperpour keepout drawn (see "
                        "antenna_keepout_declared)"}
    boxes = [(_bbox(k.outline), k) for k in areas]
    intruders: list[dict] = []

    for t in pcb["tracks"]:
        if pcb["net_names"].get(t.net_id) in allow_nets:
            continue
        for box, k in boxes:
            if t.layer in k.layers and any(
                    _seg_hits_area(a, b, box, k.outline) for a, b in pairwise(t.path())):
                intruders.append({
                    "kind": "track", "layer": t.layer,
                    "net": pcb["net_names"].get(t.net_id, str(t.net_id)),
                    "at": [round(v, 3) for v in t.start]})
                break
    for v in pcb["vias"]:
        if pcb["net_names"].get(v.net_id) in allow_nets:
            continue
        for _box, k in boxes:
            if any(ly in k.layers for ly in v.layers) and _point_in_poly(
                    v.at[0], v.at[1], k.outline):
                intruders.append({
                    "kind": "via", "layer": "*",
                    "net": pcb["net_names"].get(v.net_id, str(v.net_id)),
                    "at": [round(c, 3) for c in v.at]})
                break
    feed_parts = _feed_connectors(pcb, allow_nets)
    for (ref, number), pad in pcb["pads"].items():
        if ref == antenna_ref or ref in feed_parts:
            continue                       # the antenna's own feed/short pads
        for _box, k in boxes:
            if any(ly in k.layers for ly in pad.layers) and _point_in_poly(
                    pad.world_at[0], pad.world_at[1], k.outline):
                intruders.append({
                    "kind": "pad", "layer": ",".join(pad.layers),
                    "net": f"{ref}.{number}",
                    "at": [round(c, 3) for c in pad.world_at]})
                break
    # Copper graphics can only be told apart from the radiator by OWNER, and
    # a footprint that owns no copper (the reference is wrong, or the antenna
    # is board-level ``gr_poly`` copper — every synthesized IFA, SR-767) leaves
    # board-level graphics unattributable: grading them would fail the
    # antenna on its own radiator. Hard copper (tracks, vias, pads) carries a
    # net or an owner and is still graded.
    graphics_graded = geo.get("radiator") is not None
    if graphics_graded:
        for g in _parse_graphic_polys(doc, pcb["copper_layers"]):
            if g.owner == antenna_ref:
                continue
            for _box, k in boxes:
                # SR-2195: strictly inside, not touching. A feed line or a via
                # landing that ENDS on the keepout's edge shares a boundary
                # with it and no area; the point-in-polygon test counted the
                # shared edge as an intrusion and failed the IFA emitter's
                # own board on its feed.
                if any(ly in k.layers for ly in g.layers) and any(
                        _point_strictly_in_poly(px, py, k.outline)
                        for px, py in g.outline):
                    intruders.append({
                        "kind": "graphic", "layer": ",".join(g.layers),
                        "net": g.owner or "<board>",
                        "at": [round(c, 3) for c in g.outline[0]]})
                    break

    return {
        "status": "pass" if not intruders else "fail",
        "cite": cite,
        "keepout_count": len(areas),
        "intruders": intruders,
        "counts": {k: sum(1 for i in intruders if i["kind"] == k)
                   for k in ("track", "via", "pad", "graphic")},
        "graphics_graded": graphics_graded,
        **({} if graphics_graded else {"note": (
            f"copper graphics not graded: footprint {antenna_ref!r} owns no "
            f"copper, so board-level graphics cannot be told from the "
            f"radiator (a synthesized IFA is board-level copper); tracks, "
            f"vias and pads were graded")}),
    }


# --- D1: the substrate the footprint was drawn for (SR-745) ------------------
#
# Direction, and why it is the whole point of the rule. A PCB antenna's
# resonant length is set by the *effective* permittivity of what surrounds it,
# and for a radiator with all-layer ground clearance (which C1 requires) that
# is the dielectric slab it sits on. Less dielectric — a thinner slab, a lower
# εr — means less loading, a shorter electrical length for the same copper, and
# resonance MOVING UP. More dielectric moves it down. That direction has no
# free parameters, which is why it is reported and a predicted Δf is not.
#
# MEASURED, and the reason this rule exists: the asset tag put TI's reference
# IFA (1.14 mm four-layer FR4) on a 0.58 mm two-layer stack — 49 % less
# substrate — and landed at 2.787 GHz against 2.45 GHz. Thinner, resonance up.

_SHIFT_NOTE = ("thinner / lower-εr substrate ⇒ less dielectric "
               "loading ⇒ the antenna is electrically shorter ⇒ "
               "resonance moves UP; more substrate moves it DOWN")


def _axis(name: str, ref, got, tol_pct: float, unit: str) -> dict:
    """One substrate axis: reference vs board, with the direction of the shift.

    ``status`` is ``unverified`` — never ``pass`` — whenever either side is
    missing. An axis nobody can compare has not been checked, and saying so is
    the entire value the declared-unknown convention buys.
    """
    row = {"axis": name, "unit": unit, "reference": ref, "board": got}
    if ref is None or got is None:
        row.update(status="unverified", delta=None, delta_pct=None,
                   direction=None,
                   note=("no reference value declared" if ref is None
                         else "board stackup does not resolve this value"))
        return row
    delta = got - ref
    pct = (delta / ref * 100.0) if ref else None
    within = pct is not None and abs(pct) <= tol_pct
    row.update(
        status="pass" if within else "fail",
        delta=round(delta, 6),
        delta_pct=round(pct, 2) if pct is not None else None,
        direction=("none" if within else ("up" if delta < 0 else "down")),
        tolerance_pct=tol_pct,
    )
    return row


def _rule_reference_substrate(pcb_path, antenna_ref, tol_pct, seed_path) -> dict:
    cite = ANTENNA_CITATIONS["antenna_reference_substrate"]
    board = board_substrate(pcb_path)
    declared, library_id = resolve_reference_substrate(
        pcb_path, antenna_ref, seed_path=seed_path)

    if not library_id:
        return {"status": "skipped", "cite": cite, "library_id": None,
                "board": board, "declared": None,
                "note": (f"no footprint {antenna_ref!r} on this board — the "
                         f"rule reads the declaration off the placed "
                         f"footprint, so it has nothing to read")}

    if declared is None:
        return {
            "status": "unverified", "cite": cite, "library_id": library_id,
            "board": board, "declared": None, "axes": [],
            "resonance_shift": None,
            "note": (
                f"{library_id} declares no reference substrate, and it is not "
                f"in the seed table ({Path(seed_path).name}) — this antenna's "
                f"reference stackup is unrecorded, so its reuse on this board "
                f"is UNVERIFIED. This is not a pass. Add an entry (sourced "
                f"from a vendor document, or 'unknown' if you looked and "
                f"could not), or stamp the footprint with "
                f"antenna_substrate.stamp_reference_substrate"),
        }

    axes = [
        _axis("board_thickness_mm", declared.board_mm, board["board_mm"],
              tol_pct, "mm"),
        _axis("dielectric_thickness_mm", declared.dielectric_mm,
              board["dielectric_mm"], tol_pct, "mm"),
        _axis("eps_r", declared.eps_r, board["eps_r"], tol_pct, ""),
    ]
    failed = [a for a in axes if a["status"] == "fail"]
    dirs = {a["direction"] for a in failed}
    shift = (None if not failed else
             (dirs.pop() if len(dirs) == 1 else "conflicting"))
    if failed:
        status = "fail"
    elif any(a["status"] == "pass" for a in axes):
        # At least one axis genuinely compared and matched. Any remaining
        # unverified axis is still surfaced in `axes` and in the note.
        status = "pass"
    else:
        status = "unverified"

    unverified = [a["axis"] for a in axes if a["status"] == "unverified"]
    return {
        "status": status,
        "cite": cite,
        "library_id": library_id,
        "declared": declared.to_dict(),
        "board": board,
        "axes": axes,
        "resonance_shift": shift,
        "shift_rule": _SHIFT_NOTE,
        "unverified_axes": unverified,
        "tolerance_pct": tol_pct,
        "warnings": list(declared.warnings),
    }


def antenna_substrate_report(
    pcb_path: Path | str,
    *,
    antenna_ref: str,
    tolerance_pct: float = DEFAULT_SUBSTRATE_TOL_PCT,
    seed_path: Path | str = SEED_PATH,
) -> dict:
    """Grade one antenna's board stackup against its declared reference (SR-745).

    Standalone entry point for the D1 rule; it is also reachable through
    :func:`antenna_keepout_report` and ``check_rf_structure_layout``. Returns
    the same ``{ok, rules, findings, counts, warnings}`` shape as its siblings.

    ``unverified`` is a real verdict here and deliberately not folded into
    ``skipped``: "we have no idea what this antenna was drawn for" is
    actionable — it names a footprint someone should go source — while
    ``skipped`` means the rule was not applicable at all.
    """
    res = _rule_reference_substrate(pcb_path, antenna_ref, tolerance_pct,
                                    seed_path)
    findings = _substrate_findings(res, antenna_ref)
    return {
        "ok": True,
        "pcb": str(pcb_path),
        "antenna_ref": antenna_ref,
        "rules": {"antenna_reference_substrate": res},
        "findings": findings,
        "counts": {
            "rules_pass": int(res["status"] == "pass"),
            "rules_fail": int(res["status"] == "fail"),
            "rules_unverified": int(res["status"] == "unverified"),
            "rules_skipped": int(res["status"] == "skipped"),
            "findings": len(findings),
        },
        "warnings": list(res.get("warnings", [])),
    }


def _substrate_findings(res: dict, antenna_ref: str) -> list[dict]:
    """D1 failures and non-verifications, in the shared findings shape.

    An ``unverified`` result emits a finding too. That is load-bearing: a rule
    that stays quiet when it cannot check anything is indistinguishable from a
    rule that checked and was happy, and the whole reason SR-745 exists is that
    silence read as approval.
    """
    if res["status"] == "skipped":
        return []
    if res["status"] == "unverified" and res.get("declared") is None:
        return [{
            "rule": "antenna_reference_substrate", "ref": antenna_ref,
            "kind": "unverified", "severity": "unverified",
            "message": (
                f"antenna {antenna_ref} ({res['library_id']}): reference "
                f"stackup is UNRECORDED, so reuse on this board "
                f"({_board_phrase(res['board'])}) is unverified. The footprint "
                f"declares no reference substrate and none is seeded. This is "
                f"not a pass — a vendor reference antenna is only valid on the "
                f"substrate it was drawn for (SWRA117D 4.3)")}]
    out: list[dict] = []
    declared = res.get("declared") or {}
    src = declared.get("source") or "no source recorded"
    for a in res.get("axes", []):
        if a["status"] == "fail":
            out.append({
                "rule": "antenna_reference_substrate", "ref": antenna_ref,
                "kind": "mismatch", "axis": a["axis"],
                "direction": a["direction"],
                "message": (
                    f"antenna {antenna_ref} ({res['library_id']}): "
                    f"{a['axis']} is {a['board']}{a['unit']} on this board but "
                    f"the antenna was drawn for {a['reference']}{a['unit']} "
                    f"({a['delta_pct']:+.1f} %). {_SHIFT_NOTE} — expect "
                    f"resonance to move {a['direction'].upper()}. "
                    f"Reference: {src}")})
        elif a["status"] == "unverified" and res["status"] != "skipped":
            out.append({
                "rule": "antenna_reference_substrate", "ref": antenna_ref,
                "kind": "unverified", "severity": "unverified",
                "axis": a["axis"],
                "message": (
                    f"antenna {antenna_ref} ({res['library_id']}): "
                    f"{a['axis']} cannot be checked — {a['note']}. That axis "
                    f"of the reuse is unverified, not clean")})
    return out


def _board_phrase(board: dict) -> str:
    if board.get("board_mm") is None:
        return "no (stackup) block"
    eps = board.get("eps_r")
    return (f"{board['board_mm']} mm, {board['copper_layers']}-layer"
            + (f", εr {eps}" if eps else ""))


def antenna_keepout_report(
    pcb_path: Path | str,
    *,
    antenna_ref: str,
    rules: tuple = ANTENNA_RULES,
    sample_step_mm: float = DEFAULT_SAMPLE_MM,
    reference_nets: tuple = ("GND",),
    allow_nets: tuple | None = None,
    overreach_tol_mm: float = 0.5,
    substrate_tol_pct: float = DEFAULT_SUBSTRATE_TOL_PCT,
    seed_path: Path | str = SEED_PATH,
) -> dict:
    """Grade a PCB antenna's ground clearance (SR-583 slice C) + substrate (SR-745).

    ``antenna_ref`` is the antenna footprint's reference designator — **not** a
    net, because the radiator carries none (SR-651). Returns
    ``{ok, pcb, antenna_ref, geometry, rules: {name: {...}}, findings,
    counts, warnings}``, findings-shaped like
    :func:`~.rf_rules.check_rf_structure_layout`, into which these are enrolled.

    Read the whole thing, not just ``ok``: neither ``skipped`` nor
    ``unverified`` is ``pass``. A footprint that ships no ``Dwgs.User``
    recommendation skips C2, and that is a gap in the footprint rather than a
    clean bill. D1 (``antenna_reference_substrate``, SR-745) is the same shape
    one level deeper: an antenna whose reference stackup nobody recorded comes
    back ``unverified`` with a finding, because that is exactly how the asset
    tag's antenna landed on a 0.58 mm stack it was never designed for and
    nothing complained.
    """
    unknown = [r for r in rules if r not in ANTENNA_RULES]
    if unknown:
        msg = f"unknown rules {unknown}; valid: {list(ANTENNA_RULES)}"
        raise ValueError(msg)

    doc = sexpr.load(pcb_path)
    pcb = _parse_pcb(pcb_path)
    keepouts = list(pcb.get("keepouts", []))
    geo = _antenna_geometry(doc, pcb, antenna_ref)
    warnings: list[str] = []

    # Nets allowed inside the keepout: the antenna's own signal nets, which
    # must cross it to reach the radiator. Its REFERENCE net is deliberately
    # not allowed -- a ground track through the clearance is the defect this
    # rule exists to find, and the short's pad sits on that net too.
    if allow_nets is not None:
        allow = set(allow_nets)
    else:
        allow = {pcb["net_names"].get(pad.net_id)
                 for (ref, _n), pad in pcb["pads"].items()
                 if ref == antenna_ref and pad.net_id is not None}
        allow -= set(reference_nets)
        allow.discard(None)
    if geo["radiator"] is None:
        warnings.append(
            f"no copper graphics or pads found for footprint {antenna_ref!r} — "
            f"check the reference designator; a library antenna's radiator is "
            f"an fp_poly and carries no net, so it cannot be found by net name")

    results: dict[str, dict] = {}
    if "antenna_keepout_declared" in rules:
        results["antenna_keepout_declared"] = _rule_declared(
            pcb, geo, keepouts, sample_step_mm)
    if "antenna_keepout_matches_footprint" in rules:
        results["antenna_keepout_matches_footprint"] = _rule_matches_footprint(
            geo, keepouts, sample_step_mm, overreach_tol_mm)
    if "antenna_keepout_clear" in rules:
        results["antenna_keepout_clear"] = _rule_clear(
            doc, pcb, geo, keepouts, antenna_ref, allow)
    if "antenna_reference_substrate" in rules:
        results["antenna_reference_substrate"] = _rule_reference_substrate(
            pcb_path, antenna_ref, substrate_tol_pct, seed_path)
        warnings.extend(results["antenna_reference_substrate"]
                        .get("warnings", []))

    findings = _antenna_findings(results, antenna_ref)
    _note_failures(results, findings)
    statuses = [r["status"] for r in results.values()]
    return {
        "ok": True,
        "pcb": str(pcb_path),
        "antenna_ref": antenna_ref,
        "geometry": {
            "radiator_bbox": ([round(v, 3) for v in geo["radiator"]]
                              if geo["radiator"] else None),
            "recommended_keepout_bbox": ([round(v, 3) for v in geo["hint"]]
                                         if geo["hint"] else None),
            "radiator_graphics": geo["n_graphics"],
            "radiator_min_feature_mm": (round(geo["min_feature"], 4)
                                        if geo["min_feature"] else None),
        },
        "rules": results,
        "findings": findings,
        "counts": {
            "rules_pass": statuses.count("pass"),
            "rules_fail": statuses.count("fail"),
            "rules_skipped": statuses.count("skipped"),
            # SR-745. Additive: C1-C3 never produce it, so a caller reading only
            # the three older keys sees byte-identical numbers on any board it
            # already ran.
            "rules_unverified": statuses.count("unverified"),
            "findings": len(findings),
        },
        "warnings": warnings,
    }


def _note_failures(results: dict, findings: list[dict], shown: int = 3) -> None:
    """Put what THIS board measured on every failed rule's ``note`` (#358).

    ``cite`` is why the rule exists, usually another board's history: a caller
    that quotes it as the reason for a failure tells the reader nothing about
    the board in hand, and lends it numbers (2.787 GHz) it never measured. The
    findings already word the measurement, so the note is theirs, the first
    ``shown`` of them. A note the rule wrote itself is kept after it.
    """
    for name, r in results.items():
        if r["status"] != "fail":
            continue
        said = [f["message"] for f in findings
                if f["rule"] == name and f.get("kind") != "unverified"]
        more = max(len(said), len(r.get("intruders") or [])) - shown
        parts = [*said[:shown], *([f"and {more} more"] if more > 0 else []),
                 *([r["note"]] if r.get("note") else [])]
        if not parts and r.get("uncovered_samples"):
            parts = [(f"{r['uncovered_samples']} sample points of the footprint's recommended "
                     f"area {r['recommended_bbox']} are outside the drawn keepout")]
        if parts:
            r["note"] = "; ".join(parts)


def _antenna_findings(results: dict, antenna_ref: str) -> list[dict]:
    """Flatten failures into the shared findings shape."""
    out: list[dict] = []
    sub = results.get("antenna_reference_substrate")
    if sub:
        out.extend(_substrate_findings(sub, antenna_ref))
    d = results.get("antenna_keepout_declared")
    if d and d["status"] == "fail":
        worst = max(d["uncovered_by_layer"].items(), key=lambda kv: kv[1],
                    default=(None, 0))
        out.append({
            "rule": "antenna_keepout_declared", "ref": antenna_ref,
            "message": (
                f"radiator {antenna_ref}: only {d['coverage']:.1%} of its "
                f"extent is barred to copper on every layer — the ground pour "
                f"will fill over/under the antenna. Worst layer {worst[0]!r} "
                f"({worst[1]} of {d['sampled']} sample points uncovered). "
                f"A pour OUTLINE spanning the antenna is not the defect and "
                f"not the fix: draw a copperpour keepout rule area")})
    m = results.get("antenna_keepout_matches_footprint")
    if m and m["status"] == "fail":
        short = {k: v for k, v in (m.get("shortfall_mm") or {}).items() if v > 0}
        over = {k: v for k, v in (m.get("overreach_mm") or {}).items()
                if v > (m.get("overreach_tol_mm") or 0.0)}
        if short:
            out.append({
                "rule": "antenna_keepout_matches_footprint",
                "ref": antenna_ref, "kind": "shortfall",
                "message": (
                    f"drawn keepout leaves copper where the footprint's own "
                    f"outline ({m['recommended_bbox']}) says there must be "
                    f"none: "
                    + ", ".join(f"{k} short by {v} mm"
                                for k, v in short.items()))})
        if over:
            out.append({
                "rule": "antenna_keepout_matches_footprint",
                "ref": antenna_ref, "kind": "overreach",
                "message": (
                    "drawn keepout clears "
                    + ", ".join(f"{v} mm past the recommendation in {k}"
                                for k, v in over.items())
                    + ". \u26a0 MORE clearance is not safer for an IFA: the "
                    "ground plane is the counterpoise, so moving its edge "
                    "retunes the antenna in the opposite direction to "
                    "crowding it. Match the footprint's outline, not more")}),
    c = results.get("antenna_keepout_clear")
    if c and c["status"] == "fail":
        out.extend({
            "rule": "antenna_keepout_clear", "ref": antenna_ref,
            "at": i["at"],
            "message": (
                f"{i['kind']} on {i['layer']} (net {i['net']}) sits inside "
                f"the antenna keepout at {i['at']} — a later routing or "
                f"pour pass put copper where the antenna needs air"),
        } for i in c["intruders"][:20])
    return out

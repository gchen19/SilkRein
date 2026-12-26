"""Datasheet-placement metric **suite** (Phase 19 metric sprint) — the oracle
the single-angle ``datasheet_placement.grade_datasheet_placement`` could not be.

WHY THIS EXISTS
---------------
The old oracle projects each part to ONE number — its angle off the IC centroid —
and gates on the weighted mean. That metric *lied*: it scored a visibly-wrong
auto-placement **0.9°** while the hand-authored GOOD board scored **8.8°** — it
ranked the bad layout *above* the good one (the hand-guessed reference angles were
also wrong). See ``design/placement_metric_and_architecture_review_2026-06-13.md``.

The fix (decided with the user) is a **suite of orthogonal, corpus-validated
metrics**, NO single trusted scalar, grounded on a human-judged GOOD board:

  M1  pose      — per-part displacement from the GOOD board's pose (mm off the IC
                  centroid), interchangeable parts matched by optimal assignment.
                  Puts radius + position in the headline, not just angle.
  M2  tightness — companion-cluster bbox area ÷ Σ courtyard areas. A *gold-free*
                  "how loosely packed" number; catches "too much spacing".
  M3  orient    — fraction of companions whose net pad faces its IC pin (with a
                  broadside tolerance so the GOOD board's broadside VIN cap passes).
  M4  arrange   — structural predicates derived from the GOOD board: the VOUT caps
                  form an aligned column; the FB divider keeps its series order.
  M6  pin_gap   — per-decap EXCESS edge-to-edge gap to its bypassed IC pin vs the
                  GOOD board (lower better, 0 = at-or-tighter than the hand). The
                  proximity signal M2+M3 miss: M2 rewards huddling caps off their
                  pins, M3 checks facing not distance (design/placer_vs_nonswitcher
                  _golds_2026-06-22.md). (M5 = routability, FR-gated, separate.)

The anti-Goodhart contract (``tests/test_placement_suite.py``): every kept metric
must rank the GOOD board above each programmatic BAD. A metric that can't is not
admissible. The GOOD board's measured poses ARE the reference — derived, not
hand-guessed (``derive_gold`` / the frozen ``derived_reference.json``).

Reference is **achievable by construction**: the GOOD board is built from the same
spec with the same footprints, so matching it is not the "datasheet uses smaller
parts" trap — it's a real target our placer can hit.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

# --- pose extraction ---------------------------------------------------------

@dataclass
class Pose:
    """One physical companion's measured placement, relative to the anchor IC."""
    ref: str
    net_role: str
    role: str
    ic_pin: Optional[str]
    footprint: str
    centroid: tuple[float, float]          # world (mm)
    rel: tuple[float, float]               # centroid - ic_centroid (mm), board frame
    angle_deg: float                       # y-up angle off the IC
    radius_norm: float                     # |rel| / ic_half
    rot_deg: float                         # footprint rotation
    pads: dict[str, tuple[float, float]]   # pad number -> world (mm)
    active_pad: Optional[str] = None       # the pad on the IC-pin's net
    active_gap: Optional[float] = None     # active pad EDGE -> IC pin edge (mm)
    nearest_gap: Optional[float] = None    # nearest-of-any-pad EDGE -> IC pin (mm)

    def to_dict(self) -> dict:
        return {
            "ref": self.ref, "net_role": self.net_role, "role": self.role,
            "ic_pin": self.ic_pin, "footprint": self.footprint,
            "rel": [round(self.rel[0], 4), round(self.rel[1], 4)],
            "angle_deg": round(self.angle_deg, 2),
            "radius_norm": round(self.radius_norm, 4),
            "rot_deg": self.rot_deg,
            "active_pad": self.active_pad,
            "active_gap": None if self.active_gap is None else round(self.active_gap, 4),
        }


@dataclass
class BoardPoses:
    """Every companion pose on a board, plus the IC anchor frame."""
    ic_ref: str
    ic_centroid: tuple[float, float]
    ic_half: float
    ic_pin_world: dict[str, tuple[float, float]]
    poses: dict[str, Pose]                 # ref -> Pose (deduped, one per part)


def _angle_from_ic(icx: float, icy: float, cx: float, cy: float) -> float:
    """y-up angle (deg): 0°=E, 90°=N (up on board), 180°=W, 270°=S. Board is
    y-down, so negate Δy."""
    return math.degrees(math.atan2(-(cy - icy), cx - icx)) % 360.0


def _net_map_from_spec(spec: dict) -> dict[tuple[str, str], str]:
    """(ref, pad) -> net name, from the circuit spec netlist (authoritative)."""
    out: dict[tuple[str, str], str] = {}
    for n in spec.get("nets", []):
        for ref, pad in n.get("nodes", []):
            out[(str(ref), str(pad))] = str(n["name"])
    return out


def _parse_rotations(pcb_path: "str | Path") -> dict[str, float]:
    """ref -> footprint rotation (deg). NB: ``sexpr`` heads are ``Symbol``, so we
    must ``str()``-coerce — comparing a Symbol to a str silently yields 0°."""
    from silkrein.core import sexpr
    tree = sexpr.load(Path(pcb_path))
    rots: dict[str, float] = {}
    for node in tree:
        if not (isinstance(node, list) and node and str(node[0]) == "footprint"):
            continue
        ref = None
        rot = 0.0
        for sub in node:
            if isinstance(sub, list) and sub and str(sub[0]) == "at" and len(sub) >= 4:
                rot = float(sub[3])
            if (isinstance(sub, list) and sub and str(sub[0]) == "property"
                    and len(sub) >= 3 and str(sub[1]) == "Reference"):
                ref = str(sub[2])
        if ref is not None:
            rots[ref] = rot
    return rots


@dataclass(frozen=True)
class _SpecPart:
    """A spec part as :func:`footprint_geom.pad_rect_world` reads a pad's box
    from it: the footprint AND the side. A footprint key alone is the
    front-side footprint, so a back-side part's pad with a drill offset was
    boxed with the offset unmirrored (SR-3561)."""
    ref: str
    footprint: str
    layer: str


def _spec_parts(spec: dict) -> dict[str, _SpecPart]:
    return {str(p["ref"]): _SpecPart(str(p["ref"]), str(p.get("footprint", "")),
                                     str(p.get("layer") or "F.Cu"))
            for p in spec.get("parts", [])}


def _side_boxes(geom, pad: tuple, aps: list) -> list | None:
    """The world boxes ``pad`` = ``(fp, pad, centre, rot)`` is measured by. A
    pad number with several apertures is every one of them, each the file's
    own box at its own position (:func:`pad_rect_of`): ``centre`` is the ONE
    position :func:`_parse_pads` keeps for the number and the catalog's size
    is its smallest aperture, so a catalog box would be one aperture's size at
    another's place (SR-3601). A single aperture is the catalog box, as before;
    ``None`` when the catalog does not know it."""
    if len(aps) >= 2:
        from silkrein.core.analysis.pdn_parse import pad_rect_of
        return [pad_rect_of(a).aabb() for a in aps]
    rect = geom.pad_rect_world(*pad)
    return None if rect is None else [rect]


def _pin_gap(geom, comp: tuple, pin: tuple, aps: list,
             comp_aps: list | None = None) -> float:
    """Edge gap from a companion pad ``comp`` = ``(fp, pad, centre, rot)`` to
    the IC pin ``pin`` (same shape), nearest aperture to nearest aperture.

    A pin with several apertures (the SOT-223 tab is a second pad "2") is
    measured to its NEAREST aperture, each at its own board position and size,
    so neither file order nor the catalog's pick decides which copper the cap
    is graded against (SR-2826). The companion's pad is read the same way
    (``comp_aps``): a shield, a ground pad repeated round an RF module or an
    encoder's mounting lugs was boxed at the wrong aperture, up to 5.9 mm off
    (SR-3601)."""
    comp_aps = comp_aps or []
    if len(aps) < 2 and len(comp_aps) < 2:
        return geom.pad_edge_gap(*comp, *pin)
    a_boxes = _side_boxes(geom, comp, comp_aps)
    b_boxes = _side_boxes(geom, pin, aps)
    if a_boxes is None or b_boxes is None:
        # a catalog-unknown pad: centre distance, as pad_edge_gap falls back to
        a_pts = [a.world_at for a in comp_aps] if len(comp_aps) >= 2 else [comp[2]]
        b_pts = [a.world_at for a in aps] if len(aps) >= 2 else [pin[2]]
        return min(math.dist(a, b) for a in a_pts for b in b_pts)
    return min(geom.rect_gap(a, b) for a in a_boxes for b in b_boxes)


def extract_poses(pcb_path: "str | Path", bound, spec: dict) -> BoardPoses:
    """Measure every bound companion's pose on ``pcb_path``.

    Dedupes the binder's duplicate companion rows (a recipe with N role-slots and
    M parts on a net emits N×M rows — e.g. 3 VOUT caps × {output, bulk}); we keep
    ONE pose per physical ref, preferring the lowest-order role row. ``spec`` gives
    net membership so we can identify each companion's *active pad* (the one on the
    IC pin's net) for the orientation metric.
    """
    from silkrein.analysis.analysis.pdn import _parse_pads
    from silkrein.core import sexpr
    from silkrein.core.analysis.pdn_parse import _parse_pad_apertures

    from ..pcb import footprint_geom as geom

    doc = sexpr.load(Path(pcb_path))
    pads = _parse_pads(doc)
    apertures = _parse_pad_apertures(doc)
    net_of = _net_map_from_spec(spec)
    rots = _parse_rotations(pcb_path)
    fp_of = {str(p["ref"]): str(p.get("footprint", "")) for p in spec.get("parts", [])}
    part_of = _spec_parts(spec)

    by_ref: dict[str, dict[str, tuple[float, float]]] = {}
    for (r, pn), p in pads.items():
        by_ref.setdefault(r, {})[pn] = p.world_at

    ic_ref = bound.ic_ref
    ic_pads = by_ref.get(ic_ref, {})
    if not ic_pads:
        return BoardPoses(ic_ref, (0.0, 0.0), 1.0, {}, {})
    icx = sum(w[0] for w in ic_pads.values()) / len(ic_pads)
    icy = sum(w[1] for w in ic_pads.values()) / len(ic_pads)
    ic_half = max((math.hypot(w[0] - icx, w[1] - icy) for w in ic_pads.values()),
                  default=1.0) or 1.0

    # one row per ref, lowest-order role wins
    chosen: dict[str, object] = {}
    for bc in bound.companions:
        prev = chosen.get(bc.ref)
        if prev is None or getattr(bc, "order", 0) < getattr(prev, "order", 0):
            chosen[bc.ref] = bc

    poses: dict[str, Pose] = {}
    for ref, bc in chosen.items():
        comp_pads = by_ref.get(ref)
        if not comp_pads:
            continue
        cx = sum(w[0] for w in comp_pads.values()) / len(comp_pads)
        cy = sum(w[1] for w in comp_pads.values()) / len(comp_pads)
        rel = (cx - icx, cy - icy)
        ic_pin = getattr(bc, "ic_pin", None)
        ic_pin = None if ic_pin is None else str(ic_pin)
        active_pad = active_gap = nearest_gap = None
        if ic_pin is not None and ic_pin in ic_pads:
            ic_pin_c = ic_pads[ic_pin]
            ic_net = net_of.get((ic_ref, ic_pin))
            # EDGE-based gaps: the connecting trace runs pad-edge to pin-edge, not
            # centre to centre (kickoff trace_distance_metric_2026-06-15). Centre-
            # to-centre overstates by ~half each pad span and mis-ranks orientation
            # for a wide pad (far centre, near edge). pad_edge_gap is rotation-aware
            # and falls back to centre distance if a pad size is unknown.
            ic_fp = part_of.get(ic_ref, "")
            ic_rot = rots.get(ic_ref, 0.0)
            comp_fp = part_of.get(ref, "")
            comp_rot = rots.get(ref, 0.0)
            ic_aps = apertures.get((ic_ref, ic_pin), [])
            gaps = {pn: _pin_gap(geom, (comp_fp, pn, w, comp_rot),
                                 (ic_fp, ic_pin, ic_pin_c, ic_rot), ic_aps,
                                 apertures.get((ref, pn), []))
                    for pn, w in comp_pads.items()}
            nearest_gap = min(gaps.values())
            on_net = [pn for pn in comp_pads if net_of.get((ref, pn)) == ic_net]
            if on_net:
                active_pad = min(on_net, key=lambda pn: gaps[pn])
                active_gap = gaps[active_pad]
        poses[ref] = Pose(
            ref=ref, net_role=bc.net_role, role=bc.role, ic_pin=ic_pin,
            footprint=fp_of.get(ref, ""),
            centroid=(cx, cy), rel=rel,
            angle_deg=_angle_from_ic(icx, icy, cx, cy),
            radius_norm=math.hypot(*rel) / ic_half, rot_deg=rots.get(ref, 0.0),
            pads=comp_pads, active_pad=active_pad, active_gap=active_gap,
            nearest_gap=nearest_gap)
    return BoardPoses(ic_ref, (icx, icy), ic_half, dict(ic_pads), poses)


# --- gold reference (derived FROM the GOOD board) ----------------------------

@dataclass
class GoldPlacement:
    """The reference placement, *derived from the hand-authored GOOD board* — a
    pose-set plus the structural intent the eyeball encoded (columns, chains,
    interchangeable groups). Frozen to ``derived_reference.json`` so the suite and
    its ranking test don't re-read the board each run."""
    part: str
    source: str
    ic_ref: str
    ic_half: float
    poses: dict[str, dict] = field(default_factory=dict)        # ref -> pose dict
    columns: list[dict] = field(default_factory=list)           # aligned cap stacks
    chains: list[dict] = field(default_factory=list)            # series dividers
    interchangeable: list[list[str]] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"part": self.part, "source": self.source, "ic_ref": self.ic_ref,
                "ic_half": round(self.ic_half, 4), "poses": self.poses,
                "columns": self.columns, "chains": self.chains,
                "interchangeable": self.interchangeable}

    @classmethod
    def from_dict(cls, d: dict) -> "GoldPlacement":
        return cls(part=d["part"], source=d.get("source", ""), ic_ref=d["ic_ref"],
                   ic_half=float(d["ic_half"]), poses=d.get("poses", {}),
                   columns=d.get("columns", []), chains=d.get("chains", []),
                   interchangeable=d.get("interchangeable", []))


def _collinear_axis(rels: list[tuple[float, float]]) -> "tuple[str, float, float]":
    """Classify a set of points as a 'vertical'/'horizontal'/'none' line: returns
    (axis, perp_spread_mm, pitch_mm). Vertical ⇒ small x-spread, ordered by y."""
    if len(rels) < 2:
        return ("none", 0.0, 0.0)
    xs = [r[0] for r in rels]
    ys = [r[1] for r in rels]
    x_spread = max(xs) - min(xs)
    y_spread = max(ys) - min(ys)
    if y_spread >= x_spread:                       # vertical-ish
        order = sorted(ys)
        pitch = (max(ys) - min(ys)) / (len(ys) - 1)
        return ("vertical", x_spread, pitch)
    order = sorted(xs)
    pitch = (max(xs) - min(xs)) / (len(xs) - 1)
    return ("horizontal", y_spread, pitch)


def derive_gold(pcb_path: "str | Path", bound, spec: dict, *,
                part: str, source: str) -> GoldPlacement:
    """Derive the gold reference from a (human-judged GOOD) board — step 0 of the
    sprint: the reference is *measured*, never hand-guessed. Detects aligned
    columns (≥2 same-role members on a line), interchangeable groups (same role +
    footprint + identical net set), and series chains (multi-member nets whose
    members form a divider order)."""
    bp = extract_poses(pcb_path, bound, spec)
    poses = {ref: p.to_dict() for ref, p in bp.poses.items()}

    # group companions by (net_role, role)
    groups: dict[tuple[str, str], list[Pose]] = {}
    for p in bp.poses.values():
        groups.setdefault((p.net_role, p.role), []).append(p)

    net_of = _net_map_from_spec(spec)
    fp_of = {str(pp["ref"]): str(pp.get("footprint", "")) for pp in spec.get("parts", [])}

    # COLUMNS = an interchangeable cap group (same footprint + identical net set)
    # placed on a tight line — the VOUT output-cap stack. Restricting to
    # interchangeable groups keeps the FB divider (different net sets) out of the
    # column bucket; it's a chain, classified below.
    columns: list[dict] = []
    interchangeable: list[list[str]] = []
    for (nr, role), members in groups.items():
        if len(members) < 2:
            continue
        netsets = {m.ref: frozenset(net_of.get((m.ref, pn)) for pn in m.pads)
                   for m in members}
        fps = {fp_of.get(m.ref, "") for m in members}
        is_interchangeable = (len(fps) == 1 and len(set(netsets.values())) == 1)
        if not is_interchangeable:
            continue
        axis, perp, pitch = _collinear_axis([m.rel for m in members])
        key = (lambda m: m.rel[1]) if axis == "vertical" else (lambda m: m.rel[0])
        ordered = [m.ref for m in sorted(members, key=key)]
        interchangeable.append(ordered)
        if axis != "none" and perp <= 0.6:           # tight line ⇒ a column
            columns.append({"role": f"{nr}/{role}", "members": ordered,
                            "axis": axis, "perp_spread_mm": round(perp, 3),
                            "pitch_mm": round(pitch, 3)})

    # CHAINS = a series resistor divider: a net with ≥2 companion members that are
    # ALL resistors whose *other* pad lands on DISTINCT nets (true series, e.g.
    # FB: R_top bridges VOUT↔FB, R_bot bridges FB↔GND). Parallel decouplers (CC's
    # R+C, both →GND) and rails (many caps →GND) are excluded by these two tests.
    # Ordered by the rail the member's other pad touches (power rail → GND).
    chains: list[dict] = []
    rail_priority = ["VOUT", "VIN", "VBUS", "PMID", "VSYS", "SYS"]

    def _other_net(ref: str, this_net: str) -> Optional[str]:
        others = {net_of.get((ref, pn)) for pn in bp.poses[ref].pads}
        others.discard(this_net)
        others.discard(None)
        return next(iter(others)) if len(others) == 1 else None

    for net in spec.get("nets", []):
        nm = net["name"]
        members = [str(r) for r, _pad in net.get("nodes", []) if str(r) in bp.poses]
        members = sorted(set(members))
        if len(members) < 2 or not all(m.startswith("R") for m in members):
            continue
        others = {m: _other_net(m, nm) for m in members}
        if any(v is None for v in others.values()):
            continue
        if len(set(others.values())) != len(members):    # not a true series
            continue

        def _rank(ref: str) -> int:
            o = others[ref]
            return rail_priority.index(o) if o in rail_priority else len(rail_priority)
        ordered = sorted(members, key=_rank)
        chains.append({"net": nm, "members_in_order": ordered})

    return GoldPlacement(part=part, source=source, ic_ref=bp.ic_ref,
                         ic_half=bp.ic_half, poses=poses, columns=columns,
                         chains=chains, interchangeable=interchangeable)


# --- the metric suite --------------------------------------------------------

@dataclass
class SuiteScore:
    """One board's score across the suite. Each metric carries its 'better'
    direction so the ranking harness can assert GOOD ≻ BAD without hardcoding it."""
    m1_pose_mm: float = 0.0          # lower better — mean displacement from gold
    m2_tightness: float = 0.0        # lower better — cluster bbox ÷ Σ courtyard
    m3_orient: float = 0.0           # higher better — fraction of pads facing pins
    m4_arrange: float = 0.0          # higher better — column + chain satisfaction
    m6_pin_gap_mm: float = 0.0       # lower better — mean excess decap→pin gap vs gold
    m7_loop_mm: float = 0.0          # lower better — mean decap loop (power+GND-return)
    m5_unconnected: "Optional[int]" = None   # lower better — items left UNROUTED;
    # only set when the board is actually routed (:func:`m5_routability`, FR-gated).
    # M1-M4 are pure-geometry (fast, default); M5 is the routability backstop — a
    # placement M1-M4 bless can still crowd a net so the router can't finish it
    # (the intent realizer's FB, SR-65), which only M5 catches. Kept OUT of
    # ``DIRECTION``/``score_suite`` so the FR-free gates never depend on a route.
    detail: dict = field(default_factory=dict)

    # metric name -> +1 if higher is better, -1 if lower is better
    DIRECTION = {"m1_pose_mm": -1, "m2_tightness": -1, "m3_orient": +1,
                 "m4_arrange": +1, "m6_pin_gap_mm": -1}

    def values(self) -> dict:
        v = {"m1_pose_mm": round(self.m1_pose_mm, 3),
             "m2_tightness": round(self.m2_tightness, 3),
             "m3_orient": round(self.m3_orient, 3),
             "m4_arrange": round(self.m4_arrange, 3),
             "m6_pin_gap_mm": round(self.m6_pin_gap_mm, 3),
             "m7_loop_mm": round(self.m7_loop_mm, 3)}
        if self.m5_unconnected is not None:
            v["m5_unconnected"] = self.m5_unconnected
        return v


def _assign_min_cost(gold_rels: list[tuple[float, float]],
                     cand_rels: list[tuple[float, float]]) -> float:
    """Total displacement of the best 1-1 assignment (brute force for small
    interchangeable groups; greedy fallback above 6)."""
    import itertools
    n = min(len(gold_rels), len(cand_rels))
    if n == 0:
        return 0.0
    if len(gold_rels) <= 6:
        best = math.inf
        for perm in itertools.permutations(range(len(cand_rels)), len(gold_rels)):
            tot = sum(math.dist(gold_rels[i], cand_rels[perm[i]])
                      for i in range(len(gold_rels)))
            best = min(best, tot)
        return best
    used: set[int] = set()
    tot = 0.0
    for g in gold_rels:
        j = min((k for k in range(len(cand_rels)) if k not in used),
                key=lambda k: math.dist(g, cand_rels[k]), default=None)
        if j is None:
            break
        used.add(j)
        tot += math.dist(g, cand_rels[j])
    return tot


def m1_pose(cand: BoardPoses, gold: GoldPlacement) -> "tuple[float, dict]":
    """Mean per-part displacement (mm) from the gold pose, IC-centroid-relative.
    Interchangeable groups are matched by optimal assignment so a valid
    permutation of identical caps is not penalised."""
    interchange = {ref for grp in gold.interchangeable for ref in grp}
    per: dict[str, float] = {}
    total = 0.0
    n = 0
    # interchangeable groups: assignment within the group
    for grp in gold.interchangeable:
        gold_rels = [tuple(gold.poses[r]["rel"]) for r in grp if r in gold.poses]
        cand_rels = [cand.poses[r].rel for r in grp if r in cand.poses]
        cost = _assign_min_cost(gold_rels, cand_rels)
        k = min(len(gold_rels), len(cand_rels))
        if k:
            total += cost
            n += k
            per[f"group:{'/'.join(grp)}"] = round(cost / k, 3)
    # the rest: direct ref match
    for ref, gp in gold.poses.items():
        if ref in interchange or ref not in cand.poses:
            continue
        d = math.dist(tuple(gp["rel"]), cand.poses[ref].rel)
        per[ref] = round(d, 3)
        total += d
        n += 1
    return (total / n if n else 0.0, {"per_part_mm": per})


def _courtyard_area_and_rect(ref: str, footprint: str, rot: float,
                             centroid: tuple[float, float]):
    """(courtyard area mm², world AABB) for a placed part, via the footprint
    catalog. Falls back to a pad-extent bbox when the footprint is unknown."""
    from ..pcb import footprint_geom as geom
    from ..pcb.footprint_geom import FOOTPRINT_CATALOG

    class _P:
        pass
    if footprint in FOOTPRINT_CATALOG:
        p = _P()
        p.footprint = footprint
        p.rotation_deg = rot
        x0, y0, x1, y1 = geom.courtyard_rect_world(p, at=centroid, rot_deg=rot)
        return ((x1 - x0) * (y1 - y0), (x0, y0, x1, y1))
    return (0.0, (centroid[0], centroid[1], centroid[0], centroid[1]))


def m2_tightness(cand: BoardPoses) -> "tuple[float, dict]":
    """Companion-cluster bounding-box area ÷ Σ courtyard areas — a GOLD-FREE
    measure of how loosely the companions are packed (≈1 = touching, larger =
    spread). Independent of the gold positions, so it's a true second opinion."""
    rects = []
    area_sum = 0.0
    for p in cand.poses.values():
        a, rect = _courtyard_area_and_rect(p.ref, p.footprint, p.rot_deg, p.centroid)
        if a > 0:
            rects.append(rect)
            area_sum += a
    if not rects or area_sum <= 0:
        return (0.0, {})
    x0 = min(r[0] for r in rects); y0 = min(r[1] for r in rects)
    x1 = max(r[2] for r in rects); y1 = max(r[3] for r in rects)
    bbox_area = (x1 - x0) * (y1 - y0)
    return (bbox_area / area_sum,
            {"bbox_area_mm2": round(bbox_area, 2), "sum_courtyard_mm2": round(area_sum, 2)})


def m3_orient(cand: BoardPoses, *, tol_mm: float = 0.5) -> "tuple[float, dict]":
    """Fraction of companions whose *active pad* (the one on the IC pin's net) is
    the pad nearest that pin — i.e. the part is oriented toward its pin. Gaps are
    EDGE-to-edge (``extract_poses``), so a wide pad's near edge — not its far
    centre — decides facing. A ``tol_mm`` broadside band lets a near-symmetric cap
    (gaps within tol) pass, so the GOOD board's broadside VIN decoupler is not
    wrongly flagged."""
    faces: dict[str, bool] = {}
    for p in cand.poses.values():
        if p.active_gap is None or p.nearest_gap is None:
            continue
        faces[p.ref] = (p.active_gap - p.nearest_gap) <= tol_mm
    if not faces:
        return (0.0, {})
    frac = sum(1 for v in faces.values() if v) / len(faces)
    return (frac, {"faces": faces})


def m4_arrange(cand: BoardPoses, gold: GoldPlacement) -> "tuple[float, dict]":
    """Structural intent satisfaction: each gold COLUMN's members must stay
    collinear on the same axis (small perpendicular spread), and each CHAIN's
    members must keep their gold spatial order. Mean of per-structure 0..1 scores."""
    scores: list[float] = []
    det: dict = {"columns": [], "chains": []}
    for col in gold.columns:
        members = [m for m in col["members"] if m in cand.poses]
        if len(members) < 2:
            continue
        rels = [cand.poses[m].rel for m in members]
        axis, perp, _pitch = _collinear_axis(rels)
        # 1.0 when perfectly aligned on the gold axis; decays with perp spread
        ok_axis = (axis == col["axis"])
        s = max(0.0, 1.0 - perp / 1.5) if ok_axis else 0.0
        scores.append(s)
        det["columns"].append({"role": col["role"], "axis": axis,
                               "perp_spread_mm": round(perp, 3), "score": round(s, 3)})
    for ch in gold.chains:
        order = [m for m in ch["members_in_order"] if m in cand.poses]
        if len(order) < 2:
            continue
        # gold order projected on the chain's principal direction must be preserved
        rels = [cand.poses[m].rel for m in order]
        axis, _perp, _pitch = _collinear_axis(rels)
        proj = (lambda r: r[1]) if axis == "vertical" else (lambda r: r[0])
        vals = [proj(r) for r in rels]
        mono = all(vals[i] <= vals[i + 1] for i in range(len(vals) - 1)) or \
               all(vals[i] >= vals[i + 1] for i in range(len(vals) - 1))
        s = 1.0 if mono else 0.0
        scores.append(s)
        det["chains"].append({"net": ch["net"], "order_preserved": mono,
                              "score": s})
    # No column/chain intent ⇒ vacuously satisfied (1.0), not "broken" (0.0).
    return (sum(scores) / len(scores) if scores else 1.0, det)


def m6_pin_gap(cand: BoardPoses, gold: GoldPlacement) -> "tuple[float, dict]":
    """Per-decap proximity to the pin it bypasses — the mean EXCESS edge-to-edge
    gap over the GOLD board, across the companions that actually decouple an IC pin.

    Each pin-bypassing companion carries an ``active_gap`` (its net pad's edge to
    the bound IC pin's edge); the gold freezes the hand's gaps (decaps tucked hard
    against the pins). This metric is the mean of ``max(0, cand_gap − gold_gap)`` —
    how much LOOSER than the hand each decap sits (lower better; 0 = every decap is
    at-or-tighter than the gold). Floored at 0 because the intent is "keep decaps
    close": a cap *tighter* than the hand is not a defect.

    It is the signal M2 + M3 miss. M2 (cluster bbox ÷ Σ courtyard) rewards huddling
    caps together, which on a BRACKETED layout (caps on opposite IC faces, each
    hugging its own pin) pulls every cap AWAY from its pin while LOWERING M2 — so M2
    can call the worse board "tighter" (measured on ams1117, design/
    placer_vs_nonswitcher_golds_2026-06-22.md). M3 only checks that the net pad
    FACES the pin, not how far it sits. This measures the distance directly.

    Output caps with no IC pin (``active_gap is None`` — e.g. the VOUT stack) don't
    bypass a pin and are governed by M4 (column), so they're excluded here.
    Interchangeable companions are matched by sorted gap so a valid permutation of
    identical caps is not penalised, mirroring M1's optimal assignment."""
    interchange = {ref for grp in gold.interchangeable for ref in grp}

    def _gold_gap(ref: str) -> "Optional[float]":
        return gold.poses.get(ref, {}).get("active_gap")

    def _cand_gap(ref: str) -> "Optional[float]":
        p = cand.poses.get(ref)
        return None if p is None else p.active_gap

    excess: dict[str, float] = {}
    # interchangeable groups: pair sorted gaps (permutation-invariant)
    for grp in gold.interchangeable:
        gg = sorted(g for g in (_gold_gap(r) for r in grp) if g is not None)
        cg = sorted(c for c in (_cand_gap(r) for r in grp) if c is not None)
        for i in range(min(len(gg), len(cg))):
            excess[f"group:{'/'.join(grp)}#{i}"] = max(0.0, cg[i] - gg[i])
    # the rest: direct ref match (the binder binds ref→pin identically on both
    # boards, so a same-ref comparison is the honest gap-to-its-own-pin measure)
    for ref in gold.poses:
        if ref in interchange:
            continue
        gg, cg = _gold_gap(ref), _cand_gap(ref)
        if gg is None or cg is None:
            continue
        excess[ref] = max(0.0, cg - gg)

    if not excess:
        return (0.0, {})
    mean = sum(excess.values()) / len(excess)
    return (mean, {"excess_mm": {k: round(v, 4) for k, v in excess.items()},
                   "n": len(excess)})


_GND_ROLES = {"GND", "PGND", "AGND", "VSS", "DGND", "GNDA", "GNDD"}


def m7_loop(pcb_path: "str | Path", bound, spec: dict, cand: BoardPoses
            ) -> "tuple[float, dict]":
    """Mean decoupling-LOOP length (mm) per pin-bypassing decap — the metric M6
    (power leg only) is blind to.

    A decap's high-frequency decoupling loop closes **through the DEVICE**: device
    power pin → cap power pad → cap GND pad → device GND pin → back into the die.
    So the loop = the **power leg** (active pad → bypassed IC pin, = M6's
    ``active_gap``) PLUS the **GND leg measured to the DEVICE's nearest GND pin** —
    NOT to a ground-plane stitch via. That distinction is the whole point: a via to
    the plane has its own inductance and the plane is not a zero-impedance return at
    the frequencies decoupling targets, so "the GND pad has a via nearby" does NOT
    shorten the decoupling loop. Measuring the loop to the stitch via was a Goodhart
    escape — it let a cap sit far from the device's GND pin while the number looked
    short. The honest objective is: **tighten the decap to the device's power AND
    ground pins.** Lower = tighter loop ≈ lower parasitic loop inductance.

    Reported (absolute mm, like M5), not gold-relative-gated. The loop is what HPWL
    (per-net length, no cross-net term) and the router-with-a-GND-plane
    (via-to-plane makes GND trivially "connected") both miss — see
    design/placer_vs_nonswitcher_golds_2026-06-22.md."""
    from silkrein.analysis.analysis.pdn import _parse_pads
    from silkrein.core import sexpr

    doc = sexpr.load(Path(pcb_path))
    pads = {k: v.world_at for k, v in _parse_pads(doc).items()}
    net_of = {(str(r), str(pd)): n["name"]
              for n in spec.get("nets", []) for (r, pd) in n.get("nodes", [])}
    is_gnd = lambda nm: (nm or "").upper() in _GND_ROLES
    ic = bound.ic_ref
    # The decoupling return is the DEVICE's own GND pin(s) — the loop closes through
    # the die, not through a plane via (which has its own L and is not the HF return).
    dev_gnd = [pads[(ic, pd)] for (r, pd), nm in net_of.items()
               if r == ic and is_gnd(nm) and (ic, pd) in pads]

    loops: dict[str, float] = {}
    for ref, pose in cand.poses.items():
        if pose.active_gap is None:                 # only pin-bypassing decaps
            continue
        gnd_pads = [pd for (r, pd), nm in net_of.items()
                    if r == ref and is_gnd(nm) and (ref, pd) in pads]
        if not gnd_pads or not dev_gnd:
            continue
        cw = pads[(ref, gnd_pads[0])]
        gnd_leg = min(math.dist(cw, g) for g in dev_gnd)
        loops[ref] = pose.active_gap + gnd_leg
    if not loops:
        return (0.0, {})
    mean = sum(loops.values()) / len(loops)
    return (mean, {"loop_mm": {k: round(v, 3) for k, v in loops.items()},
                   "device_gnd_pins": len(dev_gnd)})


def score_suite(pcb_path: "str | Path", bound, spec: dict,
                gold: GoldPlacement) -> SuiteScore:
    """Score a board across the fast suite (M1-M4, pure geometry). No single
    headline — the caller / ranking test reads the named metrics. M5 (routability)
    is separate (:func:`m5_routability`) because it actually routes the board."""
    cand = extract_poses(pcb_path, bound, spec)
    m1, d1 = m1_pose(cand, gold)
    m2, d2 = m2_tightness(cand)
    m3, d3 = m3_orient(cand)
    m4, d4 = m4_arrange(cand, gold)
    m6, d6 = m6_pin_gap(cand, gold)
    m7, d7 = m7_loop(pcb_path, bound, spec, cand)
    return SuiteScore(m1_pose_mm=m1, m2_tightness=m2, m3_orient=m3, m4_arrange=m4,
                      m6_pin_gap_mm=m6, m7_loop_mm=m7,
                      detail={"m1": d1, "m2": d2, "m3": d3, "m4": d4,
                              "m6": d6, "m7": d7})


# --- M5: routability (FR-gated — actually routes the board) -------------------

def m5_routability(pcb_path: "str | Path", bound, circuit, recipe, *,
                   backend=None, cli=None, out_pcb: "Optional[str | Path]" = None,
                   timeout_s: float = 300.0) -> "tuple[Optional[int], dict]":
    """**M5 — the routability backstop.** Route the *placed* board through the
    standard recipe flow (pin/SW escapes + return vias → Freerouting → the recipe's
    local power-island pours → refill → DRC) and return its **distance from floor 0**
    — ``unconnected_items + DRC_errors`` (lower better; 0 = fully connected AND
    DRC-error-clean, the capstone's bar). A placement that routes but only by
    squeezing a clearance is *not* floor-0, so DRC errors count too.

    This is the metric M1-M4 cannot be: those are pure geometry, so a placement they
    bless — tight, oriented, axis-true, DRC-clean *unrouted* — can still crowd a net
    badly enough that the router can't finish it. The intent realizer's bare-courtyard
    pack does exactly that to the FB feedback divider on tps61235 (floor-0 → 1, SR-65);
    only routing the board surfaces it. Heavyweight (a full FR route, needs Java 25
    for FR 2.2.4) and stochastic, so it lives behind the ``@freerouting`` marker and
    is NOT part of :func:`score_suite`. Returns ``(None, {...})`` if the route can't
    run (no backend / FR error) so a caller can skip rather than fail spuriously."""
    from silkrein.core.cli import KiCadCli
    from silkrein.route.autorouter import FreeroutingJarBackend, autoroute
    from silkrein.route.autorouter.fixed_wiring import (
        stamp_fixed_wiring_file,
        stamp_zone_pours_file,
    )

    from . import generate_return_vias, generate_sw_escape
    from .hot_loop import local_power_pour_specs

    pcb = Path(pcb_path)
    cli = cli or KiCadCli()
    backend = backend or FreeroutingJarBackend()
    ok, why = backend.available()
    if not ok:
        return (None, {"ok": False, "reason": why})

    sw = generate_sw_escape(bound, circuit, pcb)          # [] when no wide SW pad
    stamp_fixed_wiring_file(pcb, sw,
                            generate_return_vias(bound, circuit, pcb, cli=cli))
    routed = Path(out_pcb) if out_pcb else pcb.with_suffix(".routed.kicad_pcb")
    out = autoroute(pcb, backend, options={"threads": 1, "passes": 25},
                    timeout_s=timeout_s, out_pcb=routed)
    if not out.get("ok"):
        return (None, {"ok": False, "stage": out.get("stage"),
                       "reason": out.get("reason")})

    roles = list(getattr(recipe, "local_power_pours", []) or [])
    frag: dict = {}
    if roles:
        pours = local_power_pour_specs(circuit, routed, roles, margin_mm=0.5)
        stamp_zone_pours_file(routed, pours)
        cli.refill_zones(routed, rules_from=(routed, pcb))
        # SR-612: the pours emit at island_removal_mode 0, so orphan fill slivers
        # no longer pollute unconnected_items (and hence this metric). The
        # phase-18 fragmentation signal moves to its own channel: per-net
        # filled-island counts, >1 = the pour couldn't form one island.
        from .hot_loop import pour_fragmentation
        frag = pour_fragmentation(routed, [p["net"] for p in pours])
    res = cli.drc(routed, report_path=routed.with_suffix(".drc.json"),
                  schematic_parity=False, rules_from=(routed, pcb))
    from silkrein.core.run_report import no_report_reason, read_report
    if (rep := read_report(res)) is None:
        return None, {"ok": False, "stage": "drc", "reason": no_report_reason(res)}
    unc = rep.get("unconnected_items", []) or []
    errs = [v for v in rep.get("violations", []) if v.get("severity") == "error"]
    descs = [it.get("description", "") for u in unc for it in u.get("items", [])]
    edescs = [v.get("description", "") for v in errs]
    # The metric is distance-from-floor-0: floor 0 means BOTH fully connected AND
    # DRC-error-clean (the capstone's bar), so an over-tight placement that routes
    # but only by squeezing a clearance is still not floor-0.
    detail = {"ok": True, "unconnected": len(unc), "drc_errors": len(errs),
              "residue": (descs + edescs)[:6]}
    if frag:
        detail["pour_islands"] = frag
        detail["pour_fragmented"] = sorted(n for n, k in frag.items() if k > 1)
    return (len(unc) + len(errs), detail)

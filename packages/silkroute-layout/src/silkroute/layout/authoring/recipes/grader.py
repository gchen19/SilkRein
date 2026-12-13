"""Phase 17 D6 — the recipe reproduction grader + anti-Goodhart gate.

``grade_recipe_compliance(pcb, bound, circuit)`` measures, on an emitted board,
the *gradeable electrical* outcome of a layout recipe — **not** visual
resemblance to the datasheet figure (the Goodhart trap the kickoff warns about):

* **hot-loop mounting inductance** (the headline) — per hot-loop companion, the
  closed-form :func:`analysis.ac_pdn.mounting_loop_inductance` from the *achieved*
  pin→cap horizontal run (nearest cap pad → IC pin) + cap→return-via run. The
  datasheet's whole point is minimising this loop; D2's anchoring shortens the
  pin→cap term, so the recipe board should score lower than its unconstrained
  build. This is the anti-Goodhart metric.
* **companion proximity** — achieved nearest-pad→pin distance vs each companion's
  ``max_dist_mm`` budget.
* **pour presence** — which of the recipe's per-net/per-layer pours (D5) actually
  landed.

The acceptance gate (:func:`compare_grades`) is *relative*: a recipe board must
**beat its own unconstrained autoroute/placement** on the loop inductance (↓) and
pour coverage (↑) — resemblance is never the test. The grader is deterministic
and needs no routing (it reads placed pads, vias, and zones), so it runs in the
inner loop; the route-level metrics (C5 reference-plane continuity, SW↔I2C
clearance) are a Freerouting-tier follow-up.
"""
from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

from silkroute.analysis.analysis.ac_pdn import (
    ReturnPlane,
    mounting_loop_inductance,
    parse_capacitance,
    resolve_return_plane,
)
from silkroute.analysis.analysis.impedance import parse_stackup
from silkroute.analysis.analysis.pdn import _parse_pads
from silkroute.core import sexpr
from silkroute.core.unrun_check import unrun

from ..pcb.board_net_names import spec_keyed
from .schema import GROUND_ROLE_ALIASES, SIDE_OCTANTS, octant_distance, side_octant

#: Last-resort cap→return distance, used only when a companion has NO return via
#: AND no resolvable IC ground pad to run back to (SR-1351). It is also the common
#: normalising return for ``hot_loop_placement_inductance_nh`` (SR-1347), where any
#: constant would do — it cancels, leaving only the pin→cap run that placement
#: controls.
#:
#: It is NOT a model of an unstitched board's return. Measured over 46 companions
#: on 3 fixtures (SR-1351): where the real on-layer run is resolvable it is
#: **5.1×–19.2× this value** (median 9.8×), so charging it to a board with no via
#: and no pour credits it with the best case a well-stitched board achieves.
_DEFAULT_CAP_TO_VIA_MM = 0.5
# SR-1144 retired ``_DEFAULT_PLANE_DEPTH_MM = 0.2`` ("F.Cu → nearest inner plane on
# a typical 4-layer"). The loop height is DERIVED per board now — see
# :func:`board_return_plane` — and a caller that wants a fixed height passes it
# explicitly, so there is no default worth naming.


def _tri_area(a, b, c) -> float:
    """Absolute area of triangle (a, b, c) — pads as (x, y) in mm."""
    return abs((b[0] - a[0]) * (c[1] - a[1])
               - (c[0] - a[0]) * (b[1] - a[1])) / 2.0


def _loop_area_mm2(pts: list[tuple[float, float]]) -> float:
    """Enclosed area of a loop polygon, fan-triangulated from ``pts[0]`` with
    **absolute** (non-signed) triangle areas.

    Deliberately *not* the shoelace sum: shoelace lets a self-intersecting
    ("bowtie") loop cancel to a small area — a reversed cap (its power pad near
    the IC ground pin and vice-versa) would then score *better*, a Goodhart
    hole. Summing |triangles| instead means a reversed/ill-formed loop scores
    *larger*, so the metric penalises bad orientation rather than rewarding it."""
    return sum(_tri_area(pts[0], pts[i], pts[i + 1])
               for i in range(1, len(pts) - 1))


def _loop_perimeter_mm(pts: list[tuple[float, float]]) -> float:
    return sum(math.hypot(pts[(i + 1) % len(pts)][0] - pts[i][0],
                          pts[(i + 1) % len(pts)][1] - pts[i][1])
               for i in range(len(pts)))


# T2b/Tier B — proximity FLOOR. A companion's achieved pin→cap distance is bounded
# below by geometry: the cap must escape the IC courtyard along the pin's edge
# normal, its courtyard clearing the IC's. ``_FLOOR_GAP_MM = 0`` ⇒ courtyards just
# touching (already ≥0.5 mm body-to-body from the 0.25 mm courtyard margins each) =
# the absolute DRC-min any placer could achieve. A budget *below* this floor is
# physically unreachable for the cap size, not a placer miss.
_FLOOR_GAP_MM = 0.0
# How far above the physical floor still counts as "the placer landed the cap AT
# its floor" — the placer's routing gap (rel_anchor_gap 0.5 mm) + courtyard slack.
# A sub-floor budget is only excused (floor_limited) when the cap is *also* this
# tight; a cap the placer laned far stays a genuine miss (anti-Goodhart: an
# absurdly tight budget can't auto-pass without the placer actually delivering).
_FLOOR_REACH_MM = 0.75


def _escape_floor_mm(pin, ic_center, ic_half, comp_half, facepad, comp_center,
                     *, gap: float = _FLOOR_GAP_MM) -> float:
    """Package-intrinsic minimum pin→face-pad distance (mm).

    Mirrors the placer's ``_pin_local_target`` courtyard-clear floor: the cap
    escapes along the outward normal of the IC courtyard edge nearest the pin,
    so the distance is (pin → IC courtyard far edge) + ``gap`` + (comp courtyard
    reach along the normal + the face pad's offset toward the pin). Independent of
    where the cap was actually placed (``comp_center`` only sets the intrinsic
    face-pad offset ``facepad − comp_center``)."""
    px, py = pin
    cx, cy = ic_center
    hw, hh = ic_half
    ux, uy = min(
        ((px - (cx - hw), (-1.0, 0.0)), ((cx + hw) - px, (1.0, 0.0)),
         (py - (cy - hh), (0.0, -1.0)), ((cy + hh) - py, (0.0, 1.0))),
        key=lambda t: t[0])[1]
    ic_reach = abs(ux) * hw + abs(uy) * hh
    comp_reach = abs(ux) * comp_half[0] + abs(uy) * comp_half[1]
    pin_u = px * ux + py * uy
    ic_far_u = (cx * ux + cy * uy) + ic_reach
    fo_u = (facepad[0] - comp_center[0]) * ux + (facepad[1] - comp_center[1]) * uy
    return (ic_far_u - pin_u) + gap + comp_reach + fo_u


def _parse_footprint_placements(text: str) -> dict[str, tuple[float, float, float]]:
    """ref → (x, y, rot_deg) from each footprint header's own ``(at …)``."""
    out: dict[str, tuple[float, float, float]] = {}
    for blk in text.split("(footprint ")[1:]:
        at = re.search(r"\(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\)", blk)
        ref = re.search(r'\(property "Reference" "([^"]+)"', blk)
        if at and ref:
            out[ref.group(1)] = (float(at.group(1)), float(at.group(2)),
                                 float(at.group(3) or 0.0))
    return out


def _proximity_floor(crt_half, placements, fp_of, pin_world, facepad_world,
                     ic_ref: str, comp_ref: str) -> Optional[float]:
    """The package-intrinsic pin→cap floor for ``comp_ref`` anchored on ``ic_ref``,
    or None when the geometry (catalog entry / placement) is unavailable."""
    if crt_half is None:
        return None
    from types import SimpleNamespace
    try:
        icx, icy, icr = placements[ic_ref]
        cpx, cpy, cpr = placements[comp_ref]
        ic_half = crt_half(SimpleNamespace(footprint=fp_of[ic_ref], rotation_deg=icr))
        comp_half = crt_half(SimpleNamespace(footprint=fp_of[comp_ref], rotation_deg=cpr))
    except Exception:
        return None
    return _escape_floor_mm(pin_world, (icx, icy), ic_half, comp_half,
                            facepad_world, (cpx, cpy))


@dataclass
class CompanionGrade:
    ref: str
    ic_ref: str
    net: str
    ic_pin: Optional[str]
    role: str
    on_hot_loop: bool
    pin_to_cap_mm: Optional[float] = None
    cap_to_via_mm: Optional[float] = None
    # SR-1347: was ``cap_to_via_mm`` MEASURED (a real return via on this cap's
    # ground net) or is it the ``_DEFAULT_CAP_TO_VIA_MM`` fallback? A board with
    # no return via anywhere on the net has an unbounded return, not a 0.5 mm
    # one, so the fallback is an assumption and must not read as a measurement.
    cap_to_via_measured: bool | None = None
    #: SR-1351 — ``via`` (a real return via on this cap's ground net), ``on_layer``
    #: (no via anywhere on the net, so the return runs on the signal layer back to
    #: the IC's nearest ground pad) or ``assumed`` (neither resolvable — the
    #: ``_DEFAULT_CAP_TO_VIA_MM`` last resort).
    cap_to_via_source: str | None = None
    max_dist_mm: Optional[float] = None
    within_budget: Optional[bool] = None
    # Tier B — the package-intrinsic proximity floor (the closest this cap size can
    # physically sit to its pin on this IC) + whether the budget is sub-floor AND
    # the placer reached it (so an unreachable budget stops reading as a miss).
    proximity_floor_mm: Optional[float] = None
    floor_limited: Optional[bool] = None
    within_budget_or_floor: Optional[bool] = None
    mounting_loop_nh: Optional[float] = None
    # T2b commutation-loop AREA — the enclosed loop IC-power-pin → cap-power-pad
    # → cap-ground-pad → IC-ground-pin (route-free, placed pads only). Captures
    # the orientation/return geometry the 1-D ``mounting_loop_nh`` sum misses.
    loop_area_mm2: Optional[float] = None
    loop_perimeter_mm: Optional[float] = None
    # T5 between-pins: the second pad's distance to the second pin, and the bridge
    # span (pin→pad + pad2→pin2) — the bare pin-to-pin commutation loop the
    # between-pins anchor minimises. None unless the recipe declared ``between``.
    between_pin: Optional[str] = None
    second_pad_to_pin_mm: Optional[float] = None
    bridge_span_mm: Optional[float] = None


@dataclass
class PourGrade:
    net: str
    layer: str
    present: bool


@dataclass
class CapOrderGrade:
    """T2c — input bulk+decouple ordering on one net (BQ §11 pt 1 / TPS §10.1):
    the bulk (larger-capacitance) cap must sit FARTHER from the pin than the inner
    decoupler. Graded by capacitance value, not the bound ``order`` (the binder
    fans a multi-cap net to every companion role, so ``order`` can't tell them
    apart — capacitance can)."""
    net: str
    ic_pin: Optional[str]
    inner_ref: str          # smallest-capacitance cap (the inner decoupler)
    outer_ref: str          # largest-capacitance cap (the bulk reservoir)
    inner_mm: float
    outer_mm: float
    ordered_ok: bool        # the bulk cap is farther from the pin than the inner


@dataclass
class RecipeGrade:
    ic_ref: str
    ic_value: str
    companions: list[CompanionGrade] = field(default_factory=list)
    hot_loop_inductance_nh: float = 0.0     # Σ mounting loop over hot-loop companions
    hot_loop_area_mm2: float = 0.0          # T2b: Σ enclosed commutation-loop area
    hot_loop_perimeter_mm: float = 0.0      # T2b: Σ loop perimeter (secondary)
    # SR-1347 — how much of ``hot_loop_inductance_nh`` rests on a real return via.
    # ``hot_loop_placement_inductance_nh`` re-sums the same companions under one
    # common idealised return, so two boards are comparable on the part of the
    # loop PLACEMENT owns even when only one of them is stitched.
    hot_loop_return_measured: int = 0
    hot_loop_return_total: int = 0
    #: SR-1351 — how each hot-loop companion's return distance was established:
    #: ``{"via": n, "on_layer": n, "assumed": n}``. ``on_layer`` is a measurement
    #: (the run back to the IC's ground pad on a board with no stitch), NOT the
    #: old 0.5 mm assumption; only ``assumed`` is a guess.
    hot_loop_return_sources: dict = field(default_factory=dict)
    hot_loop_placement_inductance_nh: float = 0.0
    # SR-1347 — the OTHER fallback in the loop model. ``board_return_plane`` already
    # says whether the layer it picked actually carries a ground pour; the grader
    # used to keep only the depth and drop that line.
    return_plane_depth_mm: float | None = None
    return_plane_ground_pour: bool | None = None
    return_plane_provenance: str | None = None
    companions_within_budget: int = 0
    companions_within_budget_or_floor: int = 0   # Tier B: + sub-floor budgets met
    companions_with_budget: int = 0
    pours: list[PourGrade] = field(default_factory=list)
    pours_present: int = 0
    pours_total: int = 0
    cap_orderings: list[CapOrderGrade] = field(default_factory=list)  # T2c
    cap_orderings_respected: int = 0
    cap_orderings_total: int = 0
    # T2c (§11 pt 5): nearest distance from an inductor companion's pad on the
    # OUTPUT net to an output cap's pad on that net — the datasheet's "inductor
    # input pin near the SYS-cap positive terminals". None when the recipe has no
    # inductor + output companion pair. Recipe-agnostic (reads the inductor's
    # output-net pad whether it is anchored to SW or to the output pin).
    inductor_to_output_mm: Optional[float] = None
    bridge_span_mm: Optional[float] = None  # Σ bridge span over between-pins companions

    @property
    def hot_loop_return_provenance(self) -> str:
        """How this board's hot loop closes: ``via`` | ``on_layer`` | ``assumed``
        | ``mixed`` | ``none``.

        SR-1347 introduced this to stop a stitched board being compared against an
        unstitched one as if the two were like-for-like. SR-1351 renamed the values
        once the unstitched case stopped being a guess: ``on_layer`` is a real
        measurement of a genuinely worse return path, not an assumption, and only
        ``assumed`` is a fallback now.

        ``none`` means no hot-loop companion carried a return distance at all —
        the state a synthetic :class:`RecipeGrade` is in, and the reason two such
        grades still compare as like-for-like.
        """
        if self.hot_loop_return_total == 0:
            return "none"
        seen = {k for k, v in self.hot_loop_return_sources.items() if v}
        if len(seen) == 1:
            return next(iter(seen))
        if not seen:                       # counters set without the source map
            return "via" if self.hot_loop_return_measured else "assumed"
        return "mixed"

    def summary(self) -> dict:
        return {
            "ic": self.ic_ref, "ic_value": self.ic_value,
            "hot_loop_inductance_nh": round(self.hot_loop_inductance_nh, 4),
            "hot_loop_area_mm2": round(self.hot_loop_area_mm2, 4),
            "hot_loop_perimeter_mm": round(self.hot_loop_perimeter_mm, 4),
            "hot_loop_placement_inductance_nh":
                round(self.hot_loop_placement_inductance_nh, 4),
            "hot_loop_return": (f"{self.hot_loop_return_measured}/"
                                f"{self.hot_loop_return_total} via "
                                f"({self.hot_loop_return_provenance})"),
            "hot_loop_return_sources": dict(self.hot_loop_return_sources),
            "return_plane_provenance": self.return_plane_provenance,
            "companions_within_budget":
                f"{self.companions_within_budget}/{self.companions_with_budget}",
            "companions_within_budget_or_floor":
                f"{self.companions_within_budget_or_floor}/{self.companions_with_budget}",
            "pours_present": f"{self.pours_present}/{self.pours_total}",
            "cap_orderings_respected":
                f"{self.cap_orderings_respected}/{self.cap_orderings_total}",
            "inductor_to_output_mm": (round(self.inductor_to_output_mm, 4)
                                      if self.inductor_to_output_mm is not None
                                      else None),
            "bridge_span_mm": (round(self.bridge_span_mm, 4)
                               if self.bridge_span_mm is not None else None),
        }

    def to_dict(self) -> dict:
        return {
            "ic_ref": self.ic_ref, "ic_value": self.ic_value,
            "summary": self.summary(),
            "companions": [asdict(c) for c in self.companions],
            "pours": [asdict(p) for p in self.pours],
            "cap_orderings": [asdict(o) for o in self.cap_orderings],
        }


def _parse_vias_by_net(pcb_text: str) -> dict[str, list[tuple[float, float]]]:
    """net name → via centres (mm), for the cap→return-via term.

    Format-robust like :func:`_zones`: handles BOTH the emitter's numeric
    ``(net N)`` via form (resolved via ``id_to_name``) and the canonical pcbnew /
    kicad-cli name form ``(net "X")`` (a hand-authored gold board or a refilled
    routed board carries name-form vias — the old numeric-only regex read them as
    ZERO, so a gold board's real SW via stitch fell to a false MISS)."""
    id_to_name = {int(m.group(1)): m.group(2)
                  for m in re.finditer(r'\(net\s+(\d+)\s+"([^"]*)"\)', pcb_text)}
    out: dict[str, list[tuple[float, float]]] = {}
    for blk in pcb_text.split("(via")[1:]:
        head = blk[:400]
        at = re.search(r"\(at\s+([-\d.]+)\s+([-\d.]+)\)", head)
        if not at:
            continue
        nm = re.search(r'\(net\s+"([^"]+)"\)', head)          # canonical name-form
        if nm:
            name = nm.group(1)
        else:
            nid = re.search(r"\(net (\d+)\)", head)            # emitter id-form
            name = id_to_name.get(int(nid.group(1))) if nid else None
        if name:
            out.setdefault(name, []).append(
                (float(at.group(1)), float(at.group(2))))
    return out


def _zones(pcb_text: str) -> set[tuple[str, str]]:
    """``{(net_name, layer)}`` for every copper zone, format-robust.

    Handles BOTH the emitter's ``(net N) (net_name "X") (layer "Y")`` triple AND
    the canonical pcbnew / kicad-cli form ``(net "X") … (layer "Y")`` (name-form
    net, the shape a refilled/routed board or a hand-authored gold board carries).
    The old regex matched only the emitter triple, so a gold/refilled board's
    pours read as ZERO zones → ``has_copper`` False → the copper tier (and the
    pour-aware conductor check) wrongly fell to N/A on real poured ground truth.
    A zone may declare multiple layers (``(layers "F.Cu" "B.Cu")``) → one pair
    each."""
    out: set[tuple[str, str]] = set()
    for blk in pcb_text.split("(zone")[1:]:
        head = blk.split("(polygon")[0][:1000]
        nm = re.search(r'\(net\s+"([^"]*)"\)', head)          # canonical name-form
        if nm:
            name = nm.group(1)
        else:
            nnm = re.search(r'\(net_name\s+"([^"]*)"\)', head)  # emitter form
            name = nnm.group(1) if nnm else None
        if not name:
            continue
        lm = re.search(r'\(layers?\s+("[^"]+"(?:\s+"[^"]+")*)\)', head)
        if not lm:
            continue
        for ly in re.findall(r'"([^"]+)"', lm.group(1)):
            out.add((name, ly))
    return out


def ground_pour_layers(pcb_text: str) -> set[str]:
    """Layer names carrying a **ground** pour, from the board's own zones."""
    return {ly for (net, ly) in _zones(pcb_text)
            if net.rsplit("/", 1)[-1].upper() in GROUND_ROLE_ALIASES}


def board_return_plane(pcb_path: str | Path, pcb_text: str | None = None,
                       *, signal_layer: str = "F.Cu") -> ReturnPlane:
    """Where a ``signal_layer`` commutation loop closes on *this* board (SR-1144).

    Reads the emitted ``(setup (stackup …))`` for the true copper/dielectric
    heights and the board's own zones for which layers are ground-poured, then
    hands both to :func:`analysis.ac_pdn.resolve_return_plane`. Pass ``pcb_text``
    when the caller already has the file contents to avoid a second read.

    The result carries a ``provenance`` line; graders should surface it rather
    than quietly presenting a fallback as a measurement.
    """
    pcb_path = Path(pcb_path)
    text = pcb_text if pcb_text is not None else pcb_path.read_text()
    return resolve_return_plane(parse_stackup(pcb_path),
                                ground_pour_layers(text),
                                signal_layer=signal_layer)


def _ref_pad_on_net(circuit, net_name: str, ref: str) -> Optional[str]:
    for n in circuit.nets:
        if n.name == net_name:
            for (r, pad) in n.nodes:
                if r == ref:
                    return str(pad)
    return None


def _ic_pads_on_net(circuit, pads, ic_ref: str, net_name: str) -> list:
    """The IC's parsed pads that sit on ``net_name`` (for the loop's return vertex)."""
    out = []
    for n in circuit.nets:
        if n.name == net_name:
            for (r, pad) in n.nodes:
                if r == ic_ref:
                    p = pads.get((ic_ref, str(pad)))
                    if p is not None:
                        out.append(p)
    return out


def _ref_ground_net(circuit, ref: str, exclude_net: str) -> Optional[tuple[str, str]]:
    for n in circuit.nets:
        if n.name == exclude_net:
            continue
        if n.name.rsplit("/", 1)[-1].upper() in GROUND_ROLE_ALIASES:
            for (r, pad) in n.nodes:
                if r == ref:
                    return str(pad), n.name
    return None


def grade_recipe_compliance(
    pcb_path: "str | Path",
    bound,
    circuit,
    *,
    plane_depth_mm: float | None = None,
) -> RecipeGrade:
    """Grade one :class:`~.binder.BoundRecipe` against an emitted board.

    Reads placed pads / vias / zones (no routing). Per companion: the achieved
    pin→cap distance, its mounting-loop inductance, and the budget check; plus
    pour presence. ``hot_loop_inductance_nh`` (Σ over companions on hot-loop nets)
    is the anti-Goodhart figure of merit.

    ``plane_depth_mm=None`` (the default since SR-1144) derives the loop height from
    *this board* — its emitted stackup and its ground pours, via
    :func:`board_return_plane` — instead of assuming a 0.2 mm inner plane. Pass a
    float to pin it (e.g. to compare two boards on identical geometry).
    """
    pcb_path = Path(pcb_path)
    text = pcb_path.read_text()
    _rp = board_return_plane(pcb_path, text) if plane_depth_mm is None else None
    if _rp is not None:
        plane_depth_mm = _rp.depth_mm
    pads = _parse_pads(sexpr.load(pcb_path))
    vias, zones = spec_keyed(circuit, text, _parse_vias_by_net(text), _zones(text))  # SR-3170
    hot = set(bound.hot_loop_nets)
    # Tier B proximity floor: placed footprint poses + per-footprint courtyard
    # half-extents (catalog-derived). Lazy import dodges the placer import cycle;
    # the catalog is the same dict the emitter/tests populate.
    placements = _parse_footprint_placements(text)
    fp_of = {p.ref: p.footprint for p in getattr(circuit, "parts", [])}
    try:
        from ..pcb.footprint_geom import courtyard_size_half_extents as _crt_half  # SR-1901
    except Exception:
        _crt_half = None

    grade = RecipeGrade(ic_ref=bound.ic_ref, ic_value=bound.ic_value)
    # SR-1347 — SR-1144 already derives WHERE the loop closes and says how it knows;
    # the grader used to keep the depth and drop the provenance with it.
    if _rp is not None:
        grade.return_plane_depth_mm = _rp.depth_mm
        grade.return_plane_ground_pour = _rp.ground_pour
        grade.return_plane_provenance = _rp.provenance
    seen: set[tuple[str, str]] = set()
    for bc in bound.companions:
        if (bc.ref, bc.net) in seen:
            continue
        seen.add((bc.ref, bc.net))
        cg = CompanionGrade(
            ref=bc.ref, ic_ref=bc.ic_ref, net=bc.net, ic_pin=bc.ic_pin,
            role=bc.role, on_hot_loop=bc.net in hot, max_dist_mm=bc.max_dist_mm)

        ic_pad = pads.get((bc.ic_ref, str(bc.ic_pin))) if bc.ic_pin else None
        comp_pad_num = _ref_pad_on_net(circuit, bc.net, bc.ref)
        comp_pad = pads.get((bc.ref, comp_pad_num)) if comp_pad_num else None
        if ic_pad and comp_pad:
            cg.pin_to_cap_mm = math.hypot(comp_pad.world_at[0] - ic_pad.world_at[0],
                                          comp_pad.world_at[1] - ic_pad.world_at[1])
            if bc.max_dist_mm is not None:
                cg.within_budget = cg.pin_to_cap_mm <= bc.max_dist_mm
                grade.companions_with_budget += 1
                grade.companions_within_budget += int(cg.within_budget)

                # Tier B — the package-intrinsic floor. A companion that lands at
                # its physical floor with a *sub-floor* budget is doing the best
                # the cap size allows, so it should not read as a proximity miss.
                cg.within_budget_or_floor = cg.within_budget
                cg.floor_limited = False
                floor = _proximity_floor(
                    _crt_half, placements, fp_of, ic_pad.world_at,
                    comp_pad.world_at, bc.ic_ref, bc.ref)
                if floor is not None:
                    cg.proximity_floor_mm = floor
                    if (not cg.within_budget and bc.max_dist_mm < floor
                            and cg.pin_to_cap_mm <= floor + _FLOOR_REACH_MM):
                        cg.floor_limited = True
                        cg.within_budget_or_floor = True
                grade.companions_within_budget_or_floor += int(cg.within_budget_or_floor)

            # cap → nearest return via on its ground net (else the fallback run).
            g = _ref_ground_net(circuit, bc.ref, bc.net)
            gnd_pad = pads.get((bc.ref, g[0])) if g else None
            cap_to_via = _DEFAULT_CAP_TO_VIA_MM
            source = "assumed"
            if g and gnd_pad is not None:
                gnd_vias = vias.get(g[1], [])
                if gnd_vias:
                    cap_to_via = min(
                        math.hypot(vx - gnd_pad.world_at[0], vy - gnd_pad.world_at[1])
                        for vx, vy in gnd_vias)
                    source = "via"
                else:
                    # SR-1351 — no via ANYWHERE on this ground net, so there is no
                    # plane stitch to reach: the return has to run back along the
                    # signal layer to the IC's own ground pad. That distance is
                    # measurable from the placed pads, and it is what the loop
                    # actually costs on an unstitched board.
                    ic_gnds = _ic_pads_on_net(circuit, pads, bc.ic_ref, g[1])
                    if ic_gnds:
                        cap_to_via = min(
                            math.hypot(p.world_at[0] - gnd_pad.world_at[0],
                                       p.world_at[1] - gnd_pad.world_at[1])
                            for p in ic_gnds)
                        source = "on_layer"
            cg.cap_to_via_mm = cap_to_via
            cg.cap_to_via_source = source
            cg.cap_to_via_measured = source == "via"
            cg.mounting_loop_nh = mounting_loop_inductance(
                cg.pin_to_cap_mm, cap_to_via, plane_depth_mm=plane_depth_mm) * 1e9
            if cg.on_hot_loop:
                grade.hot_loop_inductance_nh += cg.mounting_loop_nh
                # SR-1347 — the same loop under ONE common idealised return, so a
                # stitched board and an unstitched one are still comparable on
                # the pin→cap run that placement actually controls.
                grade.hot_loop_placement_inductance_nh += mounting_loop_inductance(
                    cg.pin_to_cap_mm, _DEFAULT_CAP_TO_VIA_MM,
                    plane_depth_mm=plane_depth_mm) * 1e9
                grade.hot_loop_return_total += 1
                grade.hot_loop_return_measured += int(source == "via")
                grade.hot_loop_return_sources[source] = (
                    grade.hot_loop_return_sources.get(source, 0) + 1)

            # T2b — the enclosed commutation-loop AREA (route-free). The Σ
            # mounting loop above is a 1-D run length; it can shrink while the
            # *enclosed* loop the datasheet cares about (TPS §10.1 "minimise the
            # loop area formed by the bypass-cap connection, the power pin, and
            # the GND pin") stays large or ill-formed — a cap touching the power
            # pin but oriented with its ground pad facing AWAY from the IC ground
            # pin. Approximate that loop as the quad
            #   IC power pin → cap power pad → cap ground pad → IC ground pin
            # from placed pad centres only. The IC ground vertex is the IC ground
            # pad nearest the *power* pin — a package-fixed return point,
            # independent of where the cap lands, so the area measures how well
            # the cap straddles the IC's power↔ground pins (not a cap-chosen short
            # return). Assumptions documented in design/phase17_session9_findings.md.
            if g and gnd_pad is not None:
                ic_gnd_pads = _ic_pads_on_net(circuit, pads, bc.ic_ref, g[1])
                if ic_gnd_pads:
                    ic_gnd = min(ic_gnd_pads, key=lambda p: math.hypot(
                        p.world_at[0] - ic_pad.world_at[0],
                        p.world_at[1] - ic_pad.world_at[1]))
                    quad = [ic_pad.world_at, comp_pad.world_at,
                            gnd_pad.world_at, ic_gnd.world_at]
                    cg.loop_area_mm2 = _loop_area_mm2(quad)
                    cg.loop_perimeter_mm = _loop_perimeter_mm(quad)
                    if cg.on_hot_loop:
                        grade.hot_loop_area_mm2 += cg.loop_area_mm2
                        grade.hot_loop_perimeter_mm += cg.loop_perimeter_mm

            # T5 between-pins: the bridge span — pin→pad (above) + the companion's
            # second-net pad → the second IC pin. The between-pins anchor places
            # the cap to minimise this bare pin-to-pin commutation loop; a single-
            # pin anchor leaves the second pad pointing away (a large span).
            if getattr(bc, "between_pin", None) and getattr(bc, "between_net", None):
                cg.between_pin = bc.between_pin
                pin2_pad = pads.get((bc.ic_ref, str(bc.between_pin)))
                comp2_num = _ref_pad_on_net(circuit, bc.between_net, bc.ref)
                comp2_pad = pads.get((bc.ref, comp2_num)) if comp2_num else None
                if pin2_pad and comp2_pad:
                    cg.second_pad_to_pin_mm = math.hypot(
                        comp2_pad.world_at[0] - pin2_pad.world_at[0],
                        comp2_pad.world_at[1] - pin2_pad.world_at[1])
                    cg.bridge_span_mm = cg.pin_to_cap_mm + cg.second_pad_to_pin_mm
                    grade.bridge_span_mm = (
                        (grade.bridge_span_mm or 0.0) + cg.bridge_span_mm)
        grade.companions.append(cg)

    # T2c — input bulk+decouple ordering (BQ §11 pt 1 / TPS §10.1). On a net where
    # the recipe pairs a bulk reservoir with an inner decoupler, the bulk (larger
    # capacitance) must sit FARTHER from the pin than the inner cap. Grade by value:
    # the binder fans a multi-cap net to *every* companion role, so the bound order
    # can't tell inner from outer, but capacitance can.
    bulk_nets = {bc.net for bc in bound.companions if bc.role == "bulk"}
    value_of = {p.ref: getattr(p, "value", "")
                for p in getattr(circuit, "parts", [])}
    for net in sorted(bulk_nets):
        caps = []  # (farads, ref, pin_to_cap_mm, ic_pin)
        for cg in grade.companions:
            if cg.net != net or cg.pin_to_cap_mm is None:
                continue
            cval = parse_capacitance(value_of.get(cg.ref, ""))
            if cval is not None:
                caps.append((cval, cg.ref, cg.pin_to_cap_mm, cg.ic_pin))
        if len(caps) < 2:
            continue
        caps.sort(key=lambda t: t[0])       # ascending capacitance
        inner, outer = caps[0], caps[-1]
        ok = outer[2] > inner[2]
        grade.cap_orderings.append(CapOrderGrade(
            net=net, ic_pin=inner[3], inner_ref=inner[1], outer_ref=outer[1],
            inner_mm=inner[2], outer_mm=outer[2], ordered_ok=ok))
        grade.cap_orderings_total += 1
        grade.cap_orderings_respected += int(ok)

    # T2c (§11 pt 5) — inductor ↔ output-cap adjacency. The nearest distance from
    # any inductor companion's pad on an OUTPUT net to an output cap's pad on that
    # same net. Read via the circuit so it works whether the inductor is anchored
    # to its SW pin (default recipe) or to the output pin (the golden pt-5 recipe).
    out_nets = {bc.net for bc in bound.companions if bc.role == "output"}
    ind_refs = [bc.ref for bc in bound.companions if bc.role == "inductor"]
    best_ind: Optional[float] = None
    for onet in out_nets:
        out_pads = []
        for bc in bound.companions:
            if bc.role == "output" and bc.net == onet:
                num = _ref_pad_on_net(circuit, onet, bc.ref)
                p = pads.get((bc.ref, num)) if num else None
                if p is not None:
                    out_pads.append(p.world_at)
        for iref in ind_refs:
            inum = _ref_pad_on_net(circuit, onet, iref)
            ip = pads.get((iref, inum)) if inum else None
            if ip is not None and out_pads:
                iw = ip.world_at
                d = min(math.hypot(iw[0] - o[0], iw[1] - o[1]) for o in out_pads)
                best_ind = d if best_ind is None else min(best_ind, d)
    grade.inductor_to_output_mm = best_ind

    for pour_spec, net in bound.pours:
        for layer in pour_spec.layers:
            present = (net, layer) in zones
            grade.pours.append(PourGrade(net=net, layer=layer, present=present))
            grade.pours_total += 1
            grade.pours_present += int(present)

    return grade


# T2a default proximity target: the fraction of budgeted companions that must
# meet their datasheet ``max_dist_mm`` for ``meets_datasheet_proximity``. 0.8 ⇒
# "≥80 % of the caps hug their pin" — the kickoff's acceptance bar.
_DEFAULT_PROXIMITY_TARGET = 0.8


@dataclass
class GradeComparison:
    """Recipe board vs its unconstrained baseline — the anti-Goodhart verdict."""
    hot_loop_inductance_nh: tuple[float, float]   # (recipe, baseline)
    inductance_improved: bool
    inductance_reduction_pct: float
    # T2b: the enclosed commutation-loop area (recipe, baseline) + whether the
    # recipe shrank it. Always reported; only *gates* ``beats_baseline`` when
    # ``compare_grades(..., require_loop_area=True)`` (default-off so the
    # relative loop-inductance/pour verdict is unchanged).
    hot_loop_area_mm2: tuple[float, float]
    loop_area_improved: bool
    loop_area_reduction_pct: float
    pours_present: tuple[int, int]                 # (recipe, baseline)
    pours_improved: bool
    within_budget: tuple[int, int]                 # (recipe, baseline)
    beats_baseline: bool                           # the gate
    # T5 between-pins: the bare pin-to-pin commutation loop (recipe, baseline);
    # ``bridge_improved`` when the between-pins anchor shrank it. Only meaningful
    # when the recipe declared ``between`` (else both None / False).
    bridge_span_mm: tuple[Optional[float], Optional[float]] = (None, None)
    bridge_improved: bool = False
    # T2c §11 pt 5: the inductor→output-cap adjacency (recipe, baseline) + whether
    # the recipe brought the inductor nearer the output caps. Only meaningful when
    # both grades carry an inductor+output pair (else None / False).
    inductor_to_output_mm: tuple[Optional[float], Optional[float]] = (None, None)
    inductor_adjacency_improved: bool = False
    # T2a datasheet proximity: the fraction of the recipe board's *budgeted*
    # companions that land within their ``max_dist_mm`` (1.0 when no companion
    # carries a budget), the target it is checked against, and whether it clears
    # the bar. ``meets_datasheet_proximity`` closes the D1 Goodhart loophole —
    # a board can beat its unconstrained baseline on loop inductance while every
    # cap still sits *out of budget* (the session-7 0/N state). It only *gates*
    # ``beats_baseline`` when ``compare_grades(..., require_proximity=True)``;
    # default-off so the relative loop/pour verdict is unchanged.
    proximity_fraction: float = 1.0
    proximity_target: float = _DEFAULT_PROXIMITY_TARGET
    meets_datasheet_proximity: bool = True
    # Tier B — the FLOOR-AWARE proximity fraction: budgeted companions that land
    # within budget *or* are floor-limited (a sub-floor budget the placer reached).
    # Reported alongside the raw fraction so a board with physically-unreachable
    # budgets (BQ's 1.0 mm decaps on a 2.5 mm package) is not read as a proximity
    # failure for doing the best the cap size allows. ``require_proximity`` still
    # gates on the *raw* fraction (back-compat); this is the honest companion.
    proximity_or_floor_fraction: float = 1.0
    meets_datasheet_proximity_or_floor: bool = True
    # SR-1347 — is the loop-inductance comparison LIKE-FOR-LIKE? A cap with no
    # return via anywhere on its ground net is charged the
    # ``_DEFAULT_CAP_TO_VIA_MM`` assumption, so an unstitched board is credited
    # with a 0.5 mm return it does not have. When the two arms were established
    # differently, ``beats_baseline`` reads ``placement_inductance_improved``
    # instead — the same companions under one common idealised return, which is
    # the part of the loop placement actually controls.
    return_path_provenance: tuple[str, str] = ("none", "none")   # (recipe, base)
    return_path_comparable: bool = True
    # SR-1319 — enclosed AREA alone is a degenerate compactness measure: it is not
    # monotone in distance, so a cap placed far away and near-collinear with the
    # IC's power/ground pins encloses a long thin SLIVER whose area is small.
    # Perimeter separates "tighter" from "longer and thinner"; ``loop_compact``
    # is the honest verdict — smaller area AND no worse perimeter.
    hot_loop_perimeter_mm: tuple[float, float] = (0.0, 0.0)
    loop_perimeter_improved: bool = False
    loop_compact: bool = False
    hot_loop_placement_inductance_nh: tuple[float, float] = (0.0, 0.0)
    placement_inductance_improved: bool = False
    placement_inductance_reduction_pct: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)


def compare_grades(
    recipe: RecipeGrade,
    baseline: RecipeGrade,
    *,
    require_proximity: bool = False,
    require_loop_area: bool = False,
    proximity_target: float = _DEFAULT_PROXIMITY_TARGET,
) -> GradeComparison:
    """The anti-Goodhart gate: does the recipe board beat its baseline?

    ``beats_baseline`` requires a strictly lower hot-loop mounting inductance and
    no fewer recipe pours present — the recipe must *improve the modeled
    electrical outcome*, not merely look like the datasheet figure.

    **Which inductance (SR-1347).** ``hot_loop_inductance_nh`` is only a
    measurement where the caps have a return via to measure to; a cap with none
    is charged ``_DEFAULT_CAP_TO_VIA_MM``. Comparing a *stitched* recipe board
    against an *unstitched* baseline therefore charges one arm for the return it
    has and credits the other with one it does not — which on bq25622 reported
    the recipe 39.8 % worse (7.0906 vs 5.0708 nH) than a board with no ground
    pour and no via anywhere, while the recipe won every term placement controls
    (pin→cap Σ 8.389 vs 10.564 mm, loop area 5.910 vs 16.595 mm²).

    So the arms are compared like-for-like: when ``return_path_comparable`` is
    False — the two grades' ``hot_loop_return_provenance`` differ —
    ``beats_baseline`` reads ``placement_inductance_improved``, the same
    companions re-summed under one common idealised return. When the provenances
    match (both stitched, both on the fallback, or two synthetic grades with no
    return distances at all) the raw sum decides exactly as before, so every
    other caller is unchanged. Both pairs are always reported.

    ``require_proximity`` (T2a) additionally gates on **absolute** datasheet
    proximity: at least ``proximity_target`` of the recipe board's budgeted
    companions must land within their ``max_dist_mm``. This is the fix for the
    D1 loophole — without it a 0/N board (every cap out of budget) still passes
    on the *relative* loop/pour improvement alone. Default-off so existing
    callers keep the relative-only verdict; the proximity fraction + bar are
    always reported in the result regardless of the flag.

    ``require_loop_area`` (T2b) additionally gates on the enclosed
    commutation-loop **area**: the recipe board's Σ loop area must be strictly
    below the baseline's. This deepens the anti-Goodhart gate — the per-cap
    mounting-loop *sum* can shrink while the enclosed loop stays large/ill-formed.
    Default-off so the relative loop-inductance/pour verdict is unchanged; the
    area + reduction are always reported regardless of the flag.
    """
    rL, bL = recipe.hot_loop_inductance_nh, baseline.hot_loop_inductance_nh
    ind_improved = rL < bL
    # SR-1347 — the measured sums are comparable only when both arms' returns were
    # established the same way (both stitched, or both on the fallback).
    prov = (recipe.hot_loop_return_provenance, baseline.hot_loop_return_provenance)
    return_comparable = prov[0] == prov[1]
    pR, pB = (recipe.hot_loop_placement_inductance_nh,
              baseline.hot_loop_placement_inductance_nh)
    placement_improved = pR < pB
    placement_red_pct = (100.0 * (pB - pR) / pB) if pB > 0 else 0.0
    # The verdict never rests on the fabricated term: when the arms differ, it is
    # the placement-controlled loop that decides.
    verdict_improved = ind_improved if return_comparable else placement_improved
    red_pct = (100.0 * (bL - rL) / bL) if bL > 0 else 0.0
    rA, bA = recipe.hot_loop_area_mm2, baseline.hot_loop_area_mm2
    area_improved = rA < bA
    area_red_pct = (100.0 * (bA - rA) / bA) if bA > 0 else 0.0
    # SR-1319 — the second dimension. MEASURED on tps25810: the un-annotated build
    # beat the recipe on area (7.2313 vs 8.1937 mm2) while its loop PERIMETER was
    # longer (27.1849 vs 24.0068 mm) — it did not pack tighter, it stretched. On
    # every placement-controlled term the recipe won (bridge span 3.25 vs
    # 24.93 mm, placement inductance 37.56 vs 73.02 nH, 2/5 vs 0/5 companions in
    # budget). A gate on area alone would have accepted the sliver.
    rP, bP = recipe.hot_loop_perimeter_mm, baseline.hot_loop_perimeter_mm
    perim_improved = rP < bP if (rP > 0 and bP > 0) else False
    compact = area_improved and (bP <= 0 or rP <= bP + 1e-9)
    pours_improved = recipe.pours_present >= baseline.pours_present
    rB, bB = recipe.bridge_span_mm, baseline.bridge_span_mm
    bridge_improved = rB is not None and bB is not None and rB < bB - 1e-6
    rI, bI = recipe.inductor_to_output_mm, baseline.inductor_to_output_mm
    ind_adj_improved = rI is not None and bI is not None and rI < bI - 1e-6
    prox_frac = (recipe.companions_within_budget / recipe.companions_with_budget
                 if recipe.companions_with_budget else 1.0)
    meets_proximity = prox_frac >= proximity_target - 1e-9
    floor_frac = (recipe.companions_within_budget_or_floor
                  / recipe.companions_with_budget
                  if recipe.companions_with_budget else 1.0)
    meets_floor = floor_frac >= proximity_target - 1e-9
    return GradeComparison(
        hot_loop_inductance_nh=(round(rL, 4), round(bL, 4)),
        inductance_improved=ind_improved,
        inductance_reduction_pct=round(red_pct, 1),
        hot_loop_area_mm2=(round(rA, 4), round(bA, 4)),
        loop_area_improved=area_improved,
        loop_area_reduction_pct=round(area_red_pct, 1),
        hot_loop_perimeter_mm=(round(rP, 4), round(bP, 4)),
        loop_perimeter_improved=perim_improved,
        loop_compact=compact,
        pours_present=(recipe.pours_present, baseline.pours_present),
        pours_improved=pours_improved,
        within_budget=(recipe.companions_within_budget,
                       baseline.companions_within_budget),
        beats_baseline=(verdict_improved and pours_improved
                        and (meets_proximity or not require_proximity)
                        # SR-1319: the loop must be genuinely more COMPACT, not
                        # merely thinner — area alone accepts a sliver.
                        and (compact or not require_loop_area)),
        return_path_provenance=prov,
        return_path_comparable=return_comparable,
        hot_loop_placement_inductance_nh=(round(pR, 4), round(pB, 4)),
        placement_inductance_improved=placement_improved,
        placement_inductance_reduction_pct=round(placement_red_pct, 1),
        bridge_span_mm=(round(rB, 4) if rB is not None else None,
                        round(bB, 4) if bB is not None else None),
        bridge_improved=bridge_improved,
        inductor_to_output_mm=(round(rI, 4) if rI is not None else None,
                               round(bI, 4) if bI is not None else None),
        inductor_adjacency_improved=ind_adj_improved,
        proximity_fraction=round(prox_frac, 4),
        proximity_target=proximity_target,
        meets_datasheet_proximity=meets_proximity,
        proximity_or_floor_fraction=round(floor_frac, 4),
        meets_datasheet_proximity_or_floor=meets_floor,
    )


# --- Phase 17 E6: strategic-copper completeness grader ----------------------
#
# E2-E5 generate the datasheet's STRATEGIC copper (PGND/SW plane stack, under-IC
# PGND via field, per-cap multi-via returns, the hot-loop commutation trace, the
# SW inner-layer drop) as deterministic ground truth. E6 turns "is the strategic
# copper actually PRESENT on the emitted board" into a single recipe-aware,
# route-free gate — the regression-guarded contract of §4 Phase C. It does NOT
# re-grade electrical quality (that is grade_recipe_compliance / the ground-truth
# runner's DC-return-R / inductance gates); it asserts PRESENCE/COMPLETENESS so a
# build that silently drops a strategic-copper element fails loudly.


def _ic_ground_net_name(circuit, ic_ref: str) -> Optional[str]:
    """The ground net the IC sits on (first ground-aliased match) — for the field."""
    for n in circuit.nets:
        if n.name.rsplit("/", 1)[-1].upper() in GROUND_ROLE_ALIASES:
            if any(r == ic_ref for (r, _pad) in n.nodes):
                return n.name
    return None


def _is_ground_net(net_name: str) -> bool:
    return net_name.rsplit("/", 1)[-1].upper() in GROUND_ROLE_ALIASES


def _segment_net_counts(pcb_text: str) -> dict[str, int]:
    """net name → number of ``(segment …)`` tracks on it (the unrouted recipe
    board carries only stamped strategic traces, so this counts the hot-loop
    ground truth). Either net dialect (SR-1931): the emitter's ``(net N)`` and
    the ``(net "NAME")`` a KiCad-10-saved board carries — the id-only regex
    this replaces counted zero tracks on the second."""
    from silkroute.core.analysis.pdn_parse import _loads_board_text, _net_name_of, _net_tables
    doc = _loads_board_text(pcb_text)
    id_to_name, _ = _net_tables(doc)
    out: dict[str, int] = {}
    for seg in sexpr.find_all(doc, "segment"):
        name = _net_name_of(seg, id_to_name)
        if name:
            out[name] = out.get(name, 0) + 1
    return out


def _parse_segment_widths_by_net(
        pcb_text: str) -> dict[str, list[tuple[float, str, float]]]:
    """net name → list of ``(width_mm, layer, length_mm)`` for every
    ``(segment …)`` track.

    Mirrors ``_segment_net_counts``'s ``id_to_name`` / ``split("(segment")``
    pattern, but pulls the ``(width W)``, ``(layer "X")`` and the start/end
    (→ length) from each block so the conductor-sizing intent check can read the
    stamped trace width per net **and** length-weight it (a short fine-pitch
    pad-escape neck must not be mistaken for the trace body). Net-format-agnostic:
    handles BOTH the emitter's numeric ``(net N)`` form (resolved via
    ``id_to_name``) and pcbnew's re-serialised name form ``(net "NAME")``.
    Segments with an empty/unresolved net name are skipped."""
    id_to_name = {int(m.group(1)): m.group(2)
                  for m in re.finditer(r'\(net\s+(\d+)\s+"([^"]*)"\)', pcb_text)}
    out: dict[str, list[tuple[float, str, float]]] = {}
    for blk in pcb_text.split("(segment")[1:]:
        head = blk[:500]
        wm = re.search(r"\(width ([-\d.]+)\)", head)
        if not wm:
            continue
        lm = re.search(r'\(layer "([^"]+)"\)', head)
        layer = lm.group(1) if lm else ""
        sm = re.search(r"\(start ([-\d.]+) ([-\d.]+)\)", head)
        em = re.search(r"\(end ([-\d.]+) ([-\d.]+)\)", head)
        length = (math.hypot(float(em.group(1)) - float(sm.group(1)),
                             float(em.group(2)) - float(sm.group(2)))
                  if sm and em else 0.0)
        nm = re.search(r'\(net "([^"]*)"\)', head)
        if nm:
            name = nm.group(1)
        else:
            nid = re.search(r"\(net (\d+)\)", head)
            name = id_to_name.get(int(nid.group(1))) if nid else None
        if not name:
            continue
        out.setdefault(name, []).append((float(wm.group(1)), layer, length))
    return out


def _copper_layer_count(pcb_text: str) -> int:
    return len(set(re.findall(r'"((?:F|B|In\d+)\.Cu)"', pcb_text)))


@dataclass
class StrategicCompleteness:
    """Presence/completeness of a recipe's strategic copper on an emitted board."""
    ic_ref: str
    # planes (E1 stack): each declared (net, layer) pour landed
    planes_expected: list = field(default_factory=list)
    planes_missing: list = field(default_factory=list)
    planes_present: bool = True
    planes_applicable: bool = False
    # layer count (E1)
    layer_count: int = 0
    layer_count_expected: Optional[int] = None
    layer_count_ok: bool = True
    # under-IC PGND via field (E2)
    via_field_count: int = 0
    via_field_floor: int = 1
    via_field_present: bool = True
    via_field_applicable: bool = False
    # per-cap multi-via returns (E4)
    return_vias_per_cap: dict = field(default_factory=dict)
    return_vias_worst: Optional[int] = None
    return_vias_floor: int = 1
    return_vias_present: bool = True
    return_vias_applicable: bool = False
    # hot-loop commutation trace (E3)
    hot_loop_nets: list = field(default_factory=list)
    hot_loop_traces: int = 0
    hot_loop_present: bool = True
    hot_loop_applicable: bool = False
    # SW inner-layer drop (E5)
    sw_inner_nets: list = field(default_factory=list)
    sw_inner_pour_missing: list = field(default_factory=list)
    sw_inner_pour_present: bool = True
    sw_drop_vias: int = 0
    sw_drop_present: bool = True
    sw_drop_applicable: bool = False
    # the gate: every APPLICABLE element present
    complete: bool = False

    def to_dict(self) -> dict:
        return asdict(self)

    def summary(self) -> dict:
        return {
            "ic": self.ic_ref, "complete": self.complete,
            "planes": (f"{len(self.planes_expected) - len(self.planes_missing)}"
                       f"/{len(self.planes_expected)}"),
            "layer_count": f"{self.layer_count}/{self.layer_count_expected}",
            "via_field": f"{self.via_field_count}>={self.via_field_floor}",
            "return_vias_worst": self.return_vias_worst,
            "hot_loop_traces": self.hot_loop_traces,
            "sw_drop_vias": self.sw_drop_vias,
        }


def grade_strategic_completeness(
    pcb_path: "str | Path",
    bound,
    circuit,
    *,
    expected_layers: Optional[int] = None,
    via_field_floor: int = 1,
    return_vias_floor: int = 1,
    return_via_radius_mm: float = 1.5,
) -> StrategicCompleteness:
    """E6 — is the recipe's strategic copper PRESENT on the emitted ``pcb_path``?

    Route-free + recipe-aware (it reads the bound recipe's hot-loop nets, wide
    nets, pours, and gnd_stitch caps), so it gates the EMITTED ground truth before
    any routing. ``complete`` is the AND of every *applicable* element's presence —
    a recipe with no inner-layer wide net is not failed for a missing SW drop, etc.
    Floors are presence floors (the electrical-quality gates live elsewhere):
    ``via_field_floor`` GND vias under the IC, ``return_vias_floor`` GND vias at
    each gnd_stitch cap, >=1 hot-loop trace, >=1 SW drop via + the inner pour.

    Each element maps to one experiment: planes/layers=E1, via field=E2, hot
    loop=E3, return vias=E4, SW drop=E5."""
    pcb_path = Path(pcb_path)
    text = pcb_path.read_text()
    pads = _parse_pads(sexpr.load(pcb_path))
    vias, zones, seg_counts = spec_keyed(       # SR-3170: a followed net's copper (SR-2943)
        circuit, text, _parse_vias_by_net(text), _zones(text), _segment_net_counts(text))

    sc = StrategicCompleteness(ic_ref=bound.ic_ref)

    # E1 — planes: each declared (net, layer) pour present.
    pours = list(getattr(bound, "pours", []) or [])
    sc.planes_applicable = bool(pours)
    for pour_spec, net in pours:
        for layer in getattr(pour_spec, "layers", []) or []:
            sc.planes_expected.append(f"{net}@{layer}")
            if (net, layer) not in zones:
                sc.planes_missing.append(f"{net}@{layer}")
    sc.planes_present = not sc.planes_missing

    # E1 — layer count.
    sc.layer_count = _copper_layer_count(text)
    sc.layer_count_expected = expected_layers
    sc.layer_count_ok = expected_layers is None or sc.layer_count == expected_layers

    # E2 — under-IC PGND via field: GND vias inside the IC pad-extent bbox.
    gnet = _ic_ground_net_name(circuit, bound.ic_ref)
    sc.via_field_floor = via_field_floor
    if gnet is not None:
        ic_pads = [p for (ref, _num), p in pads.items() if ref == bound.ic_ref]
        if ic_pads:
            sc.via_field_applicable = True
            xs = [p.world_at[0] for p in ic_pads]
            ys = [p.world_at[1] for p in ic_pads]
            x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
            sc.via_field_count = sum(
                1 for (vx, vy) in vias.get(gnet, [])
                if x0 <= vx <= x1 and y0 <= vy <= y1)
    sc.via_field_present = (not sc.via_field_applicable
                            or sc.via_field_count >= via_field_floor)

    # E4 — per-cap multi-via returns: GND vias near each gnd_stitch cap's gnd pad.
    sc.return_vias_floor = return_vias_floor
    seen: set[str] = set()
    for bc in bound.companions:
        if not getattr(bc, "gnd_stitch", False) or bc.ref in seen:
            continue
        g = _ref_ground_net(circuit, bc.ref, bc.net)     # (gnd_pad_num, gnd_net)
        if not g:
            continue
        gpad = pads.get((bc.ref, g[0]))
        if gpad is None:
            continue
        seen.add(bc.ref)
        gx, gy = gpad.world_at
        sc.return_vias_per_cap[bc.ref] = sum(
            1 for (vx, vy) in vias.get(g[1], [])
            if math.hypot(vx - gx, vy - gy) <= return_via_radius_mm)
    if sc.return_vias_per_cap:
        sc.return_vias_applicable = True
        sc.return_vias_worst = min(sc.return_vias_per_cap.values())
    sc.return_vias_present = (not sc.return_vias_applicable
                              or (sc.return_vias_worst or 0) >= return_vias_floor)

    # E3 — hot-loop commutation trace: stamped tracks on the hot-loop power nets.
    sc.hot_loop_nets = [n for n in getattr(bound, "hot_loop_nets", [])
                        if not _is_ground_net(n)]
    sc.hot_loop_applicable = bool(sc.hot_loop_nets)
    sc.hot_loop_traces = sum(seg_counts.get(n, 0) for n in sc.hot_loop_nets)
    sc.hot_loop_present = not sc.hot_loop_applicable or sc.hot_loop_traces >= 1

    # E5 — SW inner-layer drop: each ``inner_layer`` wide net poured on SOME inner
    # (In*.Cu) layer + tied to it by >=1 stitch via. ``inner_layer`` is a flag (the
    # concrete layer is the recipe's pour, e.g. SW on In2.Cu), so we look for any
    # inner-layer zone on the net rather than a fixed layer name.
    inner_nets = [net for (w, net) in getattr(bound, "wide_nets", [])
                  if getattr(w, "inner_layer", False)]
    sc.sw_inner_nets = inner_nets
    sc.sw_drop_applicable = bool(inner_nets)
    inner_pours: dict[str, list] = {}
    for (znet, zlayer) in zones:
        if re.match(r"In\d+\.Cu$", zlayer):
            inner_pours.setdefault(znet, []).append(zlayer)
    for net in inner_nets:
        if net not in inner_pours:
            sc.sw_inner_pour_missing.append(net)
        sc.sw_drop_vias += len(vias.get(net, []))
    sc.sw_inner_pour_present = not sc.sw_inner_pour_missing
    sc.sw_drop_present = (not sc.sw_drop_applicable
                          or (sc.sw_inner_pour_present and sc.sw_drop_vias >= 1))

    sc.complete = all((
        sc.planes_present, sc.layer_count_ok, sc.via_field_present,
        sc.return_vias_present, sc.hot_loop_present, sc.sw_drop_present))
    return sc


# --- Phase 17 session 11 (B0) — side-of-IC placement fidelity ---------------

# SR-1943: one definition (``schema.side_octant``); the name is kept for importers.
_side_octant = side_octant


def _body_centres(pcb_text: str) -> dict[str, tuple[float, float]]:
    """ref → body centre off the board text (SR-1943); lazy import, like the
    courtyard sizes above, to stay out of the placer import cycle."""
    from ..pcb.placement_board import body_centres
    return body_centres(pcb_text)


@dataclass
class SideGrade:
    """One companion's achieved side vs the datasheet figure's golden side."""
    ref: str
    want: str        # golden octant ("N".."NW"), after any rot_k
    got: str         # achieved octant on the emitted board
    credit: float    # 1.0 exact / 0.5 adjacent octant / 0.0


@dataclass
class SideFidelity:
    """EXP-D promoted (session 11 B0) — side-of-IC agreement for one bound IC."""
    ic_ref: str
    score: float = 0.0
    max_score: float = 0.0
    sides: list[SideGrade] = field(default_factory=list)
    # "under" companions (backside — octants don't apply) + refs not on the board.
    skipped: list[str] = field(default_factory=list)

    @property
    def agreement(self) -> Optional[float]:
        return (self.score / self.max_score) if self.max_score else None

    def summary(self) -> dict:
        return {
            "ic": self.ic_ref,
            "agreement": (round(self.agreement, 4)
                          if self.max_score else None),
            "score": f"{self.score:g}/{self.max_score:g}",
            "mismatches": [f"{s.ref}: want {s.want} got {s.got}"
                           for s in self.sides if s.credit < 1.0],
            "skipped": list(self.skipped),
        }

    def to_dict(self) -> dict:
        return {"ic_ref": self.ic_ref, "summary": self.summary(),
                "sides": [asdict(s) for s in self.sides],
                "skipped": list(self.skipped)}


def grade_side_fidelity(
    pcb_path: "str | Path",
    bound,
    *,
    side_map: "Optional[dict[str, str]]" = None,
    rot_k: int = 0,
    centres: dict[str, tuple[float, float]] | None = None,
) -> SideFidelity:
    """Does each companion land on the **side of the IC** the datasheet figure
    puts it on? (EXP-D: the boards met *distance* budgets while landing groups
    on the *wrong side* — distance metrics can't see this.)

    Scores the octant of each companion's centre about the bound IC's centre
    against a golden side map (exact octant = 1.0, adjacent = 0.5 — corner pads
    legitimately read NE/SE). Route-free and placement-only: it reads only the
    placed footprints, so it runs on the emitted unrouted board.

    SR-1943: "centre" is the BODY centre — the middle of the footprint's
    courtyard — not its ``(at …)``. They are the same point for an
    origin-centred footprint (every grade there is unchanged); for a DIP or a
    pin header the ``(at …)`` is pin 1, and a cap due east of a 1x08 header's
    middle read "SE" from there. ``centres`` (ref → body centre) lets a caller
    that already has them skip the read.

    The golden side comes from ``side_map`` (ref → octant or ``"under"``) when
    given, else from each bound companion's ``side_hint`` (B1 — recipes carry
    the hand-verified golden-graph side). ``"under"`` companions (the backside
    boot cap) and refs missing from the board are ``skipped``, not failed.

    ``rot_k`` rotates the golden map by k·90° clockwise — the diagnostic for a
    systematic IC-rotation misalignment (sweep 0-3; a best k≠0 means the whole
    map is rotated, not that individual groups slid). Grade at the default 0.
    """
    pcb_path = Path(pcb_path)
    placements = (centres if centres is not None
                  else _body_centres(pcb_path.read_text()))

    golden: dict[str, str] = {}
    if side_map is not None:
        golden = {str(r): str(s) for r, s in side_map.items()}
    else:
        for bc in getattr(bound, "companions", []):
            hint = getattr(bc, "side_hint", None)
            if hint and bc.ref not in golden:
                golden[bc.ref] = hint
    bad = sorted(s for s in golden.values()
                 if s != "under" and s not in SIDE_OCTANTS)
    if bad:
        raise ValueError(f"side map values must be octants or 'under': {bad}")

    sf = SideFidelity(ic_ref=bound.ic_ref)
    ic = placements.get(bound.ic_ref)
    if ic is None:
        sf.skipped = sorted(golden)
        return sf
    for ref in sorted(golden):
        if golden[ref] == "under" or ref not in placements:
            sf.skipped.append(ref)
            continue
        want = SIDE_OCTANTS[(SIDE_OCTANTS.index(golden[ref]) + 2 * rot_k) % 8]
        got = _side_octant(placements[ref][0] - ic[0],
                           placements[ref][1] - ic[1])
        d = octant_distance(got, want)
        credit = 1.0 if d == 0 else (0.5 if d == 1 else 0.0)
        sf.sides.append(SideGrade(ref=ref, want=want, got=got, credit=credit))
        sf.score += credit
        sf.max_score += 1.0
    return sf


# --- Phase 18 P4: placement-fidelity (datasheet "lining up" instrument) ------

@dataclass
class CompanionSlack:
    """One companion's tightness vs the closest it could physically sit.

    ``slack`` = ``pin_to_cap_mm`` − ``proximity_floor_mm`` (clamped ≥0): the
    REDUCIBLE looseness. A ``floor_limited`` companion (slack ≈ the routing
    channel) is already as tight as a routed board allows; large slack is the
    "not lining up" the datasheet figure doesn't have."""
    ref: str
    net: str
    role: str
    pin_to_cap_mm: Optional[float]
    proximity_floor_mm: Optional[float]
    slack_mm: Optional[float]
    floor_limited: Optional[bool]


@dataclass
class RoutabilityAxis:
    """Phase 19 S3 — the route-free *routability* axis of placement fidelity.

    KRT ``diagnose_routability`` (read-only, ~1-2 s) asks "can each net escape
    its pads at all", classifying each failure as **placement-bound** (a pad
    boxed in by its neighbours — only the placer can fix it) vs congestion.
    Datasheet fidelity means no pad is boxed in, so ``n_placement_bound`` is the
    actionable figure of merit; ``n_failed`` is the broader route-free residue.

    IMPORTANT (Phase 19 S1 finding): probe at the FR-equivalent clearance
    (~0.20 mm), NOT the board's Default rule — KRT's grid router under-blocks
    fine-pitch corridors at 0.15 mm and reports them routable, disagreeing with
    Freerouting. ``probe_clearance_mm`` records what was used.

    Degrades to ``available=False`` (never raises) when KRT isn't installed —
    the geometry axes (slack/side) still grade, so this is a strictly additive
    axis. ``available=False`` ALSO covers a KRT that ran but returned no census
    (timeout / no ``JSON_SUMMARY`` / missing board), because the alternative is
    to report that run as a flawless board — see :func:`_grade_routability_axis`
    and SR-1578. When ``available`` is True, ``nets_routed`` / ``pads_connected``
    / ``pads_total`` carry KRT's own totals, so a zero here is readable as a
    measurement rather than an absence of one."""
    available: bool
    probe_clearance_mm: Optional[float] = None
    n_placement_bound: int = 0
    placement_bound: list = field(default_factory=list)
    n_failed: int = 0
    failed: list = field(default_factory=list)
    # Nets KRT connected only by dropping BELOW the board's design rules
    # (SR-1074/SR-1088). ``diagnose_routability`` runs with ``KICAD_NET_RESCUE=0``
    # and folds any net a KRT rescued anyway back into ``failed``, so this is
    # normally empty — but it MUST reach the caller. Without it this axis cannot
    # distinguish "the net routes under this board's rules" from "a KRT that
    # ignored the switch laundered a placement_bound failure into a pass", which
    # is the exact defect SR-1074 was, and a gate reading only ``failed`` would
    # score the laundering as an improvement (SR-1143).
    sub_rule_rescued: list = field(default_factory=list)
    # SR-2723: pour nets KRT's plane finalize closed (oracle-verified) — routed.
    finalize_closed: list = field(default_factory=list)
    # Census provenance (SR-1578). ``n_placement_bound == 0`` is the BEST verdict
    # this axis can give, so it must be provable that a census was taken at all:
    # these come straight from KRT's own run summary and are ``None`` whenever
    # ``available`` is False. A caller ratcheting on ``n_placement_bound``
    # should look here before reading a zero as good news.
    nets_routed: int | None = None
    pads_connected: int | None = None
    pads_total: int | None = None
    reason: Optional[str] = None
    check_error: dict | None = None  # SR-3354: the probe itself is broken

    def summary(self) -> dict:
        d = {"available": self.available,
             "probe_clearance_mm": self.probe_clearance_mm,
             "n_placement_bound": self.n_placement_bound,
             "placement_bound": list(self.placement_bound),
             "n_failed": self.n_failed,
             "failed": list(self.failed),
             "sub_rule_rescued": list(self.sub_rule_rescued),
             "finalize_closed": list(self.finalize_closed),
             "nets_routed": self.nets_routed,
             "pads_connected": self.pads_connected,
             "pads_total": self.pads_total}
        d |= {k: v for k in ("reason", "check_error") if (v := getattr(self, k))}
        return d


@dataclass
class PlacementFidelity:
    """Phase 18 P4 — how datasheet-like is the *placement* (route-free).

    Two orthogonal axes the datasheet figure (BQ §11 Fig 11-2) embodies and
    distance/ERC metrics miss: companions sit on the right SIDE of the IC AND
    hug it TIGHTLY. This bundles :func:`grade_side_fidelity` (side) with the
    per-companion proximity slack (tightness) from
    :func:`grade_recipe_compliance` into one route-free report.

    NOT collapsed to a single score on purpose (the boundary-score lesson:
    a lex tuple reads as truth and isn't). ``total_slack_mm`` /
    ``mean_slack_mm`` are the tightness figures of merit; ``side`` carries the
    side agreement; per-companion ``slacks`` is the actionable breakdown."""
    ic_ref: str
    slacks: list[CompanionSlack] = field(default_factory=list)
    total_slack_mm: float = 0.0
    mean_slack_mm: Optional[float] = None
    n_floor_limited: int = 0          # already as tight as routing allows
    n_with_floor: int = 0
    side: Optional[SideFidelity] = None
    routability: Optional[RoutabilityAxis] = None   # S3 — opt-in KRT axis

    def summary(self) -> dict:
        d = {
            "ic": self.ic_ref,
            "total_slack_mm": round(self.total_slack_mm, 3),
            "mean_slack_mm": (round(self.mean_slack_mm, 3)
                              if self.mean_slack_mm is not None else None),
            "floor_limited": f"{self.n_floor_limited}/{self.n_with_floor}",
            "side_agreement": (round(self.side.agreement, 4)
                               if self.side and self.side.agreement is not None
                               else None),
            "loosest": [f"{s.ref}:{s.slack_mm:.2f}" for s in
                        sorted((s for s in self.slacks if s.slack_mm is not None),
                               key=lambda s: -s.slack_mm)[:3]],
        }
        if self.routability is not None:
            d["routability"] = self.routability.summary()
        return d

    def to_dict(self) -> dict:
        return {"ic_ref": self.ic_ref, "summary": self.summary(),
                "slacks": [asdict(s) for s in self.slacks],
                "side": self.side.to_dict() if self.side else None,
                "routability": (self.routability.summary()
                                if self.routability else None)}


def grade_placement_fidelity(
    pcb_path: "str | Path",
    bound,
    circuit,
    *,
    side_map: "Optional[dict[str, str]]" = None,
    routability: bool = False,
    probe_clearance_mm: float = 0.20,
    route_nets: "Optional[list[str]]" = None,
) -> PlacementFidelity:
    """Phase 18 P4 / Phase 19 S3 — grade a placement's datasheet fidelity
    (route-free).

    Combines the per-companion proximity *slack* (achieved pin→cap distance
    minus the package-intrinsic floor — the reducible looseness) with the
    side-of-IC agreement. Reads only placed footprints/pads, so it runs on the
    emitted unrouted board and never needs the router.

    With ``routability=True`` it adds a third, KRT-backed axis (S3): the
    :class:`RoutabilityAxis` from ``diagnose_routability`` — "no pad is boxed
    in" as part of datasheet fidelity, scored route-free in ~1-2 s. Opt-in so
    the default grade stays pure-geometry (fast, no KRT dependency); when KRT is
    absent the axis degrades to ``available=False`` and the geometry axes still
    grade. Probe at the FR-equivalent ``probe_clearance_mm`` (default 0.20, the
    S1 finding — the board's own 0.15 mm Default makes KRT under-block fine-pitch
    corridors and over-report routable). On ground-poured boards pass
    ``route_nets=["*", "!GND"]``.

    ``side_map`` is forwarded to :func:`grade_side_fidelity` (else the bound
    companions' ``side_hint``). Returns a :class:`PlacementFidelity` — a
    structured report, deliberately not one number."""
    rg = grade_recipe_compliance(pcb_path, bound, circuit)
    pf = PlacementFidelity(ic_ref=bound.ic_ref)
    for c in rg.companions:
        fl = c.proximity_floor_mm
        slack = (max(0.0, c.pin_to_cap_mm - fl)
                 if (c.pin_to_cap_mm is not None and fl is not None) else None)
        pf.slacks.append(CompanionSlack(
            ref=c.ref, net=c.net.rsplit("/", 1)[-1], role=c.role,
            pin_to_cap_mm=c.pin_to_cap_mm, proximity_floor_mm=fl,
            slack_mm=slack, floor_limited=c.floor_limited))
        if slack is not None:
            pf.total_slack_mm += slack
            pf.n_with_floor += 1
            if c.floor_limited:
                pf.n_floor_limited += 1
    if pf.n_with_floor:
        pf.mean_slack_mm = pf.total_slack_mm / pf.n_with_floor
    pf.side = grade_side_fidelity(pcb_path, bound, side_map=side_map)
    if routability:
        pf.routability = _grade_routability_axis(
            pcb_path, probe_clearance_mm=probe_clearance_mm,
            route_nets=route_nets)
    return pf


def _grade_routability_axis(
    pcb_path: "str | Path",
    *,
    probe_clearance_mm: float = 0.20,
    route_nets: "Optional[list[str]]" = None,
) -> RoutabilityAxis:
    """Run the read-only KRT diagnostic and fold it into a route-free axis.

    Lazily imports the autorouter backend so the grader keeps no hard KRT
    dependency. Any unavailability/error becomes ``available=False`` (never
    raises) — a missing diagnosis is not a grading failure."""
    try:
        from silkroute.route.autorouter.routability import diagnose_routability
    except Exception as e:  # pragma: no cover - import guard
        return RoutabilityAxis(**unrun(e, expected=(ImportError,), key="available", limit=None,
                                       what="routability axis", reason=f"import: {e}"))
    diag = diagnose_routability(
        pcb_path, clearance=probe_clearance_mm, track_width=0.2,
        route_nets=route_nets)
    if not diag.get("available"):
        return RoutabilityAxis(available=False,
                               probe_clearance_mm=probe_clearance_mm,
                               reason=diag.get("reason"))
    if not diag.get("ok"):
        # SR-1578. KRT resolved, started, and then produced NO census — it timed
        # out, it exited without a ``JSON_SUMMARY``, or the board was not there.
        # ``diagnose_routability`` reports each of those as
        # ``{"ok": False, "available": True, "reason": ...}`` — no
        # ``placement_bound`` key, no ``failed`` key. Branching on ``available``
        # alone therefore read every one of them as a **perfect board**:
        # ``n_placement_bound: 0, placement_bound: [], n_failed: 0`` with the
        # reason dropped on the floor, which is byte-identical to the verdict a
        # flawlessly routable placement earns. That is a silently-wrong PASS on
        # this axis' actionable figure of merit, and a ratchet of the
        # ``n_placement_bound <= N`` shape scores it as the best run ever
        # recorded. ``cooperative._partition_residual`` already guards on
        # ``ok``; this call site did not.
        #
        # A probe that did not run is an UNAVAILABLE axis, not a clean one.
        return RoutabilityAxis(
            available=False, probe_clearance_mm=probe_clearance_mm,
            reason=diag.get("reason") or "KRT probe returned no census")
    pb = list(diag.get("placement_bound", []) or [])
    failed = [f.get("net") for f in (diag.get("failed", []) or [])]
    pg = diag.get("probe_geometry", {}) or {}
    ksum = diag.get("summary", {}) or {}
    return RoutabilityAxis(
        available=True,
        probe_clearance_mm=pg.get("clearance", probe_clearance_mm),
        n_placement_bound=len(pb), placement_bound=pb,
        n_failed=len(failed), failed=failed,
        sub_rule_rescued=list(diag.get("sub_rule_rescued", []) or []),
        finalize_closed=list(diag.get("finalize_closed", []) or []),
        nets_routed=ksum.get("nets_routed"),
        pads_connected=ksum.get("pads_connected"),
        pads_total=ksum.get("pads_total"))

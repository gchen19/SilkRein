"""``score_layout_considerations`` — grade a placed board against the datasheet's
**written layout considerations**, one first-principles metric per consideration
``type`` (the :data:`~.schema.CONSIDERATION_TYPES` taxonomy).

This is the **rule-primary** placement gate (design/datasheet_considerations_
scoring_scope_2026-06-23.md): instead of measuring resemblance to the hand board
(the gold-resemblance M1/M4 Goodhart proxy — it rewarded matching the datasheet
*figure* over the datasheet *rules*), it enumerates the recipe's
``layout_considerations`` and grades each as a parametric predicate on the
candidate layout, independent of absolute coordinates. The gold flips from
*target* to *sanity check*: a correct rule scorer must rank the hand layout high,
else the metric (or the budget) is wrong.

Per-type dispatch (each returns a normalised compliance in [0,1], 1 = meets the
budget/physics):

* ``loop_min``  — the hot loop's mounting INDUCTANCE vs the overshoot budget
  ``L_max = ring·VIN·t_edge/I`` (reuses :func:`~.datasheet_intent.score_datasheet_intent`'s
  device-pin loop check — the Goodhart-correct return-to-DEVICE-GND-pin loop, not
  a plane via).
* ``decouple`` — bypass cap proximity to its pin vs ``max_dist_mm`` (the
  decoupling LOOP power leg); the device-pin loop is reported in the detail.
* ``isolation`` — min pad↔pad clearance, the ``sensitive`` net vs the ``noisy``
  node, vs ``min_clearance_mm`` (the SW↔FB rule lifted from a *constraint* to a
  *score*).
* ``path_short`` — the net's part-centroid MST length vs the courtyard-touch
  achievable floor (short + direct; direction is never scored).
* ``node_min``  — the switching-node copper span (IC pin → its net's parts) vs the
  courtyard-touch floor (small node area, low radiated EMI).
* ``plane``     — an inner return/power plane present on the net (copper tier).
* ``thermal``   — a via field under the dissipating pad (copper tier).

The copper-tier rules (``plane`` / ``thermal``) are marked ``applicable=False`` on
a placement-only board (no vias/zones), mirroring the datasheet-intent rubric, so a
hand placement-only gold is never failed for copper it was never meant to carry.
Thresholds are documented + overridable (:class:`ConsiderationThresholds`).
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Optional

from silkroute.analysis.analysis.pdn import _parse_pads
from silkroute.analysis.analysis.thermal_geometry import exposed_pad_extent
from silkroute.core import sexpr
from silkroute.core.analysis.pdn_parse import _parse_pad_apertures

from ..pcb.board_net_names import spec_keyed
from .datasheet_intent import (
    IntentThresholds,
    _ramp_high,
    _ramp_low,
    score_datasheet_intent,
)
from .grader import (
    _parse_footprint_placements,
    _parse_vias_by_net,
    _ref_ground_net,
    _ref_pad_on_net,
    _zones,
    grade_recipe_compliance,
)
from .hot_loop_thermal import classified_off_ground_pad
from .schema import GROUND_ROLE_ALIASES
from .thermal_own_net import landed, zone_copper_by_net
from .thermal_pad_net import DC_RAIL

# --- thresholds --------------------------------------------------------------

@dataclass
class ConsiderationThresholds:
    """The τ bands turning a raw quantity into a [0,1] compliance. Each is a ramp
    (full credit at the *good* edge, zero at the *bad* edge) so the margin is a
    usable gradient. Documented + overridable; the gold board validates them."""

    # decouple proximity is graded on the cap's SLACK above the package courtyard
    # floor (the reducible looseness, not the raw distance — a cap AT the floor is
    # as close as the package allows): full credit at/under ``good`` (the routing
    # channel), zero at ``bad`` (a cap a full body off its pin).
    decouple_slack_good_mm: float = 0.75
    decouple_slack_bad_mm: float = 3.0
    # On a board with NO inner ground plane (≤2-layer) the decoupling loop must
    # close through the DEVICE's own GND pin (no plane via to absorb the return), so
    # the GND leg (cap GND pad → nearest device GND pin) is scored too — closing the
    # Goodhart hole where a cap hugs its power pin while its GND pad flies far from
    # the device GND pin. Full credit when the GND leg is within ``pin_sep +
    # gnd_allow`` (the cap sits beside the IC with its GND pad ~the pin separation
    # away — what the hand golds achieve), zero at ``loose_factor`` × that. On a board
    # WITH an inner GND plane (≥4-layer) the return is the via-to-plane (short,
    # vertical), so only the power leg is scored (byte-identical to before).
    decouple_gnd_allow_mm: float = 1.0
    decouple_gnd_loose_factor: float = 2.5
    # path: zero credit at this multiple of the courtyard-touch MST floor.
    path_loose_factor: float = 2.5
    # node: zero credit at this multiple of the node floor.
    node_loose_factor: float = 2.5
    # isolation: the rule's own ``min_clearance_mm`` is the *good* edge; zero credit
    # at this fraction of it (mirrors the datasheet-intent conditional ramp).
    isolation_bad_factor: float = 0.4
    # loop inductance: zero credit at this multiple of the overshoot budget L_max.
    loop_inductance_bad_factor: float = 3.0
    # courtyard-touch clearance added to each pair floor (mm).
    pair_clearance_mm: float = 0.2
    # per-cap return via radius for the thermal field count (mm).
    thermal_via_radius_mm: float = 2.0
    thermal_via_floor: int = 3


# the datasheet's "most critical" language → loop_min weighted highest. A
# consideration's own ``weight`` overrides its type default.
_DEFAULT_WEIGHTS: dict[str, float] = {
    "loop_min": 3.0, "decouple": 2.0, "isolation": 1.5,
    "path_short": 1.5, "node_min": 1.5, "plane": 1.0, "thermal": 1.0,
}


# --- per-rule + aggregate result --------------------------------------------

@dataclass
class ConsiderationCheck:
    """One layout consideration graded as a coordinate-free predicate."""
    rule: Optional[int]
    type: str
    tier: str                 # "placement" | "copper"
    nets: list[str]
    applicable: bool
    measured: Optional[float]
    unit: str
    threshold: Optional[float]
    margin: float             # [0,1] compliance
    weight: float
    satisfied: bool
    cite: str = ""
    # PROVENANCE (SR-1014). Empty ⇒ transcribed: the rule quotes the numbered
    # datasheet § in ``cite``. Non-empty ⇒ DERIVED: the rule was lifted
    # mechanically from the recipe field named here, and no datasheet text was
    # read for it. This has to survive the grading boundary — a grade computed
    # from derived rules that presents itself as datasheet compliance is the
    # SR-1011 defect class (a tool hiding which reference drove the layout).
    derived: str = ""
    detail: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    def line(self) -> str:
        if not self.applicable:
            return f"  [N/A ] rule {self.rule} {self.type}: {self.detail or '—'}"
        mv = "—" if self.measured is None else f"{self.measured:g}{self.unit}"
        tv = "" if self.threshold is None else f" (τ {self.threshold:g}{self.unit})"
        mark = "ok " if self.satisfied else "MISS"
        src = f" [derived:{self.derived}]" if self.derived else ""
        return (f"  [{mark}] rule {self.rule} {self.type}{src}: {mv}{tv}  "
                f"margin={self.margin:.2f} w={self.weight:g}"
                + (f"  — {self.detail}" if self.detail else ""))


@dataclass
class ConsiderationScore:
    """The rule-by-rule compliance scored on one board, with the weighted mean."""
    ic_ref: str
    ic_value: str
    part: str
    has_copper: bool
    checks: list[ConsiderationCheck] = field(default_factory=list)

    @property
    def mean(self) -> Optional[float]:
        cs = [c for c in self.checks if c.applicable]
        w = sum(c.weight for c in cs)
        return (sum(c.weight * c.margin for c in cs) / w) if w else None

    @property
    def placement_mean(self) -> Optional[float]:
        cs = [c for c in self.checks if c.applicable and c.tier == "placement"]
        w = sum(c.weight for c in cs)
        return (sum(c.weight * c.margin for c in cs) / w) if w else None

    def rule_scores(self) -> dict:
        """rule number (or type) → margin, for the applicable rules."""
        out: dict = {}
        for c in self.checks:
            if c.applicable:
                out[c.rule if c.rule is not None else c.type] = round(c.margin, 4)
        return out

    def misses(self) -> list:
        return [(c.rule, c.type) for c in self.checks
                if c.applicable and not c.satisfied]

    def summary(self) -> dict:
        def r(v):
            return None if v is None else round(v, 4)
        return {"ic": self.ic_ref, "part": self.part,
                "mean": r(self.mean), "placement_mean": r(self.placement_mean),
                "has_copper": self.has_copper,
                "rule_scores": self.rule_scores(),
                "misses": self.misses()}

    def report(self) -> str:
        lines = [f"layout-considerations — {self.part} (IC {self.ic_ref} "
                 f"{self.ic_value})  mean={self.mean} "
                 f"placement_mean={self.placement_mean}"]
        lines += [c.line() for c in self.checks]
        return "\n".join(lines)

    def to_dict(self) -> dict:
        return {"summary": self.summary(),
                "checks": [c.to_dict() for c in self.checks]}


# --- geometry helpers --------------------------------------------------------

def _net_points(circuit, pads, net_name: str) -> list[tuple[str, tuple[float, float]]]:
    """``(ref, world_xy)`` for every pad on ``net_name`` (across all parts)."""
    out = []
    for nn in circuit.nets:
        if nn.name != net_name:
            continue
        for (r, pd) in nn.nodes:
            p = pads.get((str(r), str(pd)))
            if p is not None:
                out.append((str(r), p.world_at))
    return out


def _part_centroids(circuit, pads, net_name: str) -> dict[str, tuple[float, float]]:
    """ref → mean of its pad centres on ``net_name`` (the part's footprint position
    on this net) — the node of the path-length MST (a net connects *parts*)."""
    acc: dict[str, list] = {}
    for ref, xy in _net_points(circuit, pads, net_name):
        acc.setdefault(ref, []).append(xy)
    return {r: (sum(p[0] for p in v) / len(v), sum(p[1] for p in v) / len(v))
            for r, v in acc.items()}


def _mst_edges(pts: list[tuple[float, float]]) -> list[tuple[int, int]]:
    """Prim's MST over Euclidean points → the (i, j) edge index pairs."""
    n = len(pts)
    if n < 2:
        return []
    in_tree = [False] * n
    best = [(math.inf, -1)] * n      # (dist, parent)
    best[0] = (0.0, -1)
    edges: list[tuple[int, int]] = []
    for _ in range(n):
        u = min((i for i in range(n) if not in_tree[i]),
                key=lambda i: best[i][0])
        in_tree[u] = True
        if best[u][1] >= 0:
            edges.append((best[u][1], u))
        for v in range(n):
            if not in_tree[v]:
                d = math.dist(pts[u], pts[v])
                if d < best[v][0]:
                    best[v] = (d, u)
    return edges


def _crt_half_fn():
    try:
        # SR-1901: the part's true size, not the box centred on its origin.
        from ..pcb.footprint_geom import courtyard_size_half_extents as f
        return f
    except Exception:
        return None


def _has_inner_gnd_plane(bound) -> bool:
    """True when the recipe pours a GROUND-role net on an inner (In*.Cu) layer — the
    decoupling return is then the via-to-plane (short, vertical), so the decouple
    check scores the power leg only. ≤2-layer (GND on B.Cu only) ⇒ False ⇒ the GND
    leg to the device pin is scored."""
    for pour, net in getattr(bound, "pours", []) or []:
        if net.rsplit("/", 1)[-1].upper() in GROUND_ROLE_ALIASES:
            if any(str(ly).startswith("In") for ly in getattr(pour, "layers", [])):
                return True
    return False


def _device_gnd_pins(circuit, pads, ic_ref) -> list[tuple[float, float]]:
    """World positions of the IC's own GROUND pads — the decoupling-loop return."""
    out = []
    for nn in circuit.nets:
        if nn.name.rsplit("/", 1)[-1].upper() not in GROUND_ROLE_ALIASES:
            continue
        for (r, pd) in nn.nodes:
            if r == ic_ref:
                p = pads.get((ic_ref, str(pd)))
                if p is not None:
                    out.append(p.world_at)
    return out


def _reach(crt_half, fp_of, placements, ref: str,
           ux: float, uy: float) -> Optional[float]:
    """Part ``ref``'s courtyard half-extent projected onto the unit direction
    ``(ux, uy)`` — the centre→courtyard-edge reach toward a neighbour. ``None`` when
    the geometry (catalog entry / placement) is unavailable."""
    if crt_half is None:
        return None
    try:
        rot = placements[ref][2]
        hw, hh = crt_half(SimpleNamespace(footprint=fp_of[ref], rotation_deg=rot))
    except Exception:
        return None
    return abs(ux) * hw + abs(uy) * hh


def _cap_body_mm(crt_half, fp_of, placements, ref: str) -> float | None:
    """One full cap-courtyard body span ``2·max(courtyard_half_extents(cap))`` — the
    geometric distance the r-th cap on a same-net chain must sit farther out (caps
    do not stack). Identical to the R5 chain step ``score_datasheet_intent`` uses
    for proximity/compactness; ``None`` when the geometry is unavailable."""
    if crt_half is None:
        return None
    try:
        rot = placements[ref][2]
        hw, hh = crt_half(SimpleNamespace(footprint=fp_of[ref], rotation_deg=rot))
    except Exception:
        return None
    return 2.0 * max(hw, hh)


def _loop_area_floor_mm2(grade, crt_half, fp_of, placements, th, measured):
    """The commutation-loop AREA budget, DERIVED FROM GEOMETRY (SR-1118).

    The budget is the flat ``IntentThresholds.loop_area_good_mm2`` (15 mm²), which
    its own introducing commit documented as "the honest *floor* the gold board
    proves achievable, not a first-principles target" (R5 was to calibrate it and
    never did — it geometry-derived proximity, node_min, path_short, compactness and
    the flying-cap loop_min branch, and left this one constant behind). SR-1052 then
    promoted that constant to a hard VERDICT, at which point a single number had to
    be ACHIEVABLE on every package. It is not, and the reason is dimensional: the
    measurement is a **sum over the hot-loop companions** of the quad [IC power pin →
    cap power pad → cap gnd pad → IC gnd pin], and to first order that quad is

        A ≈ ½·(pin-separation + cap pad span) · (pin → cap distance)

    — a package/footprint constant times the one distance the placer controls. A flat
    mm² total therefore charges a part for its own package: the TPS61235's VQFN-HR
    puts VOUT and PGND 1.62 mm apart against the BQ25622 QFN's 0.80 mm, and charges
    the third output cap on a chain ~3× the first, though caps cannot stack. That is
    geometry no correct placement can buy back — which is why the datasheet-faithful
    tps61235 hand gold read 18.31 mm² against τ = 15 mm² and SR-1118 was an
    UNSATISFIABLE rule, not a bad board.

    This function computes what the same cap set WOULD enclose at its irreducible
    distance — the achievability floor the caller uses to RAISE the flat band when
    the package demands it (never to lower it: absolute tightness must keep passing
    on its own, and a very tight board can still sit above its own escape floor).
    It is the same quantity the measurement computes, taken at each cap's
    IRREDUCIBLE distance instead of its actual one::

        τ = Σ_r  A_r · (floor_r + r·body_r) / d_r

    ``floor_r`` is the courtyard ESCAPE floor (``_proximity_floor``, the closest
    this cap can sit to this pin on this package), ``r`` its rank on the same net
    ordered nearest-first, and ``body_r`` one full cap body — verbatim the R5
    proximity/compactness chain. Since ``A_r / d_r`` is the placement-INVARIANT
    package constant, τ does not move when the placer moves a cap: the verdict is
    exactly "is every hot-loop cap within its irreducible distance", summed.

    No gold measurement enters. Returns ``(τ, detail)``, or ``None`` when the
    courtyard geometry is unavailable — INCLUDING when it covers only part of the
    loop, since a τ summed over fewer companions than ``measured`` is a false MISS.
    The caller then keeps the flat band as the documented fallback, mirroring
    ``prox_chain_step_mm``. ``measured`` is the intent check's Σ area, used purely
    as that coverage check."""
    seen: set[tuple[str, str]] = set()
    by_net: dict[str, list] = {}
    for c in getattr(grade, "companions", []):
        if not c.on_hot_loop or (c.ref, c.net) in seen:
            continue
        if (c.loop_area_mm2 is None or not c.pin_to_cap_mm
                or c.proximity_floor_mm is None):
            continue
        seen.add((c.ref, c.net))
        by_net.setdefault(c.net, []).append(c)
    if not by_net:
        return None
    tau = 0.0
    covered = 0.0
    detail: list[str] = []
    for _net, comps in sorted(by_net.items()):
        comps.sort(key=lambda c: c.pin_to_cap_mm)
        for rank, c in enumerate(comps):
            step = _cap_body_mm(crt_half, fp_of, placements, c.ref)
            if step is None:
                step = th.pair_clearance_mm
            target = c.proximity_floor_mm + rank * step
            a_floor = c.loop_area_mm2 * (target / c.pin_to_cap_mm)
            tau += a_floor
            covered += c.loop_area_mm2
            detail.append(f"{c.ref}(r{rank}) {c.loop_area_mm2:.1f}/{a_floor:.1f}")
    if tau <= 0.0:
        return None
    # COVERAGE: the budget must span the same quads the measurement summed. A
    # companion whose recipe carries no ``max_dist_mm`` has no proximity floor, so
    # it drops out here while still counting in ``measured`` — budgeting a subset
    # against a full sum would manufacture a MISS. Fall back to the flat band.
    if measured and abs(covered - measured) > 0.01 * measured:
        return None
    return tau, " ".join(detail)


def _pair_floor_mm(crt_half, fp_of, placements, ref_a, ref_b, pa, pb,
                   clearance: float) -> float:
    """Courtyard-touch centre-to-centre distance between parts ``a`` and ``b``
    along the a→b direction — the irreducible separation a placer can reach. Falls
    back to the actual distance (⇒ full credit) when the geometry is unavailable or
    the two refs are the same part (rigid)."""
    actual = math.dist(pa, pb)
    if ref_a == ref_b:
        return actual
    d = actual or 1.0
    ux, uy = (pb[0] - pa[0]) / d, (pb[1] - pa[1]) / d
    ra = _reach(crt_half, fp_of, placements, ref_a, ux, uy)
    rb = _reach(crt_half, fp_of, placements, ref_b, ux, uy)
    if ra is None or rb is None:
        return actual
    return ra + rb + clearance


# --- the scorer --------------------------------------------------------------

def score_layout_considerations(
    pcb_path: "str | Path",
    bound,
    circuit,
    *,
    thresholds: Optional[ConsiderationThresholds] = None,
    intent_thresholds: Optional[IntentThresholds] = None,
    part: str = "",
) -> ConsiderationScore:
    """Grade ``pcb_path`` against ``bound.recipe.layout_considerations`` (resolved
    on ``circuit``). Route-free for the placement tier (reads placed pads only); the
    copper tier additionally reads vias/zones and is N/A when the board has neither.

    Returns a :class:`ConsiderationScore` — per-rule margins + the weighted mean.
    A consideration whose roles don't resolve on this circuit is reported
    ``applicable=False`` (with a reason), never silently dropped."""
    th = thresholds or ConsiderationThresholds()
    pcb_path = Path(pcb_path)
    text = pcb_path.read_text()
    doc = sexpr.load(pcb_path)
    pads = _parse_pads(doc)
    vias, zones = spec_keyed(circuit, text, _parse_vias_by_net(text), _zones(text))  # SR-3170
    placements = _parse_footprint_placements(text)
    fp_of = {p.ref: p.footprint for p in getattr(circuit, "parts", [])}
    crt_half = _crt_half_fn()
    has_copper = bool(vias) or bool(zones)
    n4r = getattr(bound, "net_for_role", {})

    recipe = getattr(bound, "recipe", None)
    considerations = list(getattr(recipe, "layout_considerations", []) or [])

    score = ConsiderationScore(
        ic_ref=bound.ic_ref, ic_value=bound.ic_value,
        part=part or getattr(recipe, "name", ""), has_copper=has_copper)
    if not considerations:
        return score

    # shared graders — computed once, dispatched per rule.
    grade = grade_recipe_compliance(pcb_path, bound, circuit)
    intent = score_datasheet_intent(pcb_path, bound, circuit,
                                    thresholds=intent_thresholds, part=part)
    loop_check = next((c for c in intent.checks if c.archetype == "loop"), None)
    inner_plane = _has_inner_gnd_plane(bound)

    def _w(lc) -> float:
        return lc.weight if lc.weight is not None else _DEFAULT_WEIGHTS.get(lc.type, 1.0)

    def _na(lc, tier, detail, nets=()):
        score.checks.append(ConsiderationCheck(
            rule=lc.rule, type=lc.type, tier=tier, nets=list(nets),
            applicable=False, measured=None, unit="", threshold=None,
            margin=0.0, weight=_w(lc), satisfied=False, cite=lc.cite, derived=(lc.derived or ''),
            detail=detail))

    for lc in considerations:
        if lc.type == "loop_min":
            _grade_loop_min(score, lc, loop_check, grade, bound, pads, placements,
                            fp_of, crt_half, th, _w, _na)
        elif lc.type == "decouple":
            _grade_decouple(score, lc, bound, grade, circuit, pads, n4r,
                            placements, fp_of, crt_half, inner_plane, th, _w, _na)
        elif lc.type == "isolation":
            _grade_isolation(score, lc, circuit, pads, n4r, th, _w, _na)
        elif lc.type == "path_short":
            _grade_path_short(score, lc, circuit, pads, n4r, placements, fp_of,
                              crt_half, th, _w, _na)
        elif lc.type == "node_min":
            _grade_node_min(score, lc, bound, circuit, pads, n4r, placements,
                            fp_of, crt_half, th, _w, _na)
        elif lc.type == "plane":
            _grade_plane(score, lc, bound, zones, n4r, has_copper, _w, _na)
        elif lc.type == "thermal":
            _grade_thermal(score, lc, bound, circuit,
                           _parse_pad_apertures(doc), vias, has_copper,
                           th, _w, _na,
                           zone_copper=spec_keyed(circuit, text,
                                                  zone_copper_by_net(doc))[0])
    return score


def _grade_loop_min(score, lc, loop_check, grade, bound, pads, placements,
                    fp_of, crt_half, th, _w, _na):
    """The hot loop's minimisation. Two shapes:

    * power→ground commutation loop (buck/boost) — reuse the datasheet-intent loop
      check (device-pin quad; inductance-vs-L_max with electricals, area otherwise).
    * a between-pins FLYING-CAP loop (charge pump: CAP+↔CAP-, no ground leg) — the
      datasheet-intent quad needs a ground pad, so it reports N/A. Fall back to the
      bridge SPAN (cap straddling both pins) vs the bare pin-to-pin floor: the
      flying cap must span the two switch pins, and the tightest it can is that gap."""
    if loop_check is not None and loop_check.applicable:
        measured, threshold = loop_check.measured, loop_check.threshold
        margin, satisfied, detail = (loop_check.margin, loop_check.satisfied,
                                     loop_check.detail)
        # CONSIDERATIONS-LOCAL per-part overshoot calibration: rescale the
        # inductance budget L_max by loop_ring_fraction / electricals.ring_fraction
        # (an integrated-FET part that tolerates more SW overshoot than the generic
        # 0.25 default). Only the inductance-based loop (unit "nH") carries a ring
        # budget — the area-band fallback has none. Leaves score_datasheet_intent
        # (the intent gate) untouched: the budget is recomputed here, not in the recipe.
        if (lc.loop_ring_fraction is not None and loop_check.unit == "nH"
                and threshold):
            elec = getattr(bound, "electricals", None)
            base_ring = (elec.ring_fraction if elec is not None
                         and getattr(elec, "ring_fraction", None) else 0.25)
            threshold = threshold * (lc.loop_ring_fraction / base_ring)
            bad = threshold * th.loop_inductance_bad_factor
            margin = _ramp_low(measured, threshold, bad)
            satisfied = measured <= bad
            threshold = round(threshold, 2)
            detail = (f"{detail}  [considerations ring={lc.loop_ring_fraction:g} "
                      f"⇒ L_max={threshold:g}nH]")
        # SR-1118 — AREA regime (no switching electricals). The budget was the flat
        # ``IntentThresholds.loop_area_good_mm2`` (15 mm²), which SR-1052 promoted to a
        # hard verdict; on a package whose commutation quad is geometrically wider
        # than that, the rule became UNSATISFIABLE (tps61235's datasheet-faithful hand
        # gold: 18.31 mm² vs τ 15 mm²). RAISE the budget to the geometry-derived floor
        # whenever the floor is higher — a threshold below what the package + cap
        # chain can physically achieve is not a gate. It NEVER lowers the budget: a
        # tight board must still be admitted on absolute area alone (measured: the
        # max38641 PLACER board encloses 0.54 mm² — 4× tighter than its own gold — yet
        # sits 1.46× its own escape floor, so a purely relative budget would fail it).
        #
        # ``margin`` is deliberately NOT recomputed. SR-1052's split is "margin stays
        # soft (it is the score); satisfied is the verdict", and ``place_best`` SELECTS
        # candidates on ``placement_mean`` — re-anchoring the ramp here saturates the
        # loop term and stops it ranking, which is the SR-1076 failure mode (measured on
        # this change: tps61235's stage-3 winner flipped to two broadside caps,
        # m3_orient 1.0 → 0.8). Verdict only ⇒ the placer is byte-unchanged.
        if loop_check.unit.startswith("mm²") and measured is not None:
            floor = _loop_area_floor_mm2(grade, crt_half, fp_of, placements, th,
                                         measured)
            if floor is not None:
                raised = max(threshold or 0.0, floor[0])
                detail = (f"{detail}  [geometric floor {floor[0]:.2f}mm² "
                          f"(A/d·d_floor, chain-stepped): {floor[1]}"
                          + ("; RAISES the flat band"
                             if raised > (threshold or 0.0) + 1e-9
                             else "; flat band stands") + "]")
                threshold = round(raised, 2)
        # SR-1052: the loop budget is a first-principles number (L_max =
        # ring·VIN·t_edge/I, or the area band), so the VERDICT is hard at the
        # budget. The intent check's ``satisfied`` is a soft band (up to
        # ``loop_inductance_bad_factor`` × the budget) that leaked into the rule
        # verdict — a 17.3 nH loop read as satisfied against a 15 nH budget.
        # ``margin`` stays soft (it is the score); ``satisfied`` is the verdict.
        if measured is not None and threshold:
            satisfied = measured <= threshold
        score.checks.append(ConsiderationCheck(
            rule=lc.rule, type=lc.type, tier="placement",
            nets=loop_check.nets or lc.nets, applicable=True,
            measured=measured, unit=loop_check.unit,
            threshold=threshold, margin=margin,
            weight=_w(lc), satisfied=satisfied,
            cite=lc.cite, derived=(lc.derived or ''), detail=detail))
        return
    # flying-cap fallback: a hot-loop between-pins companion (no ground leg).
    ic = bound.ic_ref
    bridge = next((c for c in grade.companions
                   if c.on_hot_loop and c.between_pin
                   and c.bridge_span_mm is not None), None)
    if bridge is not None:
        p1 = pads.get((ic, str(bridge.ic_pin)))
        p2 = pads.get((ic, str(bridge.between_pin)))
        if p1 is not None and p2 is not None:
            pin_gap = math.dist(p1.world_at, p2.world_at)
            # the cap is pushed off the pin-to-pin line by any pin between the two
            # (the SOIC charge pump has GND between CAP+/CAP-), so the irreducible
            # bridge admits the cap's own body span (clearance + 2·reach) — the cap
            # can't be smaller than itself, mirroring node_min.
            d = pin_gap or 1.0
            ux, uy = ((p2.world_at[0] - p1.world_at[0]) / d,
                      (p2.world_at[1] - p1.world_at[1]) / d)
            cr = _reach(crt_half, fp_of, placements, bridge.ref, ux, uy)
            floor = pin_gap + th.pair_clearance_mm + (2.0 * cr if cr is not None else 0.0)
            measured = bridge.bridge_span_mm
            margin = _ramp_low(measured, floor, floor * th.path_loose_factor)
            score.checks.append(ConsiderationCheck(
                rule=lc.rule, type=lc.type, tier="placement", nets=lc.nets,
                applicable=True, measured=round(measured, 2), unit="mm",
                threshold=round(floor, 2), margin=margin, weight=_w(lc),
                satisfied=measured <= floor * th.path_loose_factor, cite=lc.cite,
                derived=(lc.derived or ''),
                detail=(f"{bridge.ref} flying-cap bridge span {measured:.2f}mm vs "
                        f"pin-to-pin floor {floor:.2f}mm "
                        f"({bridge.ic_pin}↔{bridge.between_pin})")))
            return
    _na(lc, "placement", "no hot-loop companions resolved", lc.nets)


def _grade_decouple(score, lc, bound, grade, circuit, pads, n4r, placements,
                    fp_of, crt_half, inner_plane, th, _w, _na):
    """The bypass cap closest to its pin, graded on the decoupling LOOP.

    POWER LEG (always) — the cap's net pad to its IC pin, scored on the SLACK above
    the package courtyard floor (a cap AT the floor is as close as the package allows).

    GND LEG (only when there is NO inner ground plane — a ≤2-layer board) — the cap's
    GND pad to the nearest DEVICE GND pin. Without an inner plane the decoupling loop
    must close through the device's own GND pin, so a cap that hugs its power pin while
    its GND pad flies far from the device GND pin is a BAD decoupler the power leg
    alone can't see (the ams1117 C1 Goodhart hole). Full credit when the GND leg is
    within ``pin_sep + one cap body`` (the natural geometry once the cap sits at its
    power pin); the score is the mean of the two legs. With an inner GND plane the
    return is the via-to-plane, so only the power leg is scored (byte-identical to the
    plane-board behaviour).

    The rule is "place THE bypass cap close to the pin": the nearest matching cap is
    graded; a farther bulk reservoir on the same rail is a separate consideration."""
    net = n4r.get(lc.net_role) if lc.net_role else None
    if not net:
        _na(lc, "placement", f"net_role {lc.net_role!r} unresolved")
        return
    comps = [c for c in grade.companions
             if c.net == net and (lc.role is None or c.role == lc.role)
             and c.pin_to_cap_mm is not None]
    if not comps:
        _na(lc, "placement", f"no bypass cap on {net}", [net])
        return
    near = min(comps, key=lambda c: c.pin_to_cap_mm)
    floor = near.proximity_floor_mm
    if floor is None:                            # geometry unavailable → vs budget
        budget = (lc.max_dist_mm if lc.max_dist_mm is not None
                  else near.max_dist_mm) or 0.0
        floor = budget
    slack = max(0.0, near.pin_to_cap_mm - floor)
    power_margin = _ramp_low(slack, th.decouple_slack_good_mm,
                             th.decouple_slack_bad_mm)

    # GND leg — only on a board with no inner ground plane.
    gnd_margin = None
    gnd_leg = pin_sep = None
    ic = bound.ic_ref
    if not inner_plane and near.ic_pin:
        dev_gnd = _device_gnd_pins(circuit, pads, ic)
        g = _ref_ground_net(circuit, near.ref, near.net)
        cg = pads.get((near.ref, g[0])) if g else None
        ppin = pads.get((ic, str(near.ic_pin)))
        if dev_gnd and cg is not None and ppin is not None:
            gnd_leg = min(math.dist(cg.world_at, d) for d in dev_gnd)
            pin_sep = min(math.dist(ppin.world_at, d) for d in dev_gnd)
            good = pin_sep + th.decouple_gnd_allow_mm   # cap beside the IC, GND pad
            gnd_margin = _ramp_low(gnd_leg, good, good * th.decouple_gnd_loose_factor)

    if gnd_margin is None:
        margin = power_margin
        satisfied = slack <= th.decouple_slack_bad_mm and margin > 0.0
    else:
        margin = 0.5 * (power_margin + gnd_margin)
        satisfied = margin >= 0.5
    loops = [c.mounting_loop_nh for c in comps if c.mounting_loop_nh is not None]
    detail = (f"{near.ref} power leg {near.pin_to_cap_mm:.2f}mm (slack {slack:.2f}); "
              + (f"GND leg {gnd_leg:.2f}mm vs pin_sep {pin_sep:.2f} "
                 f"[pwr {power_margin:.2f}/gnd {gnd_margin:.2f}]; "
                 if gnd_margin is not None else "(inner plane — via return); ")
              + f"{len(comps)} cap(s) on {net}"
              + (f"; ΣL≈{sum(loops):.2f}nH" if loops else ""))
    score.checks.append(ConsiderationCheck(
        rule=lc.rule, type=lc.type, tier="placement", nets=[net],
        applicable=True, measured=round(slack, 2), unit="mm slack",
        threshold=round(th.decouple_slack_good_mm, 2), margin=margin,
        weight=_w(lc), satisfied=satisfied, cite=lc.cite,
        derived=(lc.derived or ''), detail=detail))


def _grade_isolation(score, lc, circuit, pads, n4r, th, _w, _na):
    """Min pad↔pad clearance: the ``sensitive`` net vs the ``noisy`` node, vs
    ``min_clearance_mm`` — the keepout *constraint* lifted to a *score*."""
    s_net, n_net = n4r.get(lc.sensitive), n4r.get(lc.noisy)
    if not s_net or not n_net:
        _na(lc, "placement",
            f"sensitive={lc.sensitive!r}/noisy={lc.noisy!r} unresolved")
        return
    # SR-1225: the sensitive side is the copper the DESIGNER adds — companion pads
    # on FB/VOS — never the anchor IC's own pin. On a 0.5 mm-pitch QFN the IC's
    # FB pin sits ~1.4 mm from its SW pins, so counting it made the rule
    # unsatisfiable and blind to where the divider actually went (TPS62130:
    # 1.41 mm on the bare grid AND on the recipe board). The noisy side keeps
    # the IC's SW pins — a divider parked against the SW pin is exactly what
    # the datasheet forbids.
    s_pts = [xy for r, xy in _net_points(circuit, pads, s_net) if r != score.ic_ref]
    n_pts = [xy for _r, xy in _net_points(circuit, pads, n_net)]
    if not s_pts or not n_pts:
        _na(lc, "placement",
            f"no companion pads on {s_net} or no pads on {n_net}", [s_net, n_net])
        return
    clear = min(math.dist(a, b) for a in s_pts for b in n_pts)
    good = lc.min_clearance_mm if lc.min_clearance_mm is not None else 2.0
    bad = good * th.isolation_bad_factor
    margin = _ramp_high(clear, good, bad)
    score.checks.append(ConsiderationCheck(
        rule=lc.rule, type=lc.type, tier="placement", nets=[s_net, n_net],
        applicable=True, measured=round(clear, 2), unit="mm",
        threshold=round(good, 2), margin=margin, weight=_w(lc),
        satisfied=clear >= good, cite=lc.cite, derived=(lc.derived or ''),
        detail=f"min {lc.sensitive}↔{lc.noisy} pad clearance {clear:.2f}mm"))


def _grade_path_short(score, lc, circuit, pads, n4r, placements, fp_of,
                      crt_half, th, _w, _na):
    """Each named net's part-centroid MST length vs the courtyard-touch floor —
    short + direct (length only; direction is never scored)."""
    roles = lc.nets or ([lc.net] if lc.net else [])
    measured = floor = 0.0
    graded: list[str] = []
    for role in roles:
        net = n4r.get(role)
        if not net:
            continue
        cents = _part_centroids(circuit, pads, net)
        refs = sorted(cents)
        if len(refs) < 2:
            continue
        pts = [cents[r] for r in refs]
        edges = _mst_edges(pts)
        for (i, j) in edges:
            measured += math.dist(pts[i], pts[j])
            floor += _pair_floor_mm(crt_half, fp_of, placements,
                                    refs[i], refs[j], pts[i], pts[j],
                                    th.pair_clearance_mm)
        graded.append(net)
    if not graded or floor <= 0:
        _na(lc, "placement", "no multi-part net to grade", roles)
        return
    margin = _ramp_low(measured, floor, floor * th.path_loose_factor)
    score.checks.append(ConsiderationCheck(
        rule=lc.rule, type=lc.type, tier="placement", nets=graded,
        applicable=True, measured=round(measured, 2), unit="mm",
        threshold=round(floor, 2), margin=margin, weight=_w(lc),
        satisfied=measured <= floor * th.path_loose_factor, cite=lc.cite,
        derived=(lc.derived or ''),
        detail=f"MST {measured:.2f}mm vs floor {floor:.2f}mm over {graded}"))


def _grade_node_min(score, lc, bound, circuit, pads, n4r, placements, fp_of,
                    crt_half, th, _w, _na):
    """The switching-node copper SPAN — the IC pin on the node to its net's other
    parts — vs the courtyard-touch floor (small node area = low radiated EMI)."""
    role = lc.net or (lc.nets[0] if lc.nets else None)
    net = n4r.get(role) if role else None
    if not net:
        _na(lc, "placement", f"net {role!r} unresolved")
        return
    ic = bound.ic_ref
    anchor_pad = None
    for r, xy in _net_points(circuit, pads, net):
        if r == ic:
            anchor_pad = xy
            break
    pts = _net_points(circuit, pads, net)
    if anchor_pad is None or len(pts) < 2:
        _na(lc, "placement", f"node {net} has no IC pin or <2 pads", [net])
        return
    # span = the farthest node pad from the IC pin; floor = the irreducible span
    # when that part sits courtyard-adjacent. The part's SW pad can lie anywhere
    # within its courtyard, so the floor admits the part's FULL courtyard span along
    # the axis (clearance + 2·reach), not just its half-reach: "the switch node can't
    # be smaller than the inductor that sits in it."
    span = floor = 0.0
    for r, xy in pts:
        if r == ic:
            continue
        d = math.dist(anchor_pad, xy)
        if d > span:
            span = d
            ux, uy = ((xy[0] - anchor_pad[0]) / (d or 1.0),
                      (xy[1] - anchor_pad[1]) / (d or 1.0))
            rb = _reach(crt_half, fp_of, placements, r, ux, uy)
            floor = (th.pair_clearance_mm + 2.0 * rb) if rb is not None else d
    if floor <= 0:
        _na(lc, "placement", f"node {net} floor unavailable", [net])
        return
    margin = _ramp_low(span, floor, floor * th.node_loose_factor)
    score.checks.append(ConsiderationCheck(
        rule=lc.rule, type=lc.type, tier="placement", nets=[net],
        applicable=True, measured=round(span, 2), unit="mm",
        threshold=round(floor, 2), margin=margin, weight=_w(lc),
        satisfied=span <= floor * th.node_loose_factor, cite=lc.cite, derived=(lc.derived or ''),
        detail=f"{net} span {span:.2f}mm vs floor {floor:.2f}mm (IC pin→node)"))


def _grade_plane(score, lc, bound, zones, n4r, has_copper, _w, _na):
    """A return/power plane present on the net (copper tier — N/A with no copper)."""
    role = lc.net or (lc.nets[0] if lc.nets else None)
    net = n4r.get(role) if role else None
    if not net:
        _na(lc, "copper", f"net {role!r} unresolved")
        return
    if not has_copper:
        _na(lc, "copper", "needs a routed/poured board", [net])
        return
    present = any(znet == net for (znet, _layer) in zones)
    score.checks.append(ConsiderationCheck(
        rule=lc.rule, type=lc.type, tier="copper", nets=[net], applicable=True,
        measured=1.0 if present else 0.0, unit="", threshold=1.0,
        margin=1.0 if present else 0.0, weight=_w(lc), satisfied=present,
        cite=lc.cite, derived=(lc.derived or ''),
        detail=(f"{net} plane present" if present else f"no {net} pour")))


def _grade_thermal(score, lc, bound, circuit, pads, vias, has_copper,
                   th, _w, _na, zone_copper=None):
    """A via field under the dissipating pad couples it to the plane (copper tier).

    Counts ground vias inside the IC's **exposed-pad** extent, and reports N/A
    when the package has no exposed pad (SR-1325) — the same
    :mod:`...analysis.thermal_geometry` rule the generator uses, so the two
    cannot disagree about whether the part has a thermal pad. N/A too when the
    exposed pad is not on the ground net (SR-3523), with the generator's reason —
    unless that net is a DC rail (SR-3608): then the count is of the pad's OWN-net
    vias that land in same-net copper on another layer (``zone_copper``, the
    :func:`.thermal_own_net.zone_copper_by_net` table), the copper the
    generator lays with them. A via with nothing to land in is not counted.

    Requires DRILLED vias — N/A on a placement-only/unrouted gold (a poured plane
    alone isn't the via field), so the hand board is not failed for fab copper it
    was never meant to carry."""
    if not vias:
        _na(lc, "copper", "no drilled vias (placement-only/unrouted board)")
        return
    ic = bound.ic_ref
    # the thermal pad's world position: the IC pad whose role is the named pad, else
    # the IC's ground pad; fall back to the IC pad bbox.
    gnet = None
    for nn in circuit.nets:
        if nn.name.rsplit("/", 1)[-1].upper() in GROUND_ROLE_ALIASES:
            if any(r == ic for (r, _pd) in nn.nodes):
                gnet = nn.name
                break
    if gnet is None or not any(r == ic for (r, _n) in pads):
        _na(lc, "copper", "no IC ground net / pads")
        return
    # SR-1325: measure the EXPOSED PAD, and say so honestly when there isn't one.
    # This used to count vias inside the bbox of every IC pad and report them
    # "under the {ic} thermal pad" — so a 5-pin SOT-23, which has no thermal pad
    # at all, scored 1.0 on a feature its package does not have. The rule's own
    # declared ``pad`` field was never read. An N/A check that never counts is
    # better than a satisfied check measuring the wrong thing (SR-1226).
    extent = exposed_pad_extent(pads, ic)
    if extent is None:
        _na(lc, "copper",
            f"{ic}'s package has no exposed thermal pad (lead-frame) — "
            f"a via field under the body is not a thermal path", nets=[gnet])
        return
    # SR-3523: the pad is there but is not ground (a VOUT tab, an SW bar). The
    # count below is of GROUND vias, which such a pad cannot carry: it read
    # "0 GND vias", a miss no legal board could fix. The generator refuses the
    # same pad for the same reason, and this quotes it.
    off = classified_off_ground_pad(circuit, pads, bound, gnet)
    if off is not None and off["kind"] == DC_RAIL:
        _grade_own_net_thermal(score, lc, off, pads, extent, vias, zone_copper,
                               th, _w)
        return
    if off is not None:
        _na(lc, "copper", f"{off['reason']} — a ground via field is not graded "
                          f"on it", nets=[off["net"]])
        return
    x0, y0, x1, y1 = extent
    count = sum(1 for (vx, vy) in vias.get(gnet, [])
                if x0 <= vx <= x1 and y0 <= vy <= y1)
    margin = _ramp_high(count, th.thermal_via_floor, 0)
    score.checks.append(ConsiderationCheck(
        rule=lc.rule, type=lc.type, tier="copper", nets=[gnet], applicable=True,
        measured=count, unit=" vias", threshold=th.thermal_via_floor,
        margin=margin, weight=_w(lc), satisfied=count >= th.thermal_via_floor,
        cite=lc.cite,
        derived=(lc.derived or ''),
        detail=f"{count} GND vias on {ic}'s exposed pad"))



def _grade_own_net_thermal(score, lc, off, pads, extent, vias, zone_copper, th, _w):
    """SR-3608: a DC-rail exposed pad — count its own-net vias that land in
    same-net copper on another layer; vias with no landing copper do not count."""
    net, ic = off["net"], off["ic"]
    pad_layers = {ly for p in pads.get((ic, off["pad"]), ()) for ly in getattr(p, "layers", ())}
    # the field grids the extent edge to edge, and the board file rounds the
    # coordinates: 1 µm of slack keeps an edge via from reading off the pad
    # (tlv1117 measured 56 of 64 without it)
    e = 1e-3
    x0, y0, x1, y1 = extent
    on_pad = [(vx, vy) for (vx, vy) in vias.get(net, [])
              if x0 - e <= vx <= x1 + e and y0 - e <= vy <= y1 + e]
    copper = (zone_copper or {}).get(net)
    hits = [lyr for lyr in (landed(xy, copper, pad_layers) for xy in on_pad) if lyr]
    count = len(hits)
    where = f" in {net} copper on {', '.join(sorted(set(hits)))}" if hits else ""
    detail = f"{count} {net} vias on {ic}'s exposed pad (a DC rail){where}"
    if len(on_pad) > count:
        detail += (f"; {len(on_pad) - count} more reach no {net} copper on "
                   f"another layer and are not counted")
    score.checks.append(ConsiderationCheck(
        rule=lc.rule, type=lc.type, tier="copper", nets=[net], applicable=True,
        measured=count, unit=" vias", threshold=th.thermal_via_floor,
        margin=_ramp_high(count, th.thermal_via_floor, 0), weight=_w(lc),
        satisfied=count >= th.thermal_via_floor, cite=lc.cite,
        derived=(lc.derived or ''), detail=detail))


__all__ = [
    "ConsiderationThresholds", "ConsiderationCheck", "ConsiderationScore",
    "score_layout_considerations",
]

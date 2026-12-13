"""R1 — ``score_datasheet_intent``: grade a layout's **compliance with the
datasheet's written layout guidelines**, not its resemblance to the example
figure.

The concept (design/datasheet_rubric_placement_kickoff_2026-06-17.md): a
datasheet figure is *one* realisation on *one* board (its outline, layer count,
pin geometry, part set). The absolute angles/positions don't transfer — the
angle-oracle "lies" (``dont_trust_lex_tuple_alone``). What *does* transfer is the
**intent** behind each numbered guideline: *minimise the hot loop*, *place the
caps at their pins*, *keep I2C off the SW node*. Each intent is a **parametric
predicate on the candidate layout, independent of absolute coordinates** — an
area, a distance, an octant, a clearance — so it grades the design's *quality*
rather than its *pose*.

This realises ``datasheet_equivalence_is_the_bar``: the bar is "did the layout
realise the datasheet's intent," not "does it look like Figure 11-2."

Two tiers
---------
The rubric splits along what the geometry can answer:

* **placement tier** — scorable from the footprint poses alone (loop area,
  proximity, side-of-IC, isolation, opposite-side). This is the subject of
  *component-placement* scoring and is validated against the hand-authored GOOD
  boards (which are placement-only: poses + maybe pours, **no** vias). Every
  placement-tier metric is a function of *relative* pad positions, so it is
  invariant to the Edge.Cuts outline and to a global translation of the board
  (the kickoff's pose-insensitivity bar). Distances/areas/clearances are also
  rotation-invariant; the side-octant axis is board-frame (rotate the side map
  via ``grade_side_fidelity(rot_k=…)`` to make it rotation-invariant too).

* **copper tier** — needs a routed/poured board (via stitching, inner-layer
  assignment, plane stack). Reported separately and marked ``applicable=False``
  when the board carries no vias/zones, so a placement-only GOOD board is not
  unfairly failed for copper it was never meant to have.

The rubric is **assembled from the bound recipe** (the compiled datasheet
artifact: companions + budgets + hot_loop + keepout + wide_nets + pours), so
"datasheet → rubric" is realised today without PDF auto-extraction (that is the
upstream research problem; this hand-bound rubric is its oracle). Thresholds are
documented and overridable (:class:`IntentThresholds`); the honest-floor τ
problem (loop-area floor, SW↔I2C clearance) is the calibration follow-up (R5).
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

from silkroute.analysis.analysis.ac_pdn import ReturnPlane, mounting_loop_inductance
from silkroute.analysis.analysis.pdn import _parse_pads, trace_min_width_mm
from silkroute.core import sexpr

from ..pcb.board_net_names import spec_keyed
from .grader import (
    _body_centres,
    _ic_pads_on_net,
    _loop_area_mm2,
    _parse_footprint_placements,
    _parse_segment_widths_by_net,
    _parse_vias_by_net,
    _proximity_floor,
    _ref_ground_net,
    _ref_pad_on_net,
    _side_octant,
    _zones,
    board_return_plane,
    grade_side_fidelity,
)
from .schema import SIDE_OCTANTS, octant_distance

# --- threshold bands ---------------------------------------------------------

@dataclass
class IntentThresholds:
    """The τ bands that turn a raw quantity into a [0,1] satisfaction margin.

    Each band is ``(good, bad)``: full credit at the *good* edge, zero at the
    *bad* edge, linear between (a ramp, not a step — so the margin is a usable
    gradient for an optimiser, R4). ``good`` is the honest *floor* the gold
    board proves achievable, not a first-principles target (R5 calibrates these
    properly; for now they are documented and overridable)."""

    # proximity: full credit at/under the per-companion target, zero at
    # ``loose_factor`` × target (the cap drifted well off its pin). The target is
    # NET-STRUCTURAL, and (R5) GEOMETRY-DERIVED — no gold calibration:
    #  • the package courtyard floor (``_proximity_floor``) — the DRC/courtyard-
    #    respecting achievable spacing for the nearest cap on a net;
    #  • a per-rank CHAIN step — the 2nd/3rd cap on one net legitimately chains
    #    outward (PMID C1→C2, VOUT C2→C3→C4 in the gold), so rank r adds r·step.
    #    The step is now ONE CAP BODY (``2·max(courtyard_half_extents(cap))``):
    #    each successive cap on the chain sits a full cap courtyard farther out,
    #    a geometry fact, not the old gold-tuned 2.0 mm constant.
    #  • an ISOLATION relax — a keepout victim (I2C pull-up) is pulled off its pin
    #    on purpose to satisfy the SW↔I2C guideline, so its target is loosened by
    #    the keepout's own clearance (``isolation_good_mm``), the distance the rule
    #    itself demands — not the old gold-tuned 3.0 mm constant.
    # The two fields below are now FALLBACKS, used only when the cap geometry is
    # unavailable (footprint not in the catalog). See R5 status doc.
    proximity_loose_factor: float = 2.5
    prox_chain_step_mm: float = 2.0      # FALLBACK chain step (geometry-derived by default)
    prox_isolation_relax_mm: float = 3.0  # FALLBACK iso relax (isolation_good_mm by default)

    # hot-loop commutation area (mm²) FALLBACK band, summed over the hot-loop
    # companions' [IC power pin → cap power pad → cap gnd pad → IC gnd pin] quads.
    # Used only when the recipe carries no switching electricals (no VIN / hot-loop
    # current). With electricals present the loop check grades the loop's
    # first-principles mounting INDUCTANCE against the physical overshoot budget
    # ``L_max = ring_fraction·VIN·t_edge / I`` (ΔV = L·di/dt ≤ ring_fraction·VIN),
    # NOT this area band — see the loop check + :class:`~.schema.Electricals`.
    loop_area_good_mm2: float = 15.0
    loop_area_bad_mm2: float = 60.0
    # multiplier on L_max where the inductance ramp hits zero (loop "bad" at this
    # many times the overshoot budget).
    loop_inductance_bad_factor: float = 3.0

    # isolation: min pad↔pad clearance between the aggressor net (SW) and each
    # victim net (SDA/SCL). Higher is better.
    isolation_good_mm: float = 2.5
    isolation_bad_mm: float = 0.3

    # compactness: the companion cluster is graded against its irreducible
    # courtyard ESCAPE FLOOR (not the datasheet budget), so credit keeps climbing
    # as parts are tucked tighter and only saturates at physical contact — the
    # gradient the budget-anchored loop/proximity/isolation terms lack (they read
    # full credit for anything within budget, so a loose-but-in-budget layout
    # scores the same as a tight one). ``compact_loose_factor`` is the multiple of
    # the floor at which the compactness ramp hits zero.
    compact_loose_factor: float = 2.5

    # side-of-IC agreement counted "satisfied" at/above this (corner pads read an
    # adjacent octant at half credit — 7/8 ≈ 0.875 is one such miss tolerated).
    side_satisfied_at: float = 0.85

    # guard ring (precision LDO SET shield): the guard net should sit ADJACENT to
    # the protected high-impedance node (the ring is anchored next to it). Lower
    # guard↔protected pad distance is better. The copper-tier ring-zone check is a
    # documented follow-on (needs zone emission); this is the placement proxy.
    guard_adjacent_good_mm: float = 1.5
    guard_adjacent_bad_mm: float = 5.0

    # copper-tier presence floors (reused from grade_strategic_completeness).
    via_field_floor: int = 3
    return_vias_floor: int = 2
    sw_drop_vias_floor: int = 2


def _ramp_low(value: float, good: float, bad: float) -> float:
    """1.0 when ``value`` ≤ ``good`` (lower is better), 0.0 at ≥ ``bad``."""
    if bad <= good:
        return 1.0 if value <= good else 0.0
    return max(0.0, min(1.0, (bad - value) / (bad - good)))


def _ramp_high(value: float, good: float, bad: float) -> float:
    """1.0 when ``value`` ≥ ``good`` (higher is better), 0.0 at ≤ ``bad``."""
    if good <= bad:
        return 1.0 if value >= good else 0.0
    return max(0.0, min(1.0, (value - bad) / (good - bad)))


# --- per-item + aggregate result --------------------------------------------

@dataclass
class IntentCheck:
    """One guideline graded as a geometry-robust predicate.

    ``margin`` ∈ [0,1] is the satisfaction (how far inside the intent), the
    figure an optimiser would climb; ``measured`` is the raw observable (mm²,
    mm, count, fraction) so a human can see *why*; ``quote`` carries the
    datasheet text (auditable provenance)."""

    archetype: str           # loop|proximity|side|isolation|placement_relation|layer|via_stitch|conductor
    label: str
    tier: str                # "placement" | "copper"
    nets: list[str]
    applicable: bool
    measured: Optional[float]
    unit: str
    threshold: Optional[float]
    margin: float
    weight: float
    satisfied: bool
    quote: str = ""
    detail: str = ""
    # An inner-layer claim with no datasheet TEXT source (figure-only): surfaced
    # and EXCLUDED from the score (applicable=False) — realising an unsupported
    # claim is not a graded intent (layout_considerations_from_datasheet_text).
    over_reach: bool = False

    def to_dict(self) -> dict:
        return asdict(self)

    def line(self) -> str:
        if not self.applicable:
            tag = "OVR " if self.over_reach else "N/A "
            return f"  [{tag}] {self.label}: {self.detail or 'not applicable'}"
        mv = "—" if self.measured is None else f"{self.measured:g}{self.unit}"
        tv = "" if self.threshold is None else f" (τ {self.threshold:g}{self.unit})"
        mark = "ok " if self.satisfied else "MISS"
        return (f"  [{mark}] {self.label}: {mv}{tv}  "
                f"margin={self.margin:.2f} w={self.weight:g}"
                + (f"  — {self.detail}" if self.detail else ""))


@dataclass
class DatasheetIntentScore:
    """The per-guideline rubric scored on one board, with tier + total rollups."""

    ic_ref: str
    ic_value: str
    part: str
    has_copper: bool
    checks: list[IntentCheck] = field(default_factory=list)

    def _agg(self, tier: Optional[str]) -> Optional[float]:
        cs = [c for c in self.checks
              if c.applicable and (tier is None or c.tier == tier)]
        w = sum(c.weight for c in cs)
        return (sum(c.weight * c.margin for c in cs) / w) if w else None

    @property
    def placement_score(self) -> Optional[float]:
        return self._agg("placement")

    @property
    def copper_score(self) -> Optional[float]:
        return self._agg("copper")

    @property
    def aggregate(self) -> Optional[float]:
        return self._agg(None)

    def summary(self) -> dict:
        def r(v):
            return None if v is None else round(v, 4)
        return {
            "ic": self.ic_ref,
            "part": self.part,
            "placement_score": r(self.placement_score),
            "copper_score": r(self.copper_score),
            "aggregate": r(self.aggregate),
            "has_copper": self.has_copper,
            "misses": [c.label for c in self.checks
                       if c.applicable and not c.satisfied],
            "over_reach": [c.label for c in self.checks if c.over_reach],
        }

    def report(self) -> str:
        lines = [f"datasheet-intent — {self.part} (IC {self.ic_ref} "
                 f"{self.ic_value})",
                 f"  placement_score={self.placement_score} "
                 f"copper_score={self.copper_score} "
                 f"aggregate={self.aggregate}"]
        lines.append("  -- placement tier --")
        lines += [c.line() for c in self.checks if c.tier == "placement"]
        lines.append("  -- copper tier --")
        lines += [c.line() for c in self.checks if c.tier == "copper"]
        return "\n".join(lines)

    def to_dict(self) -> dict:
        return {"summary": self.summary(),
                "checks": [c.to_dict() for c in self.checks]}


# --- the scorer --------------------------------------------------------------

def score_datasheet_intent(
    pcb_path: "str | Path",
    bound,
    circuit,
    *,
    side_map: "Optional[dict[str, str]]" = None,
    thresholds: Optional[IntentThresholds] = None,
    quotes: "Optional[dict[str, str]]" = None,
    part: str = "",
    plane_depth_mm: float | None = None,
) -> DatasheetIntentScore:
    """Grade ``pcb_path`` against the datasheet intent of ``bound`` (a
    :class:`~.binder.BoundRecipe`) resolved on ``circuit``.

    Route-free for the placement tier (reads placed pads only); the copper tier
    additionally reads vias/zones and is marked N/A when the board has neither.
    ``side_map`` overrides the recipe's own ``side_hint`` map for the side check;
    ``quotes`` maps an archetype key → the datasheet guideline text (provenance).
    """
    (th, q, pcb_path, text, pads, vias, zones, has_copper, score, hot) = _intent_load(
        thresholds=thresholds, quotes=quotes, pcb_path=pcb_path, bound=bound, part=part
    )

    _intent_loop_check(
        bound=bound, hot=hot, plane_depth_mm=plane_depth_mm, pcb_path=pcb_path, text=text,
        pads=pads, circuit=circuit, th=th, score=score, q=q
    )

    (placements, keepout_all, victim_nets, _ind_sw_anchors, by_net,
     _cap_body_mm) = _intent_proximity_setup(
        text=text, circuit=circuit, bound=bound, pads=pads
    )

    _intent_proximity_checks(
        by_net=by_net, _cap_body_mm=_cap_body_mm, th=th, victim_nets=victim_nets, score=score, q=q
    )

    _intent_side_check(
        side_map=side_map, _ind_sw_anchors=_ind_sw_anchors, bound=bound, pcb_path=pcb_path,
        placements=placements, pads=pads, score=score, th=th, q=q
    )

    _intent_keepout_check(
        circuit=circuit, pads=pads, keepout_all=keepout_all, score=score, th=th, q=q
    )

    _intent_opposite_side_check(
        pads=pads, bound=bound, score=score, q=q
    )

    _intent_conditional_check(
        bound=bound, circuit=circuit, pads=pads, score=score
    )

    _intent_guard_ring_check(
        bound=bound, circuit=circuit, pads=pads, th=th, score=score
    )

    # SR-3240: the copper tables are keyed by the BOARD's net names; the recipe looks
    # nets up by the SPEC's, so a net SR-2943 followed to KiCad's auto-name is re-keyed.
    vias, zones, seg_widths = spec_keyed(
        circuit, text, vias, zones, _parse_segment_widths_by_net(text))
    _append_copper_checks(score, bound, circuit, pads, vias, zones,
                          has_copper, th, q, seg_widths)
    return score


def _intent_guard_ring_check(
    *,
    bound,
    circuit,
    pads,
    th,
    score,
):
    """Guard-ring check, when the recipe declares one, as a placement proxy (the faithful copper
    ring is a copper-tier follow-on): the protected node's companions sit hugged by the guard
    net's companions and clear of every foreign net's, the IC's own pins excluded.

    Extracted verbatim from ``score_datasheet_intent`` (SR-1830).
    """
    # 7. Guard ring — an equipotential SHIELD around a high-impedance node (the
    #    precision-LDO SET pin), NOT an aggressor→victim keepout. A guard ring is a
    #    copper feature; the faithful verification (a ring zone of the guard net
    #    encircling the protected pad) is a copper-tier follow-on. The placement-
    #    observable proxy graded here: the guard net sits ADJACENT to the protected
    #    node (the ring is anchored next to it) AND the protected node is kept clear
    #    of FOREIGN (non-guard, non-GND) nets. Pose-robust (pad-distance based).
    gr = getattr(bound.recipe, "guard_ring", None)
    if gr is not None:
        n4r = getattr(bound, "net_for_role", {})
        prot_net, guard_net = n4r.get(gr.encircle), n4r.get(gr.net)
        gnd_net = n4r.get("GND") or n4r.get("PGND")

        # Exclude the IC's own pins: the SET↔neighbour-pin pitch is fixed, so this
        # placement-tier proxy grades the COMPANION geometry (is RSET/CSET hugged
        # by the guard caps and kept from foreign caps); IC-pin-adjacent leakage is
        # the copper ring's job (the follow-on copper-tier check).
        def _comp_points(net):
            out = []
            for nn in circuit.nets:
                if nn.name != net:
                    continue
                for (r, pd) in nn.nodes:
                    if r == bound.ic_ref:
                        continue
                    p = pads.get((r, str(pd)))
                    if p is not None:
                        out.append(p.world_at)
            return out

        prot_pts = _comp_points(prot_net) if prot_net else []
        guard_pts = _comp_points(guard_net) if guard_net else []
        foreign_pts = []
        exclude = {prot_net, guard_net, gnd_net, None}
        for nn in circuit.nets:
            if nn.name in exclude:
                continue
            for (r, pd) in nn.nodes:
                if r == bound.ic_ref:
                    continue
                p = pads.get((r, str(pd)))
                if p is not None:
                    foreign_pts.append(p.world_at)
        if prot_pts and guard_pts:
            d_guard = min(math.hypot(a[0] - b[0], a[1] - b[1])
                          for a in prot_pts for b in guard_pts)
            d_foreign = (min(math.hypot(a[0] - b[0], a[1] - b[1])
                             for a in prot_pts for b in foreign_pts)
                         if foreign_pts else None)
            # margin: guard net adjacent to the protected node (low-is-good). If a
            # FOREIGN pad is nearer than the guard, the shield isn't anchored where
            # it should be → halve the credit.
            base = _ramp_low(d_guard, th.guard_adjacent_good_mm,
                             th.guard_adjacent_bad_mm)
            shielded = d_foreign is None or d_guard <= d_foreign
            margin = base if shielded else base * 0.5
            score.checks.append(IntentCheck(
                archetype="guard_ring",
                label=f"{gr.net} guard ring around {gr.encircle}",
                tier="placement", nets=[guard_net, prot_net], applicable=True,
                measured=round(d_guard, 2), unit="mm",
                threshold=th.guard_adjacent_good_mm, margin=margin, weight=1.0,
                satisfied=d_guard <= th.guard_adjacent_bad_mm and shielded,
                quote=gr.text_source or "",
                detail=(f"guard {gr.net} {d_guard:.2f} mm from {gr.encircle}"
                        + (f"; nearest foreign net {d_foreign:.2f} mm "
                           f"({'guard is closest' if shielded else 'FOREIGN closer'})"
                           if d_foreign is not None else "; no foreign nets")
                        + " [copper ring-zone check: follow-on]")))

    # ---- COPPER TIER (needs a routed/poured board) --------------------------


def _intent_conditional_check(
    *,
    bound,
    circuit,
    pads,
    score,
):
    """The recipe's conditional check ("X required UNLESS placed away"), when it declares one: if
    every part on the away-role nets sits at least the minimum clearance from every part on the
    from-role nets, the requirement is N/A; closer than that, it becomes required and is
    flagged.

    Extracted verbatim from ``score_datasheet_intent`` (SR-1830).
    """
    # 6. Conditional — "X required UNLESS placed away" (the mini-predicate). The
    #    antecedent is placement separation: if every part on an ``away_roles`` net
    #    sits >= min_clearance from every part on a ``from_roles`` net, the
    #    ``requirement`` is N/A (the board legitimately omits it, e.g. the BQ
    #    separate analog-GND plane); otherwise it becomes active and is flagged.
    cond = getattr(bound.recipe, "conditional", None)
    if cond is not None:
        n4r = getattr(bound, "net_for_role", {})

        def _role_points(roles):
            out = []
            for role in roles:
                net = n4r.get(role)
                if not net:
                    continue
                for nn in circuit.nets:
                    if nn.name == net:
                        for (r, pd) in nn.nodes:
                            if r == bound.ic_ref:
                                continue            # the IC isn't an analog part
                            p = pads.get((r, str(pd)))
                            if p is not None:
                                out.append(p.world_at)
            return out

        away_pts = _role_points(cond.away_roles)
        from_pts = _role_points(cond.from_roles)
        if away_pts and from_pts:
            clearance = min(math.hypot(a[0] - b[0], a[1] - b[1])
                            for a in away_pts for b in from_pts)
            satisfied = clearance >= cond.min_clearance_mm   # antecedent holds → N/A
            score.checks.append(IntentCheck(
                archetype="conditional", label=f"conditional: {cond.requirement}",
                tier="placement", nets=[], applicable=True,
                measured=round(clearance, 2), unit="mm",
                threshold=cond.min_clearance_mm,
                margin=_ramp_high(clearance, cond.min_clearance_mm,
                                  cond.min_clearance_mm * 0.4),
                weight=1.0, satisfied=satisfied,
                quote=cond.text_source or "",
                detail=(f"N/A by exemption — analog parts {clearance:.1f} mm "
                        f"≥ {cond.min_clearance_mm:g} from power; "
                        f"{cond.requirement} not required"
                        if satisfied else
                        f"REQUIRED — analog parts only {clearance:.1f} mm "
                        f"< {cond.min_clearance_mm:g} from power; "
                        f"{cond.requirement} now needed")))



def _intent_opposite_side_check(
    *,
    pads,
    bound,
    score,
    q,
):
    """Opposite-side check: companions the recipe puts on the far layer from the IC are actually
    placed there.

    Extracted verbatim from ``score_datasheet_intent`` (SR-1830).
    """
    # 5. Placement relation — "opposite side" companions (the BTST boot cap) land
    #    on the layer opposite the IC.
    ic_layer = "F.Cu"
    for (ref, _n), p in pads.items():
        if ref == bound.ic_ref and p.layers:
            ic_layer = p.layers[0]
            break
    opp = [bc for bc in bound.companions if getattr(bc, "side", "") == "opposite"]
    if opp:
        on_opp = 0
        det = []
        for bc in opp:
            comp_layer = None
            for (ref, _n), p in pads.items():
                if ref == bc.ref and p.layers:
                    comp_layer = p.layers[0]
                    break
            ok = comp_layer is not None and comp_layer != ic_layer
            on_opp += int(ok)
            det.append(f"{bc.ref}:{comp_layer or '?'}{'✓' if ok else '✗'}")
        score.checks.append(IntentCheck(
            archetype="placement_relation", label="opposite-side companion",
            tier="placement", nets=sorted({bc.net for bc in opp}),
            applicable=True, measured=on_opp, unit=f"/{len(opp)}",
            threshold=len(opp), margin=on_opp / len(opp), weight=1.0,
            satisfied=on_opp == len(opp),
            quote=q.get("placement_relation", ""),
            detail=" ".join(det)))



def _intent_keepout_check(
    *,
    circuit,
    pads,
    keepout_all,
    score,
    th,
    q,
):
    """Keep-out check, as a placement proxy: each aggressor net's minimum pad clearance to its
    victim nets against the isolation thresholds, the weight split evenly across the recipe's
    keep-out pairs.

    Extracted verbatim from ``score_datasheet_intent`` (SR-1830).
    """
    # 4. Isolation — keep the victim nets away from the aggressor switch node. Min
    #    pad↔pad distance between the aggressor net's pads (incl. the IC SW pin)
    #    and each victim net's pads. A placement-level proxy for the routed
    #    clearance (the faithful check needs the route). ONE check per aggressor —
    #    a multi-rail part (the ADP5052 quad buck) has several SWx↔FBx pairs, each
    #    graded; the weight is split so the isolation archetype keeps its total
    #    weight regardless of how many switch nodes the part has.
    def _net_points(net_name: str) -> list[tuple[float, float]]:
        out = []
        for nn in circuit.nets:
            if nn.name != net_name:
                continue
            for (r, pd) in nn.nodes:
                p = pads.get((r, str(pd)))
                if p is not None:
                    out.append(p.world_at)
        return out

    iso_w = 1.0 / len(keepout_all) if keepout_all else 1.0
    for aggr_net, vics in keepout_all:
        aggr_pts = _net_points(aggr_net)
        clearance = None
        for vnet in vics:
            vpts = _net_points(vnet)
            for a in aggr_pts:
                for v in vpts:
                    d = math.hypot(a[0] - v[0], a[1] - v[1])
                    clearance = d if clearance is None else min(clearance, d)
        iso_applicable = clearance is not None
        score.checks.append(IntentCheck(
            archetype="isolation",
            label=f"{aggr_net}↔{'/'.join(vics)} isolation (placement proxy)",
            tier="placement", nets=[aggr_net] + list(vics),
            applicable=iso_applicable,
            measured=round(clearance, 2) if iso_applicable else None, unit="mm",
            threshold=th.isolation_good_mm if iso_applicable else None,
            margin=(_ramp_high(clearance, th.isolation_good_mm, th.isolation_bad_mm)
                    if iso_applicable else 0.0),
            weight=iso_w,
            satisfied=iso_applicable and clearance >= th.isolation_bad_mm,
            quote=q.get("isolation", ""),
            detail=f"min {aggr_net}↔{'/'.join(vics)} pad clearance"))



def _intent_side_check(
    *,
    side_map,
    _ind_sw_anchors,
    bound,
    pcb_path,
    placements,
    pads,
    score,
    th,
    q,
):
    """Side-fidelity check: grade which IC side each companion sits on against the golden side map
    (or the IC-pin hints), discounting a systematic mirror, appended as the side check.

    Extracted verbatim from ``score_datasheet_intent`` (SR-1830).
    """
    # 3. Side-of-IC — does each group land on the figure's side of the IC? Reuses
    #    the promoted octant metric (exact=1.0, adjacent=0.5). Pose-robust modulo
    #    a global rotation (rotate the map via rot_k to make it rotation-free).
    # External-FET inductors are placed at the FET SW node (per lever A), not by their
    # recipe side_hint — so EXCLUDE them from the side check (grading a W/E hint where
    # the FET node is N/S would penalise a correct layout). Only when the caller didn't
    # pass an explicit side_map; integrated converters have no bridge inductors ⇒ the
    # gold corpus is byte-identical.
    # Build the golden side map from the recipe hints, with two exclusions (both
    # no-ops on the gold corpus ⇒ byte-identical there):
    #  (a) the half-bridge-placed power-stage parts — the inductor (at the FET SW
    #      node) and the boot cap (at the controller boot pin) — whose side is the
    #      pin's edge, not their W/E figure hint (lever A / boot work).
    #  (b) SYNTHETIC-FOOTPRINT guard: the side_hint encodes the datasheet FIGURE's
    #      side, trustworthy only when the footprint reproduces the datasheet pinout.
    #      We measure that directly — how far each hint sits from the companion's OWN
    #      anchor-pin octant. When the footprint reproduces the pinout (the gold
    #      corpus) every hint lands within 1 octant of its pin (bq25622/tps61235 1/10
    #      off, tps25810 0/7); a lone outlier is a genuine corner-pad effect. But when
    #      a MAJORITY of a part's hints disagree with the pin layout (tps59124 9/11,
    #      tps546c23 15/21), the footprint does NOT reproduce the datasheet pinout (a
    #      synthetic catalog stand-in) — so the WHOLE side map is a phantom: a
    #      companion at its pin (the proximity-correct, routable spot) can satisfy
    #      neither the misaligned hints (rewarding it would chase a phantom) nor be
    #      fairly failed for missing them. In that systematic case mark the side term
    #      NOT-APPLICABLE (excluded from the score, like the copper tier on a
    #      placement-only board) and lean on the physically-reliable loop / proximity /
    #      compactness / isolation terms instead. Gold-safe: golds are <50% misaligned
    #      so the guard never engages (design/leverc_floorplan_scoping_2026-06-27.md).
    _side_map = side_map
    if _side_map is None and _ind_sw_anchors:
        # exclude the half-bridge-placed power-stage parts: the inductor (at the FET
        # SW node) and the boot cap (tucked at the controller boot pin) — their side
        # is the pin's edge, not their W/E figure hint.
        _side_map = {bc.ref: bc.side_hint for bc in bound.companions
                     if getattr(bc, "side_hint", None)
                     and bc.ref not in _ind_sw_anchors
                     and getattr(bc, "role", None) != "boot"}
    # SR-1943: sides are measured about the IC's BODY centre, not its ``(at …)``
    # (pin 1 of a DIP / pin header) — for the companions and for the pins alike.
    centres = _body_centres(Path(pcb_path).read_text())
    sf = grade_side_fidelity(pcb_path, bound, side_map=_side_map, centres=centres)

    # systematic footprint↔hint mismatch over the GRADED companions (those in the
    # golden map sf used): fraction whose hint is ≥2 octants off their anchor pin.
    ic_at = centres.get(bound.ic_ref) if bound.ic_ref in placements else None
    _golden = (_side_map if _side_map is not None
               else {bc.ref: bc.side_hint for bc in bound.companions
                     if getattr(bc, "side_hint", None)})
    _ic_hint = {bc.ref: (bc.ic_pin, bc.side_hint) for bc in bound.companions}
    _off = 0
    _graded = 0
    for ref, hint in _golden.items():
        if hint not in SIDE_OCTANTS:              # "under" / non-octant ⇒ not a side
            continue
        pin = _ic_hint.get(ref, (None, None))[0]
        p = pads.get((bound.ic_ref, str(pin))) if (ic_at and pin) else None
        if p is None:
            continue
        _graded += 1
        po = _side_octant(p.world_at[0] - ic_at[0], p.world_at[1] - ic_at[1])
        if octant_distance(po, hint) >= 2:
            _off += 1
    _systematic = bool(_graded) and _off > _graded / 2.0

    side_applicable = sf.max_score > 0 and not _systematic
    agreement = sf.agreement if sf.max_score > 0 else 0.0
    score.checks.append(IntentCheck(
        archetype="side", label="side-of-IC placement", tier="placement",
        nets=[], applicable=side_applicable,
        measured=round(agreement, 3) if sf.max_score > 0 else None, unit="",
        threshold=th.side_satisfied_at if side_applicable else None,
        margin=agreement if side_applicable else 0.0, weight=2.0,
        satisfied=side_applicable and agreement >= th.side_satisfied_at,
        quote=q.get("side", ""),
        detail=(f"side term N/A — footprint does not reproduce the datasheet pinout "
                f"({_off}/{_graded} hints ≥2 octants off their pin), side hints "
                f"unreliable" if _systematic
                else ("; ".join(sf.summary()["mismatches"])
                      if side_applicable else "no sided companions"))))



def _intent_proximity_checks(
    *,
    by_net,
    _cap_body_mm,
    th,
    victim_nets,
    score,
    q,
):
    """Proximity and compactness checks: each companion's margin against its datasheet distance,
    per net, appended as the proximity check and the compact-cluster check.

    Extracted verbatim from ``score_datasheet_intent`` (SR-1830).
    """
    prox_margins: list[float] = []
    prox_offenders: list[str] = []
    worst_ratio = 0.0
    prox_nets: set[str] = set()
    # COMPACTNESS accumulator: the SAME companions graded against the irreducible
    # courtyard ESCAPE FLOOR (``_proximity_floor``) instead of the datasheet budget,
    # so the credit keeps climbing as a part is tucked tighter and only saturates at
    # physical contact — the gradient the budget-anchored proximity term lacks (it
    # reads 1.0 for anything within budget, so a loose-but-in-budget inductor/FB
    # divider scores the same as a tucked one). See the compactness check below.
    compact_margins: list[float] = []
    compact_offenders: list[str] = []
    for net, items in by_net.items():
        prox_nets.add(net)
        items.sort(key=lambda t: t[0])          # nearest first; extras chain
        for rank, (d, bc, floor) in enumerate(items):
            base = bc.max_dist_mm
            if floor is not None and floor > base:
                base = floor                     # can't beat the package floor
            # chain step: one full cap body per rank (geometry-derived); fall back
            # to the gold-tuned constant only when the cap geometry is unavailable.
            step = _cap_body_mm(bc.ref)
            if step is None:
                step = th.prox_chain_step_mm
            target = base + rank * step
            iso_relax = th.isolation_good_mm if net in victim_nets else 0.0
            target += iso_relax              # keepout victim pulled off on purpose
            prox_margins.append(_ramp_low(d, target, target * th.proximity_loose_factor))
            worst_ratio = max(worst_ratio, d / target)
            if d > target:
                tag = ("[iso]" if net in victim_nets
                       else "[chain]" if rank else "[floor]")
                prox_offenders.append(f"{bc.ref}:{d:.1f}>{target:.1f}{tag}")
            # compactness: anchor the SAME ramp on the irreducible escape floor
            # (NOT the budget), keeping the legitimate chain/keepout outward offsets
            # so a deliberately-chained or keepout-relaxed part is not punished for
            # the spacing the layout intends. Only graded where the floor geometry
            # is available (else there is no irreducible target to climb toward).
            if floor is not None:
                ctarget = floor + rank * step + iso_relax
                cm = _ramp_low(d, ctarget, ctarget * th.compact_loose_factor)
                compact_margins.append(cm)
                if cm < 1.0:
                    compact_offenders.append(f"{bc.ref}:{d:.1f}/{ctarget:.1f}")
    prox_applicable = bool(prox_margins)
    score.checks.append(IntentCheck(
        archetype="proximity", label="companion proximity to pin",
        tier="placement", nets=sorted(prox_nets), applicable=prox_applicable,
        measured=round(worst_ratio, 2) if prox_applicable else None,
        unit="× target",
        threshold=1.0 if prox_applicable else None,
        margin=(sum(prox_margins) / len(prox_margins)) if prox_applicable else 0.0,
        weight=2.0,
        satisfied=prox_applicable and not prox_offenders,
        quote=q.get("proximity", ""),
        detail=("over net-structural target: " + ", ".join(prox_offenders))
        if prox_offenders
        else (f"all {len(prox_margins)} within target" if prox_applicable else "")))

    # 2b. Compactness / intentionality — the companion cluster graded against its
    #     irreducible courtyard floor, so the metric DISCRIMINATES among layouts
    #     that all clear the datasheet budgets (the loop, proximity, and isolation
    #     terms all saturate at full credit there, so "good enough" reads the same
    #     as "as tight as physically possible" — max38641 scores 0.980 with the
    #     inductor a cap off SW and the FB divider untucked). This term only
    #     saturates at physical contact, giving an optimiser a real tightness
    #     gradient (design/nogold_placement_routing_rescope_2026-06-24.md — the P0
    #     placement-quality metric gap). Geometry-derived (no gold constant): the
    #     floor is the package courtyard escape, the same one the proximity check
    #     uses as its lower bound. N/A when no companion has resolvable geometry.
    compact_applicable = bool(compact_margins)
    score.checks.append(IntentCheck(
        archetype="compactness", label="companion compactness (vs courtyard floor)",
        tier="placement", nets=sorted(prox_nets), applicable=compact_applicable,
        measured=(round(sum(compact_margins) / len(compact_margins), 3)
                  if compact_applicable else None),
        unit="", threshold=1.0 if compact_applicable else None,
        margin=(sum(compact_margins) / len(compact_margins)) if compact_applicable
        else 0.0,
        weight=1.5,
        satisfied=compact_applicable and not compact_offenders,
        quote=q.get("compactness", ""),
        detail=("loose vs floor: " + ", ".join(compact_offenders))
        if compact_offenders
        else (f"all {len(compact_margins)} at the courtyard floor"
              if compact_applicable else "no companion geometry")))



def _intent_proximity_setup(
    *,
    text,
    circuit,
    bound,
    pads,
) -> tuple:
    """Proximity setup: footprint placements, the keep-out victim nets, the inductor-to-SW anchors,
    and each companion's distance to its anchor grouped by net, with the capacitor body size
    each margin is judged against.

    Extracted verbatim from ``score_datasheet_intent`` (SR-1830).
    """
    # 2. Proximity — companions at/under their pin→cap target ("place the bypass
    #    caps close to the pins"). The target is NET-STRUCTURAL and (R5)
    #    GEOMETRY-DERIVED — no gold calibration: the per-net nearest cap is graded
    #    against its package courtyard floor (``_proximity_floor`` — the DRC/
    #    courtyard-clean achievable spacing); extra same-net caps chain outward by
    #    rank, each step = ONE FULL CAP BODY (``2·max(courtyard_half_extents(cap))``,
    #    the cap's own courtyard extent), so the r-th cap sits r cap-bodies out; and
    #    a keepout victim (I2C pull-up, deliberately pulled off its pin) is relaxed
    #    by the keepout's own clearance (``isolation_good_mm``). The old gold-tuned
    #    ``prox_chain_step_mm``/``prox_isolation_relax_mm`` constants survive only as
    #    fallbacks for when the cap geometry isn't available.
    placements = _parse_footprint_placements(text)
    fp_of = {p.ref: p.footprint for p in getattr(circuit, "parts", [])}
    try:
        from ..pcb.footprint_geom import courtyard_size_half_extents as _crt_half  # SR-1901
    except Exception:
        _crt_half = None
    keepout_all = (getattr(bound, "keepout_nets_all", None)
                   or ([bound.keepout_nets] if bound.keepout_nets else []))
    victim_nets: set[str] = set()
    for _agg, _vics in keepout_all:
        victim_nets.update(_vics)

    # gather (achieved d, package floor) per budgeted companion, grouped by net.
    # ANCHOR: normally the IC pin on the companion's net. A buck OUTPUT cap sits on
    # the regulated output node (VOUTx), which is downstream of the inductor and is
    # NOT an IC pin — so it has no ic_pin. Anchor it instead to the INDUCTOR that
    # bridges into its net (SWx → inductor → VOUTx): the datasheet wants the output
    # cap close to the inductor (guideline "place the inductor + output capacitor
    # close to the IC" / "short, thick traces ... to the output capacitors"). This
    # lets a multi-rail part's output caps be graded, not silently dropped.
    inductors = [c for c in bound.companions if c.role == "inductor"]
    # External-FET controllers: an inductor's SW pin is the controller's SENSE pin,
    # but the inductor physically sits at the FET pair's SW node (the FETs are the
    # power stage, placed away from the controller). Anchor its proximity to the FET
    # switch-node pad, where it belongs — else a correct layout reads as "far from the
    # SW pin". Empty on integrated converters ⇒ the gold corpus is byte-identical.
    from ..pcb.half_bridge import inductor_sw_anchors
    _ind_sw_anchors = inductor_sw_anchors(circuit.nets, {bound.ic_ref})
    def _inductor_anchor_on(net: str, exclude_ref: str):
        """``(ind_ref, ind_pad)`` for the inductor bridging into ``net`` (the
        regulated output node), or ``(None, None)``."""
        for ind in inductors:
            if ind.ref == exclude_ref:
                continue
            inum = _ref_pad_on_net(circuit, net, ind.ref)
            ip = pads.get((ind.ref, inum)) if inum else None
            if ip is not None:
                return ind.ref, ip
        return None, None

    by_net: dict[str, list] = {}
    seen_prox: set[tuple[str, str]] = set()
    for bc in bound.companions:
        _intent_companion_distance(
            bc=bc,
            seen_prox=seen_prox,
            circuit=circuit,
            pads=pads,
            _ind_sw_anchors=_ind_sw_anchors,
            _inductor_anchor_on=_inductor_anchor_on,
            _crt_half=_crt_half,
            placements=placements,
            fp_of=fp_of,
            by_net=by_net,
        )

    def _cap_body_mm(comp_ref: str) -> Optional[float]:
        """One full cap-courtyard body span ``2·max(courtyard_half_extents(cap))``
        — the geometric distance the r-th cap on a chain sits farther out — from
        the cap's footprint + placed rotation, mirroring ``_proximity_floor``'s
        SimpleNamespace construction. ``None`` when the geometry is unavailable
        (the caller then uses the ``prox_chain_step_mm`` fallback)."""
        if _crt_half is None:
            return None
        from types import SimpleNamespace
        try:
            _x, _y, rot = placements[comp_ref]
            hw, hh = _crt_half(SimpleNamespace(footprint=fp_of[comp_ref],
                                               rotation_deg=rot))
        except Exception:
            return None
        return 2.0 * max(hw, hh)
    return (
        placements,
        keepout_all,
        victim_nets,
        _ind_sw_anchors,
        by_net,
        _cap_body_mm,
    )


def _intent_companion_distance(
    *,
    bc,
    seen_prox,
    circuit,
    pads,
    _ind_sw_anchors,
    _inductor_anchor_on,
    _crt_half,
    placements,
    fp_of,
    by_net,
) -> None:
    """Measure one recipe companion's pad to its anchor and file ``(distance, companion, floor)``
    under its net in ``by_net``, once per (ref, net). The anchor is the IC pin; for an
    external-FET inductor, the FET's SW pad; for a cap on a net that also carries an inductor,
    whichever of the IC pin and the inductor output it actually sits nearer; with no IC pin, the
    inductor. ``floor`` is the closest the two courtyards allow. A companion with no placed pad
    or no anchor is skipped.

    The body of a loop in ``score_datasheet_intent``'s proximity setup (SR-1830), extracted
    verbatim; called once per item. A ``continue`` of the loop became ``return``.
    """
    if bc.max_dist_mm is None:
        return
    if (bc.ref, bc.net) in seen_prox:
        return
    cnum = _ref_pad_on_net(circuit, bc.net, bc.ref)
    cpad = pads.get((bc.ref, cnum)) if cnum else None
    if cpad is None:
        return
    _hb = _ind_sw_anchors.get(bc.ref)
    if _hb is not None:                     # external-FET inductor → FET SW node
        fet_ref, sw_net = _hb
        fnum = _ref_pad_on_net(circuit, sw_net, fet_ref)
        fp = pads.get((fet_ref, str(fnum))) if fnum else None
        anchor_ref = fet_ref if fp is not None else bc.ic_ref
        anchor_pad = fp if fp is not None else pads.get((bc.ic_ref, str(bc.ic_pin)))
    elif bc.ic_pin:
        anchor_ref = bc.ic_ref
        anchor_pad = pads.get((bc.ic_ref, str(bc.ic_pin)))
        # A cap on a net that ALSO carries an inductor sits on the regulated
        # OUTPUT node (downstream of the inductor): the datasheet wants it close
        # to the INDUCTOR, not the IC sense pin it merely shares the net with
        # (e.g. the tps546c23 output caps tucked at the inductor read 11-16 mm
        # from the IC VOUT pin -> phantom proximity miss; same shape as the
        # external-FET inductor re-anchor above). Grade to whichever of
        # {IC pin, inductor output} the cap is ACTUALLY near (min) -- so a
        # correct inductor-output tuck scores, and a cap genuinely at the IC pin
        # is unchanged (min can only lower the distance, never raise it).
        ind_ref, ind_pad = _inductor_anchor_on(bc.net, bc.ref)
        if ind_pad is not None:
            d_ic = math.hypot(cpad.world_at[0] - anchor_pad.world_at[0],
                              cpad.world_at[1] - anchor_pad.world_at[1]) \
                if anchor_pad is not None else float("inf")
            d_ind = math.hypot(cpad.world_at[0] - ind_pad.world_at[0],
                               cpad.world_at[1] - ind_pad.world_at[1])
            if d_ind < d_ic:
                anchor_ref, anchor_pad = ind_ref, ind_pad
    else:                                   # no IC pin (output node) → inductor
        anchor_ref, anchor_pad = _inductor_anchor_on(bc.net, bc.ref)
        if anchor_pad is None:
            return
    if anchor_pad is None:
        return
    seen_prox.add((bc.ref, bc.net))
    d = math.hypot(cpad.world_at[0] - anchor_pad.world_at[0],
                   cpad.world_at[1] - anchor_pad.world_at[1])
    floor = _proximity_floor(_crt_half, placements, fp_of, anchor_pad.world_at,
                             cpad.world_at, anchor_ref, bc.ref)
    by_net.setdefault(bc.net, []).append((d, bc, floor))


def _intent_loop_check(
    *,
    bound,
    hot,
    plane_depth_mm,
    pcb_path,
    text,
    pads,
    circuit,
    th,
    score,
    q,
):
    """Hot-loop check: the area and (with the electricals) the mounting-loop inductance of every
    hot-loop companion's path to the IC, at the loop current's trace width and over the return
    plane, appended as the loop check.

    Extracted verbatim from ``score_datasheet_intent`` (SR-1830).
    """
    loop_area_total = 0.0
    loop_ind_total = 0.0          # Σ mounting-loop inductance (H)
    loop_detail: list[str] = []
    loop_nets: list[str] = []
    seen_loop: set[tuple[str, str]] = set()

    # I_loop: the hot loop's load current — max ``current_a`` among the wide nets
    # whose net is a hot-loop net (the rail that swings the switch). None ⇒ no
    # current binding, so the inductance path is unavailable (→ area fallback).
    i_loop = None
    for w, wnet in getattr(bound, "wide_nets", []):
        if wnet in hot and getattr(w, "current_a", None) is not None:
            i_loop = w.current_a if i_loop is None else max(i_loop, w.current_a)
    elec = getattr(bound, "electricals", None)
    use_inductance = bool(elec is not None and elec.vin_v is not None
                          and i_loop is not None)
    # current-derived loop trace width (wide copper for a high-current rail lowers
    # the loop inductance); 0.3 mm fallback when no current is bound.
    loop_w_mm = trace_min_width_mm(i_loop, external=True) if i_loop is not None else 0.3
    # SR-1144: the loop's HEIGHT is the depth to the layer the return actually
    # closes through — read off this board's emitted stackup + its ground pours,
    # not a fixed 0.2 mm "typical 4-layer prepreg". On a 2-layer board that
    # return is B.Cu at the full board thickness (~1.5 mm), which the old
    # constant understated by ~8x; and even on a 4-layer board the first inner
    # copper is the plane only if it is actually ground-poured.
    ret_plane = (board_return_plane(pcb_path, text) if plane_depth_mm is None
                 else ReturnPlane(depth_mm=plane_depth_mm,
                                  provenance=f"caller override {plane_depth_mm} mm"))
    plane_depth = ret_plane.depth_mm

    for bc in bound.companions:
        if bc.net not in hot or not bc.ic_pin:
            continue
        if (bc.ref, bc.net) in seen_loop:
            continue
        seen_loop.add((bc.ref, bc.net))
        ic_pad = pads.get((bc.ic_ref, str(bc.ic_pin)))
        cnum = _ref_pad_on_net(circuit, bc.net, bc.ref)
        cpad = pads.get((bc.ref, cnum)) if cnum else None
        g = _ref_ground_net(circuit, bc.ref, bc.net)
        gpad = pads.get((bc.ref, g[0])) if g else None
        if not (ic_pad and cpad and gpad):
            continue
        ic_gnd_pads = _ic_pads_on_net(circuit, pads, bc.ic_ref, g[1])
        if not ic_gnd_pads:
            continue
        ic_gnd = min(ic_gnd_pads, key=lambda p: math.hypot(
            p.world_at[0] - ic_pad.world_at[0],
            p.world_at[1] - ic_pad.world_at[1]))
        quad = [ic_pad.world_at, cpad.world_at, gpad.world_at, ic_gnd.world_at]
        area = _loop_area_mm2(quad)
        loop_area_total += area
        # the loop's two horizontal runs: IC power pin → cap power pad, and
        # cap ground pad → IC ground pin (the return).
        pin_to_cap = math.hypot(cpad.world_at[0] - ic_pad.world_at[0],
                                cpad.world_at[1] - ic_pad.world_at[1])
        cap_to_ret = math.hypot(ic_gnd.world_at[0] - gpad.world_at[0],
                                ic_gnd.world_at[1] - gpad.world_at[1])
        loop_ind_total += mounting_loop_inductance(
            pin_to_cap, cap_to_ret, plane_depth_mm=plane_depth,
            trace_width_mm=loop_w_mm)
        loop_nets.append(bc.net)
        loop_detail.append(f"{bc.ref}:{area:.1f}")
    loop_applicable = bool(loop_detail)

    if loop_applicable and use_inductance:
        # ΔV = L·di/dt = L·I/t_edge ≤ ring_fraction·VIN ⇒ L_max budget.
        l_loop_nh = loop_ind_total * 1e9
        l_max = elec.ring_fraction * elec.vin_v * (elec.switch_edge_ns * 1e-9) / i_loop
        l_max_nh = l_max * 1e9
        bad_nh = l_max_nh * th.loop_inductance_bad_factor
        loop_margin = _ramp_low(l_loop_nh, l_max_nh, bad_nh)
        loop_satisfied = l_loop_nh <= bad_nh
        loop_detail_str = (
            f"ΣL={l_loop_nh:.2f}nH vs L_max={l_max_nh:.2f}nH "
            f"(VIN={elec.vin_v:g}V, t_edge={elec.switch_edge_ns:g}ns, "
            f"ring={elec.ring_fraction:g}, I={i_loop:g}A, w={loop_w_mm:.2f}mm, "
            f"h={plane_depth:.3f}mm [{ret_plane.provenance}]); "
            f"area Σ={loop_area_total:.1f}mm²; " + " ".join(loop_detail))
        score.checks.append(IntentCheck(
            archetype="loop", label="hot-loop mounting inductance",
            tier="placement", nets=sorted(set(loop_nets)), applicable=True,
            measured=round(l_loop_nh, 2), unit="nH",
            threshold=round(l_max_nh, 2), margin=loop_margin, weight=3.0,
            satisfied=loop_satisfied, quote=q.get("loop", ""),
            detail=loop_detail_str))
    else:
        score.checks.append(IntentCheck(
            archetype="loop", label="hot-loop commutation area",
            tier="placement", nets=sorted(set(loop_nets)),
            applicable=loop_applicable,
            measured=round(loop_area_total, 2) if loop_applicable else None,
            unit="mm²",
            threshold=th.loop_area_good_mm2 if loop_applicable else None,
            margin=(_ramp_low(loop_area_total, th.loop_area_good_mm2,
                              th.loop_area_bad_mm2) if loop_applicable else 0.0),
            weight=3.0,
            satisfied=loop_applicable and loop_area_total <= th.loop_area_bad_mm2,
            quote=q.get("loop", ""),
            detail=" ".join(loop_detail) if loop_applicable
            else "no hot-loop companions resolved"))



def _intent_load(
    *,
    thresholds,
    quotes,
    pcb_path,
    bound,
    part,
) -> tuple:
    """Load the board (pads, vias, zones, copper presence), open the score, and collect the
    recipe's hot-loop nets.

    Extracted verbatim from ``score_datasheet_intent`` (SR-1830).
    """
    th = thresholds or IntentThresholds()
    q = quotes or {}
    pcb_path = Path(pcb_path)
    text = pcb_path.read_text()
    pads = _parse_pads(sexpr.load(pcb_path))
    vias = _parse_vias_by_net(text)
    zones = _zones(text)
    has_copper = bool(vias) or bool(zones)

    score = DatasheetIntentScore(
        ic_ref=bound.ic_ref, ic_value=bound.ic_value,
        part=part or getattr(bound.recipe, "name", ""), has_copper=has_copper)
    hot = set(bound.hot_loop_nets)

    # ---- PLACEMENT TIER -----------------------------------------------------

    # 1. Hot loop. Σ over hot-loop companions of the enclosed quad [IC power pin →
    #    cap power pad → cap gnd pad → IC gnd pin]; the datasheet's headline intent
    #    ("minimise the HF current loop"). The IC gnd vertex is the IC ground pad
    #    nearest the power pin (package-fixed return), so the geometry measures how
    #    well the cap straddles power↔ground — pose-free.
    #
    #    The grade has two τ regimes:
    #
    #    * FIRST-PRINCIPLES INDUCTANCE (when the recipe carries switching
    #      ``electricals`` with a VIN, AND a hot-loop current is available). For
    #      each quad sum the closed-form mounting-loop inductance
    #      ``mounting_loop_inductance(pin→cap run, cap-gnd→ic-gnd run, w)`` where
    #      ``w = trace_min_width_mm(I_loop)`` (a high-current rail is wide copper,
    #      which lowers L). Grade ΣL against the physical overshoot budget
    #      ``L_max = ring_fraction·VIN·t_edge / I_loop`` — the FET commutates I in
    #      t_edge, so ``ΔV = L·di/dt = L·I/t_edge`` must stay ≤ ``ring_fraction·VIN``.
    #      Zero/gold-independent: the only inputs are physics + the datasheet's own
    #      VIN/current. Reported in nH; the area is kept in the detail for legibility.
    #    * AREA BAND FALLBACK (no electricals/current) — the original gold-floor
    #      area band ``[loop_area_good_mm2, loop_area_bad_mm2]``. Byte-unchanged for
    #      recipes that don't opt into electricals.
    return (
        th,
        q,
        pcb_path,
        text,
        pads,
        vias,
        zones,
        has_copper,
        score,
        hot,
    )


def _is_outer_layer(layer: str) -> bool:
    """An F.Cu/B.Cu segment is on an *external* (better-cooled) layer; In*.Cu is
    internal. Drives the ``external`` arg of the IPC-2221 width inverse (the inner
    curve needs a wider trace for the same current)."""
    return layer in ("F.Cu", "B.Cu") or not layer.startswith("In")


def _body_width(segs):
    """The width of the trace **body** — length-weighted, so a short fine-pitch
    pad-escape neck doesn't masquerade as the whole conductor. Returns
    ``(width, layer)`` for the widest ``w*`` such that segments at least ``w*``
    wide cover ≥ half the net's total track length (the length-weighted median).

    Why not ``min``: on a fine-pitch package (the bq25622 WQFN-HR) the segment
    touching the IC power pad is a ~1 mm stub capped at the *pad* width
    (~0.2 mm) — a package-imposed boundary the designer cannot widen. Grading the
    raw minimum would mark every such net undersized regardless of how wide the
    real (controllable) trace body is. The IR-drop/heating the datasheet cares
    about is dominated by the *length* the current travels, so length-weighting
    discounts the short neck while a genuinely thin long trace still fails."""
    segs = sorted(segs, key=lambda t: -t[0])          # widest first
    total = sum(s[2] for s in segs)
    if total <= 0:                                    # zero-length (stamped test) → widest
        return segs[0][0], segs[0][1]
    cum = 0.0
    for wseg, lyr, length in segs:
        cum += length
        if cum >= 0.5 * total:
            return wseg, lyr
    return segs[-1][0], segs[-1][1]


def _append_conductor_checks(score, bound, has_copper, q, seg_widths, zones):
    """Conductor-sizing intent (design table §3/§4): a high-current power net must
    carry its datasheet load current as **wide enough copper**. The τ is
    FIRST-PRINCIPLES — the IPC-2221 inverse ``trace_min_width_mm(I)`` (the minimum
    width to hold ΔT for ``I``), NOT calibrated from a gold board. The only
    per-net provenance burden is the current value, sourced from the datasheet
    electricals TEXT (``WideNet.current_a``).

    The datasheet realises high-current distribution as a **copper pour/island**,
    not a thin track — the bq25622 hand gold pours every power pin (VBUS / PMID /
    BAT / SW / SYS) as an F.Cu island, with **zero** routed power tracks. So the
    check is **pour-aware**:

    * **poured** (the net has a zone on a copper layer) → the intent is realised
      by the plane/island, which is far wider than any trace requirement → full
      credit (presence proxy, consistent with the layer-assignment check).
    * **tracked only** → grade the trace *body* width (:func:`_body_width`,
      length-weighted so the package-fixed fine-pitch pad-escape neck is not
      mistaken for the conductor) against the IPC width for the body's layer
      class (the inner curve demands more copper for the same current).
    * **neither** (no zone, no track) or **no copper at all** (``has_copper``
      False) → **N/A** — never fail a placement-only board for power copper it
      does not carry (mirrors the via-stitch N/A; a placement GOOD board may carry
      hand-drawn stubs without being a real power board)."""
    nets = [(w, net) for (w, net) in getattr(bound, "wide_nets", [])
            if getattr(w, "current_a", None) is not None]
    if not nets:
        return
    pour_layers: dict[str, list[str]] = {}
    for (znet, zlayer) in zones:
        pour_layers.setdefault(znet, []).append(zlayer)
    for w, net in nets:
        required_outer = trace_min_width_mm(w.current_a, external=True)
        poured = sorted(set(pour_layers.get(net, [])))
        segs = seg_widths.get(net, [])
        if has_copper and poured:
            # Realised by a copper pour/island — the datasheet's strategy for the
            # high-current pins (a plane ≫ any track width). Credit it.
            score.checks.append(IntentCheck(
                archetype="conductor", label=f"{net} conductor sizing",
                tier="copper", nets=[net], applicable=True,
                measured=None, unit="mm", threshold=round(required_outer, 3),
                margin=1.0, weight=2.0, satisfied=True, quote=w.text_source or "",
                detail=(f"{net}: realised by copper pour on {'/'.join(poured)} "
                        f"(≫ {required_outer:.2f} mm @{w.current_a:g}A)")))
            continue
        if not has_copper or not segs:
            score.checks.append(IntentCheck(
                archetype="conductor", label=f"{net} conductor sizing",
                tier="copper", nets=[net], applicable=False, measured=None,
                unit="mm", threshold=None, margin=0.0, weight=2.0,
                satisfied=False, quote=w.text_source or "",
                detail=("needs routed/poured board" if not has_copper
                        else "no routed trace or pour on net")))
            continue
        # tracked only: grade the trace BODY (length-weighted, neck-robust).
        wbody, wlayer = _body_width(segs)
        external = _is_outer_layer(wlayer)
        required = trace_min_width_mm(w.current_a, external=external)
        margin = _ramp_high(wbody, required, required * 0.5)
        satisfied = wbody >= required
        score.checks.append(IntentCheck(
            archetype="conductor", label=f"{net} conductor sizing",
            tier="copper", nets=[net], applicable=True,
            measured=round(wbody, 3), unit="mm", threshold=round(required, 3),
            margin=margin, weight=2.0, satisfied=satisfied,
            quote=w.text_source or "",
            detail=(f"{net}: body {wbody:.2f}≥{required:.2f} "
                    f"@{w.current_a:g}A {'outer' if external else 'inner'}"
                    f" ({wlayer or '?'}; not poured)")))


def _append_copper_checks(score, bound, circuit, pads, vias, zones,
                          has_copper, th, q, seg_widths=None):
    """The vias/zones-dependent guidelines: inner-layer assignment + via
    stitching. Marked ``applicable=has_copper`` so a placement-only GOOD board
    reports them N/A rather than failing for copper it never carried.

    PROVENANCE AUDIT (R3): an ``inner_layer`` wide net with no datasheet TEXT
    source (``WideNet.text_source``) is figure-generalised — the rubric surfaces
    it as an OVER-REACH and excludes it from the score (the tps61235 4-layer
    SW-inner case; layout_considerations_from_datasheet_text). Only text-backed
    inner-layer nets are graded against the board.

    Also emits the conductor-sizing checks (current-bearing wide nets graded
    against the IPC-2221 first-principles width τ) — independent of the
    inner-layer machinery below, so a recipe that sizes traces but drops no net
    to an inner layer still gets graded."""

    _append_conductor_checks(score, bound, has_copper, q, seg_widths or {}, zones)

    inner = [(w, net) for (w, net) in getattr(bound, "wide_nets", [])
             if getattr(w, "inner_layer", False)]
    if not inner:
        return

    # over-reach audit: figure-only inner-layer claims, reported + excluded.
    for w, net in inner:
        if not getattr(w, "text_source", None):
            score.checks.append(IntentCheck(
                archetype="layer", label=f"{net} inner-layer drop",
                tier="copper", nets=[net], applicable=False, measured=None,
                unit="", threshold=None, margin=0.0, weight=2.0,
                satisfied=False, over_reach=True, quote="",
                detail="OVER-REACH: inner-layer drop has no datasheet TEXT "
                       "source (figure-only) — excluded from the score"))

    text_backed = [net for (w, net) in inner if getattr(w, "text_source", None)]
    if not text_backed:
        return
    quote = next(w.text_source for (w, net) in inner if w.text_source)
    inner_pours = {znet for (znet, zlayer) in zones if zlayer.startswith("In")}

    # layer assignment — each text-backed inner_layer net poured on some In*.Cu.
    landed = sum(1 for n in text_backed if n in inner_pours)
    score.checks.append(IntentCheck(
        archetype="layer", label="SW inner-layer assignment", tier="copper",
        nets=text_backed, applicable=has_copper,
        measured=landed if has_copper else None, unit=f"/{len(text_backed)}",
        threshold=len(text_backed),
        margin=(landed / len(text_backed)) if has_copper else 0.0,
        weight=2.0, satisfied=has_copper and landed == len(text_backed),
        quote=quote,
        detail=("needs routed/poured board" if not has_copper
                else f"poured: {sorted(n for n in text_backed if n in inner_pours)}")))

    # via stitching — SW drop vias (>= floor) on the text-backed inner nets.
    sw_vias = sum(len(vias.get(n, [])) for n in text_backed)
    score.checks.append(IntentCheck(
        archetype="via_stitch", label="SW inner-drop vias", tier="copper",
        nets=text_backed, applicable=has_copper,
        measured=sw_vias if has_copper else None, unit=" vias",
        threshold=th.sw_drop_vias_floor,
        margin=(_ramp_high(sw_vias, th.sw_drop_vias_floor, 0)
                if has_copper else 0.0),
        weight=1.0,
        satisfied=has_copper and sw_vias >= th.sw_drop_vias_floor,
        quote=quote,
        detail=("needs routed/poured board" if not has_copper else "")))


__all__ = [
    "IntentThresholds", "IntentCheck", "DatasheetIntentScore",
    "score_datasheet_intent",
]

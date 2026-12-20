"""Phase 17 E3 — the *route-level* recipe grader (Freerouting-tier).

:mod:`.grader` (D6) grades the **placed** board — loop inductance, companion
proximity, pour presence — deterministically, in the inner loop. But two of the
datasheet's layout outcomes only exist once the board is **routed**, and the
placement grader is blind to them:

* **Reference-plane continuity** (Phase-16 C5) under the high-di/dt nets — does
  the high-frequency return current have a continuous ground plane on the
  physically adjacent layer, or does it detour across a gap (an impedance
  discontinuity + EMI antenna)? This is exactly why the recipe pours GND on the
  layer *adjacent* to the signal layer (``In1.Cu`` on a 4-layer board, not the
  6-layer datasheet's ``In2.Cu``); the grader proves the prescription pays off.
* **Aggressor→victim clearance** — the recipe's SW keep-out says "route the
  sensitive control nets away from the switch node". After a route, how far did
  the victim copper actually land from the SW copper?

:func:`grade_route_compliance` measures both on a routed ``.kicad_pcb``, reading
the resolved nets straight off a :class:`~.binder.BoundRecipe`. :func:`compare_route_grades`
is the anti-Goodhart gate: the recipe-routed board must **beat its own
unconstrained autoroute** — strictly better return continuity, and SW↔victim
clearance no worse (with the keep-out honoured, strictly better). Resemblance to
the datasheet figure is never the test (the sch_gd / RUDY lesson).

⚠ Freerouting honours the SW keep-out only if it's injected into the DSN it
consumes (the PR SR-31 path) — a ``.kicad_dru`` rule alone is post-route DRC, not
router steering. :func:`keepout_crosstalk_rules` turns the bound recipe's
keep-out into the :class:`~analysis.layout_rules.CrosstalkRule` list to hand to
``autoroute(si_crosstalk_rules=…)`` so the guide route actually separates them.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from itertools import pairwise
from pathlib import Path
from typing import Optional

from silkroute.analysis.analysis.layout_rules import CrosstalkRule
from silkroute.analysis.analysis.pdn import _parse_pcb, analyze_reference_plane_continuity

from .schema import GROUND_ROLE_ALIASES

# The SW→victim spacing the guide route injects so Freerouting separates the
# sensitive nets from the switch node. Comfortably above a typical 0.2 mm
# default clearance so the router is actually pushed apart, yet routable on a
# dense fine-pitch board (empirically clears the unconstrained route on the
# TPS61235 fixture).
_DEFAULT_KEEPOUT_SPACING_MM = 0.8


@dataclass
class NetContinuityGrade:
    net: str
    segments: int
    coverage: Optional[float]   # fraction of sampled points over an adjacent GND; None if unrouted
    continuous: bool


@dataclass
class ClearanceGrade:
    aggressor: str
    victim: str
    # min same-layer edge-to-edge clearance between aggressor and victim *tracks*
    # (the routing-controlled quantity the keep-out steers); None when the two
    # nets share no copper on any single layer. With ``both_routed`` true that
    # ``None`` means *fully layer-isolated* — the best possible outcome (the
    # router put the switch node entirely off the victim's layers); with
    # ``both_routed`` false it just means one net has no tracks (unmeasurable).
    min_clearance_mm: Optional[float]
    coplanar: bool          # the two nets share at least one routed layer
    both_routed: bool       # both nets have at least one track


@dataclass
class RouteGrade:
    """Route-level electrical grade of one recipe IC on a routed board."""
    ic_ref: str
    ic_value: str
    reference_nets: list[str]
    continuity: list[NetContinuityGrade] = field(default_factory=list)
    mean_continuity: Optional[float] = None     # mean coverage over routed signal nets
    worst_continuity: Optional[float] = None
    clearances: list[ClearanceGrade] = field(default_factory=list)
    min_keepout_clearance_mm: Optional[float] = None   # min over *coplanar* pairs; None if none coplanar
    switch_isolated: bool = False   # ≥1 routed aggressor↔victim pair, none coplanar (best case)
    # SR-3170: ``{spec net: board net}`` for the nets the board carries under KiCad's
    # name (SR-2943), and the graded nets the board has under neither name.
    board_names: dict[str, str] = field(default_factory=dict)
    absent_nets: list[str] = field(default_factory=list)

    def summary(self) -> dict:
        return {
            "ic": self.ic_ref, "ic_value": self.ic_value,
            "reference_nets": self.reference_nets,
            "mean_continuity": self.mean_continuity,
            "worst_continuity": self.worst_continuity,
            "min_keepout_clearance_mm": self.min_keepout_clearance_mm,
            "switch_isolated": self.switch_isolated,
        }

    def to_dict(self) -> dict:
        return {
            "ic_ref": self.ic_ref, "ic_value": self.ic_value,
            "summary": self.summary(),
            "continuity": [asdict(c) for c in self.continuity],
            "clearances": [asdict(c) for c in self.clearances],
            "board_names": dict(self.board_names),
            "absent_nets": list(self.absent_nets),
        }


# --- internals -------------------------------------------------------------


def _reference_nets(bound) -> list[str]:
    """The recipe's ground pours are the return plane; fall back to ``GND``."""
    refs: list[str] = []
    for pour, net in bound.pours:
        if pour.net_role.rsplit("/", 1)[-1].upper() in GROUND_ROLE_ALIASES:
            if net not in refs:
                refs.append(net)
    return refs or ["GND"]


def _signal_nets(bound, reference) -> list[str]:
    """High-di/dt nets whose return continuity matters: the hot loop + the wide
    (high-current) nets, minus the reference plane itself (PGND/GND)."""
    nets: list[str] = []
    for n in list(bound.hot_loop_nets) + [net for _w, net in bound.wide_nets]:
        if n not in reference and n not in nets:
            nets.append(n)
    return nets


def _sensitive_victims(bound) -> tuple[Optional[str], list[str]]:
    """The keep-out's aggressor + the *sensitive* victims to separate from it.

    A keep-out victim that resolved to a **power / hot-loop / wide net** is not a
    sensitive control net and must not be pushed away from the switch node — on a
    fixed-output part the FB victim is tied to VOUT (a hot-loop net the output
    caps must hug), so forcing SW↔VOUT separation strands the route (the
    Phase-15 over-constrain failure). Filtering those leaves the genuine
    low-power sense/control victims (e.g. the CC programming net). Returns
    ``(aggressor_net, [sensitive_victim_nets])`` — empty victim list when the
    recipe declares no keep-out or every victim is a power net."""
    if not bound.keepout_nets:
        return None, []
    agg, victims = bound.keepout_nets
    power = set(bound.hot_loop_nets) | {net for _w, net in bound.wide_nets}
    return agg, [v for v in victims if v not in power]


def _seg_seg_dist(a0, a1, b0, b1) -> float:
    """Minimum distance between 2-D segments a0–a1 and b0–b1 (centerlines)."""
    def sub(u, v): return (u[0] - v[0], u[1] - v[1])
    def dot(u, v): return u[0] * v[0] + u[1] * v[1]

    def pt_seg(p, s0, s1) -> float:
        d = sub(s1, s0)
        l2 = dot(d, d)
        if l2 == 0.0:
            return math.hypot(*sub(p, s0))
        t = max(0.0, min(1.0, dot(sub(p, s0), d) / l2))
        proj = (s0[0] + t * d[0], s0[1] + t * d[1])
        return math.hypot(*sub(p, proj))

    return min(pt_seg(a0, b0, b1), pt_seg(a1, b0, b1),
               pt_seg(b0, a0, a1), pt_seg(b1, a0, a1))


def _min_same_layer_clearance(tracks_a, tracks_b) -> tuple[Optional[float], bool]:
    """Min edge-to-edge clearance between two track lists, *same layer only*
    (DRC clearance is per-layer; a crossing on different layers is not a
    clearance violation). Returns ``(min_clearance_mm, coplanar)``; ``coplanar``
    is False (and clearance None) when the two nets share no routed layer."""
    best: Optional[float] = None
    for a in tracks_a:
        for b in tracks_b:
            if a.layer != b.layer:
                continue
            # an arc is its polyline, not its chord (#265)
            edge = (min(_seg_seg_dist(*p, *q) for p in pairwise(a.path())
                        for q in pairwise(b.path()))
                    - a.width_mm / 2.0 - b.width_mm / 2.0)
            if best is None or edge < best:
                best = edge
    return best, best is not None


# --- public API ------------------------------------------------------------


def keepout_crosstalk_rules(
    bound, *, min_spacing_mm: float = _DEFAULT_KEEPOUT_SPACING_MM,
) -> list[CrosstalkRule]:
    """Recipe keep-out → :class:`CrosstalkRule` list for the *guide route*.

    The bound recipe's ``keepout_nets`` is ``(aggressor_net, [victim_nets])``;
    each *sensitive* victim (see :func:`_sensitive_victims` — power/hot-loop
    victims like the fixed-variant FB→VOUT are filtered, they'd strand the route)
    becomes a SW→victim spacing rule. Hand the list to
    ``autoroute(si_crosstalk_rules=…)`` so Freerouting separates them while it
    routes (the PR SR-31 DSN ``class_class`` path) — without it the keep-out is
    only a post-route ``.kicad_dru`` check the router never saw. Empty when the
    recipe declares no keep-out or every victim is a power net."""
    agg, victims = _sensitive_victims(bound)
    if not agg:
        return []
    return [
        CrosstalkRule(aggressor=agg, victim=v, min_spacing_mm=min_spacing_mm,
                      rationale=f"recipe keep-out: route {v} away from switch node {agg}")
        for v in victims
    ]


def _board_names(pcb_path, bound, reference, signal, circuit, followed):
    """``({spec net: board net}, [graded spec nets the board lacks])`` (SR-3170)."""
    from ..pcb.board_net_names import board_net_set, followed_names
    names = (followed_names(circuit, pcb_path, followed)
             if circuit is not None or followed is not None else {})
    agg, victims = _sensitive_victims(bound)
    graded = dict.fromkeys([*reference, *signal, *([agg, *victims] if agg else [])])
    on_board = board_net_set(pcb_path)
    return names, [n for n in graded if names.get(n, n) not in on_board]


def grade_route_compliance(
    pcb_path: "str | Path",
    bound,
    *,
    reference_nets=None,
    sample_step_mm: float = 0.5,
    circuit=None,
    followed: list[dict] | None = None,
) -> RouteGrade:
    """Grade a *routed* board against one :class:`~.binder.BoundRecipe`.

    Measures, on the routed copper: reference-plane continuity (C5) under the
    hot-loop + wide nets, and the achieved aggressor→victim track clearance the
    SW keep-out prescribes. ``reference_nets`` defaults to the recipe's ground
    pours (the return plane). Deterministic given a routed board — but the board
    must be routed first (Freerouting-tier), so this is *not* an inner-loop gate
    like :func:`grade_recipe_compliance`.

    SR-3170: the bound recipe names nets as the spec does. With ``circuit`` (the spec
    the recipe was bound to) or ``followed`` (``netlist_partition.auto_names_followed``)
    a net the board carries under KiCad's auto-name is graded under that name and
    reported under the spec's (``board_names``); a graded net the board lacks is
    named in ``absent_nets`` instead of passing for unrouted copper."""
    reference = list(reference_nets) if reference_nets else _reference_nets(bound)
    signal = _signal_nets(bound, reference)

    grade = RouteGrade(ic_ref=bound.ic_ref, ic_value=bound.ic_value,
                       reference_nets=reference)
    grade.board_names, grade.absent_nets = _board_names(pcb_path, bound, reference,
                                                        signal, circuit, followed)
    names = grade.board_names
    spec_of = {b: s for s, b in names.items()}

    if signal:
        cont = analyze_reference_plane_continuity(
            pcb_path, [names.get(n, n) for n in signal],
            reference_nets=tuple(names.get(n, n) for n in reference),
            sample_step_mm=sample_step_mm)
        covs: list[float] = []
        for n in cont["nets"]:
            grade.continuity.append(NetContinuityGrade(
                net=spec_of.get(n["net"], n["net"]), segments=n["segments"], coverage=n["coverage"],
                continuous=bool(n["continuous"])))
            if n["coverage"] is not None:
                covs.append(n["coverage"])
        if covs:
            grade.mean_continuity = round(sum(covs) / len(covs), 4)
            grade.worst_continuity = round(min(covs), 4)

    agg, victims = _sensitive_victims(bound)
    if agg and victims:
        pcb = _parse_pcb(pcb_path)
        name_to_id = {name: nid for nid, name in pcb["net_names"].items()}
        agg_tracks = [t for t in pcb["tracks"]
                      if t.net_id == name_to_id.get(names.get(agg, agg))]
        coplanar_mins: list[float] = []
        routed_pairs = 0
        for v in victims:
            vt = [t for t in pcb["tracks"] if t.net_id == name_to_id.get(names.get(v, v))]
            both_routed = bool(agg_tracks) and bool(vt)
            c, coplanar = _min_same_layer_clearance(agg_tracks, vt)
            grade.clearances.append(ClearanceGrade(
                aggressor=agg, victim=v,
                min_clearance_mm=round(c, 4) if c is not None else None,
                coplanar=coplanar, both_routed=both_routed))
            if both_routed:
                routed_pairs += 1
            if c is not None:
                coplanar_mins.append(c)
        if coplanar_mins:
            grade.min_keepout_clearance_mm = round(min(coplanar_mins), 4)
        # Best case: the switch node was routed alongside its victims yet never
        # shares a layer with any of them — full layer isolation.
        grade.switch_isolated = routed_pairs > 0 and not coplanar_mins

    return grade


def _clearance_rank(grade: RouteGrade) -> Optional[float]:
    """A single comparable SW→victim clearance figure: the min coplanar
    clearance, or ``+inf`` when the switch node is fully layer-isolated from its
    victims (the best outcome), or ``None`` when no aggressor/victim pair was
    routed (no information to compare)."""
    if grade.switch_isolated:
        return math.inf
    return grade.min_keepout_clearance_mm


@dataclass
class RouteGradeComparison:
    """Recipe-routed vs free-routed — the route-level anti-Goodhart verdict."""
    mean_continuity: tuple[Optional[float], Optional[float]]      # (recipe, baseline)
    continuity_improved: bool
    worst_continuity: tuple[Optional[float], Optional[float]]
    # (recipe, baseline) min coplanar SW→victim clearance; see ``switch_isolated``
    min_keepout_clearance_mm: tuple[Optional[float], Optional[float]]
    switch_isolated: tuple[bool, bool]      # (recipe, baseline) full layer isolation
    clearance_improved: bool
    clearance_regressed: bool
    beats_baseline: bool                                          # the gate

    def to_dict(self) -> dict:
        return asdict(self)


def compare_route_grades(recipe: RouteGrade, baseline: RouteGrade) -> RouteGradeComparison:
    """The route-level gate: does the recipe route beat its free-route baseline?

    ``beats_baseline`` requires **strictly better reference-plane continuity**
    (the headline — the recipe's adjacent-layer GND plane gives the high-di/dt
    nets a continuous return the unconstrained build lacks) **and** SW→victim
    clearance **not regressed** (the keep-out, honoured via DSN injection,
    restores+exceeds the clearance the GND-plane crowding would otherwise cost —
    on the TPS61235 fixture it fully layer-isolates the switch node). A
    regression on clearance fails the gate even if continuity improved — the
    recipe must not trade one SI property for another. Full layer isolation
    ranks above any finite same-layer clearance."""
    rC = recipe.mean_continuity if recipe.mean_continuity is not None else 0.0
    bC = baseline.mean_continuity if baseline.mean_continuity is not None else 0.0
    continuity_improved = rC > bC

    rK, bK = _clearance_rank(recipe), _clearance_rank(baseline)
    # Only judge clearance when both boards expose a routed aggressor/victim pair.
    if rK is None or bK is None:
        clearance_improved = False
        clearance_regressed = False
    else:
        clearance_improved = rK > bK + 1e-6
        clearance_regressed = rK < bK - 1e-6

    return RouteGradeComparison(
        mean_continuity=(recipe.mean_continuity, baseline.mean_continuity),
        continuity_improved=continuity_improved,
        worst_continuity=(recipe.worst_continuity, baseline.worst_continuity),
        min_keepout_clearance_mm=(recipe.min_keepout_clearance_mm,
                                  baseline.min_keepout_clearance_mm),
        switch_isolated=(recipe.switch_isolated, baseline.switch_isolated),
        clearance_improved=clearance_improved,
        clearance_regressed=clearance_regressed,
        beats_baseline=continuity_improved and not clearance_regressed,
    )

"""The **layout-considerations** placement objective (in-memory).

``recipes.considerations_grader.score_layout_considerations`` is the gate's
placement scorer — it grades an *emitted* ``.kicad_pcb`` against the datasheet's
written ``layout_considerations`` (one first-principles metric per type). The
refine hill-climb has no emitted board (it holds candidate ``positions`` /
``rotations``) and re-emitting+parsing per move would be far too slow.

This module mirrors the grader's **placement-tier** metrics (``loop_min``,
``decouple``, ``isolation``, ``path_short``, ``node_min``) over candidate world
pad coordinates, so the hill-climb can optimise *the same quantity it is graded
on* — closing the kickoff gap where the intent rubric (loop AREA, proximity,
side) is anti-correlated with the considerations the gate actually scores
(decouple GND-leg, node span). The objective is a **cost** (lower = better):
``considerations_cost = 1 − placement_mean``.

It is a faithful but not byte-identical mirror of the grader: per-eval floors are
computed from courtyard reach rather than the grader's ``_escape_floor_mm``, and
the copper tier (``plane`` / ``thermal`` — vias/zones) is skipped (placement-only
refine). FINAL selection always runs through the real file scorer
(``recipes.place_best``), so the surrogate steers the search while the gate's own
scorer is the judge — a small divergence costs search efficiency, never
correctness. Mirrors :mod:`intent_objective`'s design.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Optional

from silkroute.analysis.analysis.ac_pdn import mounting_loop_inductance, resolve_return_plane
from silkroute.analysis.analysis.pdn import trace_min_width_mm
from silkroute.core.authoring.board_spec import resolve_stackup

from ..recipes.considerations_grader import _DEFAULT_WEIGHTS, ConsiderationThresholds
from ..recipes.datasheet_intent import _ramp_high, _ramp_low
from ..recipes.grader import _ref_ground_net, _ref_pad_on_net
from ..recipes.schema import GROUND_ROLE_ALIASES
from . import footprint_geom as geom
from .intent_objective import _world_pads

PadKey = "tuple[str, str]"


# --- resolution helpers (run once, in build_considerations_plan) -------------

def _net_pad_keys_by_ref(circuit, net_name: str) -> dict:
    """ref → list of its pad keys ``(ref, pad)`` on ``net_name``."""
    out: dict = {}
    for n in circuit.nets:
        if n.name == net_name:
            for (r, pad) in n.nodes:
                out.setdefault(str(r), []).append((str(r), str(pad)))
    return out


def _all_pad_keys(circuit, net_name: str) -> tuple:
    out = []
    for n in circuit.nets:
        if n.name == net_name:
            for (r, pad) in n.nodes:
                out.append((str(r), str(pad)))
    return tuple(out)


def _device_gnd_pad_keys(circuit, ic_ref: str) -> tuple:
    """The IC's own GROUND pad keys (the decoupling-loop return)."""
    out = []
    for n in circuit.nets:
        if n.name.rsplit("/", 1)[-1].upper() in GROUND_ROLE_ALIASES:
            for (r, pad) in n.nodes:
                if str(r) == ic_ref:
                    out.append((ic_ref, str(pad)))
    return tuple(out)


def _has_inner_gnd_plane(bound) -> bool:
    for pour, net in getattr(bound, "pours", []) or []:
        if net.rsplit("/", 1)[-1].upper() in GROUND_ROLE_ALIASES:
            if any(str(ly).startswith("In") for ly in getattr(pour, "layers", [])):
                return True
    return False


# --- the loop band and the height it is calibrated at (SR-1184) ----------------
#
# SR-1144 derived the commutation loop's height from the board in the GRADERS but
# left this SURROGATE on a hard-coded 0.2 mm, because threading the derived
# height in on its own SATURATES the credit ramp and the loop term stops ranking
# (see ``_loop_band_nh`` for the measurement). The height and the band have to
# move together, and this is why:
#
#   L_total(h) = A(h)·Σℓ + Q·B(h),  A(h) = μ₀h/w,  B(h) = (μ₀h/2π)·ln(2h/r)
#
# over a rule's Q quads, where Σℓ is the summed pin→cap + cap→return run. Σℓ is
# the ONLY candidate-dependent quantity: the via term B is pure stackup, and A
# is a per-board constant. So the height is a common increasing affine map
# applied to every candidate alike — it cannot change their ORDER, only where a
# FIXED nH band cuts the population. Drop h from 0.2 to bq25622's derived
# 0.100 mm against the fixed band and 89.2% of the 7057 candidates the refine
# actually scores collapse onto m ∈ {0, 1} (measured, SR-1184).
#
# The band therefore has to be transported by the same map. Its content is a
# loop-run-length budget — the geometry the SR-1076 anchor sweep validated — so we
# invert it to Σℓ at the height it was calibrated at, then re-evaluate it at the
# board's honest height. ``_ramp_low`` is invariant under a common increasing
# affine map of (value, good, bad), so the credit is preserved EXACTLY while the
# inductance it is compared against becomes the real one.
_BAND_CALIBRATION_HEIGHT_MM = 0.2
"""Height (mm) the surrogate's loop band was calibrated at, NOT a claim about
any board's stackup.

The band is ``l_max_nh`` (from the recipe's generic ``ring_fraction``) ramping to
``bad_factor * l_max_nh``, and the SR-1076 anchor sweep validated that band against
bq25622's candidate population with the loop evaluated at 0.2 mm. What that sweep
actually pinned down is a *geometry* — the Σℓ the band cuts at — so 0.2 mm is the
reference frame the geometry is read out of, and it cancels the moment the band is
transported to the board's real height. It is deliberately NOT the fallback height
for a board whose stackup is unknown; see :data:`_UNKNOWN_STACKUP_HEIGHT_MM`."""

_UNKNOWN_STACKUP_HEIGHT_MM = 0.2
"""Loop height (mm) when the spec carries no board stackup to derive one from.

Same number as the calibration height, and deliberately a SEPARATE constant: when
the two coincide the band transport is the identity, so an underived board scores
exactly as it did before SR-1184 rather than being silently re-banded against a
guess. Splitting them keeps "we could not derive this" from reading as "we
measured 0.2 mm"."""


def _loop_return_depth_mm(bound, circuit) -> tuple[float, str]:
    """(height, provenance) of the commutation loop above its return plane.

    The surrogate runs during PLACEMENT, before any ``.kicad_pcb`` exists, so it
    cannot read an emitted stackup the way the graders' ``board_return_plane``
    does. Both inputs are available anyway and both are what the emitter will
    write: ``resolve_stackup`` is *by definition* the stackup this spec emits,
    and the recipe's own resolved pours say which layers carry ground. That
    reproduces the graders' derived height on the product path exactly —
    bq25622 → 0.100 mm on In1.Cu, the figure SR-1144 measured.
    """
    board = getattr(circuit, "board", None)
    if board is None:
        return _UNKNOWN_STACKUP_HEIGHT_MM, "no board stackup in the spec — assumed"
    pours: set[str] = set()
    for pour, net in getattr(bound, "pours", []) or []:
        if net.rsplit("/", 1)[-1].upper() in GROUND_ROLE_ALIASES:
            pours |= {str(ly) for ly in getattr(pour, "layers", [])}
    try:
        rp = resolve_return_plane(resolve_stackup(board), pours)
    except Exception:                                    # pragma: no cover
        return _UNKNOWN_STACKUP_HEIGHT_MM, "stackup resolve failed — assumed"
    if not rp.derived:
        return _UNKNOWN_STACKUP_HEIGHT_MM, rp.provenance
    return rp.depth_mm, rp.provenance


def _loop_affine(height_mm: float, width_mm: float, n_quads: int
                 ) -> tuple[float, float]:
    """``(slope nH per mm of run, offset nH)`` of a rule's total loop inductance.

    Read straight off :func:`mounting_loop_inductance` rather than re-deriving
    its algebra — a zero-length loop is the pure via term, and a 1 mm run adds
    exactly one slope — so the transport below stays correct if the loop model
    is ever refined."""
    l0 = mounting_loop_inductance(0.0, 0.0, plane_depth_mm=height_mm,
                                  trace_width_mm=width_mm) * 1e9
    l1 = mounting_loop_inductance(1.0, 0.0, plane_depth_mm=height_mm,
                                  trace_width_mm=width_mm) * 1e9
    return (l1 - l0), n_quads * l0


def _loop_band_nh(l_max_nh: float, bad_factor: float, height_mm: float,
                  width_mm: float, n_quads: int) -> tuple[float, float]:
    """The ``(good, bad)`` inductance band transported to ``height_mm`` (SR-1184).

    ``(l_max_nh, bad_factor × l_max_nh)`` is the band as calibrated at
    :data:`_BAND_CALIBRATION_HEIGHT_MM`. Invert it to the loop-run length Σℓ it
    cuts at there, then read that same geometry back out as an inductance at the
    board's real height. Identity when the two heights agree.

    MEASURED on bq25622's real candidate population (7057 evaluations recorded
    from ``place_best_by_rules`` n_seeds=4), band Σℓ ∈ [10.91, 34.14] mm against
    candidates spanning Σℓ 15.5–53.2 mm:

        scheme                             distinct m   spread   saturated
        h=0.2, fixed band  (pre-SR-1184)          508     0.8009        0.8%
        h=0.100 derived, fixed band (naive)     142     0.6502       89.2%
        h=0.100 derived, band transported       508     0.8009        0.8%

    The naive row is the change SR-1144 measured and backed out: the term stops
    ranking and the refine flips basin (m3_orient 1.0 → 0.818). The transported
    row reproduces the pre-SR-1184 credit to 2.8e-16 over all 7057, so no candidate
    order can move — while the inductance being graded is now the honest one.
    """
    a_ref, b_ref = _loop_affine(_BAND_CALIBRATION_HEIGHT_MM, width_mm, n_quads)
    if a_ref <= 0.0:                                     # pragma: no cover
        return l_max_nh, l_max_nh * bad_factor
    # the geometry the calibrated band encodes …
    run_good = (l_max_nh - b_ref) / a_ref
    run_bad = (l_max_nh * bad_factor - b_ref) / a_ref
    # … read back out at the height the candidates are actually evaluated at.
    a_h, b_h = _loop_affine(height_mm, width_mm, n_quads)
    return a_h * run_good + b_h, a_h * run_bad + b_h


# --- the plan ----------------------------------------------------------------

@dataclass(frozen=True)
class _LoopRule:
    weight: float
    # each: (ic_power_pin, comp_power_pad, comp_gnd_pad, ic_gnd_pad_keys)
    quads: tuple = ()
    l_max_nh: Optional[float] = None     # inductance budget (None ⇒ area band)
    bad_factor: float = 3.0
    loop_w_mm: float = 0.3
    area_good: float = 15.0
    area_bad: float = 60.0
    # SR-1184 — the loop height derived from the spec's stackup + the recipe's
    # ground pours, and the credit band transported to it (see ``_loop_band_nh``).
    # Both are per-board constants, so they are resolved ONCE here and not in the
    # refine's inner loop.
    plane_depth_mm: float = _BAND_CALIBRATION_HEIGHT_MM
    plane_provenance: str = ""
    l_good_nh: float | None = None
    l_bad_nh: float | None = None


@dataclass(frozen=True)
class _DecoupleRule:
    weight: float
    # each candidate cap: (ic_power_pin, comp_power_pad, comp_gnd_pad)
    caps: tuple = ()
    ic_gnd_keys: tuple = ()
    inner_plane: bool = True
    floors: dict = field(default_factory=dict)   # comp_ref → courtyard reach floor
    slack_good: float = 0.75
    slack_bad: float = 3.0
    gnd_allow: float = 1.0
    gnd_loose: float = 2.5


@dataclass(frozen=True)
class _IsolationRule:
    weight: float
    sensitive: tuple = ()
    noisy: tuple = ()
    good_mm: float = 2.0
    bad_factor: float = 0.4


@dataclass(frozen=True)
class _PathRule:
    weight: float
    # per net: dict ref → list of pad keys (the part's pads on the net)
    nets: tuple = ()
    pair_clearance: float = 0.2
    loose_factor: float = 2.5


@dataclass(frozen=True)
class _NodeRule:
    weight: float
    ic_anchor: Optional[PadKey] = None
    others: tuple = ()        # (ref, pad_key) for non-IC pads on the node
    pair_clearance: float = 0.2
    loose_factor: float = 2.5


@dataclass(frozen=True)
class ConsiderationsPlan:
    """Binding-derived placement-tier metric targets, resolved to pad keys once."""
    ic_ref: str
    loops: tuple = ()
    decouples: tuple = ()
    isolations: tuple = ()
    paths: tuple = ()
    nodes: tuple = ()
    # (ic_pin, active_pad, other_pad) per decouple/loop cap — a small orientation
    # regularizer so the refine keeps each cap's active pad facing its IC pin
    # (mirrors placement_suite.m3_orient) instead of gratuitously flipping it
    # broadside (which the loop/decouple terms barely feel). Low weight: it breaks
    # ties toward pad-facing, never overriding the scored considerations.
    orient: tuple = ()
    w_orient: float = 0.5

    def is_empty(self) -> bool:
        return not (self.loops or self.decouples or self.isolations
                    or self.paths or self.nodes)


def build_considerations_plan(bound, circuit, *, thresholds=None) -> ConsiderationsPlan:
    """Resolve ``bound.recipe.layout_considerations`` on ``circuit`` into a
    :class:`ConsiderationsPlan` of pad keys + thresholds — the static part of the
    grader, done once. Copper-tier rules (``plane`` / ``thermal``) are skipped."""
    th = thresholds or ConsiderationThresholds()
    recipe = getattr(bound, "recipe", None)
    considerations = list(getattr(recipe, "layout_considerations", []) or [])
    ic = bound.ic_ref
    n4r = getattr(bound, "net_for_role", {})
    hot = set(getattr(bound, "hot_loop_nets", ()) or ())
    inner_plane = _has_inner_gnd_plane(bound)
    ic_gnd_keys = _device_gnd_pad_keys(circuit, ic)

    # I_loop + loop width (mirrors datasheet_intent): max current among hot wide nets.
    i_loop = None
    for w, wnet in getattr(bound, "wide_nets", []) or []:
        if wnet in hot and getattr(w, "current_a", None) is not None:
            i_loop = w.current_a if i_loop is None else max(i_loop, w.current_a)
    loop_w_mm = (trace_min_width_mm(i_loop, external=True)
                 if i_loop is not None else 0.3)
    elec = getattr(bound, "electricals", None)

    fp_rot = {p.ref: (p.footprint, p.rotation_deg)
              for p in getattr(circuit, "parts", [])}

    def _reach_floor(ref):
        """clearance + the part's max courtyard half-extent (rotation-agnostic
        upper bound; the per-eval cost refines direction)."""
        try:
            fp, rot = fp_rot[ref]
            hw, hh = geom.courtyard_size_half_extents(       # SR-1901: true size
                SimpleNamespace(footprint=fp, rotation_deg=rot))
            return th.pair_clearance_mm + max(hw, hh)
        except Exception:
            return None

    def _w(lc):
        return lc.weight if lc.weight is not None else _DEFAULT_WEIGHTS.get(lc.type, 1.0)

    loops, decouples, isolations, paths, nodes = [], [], [], [], []
    orient: list = []

    for lc in considerations:
        if lc.type == "loop_min":
            quads = []
            seen = set()
            for bc in bound.companions:
                if bc.net not in hot or not bc.ic_pin:
                    continue
                if (bc.ref, bc.net) in seen:
                    continue
                seen.add((bc.ref, bc.net))
                cnum = _ref_pad_on_net(circuit, bc.net, bc.ref)
                g = _ref_ground_net(circuit, bc.ref, bc.net)
                if cnum is None or g is None or not ic_gnd_keys:
                    continue
                quads.append(((ic, str(bc.ic_pin)), (bc.ref, str(cnum)),
                              (bc.ref, str(g[0])), ic_gnd_keys))
                orient.append(((ic, str(bc.ic_pin)), (bc.ref, str(cnum)),
                               (bc.ref, str(g[0]))))
            if not quads:
                continue
            l_max_nh = None
            if elec is not None and getattr(elec, "vin_v", None) is not None and i_loop:
                # SR-1076 — the OBJECTIVE anchors on the recipe's GENERIC
                # ``electricals.ring_fraction``, NOT the consideration's per-part
                # ``loop_ring_fraction``. The two constants have different jobs and
                # the schema already says so ("Local to score_layout_considerations:
                # the recipe electricals.ring_fraction — hence score_datasheet_intent
                # + the placer — is left untouched"); this line used to override it,
                # contradicting that contract.
                #
                # An objective anchor wants to stay UNSATURATED so the loop term keeps
                # discriminating candidates; a VERDICT boundary must admit the
                # datasheet-faithful reference. bq25622 measured over the anchor sweep
                # (place_best_by_rules n_seeds=4, everything else fixed):
                #
                #   anchor 0.25 / 0.30 / 0.36 / 0.40 / 0.44 / 0.46 -> loop 3.65 nH, orient 1.000
                #   anchor 0.48 / 0.52 / 0.56                      -> loop 3.76 nH, orient 0.818
                #
                # Identical placement for every anchor that leaves the ramp
                # unsaturated; once the per-part budget saturates it (>= 0.48) the
                # term stops ranking and the winner flips to a worse board — a bigger
                # loop AND two broadside caps. bq25622's verdict budget went to 0.52
                # in SR-1076, so honouring it here would have shipped that worse board.
                ring = (elec.ring_fraction if getattr(elec, "ring_fraction", None)
                        else 0.25)
                l_max_nh = (ring * elec.vin_v * (elec.switch_edge_ns * 1e-9)
                            / i_loop) * 1e9
            # SR-1184 — honest loop height, and the band moved with it so the term
            # keeps ranking (a fixed nH band at a derived height saturates).
            depth_mm, prov = _loop_return_depth_mm(bound, circuit)
            l_good = l_bad = None
            if l_max_nh:
                l_good, l_bad = _loop_band_nh(
                    l_max_nh, th.loop_inductance_bad_factor, depth_mm,
                    loop_w_mm, len(quads))
            loops.append(_LoopRule(
                weight=_w(lc), quads=tuple(quads), l_max_nh=l_max_nh,
                bad_factor=th.loop_inductance_bad_factor, loop_w_mm=loop_w_mm,
                plane_depth_mm=depth_mm, plane_provenance=prov,
                l_good_nh=l_good, l_bad_nh=l_bad))

        elif lc.type == "decouple":
            net = n4r.get(lc.net_role) if lc.net_role else None
            if not net:
                continue
            caps = []
            floors = {}
            for bc in bound.companions:
                if bc.net != net or not bc.ic_pin:
                    continue
                if lc.role is not None and bc.role != lc.role:
                    continue
                cnum = _ref_pad_on_net(circuit, bc.net, bc.ref)
                g = _ref_ground_net(circuit, bc.ref, bc.net)
                if cnum is None:
                    continue
                gkey = (bc.ref, str(g[0])) if g else None
                caps.append(((ic, str(bc.ic_pin)), (bc.ref, str(cnum)), gkey))
                if gkey is not None:
                    orient.append(((ic, str(bc.ic_pin)), (bc.ref, str(cnum)), gkey))
                fl = _reach_floor(bc.ref)
                if fl is not None:
                    floors[bc.ref] = fl
            if not caps:
                continue
            decouples.append(_DecoupleRule(
                weight=_w(lc), caps=tuple(caps), ic_gnd_keys=ic_gnd_keys,
                inner_plane=inner_plane, floors=floors,
                slack_good=th.decouple_slack_good_mm,
                slack_bad=th.decouple_slack_bad_mm,
                gnd_allow=th.decouple_gnd_allow_mm,
                gnd_loose=th.decouple_gnd_loose_factor))

        elif lc.type == "isolation":
            s_net, n_net = n4r.get(lc.sensitive), n4r.get(lc.noisy)
            if not s_net or not n_net:
                continue
            s_keys = _all_pad_keys(circuit, s_net)
            n_keys = _all_pad_keys(circuit, n_net)
            if not s_keys or not n_keys:
                continue
            good = lc.min_clearance_mm if lc.min_clearance_mm is not None else 2.0
            isolations.append(_IsolationRule(
                weight=_w(lc), sensitive=s_keys, noisy=n_keys, good_mm=good,
                bad_factor=th.isolation_bad_factor))

        elif lc.type == "path_short":
            roles = lc.nets or ([lc.net] if lc.net else [])
            net_groups = []
            for role in roles:
                net = n4r.get(role)
                if not net:
                    continue
                by_ref = _net_pad_keys_by_ref(circuit, net)
                if len(by_ref) >= 2:
                    net_groups.append(tuple(by_ref.items()))
            if not net_groups:
                continue
            paths.append(_PathRule(
                weight=_w(lc), nets=tuple(net_groups),
                pair_clearance=th.pair_clearance_mm,
                loose_factor=th.path_loose_factor))

        elif lc.type == "node_min":
            role = lc.net or (lc.nets[0] if lc.nets else None)
            net = n4r.get(role) if role else None
            if not net:
                continue
            by_ref = _net_pad_keys_by_ref(circuit, net)
            ic_keys = by_ref.get(ic, [])
            others = [(r, k) for r, ks in by_ref.items() if r != ic for k in ks]
            if not ic_keys or not others:
                continue
            nodes.append(_NodeRule(
                weight=_w(lc), ic_anchor=ic_keys[0], others=tuple(others),
                pair_clearance=th.pair_clearance_mm,
                loose_factor=th.node_loose_factor))

    # de-dup orient pairs (a cap can appear in both a loop and a decouple rule).
    orient = list(dict.fromkeys(orient))
    return ConsiderationsPlan(
        ic_ref=ic, loops=tuple(loops), decouples=tuple(decouples),
        isolations=tuple(isolations), paths=tuple(paths), nodes=tuple(nodes),
        orient=tuple(orient))


# --- the scorer (per move) ---------------------------------------------------

def _reach_toward(part, rot, ux, uy):
    """Part courtyard half-extent projected on unit dir (ux, uy)."""
    try:
        hw, hh = geom.courtyard_size_half_extents(           # SR-1901: true size
            SimpleNamespace(footprint=part.footprint, rotation_deg=rot))
        return abs(ux) * hw + abs(uy) * hh
    except Exception:
        return None


def considerations_placement_score(world, parts, positions, rotations,
                                   plan: ConsiderationsPlan) -> float:
    """The placement-tier weighted aggregate ∈ [0,1] for candidate geometry —
    mirrors :func:`score_layout_considerations.placement_mean`."""
    by_ref = {p.ref: p for p in parts}
    num = den = 0.0

    # loop_min — ΣL (or area) over the hot-loop quads.
    for lr in plan.loops:
        total_l = 0.0
        total_a = 0.0
        ok = False
        for ic_pin, comp_pad, comp_gnd, ic_gnds in lr.quads:
            ip = world.get(ic_pin)
            cp = world.get(comp_pad)
            cg = world.get(comp_gnd)
            ig_pts = [world[k] for k in ic_gnds if k in world]
            if not (ip and cp and cg and ig_pts):
                continue
            ok = True
            ic_gnd = min(ig_pts, key=lambda p: math.hypot(p[0] - ip[0], p[1] - ip[1]))
            pin_to_cap = math.hypot(cp[0] - ip[0], cp[1] - ip[1])
            cap_to_ret = math.hypot(ic_gnd[0] - cg[0], ic_gnd[1] - cg[1])
            # SR-1184 — the board's own loop height (SR-1144's derivation, resolved
            # once at plan build), NOT the historical hard-coded 0.2 mm. Honest
            # only because ``lr.l_good_nh``/``l_bad_nh`` were transported to the
            # same height: a derived height against the old fixed nH band
            # saturates the ramp and the term stops ranking. See ``_loop_band_nh``.
            total_l += mounting_loop_inductance(
                pin_to_cap, cap_to_ret, plane_depth_mm=lr.plane_depth_mm,
                trace_width_mm=lr.loop_w_mm) * 1e9
            total_a += _quad_area([ip, cp, cg, ic_gnd])
        if not ok:
            continue
        if lr.l_max_nh:
            # A rule built without the SR-1184 transport keeps the default
            # ``plane_depth_mm`` = the calibration height, where the transport is
            # the identity — so the raw band is the right fallback, not a guess.
            good = lr.l_good_nh if lr.l_good_nh is not None else lr.l_max_nh
            bad = (lr.l_bad_nh if lr.l_bad_nh is not None
                   else lr.l_max_nh * lr.bad_factor)
            m = _ramp_low(total_l, good, bad)
        else:
            m = _ramp_low(total_a, lr.area_good, lr.area_bad)
        num += lr.weight * m
        den += lr.weight

    # decouple — nearest cap, power-leg slack + (no inner plane) GND leg.
    for dr in plan.decouples:
        best = None
        for ic_pin, comp_pad, comp_gnd in dr.caps:
            ip = world.get(ic_pin)
            cp = world.get(comp_pad)
            if not (ip and cp):
                continue
            d = math.hypot(cp[0] - ip[0], cp[1] - ip[1])
            if best is None or d < best[0]:
                best = (d, ic_pin, comp_pad, comp_gnd)
        if best is None:
            continue
        d, ic_pin, comp_pad, comp_gnd = best
        ref = comp_pad[0]
        floor = dr.floors.get(ref, 0.0)
        slack = max(0.0, d - floor)
        power_margin = _ramp_low(slack, dr.slack_good, dr.slack_bad)
        gnd_margin = None
        if not dr.inner_plane and comp_gnd is not None:
            cg = world.get(comp_gnd)
            ip = world.get(ic_pin)
            dev_gnd = [world[k] for k in dr.ic_gnd_keys if k in world]
            if cg is not None and ip is not None and dev_gnd:
                gnd_leg = min(math.hypot(cg[0] - g[0], cg[1] - g[1]) for g in dev_gnd)
                pin_sep = min(math.hypot(ip[0] - g[0], ip[1] - g[1]) for g in dev_gnd)
                good = pin_sep + dr.gnd_allow
                gnd_margin = _ramp_low(gnd_leg, good, good * dr.gnd_loose)
        m = power_margin if gnd_margin is None else 0.5 * (power_margin + gnd_margin)
        num += dr.weight * m
        den += dr.weight

    # isolation — min sensitive↔noisy clearance.
    for ir in plan.isolations:
        sp = [world[k] for k in ir.sensitive if k in world]
        npts = [world[k] for k in ir.noisy if k in world]
        if not sp or not npts:
            continue
        clear = min(math.hypot(a[0] - b[0], a[1] - b[1]) for a in sp for b in npts)
        num += ir.weight * _ramp_high(clear, ir.good_mm, ir.good_mm * ir.bad_factor)
        den += ir.weight

    # path_short — Σ net part-centroid MST vs courtyard-touch floor.
    for pr in plan.paths:
        measured = floor = 0.0
        graded = False
        for net_group in pr.nets:
            cents = []
            refs = []
            for ref, keys in net_group:
                pts = [world[k] for k in keys if k in world]
                if pts:
                    cents.append((sum(p[0] for p in pts) / len(pts),
                                  sum(p[1] for p in pts) / len(pts)))
                    refs.append(ref)
            if len(cents) < 2:
                continue
            graded = True
            for (i, j) in _mst_edges(cents):
                measured += math.dist(cents[i], cents[j])
                floor += _pair_floor(by_ref, rotations, refs[i], refs[j],
                                     cents[i], cents[j], pr.pair_clearance)
        if not graded or floor <= 0:
            continue
        num += pr.weight * _ramp_low(measured, floor, floor * pr.loose_factor)
        den += pr.weight

    # node_min — IC pin → farthest node part span vs courtyard floor.
    for nr in plan.nodes:
        anchor = world.get(nr.ic_anchor)
        if anchor is None:
            continue
        span = floor = 0.0
        for ref, key in nr.others:
            xy = world.get(key)
            if xy is None:
                continue
            d = math.dist(anchor, xy)
            if d > span:
                span = d
                ux, uy = ((xy[0] - anchor[0]) / (d or 1.0),
                          (xy[1] - anchor[1]) / (d or 1.0))
                part = by_ref.get(ref)
                rb = (_reach_toward(part, rotations.get(ref, part.rotation_deg), ux, uy)
                      if part is not None else None)
                floor = (nr.pair_clearance + 2.0 * rb) if rb is not None else d
        if floor <= 0:
            continue
        num += nr.weight * _ramp_low(span, floor, floor * nr.loose_factor)
        den += nr.weight

    # orient — fraction of caps whose active pad faces its IC pin (≤ other pad's
    # distance, with a small broadside tolerance). Mirrors placement_suite.m3_orient;
    # low weight, so it only breaks ties toward pad-facing.
    if plan.orient:
        credits = []
        for ic_pin, act_pad, oth_pad in plan.orient:
            ip = world.get(ic_pin)
            ap = world.get(act_pad)
            op = world.get(oth_pad)
            if ip is None or ap is None or op is None:
                continue
            da = math.hypot(ap[0] - ip[0], ap[1] - ip[1])
            do = math.hypot(op[0] - ip[0], op[1] - ip[1])
            credits.append(1.0 if da - do <= 0.5 else 0.0)
        if credits:
            num += plan.w_orient * (sum(credits) / len(credits))
            den += plan.w_orient

    return (num / den) if den else 1.0


def _pair_floor(by_ref, rotations, ref_a, ref_b, pa, pb, clearance):
    actual = math.dist(pa, pb)
    if ref_a == ref_b:
        return actual
    d = actual or 1.0
    ux, uy = (pb[0] - pa[0]) / d, (pb[1] - pa[1]) / d
    a, b = by_ref.get(ref_a), by_ref.get(ref_b)
    if a is None or b is None:
        return actual
    ra = _reach_toward(a, rotations.get(ref_a, a.rotation_deg), ux, uy)
    rb = _reach_toward(b, rotations.get(ref_b, b.rotation_deg), ux, uy)
    if ra is None or rb is None:
        return actual
    return ra + rb + clearance


def _quad_area(pts) -> float:
    return sum(abs((pts[i][0] - pts[0][0]) * (pts[i + 1][1] - pts[0][1])
                   - (pts[i + 1][0] - pts[0][0]) * (pts[i][1] - pts[0][1])) / 2.0
               for i in range(1, len(pts) - 1))


def _mst_edges(pts):
    n = len(pts)
    if n < 2:
        return []
    in_tree = [False] * n
    best = [(math.inf, -1)] * n
    best[0] = (0.0, -1)
    edges = []
    for _ in range(n):
        u = min((i for i in range(n) if not in_tree[i]), key=lambda i: best[i][0])
        in_tree[u] = True
        if best[u][1] >= 0:
            edges.append((best[u][1], u))
        for v in range(n):
            if not in_tree[v]:
                dd = math.dist(pts[u], pts[v])
                if dd < best[v][0]:
                    best[v] = (dd, u)
    return edges


def considerations_cost(parts, positions, rotations, plan: ConsiderationsPlan) -> float:
    """``1 − placement_mean`` for the candidate placement — the refine objective."""
    if plan is None or plan.is_empty():
        return 0.0
    world = _world_pads(parts, positions, rotations)
    return 1.0 - considerations_placement_score(world, parts, positions, rotations, plan)


__all__ = ["ConsiderationsPlan", "build_considerations_plan",
           "considerations_cost", "considerations_placement_score"]

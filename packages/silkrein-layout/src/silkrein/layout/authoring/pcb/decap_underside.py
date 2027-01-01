"""SR-2564 — decouplers on B.Cu under the ball they decouple, for area arrays.

A BGA's supply balls are interior (rings 2-5 on the SR-2549 fixtures), so the
top-side snap puts each cap beside the package outline: half the package away
at best, and 13-24 mm out once 19 caps are packed in rows on the TFBGA-216.
The usual answer is the 0402 on the back, inside the ball field, under the
ball — this module places it there.

How:

1. **Which caps.** A part whose ``decouples`` — declared, or inferred by
   ``_infer_decouples`` (SR-2709) — names a pin (``"U1.F4"``) of a
   front-side AREA-ARRAY part (``board_craft.array_geometry``: >= 8 pads, >= 4
   inside the outer ring and clear of the outline — not a QFN, SR-2958), that
   has two pads, is not pinned by a constraint, and is asked for —
   ``board.backside_decouplers: true`` in the spec (every such cap),
   ``BoardPlacerConfig.backside_decouplers``, or the cap's own
   ``"layer": "B.Cu"``.
2. **Where, in the IC's own frame.** Each cap's supply pad (the pad on the
   ball's net) is put as close to the ball centre as fits: candidate offsets on
   a quarter-pitch lattice out to three pitches (two before SR-2710, which
   reserves the other balls' via sites), rotations 0 and 90, nearest
   first. A pose is taken when the cap's courtyard lies inside the IC's
   courtyard and clears every cap already placed there by
   ``gap_mm``, and (SR-2710) no pad of it takes the escape via site of a ball
   of another net. The sites are ``report_bga_escape``'s own
   (:func:`bga_escape.spec_via_sites` — the dogbone cell centre each row picks,
   or the ball itself for a via-in-pad row; every ball that takes a via, every
   poured-net ball, every ball a cap decouples), judged with the report's
   clearance and hole arithmetic, so the built board's report sees the same
   via fit with the cap there as without it. A pad on a site of its OWN net is
   allowed: that is the cap sharing the ball's via. A cap with no pose is
   reported ``unfit`` and placed by the normal cascade on the top side.
2a. **Its ground pad (SR-2924).** The nearest pose is traded for one at most two
   lattice steps (half a pitch) farther — and never past
   ``decoupler_far_mm`` when the nearest is within it — that puts the ground
   pad on, or within one pitch of, a ground via site (the same sites and
   distance ``vias.ground`` reports). The supply pad wins: no trade is made for
   a shorter ground stub alone, and the nearest pose that brings the ground
   pad into reach is the one taken.
2b. **Its vias.** Each placed cap reports ``vias``: the supply pad's is the
   decoupled ball's own site (``shares_pad`` when it lies under the pad), the
   ground pad's the nearest site of a ball on the ground pad's net. Nothing is
   stamped: the fanout puts the via there, and the router the stub.
2c. **Planned together (SR-2947, opt-in).** Placed one at a time in ref order
   (the default, ``board.backside_decoupler_plan: "ref_order"``), an earlier
   cap takes the room a later one needed to put its supply pad within one
   pitch of its ball's via site. With ``"pitch_first"``
   :mod:`.decap_underside_assign` searches
   for the most caps that can all have such a pose, places the rest in ref
   order on what is left, and keeps that plan only when it is at least as good
   as the ref-order one. An inferred cap on a ball another cap already
   decouples may be moved to another load ball of its rail (``moved_ball``);
   a ball still decoupled by two caps is named in ``shared_balls``. The plan is
   escape-aware (SR-2949): it avoids poses whose pads block a modelled escape
   lane (:mod:`.decap_underside_lanes`) and names the lanes each placed cap
   still blocks (``crosses_escape_of``, ``escape_lanes_blocked``).
3. **The rest of the board.** The planned caps are taken out of the circuit
   (parts and net nodes), the cascade places what is left, and the caps are put
   back at ``IC pose ∘ planned offset`` on B.Cu. So the top side has no hole
   where the caps would have been, and nothing on the top side can push them.

What it does not do (``BLIND_SPOTS``): it stamps no via copper (it names the
site each pad will use); it steers the ground pad toward a ground via site
only within half a pitch of supply-pad travel, and gives a ground pad with no
site in reach no via of its own (``vias.ground`` says how far it is). Since
SR-2926 ``placement.score`` counts these caps (HPWL, and collisions with other
back-side parts only; see ``decap_underside_score``).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace

from silkrein.parts.authoring.pcb.footprint_registry import catalog_entry

from . import footprint_geom as geom
from .decap_supply import guess_report

BLIND_SPOTS = [
    ("no via copper is stamped: each cap pad's via site is named (vias), and no cap pad takes "
     "another net's escape via site, but the fanout places the vias"),
    ("the cap's ground pad is steered toward a ground via site only within half a pitch of "
     "supply-pad travel, and one with no site in reach gets no via of its own; "
     "vias.ground gives its distance to the nearest ground via site"),
    "the IC must sit at a multiple of 90 degrees; other rotations leave the caps on top",
]
_STEPS_PER_PITCH = 4
_REACH_PITCHES = 3
# SR-2924: how many quarter-pitch lattice steps the supply pad may give up to put
# the ground pad within one pitch of a ground via site.
_GROUND_SLACK_STEPS = 2


@dataclass(frozen=True)
class _Pad:
    num: str
    local_at: tuple[float, float]
    size: tuple[float, float] = (0.0, 0.0)   # SR-2958: the land, for array_geometry


@dataclass(frozen=True)
class UnderPose:
    ic: str
    ball: str
    x: float          # footprint origin, IC-local frame (IC at 0, 0, rotation 0)
    y: float
    rot: float
    ball_dist_mm: float
    vias: dict | None = None      # SR-2710: the via site each cap pad connects through
    crosses: tuple = ()           # SR-2949: balls whose escape lane it blocks (pitch_first)


def _pads_local(part, rot: float = 0.0) -> dict[str, tuple[float, float]]:
    return geom.pad_world_positions(part, at=(0.0, 0.0), rot_deg=rot)


def area_array_pitch(part) -> float | None:
    """Ball pitch of a front-side area array, else ``None``."""
    from .board_craft import array_geometry
    if str(getattr(part, "layer", "F.Cu")).startswith("B."):
        return None
    try:
        cat = catalog_entry(part)
    except Exception:
        return None
    if any(m.get("drill_mm") for m in (cat.get("pad_meta") or {}).values()):
        return None
    seen: dict[str, _Pad] = {}
    for num, (x, y), (w, h) in cat["pads"]:
        if str(num) and str(num) not in seen:
            seen[str(num)] = _Pad(str(num), (float(x), float(y)), (float(w), float(h)))
    pads = list(seen.values())
    if len(pads) < 8:
        return None
    pitch, _rings, is_array = array_geometry(pads)
    return pitch if is_array and math.isfinite(pitch) else None


def wanted_caps(circuit, cfg, constraints=None) -> dict[str, float]:
    """``{cap_ref: pitch}`` for the caps that ask to go under their array."""
    board = getattr(circuit, "board", None)
    all_caps = bool(getattr(cfg, "backside_decouplers", False)
                    or getattr(board, "backside_decouplers", False))
    fixed = set(getattr(constraints, "fixed", None) or {})
    by_ref = {p.ref: p for p in circuit.parts}
    pitch_of: dict[str, float | None] = {}
    out: dict[str, float] = {}
    for p in circuit.parts:
        dec = getattr(p, "decouples", None) or ""
        ic_ref, _, pin = dec.partition(".")
        if not pin or p.ref in fixed or ic_ref not in by_ref:
            continue
        if not (all_caps or str(p.layer).startswith("B.")):
            continue
        if ic_ref not in pitch_of:
            pitch_of[ic_ref] = area_array_pitch(by_ref[ic_ref])
        if pitch_of[ic_ref] is None:
            continue
        try:
            if len(_pads_local(p)) != 2:
                continue
        except Exception:
            continue
        out[p.ref] = pitch_of[ic_ref]
    return out


def _offsets(pitch: float) -> list[tuple[float, float]]:
    step = pitch / _STEPS_PER_PITCH
    k = _STEPS_PER_PITCH * _REACH_PITCHES
    pts = [(i * step, j * step) for i in range(-k, k + 1) for j in range(-k, k + 1)]
    return sorted(pts, key=lambda d: (round(math.hypot(*d), 6), d[1], d[0]))


def _inside(r, box) -> bool:
    return r[0] >= box[0] and r[1] >= box[1] and r[2] <= box[2] and r[3] <= box[3]


def _clear(r, others, gap: float) -> bool:
    return all(r[2] + gap <= o[0] or o[2] + gap <= r[0]
               or r[3] + gap <= o[1] or o[3] + gap <= r[1] for o in others)


def _supply_pad(cap, ball_net, net_of) -> str:
    pads = sorted(_pads_local(cap))
    for n in pads:
        if ball_net is not None and net_of.get((cap.ref, n)) == ball_net:
            return n
    return pads[0]


def _cap_lands(cap, rot, ox, oy, net_of, class_of):
    """The cap's pads at a pose, as the escape report's lands (IC frame)."""
    from .bga_escape import Ball
    from .pad_apertures import lead_apertures
    sizes = {k: sz for k, (_pos, sz) in lead_apertures(catalog_entry(cap)["pads"]).items()}
    out = []
    for num, (x, y) in _pads_local(cap, rot).items():
        w, h = sizes.get(num, (0.0, 0.0))
        net = net_of.get((cap.ref, num), "")
        out.append(Ball(f"{cap.ref}.{num}", (ox + x, oy + y),
                        (float(h), float(w)) if rot % 180 else (float(w), float(h)),
                        False, net, class_of.get(net, "Default")))
    return out


def _takes_a_site(lands, vs) -> bool:
    """``True`` when a pad of the cap would take a ball's via site of another net."""
    if not vs or not vs["sites"]:
        return False
    from .bga_escape import site_conflicts
    return bool(site_conflicts(vs["sites"], lands, vs["classes"], vs["floors"]))


def _poses(cap, ic, ball, pitch, net_of, field, taken, gap, vs=None):
    """Every pose that fits, nearest supply pad first: ``(pose, rect)``."""
    ball_xy = _pads_local(ic).get(ball)
    if ball_xy is None:
        return
    sp = _supply_pad(cap, net_of.get((ic.ref, ball)), net_of)
    class_of = (vs or {}).get("class_of") or {}
    shapes = []
    for rot in (0.0, 90.0):
        pads = _pads_local(cap, rot)
        # The courtyard KiCad grades: the envelope at the default clearance —
        # an SMD pass-through's drawn courtyard, a catalog part's emitted one
        # (SR-2828; at 0.0 it is pads only, inside both).
        cy = geom.courtyard_offset_rect(cap, rot_deg=rot)
        shapes.append((rot, pads[sp], cy))
    for dx, dy in _offsets(pitch):
        for rot, (sx, sy), (x0, y0, x1, y1) in shapes:
            ox, oy = ball_xy[0] + dx - sx, ball_xy[1] + dy - sy
            r = (ox + x0, oy + y0, ox + x1, oy + y1)
            if not (_inside(r, field) and _clear(r, taken, gap)):
                continue
            lands = _cap_lands(cap, rot, ox, oy, net_of, class_of)
            if _takes_a_site(lands, vs):
                continue
            pose = UnderPose(ic.ref, ball, round(ox, 4), round(oy, 4), rot,
                             round(math.hypot(dx, dy), 3))
            yield replace(pose, vias=_cap_vias(lands, sp, ball, vs, pitch)), r


def _ground_in_reach(pose: UnderPose) -> bool:
    """SR-2924: the ground pad is on, or within one pitch of, a ground via site."""
    return bool(((pose.vias or {}).get("ground") or {}).get("within_pitch"))


def _supply_in_pitch(pose: UnderPose) -> bool:
    """SR-2947: the supply pad is within one pitch of its ball's via site."""
    return bool(((pose.vias or {}).get("supply") or {}).get("within_pitch"))


def _fit_one(cap, ic, ball, pitch, net_of, field, taken, gap, vs=None,
             far_mm: float = 3.0, keep=None):
    """``(pose, courtyard rect)`` to take, or ``None``: the nearest supply pad,
    unless a pose at most ``_GROUND_SLACK_STEPS`` lattice steps farther (and
    not past ``far_mm`` when the nearest is within it) puts the ground pad
    within one pitch of a ground via site (SR-2924). The supply pad wins: a pose
    is traded only for one that brings the ground pad into reach, and the
    nearest such one is taken. ``keep`` (SR-2986), when given, drops every pose
    it rejects before any of that."""
    best = limit = None
    for pose, r in _poses(cap, ic, ball, pitch, net_of, field, taken, gap, vs):
        if keep is not None and not keep(pose):
            continue
        if best is None:
            best = (pose, r)
            limit = pose.ball_dist_mm + _GROUND_SLACK_STEPS * pitch / _STEPS_PER_PITCH
            if pose.ball_dist_mm <= far_mm:
                limit = min(limit, far_mm)
        elif pose.ball_dist_mm > limit + 1e-6:
            break
        if _ground_in_reach(pose):
            return pose, r
    return best


def _cap_vias(lands, supply_pad: str, ball: str, vs, pitch: float) -> dict | None:
    """``{supply, ground}``: the via site each cap pad connects through — the
    decoupled ball's own for the supply pad, the nearest site on the ground
    pad's net for the other — with its distance from the pad centre."""
    if not vs or not vs["sites"]:
        return None
    out = {}
    for land in lands:
        role = "supply" if land.num.endswith(f".{supply_pad}") else "ground"
        mine = ([s for s in vs["sites"] if s.ball.num == ball] if role == "supply" else
                [s for s in vs["sites"] if land.net and s.ball.net == land.net])
        if not mine:
            out[role] = {"pad": land.num, "net": land.net, "site_local": None}
            continue
        s = min(mine, key=lambda q: (math.dist(q.at, land.local_at), q.ball.num))
        d = math.dist(s.at, land.local_at)
        out[role] = {"pad": land.num, "net": land.net, "ball": s.ball.num,
                     "method": "via_in_pad" if s.in_pad else "dogbone",
                     "site_local": [round(s.at[0], 4), round(s.at[1], 4)],
                     "pad_to_via_mm": round(d, 3), "within_pitch": d <= pitch + 1e-6,
                     "shares_pad": land.edge_gap(*s.at) <= 0.0}
    return out


def plan_under(circuit, wanted: dict[str, float], *, gap_mm: float = 0.05,
               far_mm: float = 3.0, movable=(), pitch_first: bool = False,
               ) -> tuple[dict[str, UnderPose], dict[str, str]]:
    """``(poses, unfit)``: an IC-local pose per cap that fits, a reason per one
    that does not. ``movable`` names the caps whose ball was inferred: one on a
    ball it shares may be moved to another ball of its net (``pose.ball``).
    The plan is :mod:`.decap_underside_assign`'s (SR-2947): ref order, or with
    ``pitch_first`` planned for the most supply pads within one pitch."""
    from .decap_underside_assign import plan
    got = plan(circuit, wanted, gap_mm=gap_mm, far_mm=far_mm, movable=movable,
               pitch_first=pitch_first)
    return got.poses, got.unfit


def _via_sites(circuit, wanted, by_ref) -> dict:
    """``report_bga_escape``'s via sites of every IC a wanted cap sits under,
    with each decoupled ball forced to have one (the cap reaches it through it)."""
    from .bga_escape import spec_via_sites
    need: dict[str, set[str]] = {}
    for ref in wanted:
        ic_ref, _, ball = by_ref[ref].decouples.partition(".")
        need.setdefault(ic_ref, set()).add(ball)
    return {k: v for k, v in spec_via_sites(circuit, need).items() if k in need}


def strip_parts(circuit, refs):
    """``circuit`` without ``refs``: parts dropped, their net nodes dropped,
    a net left with no node dropped."""
    refs = set(refs)
    nets = []
    for n in circuit.nets:
        nodes = [nd for nd in n.nodes if str(nd[0]) not in refs]
        if nodes:
            nets.append(replace(n, nodes=nodes) if len(nodes) != len(n.nodes) else n)
    return replace(circuit, parts=[p for p in circuit.parts if p.ref not in refs], nets=nets)


def world_pose(pose: UnderPose, ic_at, ic_rot: float) -> tuple[tuple[float, float], float]:
    rx, ry = geom._rotate2(pose.x, pose.y, ic_rot)
    return (round(ic_at[0] + rx, 4), round(ic_at[1] + ry, 4)), (pose.rot + ic_rot) % 360.0


def _natural(ref: str):
    head = ref.rstrip("0123456789")
    tail = ref[len(head):]
    return (head, int(tail) if tail else -1, ref)


def _on_quarter_turn(rot: float) -> bool:
    return abs((rot / 90.0) - round(rot / 90.0)) < 1e-6


def _with_inferred(circuit, cfg, constraints):
    """SR-2709: ``(circuit with the inferred ``decouples`` written on its caps,
    the inferred map)`` — so an inferred cap is as eligible to go under its
    array as a declared one. The cascade then sees those caps as declared and
    infers nothing for them; the caller puts the map back in the report."""
    if not getattr(cfg, "infer_decouples", True):
        return circuit, {}
    from .placer_anchor_geom import _infer_decouples
    inferred = _infer_decouples(list(circuit.parts), circuit.nets, constraints,
                                circuit.decoupling)
    if not inferred:
        return circuit, {}
    parts = [replace(p, decouples=inferred[p.ref]) if p.ref in inferred else p
             for p in circuit.parts]
    return replace(circuit, parts=parts), inferred


def _plan_of(circuit, cfg) -> str:
    """SR-2947: the spec's ``board.backside_decoupler_plan`` when it asks for
    ``pitch_first``, else the placer config's (default ``"ref_order"``)."""
    board = getattr(circuit, "board", None)
    if getattr(board, "backside_decoupler_plan", "ref_order") == "pitch_first":
        return "pitch_first"
    return str(getattr(cfg, "backside_decoupler_plan", "ref_order"))


def _with_moved_balls(circuit, inferred: dict, poses: dict):
    """SR-2947: ``(circuit, inferred, moved)`` with each inferred cap the plan
    moved to another ball of its net written back (``decouples`` and the
    inferred map), and ``moved`` = ``{ref: {"from", "to"}}``."""
    moved = {}
    for ref, pose in poses.items():
        was = inferred.get(ref)
        if was and was != f"{pose.ic}.{pose.ball}":
            moved[ref] = {"from": was, "to": f"{pose.ic}.{pose.ball}"}
    if not moved:
        return circuit, inferred, moved
    parts = [replace(p, decouples=moved[p.ref]["to"]) if p.ref in moved else p
             for p in circuit.parts]
    inferred = {**inferred, **{r: m["to"] for r, m in moved.items()}}
    return replace(circuit, parts=parts), inferred, dict(sorted(moved.items()))


def _note_shared_balls(report: dict, under: dict) -> None:
    """SR-2947 item 2: name every ball two or more placed caps decouple."""
    on: dict[str, list[str]] = {}
    for ref, row in under.items():
        on.setdefault(f"{row['under']}.{row['ball']}", []).append(ref)
    shared = {b: sorted(r, key=_natural) for b, r in sorted(on.items()) if len(r) > 1}
    if shared:
        report["shared_balls"] = shared


def place_with_underside(circuit, cfg, constraints, place):
    """Run ``place(circuit)`` with the wanted caps under their arrays, or
    return ``None`` when no cap asks for it (the caller places as before)."""
    circuit, inferred = _with_inferred(circuit, cfg, constraints)
    wanted = wanted_caps(circuit, cfg, constraints)
    if not wanted:
        return None
    poses, unfit = plan_under(circuit, wanted, movable=set(inferred),
                              far_mm=float(getattr(cfg, "decoupler_far_mm", 3.0)),
                              pitch_first=_plan_of(circuit, cfg) == "pitch_first")
    circuit, inferred, moved = _with_moved_balls(circuit, inferred, poses)
    placement = place(strip_parts(circuit, poses) if poses else circuit)
    by_ref = {p.ref: p for p in circuit.parts}
    under: dict[str, dict] = {}
    for ref, pose in poses.items():
        ic = by_ref[pose.ic]
        ic_rot = placement.rotations.get(pose.ic, ic.rotation_deg)
        if pose.ic not in placement.positions or not _on_quarter_turn(ic_rot):
            unfit[ref] = f"{pose.ic} is not at a multiple of 90 degrees"
            continue
        at, rot = world_pose(pose, placement.positions[pose.ic], ic_rot)
        placement.positions[ref], placement.rotations[ref] = at, rot
        under[ref] = {"under": pose.ic, "ball": pose.ball, "layer": "B.Cu",
                      "supply_pad_to_ball_mm": pose.ball_dist_mm}
        if pose.vias is not None:
            under[ref]["vias"] = pose.vias
        if pose.crosses:
            under[ref]["crosses_escape_of"] = list(pose.crosses)
    if len(under) != len(poses):
        # The cascade turned an IC off-axis: the planned offsets do not hold,
        # so place the whole board the normal way and say why.
        placement = place(circuit)
        under = {}
        for ref in poses:
            unfit.setdefault(ref, "placed by the cascade: an array IC ended off-axis")
    if inferred:
        placement.report["decouples_inferred"] = dict(sorted(
            {**(placement.report.get("decouples_inferred") or {}), **inferred}.items()))
        # the cascade saw these as declared, so it called none of them a guess (#1011)
        placement.report.update(guess_report(placement.report["decouples_inferred"], circuit))
    placement.backside_refs = frozenset(placement.backside_refs) | frozenset(under)
    placement.report["decouplers_under"] = {
        "requested": len(wanted), "placed": len(under), "placed_refs": under,
        "unfit": dict(sorted(unfit.items())), "blind_spots": list(BLIND_SPOTS),
        "plan": _plan_of(circuit, cfg)}
    if moved:
        placement.report["decouplers_under"]["moved_ball"] = moved
    crossed = {b for row in under.values() for b in row.get("crosses_escape_of", ())}
    if crossed:
        # SR-2949: the balls whose modelled escape lane a placed cap's pad blocks
        placement.report["decouplers_under"]["escape_lanes_blocked"] = sorted(crossed, key=_natural)
    _note_shared_balls(placement.report["decouplers_under"], under)
    return placement

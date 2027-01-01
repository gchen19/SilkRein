"""E2 relative-to-pin anchor primitives: anchor records, orientation, escape normals, side
hints, pin-local poses.

Split out of :mod:`board_placer` (SR-604); re-exported there.
"""
from __future__ import annotations

import math
import re
import warnings
from dataclasses import dataclass, replace
from typing import Optional

from silkrein.analysis.analysis.rail_names import is_ground_name
from silkrein.core.supply_pins import GROUND_NET_RE as _GROUND_NET_RE

from . import footprint_geom as geom
from .pad_apertures import lead_positions
from .placer_constraints import _part_center_half, _part_reach
from .placer_refine import _pad_net_map

# --- E2: relative-to-pin anchors (Phase 17 D2) -----------------------------

@dataclass(frozen=True)
class _RelAnchor:
    """A resolved relative placement constraint (see :class:`Constraint`)."""
    ref: str               # the companion part to place
    ic_ref: str            # the anchor part it's placed relative to
    pin: Optional[str]     # the anchor pad (None → IC pad centroid)
    offset: Optional[tuple[float, float]]  # explicit (dx,dy) in anchor-local frame
    max_dist_mm: Optional[float]
    side: str              # "near" | "opposite"
    lock: bool             # hard-pin into the legalizer fixed set
    orient: bool = False   # E2: rotate so a pad faces the anchor pin
    face_pad: Optional[str] = None  # companion pad to face the pin (None → long axis)
    pin2: Optional[str] = None       # T5: second IC pin (between-pins anchor)
    face_pad2: Optional[str] = None  # companion pad to face the second pin
    order: int = 0         # T1b: radial stack position among caps on this pin
    # session 11: datasheet-figure side of the IC ("N"…"NW", board frame). The
    # edge-ring packer groups by the hinted edge instead of the nearest one.
    side_hint: Optional[str] = None
    role: Optional[str] = None   # recipe role; scopes full-grid balance to series power parts
    # Phase 19 slice 2: intent-realizer (gold-replay) ⇒ legalize at the bare
    # courtyard (no routing-channel inflation), reaching the gold board's tightness.
    tight: bool = False
    # NO-GOLD pin-tight tuck (see Constraint.tuck_bare): seed pin-tight + GND-bridge
    # + DRC-slide but leave un-frozen. Set ONLY for gold-free recipes ⇒ the gold
    # corpus is byte-identical.
    tuck_bare: bool = False
    # SR-1372 (see Constraint.rank_wrap): this companion's recipe asked for radial
    # rank-wrapping when its side_hint row overflows the courtyard corners.
    rank_wrap: bool = False
    # SR-1404 (see Constraint.on_hot_loop): this companion is one of the caps the
    # grader sums into ``hot_loop_area_mm2``. The orientation trial optimises
    # exactly that sum, so it must use the grader's membership and not a
    # role-based guess.
    on_hot_loop: bool = False
    # SR-1511 (see Constraint.loop_orient): this companion's recipe asked for the
    # SR-1404 finished-board orientation trial.
    loop_orient: bool = False


def _relative_anchors(constraints, by_ref) -> list["_RelAnchor"]:
    """Extract relative-to-pin anchors whose both refs exist in the circuit."""
    out: list[_RelAnchor] = []
    if constraints is None:
        return out
    for ref, c in constraints.fixed.items():
        if not getattr(c, "relative_to", None):
            continue
        if ref not in by_ref or c.relative_to not in by_ref:
            continue
        out.append(_RelAnchor(
            ref=ref, ic_ref=c.relative_to, pin=c.relative_pin,
            offset=c.relative_offset_mm, max_dist_mm=c.max_dist_mm,
            side=(c.side or "near"), lock=c.lock,
            orient=getattr(c, "orient", False),
            face_pad=getattr(c, "face_pad", None),
            pin2=getattr(c, "relative_pin2", None),
            face_pad2=getattr(c, "face_pad2", None),
            order=getattr(c, "relative_order", 0),
            side_hint=getattr(c, "side_hint", None),
            tight=getattr(c, "tight", False),
            tuck_bare=getattr(c, "tuck_bare", False),
            rank_wrap=getattr(c, "rank_wrap", False),
            on_hot_loop=getattr(c, "on_hot_loop", False),
            loop_orient=getattr(c, "loop_orient", False),
            role=getattr(c, "role", None)))
    return out


def _orient_toward(comp, face_pad: Optional[str], ux: float, uy: float) -> float:
    """Rotation (deg) that turns ``comp`` so ``face_pad`` points along ``-u``
    (toward the anchor pin, which sits in the ``-u`` direction from the placed
    companion). No ``face_pad`` ⇒ align the longest pad-separation axis with the
    radial, so a pad — whichever — faces the pin.

    ⚠ KiCad's board frame is **y-down**: a footprint rotated by ``frot`` lands a
    pad at ``R(-frot)`` of its local offset, so the pad's world angle is
    ``atan2(py, px) - frot`` (F1; matches ``footprint_geom.pad_world_positions``
    /``analysis.pdn._parse_pads``/pcbnew). To point local angle ``a`` at world
    ``target`` we therefore need ``frot = a - target`` — *not* the CCW
    ``target - a``. The old CCW form only ever faced the pad correctly in the
    y-mirrored frame; it canceled with the pre-F1 ``pad_world_positions`` bug, so
    on the real board it faced the *opposite* pad."""
    cat = geom.catalog_entry(comp)
    pads = cat["pads"]
    target = math.atan2(-uy, -ux)
    if face_pad is not None:
        px, py = lead_positions(pads).get(str(face_pad), (0.0, 0.0))   # SR-2826
        if px or py:
            return math.degrees(math.atan2(py, px) - target)
    # No (usable) face pad: align the dominant pad-spread axis with the radial.
    xs = [px for (_n, (px, _py), _s) in pads]
    ys = [py for (_n, (_px, py), _s) in pads]
    spread_x = max(xs) - min(xs) if xs else 0.0
    spread_y = max(ys) - min(ys) if ys else 0.0
    axis = math.atan2(0.0, 1.0) if spread_x >= spread_y else math.atan2(1.0, 0.0)
    return math.degrees(axis - math.atan2(uy, ux))


# Orientation tie band (mm): a second {base, base+180} candidate counts as
# "as good" for the hot/anchor pad when its EDGE gap is within this of the best,
# and is then decided by the balance of the part's OTHER critical-net pads. A
# collinear 2-pad part can only *swap* which pad it sacrifices by flipping 180°,
# so the band stays small — we never lengthen the hot pad to balance a far one;
# that genuine balance (the gold inductor's 90° + reposition) is the EMS/PDN
# solver's, not placement's (design/placement_solver_contract_2026-06-15.md).
_ORIENT_BALANCE_TIE_MM = 0.3


def _conn_edge_gap(comp, centers, conn, rot) -> float:
    """Edge gap (mm) of one ``_trace_conns`` entry at footprint rotation ``rot``;
    ``inf`` if the companion pad has no resolvable position."""
    cpad, ic_fp, ic_pin, pin_world, ic_rot = conn[0], conn[1], conn[2], conn[3], conn[4]
    cc = centers.get(str(cpad))
    if cc is None:
        return math.inf
    return geom.pad_edge_gap(comp, cpad, cc, rot, ic_fp, ic_pin, pin_world, ic_rot)


# Roles that get the full-grid *balanced* orientation (issue SR-64). Scoped to
# current-carrying SERIES power elements — the inductor bridging SW+VIN, where the
# commutation-loop / trace length is a real SI objective and the gold uses 90°. A
# high-Z sense tap (FB/CC/EN resistor) is deliberately excluded: its trace carries
# ~no current so balancing its length is meaningless, and re-orienting it only
# risks the SR-65 FB routability the selective-tightness knob protects.
_BRIDGE_BALANCE_ROLES = frozenset({"inductor"})

# Roles eligible for the NO-GOLD pin-tight tuck (Constraint.tuck_bare): the
# energy-storage / decoupling companions whose proximity to their IC pin is the
# electrical objective (a short hot/decoupling loop). High-Z *tap* companions —
# pullup / feedback / sense resistors (EN, SET, FB, CC) — carry ~no current, so
# tucking them tight buys nothing and can walk their centre across the IC-centroid
# octant the side-of-IC check grades (tlv70033 R1 EN-pullup: want N, tuck → E).
# Leave those on the loose side_hint placement.
_TUCK_BARE_ROLES = frozenset({"decouple", "output", "bulk", "inductor"})

# Rank-wrapping (item #1) radial priority: lower = INNER rank (nearer the IC
# pin). FB/COMP divider resistors must stay innermost (their feedback nets route
# to a signal pin); hot-loop decaps/boot next; the bulky output caps + inductor
# spill outboard (their nodes are the inductor output / a wide SW track, far less
# pin-local). Unknown roles take the middle. See design/rank_wrapping_2026-06-29.md.
_RANK_ROLE_PRIORITY = {"resistor": 0, "decouple": 1, "boot": 1, "pullup": 2,
                       "inductor": 3, "output": 4, "bulk": 4}


def _orient_min_trace(comp, pos, base_rot: float, conns, *, role=None) -> float:
    """Grid rotation that lands ``comp``'s pads closest to their IC pins, **edge to
    edge** (``footprint_geom.pad_edge_gap`` — a wide pad's near edge, not its far
    centre, drives the choice; kickoff trace_distance_metric_2026-06-15). Two
    regimes:

    * **Bridge part** — a current-carrying series element (``role`` in
      :data:`_BRIDGE_BALANCE_ROLES`) reaching ≥2 *distinct, non-ground* IC pins (the
      inductor's SW + VIN). A 180° flip of a collinear two-pad part only *swaps*
      which pad it sacrifices; genuine balance needs the PERPENDICULAR axis. So we
      evaluate the FULL grid {0,90,180,270} and pick the **balanced** rotation
      (min of the worst signal-pad gap, then min total) — the gold inductor's 90°
      (issue SR-64). Pad shapes rotate correctly at 90/270 (LIMITATIONS Phase 16 A1)
      and the legalizer re-reads the rotated extent, so this is safe; the old D1
      angle-oracle reason for restricting to flips is gone (the M1-M4 suite).
    * **Everything else** — a cap/decap (one critical pad, the other grounds to the
      plane) OR a high-Z tap resistor. Keep the authored datasheet axis
      {base, base+180} (a VOUT cap drawn horizontal stays horizontal); minimise the
      hot/anchor pad edge gap, with the other pads as a bounded tie-break.

    ``conns[0]`` is the PRIMARY (anchor pad → its pin); each entry is
    ``(comp_pad, ic_footprint, ic_pin, ic_pin_world, ic_rot, net_name)``. Falls
    back to ``base_rot`` when there are no usable connections."""
    if not conns:
        return base_rot % 360.0
    signal = [c for c in conns if not _is_ground_net(c[5] if len(c) > 5 else None)]
    if role in _BRIDGE_BALANCE_ROLES and len({c[2] for c in signal}) >= 2:
        best: Optional[tuple[tuple[float, float], float]] = None
        for rot in (0.0, 90.0, 180.0, 270.0):
            centers = geom.pad_world_positions(comp, at=pos, rot_deg=rot)
            gaps = [_conn_edge_gap(comp, centers, c, rot) for c in signal]
            key = (round(max(gaps), 4), round(sum(gaps), 4))   # min-max, then min-sum
            if best is None or key < best[0]:
                best = (key, rot)
        return best[1]
    cands: list[tuple[float, float, float]] = []   # (rot, primary_gap, other_sum)
    for rot in (base_rot % 360.0, (base_rot + 180.0) % 360.0):
        centers = geom.pad_world_positions(comp, at=pos, rot_deg=rot)
        gaps = [_conn_edge_gap(comp, centers, c, rot) for c in conns]
        cands.append((rot, gaps[0], sum(g for g in gaps[1:] if math.isfinite(g))))
    best_primary = min(c[1] for c in cands)
    near = [c for c in cands if c[1] <= best_primary + _ORIENT_BALANCE_TIE_MM]
    return min(near, key=lambda c: c[2])[0]


_SWITCH_NET_RE = re.compile(r"^(SW|LX|PH|SWH|SWL|BOOT|BST)\d*$", re.IGNORECASE)


def _infer_decouples(parts, nets, constraints, drawn=None) -> dict[str, str]:
    """SR-1230 / SR-2709: ``{cap_ref: "IC.pin"}`` for each undeclared bypass cap —
    see :mod:`.decap_infer` (loads, not the regulator, on a shared rail; caps
    spread over the load pins; no crystal or reset/enable net)."""
    from .decap_infer import infer_decouples
    return infer_decouples(parts, nets, constraints, drawn)


def _is_ground_net(net_name: "Optional[str]") -> bool:
    """A power-return / plane net: the shared rule of names (GND/PGND1/GND_ISO/VSS/0V…,
    #1345), and a ground behind a prefix (``PSADC_AGND``), which that rule has as a signal.
    Its pad grounds to the plane, not a specific IC pin, so it is NOT a critical
    point-to-point connection for the orientation balance."""
    name = str(net_name or "")
    return is_ground_name(name) or bool(_GROUND_NET_RE.search(name))


def _trace_conns(face_pad, ic, ic_ref, ic_pin, ic_pads, ic_rot, comp_ref, nets,
                 face_net=None):
    """Build the ``conns`` list for :func:`_orient_min_trace`: the PRIMARY anchor
    connection (``face_pad`` → ``ic_pin``) first, then the companion's OTHER pads
    that connect to a *different pin of the same anchor IC* (e.g. the inductor's
    VIN pad → the VIN pin while its SW pad anchors on SW). Each entry is
    ``(comp_pad, ic_footprint, ic_pin, ic_pin_world, ic_rot, net_name)`` — the net
    name lets the orienter tell a signal connection from a ground return. Pins not
    on the anchor IC — or with no resolvable world position — are skipped; without
    ``nets`` only the primary connection is returned (the legacy single-pad pick)."""
    conns = [(str(face_pad), ic.footprint, str(ic_pin), ic_pads.get(str(ic_pin)),
              ic_rot, face_net)]
    if nets is None:
        return conns
    pad_net = _pad_net_map(nets)
    if face_net is None:
        # backfill the primary connection's net so its ground-ness is known
        conns[0] = conns[0][:5] + (pad_net.get((comp_ref, str(face_pad))),)
    # which anchor-IC pin(s) sit on a given net
    ic_pins_on: dict[str, list[str]] = {}
    for net in nets or ():
        for (r, pad) in net.nodes:
            if r == ic_ref:
                ic_pins_on.setdefault(net.name, []).append(str(pad))
    seen_pins = {str(ic_pin)}
    for (r, pad), net_name in pad_net.items():
        if r != comp_ref or str(pad) == str(face_pad):
            continue
        for pin in ic_pins_on.get(net_name, ()):
            if pin in seen_pins:
                continue
            pin_world = ic_pads.get(pin)
            if pin_world is None:
                continue
            conns.append((str(pad), ic.footprint, pin, pin_world, ic_rot, net_name))
            seen_pins.add(pin)
    return conns


def _orient_between(comp, face_pad, face_pad2, p1, p2) -> float:
    """Rotation (deg) aligning the cap's ``face_pad``→``face_pad2`` axis with the
    world ``p1``→``p2`` direction (T5 between-pins), so each pad faces its pin.

    Same y-down convention as :func:`_orient_toward`: a footprint rotated by
    ``frot`` lands a local angle ``a`` at world ``a - frot``, so to point the
    cap's local pad axis ``la`` at the world pin-pair axis ``ta`` we need
    ``frot = la - ta``. Falls back to :func:`_orient_toward` (face the first pin)
    when either pad is missing/at the origin."""
    pads = lead_positions(geom.catalog_entry(comp)["pads"])   # SR-2826: not file order
    a1 = pads.get(str(face_pad))
    a2 = pads.get(str(face_pad2))
    if a1 is None or a2 is None or (a1 == a2):
        ux, uy = (p1[0] - p2[0]), (p1[1] - p2[1])   # face_pad toward p1
        n = math.hypot(ux, uy) or 1.0
        return _orient_toward(comp, face_pad, ux / n, uy / n)
    la = math.atan2(a2[1] - a1[1], a2[0] - a1[0])
    ta = math.atan2(p2[1] - p1[1], p2[0] - p1[0])
    return math.degrees(la - ta)


def _escape_normal(ic, ic_pos, ic_rot, pad_pos) -> tuple[float, float]:
    """Axis-aligned outward normal of the IC courtyard edge **nearest the pin**.

    A companion escapes a QFN/QFP pin straight off the edge the pin sits on — not
    along the diagonal radial to the IC centre, which on an off-centre / corner
    pin walks the cap away from its pad. The edge-normal is one of ±x / ±y, so the
    companion also lands at a clean 0/90 orientation (T3a falls out)."""
    icx0, icy0, icx1, icy1 = geom.courtyard_rect_world(ic, at=ic_pos, rot_deg=ic_rot)
    px, py = pad_pos
    return min(
        ((px - icx0, (-1.0, 0.0)), (icx1 - px, (1.0, 0.0)),
         (py - icy0, (0.0, -1.0)), (icy1 - py, (0.0, 1.0))),
        key=lambda t: t[0])[1]


_CARDINAL_NORMALS = {"N": (0.0, -1.0), "E": (1.0, 0.0),
                     "S": (0.0, 1.0), "W": (-1.0, 0.0)}


# How much farther than its nearest edge a pin may sit from a *hinted* edge
# for the hint to still count as reachable when it names the OPPOSITE edge.
# Perimeter pads (QFN edge pins) are ~a full package away from the opposite
# edge → rejected; interior pads (the VQFN-HR centre SW terminal) are
# near-equidistant from every edge → any hinted edge is genuinely reachable.
# Fraction of the smaller courtyard half-extent.
_HINT_EDGE_TOL_FRAC = 0.35


def _hinted_escape_normal(hint: str, u_nat, ic, ic_pos, ic_rot, pad_pos):
    """The IC edge a ``side_hint``-ed companion escapes from (world frame,
    axis-aligned, y-down) — session 11 B2.

    A cardinal hint names its edge outright (this is what moves a group to the
    datasheet's side); a diagonal (corner) hint flanks two edges — the
    acceptable one nearest the pin wins. The hint only ever chooses among
    *reachable* edges — it cannot teleport the pin. An edge perpendicular to
    the pin's own (``u_nat``) is always reachable via the corner (the datasheet
    routinely banks a corner pin's group around it); the OPPOSITE edge is
    reachable only when the pin is effectively interior (the VQFN-HR centre SW
    terminal — near-equidistant from both edges). Returns ``None`` (→ natural
    edge) when no hinted edge is reachable."""
    x0, y0, x1, y1 = geom.courtyard_rect_world(ic, at=ic_pos, rot_deg=ic_rot)
    px, py = pad_pos
    dist = {(-1.0, 0.0): px - x0, (1.0, 0.0): x1 - px,
            (0.0, -1.0): py - y0, (0.0, 1.0): y1 - py}
    tol = _HINT_EDGE_TOL_FRAC * min((x1 - x0) / 2.0, (y1 - y0) / 2.0)
    cands = ([_CARDINAL_NORMALS[hint]] if hint in _CARDINAL_NORMALS
             else [_CARDINAL_NORMALS[c] for c in hint])
    ok = [n for n in cands
          if (n[0] * u_nat[0] + n[1] * u_nat[1] > -1e-9)        # same/perp edge
          or (dist[n] - min(dist.values()) <= tol)]             # interior pad
    if not ok:
        return None
    return min(ok, key=lambda n: dist[n])


def _octant_name(u: tuple[float, float]) -> str:
    return {v: k for k, v in _CARDINAL_NORMALS.items()}.get(tuple(u), str(u))


def _strip_systematic_side_hints(rel, by_ref, positions, rotations, nets):
    """Drop every ``side_hint`` on an IC whose datasheet-figure hints do not
    reproduce the footprint's pinout — the placement-side twin of the scorer's
    systematic-mismatch guard (``recipes.datasheet_intent``: >50% of graded
    hints ≥2 octants off their anchor pin's true octant ⇒ the side check is
    N/A). When the scorer refuses to grade the hints, the placer must not
    place by them: honouring the same junk hints crams companions onto edges
    far from their pins (tps546c23: an 8-resistor W-edge row overflowing the
    courtyard corners by 5.3 mm) and tanks the proximity/compactness the board
    IS graded on. The per-pin reachability guard in
    :func:`_hinted_escape_normal` can't catch this — a 2-octants-off hint
    names a *perpendicular* edge, which is always corner-reachable. The vote
    population mirrors the scorer's: boot-role and external-FET-inductor
    companions are excluded. Hint-consistent boards and hint-free paths are
    untouched (no majority ⇒ the anchor list is returned as-is)."""
    from ..recipes.schema import SIDE_OCTANTS, octant_distance, side_octant
    from .half_bridge import inductor_sw_anchors

    ind = inductor_sw_anchors(nets or (), {a.ic_ref for a in rel})
    pads_of: dict[str, dict] = {}
    centre_of: dict[str, tuple[float, float]] = {}
    votes: dict[str, list[bool]] = {}
    for a in rel:
        if (a.side_hint not in SIDE_OCTANTS or a.pin is None
                or a.role == "boot" or a.ref in ind):
            continue
        ic = by_ref.get(a.ic_ref)
        if ic is None or a.ic_ref not in positions:
            continue
        if a.ic_ref not in pads_of:
            ic_rot = rotations.get(a.ic_ref, ic.rotation_deg)
            pads_of[a.ic_ref] = geom.pad_world_positions(
                ic, at=positions[a.ic_ref], rot_deg=ic_rot)
            # SR-1943: the IC's BODY centre — its origin is pin 1 on a DIP / pin
            # header, and about pin 1 every pin of the package reads S or E.
            centre_of[a.ic_ref] = geom.body_centre_world(
                ic, at=positions[a.ic_ref], rot_deg=ic_rot)
        pad = pads_of[a.ic_ref].get(a.pin)
        if pad is None:
            continue
        icx, icy = centre_of[a.ic_ref]
        # pin octant about the IC centre (board frame, y-down) — the scorer's
        # own function (recipes.schema.side_octant).
        po = side_octant(pad[0] - icx, pad[1] - icy)
        votes.setdefault(a.ic_ref, []).append(octant_distance(po, a.side_hint) >= 2)
    bad = {ic for ic, v in votes.items() if sum(v) > len(v) / 2.0}
    for ic_ref in sorted(bad):
        v = votes[ic_ref]
        warnings.warn(
            f"side hints on {ic_ref} do not reproduce the footprint pinout "
            f"({sum(v)}/{len(v)} hints ≥2 octants off their pin) — hints "
            f"dropped; companions fall back to their pin edges")
    if not bad:
        return rel
    return [replace(a, side_hint=None)
            if (a.ic_ref in bad and a.side_hint is not None) else a
            for a in rel]


def _pack_row_bounded(targets, lo, hi, seps):
    """Order-preserving bounded 1-D row pack — PAVA block-merge with boxes.

    Place row positions ``t_i`` nearest their ``targets`` subject to the chain
    ``t[i+1] - t[i] >= seps[i]`` (no body overlap, order preserved) and the
    boxes ``lo[i] <= t[i] <= hi[i]`` (the corner clamp; ±inf for unhinted
    caps). Substituting ``u_i = t_i - Σ seps`` turns the chain into "u
    non-decreasing" — bounded isotonic regression, solved exactly by pooling
    adjacent violators with interval intersection. Deterministic, no
    iteration-budget convergence (the symmetric push-apart diverges when a
    room-limited push inverts cap order against a clamp).

    Returns ``None`` when genuinely infeasible (an unhinted cap *wedged
    between* clamped hinted ones — disjoint ordered boxes); the caller falls
    back and reports."""
    n = len(targets)
    offset = [0.0] * n
    for i in range(1, n):
        offset[i] = offset[i - 1] + seps[i - 1]

    def _val(b):
        return min(max(b[2] / b[3], b[4]), b[5])

    blocks: list[list] = []          # [start, end, sum_tgt, count, Lo, Hi]
    for i in range(n):
        blocks.append([i, i, targets[i] - offset[i], 1,
                       lo[i] - offset[i], hi[i] - offset[i]])
        while True:
            b = blocks[-1]
            if b[4] > b[5] + 1e-9:
                return None
            if len(blocks) >= 2 and _val(blocks[-2]) > _val(b) + 1e-12:
                p = blocks.pop(-2)
                blocks[-1] = [p[0], b[1], p[2] + b[2], p[3] + b[3],
                              max(p[4], b[4]), min(p[5], b[5])]
                continue
            break
    out = [0.0] * n
    for b in blocks:
        v = _val(b)
        for i in range(b[0], b[1] + 1):
            out[i] = v + offset[i]
    return out


def _pin_local_target(ic, ic_pos, ic_rot, comp, comp_rot, pad_pos, face_pad,
                      gap, u, lateral=0.0, *, ic_pin=None,
                      tight=False) -> tuple[float, float]:
    """T1a/T1b — companion CENTRE that hugs its IC pin pad along the edge normal.

    Anchors from the **pin escape point**, not the IC centre: the companion's
    ``face_pad`` (its pad on the shared net) sits ``gap`` from the IC pin pad,
    on the pin's escape line ``u``, pushed out along the edge normal only as far as
    the body needs to clear the IC courtyard (the ``a_clear`` floor). On a small
    package the pin-local term wins and the pad lands ~``gap`` from the pin (≤1 mm
    budgets reachable); on a tight package the clear floor wins and the achieved
    distance is the honest minimum, still far closer than the old whole-courtyard
    radial. Falls back to the courtyard-edge radial when the face pad can't be
    resolved.

    ``lateral`` (T1b) shifts the companion *along the IC edge* (perpendicular to
    ``u``) so several caps on one pin sit side by side rather than collinear — the
    order-0 cap stays on the escape line (lateral 0, closest to the pin), the rest
    lane off to the side.

    Decomposed on the axis-aligned escape normal ``u`` (and its perpendicular):
    ``a`` = along-``u`` centre offset from the pin, ``p`` = perpendicular offset
    that re-centres ``face_pad`` on the pin's escape line, plus ``lateral``.
    """
    ux, uy = u
    # SR-1901: reaches from each ORIGIN — the IC's courtyard outward along u, the
    # companion's back toward the IC. Equal to the half-extent on u for an
    # origin-centred part; a pin-1-origin one is not symmetric about its origin.
    ic_reach = _part_reach(ic, ic_rot, ux, uy)           # IC courtyard far side on u (bare)
    comp_reach = _part_reach(comp, comp_rot, -ux, -uy)   # comp courtyard near side (bare)
    px, py = pad_pos
    pin_u = px * ux + py * uy
    ic_far_u = (ic_pos[0] * ux + ic_pos[1] * uy) + ic_reach   # IC courtyard far edge
    a_clear = ic_far_u + gap + comp_reach - pin_u            # body clears courtyard
    # TIGHT (recipe ``tight_decaps``): the cap's active pad is on the SAME NET as
    # the IC pin it bypasses, so it may tuck against THAT pad's edge — it need only
    # clear the bypassed pin's own pad, not the whole (often tab/EP-deepened)
    # courtyard. For a big centred pad (a SOT-223 tab, an EP) the full-courtyard
    # ``a_clear`` flings the cap a body-length past the pin; clearing just the pin
    # pad edge reproduces the hand's tuck (drives M6→0). The pair is frozen by the
    # caller so the legalizer can't re-open this against the IC courtyard.
    if tight and ic_pin is not None:
        r = geom.pad_rect_world(ic, ic_pin, pad_pos, ic_rot)
        if r is not None:
            pin_far = max((cx - px) * ux + (cy - py) * uy
                          for cx in (r[0], r[2]) for cy in (r[1], r[3]))
            a_clear = max(pin_far, 0.0) + gap + comp_reach    # clear the pin pad only
    perp = (-uy, ux)
    # face-pad world offset from the comp centre at comp_rot (KiCad y-down R(-rot)).
    fo = (geom.pad_world_positions(comp, at=(0.0, 0.0), rot_deg=comp_rot)
          .get(str(face_pad)) if face_pad is not None else None)
    if fo is None:
        a, p = max(gap + comp_reach, a_clear), 0.0
    else:
        fo_u = fo[0] * ux + fo[1] * uy
        fo_p = fo[0] * perp[0] + fo[1] * perp[1]
        a = max(gap - fo_u, a_clear)        # pin-local vs courtyard-clear floor
        p = -fo_p                           # re-centre face_pad on the escape line
    return (px + ux * a + perp[0] * (p + lateral),
            py + uy * a + perp[1] * (p + lateral))


def _pad_rects_world(part, center, rot) -> list:
    """Every pad AABB of ``part`` placed with its centre at ``center`` under
    footprint rotation ``rot`` (pads with unknown size are skipped)."""
    out = []
    for pad, pc in geom.pad_world_positions(part, at=center, rot_deg=rot).items():
        r = geom.pad_rect_world(part, pad, pc, rot)
        if r is not None:
            out.append(r)
    return out


def _perp_avoid(comp, comp_rot, base_pos, perp, avoid_rects, clearance,
                *, max_mm: float = 8.0, step: float = 0.1):
    """Slide ``comp`` along ``perp`` (the IC edge) from ``base_pos`` to the nearest
    offset whose pads all clear every rect in ``avoid_rects`` by ``clearance``.
    Returns ``(centre, cleared)``.

    The DRC-aware half of the tight decap tuck: the cap hugs its same-net pin pad
    along the escape normal, then steps SIDEWAYS just far enough to clear the
    adjacent DIFFERENT-net pins — the short the full-courtyard floor used to
    prevent by standing the cap off the pin entirely (the hand does this by eye).
    Searches both directions, smallest |offset| first (deterministic +perp on
    ties), so a cap that already clears never moves."""
    if not avoid_rects:
        return base_pos, True

    def clears(center) -> bool:
        for pr in _pad_rects_world(comp, center, comp_rot):
            for ar in avoid_rects:
                if geom.rect_gap(pr, ar) < clearance - 1e-9:
                    return False
        return True

    n = int(max_mm / step)
    for k in range(n + 1):
        for sgn in ((0,) if k == 0 else (1, -1)):
            d = sgn * k * step
            cand = (base_pos[0] + perp[0] * d, base_pos[1] + perp[1] * d)
            if clears(cand):
                return cand, True
    return base_pos, False


def _separate_along_axis(ref, pos, comp, comp_rot, axis, positions, by_ref,
                         rotations, placed, *, max_mm: float = 8.0,
                         step: float = 0.1):
    """Slide ``ref`` from ``pos`` ALONG ``axis`` (the pin-pair direction) to the
    nearest offset that clears every already-placed companion's courtyard. Used to
    separate two caps that bridge to the SAME GND pin (they converge at the midpoint):
    sliding along the pin axis keeps each cap a between-pins bridge — both legs stay
    short — instead of letting the legalizer scatter the second one off the edge.
    Slides AWAY from the nearest colliding companion (toward this cap's own power
    pin), so the power leg stays tight. Returns ``pos`` unchanged when already clear."""
    # SR-1901: real boxes — centre = origin + offset — not origin-centred ones.
    (cox, coy), (chw, chh) = _part_center_half(comp, comp_rot)

    def _hit(c):
        for o in sorted(placed):                 # sorted ⇒ deterministic collider
            if o == ref or o not in positions or o not in by_ref:
                continue
            (oox, ooy), (ohw, ohh) = _part_center_half(
                by_ref[o], rotations.get(o, by_ref[o].rotation_deg))
            op = positions[o]
            if (abs((c[0] + cox) - (op[0] + oox)) < chw + ohw - 1e-6
                    and abs((c[1] + coy) - (op[1] + ooy)) < chh + ohh - 1e-6):
                return (op[0] + oox - cox, op[1] + ooy - coy)
        return None

    op = _hit(pos)
    if op is None:
        return pos
    # slide in the axis direction that increases separation from the collider.
    sgn = 1.0 if ((pos[0] - op[0]) * axis[0]
                  + (pos[1] - op[1]) * axis[1]) >= 0 else -1.0
    for k in range(1, int(max_mm / step) + 1):
        d = sgn * k * step
        cand = (pos[0] + axis[0] * d, pos[1] + axis[1] * d)
        if _hit(cand) is None:
            return cand
    return pos


def _between_pins_pose(comp, ic, ic_pos, ic_rot, pad_pos, pad2_pos, face_pad,
                       face_pad2, gap):
    """(centre, rot) for a cap bridging two IC pins ``pad_pos``/``pad2_pos``:
    oriented so ``face_pad``→pin and ``face_pad2``→pin2, anchored at the pin
    MIDPOINT and pushed perpendicular to the pin-pair axis just clear of the IC
    courtyard. Shared by the placement and the short-safety pre-check so they
    can't diverge."""
    mid = ((pad_pos[0] + pad2_pos[0]) / 2.0, (pad_pos[1] + pad2_pos[1]) / 2.0)
    axx, axy = pad2_pos[0] - pad_pos[0], pad2_pos[1] - pad_pos[1]
    an = math.hypot(axx, axy) or 1.0
    ux, uy = -axy / an, axx / an                      # perpendicular to the pin axis
    # SR-1901: "the IC centre" is its COURTYARD centre, not its footprint origin
    # (pin 1 on a DIP), and the reaches are measured from each origin.
    (icx, icy), _ic_half = _part_center_half(ic, ic_rot)
    icx, icy = ic_pos[0] + icx, ic_pos[1] + icy
    if (ux * (mid[0] - icx) + uy * (mid[1] - icy)) < 0:
        ux, uy = -ux, -uy                             # point away from the IC centre
    rot = _orient_between(comp, face_pad, face_pad2, pad_pos, pad2_pos)
    ic_reach = _part_reach(ic, ic_rot, ux, uy)        # from the IC origin, outward
    comp_reach = _part_reach(comp, rot, -ux, -uy)     # from the comp origin, inward
    mid_proj = (mid[0] - ic_pos[0]) * ux + (mid[1] - ic_pos[1]) * uy
    push = max(ic_reach - mid_proj, 0.0) + gap + comp_reach
    return (mid[0] + ux * push, mid[1] + uy * push), rot


def _single_pin_seed_pose(a, comp, comp_rot, ic, ic_pos, ic_rot, pad_pos, gap):
    """(centre, rot) the SINGLE-PIN anchor path would seed for ``a`` — the pose a
    declined bridge (SR-890) falls back to.

    Mirrors the pin-local branch of :func:`_apply_relative_anchors` step for step
    (escape normal → optional ``side_hint`` edge → orient-toward → pin-local
    target at the row-packing pass's own ``tight`` mode) so the decline predicate
    cannot measure a pose the fallback then doesn't take. ⚠ ``tight`` here is the
    pass-2 ``c_tuck`` — tight OR the no-gold ``_bare`` tuck — not ``a.tight``:
    with the plain flag the estimate stands the cap off the whole courtyard where
    the real fallback tucks against the bypassed pin's own pad (tps61235 C1:
    1.82 mm estimated vs 1.50 mm achieved — enough to flip the decision).

    The packing pass may still lateral-shift the cap along its edge, so this is
    the *seed*, not the final placement — it is the same seed the fallback itself
    starts from, and the bridged pose it is compared against is a seed too."""
    u = _escape_normal(ic, ic_pos, ic_rot, pad_pos)
    if a.side_hint is not None:
        uh = _hinted_escape_normal(a.side_hint, u, ic, ic_pos, ic_rot, pad_pos)
        if uh is not None:
            u = uh
    rot = (_orient_toward(comp, a.face_pad, u[0], u[1]) if a.orient else comp_rot)
    tuck = a.tight or (a.tuck_bare and a.offset is None
                       and a.role in _TUCK_BARE_ROLES)
    pos = _pin_local_target(ic, ic_pos, ic_rot, comp, rot, pad_pos, a.face_pad,
                            gap, u, ic_pin=a.pin, tight=tuck)
    return pos, rot


def _bridge_loop_metrics(comp, centre, rot, face_pad, face_pad2,
                         pad_pos, pad2_pos):
    """``(span_mm, area_mm2)`` of the decoupling loop ``comp`` closes at pose
    ``(centre, rot)``: the bridge SPAN (pin→pad + pad2→pin2) and the enclosed
    quad AREA (pin → pad → pad2 → pin2), measured exactly the way
    ``grade_recipe_compliance`` measures them so the placer's decision and the
    grader's verdict can't disagree. ``None`` when either pad can't be resolved."""
    w = geom.pad_world_positions(comp, at=centre, rot_deg=rot)
    f, s = w.get(str(face_pad)), w.get(str(face_pad2))
    if f is None or s is None:
        return None
    span = math.dist(pad_pos, f) + math.dist(s, pad2_pos)
    quad = (pad_pos, f, s, pad2_pos)          # same vertex order as the grader
    area = sum(abs((quad[i][0] - quad[0][0]) * (quad[i + 1][1] - quad[0][1])
                   - (quad[i + 1][0] - quad[0][0]) * (quad[i][1] - quad[0][1])) / 2.0
               for i in (1, 2))               # |triangle| fan — never bowtie-cancels
    return span, area


def _between_pins_decline(a, comp, comp_rot, ic, ic_pos, ic_rot, pad_pos,
                          pad2_pos, gap, bridge_pos, bridge_rot):
    """SR-890 — the feasibility check the between-pins bridge never had. Returns a
    human-readable decline note when the bridge must NOT be taken, else ``None``.

    ``_between_pins_pose`` unconditionally builds the bridged pose: pin midpoint,
    pushed perpendicular to the pin-pair axis until the cap clears the anchor IC's
    courtyard. When the cap can actually straddle the pair that push is ~0 and both
    pads land on their pins. When it can't, the same formula stands the cap **off**
    the pins and the "bridge" is a fiction — measured on tps61235 (SR-890): the cap's
    own pads are L = 1.650 mm apart across a D = 1.270 mm pin pair and the midpoint
    lies inside U1's courtyard, so the pose floats 2.83 mm off both pins and every
    loop metric regresses against the plain single-pin anchor (loop area 2.386 vs
    1.063 mm², +124 %; mounting inductance +65 %; span +10 %).

    Two stages, in order — the issue's geometric sketch, then the measurement that
    it turned out to need:

    1. **Straddle available?** ``L <= D`` (the cap's pad span fits inside the pin
       separation) *and* the pin midpoint lies outside the IC courtyard (the cap
       can be centred on the pair without standing off). Then the bridge is a real
       straddle — take it, no measurement needed.
    2. **Otherwise, measure.** The two sketch predicates from SR-890 (``L > D``, and
       midpoint-inside-courtyard) are *necessary but not sufficient*: both hold on
       tps25810 R1 (REF/REF_RTN, L = 1.060 > D = 0.500) and lm2662 C1 (CAP+/CAP−)
       where the bridge nonetheless **wins** big (span 3.25 vs 4.33 mm and 4.61 vs
       6.88 mm against the single-pin seed), because their single-pin alternative
       is worse still. Declining on geometry alone would kill the lever on exactly
       the fixtures it earns its keep on. So compare the bridged pose against the
       single-pin seed it would fall back to, on the grader's own two loop
       quantities, and decline only on a measured regression of BOTH — a cheap
       closed-form comparison of two poses, no search.

    Seam note (SR-890 DoD 1): this is **placer-side** — the compiler still emits the
    ``relative_pin2`` / ``face_pad2`` constraint, the placer accepts it, declines to
    use it when it loses, and reports the decline (the SR-850 ``_resolve_pad_shorts``
    lesson: a silent trade is the actual defect). Compiler-side would have made the
    constraint's presence depend on placement geometry the compiler cannot see —
    the anchor IC's rotation and courtyard are not resolved until the placer runs.
    """
    cl = geom.pad_world_positions(comp, at=(0.0, 0.0), rot_deg=0.0)
    f0, s0 = cl.get(str(a.face_pad)), cl.get(str(a.face_pad2))
    if f0 is None or s0 is None:
        return None                            # can't reason ⇒ leave behaviour as-is
    pad_span = math.dist(f0, s0)                                          # L
    pin_sep = math.dist(pad_pos, pad2_pos)                                # D
    mid = ((pad_pos[0] + pad2_pos[0]) / 2.0, (pad_pos[1] + pad2_pos[1]) / 2.0)
    (icx, icy), (ic_hw, ic_hh) = _part_center_half(ic, ic_rot)   # SR-1901: real box
    mid_inside = (abs(mid[0] - (ic_pos[0] + icx)) <= ic_hw + 1e-9
                  and abs(mid[1] - (ic_pos[1] + icy)) <= ic_hh + 1e-9)
    if pad_span <= pin_sep and not mid_inside:
        return None                            # a genuine straddle — always bridge
    mb = _bridge_loop_metrics(comp, bridge_pos, bridge_rot, a.face_pad,
                              a.face_pad2, pad_pos, pad2_pos)
    alt_pos, alt_rot = _single_pin_seed_pose(a, comp, comp_rot, ic, ic_pos,
                                             ic_rot, pad_pos, gap)
    ms = _bridge_loop_metrics(comp, alt_pos, alt_rot, a.face_pad, a.face_pad2,
                              pad_pos, pad2_pos)
    if mb is None or ms is None:
        return None
    (span_b, area_b), (span_s, area_s) = mb, ms
    if span_b <= span_s + 1e-9 or area_b <= area_s + 1e-9:
        return None                            # still wins (or ties) on a loop term
    why = (f"L={pad_span:.3f} mm > D={pin_sep:.3f} mm" if pad_span > pin_sep
           else "the pin midpoint lies inside the anchor courtyard")
    return (f"DECLINED between_pins for {a.ref} on {a.ic_ref} pins {a.pin}/{a.pin2}: "
            f"the cap cannot straddle the pair ({why}), so the bridged pose stands "
            f"off and loses to the single-pin anchor — span {span_b:.3f} vs "
            f"{span_s:.3f} mm, loop area {area_b:.3f} vs {area_s:.3f} mm²; "
            f"falling back to the single-pin anchor")


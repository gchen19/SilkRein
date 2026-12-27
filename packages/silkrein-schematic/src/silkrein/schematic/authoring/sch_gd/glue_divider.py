"""S2 divider-as-floaters lever (opt-in, default OFF): restack a 2-R series divider drawn as two
separated floaters into a wired vertical R-over-R column, final-frame gated.

Split out of :mod:`glue` (SR-604); re-exported there.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Optional

from ..sch.geometry import pin_outward_unit, pin_world_position
from . import work_bound
from ._util import _lib_id
from .ir import WireSeg
from .pinned_sheet import held

# --- S2: divider-as-floaters → wired vertical R-stack (opt-in, default OFF) --
# A 2-R series divider whose tap net is drawn as two SEPARATED floaters (each leg
# label-connected, no R-over-R stack) reads ERC-clean but the reviewer can't SEE the
# divider (``divider_as_floaters``, SR-182 — the detector exists, this is the fix). The
# lever restacks the two resistors into a vertical R-over-R column, wires the tap (and
# any extra tap node, e.g. an IC feedback pin) as visible copper, and drops the now-
# redundant tap labels. Every restack is FINAL-FRAME gated (serialize→diagnose, accept
# iff ``divider_as_floaters`` strictly drops AND neither the legibility tier nor the
# full boundary lex rises), so a leg that can't be cleanly stacked in place — the
# placement-bound big-IC case — is reverted to a no-op. Default OFF ⇒ byte-identical.

def _pt_near(a, b, t=0.4):
    return abs(a[0] - b[0]) < t and abs(a[1] - b[1]) < t


def _find_floater_dividers(spec, geometry, parts, catalog):
    """Return ``[(ra, pa, rb, pb, tap, extra), …]`` for each 2-R series divider whose
    tap net is realized as separated floaters. Mirrors
    ``boundary_score._detect_divider_floaters``'s predicate exactly, but reads the
    emitted ``geometry.labels`` for the tap-net label count. ``extra`` = the tap net's
    non-resistor ``(ref, pad)`` members (e.g. an IC feedback pin)."""
    from ..sch.boundary_score import _DIVIDER_MAX_NET_NODES, _DIVIDER_MIN_TAP_LABELS
    nets = spec.get("nets", []) or [] if isinstance(spec, dict) else []
    net_nodes: dict[str, list[tuple[str, str]]] = {}
    pins_of_ref: dict[str, set[str]] = {}
    net_of_pin: dict[tuple[str, str], str] = {}
    for net in nets:
        name = net.get("name")
        if not name:
            continue
        nodes: list[tuple[str, str]] = []
        for nd in net.get("nodes", []) or []:
            try:
                r, p = str(nd[0]), str(nd[1])
            except (TypeError, ValueError, IndexError):
                continue
            nodes.append((r, p))
            pins_of_ref.setdefault(r, set()).add(p)
            net_of_pin[(r, p)] = name
        net_nodes[name] = nodes
    label_counts: dict[str, int] = {}
    for lab in geometry.labels:
        label_counts[lab.net] = label_counts.get(lab.net, 0) + 1

    def _is_res(ref: str) -> bool:
        p = parts.get(ref)
        return p is not None and _lib_id(p).endswith(":R")

    out = []
    for name, nodes in sorted(net_nodes.items()):
        if len(nodes) > _DIVIDER_MAX_NET_NODES:
            continue
        rpins = [(r, p) for (r, p) in nodes
                 if _is_res(r) and len(pins_of_ref.get(r, ())) == 2]
        if len(rpins) != 2:
            continue
        (ra, pa), (rb, pb) = sorted(rpins)
        if ra == rb:
            continue
        oa = next((net_of_pin.get((ra, q)) for q in sorted(pins_of_ref[ra]) if q != pa), None)
        ob = next((net_of_pin.get((rb, q)) for q in sorted(pins_of_ref[rb]) if q != pb), None)
        if not oa or not ob or oa == ob or oa == name or ob == name:
            continue
        if label_counts.get(name, 0) < _DIVIDER_MIN_TAP_LABELS:
            continue
        extra = [(r, p) for (r, p) in nodes
                 if not (_is_res(r) and len(pins_of_ref.get(r, ())) == 2)]
        out.append((ra, pa, rb, pb, name, extra))
    return out


def _pad_world_map(part, catalog):
    return {pad: pin_world_position(part, pad, catalog)
            for pad in catalog.pin_numbers(_lib_id(part))}


_KEEP_MIRROR = object()      # sentinel: ``_remap_part_rigid`` leaves the mirror alone


def _remap_part_rigid(geometry, parts, ref, new_at, new_rot, catalog,
                      own_nets: Optional[set[str]] = None,
                      pad_nets: dict | None = None,
                      spec_net_names: set[str] | None = None,
                      new_mirror=_KEEP_MIRROR):
    """Re-pose ``ref`` to ``(new_at, new_rot)`` and drag every wire endpoint / net
    label / power-symbol / no-connect anchored at each OLD pad tip onto the matching
    NEW pad tip. Per-pad (not a single delta) so a rotation change stays consistent.

    NET-GUARDED (SR-103-twin): when ``own_nets`` is supplied, a net-carrying element
    (wire / label / power-symbol) is dragged only if its ``.net`` is one of ``ref``'s
    OWN nets. Dense placement can transiently stack a FOREIGN pin exactly on one of
    ``ref``'s pad tips (the SR-103 case: C7.2/GND landed on R8.1/V5IN); a proximity-only
    drag then KIDNAPS the foreign pin's label/wire onto ``ref``'s new tip, name-fusing
    the foreign net into whatever ``ref`` carries (a short) and leaving the foreign pin
    dangling. The re-pose is precisely what SEPARATES the stacked pins, so the foreign
    element must stay behind on its own pin. ``own_nets=None`` keeps the legacy
    unguarded drag (used by fixture-synthesis test call sites that plant labels
    deliberately). See :func:`_stack_divider_floaters` for the sole production caller,
    which passes ``ref``'s nets from the circuit.

    ⚠**SR-738 — the name test alone SILENTLY DROPS CONNECTIONS.** ``own_nets`` holds
    SPEC net names, but ``WireSeg.net`` carries the TEMPLATE-internal name a Layer-2
    motif assigned (``crystal_load_caps``: the wires read ``XTAL:U1`` while the spec
    nets are ``XTAL1``/``XTAL2``). ``net_name in own_nets`` is then False for the
    part's OWN wires, they are left behind, and the re-posed part detaches: measured
    4 spec nets emitting as 6, with ``U1.5``/``U1.6`` stranded as isolated 1-pin
    groups. ERC is clean and the in-process netlist tier — endpoint-only — cannot
    see it; only a kicad-cli partition compare does.

    ``pad_nets`` (``{pad: spec net}`` for ``ref``) + ``spec_net_names`` enable the
    PER-PAD test that fixes this without giving up the SR-103 guard:

      * the element's ``.net`` IS a spec name  → require it to equal THIS pad's spec
        net. Strict, and exactly what keeps SR-103 working: the stacked foreign
        ``GND`` glyph on an ``V5IN`` pad is rejected by name.
      * the element's ``.net`` is NOT a spec name (⇒ template-internal) → fall back
        to coincidence: it is anchored on this pad tip and no spec net claims that
        string, so it belongs to whatever the pad does.

    Resolving purely by coincidence (``WireNetResolver``) does NOT work here and was
    tried: it unions two stacked pins into ONE component, so in the very SR-103 case
    the guard exists for, "the element's resolved net" and "the pad's resolved net"
    are the same value and the test degenerates. The spec is the tie-breaker.

    Omit ``pad_nets`` ⇒ the legacy name-only test, byte-identical.

    ``new_mirror`` (SR-1537) re-poses the reflection too (``None`` / ``"x"`` /
    ``"y"``) — the lock honouring a hand mirror. Omitted ⇒ the part keeps its
    mirror, byte-identical. The per-pad drag below already follows a mirror,
    since both pad maps come from ``pin_world_position``.
    """
    p = parts[ref]
    old = _pad_world_map(p, catalog)
    extra = {} if new_mirror is _KEEP_MIRROR else {"mirror": new_mirror}
    parts[ref] = replace(p, at_mm=(float(new_at[0]), float(new_at[1])),
                         rotation_deg=float(new_rot), **extra)
    new = _pad_world_map(parts[ref], catalog)
    if ref in geometry.part_poses:
        geometry.part_poses[ref] = (parts[ref].at_mm, float(new_rot))

    def _own(net_name: str) -> bool:
        return own_nets is None or net_name in own_nets

    _spec_names = spec_net_names or set()

    def _own_at(net_name: str, pad: str) -> bool:
        """SR-738 per-pad ownership. Falls back to :func:`_own` when the caller did
        not supply ``pad_nets`` (byte-identical legacy path)."""
        if pad_nets is None:
            return _own(net_name)
        mine = pad_nets.get(str(pad))
        if mine is None:
            return False                      # pad carries no spec net → nothing to drag
        if net_name in _spec_names:
            return net_name == mine           # named element: must be THIS pad's net
        return True                           # template-internal name → belongs to the pad

    # SR-3635: every element is matched against the OLD tips before anything moves.
    # Dragging pad by pad let an element moved onto pad A's new tip be dragged
    # again by pad B whose old tip that is — a part moved along its own pin column
    # by a multiple of the pitch: opamp_inverter's U1 down two pins carried the
    # no-connect of pin 6 onto pin 8 (V+), and the run on pin 6 with it.
    def _dest(xy, net_name):
        for pad, o in old.items():
            if (net_name is None or _own_at(net_name, pad)) and _pt_near(xy, o):
                return new[pad]
        return None

    for w in geometry.wires:
        na, nb = _dest(w.a, w.net), _dest(w.b, w.net)
        if na is not None:
            w.a = na
        if nb is not None:
            w.b = nb
    for lab in geometry.labels:
        n = _dest(lab.at, lab.net)
        if n is not None:
            lab.at = n
    for ps in geometry.power_symbols:
        n = _dest(ps.at, ps.net)
        if n is not None:
            d = (n[0] - ps.at[0], n[1] - ps.at[1])
            ps.at = n
            if ps.sym_at is not None:
                ps.sym_at = (ps.sym_at[0] + d[0], ps.sym_at[1] + d[1])
            ps.stub = [(x + d[0], y + d[1]) for (x, y) in ps.stub]
    # no_connects carry no net so can't be net-guarded; the sole production
    # caller re-poses a divider resistor whose pads are BOTH connected, so a
    # coincident NC would be foreign — but a kidnapped NC is ERC-visible
    # (no_connect_connected on the new tip / pin_not_connected on the foreign
    # pin) and thus caught by the caller's final-frame gate, unlike the
    # label/wire short above. Left unguarded to keep the drag byte-identical.
    for i, nc in enumerate(geometry.no_connects):
        n = _dest(nc, None)
        if n is not None:
            geometry.no_connects[i] = n


def _pose_tap_at(parts, catalog, ref, tap_pad, tap_target, away):
    """Choose ``(at, rot)`` for ``ref`` so its ``tap_pad`` lands on ``tap_target`` and
    its OTHER pad extends farthest along the unit vector ``away``."""
    other = next(q for q in catalog.pin_numbers(_lib_id(parts[ref])) if q != tap_pad)
    best = None
    for rot in (0.0, 90.0, 180.0, 270.0):
        probe = replace(parts[ref], at_mm=(0.0, 0.0), rotation_deg=rot)
        wt = pin_world_position(probe, tap_pad, catalog)
        wo = pin_world_position(probe, other, catalog)
        at = (tap_target[0] - wt[0], tap_target[1] - wt[1])
        ow = (wo[0] + at[0], wo[1] + at[1])
        vec = (ow[0] - tap_target[0], ow[1] - tap_target[1])
        score = vec[0] * away[0] + vec[1] * away[1]
        if best is None or score > best[0]:
            best = (score, at, rot)
    return best[1], best[2]


def _restack_divider(geometry, parts, catalog, ra, pa, rb, pb, tap, extra, gap,
                     own_nets: Optional[set[str]] = None):
    """Keep ``ra`` fixed; stack ``rb`` just beyond ``ra``'s tap pin along that pin's
    OUTWARD axis, wire the two tap pins (+ any extra tap node) together, and drop the
    tap-net labels. The stack grows into the clear space off ``ra``'s tap pin, so the
    connecting wire is short — the placement-bound far-consumer case is caught by the
    caller's final-frame gate, not here.

    ``own_nets`` (``rb``'s own net names) is forwarded to :func:`_remap_part_rigid`
    so the re-pose can't kidnap a foreign label/wire/power-symbol stacked on ``rb``'s
    old pad tips (SR-103-twin). ``None`` keeps the legacy unguarded drag."""
    ta = pin_world_position(parts[ra], pa, catalog)
    outw = pin_outward_unit(parts[ra], pa, catalog)   # ra body → tap-tip direction
    tb_target = (ta[0] + outw[0] * gap, ta[1] + outw[1] * gap)
    at_b, rot_b = _pose_tap_at(parts, catalog, rb, pb, tb_target, outw)
    _remap_part_rigid(geometry, parts, rb, at_b, rot_b, catalog, own_nets=own_nets)
    tb = pin_world_position(parts[rb], pb, catalog)
    geometry.wires.append(WireSeg(a=ta, b=tb, net=tap))
    for (r, pad) in extra:
        if r in parts:
            geometry.wires.append(
                WireSeg(a=pin_world_position(parts[r], pad, catalog), b=ta, net=tap))
    geometry.labels[:] = [l for l in geometry.labels if l.net != tap]


def _stack_divider_floaters(geometry, spec, parts, catalog, circuit,
                            driven_power_nets, diag=None) -> int:
    """Restack every floater divider (see :func:`_find_floater_dividers`) into a wired
    R-over-R column, FINAL-FRAME gated per leg. Returns the number of dividers stacked.

    The gate scores the SERIALIZED frame on the FULL ``diagnose`` lex (invariant #1):
    accept a restack iff ``divider_as_floaters`` strictly drops AND neither the
    legibility tier (``LEGIBILITY_KINDS``) nor the full boundary lex
    ``(lethal, hard, soft, cosmetic)`` rises — so a restack that trades a SOFT floater
    for a HARD/LETHAL wire-through-body (the crowded big-IC case) is reverted to a
    no-op. Mutates ``geometry``/``parts`` in place only on accept; ``legibility_counts``
    returning ``{}`` for a clean emit is indistinguishable from a genuine zero, so the
    gate reads the count off the raw ``diagnose`` violation list."""
    import copy
    import tempfile
    from pathlib import Path

    from .serialize import serialize_to_file
    from .verification import legibility_floor as _LF
    from .verification.corpus_render import diagnose

    pinned = held(parts)                    # #965: the second resistor is what moves
    pairs = [p for p in _find_floater_dividers(spec, geometry, parts, catalog)
             if p[2] not in pinned]
    if not pairs:
        return 0

    def _emit(geo, prts):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "s.kicad_sch"
            serialize_to_file(geo, prts, catalog, out, paper="A4",
                              driven_power_nets=driven_power_nets)
            d = diagnose(out, circuit, ink_overlaps=False)  # SR-1534-SR-1536 emit frame pinned
        c = {}
        for v in d.get("violations", []):
            if v["kind"] in _LF.LEGIBILITY_KINDS:
                c[v["kind"]] = c.get(v["kind"], 0) + 1
        return _LF.tier_lex(c), c.get("divider_as_floaters", 0), tuple(d.get("lex", ()))

    try:
        base_tier, base_div, base_full = _emit(copy.deepcopy(geometry), dict(parts))
    except Exception:
        return 0
    if base_div == 0:
        return 0

    n = 0
    for (ra, pa, rb, pb, tap, extra) in work_bound.within("divider_restack", pairs):
        # rb's OWN nets (authoritative, from the circuit) — net-guards the re-pose
        # drag against kidnapping a foreign label/wire stacked on rb's old tips
        # (SR-103-twin). Mirrors legibility_refine's SR-103 cap_nets guard.
        rb_nets = {net.name for net in circuit.nets
                   if any(r == rb for (r, _pad) in net.nodes)}
        chosen = None
        for gap in (2.54, 3.81, 5.08):
            geo2 = copy.deepcopy(geometry)
            prts2 = dict(parts)
            try:
                _restack_divider(geo2, prts2, catalog, ra, pa, rb, pb, tap, extra,
                                 gap, own_nets=rb_nets)
                t, dv, full = _emit(geo2, prts2)
            except Exception:
                continue
            if dv < base_div and t <= base_tier and full <= base_full:
                chosen = (geo2, prts2, t, dv, full)
                break
        if chosen is None:
            if diag is not None:
                diag.record(component="stack_divider_floaters", subject=f"{ra}/{rb}",
                            decision="reverted", rule="divider_stack_guard",
                            rationale=f"no clean R-stack for tap '{tap}' "
                                      f"(base full lex {base_full}); placement-bound")
            continue
        geo2, prts2, t, dv, full = chosen
        geometry.wires[:] = geo2.wires
        geometry.labels[:] = geo2.labels
        geometry.power_symbols[:] = geo2.power_symbols
        geometry.no_connects[:] = geo2.no_connects
        geometry.part_poses.clear()
        geometry.part_poses.update(geo2.part_poses)
        parts.clear()
        parts.update(prts2)
        base_tier, base_div, base_full = t, dv, full
        n += 1
        if diag is not None:
            diag.record(component="stack_divider_floaters", subject=f"{ra}/{rb}",
                        decision="stacked", rule="divider_floaters_to_stack",
                        rationale=f"tap '{tap}' wired R-over-R; divider_as_floaters "
                                  f"-> {dv}, full lex -> {full}")
    return n

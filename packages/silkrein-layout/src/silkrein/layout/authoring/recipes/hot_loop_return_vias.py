"""Return vias, sense vias, and via-in-pad fan-out.

Split out of :mod:`hot_loop` (SR-1685); re-exported there.
"""
from __future__ import annotations

from pathlib import Path

from silkrein.route.autorouter.dsn_si import FixedVia

from .hot_loop_drc import (
    _drop_vias_already_on_board,
    _guard_candidate_vias,
)
from .hot_loop_escape import (
    _ground_via_ring,
)
from .hot_loop_thermal import (
    thermal_via_pitch_mm,
)
from .hot_loop_wiring import (
    _ref_ground_pad,
)


def generate_return_vias(
    bound,
    circuit,
    pcb_path: "str | Path",
    *,
    cli=None,
    via_size_mm: float = 0.6,
    via_drill_mm: float = 0.3,
    pitch_mm: float | None = None,
    wire_type: str = "fix",
    declined: list | None = None,
) -> "list[FixedVia]":
    """GND return via(s) at each ``gnd_stitch`` companion's ground pad.

    ``pitch_mm`` ``None`` (SR-1255) ⇒ the ring pitch the board's fab allows
    (``thermal_via_pitch_mm``: drill + hole-to-hole, JLC 0.8 mm). The old 0.6 mm
    ring left a 0.3 mm drill gap — a fab reject the project file never checked.

    Returns a :class:`FixedVia` list (for ``autoroute(fixed_vias=…, stamp_fixed=True)``
    or :func:`...autorouter.fixed_wiring.stamp_fixed_wiring`). The via lands on the
    companion's ground pad, so it connects that pad straight down to the recipe's
    GND plane — minimising the cap→plane return path (the D6 ``cap_to_via`` term).

    **Phase 17 E4 — multi-via returns.** A companion with ``gnd_stitch_vias > 1``
    (the datasheet's "via'd down through MULTIPLE vias to an all-ground internal
    layer") gets an array: the pad centre plus a hole-clearance-safe ring, packed
    up to the requested count. Parallel barrels lower the mounting-loop inductance
    and spread the return current. The array needs the DRC oracle (``cli``) to keep
    only the offsets that fit the cap's neighbourhood; **without** ``cli`` a
    multi-via request degrades to the single centre via (so the no-oracle path
    stays clean + byte-identical for the all-``gnd_stitch_vias==1`` default).

    When ``cli`` is given each via is DRC-checked and any that introduces a
    clearance/short violation is dropped, then each cap is capped at its requested
    count (centre-first).

    **No oracle is not no guard (SR-3424).** A via on the cap's own ground pad is
    not clean by construction: the 0.6 mm ring overhangs a small pad toward the
    cap's OTHER pad — 0.11 mm of laminate left on an 0201, 0.0 mm on an 01005.
    The geometric pad guard needs only the board file, so it runs with or without
    ``cli`` (:func:`_guarded_return_vias`). A refused via is never shrunk: the
    cap takes its next candidate if it has one (an array's ring), else goes
    without, and ``declined`` receives one record per refusal (the companion
    ``ref``, net, position, reason, the pads in the way and the gap to each).
    Where nothing is refused the result is the unguarded one, position for
    position."""
    from silkrein.analysis.analysis.pdn import _parse_pads as _pp
    from silkrein.core import sexpr as _sexpr

    pads = _pp(_sexpr.load(pcb_path))
    # per-cap candidate ledger: ref -> (net, [positions in priority order], want)
    ledger: list[tuple[str, str, list[tuple[float, float]], int]] = []
    seen: set[str] = set()
    for bc in bound.companions:
        if not bc.gnd_stitch or bc.ref in seen:
            continue
        g = _ref_ground_pad(circuit, bc.ref, bc.net)   # (gnd_pad_num, gnd_net)
        if not g:
            continue
        gpad = pads.get((bc.ref, g[0]))
        if gpad is None:
            continue
        seen.add(bc.ref)
        want = max(1, getattr(bc, "gnd_stitch_vias", 1))
        if want == 1 or cli is None:
            # single via (or no DRC oracle to vet an array → centre only)
            ledger.append((bc.ref, g[1], [gpad.world_at], 1))
        else:
            if pitch_mm is None:
                pitch_mm = thermal_via_pitch_mm(getattr(circuit, "board", None),
                                                via_size_mm=via_size_mm, via_drill_mm=via_drill_mm)
            positions = _ground_via_ring(gpad.world_at, want, pitch_mm)
            ledger.append((bc.ref, g[1], positions, want))

    vias = _guarded_return_vias(
        ledger, pcb_path, cli, via_size_mm=via_size_mm, via_drill_mm=via_drill_mm,
        wire_type=wire_type, declined=declined)
    return _drop_vias_already_on_board(vias, pcb_path)


def _guarded_return_vias(ledger, pcb_path, cli, *, via_size_mm, via_drill_mm,
                         wire_type, declined=None) -> list[FixedVia]:
    """Every cap's candidates through the via guard, then each cap capped at its
    requested count, in candidate order (SR-3424).

    ``ledger`` is ``(ref, net, [positions in priority order], want)`` per cap.
    One guard call covers all of them — the geometric pad guard always, KiCad's
    DRC as well when ``cli`` is given (one probe, so candidates are judged
    against each other too). A cap whose candidate is refused takes its next
    one; a refusal met before the cap filled is copied into ``declined`` with
    the cap's ``ref``. A candidate past the cap's count was never going to be
    placed, so it is not reported."""
    def key(p):
        # by way of the 4 decimals a refusal is recorded with, so both round alike (#904)
        return (round(round(p[0], 4), 3), round(round(p[1], 4), 3))

    pool = [FixedVia(net=net, at_mm=p, wire_type=wire_type)
            for _ref, net, positions, _want in ledger for p in positions]
    if not pool:
        return []
    refused: list[dict] = []
    kept = {key(v.at_mm) for v in _guard_candidate_vias(
        pcb_path, pool, cli, via_size_mm=via_size_mm, via_drill_mm=via_drill_mm,
        declined=refused)}
    why = {key(r["at_mm"]): r for r in refused}
    vias: list[FixedVia] = []
    for ref, net, positions, want in ledger:
        n = 0
        for p in positions:
            if n >= want:
                break
            if key(p) in kept:
                vias.append(FixedVia(net=net, at_mm=p, wire_type=wire_type))
                n += 1
            elif declined is not None:
                # a refusal the guard gave no record for is still reported
                declined.append({"ref": ref, **why.get(key(p), {
                    "net": net, "at_mm": [round(p[0], 4), round(p[1], 4)],
                    "via_size_mm": via_size_mm, "reason": "guard"})})
    return vias


def generate_sense_vias(
    bound,
    circuit,
    pcb_path: "str | Path",
    *,
    sense_role: str = "VOUT",
    cli=None,
    via_size_mm: float = 0.6,
    via_drill_mm: float = 0.3,
    wire_type: str = "fix",
    declined: list | None = None,
) -> "list[FixedVia]":
    """A Kelvin via at the IC's output-SENSE pad, dropping it straight down to the
    output (``sense_role``) plane.

    The datasheet's "the OUT pin should be connected to the output capacitor and
    this trace should be routed away from the main power path between the inductor
    and COUT" is a *star/Kelvin* rule: the sense pin must tap the quiet output node
    (the poured plane) WITHOUT sharing the high-current inductor→COUT trace. Left
    to the router the OUT pin's plane via lands wherever FR drops it — geometry
    usually keeps it on the IC side, but it isn't guaranteed. Stamping a fixed via
    AT the sense pad makes the Kelvin tap deterministic: OUT → via → output plane,
    at the pin, so the sense current never flows through the power leg. The IC's
    own pad is same-net, but that does not make the via clean (SR-3419): on a
    fine-pitch row the ring overhangs the pad onto its neighbours. So the via is
    kept only if its ring clears every other net's pad by the board clearance
    (geometric, no oracle needed) and, with ``cli``, passes DRC; otherwise it is
    dropped (degrades to the router's connection) and recorded in ``declined``.

    Returns a :class:`FixedVia` list (empty when the recipe has no ``sense_role``
    net, the IC has no pad on it, or — caller-gated — no output plane is poured)."""
    from silkrein.analysis.analysis.pdn import _parse_pads as _pp
    from silkrein.core import sexpr as _sexpr

    out_net = bound.net_for_role.get(sense_role)
    if not out_net:
        return []
    pads = _pp(_sexpr.load(pcb_path))
    ic_pad = None
    for n in circuit.nets:
        if n.name != out_net:
            continue
        for (r, p) in n.nodes:
            if r == bound.ic_ref:
                ic_pad = pads.get((r, str(p)))
                break
    if ic_pad is None:
        return []
    vias = [FixedVia(net=out_net, at_mm=ic_pad.world_at, wire_type=wire_type)]
    # SR-3419: the pad guard runs with or without the oracle — see the docstring.
    return _guard_candidate_vias(
        pcb_path, vias, cli, via_size_mm=via_size_mm, via_drill_mm=via_drill_mm,
        declined=declined)


def generate_via_in_pad_fanout(
    bound,
    circuit,
    pcb_path: "str | Path",
    *,
    cli=None,
    nets: "set | None" = None,
    via_od_mm: float = 0.3,
    via_drill_mm: float = 0.15,
    floor_od_mm: float = 0.25,
    floor_drill_mm: float = 0.15,
    wire_type: str = "fix",
    declined: list | None = None,
) -> "tuple[list[FixedVia], float, float]":
    """Via-IN-PAD escape for the IC's fine-pitch pads.

    The multi-rail/dense-IC residual is *fine-pitch escape*: a pin can't trace out
    of the boxed pad ring, and a beside-the-pad (dogbone) via shorts the neighbour
    at ≤0.5 mm pitch. The fix is a through via centred **inside** the pad, sized so
    its annular copper never overhangs into a neighbour's clearance — it lives in
    the pad's own copper (same net). It drops the pin straight off the F.Cu ring:
    a pad on a poured plane connects to that plane mid-via (done, no surface route
    needed); a signal pad reaches B.Cu, where FR routes it on the open back side
    instead of the hopeless top-side ring.

    ``nets`` restricts to these net names (e.g. the poured planes, for a purely
    deterministic plane escape); ``None`` = every IC pad on a real net (full
    fanout). One padstack is sized to the IC's SMALLEST pad (``min dim − margin``,
    clamped to the fab floor) so a single via fits the whole uniform-pitch ring;
    if even the floor doesn't fit, returns no vias. Returns
    ``(vias, via_od_mm, via_drill_mm)`` so the caller stamps at the fitted size.
    Guarded with or without a ``cli`` oracle (#92): every candidate goes through
    :func:`_guard_candidate_vias` — the geometric pad guard (a via whose ring
    touches or crowds a neighbour's copper, or sits too near a pad's hole) runs
    even when ``cli`` is ``None``, and ``declined`` receives one record per
    refusal."""
    from silkrein.analysis.analysis.pdn import _parse_pads as _pp
    from silkrein.core import sexpr as _sexpr

    ic = bound.ic_ref
    part = next((p for p in circuit.parts if p.ref == ic), None)
    if part is None:
        return [], via_od_mm, via_drill_mm
    # A single small via-in-pad padstack, clamped to the fab floor. The via is
    # CENTRED on each pad; it need not fit wholly inside the pad — the DRC filter
    # drops only the pads where the annulus actually overhangs into a neighbour's
    # clearance (per-pad), so a uniform size escapes every pad that has room.
    od = max(floor_od_mm, via_od_mm)
    drill = max(floor_drill_mm, min(via_drill_mm, od - 0.1))

    pads = _pp(_sexpr.load(pcb_path))
    want = set(nets) if nets is not None else None
    vias: list[FixedVia] = []
    for n in circuit.nets:
        if want is not None and n.name not in want:
            continue
        for (r, p) in n.nodes:
            if r != ic:
                continue
            pad = pads.get((r, str(p)))
            if pad is not None:
                vias.append(FixedVia(net=n.name, at_mm=pad.world_at, wire_type=wire_type))
    if vias:
        vias = _guard_candidate_vias(
            pcb_path, vias, cli, via_size_mm=od, via_drill_mm=drill,
            declined=declined)
    return vias, od, drill

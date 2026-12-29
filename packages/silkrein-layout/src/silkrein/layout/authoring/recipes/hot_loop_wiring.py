"""Hot-loop fixed wiring, and the Phase 17 E1 DRC-oracle partial-pin escape.

Split out of :mod:`hot_loop` (SR-1685); re-exported there.
"""
from __future__ import annotations

from pathlib import Path

from silkrein.analysis.analysis.pdn import _parse_pads
from silkrein.core import sexpr
from silkrein.core.drc import stage_design_rules
from silkrein.route.autorouter.dsn_si import FixedVia, FixedWire

from .hot_loop_drc import (
    _guard_candidate_vias,
    _probe_drc_report,
)
from .schema import GROUND_ROLE_ALIASES


def _ref_pad_on_net(circuit, net_name: str, ref: str):
    """The pad number of ``ref`` that connects to ``net_name`` (first match)."""
    for n in circuit.nets:
        if n.name == net_name:
            for (r, pad) in n.nodes:
                if r == ref:
                    return str(pad)
    return None


def _ref_ground_pad(circuit, ref: str, exclude_net: str):
    """``(pad_number, ground_net_name)`` for ``ref``'s ground terminal — its pad
    on a ground-named net other than ``exclude_net`` (the decap's return pad)."""
    for n in circuit.nets:
        if n.name == exclude_net:
            continue
        bare = n.name.rsplit("/", 1)[-1].upper()
        if bare in GROUND_ROLE_ALIASES:
            for (r, pad) in n.nodes:
                if r == ref:
                    return str(pad), n.name
    return None


def generate_hot_loop_wiring(
    bound,
    circuit,
    pcb_path: "str | Path",
    *,
    layer: str = "F.Cu",
    width_mm: float = 0.5,
    add_return_vias: bool = True,
    wire_type: str = "fix",
    cli=None,
    via_size_mm: float = 0.6,
    via_drill_mm: float = 0.3,
    declined: list | None = None,
) -> "tuple[list[FixedWire], list[FixedVia]]":
    """Fixed hot-loop wiring for ``bound`` against the emitted ``pcb_path``.

    Returns ``(wires, vias)``: one :class:`FixedWire` per companion on a hot-loop
    net (companion pad → IC pad on that net) and, when ``add_return_vias``, one
    :class:`FixedVia` at each ``gnd_stitch`` companion's ground pad. ``wire_type``
    is the Freerouting ``FixedState`` token (``fix`` / ``protect`` /
    ``shove_fixed``). Empty hot loop ⇒ empty lists.

    Return vias go through :func:`_guard_candidate_vias` (#92) — the pad guard
    runs with or without a ``cli`` oracle, and each refused via is appended to
    ``declined`` when the caller passes a list.
    """
    pads = _parse_pads(sexpr.load(pcb_path))
    hot = set(bound.hot_loop_nets)
    wires: list[FixedWire] = []
    vias: list[FixedVia] = []
    seen_wire: set[tuple[str, str]] = set()  # (ref, net) — a part on a net is one trace
    seen_via: set[str] = set()               # ref — a decap returns through one via
    for bc in bound.companions:
        if bc.net not in hot or bc.ic_pin is None:
            continue
        if (bc.ref, bc.net) in seen_wire:     # same part can appear under >1 role
            continue
        ic_pad = pads.get((bc.ic_ref, str(bc.ic_pin)))
        comp_pad_num = _ref_pad_on_net(circuit, bc.net, bc.ref)
        comp_pad = pads.get((bc.ref, comp_pad_num)) if comp_pad_num else None
        if ic_pad is None or comp_pad is None:
            continue
        seen_wire.add((bc.ref, bc.net))
        wires.append(FixedWire(
            net=bc.net, layer=layer, width_mm=width_mm,
            points=[comp_pad.world_at, ic_pad.world_at], wire_type=wire_type))
        if add_return_vias and bc.gnd_stitch and bc.ref not in seen_via:
            g = _ref_ground_pad(circuit, bc.ref, bc.net)
            if g:
                gpad = pads.get((bc.ref, g[0]))
                if gpad:
                    seen_via.add(bc.ref)
                    vias.append(FixedVia(
                        net=g[1], at_mm=gpad.world_at, wire_type=wire_type))
    if vias:
        vias = _guard_candidate_vias(
            pcb_path, vias, cli, via_size_mm=via_size_mm,
            via_drill_mm=via_drill_mm, declined=declined)
    return wires, vias


# --- Phase 17 E1: DRC-oracle partial-pin escape ----------------------------
#
# The V1 straight cap→pin trace shorts on dense parts (it crosses the IC's other
# pads / sibling decaps). E1's fix is the *partial-pin hybrid*: pin only the
# obstacle-clear prefix of each cap→pin run as ``(type fix)`` and let Freerouting
# complete the short pin-entry stub it routes cleanly. Rather than recompute pad
# obstacle geometry ourselves — the footprint pad-rotation convention is a
# minefield (CLAUDE.md, the SOIC 90/270 lesson; the E2 orientation lever makes a
# companion's pads non-trivial to place by hand) — we use **KiCad DRC as the
# obstacle oracle**: lay the full hot loop, stamp it, DRC, and pull back each
# hot-loop wire whose track has a clearance/short error until the stamped hot
# loop is DRC-clean (or a wire falls below ``min_len_mm`` → drop it, the router
# routes that one in full). Correct-by-construction, no pad-geometry guesswork.

# ``items_not_allowed`` is the keepout-rule violation: a recipe's switcher keep-out
# (e.g. the TPS61235 ``ko_L1_VOUT`` barring VOUT tracks inside the SW quiet zone) is
# a real obstacle the escape trace must respect, so the DRC oracle truncates the
# hot loop back out of any keep-out it would otherwise tunnel through.
_HOT_LOOP_VIOLATIONS = frozenset(
    {"clearance", "shorting_items", "solder_mask_bridge", "track_dangling",
     "items_not_allowed"})


def _hot_loop_pin_targets(bound, circuit, pads):
    """``(ref, cap_world, pin_world, net)`` per unique hot-loop companion."""
    hot = set(bound.hot_loop_nets)
    out: list[tuple] = []
    seen: set[tuple[str, str]] = set()
    for bc in bound.companions:
        if bc.net not in hot or bc.ic_pin is None or (bc.ref, bc.net) in seen:
            continue
        ic_pad = pads.get((bc.ic_ref, str(bc.ic_pin)))
        comp_num = _ref_pad_on_net(circuit, bc.net, bc.ref)
        comp_pad = pads.get((bc.ref, comp_num)) if comp_num else None
        if ic_pad and comp_pad:
            seen.add((bc.ref, bc.net))
            out.append((bc.ref, comp_pad.world_at, ic_pad.world_at, bc.net))
    return out


def generate_hot_loop_escape_wiring(
    bound,
    circuit,
    pcb_path: "str | Path",
    *,
    cli=None,
    layer: str = "F.Cu",
    width_mm: float = 0.3,
    step_mm: float = 0.4,
    min_len_mm: float = 0.4,
    max_iter: int = 32,
    wire_type: str = "fix",
) -> "tuple[list[FixedWire], list[FixedVia]]":
    """DRC-oracle partial-pin hot-loop wiring (the E1 force path).

    For each companion on a hot-loop net, lays a fixed trace from the companion's
    pad toward the IC pad, **truncated to the longest prefix that stamps
    DRC-clean** (KiCad is the obstacle oracle — see the module note). A wire that
    can't keep ``min_len_mm`` of clear length (e.g. a cap whose own ground pad
    sits across the path to the pin, so no prefix is clear) is dropped — the
    router routes that connection in full. Returns ``(wires, [])`` — it pins only
    the F.Cu cap→pin run; for the GND return-via-down at each cap use
    :func:`generate_return_vias` (kept separate so the force path can compose
    ``fixed_wires=`` + ``fixed_vias=`` independently).

    Requires a working ``kicad-cli`` (a ``cli.KiCadCli`` is built if ``cli`` is
    None) and runs several DRC passes — a force-path generator, not an inner-loop
    call. Empty hot loop ⇒ empty lists.
    """
    import math
    import shutil
    import tempfile

    from silkrein.analysis.analysis.pdn import _parse_pads as _pp
    from silkrein.core import sexpr as _sexpr
    from silkrein.core.cli import KiCadCli
    from silkrein.route.autorouter.fixed_wiring import stamp_fixed_wiring_file

    pcb_path = Path(pcb_path)
    cli = cli or KiCadCli()
    targets = _hot_loop_pin_targets(bound, circuit, _pp(_sexpr.load(pcb_path)))
    if not targets:
        return [], []

    # escape length (mm from the cap toward the pin) per companion; start at full.
    full = {ref: math.hypot(pin[0] - cap[0], pin[1] - cap[1])
            for ref, cap, pin, _net in targets}
    esc_len = dict(full)

    def _wire(ref, cap, pin, net):
        L = esc_len[ref]
        seg = full[ref]
        if seg < 1e-6 or L <= 0:
            return None
        t = min(1.0, L / seg)
        end = (cap[0] + t * (pin[0] - cap[0]), cap[1] + t * (pin[1] - cap[1]))
        return FixedWire(net=net, layer=layer, width_mm=width_mm,
                         points=[cap, end], wire_type=wire_type)

    with tempfile.TemporaryDirectory(prefix="kicad_mcp_e1_") as td:
        probe = Path(td) / "probe.kicad_pcb"
        for _ in range(max_iter):
            active = [(ref, cap, pin, net, _wire(ref, cap, pin, net))
                      for ref, cap, pin, net in targets]
            wires = [w for *_r, w in active if w is not None]
            shutil.copy(pcb_path, probe)
            # SR-1202: .kicad_pro + .kicad_dru travel with the probe, so DRC reads
            # the board's netclasses and enforces its switcher keep-outs.
            stage_design_rules(probe, rules_from=pcb_path)
            stamp_fixed_wiring_file(probe, wires, [])
            rep = _probe_drc_report(probe, cli)
            if rep is None:
                return [], []
            hot_errs = [v for v in rep.get("violations", [])
                        if v.get("severity") == "error"
                        and v.get("type") in _HOT_LOOP_VIOLATIONS]
            # attribute each error to the wire whose cap-start its track touches
            offenders: set[str] = set()
            for v in hot_errs:
                for itm in v.get("items", []):
                    pos = itm.get("pos") or {}
                    for ref, cap, pin, net, w in active:
                        if (w is not None
                                and abs(pos.get("x", 9e9) - cap[0]) < 1e-2
                                and abs(pos.get("y", 9e9) - cap[1]) < 1e-2):
                            offenders.add(ref)
            if not hot_errs:
                return wires, []
            # pull back the offenders (or, if none attributed, every pinned wire)
            pull = offenders or {ref for ref in esc_len if esc_len[ref] > 0}
            for ref in pull:
                esc_len[ref] = max(0.0, esc_len[ref] - step_mm)
                # a wire pulled below the minimum can't be pinned clear (its
                # violation is intrinsic to the start) — drop it, FR routes it.
                if esc_len[ref] < min_len_mm:
                    esc_len[ref] = 0.0
    # Iteration budget exhausted, or a probe KiCad could not check: drop every wire
    # that's still pinned so the result is guaranteed DRC-clean on the hot loop (FR
    # routes those in full) — never return geometry that still shorts.
    return [], []

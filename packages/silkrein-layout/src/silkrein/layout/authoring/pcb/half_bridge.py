"""Discrete half-bridge (external power-stage) recognition for the board placer.

A synchronous-buck *controller* (TPS59124, …) drives an EXTERNAL power stage per
rail: a high-side FET, a low-side FET, an input cap, and an inductor wired into a
commutation loop the controller never sees on its own pins. The recipe binder
anchors only the controller's on-pin companions (boot cap, FB divider, …); the
FETs are 3-pad parts on their own switch-node nets, so they bind to nothing and
fall into the placer's far "leftover" column. The result is a huge high-di/dt
commutation loop (Cin → HS drain → SW → LS source → PGND → Cin) and the worst
route in the no-gold gallery.

This module recognizes that half-bridge *structurally from the netlist* so the
placer can pull each rail's {HS-FET, LS-FET, input cap, inductor} into a tight
loop at the controller's gate-drive / SW pins for that rail.

Recognition is purely connectivity-driven and self-gating: a part is a half-
bridge FET only if it has the HS/LS topology below. A converter with an
INTEGRATED power stage (bq25622, lmr33630, every gold) has no discrete FET on a
switch node, so :func:`recognize_half_bridges` returns ``[]`` and the placer pass
is a no-op — the gold corpus stays byte-identical.

Topology (per rail), discovered from the controller's switch-node net:

* **switch net (SW)** — a net carrying the controller's switch pin (the recipe's
  ``SW``/``LL`` pin) plus ≥1 FET. Both FET drains/sources and the inductor sit
  here.
* **high-side FET** — a FET on SW whose *other* power pin (not the gate, not SW)
  ties to a non-ground INPUT net (VIN). Its gate net is a 2-node signal net to
  the controller (DRVH).
* **low-side FET** — a FET on SW whose *other* power pin ties to the rail's power
  ground (PGND — the net that also lands on the controller's PGND pin, or a
  literal ground net). Its gate net is the controller's DRVL.
* **input cap** — a cap on the HS-FET's input (drain) net.
* **inductor** — the L on SW.

The FET pin model is footprint-agnostic: we read each FET's pad→net map from the
circuit and classify by the *net* each pad lands on, never by pad number.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class HalfBridge:
    """One recognized discrete half-bridge (one converter rail).

    All refs are concrete circuit refs; ``sw_net`` / ``in_net`` / ``pgnd_net`` are
    the recognized net names. ``ctrl_sw_pin`` is the controller pad on the switch
    node — the anchor the placer pulls the loop toward.
    """
    ctrl_ref: str
    sw_net: str
    ctrl_sw_pin: Optional[str]
    hs_fet: str
    ls_fet: str
    in_net: str
    pgnd_net: Optional[str]
    input_cap: Optional[str]
    inductor: Optional[str]
    # gate-drive pins on the controller (for the placer's near-pin anchoring)
    drvh_pin: Optional[str] = None
    drvl_pin: Optional[str] = None

    def members(self) -> list[str]:
        """Every placed member of the loop (FETs, input cap, inductor)."""
        out = [self.hs_fet, self.ls_fet]
        if self.input_cap:
            out.append(self.input_cap)
        if self.inductor:
            out.append(self.inductor)
        return out


_GROUND_NAMES = {"GND", "PGND", "AGND", "VSS", "DGND", "GNDA", "GNDD", "GROUND"}

# Gate-drive net-name conventions: a controller's HS/LS gate output. Used only to
# break the topological tie between a FET's gate net and its power-ground return
# (in the minimal fixture both are 2-node FET↔controller nets — see _classify_fet).
_GATE_HINTS = ("DRVH", "DRVL", "HDRV", "LDRV", "GATEH", "GATEL", "GH", "GL", "DRV")


def _is_ground_name(net: str) -> bool:
    bare = str(net).rsplit("/", 1)[-1].upper()
    # strip a trailing rail index (PGND1, GND2) before matching the ground stem
    stem = bare.rstrip("0123456789")
    return (bare in _GROUND_NAMES or stem in _GROUND_NAMES
            or stem.endswith("GND") or stem.startswith("GND"))


def _looks_like_gate(net: str) -> bool:
    bare = str(net).rsplit("/", 1)[-1].upper()
    return any(h in bare for h in _GATE_HINTS)


def _fet_ref(ref: str) -> bool:
    return ref.upper().startswith("Q")


def _cap_ref(ref: str) -> bool:
    return ref.upper().startswith("C")


def _ind_ref(ref: str) -> bool:
    return ref.upper().startswith("L")


def recognize_half_bridges(nets, ic_refs: set[str]) -> list[HalfBridge]:
    """Recognize discrete half-bridges driven by any controller in ``ic_refs``.

    ``nets`` is the circuit's net list (each with ``.name`` + ``.nodes`` of
    ``(ref, pad)``). ``ic_refs`` is the set of recipe-anchored ICs (the controller
    candidates). Returns one :class:`HalfBridge` per recognized rail (sorted by
    switch-net name, deterministic). Empty when no discrete half-bridge exists —
    the integrated-converter / no-recipe case — so the caller no-ops.
    """
    if not ic_refs:
        return []

    # net name -> [(ref, pad)], and (ref, pad) -> net name
    nodes_of: dict[str, list[tuple[str, str]]] = {}
    net_of_pad: dict[tuple[str, str], str] = {}
    pads_of_ref: dict[str, list[tuple[str, str]]] = {}
    for net in nets or ():
        for (ref, pad) in net.nodes:
            nodes_of.setdefault(net.name, []).append((ref, str(pad)))
            net_of_pad[(ref, str(pad))] = net.name
            pads_of_ref.setdefault(ref, []).append((str(pad), net.name))

    bridges: list[HalfBridge] = []
    seen_fets: set[str] = set()

    # Candidate switch nets: a net with a controller pin AND ≥1 FET pin.
    for sw_net in sorted(nodes_of):
        members = nodes_of[sw_net]
        ctrl = next((r for (r, _p) in members if r in ic_refs), None)
        if ctrl is None:
            continue
        fets = sorted({r for (r, _p) in members if _fet_ref(r)})
        if len(fets) < 2:
            continue   # need at least an HS+LS pair to be a half-bridge

        ctrl_sw_pin = next((p for (r, p) in members if r == ctrl), None)

        # Classify each FET on this switch net by the net its OTHER power pin
        # (not the gate, not SW) lands on.
        hs = ls = None
        in_net = pgnd_net = None
        drvh_pin = drvl_pin = None
        for q in fets:
            if q in seen_fets:
                continue
            other = _classify_fet(q, sw_net, ctrl, pads_of_ref, nodes_of)
            if other is None:
                continue
            role, power_net, gate_net = other
            ctrl_gate_pin = next(
                (p for (r, p) in nodes_of.get(gate_net, ()) if r == ctrl),
                None) if gate_net else None
            if role == "hs" and hs is None:
                hs, in_net, drvh_pin = q, power_net, ctrl_gate_pin
            elif role == "ls" and ls is None:
                ls, pgnd_net, drvl_pin = q, power_net, ctrl_gate_pin

        if hs is None or ls is None or in_net is None:
            continue

        input_cap = next(
            (r for (r, _p) in nodes_of.get(in_net, ()) if _cap_ref(r)), None)
        inductor = next(
            (r for (r, _p) in members if _ind_ref(r)), None)

        seen_fets.update((hs, ls))
        bridges.append(HalfBridge(
            ctrl_ref=ctrl, sw_net=sw_net, ctrl_sw_pin=ctrl_sw_pin,
            hs_fet=hs, ls_fet=ls, in_net=in_net, pgnd_net=pgnd_net,
            input_cap=input_cap, inductor=inductor,
            drvh_pin=drvh_pin, drvl_pin=drvl_pin))
    return bridges


def inductor_sw_anchors(nets, ic_refs: set[str]) -> dict:
    """``inductor_ref → (fet_ref, sw_net)`` for every recognized EXTERNAL half-bridge.

    On an external-FET controller the inductor belongs at the FET pair's SW node, not
    the controller's SW/sense pin — so a grader/objective should anchor the inductor's
    proximity to the FET's switch-node pad (``fet_ref`` on ``sw_net``), where it
    physically sits, instead of the far controller pin. Empty on integrated converters
    (no recognized bridge) ⇒ the gold corpus is graded byte-identically."""
    out: dict = {}
    for b in recognize_half_bridges(nets, ic_refs):
        if b.inductor and b.hs_fet:
            out[b.inductor] = (b.hs_fet, b.sw_net)
    return out


def _classify_fet(q, sw_net, ctrl, pads_of_ref, nodes_of):
    """Classify FET ``q`` (on ``sw_net``) as high-side or low-side.

    Returns ``(role, power_net, gate_net)`` where ``role`` is ``"hs"`` / ``"ls"``,
    ``power_net`` is the FET's non-switch input/return net, and ``gate_net`` is the
    2-node controller-gate net — or ``None`` if the FET doesn't fit the topology.

    The gate net is identified as a small (≤2-node) net the FET shares with the
    controller; the remaining non-switch pin is the power pin. A HS-FET's power
    pin lands on a non-ground INPUT net; an LS-FET's lands on the rail's power
    ground (a ground-named net, or one carrying the controller's PGND pin).
    """
    pads = pads_of_ref.get(q, [])
    # Non-switch nets this FET touches, tagged with (on_controller, n_nodes).
    others: list[tuple[str, bool, int]] = []
    for (_pad, net) in pads:
        if net == sw_net:
            continue
        members = nodes_of.get(net, [])
        on_ctrl = any(r == ctrl for (r, _p) in members)
        n_nodes = len({(r, p) for (r, p) in members})
        others.append((net, on_ctrl, n_nodes))
    if not others:
        return None

    # Gate net: prefer the controller-touching net that NAMES a gate drive
    # (DRVH/DRVL/…); else a 2-node controller net that is neither ground- nor
    # input-power-named (so PGND isn't mistaken for the gate).
    gate_net = next((n for (n, oc, _nn) in others if oc and _looks_like_gate(n)),
                    None)
    if gate_net is None:
        gate_net = next(
            (n for (n, oc, nn) in others
             if oc and nn <= 2 and not _is_ground_name(n)
             and not _looks_like_gate(n)), None)
    # Power pin: the remaining non-gate net (the FET's input drain or return).
    power_net = next((n for (n, _oc, _nn) in others if n != gate_net), None)
    if power_net is None:
        return None
    if _is_ground_name(power_net):
        return ("ls", power_net, gate_net)
    # A net that also carries the controller's power-ground pin is the LS return
    # (the TPS59124 PGNDx trap: own net, not merged GND, but on the controller).
    if any(r == ctrl for (r, _p) in nodes_of.get(power_net, [])):
        # controller pin on this net + it's not the switch net → PGND return
        return ("ls", power_net, gate_net)
    return ("hs", power_net, gate_net)

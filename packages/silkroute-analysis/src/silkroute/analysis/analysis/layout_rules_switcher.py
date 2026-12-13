"""Switcher keep-out MODEL (Phase 12d V1): pin-name heuristics, radii, ``SwitcherKeepout``, and the
net helpers other rule families share.

Split out of :mod:`layout_rules` (SR-1682); re-exported there.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from silkroute.analysis.analysis.graph import NetGraph

# --- switcher keep-out heuristic (Phase 12d V1) ----------------------------
#
# A switching converter (buck / boost / charger with integrated switch)
# slams a node between its input rail and ground at hundreds of kHz–MHz; that
# node — the "switch node" — is the dominant aggressor on the board. The
# canonical layout rule is to keep the switching loop (IC switch pin →
# inductor → output cap → ground return) physically small and to route
# sensitive high-impedance nets (the converter's own feedback divider, plus
# any analog / reset / high-Z signal) well away from it.
#
# We can't place a geometric keep-out zone from the net graph alone (no x/y),
# but we CAN identify the loop structurally and hand the agent a reviewable
# rule. Detection is deliberately conservative:
#
#   switch node  :=  a net on a regulator IC's SW/LX/PH/PHASE/SWN pin
#                    that ALSO connects to an inductor (L*).
#
# Requiring the inductor is what keeps LDOs and load switches out: a linear
# regulator (TPS7xxx, generic "LDO") has no SW/LX pin and no series inductor,
# so it never trips. (Note: a part whose *value* reads "LDO" but is really a
# buck — e.g. the MAX38641 in solar_charger, which has an LX pin + inductor —
# is correctly flagged as a switcher despite the misleading value string. The
# structure, not the name, decides.)

# Pin-function names (normalized, suffix-stripped) that denote a switch node.
# BOOT/BST/BTST are bootstrap pins, not the switch node proper — we don't
# treat them as switch-node detectors (they drive a small cap, not the
# inductor), but we DO list them as part of the noisy switching loop when a
# real switch node is confirmed on the same IC.
_SWITCH_NODE_PIN_NAMES = {"SW", "LX", "PH", "PHASE", "SWN", "SW1", "SW2", "LX1", "LX2"}
_BOOTSTRAP_PIN_NAMES = {"BOOT", "BST", "BTST", "BOOST", "CBOOT"}

# Feedback pin names — the converter's high-impedance sense node. Routing a
# noisy net near FB is the classic cause of switcher instability, so we
# surface the FB net as the highest-priority "keep this clean" sensitive net.
_FEEDBACK_PIN_NAMES = {"FB", "FBK", "VFB", "FB1", "FB2", "VSENSE", "SENSE", "VOSNS"}

# Suggested keep-out radius (mm) rationale, by converter family. These are
# review hints — agents tune per stackup / current. Higher-current converters
# (chargers, USB-PD boosts) warrant a wider quiet zone.
_KEEPOUT_RADIUS_MM = {
    "charger": 5.0,
    "boost": 4.0,
    "buck": 3.0,
    "unknown": 3.0,
}


@dataclass
class SwitcherKeepout:
    """Reviewable switching-regulator keep-out **guidance** (not a geometry).

    One per detected switching regulator. Reports the structural switching
    loop and the sensitive nets that should be routed away from it, plus a
    suggested keep-out radius. This is *advisory*: turning it into a KiCad
    keep-out **zone** needs component x/y placement (the transverse
    placement-constraints layer), which the net-only ``NetGraph`` lacks.

    Fields
    ------
    ref:
        The switching-regulator IC reference (e.g. ``U2``).
    value:
        The IC's value string (e.g. ``TPS61235PRWLR``).
    kind:
        Best-guess converter family (``boost`` / ``buck`` / ``charger`` /
        ``unknown``) from :func:`identify_regulators`. Advisory only —
        detection does not depend on it.
    switch_nets:
        The high-dV/dt switch-node net name(s) — the dominant aggressor(s).
    inductors:
        Inductor refs (``L*``) on the switching loop.
    loop_components:
        All component refs forming the switching loop (the IC, the
        inductor(s), and caps/diodes sharing the switch node) — the set a
        reviewer should cluster tightly.
    bootstrap_nets:
        Bootstrap/BST net(s) on the IC, also part of the noisy loop.
    keepout_radius_mm:
        Suggested quiet-zone radius around the loop, as review guidance.
    sensitive_nets:
        Nets that should be kept clear of the loop — the converter's own
        feedback net(s) first, then board-wide high-Z / analog / reset nets.
    rationale:
        One-line human-readable explanation.
    """
    ref: str
    value: str
    kind: str
    switch_nets: list[str]
    inductors: list[str]
    loop_components: list[str]
    bootstrap_nets: list[str] = field(default_factory=list)
    keepout_radius_mm: float = 3.0
    sensitive_nets: list[str] = field(default_factory=list)
    rationale: str = ""

    def to_dict(self) -> dict:
        return {
            "ref": self.ref,
            "value": self.value,
            "kind": self.kind,
            "switch_nets": list(self.switch_nets),
            "inductors": list(self.inductors),
            "loop_components": list(self.loop_components),
            "bootstrap_nets": list(self.bootstrap_nets),
            "keepout_radius_mm": self.keepout_radius_mm,
            "sensitive_nets": list(self.sensitive_nets),
            "rationale": self.rationale,
            # Be explicit in the JSON that this is advisory, not a zone.
            "enforcement": "guidance",
        }


def _inductor_refs_on_net(graph: NetGraph, net_name: str) -> list[str]:
    """Inductor refs (``L*``) with a pin on ``net_name``."""
    refs: set[str] = set()
    for node in graph.nodes_on(net_name):
        ref = node.get("ref", "")
        # Inductors are L-prefixed; exclude LED-ish 'LD' or label refs by
        # requiring the char after 'L' to be a digit.
        if re.match(r"^L\d", ref):
            refs.add(ref)
    return sorted(refs)


def _board_sensitive_nets(graph: NetGraph) -> list[str]:
    """Board-wide high-impedance / sensitive signal nets to route away.

    Drawn from 12a annotation: analog-ish + reset + high-Z signal classes.
    These are the nets most easily corrupted by switch-node coupling.
    """
    sensitive: list[str] = []
    for name, tags in graph.net_tags.items():
        if tags is None or tags.kind != "signal":
            continue
        sc = (tags.signal_class or "")
        if sc in ("reset", "clock") or name.upper().endswith(("FB", "_FB")):
            sensitive.append(name)
    return sorted(set(sensitive))

"""Switcher keep-out DERIVATION: board geometry, DRU rules, board-level keep-outs read from the
project.

Split out of :mod:`layout_rules` (SR-1682); re-exported there.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Optional

from silkrein.analysis.analysis.annotate import _normalize_pin_name
from silkrein.analysis.analysis.graph import NetGraph
from silkrein.analysis.analysis.power_tree import identify_regulators
from silkrein.core.board_route_rules import (  # noqa: F401 — moved to core (#338)
    _DRU_BOARD_KEEPOUT_RE,
    _DRU_EXCLUDED_NET_RE,
    _board_pad_centres_by_net,
    _dru_unquote,
    _named_keepout_regions,
    board_keepout_allow_nets_from_dru,
    board_keepouts_from_project,
)

from .layout_rules_derive import (
    LayoutRulesPatch,
    derive_layout_rules,
)
from .layout_rules_dru import (
    _dru_quote,
    _uniq_rule_name,
)
from .layout_rules_switcher import (
    _BOOTSTRAP_PIN_NAMES,
    _FEEDBACK_PIN_NAMES,
    _KEEPOUT_RADIUS_MM,
    _SWITCH_NODE_PIN_NAMES,
    SwitcherKeepout,
    _board_sensitive_nets,
    _inductor_refs_on_net,
)

# --- Phase 16 Thread C: geometric switcher keep-out ------------------------
#
# 12d emitted switcher-keepout *guidance* (loop, radius, sensitive nets) but no
# geometry — "needs component x/y", which Thread A's placement now provides. Turn
# the guidance into a real **rule area**: a named keepout zone over the switching
# loop (centroid of the placed loop components + the suggested radius) plus a
# ``.kicad_dru`` rule barring each sensitive net from it via ``A.insideArea(name)``
# — the same ``.kicad_dru`` path the crosstalk rules use, KiCad-DRC-enforced.


@dataclass
class SwitcherKeepoutArea:
    """A geometric switcher keep-out: a named rule-area polygon + the sensitive
    nets barred from it."""
    name: str
    ref: str
    center: tuple[float, float]
    radius_mm: float
    polygon: list[tuple[float, float]]
    sensitive_nets: list[str]
    # When set, emit a Specctra ``via_keepout`` (bars only VIAS) instead of a
    # ``keepout`` (bars all copper). A plain keepout over a plane net punches a
    # hole in the plane and strands pads; a via_keepout keeps the SW track + the
    # GND plane while barring a stitch via from a corridor (SR-65 SW-via squeeze).
    via_only: bool = False

    def to_dict(self) -> dict:
        return {"name": self.name, "ref": self.ref,
                "center": [round(self.center[0], 3), round(self.center[1], 3)],
                "radius_mm": round(self.radius_mm, 3),
                "polygon": [[round(x, 3), round(y, 3)] for x, y in self.polygon],
                "sensitive_nets": list(self.sensitive_nets),
                "via_only": self.via_only}


def _clip_half_plane(
    poly: list, idx: int, edge: float, sign: int,
) -> list:
    """Sutherland–Hodgman clip of ``poly`` to one axis-aligned half-plane:
    keep ``p[idx] <= edge`` when ``sign < 0``, else ``p[idx] >= edge``."""
    def inside(p):
        return p[idx] <= edge if sign < 0 else p[idx] >= edge

    def intersect(a, b):
        t = (edge - a[idx]) / (b[idx] - a[idx])
        return ((edge, a[1] + t * (b[1] - a[1])) if idx == 0
                else (a[0] + t * (b[0] - a[0]), edge))

    out: list[tuple[float, float]] = []
    for i, cur in enumerate(poly):
        prev = poly[i - 1]
        if inside(cur):
            if not inside(prev):
                out.append(intersect(prev, cur))
            out.append(cur)
        elif inside(prev):
            out.append(intersect(prev, cur))
    return out


def switcher_keepout_geometry(
    keepout: SwitcherKeepout,
    positions: dict[str, tuple[float, float]],
    *,
    sides: int = 12,
    exclude_rect: "Optional[tuple[float, float, float, float]]" = None,
    escape_clips: "Optional[list[tuple[int, float, int]]]" = None,
) -> Optional[SwitcherKeepoutArea]:
    """Resolve a :class:`SwitcherKeepout`'s quiet zone to a polygon from the
    *placed* loop components (a ``sides``-gon approximating the
    ``keepout_radius_mm`` circle). ``None`` when no loop component is placed or
    there are no sensitive nets to keep out.

    The zone centres on the placed **inductors** (the radiator that "away from
    the SW node" means) when any are placed, falling back to the loop-component
    centroid. Found 2026-06-09: the loop centroid includes the IC, so the
    circle landed ON the IC and swallowed its pad ring — making every pin
    attachment (including the keep-out's own victim nets, whose pins are on
    that IC) unroutable *by our own rule* and walling the IC off in the
    exported DSN (the route stalled at pass 2).

    ``exclude_rect`` ``(x0, y0, x1, y1)`` — typically the aggressor IC's
    courtyard AABB — clips the polygon to the half-plane beyond the rect edge
    most separating it from the zone centre, so the quiet zone never covers
    the IC's pad ring.

    ``escape_clips`` (session 13 L3) — extra forced half-plane keeps
    ``(axis_idx, edge, sign)``, applied after ``exclude_rect``: Freerouting
    over-honours keep-outs as ALL-net walls (measured), so the zone must not
    cover the anchored inductor's non-victim pads' escape corridors (the t6
    VIN refusal: the zone walled L1's own input pin). The caller derives one
    clip per non-switch inductor pad.
    """
    pts = [positions[r] for r in keepout.loop_components if r in positions]
    ind_pts = [positions[r] for r in keepout.inductors if r in positions]
    if not pts or not keepout.sensitive_nets:
        return None
    centre_pts = ind_pts or pts
    cx = sum(p[0] for p in centre_pts) / len(centre_pts)
    cy = sum(p[1] for p in centre_pts) / len(centre_pts)
    r = keepout.keepout_radius_mm
    poly = [(cx + r * math.cos(2 * math.pi * k / sides),
             cy + r * math.sin(2 * math.pi * k / sides)) for k in range(sides)]
    if exclude_rect is not None:
        x0, y0, x1, y1 = exclude_rect
        # pick the rect edge with the greatest centre outside-depth (the
        # natural separating edge), keep the half-plane beyond it. Centre
        # inside the rect still picks the least-bad edge.
        edges = [
            (x0 - cx, 0, x0, -1),   # keep p.x <= x0 (zone left of rect)
            (cx - x1, 0, x1, +1),   # keep p.x >= x1
            (y0 - cy, 1, y0, -1),   # keep p.y <= y0
            (cy - y1, 1, y1, +1),   # keep p.y >= y1
        ]
        _depth, idx, edge, sign = max(edges, key=lambda e: e[0])
        out = _clip_half_plane(poly, idx, edge, sign)
        if len(out) >= 3:
            poly = out
    for idx, edge, sign in (escape_clips or []):
        out = _clip_half_plane(poly, idx, edge, sign)
        if len(out) >= 3:
            poly = out
    return SwitcherKeepoutArea(
        name=f"switcher_ko_{keepout.ref}", ref=keepout.ref, center=(cx, cy),
        radius_mm=r, polygon=poly, sensitive_nets=list(keepout.sensitive_nets))


def switcher_keepouts_by_name(graph: NetGraph) -> list[SwitcherKeepout]:
    """Name-based switch-node detection for **authored** specs (the
    ``circuit_to_netgraph`` bridge sets ``pinfunction=None``, so the
    pin-function :func:`derive_switcher_keepouts` finds nothing). A switch node
    is a net whose bare name is a switch token (``SW``/``LX``/``PH``/``PHASE``/
    ``SWN``/…) **and** carries an inductor (``L*``) — the same structural
    confirmation, by name rather than pin function. Returns one
    :class:`SwitcherKeepout` per such net."""
    board_sensitive = _board_sensitive_nets(graph)
    out: list[SwitcherKeepout] = []
    for name in sorted(graph.net_tags or {}):
        if not name:
            continue
        if name.rsplit("/", 1)[-1].upper() not in _SWITCH_NODE_PIN_NAMES:
            continue
        inds = _inductor_refs_on_net(graph, name)
        if not inds:
            continue
        loop = sorted({node.get("ref", "") for node in graph.nodes_on(name)
                       if node.get("ref")} | set(inds))
        out.append(SwitcherKeepout(
            ref=inds[0], value="", kind="unknown", switch_nets=[name],
            inductors=inds, loop_components=loop, bootstrap_nets=[],
            keepout_radius_mm=_KEEPOUT_RADIUS_MM["unknown"],
            sensitive_nets=list(board_sensitive),
            rationale=f"name-based switch node {name!r} drives inductor(s) {inds}"))
    return out


def keepout_dru_rules(areas) -> list[str]:
    """``(rule …)`` blocks barring each sensitive net from each switcher keep-out
    area (``A.insideArea(name) && A.NetName == net`` → ``disallow track via``).
    ``areas`` are :class:`SwitcherKeepoutArea` or their ``to_dict()`` form."""
    seen: set[str] = set()
    blocks: list[str] = []
    for a in areas:
        name = a["name"] if isinstance(a, dict) else a.name
        ref = a["ref"] if isinstance(a, dict) else a.ref
        nets = a["sensitive_nets"] if isinstance(a, dict) else a.sensitive_nets
        for net in nets:
            rname = _uniq_rule_name(
                re.sub(r"[^A-Za-z0-9]+", "_", f"ko_{ref}_{net}"), seen)
            blocks.append(
                f'(rule "{rname}"\n'
                f"\t(condition \"A.insideArea('{_dru_quote(name)}') "
                f"&& A.NetName == '{_dru_quote(net)}'\")\n"
                f"\t(constraint disallow track via))")
    return blocks


# Keep-out flag → the ``disallow`` token that bars it in a ``.kicad_dru`` rule.
_KEEPOUT_DISALLOW = {
    "tracks": "track", "vias": "via", "pads": "pad",
    "copperpour": "zone", "footprints": "footprint",
}


def board_keepout_dru_rules(areas) -> list[str]:
    """``(rule …)`` blocks enforcing each declared ``board.keepouts`` region
    (issue SR-496).

    One rule per area, disallowing whatever the spec barred, with ``allow_nets``
    excluded from the condition so the antenna feed can still enter its own clearance
    region. KiCad before 10.0.4 checks only this rule; later ones hold the zone's own
    ``(keepout …)`` flags against every net as well, so a build opens the flags this
    rule covers (:mod:`silkrein.core.keepout_zone_flags`).
    """
    seen: set[str] = set()
    blocks: list[str] = []
    for a in areas:
        get = a.get if isinstance(a, dict) else lambda k, d=None: getattr(a, k, d)
        name = get("name")
        barred = [tok for flag, tok in _KEEPOUT_DISALLOW.items()
                  if get(flag, "allowed") == "not_allowed"]
        if not name or not barred:
            continue
        cond = f"A.insideArea('{_dru_quote(name)}')"
        for net in (get("allow_nets", []) or []):
            cond += f" && A.NetName != '{_dru_quote(net)}'"
        rname = _uniq_rule_name(
            re.sub(r"[^A-Za-z0-9]+", "_", f"ko_{name}"), seen)
        blocks.append(
            f'(rule "{rname}"\n'
            f'\t(condition "{cond}")\n'
            f"\t(constraint disallow {' '.join(barred)}))")
    return blocks


def derive_switcher_keepouts(graph: NetGraph) -> list[SwitcherKeepout]:
    """Heuristically detect switching regulators and emit keep-out guidance.

    **Heuristic.** For each regulator IC (from :func:`identify_regulators`),
    look for a pin whose normalized function is a switch-node name
    (``SW`` / ``LX`` / ``PH`` / ``PHASE`` / ``SWN``). The net on that pin is a
    *candidate* switch node; it's **confirmed** only if that same net also
    connects to an inductor (``L*``). This inductor requirement is what keeps
    LDOs and load switches from being flagged — they have neither a switch pin
    nor a series inductor. (A buck mislabeled "LDO" in its value string, like
    the MAX38641, is still correctly caught: the structure decides.)

    For each confirmed switcher we report the switch-node net(s), the inductor(s),
    the components on the loop, bootstrap nets, a suggested keep-out radius
    (by converter family), and the sensitive nets to route away — the
    converter's own feedback (``FB``) net(s) first, then board-wide
    high-impedance / analog / reset nets.

    **Honesty.** This is a structural heuristic. It does *not* know which
    output rail is electrically "noisy" vs. a clean post-LC supply (that's
    Phase 12b / LLM context), and it emits **net-level guidance**, never a
    geometric keep-out zone — placing a zone needs component x/y from the
    transverse placement-constraints layer. See the module docstring + the
    PHASES.md 12d "no switcher-keep-out zones" non-goal.

    Returns a list of :class:`SwitcherKeepout`, one per detected switcher,
    sorted by IC ref. Empty when the design has no switching regulators.
    """
    board_sensitive = _board_sensitive_nets(graph)
    keepouts: list[SwitcherKeepout] = []

    for reg in identify_regulators(graph):
        switch_nets: set[str] = set()
        bootstrap_nets: set[str] = set()
        feedback_nets: set[str] = set()
        inductors: set[str] = set()
        loop_components: set[str] = {reg.ref}

        for pin, net_name in graph.pins_of(reg.ref):
            node = next(
                (n for n in graph.nodes_on(net_name)
                 if n.get("ref") == reg.ref and str(n.get("pin")) == str(pin)),
                None,
            )
            pin_name = _normalize_pin_name(node.get("pinfunction") if node else None)
            if pin_name in _SWITCH_NODE_PIN_NAMES:
                ind = _inductor_refs_on_net(graph, net_name)
                if ind:  # confirmed switch node — has an inductor on it
                    switch_nets.add(net_name)
                    inductors.update(ind)
            elif pin_name in _BOOTSTRAP_PIN_NAMES:
                bootstrap_nets.add(net_name)
            elif pin_name in _FEEDBACK_PIN_NAMES:
                feedback_nets.add(net_name)

        if not switch_nets:
            continue  # not a switcher — LDO / load switch / linear part

        # Loop components: everything sharing a switch node (caps, freewheel
        # diodes, the inductor), plus the inductor(s) themselves.
        for sn in switch_nets:
            for node in graph.nodes_on(sn):
                loop_components.add(node.get("ref", ""))
        loop_components.update(inductors)
        loop_components.discard("")

        # Sensitive nets: this converter's own feedback net first (highest
        # priority — coupling onto FB destabilizes the loop), then the
        # board-wide sensitive set, de-duplicated, deterministic order.
        sensitive = sorted(feedback_nets) + [
            n for n in board_sensitive if n not in feedback_nets
        ]

        radius = _KEEPOUT_RADIUS_MM.get(reg.kind_guess, _KEEPOUT_RADIUS_MM["unknown"])

        fb_hint = (
            f"; keep FB net(s) {sorted(feedback_nets)} clear"
            if feedback_nets else ""
        )
        rationale = (
            f"{reg.ref} ({reg.value}) is a switching {reg.kind_guess} — "
            f"switch node(s) {sorted(switch_nets)} drive inductor(s) "
            f"{sorted(inductors)} at high dV/dt. Cluster the switching loop "
            f"({sorted(loop_components)}) tightly and keep a ~{radius:g} mm "
            f"quiet zone around it{fb_hint}. Guidance only — geometric zone "
            f"placement needs the placement-constraints layer."
        )

        keepouts.append(SwitcherKeepout(
            ref=reg.ref,
            value=reg.value,
            kind=reg.kind_guess,
            switch_nets=sorted(switch_nets),
            inductors=sorted(inductors),
            loop_components=sorted(loop_components),
            bootstrap_nets=sorted(bootstrap_nets),
            keepout_radius_mm=radius,
            sensitive_nets=sensitive,
            rationale=rationale,
        ))

    keepouts.sort(key=lambda k: k.ref)
    return keepouts


def derive_layout_rules_with_keepouts(graph: NetGraph) -> LayoutRulesPatch:
    """Convenience entry point: net-class ladder + switcher keep-out guidance.

    Mirrors :func:`derive_layout_rules` but also attaches
    :func:`derive_switcher_keepouts` to ``patch.switcher_keepouts`` so a single
    call yields a fully-populated, render-ready patch. Use this from the agent
    surface when you want the switcher guidance alongside the net classes.
    """
    patch = derive_layout_rules(graph)
    patch.switcher_keepouts = derive_switcher_keepouts(graph)
    return patch

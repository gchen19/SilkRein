"""Switcher keep-out DERIVATION: board geometry, DRU rules, board-level keep-outs read from the
project.

Split out of :mod:`layout_rules` (SR-1682); re-exported there.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from silkroute.analysis.analysis.annotate import _normalize_pin_name
from silkroute.analysis.analysis.graph import NetGraph
from silkroute.analysis.analysis.power_tree import identify_regulators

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

    The zone's own ``(keepout …)`` flags are only autorouter / zone-fill hints —
    ``kicad-cli pcb drc`` enforces the ``.kicad_dru`` rule, which is why the
    switcher keep-out ships both. Same here: one rule per area, disallowing
    whatever the spec barred, with ``allow_nets`` excluded from the condition
    so the antenna feed can still enter its own clearance region.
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


# A ``board_keepout_dru_rules`` rule, back-parsed: the area name plus every net
# the condition excused via ``&& A.NetName != '…'``.
_DRU_BOARD_KEEPOUT_RE = re.compile(
    r'\(rule\s+"ko_[^"]*"\s*'
    r"\(condition\s+\"A\.insideArea\('(?P<area>(?:[^'\\]|\\.)*)'\)"
    r"(?P<excl>(?:\s*&&\s*A\.NetName\s*!=\s*'(?:[^'\\]|\\.)*')*)\"\)",
    re.DOTALL,
)
_DRU_EXCLUDED_NET_RE = re.compile(r"A\.NetName\s*!=\s*'((?:[^'\\]|\\.)*)'")


def _dru_unquote(s: str) -> str:
    return s.replace("\\'", "'").replace("\\\\", "\\")


def board_keepout_allow_nets_from_dru(dru_path) -> dict[str, list[str]]:
    """``{area name: allow_nets}`` recovered from a ``.kicad_dru`` this module wrote.

    SR-547. Like :func:`impedance_rules_from_dru`, this exists so a tool handed
    only a ``.kicad_pcb`` — ``autoroute`` — can still recover the routing intent
    the spec declared. The keep-out zone in the board file records its *name* and
    geometry but not its ``allow_nets``; the DRU condition
    ``A.insideArea('ANTENNA') && A.NetName != 'RF_ANT'`` records exactly that.
    Missing/unreadable file or no ``ko_*`` rules ⇒ ``{}``.
    """
    from pathlib import Path as _Path
    try:
        text = _Path(dru_path).read_text()
    except OSError:
        return {}
    out: dict[str, list[str]] = {}
    for m in _DRU_BOARD_KEEPOUT_RE.finditer(text):
        area = _dru_unquote(m.group("area"))
        nets = [_dru_unquote(n)
                for n in _DRU_EXCLUDED_NET_RE.findall(m.group("excl") or "")]
        if nets:
            out.setdefault(area, [])
            for n in nets:
                if n not in out[area]:
                    out[area].append(n)
    return out


def _named_keepout_regions(doc, wanted) -> dict:
    """``{zone name: (x0, y0, x1, y1)}`` for the named keep-out zones in ``doc``
    whose name is in ``wanted`` — the polygon's bounding box, in mm."""
    from silkroute.core import sexpr
    regions: dict[str, tuple[float, float, float, float]] = {}
    for zone in sexpr.find_all(doc, "zone"):
        if sexpr.first(zone, "keepout") is None:
            continue
        name_node = sexpr.first(zone, "name")
        if name_node is None or len(name_node) < 2:
            continue
        name = str(name_node[1]).strip('"')
        if name not in wanted:
            continue
        pts = [(float(p[1]), float(p[2]))
               for poly in sexpr.find_all(zone, "polygon")
               for pt_scope in sexpr.find_all(poly, "pts")
               for p in sexpr.find_all(pt_scope, "xy") if len(p) >= 3]
        if len(pts) < 3:
            continue
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        regions[name] = (min(xs), min(ys), max(xs), max(ys))
    return regions


def _board_pad_centres_by_net(doc) -> dict:
    """``{net name: [(x, y) mm]}`` pad centres from a parsed ``.kicad_pcb``.

    Positions come from the shared pad parser (it folds the footprint's rotation
    into pad-local coords — see CLAUDE.md); the net name comes off each pad's own
    ``(net …)`` in whichever dialect the board is in — ``(net <id> "<name>")``
    from our emitter, ``(net "<name>")`` from a KiCad 10 save (SR-1905: only the
    first was read, so a re-saved board returned ``{}`` and every ``allow_nets``
    corridor silently vanished). Raises :class:`pdn_parse.NetsNotReadable` when
    the board has pads and none of them names a net.
    """
    from silkroute.analysis.analysis.pdn import _parse_pads
    from silkroute.core import sexpr
    from silkroute.core.analysis.pdn_parse import _net_name_of, _net_tables, _require_named_pad_nets
    pads = _parse_pads(doc)
    id_to_name, _ = _net_tables(doc)
    pad_net: dict[tuple[str, str], str] = {}
    for fp in sexpr.find_all(doc, "footprint"):
        ref = None
        for prop in sexpr.find_all(fp, "property"):
            if len(prop) >= 3 and str(prop[1]).strip('"') == "Reference":
                ref = str(prop[2]).strip('"')
        if ref is None:
            continue
        for pad in fp:
            if not isinstance(pad, list) or sexpr.tag_of(pad) != "pad":
                continue
            name = _net_name_of(pad, id_to_name).strip('"')
            if name:
                pad_net[(ref, str(pad[1]).strip('"'))] = name
    out: dict[str, list[tuple[float, float]]] = {}
    for (ref, num), pad in pads.items():
        net = pad_net.get((ref, str(num)))
        if net:
            out.setdefault(net, []).append(tuple(pad.world_at))
    _require_named_pad_nets(len(pads), len(out), "keep-out pad centres")
    return out


def board_keepouts_from_project(pcb_path) -> list[dict]:
    """SR-547 — reconstruct the ``board_keepout_areas`` a router needs, from disk.

    ``build_pcb`` returns these directly, but the ``autoroute`` MCP tool is
    handed a bare ``.kicad_pcb``, so the corridors that let an ``allow_nets`` net
    into its own keep-out have to be rebuilt from what the project persisted:
    named keep-out zones (geometry) in the ``.kicad_pcb``, the ``allow_nets``
    exception in the sibling ``.kicad_dru``, and pad positions + nets from the
    board's footprints.

    Only keep-outs that both carry ``allow_nets`` **and** have one of those nets'
    pads inside them come back — those are the ones whose blanket DSN keep-out
    needs carving. Anything missing (no DRU, unnamed zones, unparseable file) ⇒
    ``[]``. The one thing that raises is :class:`pdn_parse.NetsNotReadable`
    (SR-1905): the board HAS ``allow_nets`` keep-outs and pads, and no pad names a
    net — returning ``[]`` there hands the router a blanket keep-out its own
    net cannot enter, and reports nothing.
    """
    from silkroute.core.analysis.pdn_parse import NetsNotReadable
    from silkroute.core.keepout_corridor import KEEPOUT_ALLOW_CORRIDOR_MM, corridor_rect
    pcb = Path(pcb_path)
    allow = board_keepout_allow_nets_from_dru(pcb.with_suffix(".kicad_dru"))
    if not allow:
        return []
    try:
        from silkroute.core import sexpr
        doc = sexpr.load(pcb)
        regions = _named_keepout_regions(doc, allow)
        net_pads = _board_pad_centres_by_net(doc) if regions else {}
    except NetsNotReadable:
        raise
    except Exception:
        return []
    if not regions:
        return []

    half = KEEPOUT_ALLOW_CORRIDOR_MM / 2.0
    out: list[dict] = []
    for name, region in regions.items():
        lo_x, lo_y, hi_x, hi_y = region
        rects: list[list[float]] = []
        for net in allow[name]:
            centres = net_pads.get(net) or []
            inside = [c for c in centres
                      if lo_x <= c[0] <= hi_x and lo_y <= c[1] <= hi_y]
            outside = [c for c in centres if c not in inside]
            for px, py in inside:
                rects.append(corridor_rect(px, py, region, outside, half))
        if rects:
            out.append({"name": name, "rect_mm": list(region),
                        "allow_nets": list(allow[name]),
                        "allow_windows_mm": rects})
    return out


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

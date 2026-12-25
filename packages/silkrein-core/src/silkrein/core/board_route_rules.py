"""Routing intent read back off a board's own project files.

A tool handed only a ``.kicad_pcb`` (``autoroute``, ``route_through_waypoints``,
a library caller of the router) recovers what the spec declared from what the
project persisted: the SR-544 impedance widths and the SR-547 ``allow_nets``
keep-out corridors, both recorded in ``<stem>.kicad_dru``. The rules are WRITTEN
by :mod:`silkrein.analysis.analysis.layout_rules` (which re-exports these
readers); they live in core so the router, which may import only core, can read
them too (#338).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from silkrein.core.authoring.impedance_width import (
    DEFAULT_RULE_LAYER,
    DRU_LAYER_CLAUSE_RE,
)


@dataclass
class ImpedanceWidthRule:
    """One impedance-controlled net's routing width, with its pad escape.

    ``width_mm`` is the width that actually hits ``z0`` on the emitted
    stackup. ``pad_width_mm`` (SR-546) is the neck permitted at a fine-pitch
    pad escape, and ``taper_len_mm`` how far that neck may run. When
    ``pad_width_mm`` is None the neck equals the target width — i.e. no
    taper allowed.
    """
    net: str
    z0_ohm: float
    width_mm: float
    pad_width_mm: Optional[float] = None
    taper_len_mm: Optional[float] = None
    layer: str = "F.Cu"
    rationale: str = ""

    @property
    def min_width_mm(self) -> float:
        """The narrowest width legal anywhere on this net."""
        if self.pad_width_mm is None:
            return self.width_mm
        return min(float(self.pad_width_mm), self.width_mm)

    def to_dict(self) -> dict:
        return {
            "net": self.net, "z0_ohm": self.z0_ohm, "width_mm": self.width_mm,
            "pad_width_mm": self.pad_width_mm,
            "taper_len_mm": self.taper_len_mm,
            "layer": self.layer, "rationale": self.rationale,
        }


_DRU_IMPEDANCE_RULE_RE = re.compile(
    r'\(rule\s+"(?P<name>z[^"]*)"\s*'
    r"\(condition\s+\"A\.NetName\s*==\s*'(?P<net>(?:[^'\\]|\\.)*)'\"\)\s*"
    + DRU_LAYER_CLAUSE_RE +
    r"\(constraint\s+track_width\s+"
    r"\(min\s+(?P<min>[\d.]+)mm\)\s*"
    r"\(opt\s+(?P<opt>[\d.]+)mm\)\s*"
    r"\(max\s+(?P<max>[\d.]+)mm\)\)\)",
    re.DOTALL,
)


def impedance_rules_from_dru(dru_path) -> "list[ImpedanceWidthRule]":
    """Recover :class:`ImpedanceWidthRule` from a ``.kicad_dru`` this module
    wrote. The DRU is the board's durable record of routing intent, so a tool
    handed only a ``.kicad_pcb`` (``autoroute``, a post-route audit) can still
    find out what width each net was supposed to be. Missing/unreadable file
    or no matching rules ⇒ ``[]``."""
    from pathlib import Path as _Path
    p = _Path(dru_path)
    try:
        text = p.read_text()
    except OSError:
        return []
    out: list[ImpedanceWidthRule] = []
    for m in _DRU_IMPEDANCE_RULE_RE.finditer(text):
        net = m.group("net").replace("\\'", "'").replace("\\\\", "\\")
        width = float(m.group("opt"))
        neck = float(m.group("min"))
        out.append(ImpedanceWidthRule(
            net=net, z0_ohm=0.0, width_mm=width,
            pad_width_mm=neck if neck < width else None,
            layer=m.group("layer") or DEFAULT_RULE_LAYER,
            rationale=f"recovered from {p.name}",
        ))
    return out


def impedance_rules_for_target(dru_path, z0_ohm: float) -> dict[str, ImpedanceWidthRule]:
    """``{net: rule}`` of the nets whose width was solved for ``z0_ohm`` (#704).

    The target is in the rule's NAME only (``z50_RF``, ``z49_9_RF``), with every
    other character than a letter or digit as ``_``, so it is matched by building
    the name the writer gives this net at this target, not by parsing a number."""
    try:
        text = Path(dru_path).read_text()
    except OSError:
        return {}
    named = {m.group("net").replace("\\'", "'").replace("\\\\", "\\"): m.group("name")
             for m in _DRU_IMPEDANCE_RULE_RE.finditer(text)}
    out = {}
    for rule in impedance_rules_from_dru(dru_path):
        want = re.sub(r"[^A-Za-z0-9]+", "_", f"z{z0_ohm:g}_{rule.net}")
        if re.fullmatch(re.escape(want) + r"(_\d+)?", named.get(rule.net, "")):
            out[rule.net] = rule
    return out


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
    from silkrein.core import sexpr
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
    from silkrein.core import sexpr
    from silkrein.core.analysis.pdn_parse import (
        _net_name_of,
        _net_tables,
        _parse_pads,
        _require_named_pad_nets,
    )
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
    from silkrein.core.analysis.pdn_parse import NetsNotReadable
    from silkrein.core.keepout_corridor import KEEPOUT_ALLOW_CORRIDOR_MM, corridor_rect
    pcb = Path(pcb_path)
    allow = board_keepout_allow_nets_from_dru(pcb.with_suffix(".kicad_dru"))
    if not allow:
        return []
    try:
        from silkrein.core import sexpr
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

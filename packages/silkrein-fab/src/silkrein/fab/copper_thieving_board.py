"""What copper thieving must keep away from, read off the board (SR-2630).

* **Rule areas** (``(zone … (keepout …))``). One that bars ``copperpour`` on any
  layer — an antenna keep-out from ``generate_antenna_keepout`` is one — is kept
  clear on EVERY copper layer, grown by a margin: thieving on the far side of an
  antenna's keep-out is still copper under the antenna. A rule area that only bars
  tracks or vias (a switcher keep-out keeps ``copperpour allowed`` on purpose) does
  not stop a pour, so it does not stop thieving either. A rule area a FOOTPRINT
  carries (a module's antenna keep-out, a connector's no-copper area) is read the
  same way (SR-3528): the board file stores it in board coordinates, on the part's
  side, inside the ``(footprint …)`` node. KiCad's filler keeps a pour out of it on
  the area's own layers only, and with no margin.
* **Copper zones.** Their OUTLINES, per layer: an area already inside a pour's
  outline is the pour's to fill, and a second zone of another net over it would
  only start a priority fight.
* **Sensitive copper** — every pad, track, via and zone fill of a net in a
  controlled-impedance or RF net class, of an RF-named net, of a net the caller
  names, and all the copper of an antenna footprint, on every layer. Thieving next to
  a controlled-impedance line is coplanar ground (or floating metal) the line's
  impedance was not calculated with.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from silkrein.core import sexpr
from silkrein.core.copper_geometry import Shape, _expand_copper, _layers_of, _pts, _Reader, _s
from silkrein.core.kicad_files import read_project
from silkrein.core.netclass_patterns import holds_net

#: A net class whose name says it is impedance-controlled or RF. ``Z<ohm>_<net>`` is
#: what ``build_project`` writes for ``board.impedance_targets``.
SENSITIVE_CLASS_RE = re.compile(
    r"^Z\d|RF|ANT|IMPED|CTRL_?Z|DIFF|USB|LVDS|HDMI|MIPI|PCIE|ETH", re.IGNORECASE)
#: A net whose own name says it carries RF.
SENSITIVE_NET_RE = re.compile(r"(^|[^A-Z0-9])(RF|ANT|ANTENNA)([^A-Z]|$)", re.IGNORECASE)
#: A footprint that is an antenna (library id, value or reference).
ANTENNA_FP_RE = re.compile(r"antenna", re.IGNORECASE)


@dataclass
class RuleArea:
    name: str
    layers: list[str]
    outline: list[tuple[float, float]]
    blocks_copperpour: bool
    #: Reference of the footprint that carries it; "" for a board-level one (SR-3528).
    owner: str = ""

    @property
    def label(self) -> str:
        """Its name; ``<ref>:<name>`` for a footprint's own."""
        return f"{self.owner}:{self.name}" if self.owner else self.name


@dataclass
class ZoneOutline:
    name: str
    net: str
    layers: list[str]
    outline: list[tuple[float, float]]


@dataclass
class BoardFeatures:
    copper_layers: list[str]
    layer_types: dict[str, str]
    rule_areas: list[RuleArea] = field(default_factory=list)
    zones: list[ZoneOutline] = field(default_factory=list)
    #: Sensitive copper projected onto one list (every layer), board mm.
    sensitive_shapes: list[Shape] = field(default_factory=list)
    #: ``{net: why}`` for every net treated as sensitive.
    sensitive_nets: dict[str, str] = field(default_factory=dict)
    antenna_footprints: list[str] = field(default_factory=list)
    #: Thickness (mm) of the dielectric under each outer copper layer.
    outer_dielectric_mm: list[float] = field(default_factory=list)


def _net_name(node: list, id_to_name: dict[int, str]) -> str:
    ref = sexpr.first(node, "net")
    if ref is None or len(ref) < 2:
        return ""
    if len(ref) >= 3:
        return str(ref[2])
    v = ref[1]
    if isinstance(v, (int, float)):
        return id_to_name.get(int(v), "")
    return str(v)


def _project_classes(pcb: Path) -> tuple[list[dict], list[tuple[str, str]], dict]:
    pro = pcb.with_suffix(".kicad_pro")
    try:
        ns = read_project(pro).get("net_settings") or {}
    except (OSError, ValueError):
        return [], [], {}
    pats = [(str(p.get("pattern", "")), str(p.get("netclass", "")))
            for p in ns.get("netclass_patterns") or []]
    assigned = ns.get("netclass_assignments") or {}
    return list(ns.get("classes") or []), pats, assigned


def _classes_of(net: str, pats, assigned) -> set[str]:
    out = {str(c) for c in (assigned.get(net) or [])} if isinstance(
        assigned.get(net), list) else ({str(assigned[net])} if net in assigned else set())
    for pat, cls in pats:
        if pat and holds_net(pat, net):
            out.add(cls)
    return out


def sensitive_net_map(pcb: Path, nets: set[str], avoid_nets, avoid_classes) -> dict[str, str]:
    """``{net: reason}`` — the nets thieving keeps ``rf_clearance_mm`` away from."""
    classes, pats, assigned = _project_classes(pcb)
    sensitive_cls = {str(c.get("name")) for c in classes if c.get("name") != "Default"
                     and SENSITIVE_CLASS_RE.search(str(c.get("name")))}
    sensitive_cls |= {str(c) for c in (avoid_classes or [])}
    out: dict[str, str] = {}
    for net in sorted(nets):
        if not net:
            continue
        if net in (avoid_nets or []):
            out[net] = "named by the caller (avoid_nets)"
            continue
        hit = sorted(_classes_of(net, pats, assigned) & sensitive_cls)
        if hit:
            out[net] = f"net class {hit[0]}"
        elif SENSITIVE_NET_RE.search(net):
            out[net] = "RF net name"
    return out


def _outer_dielectrics(doc: list, copper: list[str]) -> list[float]:
    setup = sexpr.first(doc, "setup")
    stack = sexpr.first(setup, "stackup") if setup is not None else None
    if stack is None or len(copper) < 2:
        return []
    seq: list[tuple[str, float]] = []
    for child in stack:
        if sexpr.tag_of(child) != "layer" or len(child) < 2:
            continue
        name = str(child[1])
        th = sexpr.value_of(child, "thickness")
        typ = str(sexpr.value_of(child, "type", "")).lower()
        if name.endswith(".Cu"):
            seq.append(("cu", 0.0))
        elif typ in ("core", "prepreg") or "dielectric" in name.lower():
            seq.append(("d", float(th) if isinstance(th, (int, float)) else 0.0))
    cu = [k for k, (t, _) in enumerate(seq) if t == "cu"]
    if len(cu) < 2:
        return []
    out = []
    for a, b in ((cu[0], cu[1]), (cu[-2], cu[-1])):
        h = sum(v for t, v in seq[a + 1:b] if t == "d")
        if h > 0:
            out.append(h)
    return out


def _rule_area(node: list, copper: list[str], max_err_mm: float,
               owner: str = "") -> RuleArea | None:
    """The rule area of a ``(zone …)`` node, or None when it is a copper zone.

    A footprint's own area (``owner``) that is on no copper layer of this board —
    a card slot drawn on ``Edge.Cuts``, a ``F.CrtYd`` marker — bars no copper:
    KiCad's filler never looks at it. A board-level one keeps SR-2630's reading."""
    ko = sexpr.first(node, "keepout")
    if ko is None:
        return None
    layers = _expand_copper(_layers_of(node), copper)
    poly = sexpr.first(node, "polygon")
    outline = _pts(poly, max_err_mm) if poly is not None else []
    pour = sexpr.first(ko, "copperpour")
    blocks = pour is not None and len(pour) > 1 and _s(pour[1]) == "not_allowed"
    if owner and not layers:
        blocks = False
    return RuleArea(str(sexpr.value_of(node, "name", "") or ""), layers, outline,
                    blocks, owner)


def read_features(pcb: Path, *, avoid_nets=None, avoid_net_classes=None,
                  max_err_mm: float = 0.005) -> BoardFeatures:
    from silkrein.core.analysis.pdn_parse import _net_tables

    doc = sexpr.load(pcb)
    id_to_name, _ = _net_tables(doc)
    rd = _Reader(doc, max_err_mm)
    copper = rd.copper
    types = {}
    for layer in (sexpr.first(doc, "layers") or [])[1:]:
        if isinstance(layer, list) and len(layer) >= 3:
            types[_s(layer[1])] = _s(layer[2])
    feats = BoardFeatures(copper_layers=copper, layer_types=types,
                          outer_dielectric_mm=_outer_dielectrics(doc, copper))

    nets_seen: set[str] = set(id_to_name.values())
    for node in doc:
        if sexpr.tag_of(node) == "footprint":
            for pad in sexpr.find_all(node, "pad"):
                nets_seen.add(_net_name(pad, id_to_name))
    feats.sensitive_nets = sensitive_net_map(pcb, nets_seen, avoid_nets, avoid_net_classes)
    sens = set(feats.sensitive_nets)

    for node in doc:
        tag = sexpr.tag_of(node)
        if tag in ("segment", "arc"):
            if _net_name(node, id_to_name) in sens:
                rd.track(node)
        elif tag == "via":
            if _net_name(node, id_to_name) in sens:
                rd.via(node)
        elif tag == "footprint":
            props = {str(p[1]): str(p[2]) for p in node
                     if sexpr.tag_of(p) == "property" and len(p) > 2}
            ident = " ".join((str(node[1]) if len(node) > 1 else "",
                              props.get("Value", ""), props.get("Reference", "")))
            if ANTENNA_FP_RE.search(ident):
                ref = props.get("Reference", "?")
                feats.antenna_footprints.append(ref)
                rd.footprint(node)            # every pad and copper graphic it has
            else:
                keep = [c for c in node if not (isinstance(c, list) and (
                    (sexpr.tag_of(c) == "pad" and _net_name(c, id_to_name) not in sens)
                    or (sexpr.tag_of(c) or "").startswith("fp_")))]
                rd.footprint(keep)
            # SR-3528: its own rule areas — board coordinates already (SR-3511).
            feats.rule_areas.extend(
                area for child in node if sexpr.tag_of(child) == "zone"
                and (area := _rule_area(child, copper, max_err_mm,
                                        owner=props.get("Reference", "?"))) is not None)
        elif tag == "zone":
            area = _rule_area(node, copper, max_err_mm)
            if area is not None:
                feats.rule_areas.append(area)
                continue
            layers = _expand_copper(_layers_of(node), copper)
            poly = sexpr.first(node, "polygon")
            outline = _pts(poly, max_err_mm) if poly is not None else []
            name = str(sexpr.value_of(node, "name", "") or "")
            net = _net_name(node, id_to_name)
            feats.zones.append(ZoneOutline(name, net, layers, outline))
            if net in sens:
                for fp in node:
                    if sexpr.tag_of(fp) == "filled_polygon":
                        pts = _pts(fp, max_err_mm)
                        if len(pts) >= 3:
                            feats.sensitive_shapes.append(Shape("poly", (pts,)))
    for layer in copper:
        for kind in rd.shapes[layer].values():
            feats.sensitive_shapes.extend(kind)
    return feats


__all__ = ["ANTENNA_FP_RE", "SENSITIVE_CLASS_RE", "SENSITIVE_NET_RE", "BoardFeatures",
           "RuleArea", "ZoneOutline", "read_features", "sensitive_net_map"]

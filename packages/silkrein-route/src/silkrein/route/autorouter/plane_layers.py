"""Which copper layers are PLANES, and keeping signal routing off them (SR-1824).

A 4-layer board built with ``pour_power_planes`` carries a GND zone on In1.Cu
and a power zone on In2.Cu, but its layer table still says ``signal`` for both,
so pcbnew exports ``(layer In1.Cu (type signal))`` and every router treats the
plane layers as two more routing layers. Measured on the SR-1810 ``daq_node``
board: 108 signal segments on In1/In2, and the GND zone — cut by them — refills
into a sieve (82 unconnected, 68 of them GND).

**The rule** (:func:`detect_plane_layers`). An INNER copper layer (anything but
``F.Cu`` / ``B.Cu``) is a plane layer when either

* the board's own layer table declares it ``power`` (the designer said so), or
* the net-carrying copper zones on it (keep-out rule areas excluded) have
  outlines that together cover at least :data:`MIN_PLANE_COVERAGE` of the
  ``Edge.Cuts`` bounding box.

Outer layers are never planes: a GND flood on the back of a 2-layer board is a
pour *around* the routing, and taking B.Cu away would leave one routing layer.
A small inner island (a switch-node pour, a thermal patch) is below the
coverage floor, so the layer stays routable.

**The restriction.** Freerouting gets a per-class layer list
(:func:`restrict_dsn_plane_layers`): every net class is given a Specctra
``(circuit (use_layer …))`` that leaves the plane layers out, except that a
plane's own net keeps its own plane layer. The layer itself stays
``(type signal)`` — see that function for why ``(type power)``, the obvious
spelling and the one SR-1824 first shipped, leaves the plane net's pads open
(SR-1906). KRT gets ``--layers … --layer-costs … -1`` (:func:`krt_layer_flags`): a
negative cost is its documented FORBIDDEN layer (no track copper, still an
obstacle, through-vias may span it).

Everything here is a pure read of the board text; nothing routes.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

#: Fraction of the Edge.Cuts bounding box the net-carrying zone outlines on an
#: inner layer must cover for the layer to count as a plane.
MIN_PLANE_COVERAGE = 0.5
OUTER_LAYERS = ("F.Cu", "B.Cu")

RULE = (
    "an inner copper layer (not F.Cu/B.Cu) is a plane layer when the board's layer "
    "table declares it 'power', or when the net-carrying zones on it (keep-outs "
    f"excluded) outline >= {MIN_PLANE_COVERAGE:.0%} of the Edge.Cuts bounding box"
)

_NUM = r"(-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)"


def _blocks(text: str, head: str) -> list[str]:
    """Every balanced ``(head …)`` s-expression in ``text`` (quote-aware)."""
    out: list[str] = []
    for m in re.finditer(r"\(" + re.escape(head) + r"(?=[\s)])", text):
        depth, i, in_str = 0, m.start(), False
        while i < len(text):
            ch = text[i]
            if in_str:
                if ch == "\\":
                    i += 1
                elif ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    out.append(text[m.start():i + 1])
                    break
            i += 1
    return out


def copper_layer_table(text: str) -> list[tuple[str, str]]:
    """``[(layer, type)]`` for the copper layers of the board's ``(layers …)``
    table, in stack order — ``type`` is ``signal`` / ``power`` / ``mixed`` /
    ``jumper`` as the board declares it."""
    m = re.search(r"\n\s*\(layers\s*\n", text)
    if not m:
        return []
    table = _blocks(text[m.start():], "layers")
    if not table:
        return []
    return [(name, typ) for name, typ in re.findall(
        r'\(\s*\d+\s+"([^"]+\.Cu)"\s+(\w+)', table[0])]


def layer_user_names(text: str) -> dict[str, str]:
    """``{canonical: user name}`` for the copper layers the designer renamed.

    KiCad writes one as ``(4 "In1.Cu" power "GND")``. Everything in the board
    file refers to the canonical name, but pcbnew's ``GetLayerName`` — so any
    tool that reads the board through pcbnew — answers with the user name."""
    m = re.search(r"\n\s*\(layers\s*\n", text)
    table = _blocks(text[m.start():], "layers") if m else []
    if not table:
        return {}
    control = {"n": "\n", "r": "\r", "t": "\t"}
    return {name: re.sub(r"\\(.)", lambda e: control.get(e[1], e[1]), user)
            for name, user in re.findall(
                r'\(\s*\d+\s+"([^"]+\.Cu)"\s+\w+\s+"((?:[^"\\]|\\.)+)"', table[0])}


def _edge_cuts_bbox(text: str) -> tuple[float, float, float, float] | None:
    xs: list[float] = []
    ys: list[float] = []
    for head in ("gr_rect", "gr_line", "gr_arc", "gr_poly", "gr_circle", "gr_curve"):
        for b in _blocks(text, head):
            if '"Edge.Cuts"' not in b:
                continue
            pts = [(float(x), float(y)) for x, y in re.findall(
                r"\((?:start|end|mid|center|xy)\s+" + _NUM + r"\s+" + _NUM + r"\)", b)]
            if head == "gr_circle" and len(pts) >= 2:
                (cx, cy), (ex, ey) = pts[0], pts[1]
                r = ((ex - cx) ** 2 + (ey - cy) ** 2) ** 0.5
                pts = [(cx - r, cy - r), (cx + r, cy + r)]
            xs += [p[0] for p in pts]
            ys += [p[1] for p in pts]
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def _shoelace(pts: list[tuple[float, float]]) -> float:
    n = len(pts)
    if n < 3:
        return 0.0
    return abs(sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1]
                   for i in range(n))) / 2.0


def _zone_net(block: str) -> str:
    head = block[:600]
    nm = re.search(r'\(net_name\s+"([^"]*)"\)', head) or re.search(r'\(net\s+"([^"]*)"\)', head)
    return nm.group(1).strip() if nm else ""


def _zone_layers(block: str, copper: list[str]) -> list[str]:
    m = re.search(r'\(layers?\s+((?:"[^"]+"\s*)+)\)', block[:600])
    if not m:
        return []
    out: list[str] = []
    for name in re.findall(r'"([^"]+)"', m.group(1)):
        if name == "F&B.Cu":
            out += [x for x in OUTER_LAYERS if x in copper]
        elif name == "*.Cu":
            out += copper
        elif name in copper:
            out.append(name)
    return out


def _zone_outline_area(block: str) -> float:
    """Area of the zone's OUTLINE polygon(s) — the ``(polygon …)`` children,
    not the ``(filled_polygon …)`` fill, which is what the routers erode."""
    area = 0.0
    for poly in _blocks(block, "polygon"):
        pts = [(float(x), float(y)) for x, y in re.findall(
            r"\(xy\s+" + _NUM + r"\s+" + _NUM + r"\)", poly)]
        area += _shoelace(pts)
    return area


def detect_plane_layers(pcb: Path | str, *, min_coverage: float = MIN_PLANE_COVERAGE) -> dict:
    """The plane layers of ``pcb`` under :data:`RULE`.

    Returns ``{"layers": [...], "detail": {layer: {...}}, "copper_layers": [...],
    "rule": RULE}``; ``detail`` carries, per plane layer, ``reason``
    (``"declared_power"`` or ``"zone_coverage"``), ``nets`` and ``coverage``.
    An unreadable board, or one with no inner layers, has no plane layers."""
    out: dict[str, Any] = {"layers": [], "detail": {}, "copper_layers": [], "rule": RULE}
    try:
        text = Path(pcb).read_text(errors="replace")
    except OSError:
        return out
    table = copper_layer_table(text)
    copper = [name for name, _ in table]
    out["copper_layers"] = copper
    inner = [name for name in copper if name not in OUTER_LAYERS]
    if not inner:
        return out
    bbox = _edge_cuts_bbox(text)
    board_area = (bbox[2] - bbox[0]) * (bbox[3] - bbox[1]) if bbox else 0.0
    zone_area: dict[str, float] = {}
    zone_nets: dict[str, list[str]] = {}
    for z in _blocks(text, "zone"):
        net = _zone_net(z)
        if not net or re.search(r"\(keepout\b", z):
            continue
        area = _zone_outline_area(z)
        for layer in _zone_layers(z, copper):
            zone_area[layer] = zone_area.get(layer, 0.0) + area
            if net not in zone_nets.setdefault(layer, []):
                zone_nets[layer].append(net)
    declared = dict(table)
    for layer in inner:
        cov = (min(1.0, zone_area.get(layer, 0.0) / board_area) if board_area > 0 else None)
        if declared.get(layer) == "power":
            reason = "declared_power"
        elif cov is not None and cov >= min_coverage:
            reason = "zone_coverage"
        else:
            continue
        out["layers"].append(layer)
        out["detail"][layer] = {"reason": reason, "nets": zone_nets.get(layer, []),
                                "coverage": round(cov, 3) if cov is not None else None}
    return out


_DSN_NAME = r'("(?:[^"\\]|\\.)*"|[^\s()]+)'
#: Suffix of the class a plane net is moved to when it shared one with signals.
PLANE_CLASS_SUFFIX = "__plane"


def dsn_plane_nets(dsn_text: str, layer: str) -> list[str]:
    """Net names of the DSN's ``(plane <net> (polygon <layer> …))`` scopes on
    ``layer`` (unquoted), in file order."""
    out: list[str] = []
    for net, lay in re.findall(
            r"\(plane\s+" + _DSN_NAME + r"\s*\(polygon\s+" + _DSN_NAME, dsn_text):
        if lay.strip('"') == layer and net.strip('"') not in out:
            out.append(net.strip('"'))
    return out


def _dsn_layers(dsn_text: str) -> list[str]:
    """Layer tokens of the structure scope, verbatim, in stack order."""
    return re.findall(r"\(layer\s+" + _DSN_NAME + r"\s*\(type\s", dsn_text)


def _with_use_layer(block: str, tokens: list[str]) -> str:
    """``block`` (one ``(class …)`` scope) with ``(use_layer tokens)`` in its
    circuit scope — a circuit scope is added when the class has none."""
    line = "(use_layer " + " ".join(tokens) + ")"
    m = re.search(r"\n([ \t]*)\(circuit\b", block)
    if m:
        return block[:m.end()] + "\n" + m.group(1) + "  " + line + block[m.end():]
    return block[:-1].rstrip() + "\n      (circuit\n        " + line + "\n      )\n    )"


def restrict_dsn_plane_layers(dsn_path: Path | str, layers: list[str]) -> dict:
    """Keep Freerouting's tracks off ``layers`` (the board's plane layers),
    except a plane's own net on its own layer, by giving every net class of
    the DSN a ``(circuit (use_layer …))`` without them.

    **Why not** ``(type power)`` (SR-1906). That is what SR-1824 first wrote, and
    it does stop the tracks — but in Freerouting 2.2.4 it also makes the plane
    unreachable. ``AutorouteEngine.autoroute_connection`` discards a found
    connection whose start or target layer is not active, and a power layer is
    never active; a pad → plane tap is exactly a connection that *ends* on the
    plane's layer. So every pad of the plane net that had no via of its own
    stayed open: the genuine tps61235 went 1 → 3 unconnected (U1.1 alone, and
    U1.5 + C5.2 + R1.2 joined to each other on F.Cu and to nothing else), and
    Freerouting alone left the SR-1810 daq_node with 88 unconnected, 54 of them
    GND and 29 +3V3 (15, with GND 1 and +3V3 2, under this function; 0 signal
    segments on the planes either way). ``(use_net …)`` on the power layer —
    Specctra's way of naming the plane's net — is parsed and changes nothing.

    What is written instead, per ``(class NAME nets… )`` scope:

    * a class with no plane net: ``use_layer`` = every layer but ``layers``;
    * a plane net: ``use_layer`` = every layer but the *other* planes' layers
      (its own stays, so the tap is accepted; a track of the plane's net on
      its own layer merges into the fill and is reported apart as
      ``plane_net_segments``). When it shared its class with other nets it is
      moved to a copy of that class named ``NAME`` + :data:`PLANE_CLASS_SUFFIX`
      (same rule, same vias) — ``class_class`` rules that name ``NAME`` do not
      follow it;
    * a plane layer the DSN carries as ``(type power)`` (the board's layer
      table said so) is retyped ``signal``, for the reason above.

    Call it AFTER every other DSN edit that adds classes (the SI / isolation
    augment), or those classes are left unrestricted. The plane nets are read
    off the DSN's own ``(plane <net> (polygon <layer> …))`` scopes.

    No layers ⇒ the file is not touched (byte-identical). Returns ``{changed,
    layers, plane_nets, classes, split, retyped}``: ``classes`` maps each class
    to the layers its nets may use, ``split`` lists the classes a plane net
    was moved out of."""
    if not layers:
        return {"changed": False, "layers": [], "plane_nets": {}, "classes": {},
                "split": [], "retyped": []}
    p = Path(dsn_path)
    original = text = p.read_text()
    all_layers = _dsn_layers(text)
    planes = [lay for lay in all_layers if lay.strip('"') in set(layers)]
    plane_nets = {lay.strip('"'): dsn_plane_nets(text, lay.strip('"')) for lay in planes}

    def _own(net: str) -> frozenset:
        return frozenset(lay for lay in planes if net.strip('"') in plane_nets[lay.strip('"')])

    def _allowed(own: frozenset) -> list[str]:
        return [lay for lay in all_layers if lay not in planes or lay in own]

    classes: dict[str, list[str]] = {}
    split: list[str] = []
    out: list[str] = []
    pos = 0
    for block in _blocks(text, "class"):
        at = text.index(block, pos)
        head = re.match(r"\(class\s+" + _DSN_NAME + r"((?:\s+" + _DSN_NAME + r")*)\s*", block)
        if head is None or "(use_layer" in block:
            continue
        name, body = head.group(1), block[head.end():]
        nets = re.findall(_DSN_NAME, head.group(2))
        groups: dict[frozenset, list[str]] = {}
        for net in nets:
            groups.setdefault(_own(net), []).append(net)
        groups.setdefault(frozenset(), [])        # the class itself keeps the signals
        if not groups[frozenset()] and len(groups) == 2:
            groups.pop(frozenset())               # a class of one plane's nets: no copy
        made: list[str] = []
        for i, (own, members) in enumerate(sorted(
                groups.items(), key=lambda kv: sorted(kv[0]))):
            cname = name
            if i:                                  # a plane net leaving a shared class
                tag = PLANE_CLASS_SUFFIX + "".join(
                    "_" + lay.strip('"').replace(".Cu", "") for lay in sorted(own))
                cname = name[:-1] + tag + '"' if name.endswith('"') else name + tag
                split.append(name.strip('"'))
            allowed = _allowed(own)
            scope = "(class " + " ".join([cname, *members]) + "\n      " + body
            if len(allowed) < len(all_layers):
                scope = _with_use_layer(scope, allowed)
            classes[cname.strip('"')] = [lay.strip('"') for lay in allowed]
            made.append(scope)
        out += [text[pos:at], "\n    ".join(made)]
        pos = at + len(block)
    text = "".join(out) + text[pos:]

    retyped: list[str] = []
    for lay in planes:
        pat = re.compile(r"(\(layer\s+" + re.escape(lay) + r"\s*\(type\s+)power(\s*\))")
        text, n = pat.subn(r"\1signal\2", text, count=1)
        if n:
            retyped.append(lay.strip('"'))
    if text != original:
        p.write_text(text)
    return {"changed": text != original, "layers": [lay.strip('"') for lay in planes],
            "plane_nets": plane_nets, "classes": classes,
            "split": sorted(set(split)), "retyped": retyped}


def krt_layer_flags(info: dict) -> list[str]:
    """KRT ``route.py`` flags that forbid track copper on ``info``'s plane
    layers: every copper layer named, routable ones at cost 1.0 and plane
    layers at -1 (KRT's FORBIDDEN: obstacle-only, through-vias may span it).
    ``[]`` when there is nothing to forbid."""
    planes = set(info.get("layers") or [])
    copper = list(info.get("copper_layers") or [])
    if not planes or not copper:
        return []
    return (["--layers", *copper, "--layer-costs",
             *("-1" if layer in planes else "1.0" for layer in copper)])


def _track_nets_by_layer(pcb: Path | str) -> dict[str, dict[str, int]]:
    """``{layer: {net_name: n}}`` over the board's track ``segment`` / ``arc``
    items. Handles the three net forms a board carries: ``(net 4 "GND")``,
    name-only ``(net "GND")`` (SES import, KRT) and id-only ``(net 4)``
    (resolved through the board's net table; an unknown id stays ``#4``)."""
    try:
        text = Path(pcb).read_text(errors="replace")
    except OSError:
        return {}
    names = dict(re.findall(r'\n\s*\(net\s+(\d+)\s+"([^"]*)"\)', text))
    out: dict[str, dict[str, int]] = {}
    for m in re.finditer(r"\((?:segment|arc)\s", text):
        window = text[m.start():m.start() + 500]
        lm = re.search(r'\(layer\s+"([^"]+)"\)', window)
        if not lm or not lm.group(1).endswith(".Cu"):
            continue
        nm = re.search(r'\(net\s+(?:(\d+)\s*)?(?:"([^"]*)")?\s*\)', window)
        net = ""
        if nm:
            net = nm.group(2) if nm.group(2) is not None else names.get(
                nm.group(1), f"#{nm.group(1)}")
        per = out.setdefault(lm.group(1), {})
        per[net] = per.get(net, 0) + 1
    return out


def segments_by_layer(pcb: Path | str) -> dict[str, int]:
    """Track ``segment`` + ``arc`` counts per copper layer, off the board text."""
    return {layer: sum(per.values())
            for layer, per in sorted(_track_nets_by_layer(pcb).items())}


def plane_layer_report(info: dict, pcb_in: Path | str, pcb_out: Path | str | None, *,
                       allow_routing: bool, restricted: bool = True,
                       unrestricted_reason: str | None = None) -> dict:
    """The ``plane_layers`` block of a route result: which layers were treated
    as planes and why, whether the restriction applied, and what the routed
    board carries on them.

    ``signal_segments_on_plane_layers`` is the SR-1824 gate (0): tracks on a
    plane layer whose net is NOT one of that layer's own plane nets — the
    copper that cuts the pour. A track on the plane's own net (the 0.01 mm
    via-to-grid stub KRT leaves when it taps the plane) merges into the fill
    and is reported separately as ``plane_net_segments``. ``segments_added`` is
    every track the route added per plane layer, either kind."""
    layers = list(info.get("layers") or [])
    detail = info.get("detail") or {}
    rep: dict[str, Any] = {
        "layers": layers, "detail": detail, "rule": info.get("rule", RULE),
        "allow_plane_layer_routing": bool(allow_routing),
        "restricted": bool(layers) and not allow_routing and restricted,
    }
    if layers and not allow_routing and not restricted and unrestricted_reason:
        rep["unrestricted_reason"] = unrestricted_reason
    if pcb_out is not None and Path(pcb_out).exists():
        before, after = _track_nets_by_layer(pcb_in), _track_nets_by_layer(pcb_out)
        rep["segments_by_layer"] = {layer: sum(per.values())
                                    for layer, per in sorted(after.items())}
        rep["segments_added"] = {
            layer: sum(after.get(layer, {}).values()) - sum(before.get(layer, {}).values())
            for layer in layers}
        signal: dict[str, int] = {}
        own: dict[str, int] = {}
        for layer in layers:
            plane_nets = set((detail.get(layer) or {}).get("nets") or [])
            per = after.get(layer, {})
            own[layer] = sum(n for net, n in per.items() if net in plane_nets)
            signal[layer] = sum(n for net, n in per.items() if net not in plane_nets)
        rep["signal_segments_by_plane_layer"] = signal
        rep["plane_net_segments"] = own
        rep["signal_segments_on_plane_layers"] = sum(signal.values())
    return rep


def signal_tracks_added_by_net(info: dict, before: Path | str,
                               after: Path | str) -> dict[str, dict[str, int]]:
    """SR-2478 — ``{net: {layer: n}}``: the signal tracks ``after`` carries on
    ``info``'s plane layers beyond what ``before`` had there, per net. A signal
    track is the copper the SR-1824 gate counts (a track whose net is not one of
    that layer's own plane nets, see :func:`plane_layer_report`). ``{}`` when
    nothing was added, or when ``info`` names no plane layer.

    This is the one plane-layer guard both cooperative finishes share: the
    whole-residual batch puts these nets back to their Freerouting copper
    before it is judged, and the per-net fallback (SR-2472) refuses a net that
    has any."""
    layers = list(info.get("layers") or [])
    if not layers:
        return {}
    detail = info.get("detail") or {}
    a, b = _track_nets_by_layer(before), _track_nets_by_layer(after)
    out: dict[str, dict[str, int]] = {}
    for layer in layers:
        own = set((detail.get(layer) or {}).get("nets") or [])
        was, now = a.get(layer, {}), b.get(layer, {})
        for net, n in now.items():
            if net in own or n <= was.get(net, 0):
                continue
            out.setdefault(net, {})[layer] = n - was.get(net, 0)
    return {net: dict(sorted(per.items())) for net, per in sorted(out.items())}


def plane_layer_warning(rep: dict) -> str | None:
    """A warning when the routed board carries signal tracks on a plane layer
    (the opt-in, an engine that could not be restricted, or copper that was
    already there) — they cut the pour, so the plane may no longer fill; read
    ``unconnected_after`` before trusting it."""
    cut = {k: v for k, v in (rep.get("signal_segments_by_plane_layer") or {}).items() if v > 0}
    if not cut:
        return None
    return (f"signal tracks on plane layer(s) {cut} — they cut the pour, so the plane "
            "may no longer fill; allow_plane_layer_routing=False (the default) "
            "keeps the routers off plane layers")

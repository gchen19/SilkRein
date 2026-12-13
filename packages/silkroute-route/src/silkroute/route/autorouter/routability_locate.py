"""Locating a KRT probe failure on the board (SR-2041, item 4 of SR-1892).

KRT's ``route.py --verbose`` says *where* a search died and *which nets'* copper
sat next to it, but in router terms: a grid cell, a net name and a count
(``forward cell (631, 356, layer=0)`` / ``Blocking obstacles: XIN(1 pad),
GPIO17(2 track)``). An agent placing a board needs board terms: which pad, at
which millimetre, hemmed by which other pad or by which track.

This module does that translation and nothing else. It reads

* the net's verbose text block — the stuck cells and the nets adjacent to them,
  split by KRT into ``track`` and ``pad`` copper;
* KRT's ``JSON_SUMMARY`` ``blockers`` key — the nets whose already-committed
  copper the failed search ran into;
* the board the probe was given, and the board the probe wrote —

and resolves each name to the nearest matching object. A track that is in the
probe's output but not in its input was laid **by the probe itself**: that is
the difference between a placement fact and a routing-order effect, and it is
what the ``placement_bound`` verdict in :mod:`.routability_summary` turns on.

What this cannot do, because KRT does not say it: name the obstacle that closes
an escape corridor *away* from the stuck cell (KRT inspects only the cell's 8
neighbours), name a board outline or a keep-out as a blocker (a blocked cell
carries no owner unless a pad or a track put it there), or give the position of
a track at the moment of the failure (positions come from the probe's FINAL
copper, which a later rip-up may have moved).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

# "forward stuck (15 < 5000), backward=5000"
_STUCK_RE = re.compile(r"^\s*(forward|backward) stuck \((\d+) < \d+\)")
# "  forward cell (631, 356, layer=0): ok, 6/8 neighbors blocked"
_CELL_RE = re.compile(
    r"^\s*(forward|backward) cell \((-?\d+), (-?\d+), layer=(\d+)\): (\w+), "
    r"(\d+)/(\d+) neighbors blocked")
_BLOCKING_LINE_RE = re.compile(r"Blocking obstacles:\s*(.+)")
# One blocker token. KRT <= 0.21 printed a bare count ("SYS(1)"); since then it
# says which KIND of copper ("GPIO7(1 pad)", "GPIO17(2 track, 1 pad)"). The
# name is matched lazily up to a parenthesised COUNT group, so a KiCad
# auto-name with its own parentheses ("Net-(U1-PA0)(1 pad)") survives.
_BLOCKER_TOKEN_RE = re.compile(
    r"\s*(.+?)\((\d+ track(?:, \d+ pad)?|\d+ pad|\d+)\)\s*(?:,|$)")
_STATIC_LINE_RE = re.compile(r"Static blockers:\s*(.+)")
_LAYERS_RE = re.compile(r"Using \d+ routing layers: \[([^\]]*)\]")

# KRT's own default grid when the caller passes none.
_KRT_DEFAULT_GRID_MM = 0.1
# A named net whose nearest copper is further than this from the stuck cell is
# not the object KRT meant; say "unresolved" instead of pointing somewhere.
_ADJACENT_REACH_MM = 3.0
# Copper-to-copper joins (SR-2094). A point lands on a pad when it is inside the
# pad's rotated rectangle (the file's size); a disc of this radius when the
# board omits the size. Joins are only ever tested within ONE net.
_PAD_REACH_FALLBACK_MM = 0.3
_JOIN_TOL_MM = 0.005


def _on_pad(point, pad: dict) -> bool:
    dx, dy = point[0] - pad["pos"][0], point[1] - pad["pos"][1]
    half = pad.get("half")
    if not half:
        return math.hypot(dx, dy) <= _PAD_REACH_FALLBACK_MM + _JOIN_TOL_MM
    # World = R(-rot) . local (KiCad's y-down frame; see pdn_parse), so
    # local = R(+rot) . world offset.
    r = math.radians(pad.get("rot") or 0.0)
    c, s = math.cos(r), math.sin(r)
    lx, ly = dx * c - dy * s, dx * s + dy * c
    return abs(lx) <= half[0] + _JOIN_TOL_MM and abs(ly) <= half[1] + _JOIN_TOL_MM


def parse_blocker_tokens(text: str) -> dict[str, dict[str, int]]:
    """``"A(1 pad), B(2 track, 1 pad), C(3)"`` -> per-net copper counts.

    ``{"A": {"pad": 1}, "B": {"track": 2, "pad": 1}, "C": {"copper": 3}}`` —
    ``copper`` is the legacy bare count, whose kind KRT did not state.
    """
    out: dict[str, dict[str, int]] = {}
    for raw, counts in _BLOCKER_TOKEN_RE.findall(text):
        name = raw.strip()
        if not name:
            continue
        slot = out.setdefault(name, {})
        if counts.isdigit():
            slot["copper"] = slot.get("copper", 0) + int(counts)
            continue
        for part in counts.split(","):
            n, kind = part.split()
            slot[kind] = slot.get(kind, 0) + int(n)
    return out


@dataclass
class StuckCell:
    """One end of a failed search: the cell KRT could not expand from."""
    side: str                      # "forward" (source pad) | "backward" (target)
    cell: tuple[int, int, int]     # (gx, gy, layer index)
    iterations: int | None = None
    start_blocked: bool = False
    neighbors_blocked: tuple[int, int] = (0, 8)
    adjacent: dict[str, dict[str, int]] = field(default_factory=dict)


def parse_stuck_cells(block: str) -> list[StuckCell]:
    """The stuck cells in one net's verbose block, de-duplicated.

    KRT prints each diagnosis twice (probe + retry) and a net can be attempted
    several times; one record per ``(side, cell)`` with the adjacent counts
    taken at their maximum, so a repeat does not double the copper.
    """
    cells: dict[tuple, StuckCell] = {}
    last_iter: dict[str, int] = {}
    cur: StuckCell | None = None
    for line in block.splitlines():
        m = _STUCK_RE.match(line)
        if m:
            last_iter[m.group(1)] = int(m.group(2))
            continue
        m = _CELL_RE.match(line)
        if m:
            side = m.group(1)
            cell = (int(m.group(2)), int(m.group(3)), int(m.group(4)))
            cur = cells.setdefault((side, cell), StuckCell(side=side, cell=cell))
            cur.iterations = last_iter.get(side, cur.iterations)
            cur.start_blocked = cur.start_blocked or m.group(5) == "BLOCKED"
            nb = (int(m.group(6)), int(m.group(7)))
            if nb[0] >= cur.neighbors_blocked[0]:
                cur.neighbors_blocked = nb
            continue
        m = _BLOCKING_LINE_RE.search(line)
        if m and cur is not None:
            for net, counts in parse_blocker_tokens(m.group(1)).items():
                slot = cur.adjacent.setdefault(net, {})
                for kind, n in counts.items():
                    slot[kind] = max(slot.get(kind, 0), n)
    return list(cells.values())


def parse_static_blockers(block: str) -> dict:
    """KRT's ``Static blockers:`` line(s) -> ``{pads, tracks, zone_cells}``.

    ``pads`` is ``[(net, [ref...])]`` (refs empty when KRT wrote "(N pads)"),
    ``tracks`` the nets of copper KRT treats as pre-existing.
    """
    pads: list[tuple[str, list[str]]] = []
    tracks: list[str] = []
    zone_cells = 0
    for m in _STATIC_LINE_RE.finditer(block):
        for raw in m.group(1).split(";"):
            part = raw.strip()
            if part.startswith("pads:"):
                body = re.sub(r"\(\+\d+ more\)", "", part[len("pads:"):])
                # "<net> (<refs>)" joined by ", ". A net name may carry its own
                # parentheses ("unconnected-(U1-Pin_1-Pad1) (U1)"), so an entry
                # ends at the SPACE-preceded group that a separator follows.
                for net, inner in re.findall(r"(.*?) \(([^()]*)\)\s*(?:,\s*|$)", body):
                    refs = ([] if re.fullmatch(r"\d+ pads", inner.strip())
                            else [x.strip() for x in inner.split(",") if x.strip()])
                    if (net.strip(), refs) not in pads:
                        pads.append((net.strip(), refs))
            elif part.startswith("pre-existing tracks:"):
                body = re.sub(r"\(\+\d+ more\)", "", part[len("pre-existing tracks:"):])
                tracks += [t.strip() for t in body.split(",")
                           if t.strip() and t.strip() not in tracks]
            else:
                z = re.search(r"zone \((\d+) cells\)", part)
                if z:
                    zone_cells = max(zone_cells, int(z.group(1)))
    return {"pads": pads, "tracks": tracks, "zone_cells": zone_cells}


def routing_layers(stdout: str) -> list[str]:
    """Layer names in KRT's layer-index order, from its own banner line."""
    m = _LAYERS_RE.search(stdout)
    return re.findall(r"'([^']+)'", m.group(1)) if m else []


# --- board geometry ---------------------------------------------------------

def _r(v: float) -> float:
    return round(float(v), 4)


def _seg_key(net: str, layer: str, a, b) -> tuple:
    p, q = (_r(a[0]), _r(a[1])), (_r(b[0]), _r(b[1]))
    return (net, layer, *sorted((p, q)))


def _nearest_on_segment(p, a, b) -> tuple[float, tuple[float, float]]:
    ax, ay, bx, by = a[0], a[1], b[0], b[1]
    dx, dy = bx - ax, by - ay
    den = dx * dx + dy * dy
    t = 0.0 if den == 0 else max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / den))
    q = (ax + t * dx, ay + t * dy)
    return math.hypot(p[0] - q[0], p[1] - q[1]), q


class BoardGeometry:
    """Pads of the probed board plus the copper the probe left behind.

    ``origin`` on a track or via is ``"probe_laid"`` when it is in the probe's
    output and absent from its input, ``"pre_existing"`` when the input board
    already carried it.
    """

    def __init__(self, pads: list[dict], tracks: list[dict], vias: list[dict],
                 copper_layers: list[str], has_probe_output: bool):
        self.pads, self.tracks, self.vias = pads, tracks, vias
        self.copper_layers = copper_layers
        self.has_probe_output = has_probe_output
        self._pins_cache: dict[str, dict[tuple, list[dict]]] = {}

    @classmethod
    def load(cls, pcb: Path | str,
             probe_out: Path | str | None = None) -> BoardGeometry | None:
        """Parse the input board (and the probe's output, if it wrote one).
        ``None`` when the input cannot be parsed — the caller then reports
        names without coordinates rather than failing the diagnosis."""
        from silkroute.core.analysis.pdn_parse import _parse_pcb
        try:
            src = _parse_pcb(pcb)
        except Exception:
            return None
        names = src["net_names"]
        pads = [{"ref": p.ref, "pad": p.number, "net": names.get(p.net_id, ""),
                 "pos": (p.world_at[0], p.world_at[1]), "layers": list(p.layers),
                 "half": ((p.size_mm[0] / 2.0, p.size_mm[1] / 2.0)
                          if min(p.size_mm) > 0 else None),
                 "rot": p.rot_deg}
                for p in src["pads"].values()]

        def _copper(doc: dict, origin_of) -> tuple[list[dict], list[dict]]:
            nm = doc["net_names"]
            tr = [{"net": nm.get(t.net_id, ""), "layer": t.layer, "a": t.start,
                   "b": t.end, "width": t.width_mm,
                   "origin": origin_of(_seg_key(nm.get(t.net_id, ""), t.layer,
                                                t.start, t.end))}
                  for t in doc["tracks"]]
            vi = [{"net": nm.get(v.net_id, ""), "pos": v.at, "layers": list(v.layers),
                   "size": v.size_mm,
                   "origin": origin_of(("via", nm.get(v.net_id, ""),
                                        _r(v.at[0]), _r(v.at[1])))}
                  for v in doc["vias"]]
            return tr, vi

        tracks, vias = _copper(src, lambda _k: "pre_existing")
        have_out = False
        if probe_out is not None and Path(probe_out).exists():
            try:
                out = _parse_pcb(probe_out)
            except Exception:
                out = None
            if out is not None:
                have_out = True
                before = {_seg_key(t["net"], t["layer"], t["a"], t["b"]) for t in tracks}
                before |= {("via", v["net"], _r(v["pos"][0]), _r(v["pos"][1])) for v in vias}
                tracks, vias = _copper(
                    out, lambda k: "pre_existing" if k in before else "probe_laid")
        return cls(pads, tracks, vias, list(src["copper_layers"]), have_out)

    # -- queries --

    def net_pads(self, net: str) -> list[dict]:
        return [p for p in self.pads if p["net"] == net]

    @staticmethod
    def _on_layer(layers: list[str], layer: str | None) -> bool:
        return layer is None or layer in layers or "*.Cu" in layers

    def nearest_pads(self, point, *, net: str | None = None,
                     ref: str | None = None, layer: str | None = None,
                     exclude_net: str | None = None, k: int = 1) -> list[tuple[float, dict]]:
        cand = [(math.hypot(p["pos"][0] - point[0], p["pos"][1] - point[1]), p)
                for p in self.pads
                if (net is None or p["net"] == net)
                and (ref is None or p["ref"] == ref)
                and (exclude_net is None or p["net"] != exclude_net)
                and self._on_layer(p["layers"], layer)]
        cand.sort(key=lambda dp: dp[0])
        return cand[:k]

    def has_preexisting_copper(self, net: str) -> bool:
        return any(c["net"] == net and c["origin"] == "pre_existing"
                   for c in (*self.tracks, *self.vias))

    def _net_pins(self, net: str) -> dict[tuple, list[dict]]:
        """``{copper key: [pads that copper reaches through its own net]}``.

        Union-find over one net's tracks, vias and pads: a track end joins a
        track it lands on (same layer), a via it lands in, or a pad it lands
        on; a via joins a pad it sits in. Keys are ``("track", seg_key)`` and
        ``("via", x, y)`` — the same rounding a blocking object carries.
        """
        if net in self._pins_cache:
            return self._pins_cache[net]
        tracks = [t for t in self.tracks if t["net"] == net]
        vias = [v for v in self.vias if v["net"] == net]
        pads = [p for p in self.pads if p["net"] == net]
        nt, nv = len(tracks), len(vias)
        parent = list(range(nt + nv + len(pads)))

        def find(i: int) -> int:
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        def join(i: int, j: int) -> None:
            parent[find(i)] = find(j)

        for i, t in enumerate(tracks):
            for end in (t["a"], t["b"]):
                for j, u in enumerate(tracks):
                    if j != i and u["layer"] == t["layer"] and _nearest_on_segment(
                            end, u["a"], u["b"])[0] <= u["width"] / 2 + _JOIN_TOL_MM:
                        join(i, j)
                for j, v in enumerate(vias):
                    if math.hypot(end[0] - v["pos"][0], end[1] - v["pos"][1]) <= (
                            (v["size"] or 2 * _PAD_REACH_FALLBACK_MM) / 2 + _JOIN_TOL_MM):
                        join(i, nt + j)
                for k, p in enumerate(pads):
                    if self._on_layer(p["layers"], t["layer"]) and _on_pad(end, p):
                        join(i, nt + nv + k)
        for j, v in enumerate(vias):
            for k, p in enumerate(pads):
                if _on_pad(v["pos"], p):
                    join(nt + j, nt + nv + k)

        by_root: dict[int, list[dict]] = {}
        for k, p in enumerate(pads):
            by_root.setdefault(find(nt + nv + k), []).append(p)
        out: dict[tuple, list[dict]] = {}
        for i, t in enumerate(tracks):
            out[("track", _seg_key(net, t["layer"], t["a"], t["b"]))] = \
                by_root.get(find(i), [])
        for j, v in enumerate(vias):
            out[("via", _r(v["pos"][0]), _r(v["pos"][1]))] = by_root.get(find(nt + j), [])
        self._pins_cache[net] = out
        return out

    def pads_reached(self, obj: dict) -> list[dict]:
        """The pads a located track / via reaches through copper of its own
        net (``[]`` when the object cannot be matched to the board's copper)."""
        net = obj.get("net") or ""
        if obj.get("kind") == "track" and obj.get("segment_mm") and obj.get("layer"):
            a, b = obj["segment_mm"]
            key = ("track", _seg_key(net, obj["layer"], a, b))
        elif obj.get("kind") == "via" and obj.get("pos_mm"):
            key = ("via", _r(obj["pos_mm"][0]), _r(obj["pos_mm"][1]))
        else:
            return []
        return self._net_pins(net).get(key, [])

    def nearest_copper(self, point, net: str,
                       layer: str | None = None) -> dict | None:
        """Nearest track or via of ``net`` to ``point`` (optionally one layer)."""
        best: dict | None = None
        for t in self.tracks:
            if t["net"] != net or (layer is not None and t["layer"] != layer):
                continue
            d, q = _nearest_on_segment(point, t["a"], t["b"])
            if best is None or d < best["distance_mm"]:
                best = {"kind": "track", "distance_mm": d, "pos": q, "layer": t["layer"],
                        "segment_mm": [[_r(t["a"][0]), _r(t["a"][1])],
                                       [_r(t["b"][0]), _r(t["b"][1])]],
                        "origin": t["origin"]}
        for v in self.vias:
            if v["net"] != net or not self._on_layer(v["layers"], layer):
                continue
            d = math.hypot(v["pos"][0] - point[0], v["pos"][1] - point[1])
            if best is None or d < best["distance_mm"]:
                best = {"kind": "via", "distance_mm": d, "pos": v["pos"],
                        "layer": layer or (v["layers"][0] if v["layers"] else None),
                        "origin": v["origin"]}
        return best


# --- the translation --------------------------------------------------------

def _pos(p) -> list[float]:
    return [round(float(p[0]), 4), round(float(p[1]), 4)]


def _pad_object(net: str, d: float, pad: dict, layer: str | None, evidence: str) -> dict:
    return {"kind": "pad", "net": net, "ref": pad["ref"], "pad": pad["pad"],
            "pos_mm": _pos(pad["pos"]), "layer": layer, "origin": "footprint",
            "distance_mm": round(d, 3), "evidence": evidence}


def _unresolved(kind: str, net: str, evidence: str, why: str) -> dict:
    return {"kind": kind, "net": net, "ref": None, "pad": None, "pos_mm": None,
            "layer": None, "origin": "footprint" if kind == "pad" else "unknown",
            "distance_mm": None, "evidence": evidence, "unresolved": why}


def _track_object(net: str, hit: dict, evidence: str) -> dict:
    out = {"kind": hit["kind"], "net": net, "ref": None, "pad": None,
           "pos_mm": _pos(hit["pos"]), "layer": hit["layer"],
           "origin": hit["origin"], "distance_mm": round(hit["distance_mm"], 3),
           "evidence": evidence}
    if "segment_mm" in hit:
        out["segment_mm"] = hit["segment_mm"]
    return out


class _Locator:
    """The working state of one :func:`locate_failure` call."""

    def __init__(self, net: str, geom: BoardGeometry | None, step: float,
                 layer_names: list[str]):
        self.net, self.geom, self.step, self.layer_names = net, geom, step, layer_names
        self.stuck_at: list[dict] = []
        self.objects: list[dict] = []
        self.anchors: list = []
        self.stuck_refs: set = set()
        self._seen: set = set()

    def add(self, obj: dict) -> None:
        key = (obj["kind"], obj["net"], obj["ref"], obj["pad"],
               tuple(obj["pos_mm"]) if obj["pos_mm"] else None)
        if key not in self._seen:
            self._seen.add(key)
            self.objects.append(obj)

    def add_track(self, bnet: str, anchors: list, layer: str | None, evidence: str,
                  reach: float | None, beside_pad: bool = False) -> None:
        geom, hit = self.geom, None
        if geom is not None:
            for a in anchors:
                h = geom.nearest_copper(a, bnet, layer)
                if h and (hit is None or h["distance_mm"] < hit["distance_mm"]):
                    hit = h
        if hit is not None and (reach is None or hit["distance_mm"] <= reach):
            obj = _track_object(bnet, hit, evidence)
        else:
            obj = _unresolved(
                "track", bnet, evidence,
                "no board to resolve against" if geom is None
                else "the probe wrote no output board" if not geom.has_probe_output
                else "no copper of this net near the failure in the probe's final "
                     "output (ripped or re-routed after the failure)")
            # KRT said TRACK. A net with no copper on the board the probe was
            # given can only have got one from the probe.
            if geom is not None and not geom.has_preexisting_copper(bnet):
                obj["origin"] = "probe_laid"
        if beside_pad:
            # KRT counted a PAD of this net at the same cell: the track is that
            # pin's own escape, sitting where its pad already blocks.
            obj["beside_its_own_pad"] = True
        self.add(obj)

    def stuck_cell(self, c: StuckCell) -> None:
        geom = self.geom
        gx, gy, li = c.cell
        point = (gx * self.step, gy * self.step)
        self.anchors.append(point)
        layer = self.layer_names[li] if 0 <= li < len(self.layer_names) else None
        own = geom.nearest_pads(point, net=self.net, layer=layer) if geom else []
        # A stuck cell is the pad the search started from; a nearest own pad
        # further away than a pad's reach means the frame is off — do not name.
        own_pad = own[0][1] if own and own[0][0] <= _ADJACENT_REACH_MM else None
        if own_pad:
            self.stuck_refs.add(own_pad["ref"])
        self.stuck_at.append({
            "side": "source" if c.side == "forward" else "target",
            "pos_mm": _pos(point), "layer": layer,
            "component": own_pad["ref"] if own_pad else None,
            "pad": own_pad["pad"] if own_pad else None,
            "iterations": c.iterations,
            "neighbors_blocked": list(c.neighbors_blocked),
            "start_blocked": c.start_blocked,
        })
        for bnet, counts in c.adjacent.items():
            if bnet == self.net:        # the net's own copper is not its blocker
                continue
            for kind, n in counts.items():
                self._adjacent(bnet, kind, n, point, layer, bool(counts.get("pad")))

    def _adjacent(self, bnet: str, kind: str, n: int, point, layer: str | None,
                  has_pad: bool) -> None:
        geom, evidence = self.geom, "adjacent_to_stuck_cell"
        if kind == "track":
            self.add_track(bnet, [point], layer, evidence, _ADJACENT_REACH_MM,
                           beside_pad=has_pad)
            return
        hits = (geom.nearest_pads(point, net=bnet, layer=layer, k=n)
                if geom and kind == "pad" else [])
        hits = [h for h in hits if h[0] <= _ADJACENT_REACH_MM]
        for d, pad in hits:
            self.add(_pad_object(bnet, d, pad, layer, evidence))
        if not hits:
            self.add(_unresolved(
                kind, bnet, evidence,
                "KRT gave a count without saying pad or track" if kind == "copper"
                else "no board to resolve against" if geom is None
                else "no pad of this net within reach of the stuck cell"))

    def static(self, static: dict) -> None:
        geom, evidence = self.geom, "static_blockers"
        for bnet, refs in static["pads"]:
            for ref in (refs or [None]):
                hit = None
                for a in self.anchors:
                    h = (geom.nearest_pads(a, net=bnet or None, ref=ref,
                                           exclude_net=self.net) if geom else [])
                    if h and (hit is None or h[0][0] < hit[0]):
                        hit = h[0]
                if hit is not None:
                    self.add(_pad_object(hit[1]["net"], hit[0], hit[1], None, evidence))
                    continue
                obj = _unresolved("pad", bnet, evidence,
                                  "no board to resolve against" if geom is None
                                  else "no stuck cell or matching pad to measure from")
                obj["ref"] = ref
                self.add(obj)
        for bnet in static["tracks"]:
            self.add_track(bnet, self.anchors, None, evidence, None)
        if static["zone_cells"]:
            obj = _unresolved("keepout_zone", "", evidence,
                              "KRT reports a blocked-cell count for the zone, not its position")
            obj["cells"] = static["zone_cells"]
            self.add(obj)

    def committed(self, summary_blockers: list[dict]) -> None:
        for entry in summary_blockers or []:
            for b in entry.get("blocked_by") or []:
                bnet = b.get("net") if isinstance(b, dict) else None
                if not isinstance(bnet, str) or any(
                        o["net"] == bnet and o["kind"] in ("track", "via")
                        for o in self.objects):
                    continue
                self.add_track(bnet, self.anchors, None, "committed_copper", None)


def locate_failure(net: str, block: str, summary_blockers: list[dict],
                   geom: BoardGeometry | None, *, grid_step: float | None,
                   layers: list[str]) -> dict:
    """Board-frame location of one failed net.

    Returns ``{"net_pads", "stuck_at", "blocking_objects"}``:

    * ``net_pads`` — every pad of the net ``[{component, pad, pos_mm}]`` (what
      a single-ended failure leaves unconnected); ``[]`` without a board.
    * ``stuck_at`` — where the search died: ``{side, pos_mm, layer, component,
      pad, iterations, neighbors_blocked}``. ``side`` is ``"source"`` or
      ``"target"``; ``component``/``pad`` name the net's own pad at that cell.
    * ``blocking_objects`` — each named blocker as ``{kind, net, ref, pad,
      pos_mm, layer, origin, distance_mm, evidence[, segment_mm][, same_footprint]
      [, unresolved]}``. ``kind`` is ``pad`` | ``track`` | ``via`` |
      ``keepout_zone`` | ``copper`` (legacy count, kind not stated);
      ``origin`` is ``footprint`` | ``probe_laid`` | ``pre_existing`` |
      ``unknown``; ``evidence`` is ``adjacent_to_stuck_cell`` (KRT found it in
      the stuck cell's neighbourhood), ``static_blockers`` (KRT's static sweep
      of the blocked frontier) or ``committed_copper`` (KRT's ``blockers``
      summary: copper already committed when the search ran — any one of the
      listed nets may be the decisive one). An adjacent track whose net also
      has a PAD at that cell carries ``beside_its_own_pad`` — the neighbouring
      pin's own escape, where the pad blocks with or without it. A located
      track or via carries ``same_footprint`` too: whether it reaches, through
      copper of its own net, a pad of the stuck pad's own part — and if so
      ``of_pin: {ref, pad}`` names that pin (SR-2094).
    """
    loc = _Locator(net, geom, grid_step or _KRT_DEFAULT_GRID_MM,
                   layers or (geom.copper_layers if geom else []))
    for c in parse_stuck_cells(block):
        loc.stuck_cell(c)
    if not loc.anchors and geom:
        loc.anchors = [p["pos"] for p in geom.net_pads(net)]
    loc.static(parse_static_blockers(block))
    loc.committed(summary_blockers)

    for obj in loc.objects:
        if obj["kind"] == "pad" and obj["ref"] and loc.stuck_refs:
            obj["same_footprint"] = obj["ref"] in loc.stuck_refs
        elif (obj["kind"] in ("track", "via") and geom is not None
              and loc.stuck_refs and obj.get("pos_mm")):
            # SR-2094: a track that reaches a pin of the stuck pad's OWN part
            # through its own net is that pin's escape, not another part's.
            own = [p for p in geom.pads_reached(obj) if p["ref"] in loc.stuck_refs]
            obj["same_footprint"] = bool(own)
            if own:
                obj["of_pin"] = {"ref": own[0]["ref"], "pad": own[0]["pad"]}
    loc.objects.sort(key=lambda o: (o["distance_mm"] is None, o["distance_mm"] or 0.0))
    net_pads = ([{"component": p["ref"], "pad": p["pad"], "pos_mm": _pos(p["pos"])}
                 for p in geom.net_pads(net)] if geom else [])
    return {"net_pads": net_pads, "stuck_at": loc.stuck_at,
            "blocking_objects": loc.objects}

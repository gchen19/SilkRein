"""Pose the radio corner of a board: antenna, matching chain and SoC as one block.

:func:`plan_rf_frontend` answers "where do the antenna, its matching parts and
the radio go, and what must the board declare for them". Given a circuit spec
with a radio, a chain of two-terminal parts and an antenna, it walks the chain
from the radio's ANT pin to the antenna and returns the same spec with

* the antenna in a board corner, in the arrangement of the vendor's evaluation
  board (body along the short edge, FEED pad toward the ground plane);
* ``board.keepouts`` for the catalog's copper-free rectangle on every copper
  layer, with a lane for the feed;
* the matching parts in line between the radio and the feed, each shunt part
  with its signal pad on the line and its ground pad beside it, and the radio
  turned so that its ANT pin faces the line;
* 50 ohm targets on the line's nets and an ``rf.antennas`` entry to grade.

The poses are ``pcb_at_mm`` / ``pcb_rotation_deg``, which the board placer holds
(:mod:`silkrein.layout.authoring.pcb.explicit_pose_hold`), so the rest of the
board is placed around the block and the placer itself needs no knowledge of
antennas. Without this the placer puts a chip antenna wherever it packs, which
is a wrong board that no error reports.

What it does not do: choose matching values, solve anything, or accept a front
end with an active part (FEM, switch, balun) in the chain: such a chain is
refused with the part named.

Geometry is done in a corner frame: the origin is the board corner, X runs along
the matching row away from the corner, Y away from the edge the row runs beside.
The antenna's body lies along Y at the corner, its feed leaves toward +Y, turns
once and becomes the row. The two ways to lay that frame on a corner are the two
candidates every corner has. The placement half is :mod:`.rf_frontend_place`.
"""
from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any

from .rf_frontend_ground import segment_gap
from .rf_frontend_place import CORNERS, RUNS, place_chain

#: Impedance of the line between the matching parts.
_Z0 = 50.0
_UFL_NAMES = {"UFL", "IPEX", "MHF", "UFLRSMT1"}
#: A longer board edge than this is a size typed in the wrong unit.
_MAX_BOARD_MM = 1000.0
#: A satellite centred this close to the RF line gets a ground via of its own.
_NEAR_LINE_MM = 1.5


class FrontendError(ValueError):
    """The chain or the board cannot be planned; the message says what to change."""


@dataclass
class Chain:
    """The walk from the radio to the antenna.

    ``nets`` runs from the radio's ANT net to the antenna's feed net;
    ``series[i] = (ref, pad on nets[i], pad on nets[i+1])``; ``shunts[i]`` and
    ``branches[i]`` hang on ``nets[i]`` as ``(ref, pad on the net, other pad)``,
    a branch also carrying the net it leads to and the connector behind it."""
    nets: list[str]
    series: list[tuple[str, str, str]]
    shunts: list[list[tuple[str, str, str]]]
    branches: list[list[dict]]
    ant_pin: str
    feed_pin: str
    warnings: list[str] = field(default_factory=list)


def _is_ground(name: str, ground_nets) -> bool:
    if ground_nets is not None:
        return name in ground_nets
    from silkrein.layout.authoring.pcb.placer_anchor_geom import _is_ground_net
    return _is_ground_net(name)


class _Netlist:
    """The spec's nets, read both ways."""

    def __init__(self, circuit, ground_nets) -> None:
        self.parts = {p.ref: p for p in circuit.parts}
        self.nets: dict[str, list[tuple[str, str]]] = {
            n.name: [(str(r), str(p)) for r, p in n.nodes] for n in circuit.nets}
        self.pins: dict[str, dict[str, str]] = {}
        for name, nodes in self.nets.items():
            for ref, pin in nodes:
                self.pins.setdefault(ref, {})[pin] = name
        if ground_nets is not None:
            if not isinstance(ground_nets, list | tuple) or not ground_nets or not all(
                    isinstance(n, str) for n in ground_nets):
                msg = f"ground_nets must be a list of net names, got {ground_nets!r}"
                raise FrontendError(msg)
            missing = sorted(set(ground_nets) - set(self.nets))
            if missing:
                msg = f"ground_nets {missing} are not nets of this spec"
                raise FrontendError(msg)
        self.ground = {n for n in self.nets if _is_ground(n, ground_nets)}

    def two_terminal(self, ref: str) -> tuple | None:
        """``((pad, net), (pad, net))`` of a part with exactly two pads."""
        from silkrein.parts.authoring.pcb.footprint_registry import catalog_entry
        pins = self.pins.get(ref) or {}
        if len(pins) != 2 or len({n for n, *_ in catalog_entry(self.parts[ref])["pads"]}) != 2:
            return None
        return tuple(pins.items())

    def edges(self, net: str, skip) -> list[tuple[str, str, str, str]]:
        """``(ref, pad here, pad there, net there)`` for each two-terminal part."""
        out = []
        for ref, pad in self.nets[net]:
            ends = self.two_terminal(ref) if ref not in skip else None
            if ends is None:
                continue
            (p0, n0), (p1, n1) = ends
            there = (p1, n1) if p0 == pad else (p0, n0)
            if there[1] != net:
                out.append((ref, pad, *there))
        return out


def _soc_pin(nl: _Netlist, soc_ref: str, ant_pin: str | None, ant_net: str | None) -> tuple:
    pins = nl.pins.get(soc_ref) or {}
    if nl.two_terminal(soc_ref) is not None:
        msg = f"soc_ref {soc_ref!r} is a two-terminal part, not a radio"
        raise FrontendError(msg)
    if ant_pin is not None:
        if str(ant_pin) not in pins:
            msg = (f"{soc_ref} pin {ant_pin!r} is on no net of this spec; name the ANT pin "
                   "by its pad number")
            raise FrontendError(msg)
        net = pins[str(ant_pin)]
        if ant_net is not None and ant_net != net:
            msg = f"{soc_ref}.{ant_pin} is on net {net!r}, not on ant_net {ant_net!r}"
            raise FrontendError(msg)
        return str(ant_pin), net
    on = sorted(p for p, n in pins.items() if n == ant_net)
    if len(on) != 1:
        msg = f"ant_net {ant_net!r} reaches {soc_ref} on pins {on}; pass ant_pin"
        raise FrontendError(msg)
    return on[0], str(ant_net)


def _find_path(nl: _Netlist, start: str, goals: set[str], soc_ref: str,
               antenna_ref: str) -> list[tuple]:
    """Breadth-first over series parts from ``start`` to a net in ``goals``."""
    skip = {soc_ref, antenna_ref}
    prev: dict[str, tuple | None] = {start: None}
    queue = [start]
    while queue:
        net = queue.pop(0)
        if net in goals:
            path: list[tuple] = []
            while prev[net] is not None:
                step = prev[net]
                path.append(step)
                net = step[0]
            return path[::-1]
        for ref, here, there, far in nl.edges(net, skip):
            soc_again = any(r == soc_ref for r, _ in nl.nets[far])
            if far in prev or far in nl.ground or soc_again:
                continue
            prev[far] = (net, ref, here, there, far)
            queue.append(far)
    blocked = sorted({r for n in prev for r, _ in nl.nets[n]
                      if r not in skip and nl.two_terminal(r) is None})
    why = (f"; {blocked} on those nets are not two-terminal parts, and only a chain of "
           "two-terminal parts is planned" if blocked else "")
    msg = (f"no chain of series parts leads from net {start!r} to {antenna_ref}: the walk "
           f"reaches {sorted(prev)}{why}")
    raise FrontendError(msg)


def walk_chain(nl: _Netlist, soc_ref: str, ant_pin: str, ant_net: str,
               antenna_ref: str, feed_pin: str | None) -> Chain:
    """The matching chain, every series, shunt and branch part named."""
    ant_pins = nl.pins.get(antenna_ref) or {}
    if feed_pin is not None:
        if feed_pin not in ant_pins:
            msg = f"{antenna_ref}: FEED pad {feed_pin!r} is on no net"
            raise FrontendError(msg)
        goals = {ant_pins[feed_pin]}
    else:
        goals = {n for n in ant_pins.values() if n not in nl.ground}
        if len(goals) != 1:
            msg = f"{antenna_ref}: expected one signal net, found {sorted(goals)}"
            raise FrontendError(msg)
    path = _find_path(nl, ant_net, goals, soc_ref, antenna_ref)
    if not path:
        msg = (f"{soc_ref} meets {antenna_ref} directly on net {ant_net!r}: put at least one "
               "series part between them (0 ohm will do) so that the board can be tuned")
        raise FrontendError(msg)
    nets = [ant_net, *(step[4] for step in path)]
    series = [(step[1], step[2], step[3]) for step in path]
    chain = Chain(nets=nets, series=series, shunts=[], branches=[], ant_pin=ant_pin,
                  feed_pin=next(p for p, n in ant_pins.items() if n == nets[-1]))
    used = {soc_ref, antenna_ref, *(s[0] for s in series)}
    for net in nets:
        _hangers(nl, net, used, chain)
    return chain


def _hangers(nl: _Netlist, net: str, used: set[str], chain: Chain) -> None:
    """Sort what else sits on ``net`` into shunts, branches and strays."""
    shunts, branches = [], []
    for ref, here, there, far in nl.edges(net, used):
        if ref in used:
            continue
        used.add(ref)
        if far in chain.nets:
            i, j = sorted((chain.nets.index(net), chain.nets.index(far)))
            across = ", ".join(s[0] for s in chain.series[i:j])
            msg = (f"{ref} bridges {net!r} and {far!r}, across {across}: parallel or "
                   "feedback parts are not planned")
            raise FrontendError(msg)
        if far in nl.ground:
            shunts.append((ref, here, there))
            continue
        leaf = [r for r, _ in nl.nets[far] if r != ref]
        # a branch that ends on a posed part, or runs on through another passive, has no end
        ends = (len(leaf) == 1 and leaf[0] not in used
                and all(e[3] in nl.ground for e in nl.edges(far, {ref})))
        used.update(leaf)
        branches.append({"ref": ref, "pad": here, "far_pad": there, "net": far,
                         "leaf": leaf[0] if ends else None})
        if not ends:
            chain.warnings.append(
                f"{ref} branches off {net!r} to {far!r}, which holds {leaf or 'nothing'}: "
                f"only a branch that ends on one more part is posed whole; {ref} is posed, "
                "what follows it is not")
    chain.shunts.append(shunts)
    chain.branches.append(branches)
    stray = sorted({r for r, _ in nl.nets[net]} - used)
    if stray:
        chain.warnings.append(
            f"{stray} also sit on RF net {net!r} and are not posed: each is a stub on a "
            "50 ohm line")


# --- the antenna's side of the argument ---------------------------------------

def _antenna_kind(nl: _Netlist, ref: str, antenna_mpn: str | None) -> tuple[str, Any]:
    """``("connector", None)`` or ``("chip", catalog entry)``."""
    from silkrein.em.openems.chip_antenna import resolve_entry

    part = nl.parts[ref]
    if antenna_mpn is not None and not isinstance(antenna_mpn, str):
        msg = f"antenna_mpn must be a part number or 'u.fl', got {antenna_mpn!r}"
        raise FrontendError(msg)
    name = (antenna_mpn if antenna_mpn is not None else part.value) or ""
    token = "".join(c for c in name.upper() if c.isalnum())
    if token in _UFL_NAMES or (antenna_mpn is None
                               and part.footprint.startswith("Connector_Coaxial:")):
        if not nl.ground & set((nl.pins.get(ref) or {}).values()):
            msg = (f"{ref}: a coaxial connector needs its shell on a ground net, and none of "
                   f"{ref}'s pads is; for a chip antenna pass its catalog part number")
            raise FrontendError(msg)
        return "connector", None
    try:
        return "chip", resolve_entry(name)
    except (KeyError, ValueError) as exc:
        msg = (f"{part.ref}: {exc}. Pass antenna_mpn as a catalog part number, or 'u.fl' "
               "for a coaxial connector")
        raise FrontendError(msg) from exc


def _chip_terminals(part, entry) -> str:
    """The FEED pad, after every reason this arrangement would not fit the part."""
    from silkrein.em.openems import chip_element
    from silkrein.em.openems.chip_antenna_static import chip_land_mismatch
    from silkrein.layout.authoring.pcb.footprint_geom import courtyard_offset_rect
    from silkrein.parts.authoring.pcb.footprint_registry import catalog_entry

    gc = entry.ground_clearance
    if gc is None or gc.length_mm is None or gc.width_mm is None:
        msg = (f"{entry.mpn}: the catalog records no full ground clearance, so its keepout "
               "cannot be drawn")
        raise FrontendError(msg)
    locs = [str(x).lower() for x in ((entry.mounting or {}).get("locations") or [])]
    if "corner" not in locs:
        msg = (f"{entry.mpn}: the vendor's mounting location is {locs or 'not recorded'}, "
               "and only a corner arrangement is planned")
        raise FrontendError(msg)
    if chip_element.fed_at_the_corner(entry.id):
        msg = (f"{entry.mpn}: the vendor feeds it at the board's corner, and only a part fed from "
               "its inner end is planned")
        raise FrontendError(msg)
    terms = (entry.feed or {}).get("terminals") or {}
    feeds = [str(k) for k, fn in terms.items() if "feed" in str(fn).lower()]
    rest = [str(fn) for k, fn in terms.items() if str(k) not in feeds]
    pads = {n for n, *_ in catalog_entry(part)["pads"]}
    if len(feeds) != 1 or len(terms) != 2 or not rest[0].upper().startswith("NC"):
        msg = (f"{entry.mpn}: terminals {terms} are not one FEED and one NC pad; its "
               "arrangement is not planned")
        raise FrontendError(msg)
    if set(map(str, terms)) != pads:
        msg = (f"{part.ref}: footprint {part.footprint} has pads {sorted(pads)}, the catalog "
               f"part has terminals {sorted(map(str, terms))}")
        raise FrontendError(msg)
    wrong = chip_land_mismatch(courtyard_offset_rect(part, rot_deg=0.0, clearance_mm=0.0),
                               entry, part.ref)
    if wrong:
        raise FrontendError(wrong)
    return feeds[0]


def _far_pad_trace(ref: str, entry) -> list[str]:
    from silkrein.em.openems import chip_element
    if not chip_element.has_far_pad_trace(entry.id):
        return []
    text = (f"{ref}: {entry.mpn}'s vendor has a printed trace on the far pad that is part of the "
            "antenna; the plan does not draw it, so copy it from the datasheet")
    return [text]


# --- the board block ----------------------------------------------------------

def _check_board(board: dict) -> None:
    layers, targets = board.get("layers", 2), board.get("impedance_targets") or []
    if isinstance(layers, bool) or not isinstance(layers, int):
        msg = f"board.layers must be a whole number, got {layers!r}"
        raise FrontendError(msg)
    if not isinstance(targets, list) or not all(isinstance(t, dict) for t in targets):
        msg = f"board.impedance_targets must be a list of {{net, z0}} dicts, got {targets!r}"
        raise FrontendError(msg)


def _board_rect(board: dict) -> tuple[float, float, float, float]:
    shaped = next((k for k in ("outline_polygon", "corner_radius_mm", "cutouts")
                   if board.get(k)), None)
    if shaped:
        msg = f"board.{shaped}: only a rectangular board (size_mm) is planned"
        raise FrontendError(msg)
    size = board.get("size_mm")
    ok = (isinstance(size, list | tuple) and len(size) == 2
          and all(_number(v) and 0 < v <= _MAX_BOARD_MM for v in size))
    if not ok:
        msg = (f"the board needs a size in mm, at most {_MAX_BOARD_MM:g} a side: "
               f"board.size_mm is {size!r}; pass board_size_mm=[width, height]")
        raise FrontendError(msg)
    origin = board.get("origin_mm") or (0.0, 0.0)
    if not isinstance(origin, list | tuple) or len(origin) != 2 or not all(map(_number, origin)):
        msg = f"board.origin_mm must be [x, y] in mm, got {origin!r}"
        raise FrontendError(msg)
    x0, y0 = origin
    return float(x0), float(y0), float(x0) + float(size[0]), float(y0) + float(size[1])


def _impedance(board: dict, nets: list[str], warnings: list[str]) -> list[str]:
    """Declare 50 ohm on ``nets``; a target the caller wrote is kept."""
    targets = list(board.get("impedance_targets") or [])
    have = {t.get("net") for t in targets}
    added = [n for n in nets if n not in have]
    board["impedance_targets"] = [*targets, *({"net": n, "z0": _Z0} for n in added)]
    board["controlled_impedance"] = True
    # "height" would move the fab's published dielectric to suit a default width.
    board.setdefault("impedance_solve", "width")
    if not board.get("fab_profile"):
        warnings.append("board.fab_profile is not set, so the 50 ohm width is solved on a "
                        "generic stackup; name the fab's profile")
    return added


def _line_width(spec: dict, nets: list[str], feed_net: str) -> dict:
    """The width the build will give the feed, and each net's own (a caller's
    target may differ from 50 ohm), or why there is none."""
    from silkrein.core.authoring.board_spec import solve_impedance_stackup
    from silkrein.parts.authoring.pcb.spec_parse import parse_spec
    try:
        solved = solve_impedance_stackup(parse_spec(spec, strict=False).board)
    except ValueError as exc:
        return {"width_mm": None, "reason": str(exc)}
    rows = {t.get("net"): t for t in solved["targets"]}
    row = rows.get(feed_net, {})
    return {"width_mm": row.get("width_mm"), "z0_ohm": row.get("achieved_z0_ohm"),
            "layer": row.get("layer", "F.Cu"),
            "widths_mm": {n: rows[n].get("width_mm") for n in nets if n in rows}}


def _write_keepouts(board: dict, ref: str, placed, clearance, feed_net: str,
                    line_mm: float) -> list[dict]:
    """The clearance (no pour, no vias, every copper layer) and, beside the feed's
    lane, the areas that bar tracks as well."""
    def row(name: str, rect, tracks: str) -> dict:
        return {"name": name, "rect_mm": [round(v, 4) for v in rect], "layers": "all_copper",
                "tracks": tracks, "vias": "not_allowed", "pads": "allowed",
                "copperpour": "not_allowed", "footprints": "allowed",
                "allow_nets": [feed_net]}

    rows = [row(f"{ref}_CLEARANCE", placed.keepout, "allowed")]
    rows += [row(f"{ref}_NO_TRACKS_{i}", r, "not_allowed")
             for i, r in enumerate(placed.track_bars(clearance, line_mm), 1)]
    names = {r["name"] for r in rows}
    kept = [k for k in board.get("keepouts") or [] if k.get("name") not in names]
    board["keepouts"] = [*kept, *rows]
    return rows


def _band_of(entry, f0_hz, band_hz) -> tuple[float | None, list | None]:
    """``(f0, band)`` for the ``rf.antennas`` row: the catalog's, or the caller's
    when the part covers it. A frequency typed in MHz or GHz is outside every band."""
    rows = [(b.f_low_mhz * 1e6, b.f_high_mhz * 1e6,
             (b.center_mhz or (b.f_low_mhz + b.f_high_mhz) / 2.0) * 1e6)
            for b in entry.bands if b.f_low_mhz and b.f_high_mhz]
    if not rows:
        return f0_hz, band_hz
    lo, hi = band_hz or (f0_hz, f0_hz) if f0_hz or band_hz else (None, None)
    held = [r for r in rows if lo is None or (r[0] <= hi and lo <= r[1])]
    if f0_hz is not None:
        held = [r for r in held if r[0] <= f0_hz <= r[1] and lo <= f0_hz <= hi]
    if not held:
        asked = f"f0_hz={f0_hz!r}, band_hz={band_hz!r}"
        msg = (f"{entry.mpn} covers {[[a, b] for a, b, _ in rows]} Hz, and {asked} does not "
               "lie there (both are in Hz, and f0_hz must lie in band_hz)")
        raise FrontendError(msg)
    low, high, centre = min(held, key=lambda r: abs(r[2] - 2.45e9))
    band = list(band_hz) if band_hz else [low, high]
    if f0_hz is None:
        f0_hz = centre if band[0] <= centre <= band[1] else (band[0] + band[1]) / 2.0
    return f0_hz, band


def _write_antenna(spec: dict, ref: str, entry, f0_hz, band_hz) -> dict:
    row = {"ref": ref, "f0_hz": f0_hz, "band_hz": band_hz, "mpn": entry.mpn}
    rf = dict(spec.get("rf") or {})
    # the further bands the spec had declared for it stay declared (#924)
    if also := next((a.get("also_bands") for a in rf.get("antennas") or []
                     if a.get("ref") == ref), None):
        row["also_bands"] = also
    rf["antennas"] = [*(a for a in rf.get("antennas") or [] if a.get("ref") != ref), row]
    spec["rf"] = rf
    return row


# --- entry point ---------------------------------------------------------------

def _check_args(spec, antenna_ref, soc_ref, ant_pin, ant_net, corner, run) -> None:
    if not isinstance(spec, dict) or not all(
            isinstance(spec.get(k), list) and spec[k] and all(isinstance(r, dict) for r in spec[k])
            for k in ("parts", "nets")):
        msg = "spec must be a circuit spec dict whose 'parts' and 'nets' are lists of dicts"
        raise FrontendError(msg)
    if not isinstance(spec.get("board") or {}, dict):
        msg = f"spec 'board' must be a dict, got {spec['board']!r}"
        raise FrontendError(msg)
    refs = [str(p.get("ref")) for p in spec["parts"]]
    for name, ref in (("antenna_ref", antenna_ref), ("soc_ref", soc_ref)):
        if ref not in refs:
            msg = f"{name} {ref!r} is not a part of this spec"
            raise FrontendError(msg)
    if antenna_ref == soc_ref:
        msg = f"antenna_ref and soc_ref are both {soc_ref!r}"
        raise FrontendError(msg)
    if ant_pin is None and ant_net is None:
        msg = "pass ant_pin (the radio's antenna pad number) or ant_net"
        raise FrontendError(msg)
    if ant_net is not None and ant_net not in [n.get("name") for n in spec["nets"]]:
        msg = f"ant_net {ant_net!r} is not a net of this spec"
        raise FrontendError(msg)
    for name, value, allowed in (("corner", corner, CORNERS), ("run", run, RUNS)):
        if value != "auto" and value not in allowed:
            msg = f"{name} must be 'auto' or one of {sorted(allowed)}, got {value!r}"
            raise FrontendError(msg)


def _number(v) -> bool:
    return isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v)


def _check_band(spec: dict, f0_hz, band_hz) -> None:
    if f0_hz is not None and not (_number(f0_hz) and f0_hz > 0):
        msg = f"f0_hz must be a positive frequency in Hz, got {f0_hz!r}"
        raise FrontendError(msg)
    if band_hz is not None and not (
            isinstance(band_hz, list | tuple) and len(band_hz) == 2
            and all(map(_number, band_hz)) and 0 < band_hz[0] < band_hz[1]):
        msg = f"band_hz must be [low, high] in Hz, got {band_hz!r}"
        raise FrontendError(msg)
    rf = spec.get("rf")
    rows = rf.get("antennas") if isinstance(rf, dict) else None
    if (rf is not None and not isinstance(rf, dict)) or not all(
            isinstance(r, dict) for r in rows or []):
        msg = "spec 'rf' must be a dict whose 'antennas' is a list of dicts"
        raise FrontendError(msg)


def _block_refs(chain: Chain, soc_ref: str, antenna_ref: str) -> set[str]:
    """Every part the plan itself poses."""
    return {soc_ref, antenna_ref, *(s[0] for s in chain.series),
            *(s[0] for row in chain.shunts for s in row),
            *(r for row in chain.branches for b in row for r in (b["ref"], b["leaf"]) if r)}


def _check_satellites(satellites, nl: _Netlist, chain: Chain, soc_ref: str,
                      antenna_ref: str) -> dict[str, tuple[float, float, float]]:
    if satellites is None:
        return {}
    if not isinstance(satellites, dict):
        msg = f"satellites must be {{ref: [dx, dy, rotation]}}, got {type(satellites).__name__}"
        raise FrontendError(msg)
    block = _block_refs(chain, soc_ref, antenna_ref)
    out = {}
    for ref, pose in satellites.items():
        if ref not in nl.parts or ref in block:
            why = "is posed by the plan itself" if ref in block else "is not a part of this spec"
            msg = f"satellites: {ref!r} {why}"
            raise FrontendError(msg)
        if (not isinstance(pose, list | tuple) or len(pose) != 3
                or not all(map(_number, pose))
                or pose[2] % 90):
            msg = (f"satellites[{ref!r}] must be [dx, dy, rotation] in mm and a multiple of "
                   f"90 degrees, got {pose!r}")
            raise FrontendError(msg)
        out[ref] = (float(pose[0]), float(pose[1]), float(pose[2]))
    return out


def plan_rf_frontend(spec: dict, antenna_ref: str, soc_ref: str,
                     ant_pin: str | None = None, ant_net: str | None = None,
                     antenna_mpn: str | None = None, corner: str = "auto",
                     run: str = "auto", board_size_mm: list[float] | None = None,
                     ground_nets: list[str] | None = None,
                     satellites: dict[str, list[float]] | None = None,
                     f0_hz: float | None = None,
                     band_hz: list[float] | None = None) -> dict:
    """Plan where the antenna, matching parts and radio go. Returns the spec with them posed.

    Walks the two-terminal chain from the radio's ANT pin to the antenna, puts
    the antenna in a board corner as the vendor's evaluation board does, the
    chain in line beside it and the radio at the end with its ANT pin facing the
    line.

    ``ant_pin`` (pad number) or ``ant_net`` names the radio's output.
    ``antenna_mpn``: a chip-antenna catalog part number (default: the part's
    ``value``), or ``"u.fl"``. ``corner``: ``top_left`` / ``top_right`` /
    ``bottom_left`` / ``bottom_right``, or ``auto``: the corner that keeps the
    crystal pins farthest from the antenna. ``run``: ``x`` / ``y``, the direction
    of the matching row, or ``auto``: the vendor's (antenna body along the short
    edge) when it fits. ``f0_hz`` / ``band_hz`` (Hz): default the catalog's band,
    refused outside it. ``board_size_mm`` sets a missing ``board.size_mm``.
    ``satellites``: ``{ref: [dx, dy, rotation]}`` relative to the radio at 0
    degrees, for its crystal and decouplers; one that does not fit is left out.

    Writes ``pcb_at_mm`` / ``pcb_rotation_deg`` on the block, the antenna's
    ground clearance into ``board.keepouts`` (all copper layers, a lane for
    the feed), 50 ohm ``impedance_targets`` on the chain past the ANT-pin net, and
    ``rf.antennas``. Other parts are untouched; the placer works around the block.

    Returns ``{ok, spec, build_args, plan, warnings}``: pass ``spec`` and
    ``build_args`` to ``build_project``; ``plan`` has the chain, poses,
    keepouts, line width and crystal distance. ``{ok: False, error}`` when an
    active part sits in the chain, the part is not in the catalog or not a
    corner part, or the block does not fit (the error gives the size it needs).
    Solves nothing and picks no matching values: tune those on the bench.
    """
    try:
        _check_args(spec, antenna_ref, soc_ref, ant_pin, ant_net, corner, run)
        _check_band(spec, f0_hz, band_hz)
        return _plan(copy.deepcopy(spec), antenna_ref, soc_ref, ant_pin, ant_net,
                     antenna_mpn, corner, run, board_size_mm, ground_nets, satellites,
                     f0_hz, band_hz)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}


def _plan(spec: dict, antenna_ref, soc_ref, ant_pin, ant_net, antenna_mpn, corner, run,
          board_size_mm, ground_nets, satellites, f0_hz, band_hz) -> dict:
    from silkrein.parts.authoring.pcb.spec_parse import parse_spec

    board = spec["board"] = dict(spec.get("board") or {})
    if board_size_mm is not None:
        if not isinstance(board_size_mm, list | tuple):
            msg = f"board_size_mm must be [width, height] in mm, got {board_size_mm!r}"
            raise FrontendError(msg)
        if board.get("size_mm") and list(board["size_mm"]) != list(board_size_mm):
            msg = (f"board_size_mm {board_size_mm} contradicts board.size_mm "
                   f"{board['size_mm']}")
            raise FrontendError(msg)
        board["size_mm"] = list(board_size_mm)
    _check_board(board)
    outline = _board_rect(board)
    try:
        circuit = parse_spec(spec, strict=False)
    except (TypeError, KeyError, AttributeError) as exc:
        msg = f"the spec does not parse: {type(exc).__name__}: {exc}"
        raise FrontendError(msg) from exc
    nl = _Netlist(circuit, ground_nets)
    pin, net = _soc_pin(nl, soc_ref, ant_pin, ant_net)
    kind, entry = _antenna_kind(nl, antenna_ref, antenna_mpn)
    feed = None
    if entry is not None:
        feed = _chip_terminals(nl.parts[antenna_ref], entry)
        f0_hz, band_hz = _band_of(entry, f0_hz, band_hz)
    elif f0_hz is not None or band_hz is not None:
        msg = f"f0_hz and band_hz grade a chip antenna; {antenna_ref} is a connector"
        raise FrontendError(msg)
    chain = walk_chain(nl, soc_ref, pin, net, antenna_ref, feed)
    _front_side_only(nl, chain, soc_ref, antenna_ref)
    placed = place_chain(nl, chain, soc_ref=soc_ref, antenna_ref=antenna_ref,
                         clearance=entry.ground_clearance if entry is not None else None,
                         outline=outline, corner=corner, run=run,
                         satellites=_check_satellites(satellites, nl, chain, soc_ref,
                                                      antenna_ref))
    warnings = [*chain.warnings, *placed.warnings]
    if entry is not None:
        warnings += [f"{antenna_ref} pad {p} is on net {n!r}; the catalog marks it NC (solder "
                     "anchor only): leave it off every net"
                     for p, n in nl.pins[antenna_ref].items() if p != feed]
        warnings += _far_pad_trace(antenna_ref, entry)
    _overwritten(spec, placed.poses, warnings)
    for part in spec["parts"]:
        pose = placed.poses.get(str(part.get("ref")))
        if pose is not None:
            part["pcb_at_mm"], part["pcb_rotation_deg"] = [pose[0], pose[1]], pose[2]
    if board.get("layers", 2) > 2 and board.get("ground_pour") is None:
        board["ground_pour"] = True     # a multilayer board gets no plane by default
    line_nets = [*chain.nets[1:], *(b["net"] for row in chain.branches for b in row)]
    _impedance(board, line_nets, warnings)
    width = _line_width(spec, line_nets, chain.nets[-1])
    keepouts, antenna_row = [], None
    if entry is not None:
        keepouts = _write_keepouts(board, antenna_ref, placed, entry.ground_clearance,
                                   chain.nets[-1], width["width_mm"] or 0.0)
        antenna_row = _write_antenna(spec, antenna_ref, entry, f0_hz, band_hz)
    _width_warning(width, board, warnings)
    _unposed(spec, warnings)
    return {
        "ok": True, "spec": spec, "warnings": warnings,
        "build_args": {"place_board": True},
        "plan": {
            "antenna": {"ref": antenna_ref, "kind": kind,
                        "mpn": entry.mpn if entry is not None else None},
            "corner": placed.corner, "run": placed.run,
            "chain": {"nets": chain.nets, "series": [s[0] for s in chain.series],
                      "shunts": [s[0] for row in chain.shunts for s in row],
                      "branches": [b["ref"] for row in chain.branches for b in row]},
            "satellites": placed.satellites,
            "poses": {r: {"at_mm": [p[0], p[1]], "rotation_deg": p[2]}
                      for r, p in placed.poses.items()},
            "keepouts": keepouts, "rf_antenna": antenna_row, "line": width,
            "lines": placed.lines, "feed_length_mm": placed.feed_length_mm,
            "ground": _ground_block(nl, chain, soc_ref, antenna_ref, placed, outline,
                                    connector=entry is None),
            "crystal": placed.crystal, "candidates": placed.candidates,
        },
    }


def _front_side_only(nl: _Netlist, chain: Chain, soc_ref: str, antenna_ref: str) -> None:
    from silkrein.parts.authoring.pcb.back_side import is_back
    back = sorted(r for r in _block_refs(chain, soc_ref, antenna_ref) if is_back(nl.parts[r]))
    if back:
        msg = f"{back} are on the back of the board: the RF line is planned on the front only"
        raise FrontendError(msg)


def _ground_block(nl: _Netlist, chain: Chain, soc_ref: str, antenna_ref: str,
                  placed, outline, *, connector: bool) -> dict:
    """The ground pads ``route_rf_chain`` gives a via of their own: the line's, and
    those of a satellite so near the line that its ground would be tracked along it.
    The other satellites are the autorouter's: vias there wall the radio's pins in."""
    parts = [{"ref": s[0], "pad": s[2], "net": nl.pins[s[0]][s[2]]}
             for row in chain.shunts for s in row]
    ends = [b["leaf"] for row in chain.branches for b in row if b["leaf"]]
    ends += [antenna_ref] if connector else []
    ends += [r for r in placed.satellites if any(
        segment_gap(placed.poses[r][:2], placed.poses[r][:2], a, b) <= _NEAR_LINE_MM
        for ln in placed.lines for a, b in pairwise(ln["points"]))]
    def grounds(ref: str) -> list[dict]:
        return [{"ref": ref, "pad": p, "net": n} for p, n in nl.pins[ref].items()
                if n in nl.ground]
    return {"outline_mm": list(outline), "radio": {"ref": soc_ref, "pads": grounds(soc_ref)},
            "parts": [*parts, *(g for ref in ends for g in grounds(ref))]}


def _overwritten(spec: dict, poses: dict, warnings: list[str]) -> None:
    moved = sorted(str(p.get("ref")) for p in spec["parts"] if str(p.get("ref")) in poses
                   and p.get("pcb_at_mm") is not None
                   and [round(float(v), 3) for v in p["pcb_at_mm"]]
                   != [round(v, 3) for v in poses[str(p["ref"])][:2]])
    if moved:
        warnings.append(f"{moved} had a pcb_at_mm of their own; the plan replaced it")


def _unposed(spec: dict, warnings: list[str]) -> None:
    """A lone part with no pose is not a stack, so the build would not place it."""
    rest = [str(p.get("ref")) for p in spec["parts"]
            if p.get("pcb_at_mm") is None and p.get("at_mm") is None]
    if rest:
        warnings.append(
            f"{len(rest)} part(s) have no board position ({', '.join(rest)}): build with "
            "place_board=True (in build_args), or they may land off the board")


def _width_warning(width: dict, board: dict, warnings: list[str]) -> None:
    w = width.get("width_mm")
    if w is None:
        warnings.append(f"no 50 ohm width could be solved ({width.get('reason') or 'no target'})")
    elif w > 1.0:
        warnings.append(
            f"a 50 ohm line is {w:g} mm wide on this {board.get('layers', 2)}-layer stackup, "
            "wider than the matching parts' pads and too wide to pass the shunt parts' ground "
            "pads, so route_rf_chain refuses to draw it; use a 4-layer stackup")

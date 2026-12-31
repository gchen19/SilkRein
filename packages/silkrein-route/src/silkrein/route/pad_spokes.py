"""Give a pad that hangs on its pour by too few spokes one more: a short track (#143).

KiCad joins a pad to its pour by up to four narrow spokes, and reports ``starved_thermal``
when fewer than the zone's minimum reach it, mostly because tracks run close by. A new route
moves the tracks, and starves another pad as often as not. A track of the net that starts in
the pad and ends in the poured copper is a spoke too.

KiCad counts such a track even when it lies on a spoke that is there already: its error goes
away, and the board is as weak as before. So a track is tried only where it adds a joint: it
must cross the gap at a place where nothing of the net is, over its full width, and end in the
pour (:func:`_ways`). What KiCad then says of the board, with every pour filled again, decides:
the track stays when the pad is no longer named and nothing new is.
"""
from __future__ import annotations

import math
import re
import tempfile
import time
import uuid
from collections.abc import Callable
from pathlib import Path

import numpy as np

from .explain_board import DrcFailedError, _report, net_table

#: How far past the pad's edge a track may go to reach the pour, and how far into it it ends.
REACH_MM, INTO_MM = 2.5, 0.1
#: Spacing of the points a way is judged by, and how much of it must cross bare board.
STEP_MM, GAP_MM = 0.025, 0.05
ANGLES = range(0, 360, 15)
#: What the step may take of a route's budget (31 s for 20 pads of a 115-part board).
STEP_S = 120.0
#: Ways tried per pad: each round of them costs one or two DRC runs, for all pads together.
MAX_WAYS = 12
_NAMED = re.compile(r"\[(.*)\]")


def _layer_names(text: str) -> dict[str, str]:
    """``{the name DRC prints: the name the file uses}`` of the copper layers."""
    found = re.findall(r'\(\d+ "([^"]+\.Cu)" \w+(?: "([^"]+)")?\)', text)
    return {user or name: name for name, user in found}


# --- where a track would add a joint ---------------------------------------------------------

def _in_rings(rings: list[np.ndarray], pts: np.ndarray) -> np.ndarray:
    """Which of ``pts`` lie in a ring. A KiCad fill is one outline with its holes bridged in, so
    counting crossings is enough."""
    hit = np.zeros(len(pts), dtype=bool)
    lo, hi = pts.min(axis=0), pts.max(axis=0)
    for ring in rings:
        if (ring.max(axis=0) < lo).any() or (ring.min(axis=0) > hi).any():
            continue
        a, b = ring, np.roll(ring, -1, axis=0)
        x, y = pts[:, 0:1], pts[:, 1:2]
        crosses = (a[:, 1] > y) != (b[:, 1] > y)
        rise = np.where(b[:, 1] == a[:, 1], 1.0, b[:, 1] - a[:, 1])
        hit |= (crosses & (x < (b[:, 0] - a[:, 0]) * (y - a[:, 1]) / rise + a[:, 0])
                ).sum(axis=1) % 2 == 1
    return hit


def _to_segments(pts: np.ndarray, segments: np.ndarray) -> np.ndarray:
    """Distance of each point to the edge of each ``(ax, ay, bx, by, radius)``."""
    a, b = segments[:, 0:2], segments[:, 2:4]
    d = b - a
    size = np.maximum((d * d).sum(axis=1), 1e-18)
    t = np.clip(((pts[:, None] - a) * d).sum(axis=2) / size, 0.0, 1.0)
    return np.linalg.norm(pts[:, None] - (a + t[..., None] * d), axis=2) - segments[:, 4]


class _Copper:
    """The copper of a board whose pours are filled: a net's own, and everybody else's."""

    def __init__(self, filled: Path):
        from silkrein.core.analysis.pdn_parse import _parse_pcb
        from silkrein.core.zone_fill_diff import read_zone_fills
        doc = _parse_pcb(filled)
        names = doc["net_names"]
        self.pads = [(names.get(p.net_id, ""), p) for p in doc["all_pads"]]
        self.fills: dict[tuple[str, str], list[np.ndarray]] = {}
        for zone in read_zone_fills(filled).values():
            for layer, rings in zone["fills"].items():
                self.fills.setdefault((zone["net"] or "", layer), []).extend(rings)
        self.tracks = [(names.get(t.net_id, ""), t.layer, (*t.start, *t.end, t.width_mm / 2))
                       for t in doc["tracks"]]
        self.tracks += [(names.get(v.net_id, ""), None, (*v.at, *v.at, v.size_mm / 2))
                        for v in doc["vias"]]

    def segments(self, net: str, layer: str, *, own: bool) -> np.ndarray:
        """Tracks and vias of ``net`` on ``layer``, or with ``own`` false those of the others."""
        found = [s for n, on, s in self.tracks if (n == net) is own and on in (None, layer)]
        return np.array(found or [(1e6, 1e6, 1e6, 1e6, 0.0)])


def _edge(pad: dict, a: float) -> float:
    """From the pad's centre to the side of its rectangle, in its own direction ``a``."""
    return min(h / abs(c) for h, c in zip(pad["half"], (math.cos(a), math.sin(a)), strict=True)
               if abs(c) > 1e-6)


def _way(pad: dict, angle: int, width: float, fill, own, others, clearance) -> float | None:
    """How long a track out of ``pad`` at ``angle`` must be to add a joint; ``None`` when it
    can not. ``angle`` is against the pad's own axes: along them KiCad draws its spokes."""
    edge = _edge(pad, math.radians(angle))
    world = math.radians(angle) - math.radians(pad["rot"])
    ahead = np.array([math.cos(world), math.sin(world)])
    aside = np.array([-ahead[1], ahead[0]])
    run = np.arange(edge + STEP_MM, edge + REACH_MM, STEP_MM)
    centre = np.array(pad["at"]) + run[:, None] * ahead
    lanes = [centre + k * width / 2 * aside for k in (-0.96, 0.0, 0.96)]
    poured = np.array([_in_rings(fill, lane) for lane in lanes])
    there = poured | np.array([(_to_segments(lane, own) <= 0).any(axis=1) for lane in lanes])
    bare, solid = ~there.any(axis=0), poured.all(axis=0)
    into = round(INTO_MM / STEP_MM)
    for i in np.flatnonzero(solid):
        if bare[:i].sum() * STEP_MM < GAP_MM or not solid[i:i + into + 1].all():
            continue
        end = min(i + into, len(run) - 1)
        near = _to_segments(centre[:end + 1], others).min()
        return float(run[end]) if near >= width / 2 + clearance - 1e-4 else None
    return None


def _ways(pad: dict, copper: _Copper, widths: list[float], clearance: float) -> list[tuple]:
    """``(angle, length, width)`` of the tracks that would add a joint, the best first."""
    at, layer, net = pad["at"], pad["layer"], pad["net"]
    span = max(pad["half"]) * 1.5 + REACH_MM
    fill = [r for r in copper.fills.get((net, layer), [])
            if (r.min(axis=0) <= np.add(at, span)).all()
            and (r.max(axis=0) >= np.subtract(at, span)).all()]
    if not fill:
        return []
    own, others = (copper.segments(net, layer, own=o) for o in (True, False))
    found = [(angle, long, width) for width in widths for angle in ANGLES
             if (long := _way(pad, angle, width, fill, own, others, clearance))]
    return sorted(found, key=lambda w: (-w[2], w[1], w[0]))[:MAX_WAYS]


# --- what KiCad names ------------------------------------------------------------------------

def _starved(report: dict, layers: dict[str, str], copper: _Copper,
             nets: dict[str, str]) -> list[dict]:
    """The pads KiCad says are starved, each with what a track from it needs; one that is not
    found in the file has no ``half``."""
    out = []
    for v in report.get("violations") or []:
        if v.get("type") != "starved_thermal" or v.get("severity", "error") != "error":
            continue
        pad = next((i for i in v["items"] if "ad " in i["description"]), None)
        if pad is None:
            continue
        named = _NAMED.search(pad["description"])
        net = nets.get(named[1], named[1]) if named else ""
        layer = re.search(r"\(layer (.+?); zone", v.get("description", ""))
        at = (pad["pos"]["x"], pad["pos"]["y"])
        row = {"layer": layers.get(layer[1], layer[1]) if layer else "", "net": net, "at": at,
               "pad": pad["description"]}
        shape = next((p for n, p in copper.pads if n == net and min(p.size_mm) > 0
                      and math.dist(p.world_at, at) < 0.01), None)
        if shape:
            row |= {"pad": f"{shape.ref}.{shape.number}", "rot": shape.rot_deg or 0.0,
                    "half": (shape.size_mm[0] / 2, shape.size_mm[1] / 2)}
            if any(shape.shape_offset_mm):          # its position is not its middle
                row.pop("half")
        out.append(row)
    return out


def _key(pad: dict) -> tuple:
    return pad["pad"], round(pad["at"][0], 3), round(pad["at"][1], 3), pad["layer"]


def _track(pad: dict, way: tuple, token: str) -> dict:
    """The track of one way out of ``pad``."""
    angle, long, width = way
    world, (x, y) = math.radians(angle) - math.radians(pad["rot"]), pad["at"]
    end = (x + long * math.cos(world), y + long * math.sin(world))
    uid = str(uuid.uuid5(uuid.NAMESPACE_OID, f"{_key(pad)} {way}"))
    return {"pad": pad["pad"], "net": pad["net"], "layer": pad["layer"], "width_mm": width,
            "length_mm": round(long, 3), "uuid": uid, "block":
            f'\t(segment (start {x:.4f} {y:.4f}) (end {end[0]:.4f} {end[1]:.4f}) '
            f'(width {width:g}) (layer "{pad["layer"]}") (net {token}) (uuid "{uid}"))'}


def _with(text: str, tracks: list[dict]) -> str:
    last = text.rstrip().rfind(")")
    return (text[:last] + "\n".join(t["block"] for t in tracks) + ("\n" if tracks else "")
            + text[last:])


def refill(board: Path, rules_from: Path, cli) -> None:
    """Fill the pours of ``board`` again, or raise :class:`DrcFailedError`: a fill that was not
    made reads as pads nothing can join."""
    from silkrein.core.run_report import no_report_reason
    if why := no_report_reason(cli.refill_zones(board, rules_from=rules_from), "pour refill"):
        raise DrcFailedError(board, why)


class _Board:
    """The board as text, and KiCad's word on it with some tracks added."""

    def __init__(self, board: Path, rules_from: Path, cli, folder: Path):
        from silkrein.core.analysis.pdn_parse import _loads_board_text, _net_ref_tokens
        self.text = board.read_text()
        self.file, self.rules_from, self.cli = folder / board.name, rules_from, cli
        self.tokens = _net_ref_tokens(_loads_board_text(self.text))
        self.layers, self.nets = _layer_names(self.text), net_table(self.tokens)
        filled = folder / f"filled.{board.name}"
        filled.write_text(self.text)
        refill(filled, rules_from, cli)
        self.copper = _Copper(filled)

    def graded(self, tracks: list[dict]) -> tuple[dict, list[dict]]:
        self.file.write_text(_with(self.text, tracks))
        report = _report(self.file, self.rules_from, self.cli, refill=True)
        return report, _starved(report, self.layers, self.copper, self.nets)


def _worse(before: dict, after: dict) -> list[dict]:
    """What ``after`` has that ``before`` has not: errors, and one entry for more opens. Of the
    bridges at one drawn mask opening KiCad reports now more, now fewer, so there only a row
    that names one of the new tracks says anything."""
    from silkrein.core.drc_delta import match_violations

    from .autorouter.route_verdict import is_routing_error
    errors = [[v for v in r.get("violations") or [] if v.get("severity", "error") == "error"
               and is_routing_error(v)] for r in (before, after)]
    opens = [len(r.get("unconnected_items") or []) for r in (before, after)]
    return match_violations(*errors).added + ([{"items": []}] if opens[1] > opens[0] else [])


def _blames(problems: list[dict], tracks: dict) -> tuple[set, bool]:
    """``(the tracks named in a problem, whether a problem names none of them)``."""
    ours = {t["uuid"]: k for k, t in tracks.items()}
    named, stray = set(), False
    for v in problems:
        hit = {ours[i["uuid"]] for i in v["items"] if i.get("uuid") in ours}
        named |= hit
        stray |= not hit and v.get("type") != "solder_mask_bridge"
    return named, stray


def _search(b: _Board, was: dict, starved: list[dict], ways_of,
            until: float = math.inf) -> dict[tuple, dict]:
    """``{pad and layer: the track that joins it}``. All pads try one way each at a time, so the
    work is a few DRC runs whatever their number. No new round of them starts after ``until``."""
    kept: dict[tuple, dict] = {}
    base = was
    waiting = {_key(p): [_track(p, w, b.tokens[p["net"]]) for w in ways_of(p)]
               for p in starved if "half" in p and p["net"] in b.tokens}
    for turn in range(MAX_WAYS):
        good = {k: ways[turn] for k, ways in waiting.items() if k not in kept and turn < len(ways)}
        while good and time.monotonic() < until:
            now, still = b.graded([*kept.values(), *good.values()])
            named, stray = _blames(_worse(base, now), good)
            bad = named | ({_key(p) for p in still} & set(good))
            if not bad:
                if not stray:
                    kept, base = kept | good, now
                break
            good = {k: t for k, t in good.items() if k not in bad}
    return kept


def within(deadline, *, rules_from: Path | str, cli) -> Callable[[Path], dict]:
    """:func:`add_pad_spokes` inside what is left of a route's ``deadline`` (``None``: no
    limit): not started, and said so, when that is too little."""
    def add(board: Path) -> dict:
        granted = deadline.grant("pad_spokes", STEP_S) if deadline is not None else STEP_S
        if granted is None:
            return {"checked": False, "reason": deadline.spent_reason("pad_spokes"),
                    "starved": 0, "joined": [], "left": []}
        return add_pad_spokes(board, rules_from=rules_from, cli=cli, timeout_s=granted)
    return add


def add_pad_spokes(board: Path | str, *, rules_from: Path | str, cli,
                   timeout_s: float = math.inf) -> dict:
    """Add the tracks to ``board``, in place, graded under ``rules_from``'s rules.

    ``{"checked", "starved", "joined": [{pad, net, layer, width_mm, length_mm}], "left": [pad]}``.
    The pours are left as they were: refill the board, or grade it with a refill. After
    ``timeout_s`` it keeps what it has found and says so in ``reason``; with nothing found the
    pads were not all tried, so ``checked`` is false."""
    until = time.monotonic() + timeout_s
    from .explain_errors import board_rules, class_values, classes_of
    board, rules_from = Path(board), Path(rules_from)
    rules = board_rules(rules_from)

    def ways_of(pad: dict) -> list[tuple]:
        cls = class_values(classes_of(pad["net"], rules), rules)
        most = min(cls["track_width"], 2 * min(pad["half"]))
        least = min(most, max(rules["min_track"], 0.1))
        return _ways(pad, b.copper, sorted({most, least}, reverse=True), cls["clearance"])
    with tempfile.TemporaryDirectory(prefix="silkrein_spokes_") as td:
        try:
            b = _Board(board, rules_from, cli, Path(td))
            was, starved = b.graded([])
            kept = _search(b, was, starved, ways_of, until) if starved else {}
        except DrcFailedError as exc:
            return {"checked": False, "reason": str(exc), "starved": 0, "joined": [], "left": []}
    if kept:
        board.write_text(_with(b.text, list(kept.values())))
    left = sorted({p["pad"] for p in starved if _key(p) not in kept})
    cut = bool(left) and time.monotonic() >= until
    return {"checked": bool(kept) or not cut, "starved": len(starved),
            "joined": [{k: t[k] for k in ("pad", "net", "layer", "width_mm", "length_mm")}
                       for t in kept.values()],
            "left": left,
            **({"reason": f"stopped after its {timeout_s:.0f} s: not every way was tried for the "
                          "pads in left"} if cut else {})}

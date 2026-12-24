"""Give a pad that hangs on its pour by too few spokes one more: a short track (#143).

KiCad joins a pad to its pour by up to four narrow spokes, and reports ``starved_thermal``
when fewer than the zone's minimum reach it, mostly because tracks run close by. A new route
moves the tracks, and starves another pad as often as not. A track of the net that starts in
the pad and ends in the poured copper is a spoke too, to KiCad and to the current.

Only pads KiCad names get one, and a track stays only when KiCad, with every pour filled
again, no longer names the pad and finds nothing new anywhere.
"""
from __future__ import annotations

import math
import re
import tempfile
import uuid
from pathlib import Path

from .explain_board import DrcFailedError, _report, net_table

#: How far past the pad's edge a track reaches: over the thermal gap (0.25 to 0.5 mm on most
#: boards) and into the copper.
REACHES_MM = (0.6, 1.2)
#: Along the pad's own sides first: that is where KiCad draws its spokes.
ANGLES = (0, 90, 180, 270, 45, 135, 225, 315)
_NAMED = re.compile(r"\[(.*)\]")


def _layer_names(text: str) -> dict[str, str]:
    """``{the name DRC prints: the name the file uses}`` of the copper layers."""
    found = re.findall(r'\(\d+ "([^"]+\.Cu)" \w+(?: "([^"]+)")?\)', text)
    return {user or name: name for name, user in found}


def _starved(report: dict, layers: dict[str, str], geometry, nets: dict[str, str]) -> list[dict]:
    """The pads KiCad says are starved, each with what a track from it needs."""
    out = []
    for v in report.get("violations") or []:
        if v.get("type") != "starved_thermal" or v.get("severity", "error") != "error":
            continue
        pad = next((i for i in v["items"] if "ad " in i["description"]), None)
        named = pad and _NAMED.search(pad["description"])
        layer = re.search(r"\(layer ([^;)]+)", v.get("description", ""))
        if not named or not layer or layer[1] not in layers:
            continue
        at = (pad["pos"]["x"], pad["pos"]["y"])
        net = nets.get(named[1], named[1])
        shape = next((p for p in geometry.pads if p["net"] == net and p["half"]
                      and math.dist(p["pos"], at) < 0.01), None)
        if shape:
            out.append({"id": pad["uuid"], "layer": layers[layer[1]], "net": net, "at": at,
                        "pad": f"{shape['ref']}.{shape['pad']}", "half": shape["half"],
                        "rot": shape["rot"] or 0.0})
    return out


def _track(pad: dict, angle: int, reach: float, width: float, token: str) -> tuple[str, str]:
    """``(uuid, block)`` of a track out of ``pad``, ``angle`` against the pad's own axes."""
    a = math.radians(angle)
    edge = min(h / abs(c) for h, c in zip(pad["half"], (math.cos(a), math.sin(a)), strict=True)
               if abs(c) > 1e-6)
    world, (x, y) = a - math.radians(pad["rot"]), pad["at"]
    end = (x + (edge + reach) * math.cos(world), y + (edge + reach) * math.sin(world))
    uid = str(uuid.uuid5(uuid.NAMESPACE_OID, f"{pad['id']} {pad['layer']} {angle} {reach}"))
    return uid, (f'\t(segment (start {x:.4f} {y:.4f}) (end {end[0]:.4f} {end[1]:.4f}) '
                 f'(width {width:g}) (layer "{pad["layer"]}") (net {token}) (uuid "{uid}"))')


def _with(text: str, tracks: list[str]) -> str:
    last = text.rstrip().rfind(")")
    return text[:last] + "\n".join(tracks) + ("\n" if tracks else "") + text[last:]


def _key(pad: dict) -> tuple[str, str]:
    return pad["id"], pad["layer"]


class _Board:
    """The board as text, and KiCad's word on it with some tracks added."""

    def __init__(self, board: Path, rules_from: Path, cli, folder: Path):
        from silkrein.core.analysis.pdn_parse import _loads_board_text, _net_ref_tokens

        from .autorouter.routability_locate import BoardGeometry
        self.text = board.read_text()
        self.file, self.rules_from, self.cli = folder / board.name, rules_from, cli
        self.tokens = _net_ref_tokens(_loads_board_text(self.text))
        self.geometry = BoardGeometry.load(board)
        self.layers, self.nets = _layer_names(self.text), net_table(self.tokens)

    def graded(self, tracks: list[str]) -> tuple[dict, list[dict]]:
        self.file.write_text(_with(self.text, tracks))
        report = _report(self.file, self.rules_from, self.cli, refill=True)
        return report, _starved(report, self.layers, self.geometry, self.nets)


def _worse(before: dict, after: dict) -> list[dict]:
    """What ``after`` has that ``before`` has not: errors, and one entry for more opens."""
    from .explain_board import _new_errors
    errors = [[v for v in r.get("violations") or [] if v.get("severity", "error") == "error"]
              for r in (before, after)]
    opens = [len(r.get("unconnected_items") or []) for r in (before, after)]
    return _new_errors(*errors)[0] + ([{"items": []}] if opens[1] > opens[0] else [])


def add_pad_spokes(board: Path | str, *, rules_from: Path | str, cli) -> dict:
    """Add the tracks to ``board``, in place, graded under ``rules_from``'s rules.

    ``{"checked", "starved", "joined": [{pad, net, layer, width_mm, length_mm}], "left": [pad]}``.
    The pours are left as they were: refill the board, or grade it with a refill."""
    from .explain_errors import board_rules, class_values, classes_of
    board, rules_from = Path(board), Path(rules_from)
    rules = board_rules(rules_from)
    with tempfile.TemporaryDirectory(prefix="silkrein_spokes_") as td:
        try:
            b = _Board(board, rules_from, cli, Path(td))
            was, starved = b.graded([])
            kept = _search(b, was, starved, lambda pad: max(rules["min_track"], min(
                class_values(classes_of(pad["net"], rules), rules)["track_width"],
                2 * min(pad["half"]))))
        except DrcFailedError as exc:
            return {"checked": False, "reason": str(exc), "starved": 0, "joined": [], "left": []}
    if kept:
        board.write_text(_with(b.text, [t["block"] for t in kept.values()]))
    return {"checked": True, "starved": len(starved),
            "joined": [{k: t[k] for k in ("pad", "net", "layer", "width_mm", "length_mm")}
                       for t in kept.values()],
            "left": sorted({p["pad"] for p in starved if _key(p) not in kept})}


def _search(b: _Board, was: dict, starved: list[dict], width_of) -> dict[tuple, dict]:
    """``{pad and layer: the track that gives it its spoke}``: all pads try one direction at a
    time, so the work is a few DRC runs whatever their number."""
    kept: dict[tuple, dict] = {}
    base, waiting = was, {_key(p): p for p in starved}
    for reach, angle in ((r, a) for r in REACHES_MM for a in ANGLES):
        if not waiting:
            break
        tries = {}
        for key, pad in waiting.items():
            width = width_of(pad)
            uid, block = _track(pad, angle, reach, width, b.tokens[pad["net"]])
            ends = [float(n) for n in re.findall(r"-?[\d.]+", block)[:4]]
            tries[key] = {"uuid": uid, "block": block, **{k: pad[k] for k in ("pad", "net",
                          "layer")}, "width_mm": width,
                          "length_mm": round(math.dist(ends[:2], ends[2:]), 3)}
        old = [t["block"] for t in kept.values()]
        now, still = b.graded(old + [t["block"] for t in tries.values()])
        blamed = {i.get("uuid") for v in _worse(base, now) for i in v["items"]}
        left = {_key(p) for p in still}
        good = {k: t for k, t in tries.items() if k not in left and t["uuid"] not in blamed}
        if not good:
            continue
        now, still = b.graded(old + [t["block"] for t in good.values()])
        if _worse(base, now) or {_key(p) for p in still} & set(good):
            continue
        kept, base = kept | good, now
        waiting = {k: p for k, p in waiting.items() if k not in good}
    return kept

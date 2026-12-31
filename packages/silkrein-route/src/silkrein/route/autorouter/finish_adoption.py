"""Whether the cooperative KRT finish is ADOPTED over the Freerouting board (SR-1864).

The finish used to be adopted iff it left fewer ``unconnected_items`` than the
Freerouting board, and nothing looked at DRC. On the SR-1810 boards it closed
nets with vias the fab rejects (``drill_out_of_range`` / ``annular_width``) and
that board shipped — ``engine="best"`` could not veto it, because the finish's
copper was already inside the Freerouting arm.

**The rule** (:func:`adoption_verdict`). Both boards are refilled and graded by
``kicad-cli pcb drc`` against the ORIGINAL board's rules files. The finish is
adopted iff

* it leaves fewer unconnected items than the Freerouting board, **and**
* it has no DRC error the Freerouting board does not have — per violation
  type, the finish's error count is no higher. A short
  (``shorting_items`` / ``tracks_crossing``) is counted by the pair of nets it
  joins, not by how many item pairs DRC lists for it (:func:`errors_added_by`,
  SR-2092).

That is :func:`engines.fab_key`'s order with one tightening: a finish that is
adopted never ranks behind the board it replaced (same error tier, fewer open),
and where ``fab_key`` would let two boards that BOTH have errors compete on
unconnected alone, the finish may not add errors to buy connections.

**Per-net rollback** (:func:`rollback_nets`). A finish that closes 79 items and
adds four sub-fab vias on two USB nets is not all bad. Before the whole finish
is refused, the nets named by its added violations are put back to their
Freerouting copper (the finish's tracks and vias for that net out, Freerouting's
back in) and the board is graded again; only a board that then passes the rule
is adopted. The verdict is always a fresh DRC, never an inference.

**Per-closure rollback first** (:func:`offending_closures`, SR-1933). A net is
too coarse a unit for a net with many closures: on rp2040_min the finish joined
seven GND islands, ONE of them through a via with a 0.075 mm annulus, and
putting "GND" back threw away the six clean ones with it. So before any whole
net is put back, each added violation is traced to the copper it names — a DRC
item's position lies on a track or via the finish added — and only the
*closure* holding that copper is taken out: the named track or via, and the run
of the finish's new copper that then hangs off it with a free end, out to
where the run meets other copper of the net (a junction, a via that still has
a track, copper Freerouting laid). Whatever Freerouting copper that run had
replaced goes back in — the finish tidies the nets it routes, so it is not
purely additive. The result is graded again like any other candidate. A
violation that names no finish copper — a zone, a pad, a report without
positions — falls through to the whole-net rollback above, as does a net that
still offends after :data:`MAX_CLOSURE_ROUNDS` passes.

**A starved pad is first given a spoke, not a rollback** (#1138). ``starved_thermal``
names a pad and the pour around it, both of the pour's own net, while what cut
the spokes is some other net's track. Taking the named net's copper out made it
worse: on solar_charger 3 added became 11, and a finish that had closed 100 of
106 opens was refused. So when that is all a finish still adds, each such pad
gets a short track into its pour (:mod:`..pad_spokes`, the caller's ``spokes``),
and while there are other errors only those say what goes back. Where the tracks
are not enough all that is dropped, and the finish is rolled back as if there
were no such step.

Pure functions over DRC reports and board text; nothing here routes.
"""
from __future__ import annotations

import re
import shutil
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path
from typing import Any

#: How many times a finish may have offending nets put back to their
#: Freerouting copper and be re-graded before the whole finish is refused.
MAX_ROLLBACK_ROUNDS = 2

#: How many times the closures named by a finish's added violations are taken
#: out and the board re-graded before the offending nets go back whole.
MAX_CLOSURE_ROUNDS = 2

#: Slack (mm) when asking whether a DRC item's position, or a track end, lies
#: on a piece of copper: KiCad reports positions rounded to 0.1 um.
_ON_COPPER_TOL_MM = 0.002

#: The error that a rollback of the nets it names cannot cure (module docstring).
_STARVED = "starved_thermal"

_COPPER_HEADS = ("segment", "arc", "via")


def errors_by_type(report: dict | None) -> dict[str, int]:
    """DRC ERROR counts by violation type (warnings excluded); pad-only
    solder-mask bridges are warnings here (#186)."""
    from .route_verdict import is_routing_error
    out: dict[str, int] = {}
    for v in ((report or {}).get("violations") or []):
        if is_routing_error(v):
            t = str(v.get("type", "?"))
            out[t] = out.get(t, 0) + 1
    return dict(sorted(out.items()))


def unconnected(report: dict | None) -> int:
    return len((report or {}).get("unconnected_items") or [])


def errors_added(base: dict[str, int], candidate: dict[str, int]) -> dict[str, int]:
    """Per type, the errors ``candidate`` has beyond ``base`` (positive only)."""
    return {t: n - base.get(t, 0) for t, n in sorted(candidate.items()) if n > base.get(t, 0)}


_SHORT_TYPES = ("shorting_items", "tracks_crossing")


def short_net_pairs(report: dict | None) -> set[frozenset[str]] | None:
    """The net pairs the ERROR shorts of ``report`` join (both short types
    together), or ``None`` when a short names fewer than two nets."""
    pairs: set[frozenset[str]] = set()
    for v in ((report or {}).get("violations") or []):
        if v.get("type") not in _SHORT_TYPES or str(v.get("severity", "error")) != "error":
            continue
        nets = frozenset(n for it in v.get("items") or []
                         for n in re.findall(r"\[([^\]]+)\]", str(it.get("description", ""))))
        if len(nets) < 2:
            return None
        pairs.add(nets)
    return pairs


def errors_added_by(fr_report: dict | None, fin_report: dict | None) -> dict[str, int]:
    """:func:`errors_added` of the two reports, except that a short type is
    not counted as added when every short the finish has joins a pair of nets
    the Freerouting board already shorts.

    SR-2092: kicad-cli lists ONE short as a variable number of item pairs. On
    rp2040 ``tools_3`` (forced 0.655, the CC1 x USB_CONN_DM self-short) the
    same KRT finish — geometry identical over 3 runs — graded 6 or 7
    ``shorting_items`` by its uuids alone, and 6, 7, 6, 6 on four DRCs of the
    same bytes; the Freerouting board graded 6. The count rule then refused
    the finish in one run of three "for adding a short" it did not add."""
    added = errors_added(errors_by_type(fr_report), errors_by_type(fin_report))
    if not any(t in added for t in _SHORT_TYPES):
        return added
    theirs, ours = short_net_pairs(fr_report), short_net_pairs(fin_report)
    if theirs is None or ours is None or not ours <= theirs:
        return added
    return {t: n for t, n in added.items() if t not in _SHORT_TYPES}


def adoption_verdict(fr_report: dict | None, fin_report: dict | None) -> dict[str, Any]:
    """Judge a finished board against the Freerouting board it would replace.

    Returns ``{adopt, reason, fr_unrouted, finished_unrouted, fr_drc_errors_by_type,
    finished_drc_errors_by_type, errors_added_by_type}``. ``adopt`` is True iff
    the finish routes more AND adds no DRC error type count (module docstring).
    A missing report (``None``) is a board that was not graded: never adopted (#683)."""
    if fr_report is None or fin_report is None:
        which = "finished" if fin_report is None else "Freerouting"
        return {"adopt": False, "reason": f"the DRC of the {which} board gave no report — "
                                          "not graded, so not adopted",
                "fr_unrouted": None if fr_report is None else unconnected(fr_report),
                "finished_unrouted": None if fin_report is None else unconnected(fin_report),
                "fr_drc_errors_by_type": errors_by_type(fr_report),
                "finished_drc_errors_by_type": errors_by_type(fin_report),
                "errors_added_by_type": {}}
    fr_e, fin_e = errors_by_type(fr_report), errors_by_type(fin_report)
    fr_u, fin_u = unconnected(fr_report), unconnected(fin_report)
    added = errors_added_by(fr_report, fin_report)
    if fin_u >= fr_u:
        adopt, reason = False, (f"finish leaves {fin_u} unconnected, Freerouting {fr_u} — "
                                "it routes no more")
    elif added:
        adopt, reason = False, (f"finish routes more ({fr_u} -> {fin_u} unconnected) but ADDS "
                                f"DRC errors {added} against the board's own rules")
    else:
        adopt, reason = True, None
    return {"adopt": adopt, "reason": reason, "fr_unrouted": fr_u, "finished_unrouted": fin_u,
            "fr_drc_errors_by_type": fr_e, "finished_drc_errors_by_type": fin_e,
            "errors_added_by_type": added}


def violation_nets(report: dict | None, types: set[str] | None = None) -> list[str]:
    """Net names named by the ERROR violations of ``report`` (``[NET]`` in each
    item's description), restricted to ``types`` when given. Sorted."""
    nets: set[str] = set()
    for v in ((report or {}).get("violations") or []):
        if str(v.get("severity", "error")) != "error":
            continue
        if types is not None and str(v.get("type")) not in types:
            continue
        for item in v.get("items") or []:
            nets.update(n for n in re.findall(r"\[([^\]]+)\]", str(item.get("description", "")))
                        if n and n != "<no net>")
    return sorted(nets)


# --------------------------------------------------------------------------
# per-net rollback: board text surgery
# --------------------------------------------------------------------------

def _copper_spans(text: str) -> list[tuple[int, int]]:
    """``(start, end)`` of every top-level ``(segment …)`` / ``(arc …)`` /
    ``(via …)`` block. Top-level = depth 1 inside ``(kicad_pcb …)``; a
    footprint's own graphics never match (``fp_line`` / ``fp_arc``), and a
    block is consumed whole, so nothing nested is double-counted."""
    spans: list[tuple[int, int]] = []
    depth, i, n, in_str = 0, 0, len(text), False
    while i < n:
        ch = text[i]
        if in_str:
            if ch == "\\":
                i += 1
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == "(":
            if depth == 1 and re.match(r"\((?:segment|arc|via)[\s)]", text[i:i + 9]):
                j, d, s2 = i, 0, False
                while j < n:
                    c = text[j]
                    if s2:
                        if c == "\\":
                            j += 1
                        elif c == '"':
                            s2 = False
                    elif c == '"':
                        s2 = True
                    elif c == "(":
                        d += 1
                    elif c == ")":
                        d -= 1
                        if d == 0:
                            break
                    j += 1
                spans.append((i, j + 1))
                i = j + 1
                continue
            depth += 1
        elif ch == ")":
            depth -= 1
        i += 1
    return spans


def _net_names(text: str) -> dict[str, str]:
    return dict(re.findall(r'\n\s*\(net\s+(\d+)\s+"([^"]*)"\)', text))


def _block_net(block: str, names: dict[str, str]) -> str:
    """The net of one copper block, through the three forms a board carries:
    ``(net 4 "GND")``, name-only ``(net "GND")``, id-only ``(net 4)``."""
    m = re.search(r'\(net\s+(?:(\d+)\s*)?(?:"([^"]*)")?\s*\)', block)
    if not m:
        return ""
    if m.group(2) is not None:
        return m.group(2)
    return names.get(m.group(1), f"#{m.group(1)}")


def copper_by_net(text: str) -> dict[str, list[str]]:
    """``{net: [block text, …]}`` over the board's tracks and vias."""
    names = _net_names(text)
    out: dict[str, list[str]] = {}
    for a, b in _copper_spans(text):
        out.setdefault(_block_net(text[a:b], names), []).append(text[a:b])
    return out


def _geometry(block: str) -> str:
    """A block's identity for "did the finish touch this net": everything but
    the uuid and the lock flag, whitespace-folded."""
    block = re.sub(r'\(uuid\s+"[^"]*"\)|\(locked\s+yes\)|\(tstamp\s+[^)]*\)', "", block)
    return re.sub(r"\s+", " ", block).strip()


def changed_nets(fr_text: str, fin_text: str) -> list[str]:
    """Nets whose tracks/vias differ between the Freerouting board and the
    finished one — the nets the finish actually touched. Sorted."""
    a, b = copper_by_net(fr_text), copper_by_net(fin_text)
    def geo(blocks: dict[str, list[str]], net: str) -> list[str]:
        return sorted(map(_geometry, blocks.get(net, [])))

    return sorted(net for net in set(a) | set(b) if geo(a, net) != geo(b, net))


def _drop_spans(text: str, spans: list[tuple[int, int]]) -> str:
    """``text`` without the copper blocks at ``spans`` (ascending), each taken
    out together with the indentation that led up to it."""
    out: list[str] = []
    pos = 0
    for a, b in spans:
        lead = text.rfind("\n", pos, a)
        cut = lead if lead >= pos and not text[lead:a].strip() else a
        out.append(text[pos:cut])
        pos = b
    out.append(text[pos:])
    return "".join(out)


def _append_blocks(text: str, blocks: list[str]) -> str:
    """``text`` with ``blocks`` added as the board's last top-level items."""
    if not blocks:
        return text
    end = text.rstrip().rfind(")")
    return text[:end].rstrip() + "".join("\n\t" + blk for blk in blocks) + "\n)\n"


def rollback_nets(fr_text: str, fin_text: str, nets: list[str] | set[str]) -> str:
    """``fin_text`` with every track and via of ``nets`` replaced by the
    Freerouting board's copper for those nets. Everything else — footprints,
    zones (their stale fill is recomputed by the grader's refill), the other
    nets' finish copper — is untouched."""
    nets = set(nets)
    if not nets:
        return fin_text
    names = _net_names(fin_text)
    stripped = _drop_spans(fin_text, [(a, b) for a, b in _copper_spans(fin_text)
                                      if _block_net(fin_text[a:b], names) in nets])
    return _append_blocks(stripped, [blk for net, blocks in sorted(copper_by_net(fr_text).items())
                                     if net in nets for blk in blocks])


# --------------------------------------------------------------------------
# per-closure rollback (SR-1933): which of the finish's copper a violation names
# --------------------------------------------------------------------------

_NUM = r"(-?\d+(?:\.\d+)?)"


def _shape(block: str) -> dict[str, Any] | None:
    """A copper block as geometry: ``{pts, r, layers}`` — its centreline
    points, half its width (a via: half its pad), and the layers it is on
    (``None`` = every layer, a via). ``None`` when the block cannot be read;
    such a block is never treated as a closure, so its net falls back whole."""
    def pt(key: str) -> tuple[float, float] | None:
        m = re.search(rf"\({key}\s+{_NUM}\s+{_NUM}", block)
        return (float(m.group(1)), float(m.group(2))) if m else None

    def num(key: str) -> float | None:
        m = re.search(rf"\({key}\s+{_NUM}", block)
        return float(m.group(1)) if m else None

    if block.startswith("(via"):
        at, size = pt("at"), num("size")
        return None if at is None or size is None else {"pts": [at], "r": size / 2, "layers": None}
    pts = [p for p in (pt("start"), pt("mid") if block.startswith("(arc") else None, pt("end"))
           if p is not None]
    width, layer = num("width"), re.search(r'\(layer\s+"([^"]+)"', block)
    if len(pts) < 2 or width is None or layer is None:
        return None
    return {"pts": pts, "r": width / 2, "layers": {layer.group(1)}}


def _dist(p: tuple[float, float], shape: dict[str, Any]) -> float:
    """Distance from ``p`` to the shape's centreline (an arc read as the two
    chords through its midpoint — a few um off, inside every caller's slack)."""
    pts = shape["pts"]
    best = min(((p[0] - x) ** 2 + (p[1] - y) ** 2) ** 0.5 for x, y in pts)
    for (ax, ay), (bx, by) in pairwise(pts):
        dx, dy = bx - ax, by - ay
        ll = dx * dx + dy * dy
        if ll:
            u = max(0.0, min(1.0, ((p[0] - ax) * dx + (p[1] - ay) * dy) / ll))
            best = min(best, ((p[0] - ax - u * dx) ** 2 + (p[1] - ay - u * dy) ** 2) ** 0.5)
    return best


def _touch(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Two same-net pieces of copper join: they share a layer and an end of one
    lies inside the other's copper."""
    if a["layers"] is not None and b["layers"] is not None and not a["layers"] & b["layers"]:
        return False
    return (any(_dist(p, b) <= b["r"] + _ON_COPPER_TOL_MM for p in a["pts"])
            or any(_dist(p, a) <= a["r"] + _ON_COPPER_TOL_MM for p in b["pts"]))


def _components(shapes: list[dict[str, Any]]) -> list[int]:
    """Connected-component label per shape under :func:`_touch`."""
    label = list(range(len(shapes)))

    def find(i: int) -> int:
        while label[i] != i:
            label[i] = label[label[i]]
            i = label[i]
        return i

    for i in range(len(shapes)):
        for j in range(i + 1, len(shapes)):
            if find(i) != find(j) and _touch(shapes[i], shapes[j]):
                label[find(j)] = find(i)
    return [find(i) for i in range(len(shapes))]


def _on(p: tuple[float, float], shape: dict[str, Any]) -> bool:
    return _dist(p, shape) <= shape["r"] + _ON_COPPER_TOL_MM


def _twins(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """The same piece of copper written twice (the finish does that)."""
    return a["layers"] == b["layers"] and sorted(a["pts"]) == sorted(b["pts"])


def _hanging_run(seeds: set[int], added: list[dict[str, Any]],
                 kept: list[dict[str, Any]]) -> set[int]:
    """``seeds`` (indices into ``added``) plus the added copper left hanging
    once they are gone: a track whose end met removed copper and now meets
    nothing, a via left with no track at all — repeated until what remains is
    held at every such end by other copper of the net (``kept`` = the net's
    copper the finish did not add). Pads are not read: a track end that sat on
    removed copper AND a pad counts as free, which takes out more, never less."""
    gone = set(seeds)
    queue = list(seeds)

    def held(n: int, at: tuple[float, float] | None) -> bool:
        """Something that stays still touches ``n`` (at point ``at``, if given)."""
        me = added[n]
        others = [s for i, s in enumerate(added) if i != n and i not in gone
                  and not _twins(me, s)] + kept
        if at is None:
            return any(_touch(me, s) for s in others)
        return any(_on(at, s) and (s["layers"] is None or me["layers"] is None
                                   or s["layers"] & me["layers"]) for s in others)

    while queue:
        x = added[queue.pop()]
        for n, s in enumerate(added):
            if n in gone or not _touch(s, x):
                continue
            if _twins(s, x):
                free = True
            elif s["layers"] is None:                 # a via: goes when no track is left on it
                free = not held(n, None)
            else:                                     # a track: goes when an end on x is free
                free = any(_on(e, x) and not held(n, e) for e in (s["pts"][0], s["pts"][-1]))
            if free:
                gone.add(n)
                queue.append(n)
    return gone


def _violation_key(v: dict) -> tuple:
    return (str(v.get("type")),
            tuple(sorted((str(i.get("description", "")),
                          round(float((i.get("pos") or {}).get("x", 0.0)), 4),
                          round(float((i.get("pos") or {}).get("y", 0.0)), 4))
                         for i in v.get("items") or [])))


def _named_copper(report: dict | None, fr_report: dict | None,
                  types: set[str] | None) -> list[tuple[str, list[tuple]]]:
    """``[(violation type, [(net, position, is_via, layer), …]), …]`` over the
    ERROR violations of ``report`` that ``fr_report`` does not also have — one
    entry per violation, one tuple per item that names a ``[NET]`` and carries
    a position (violations with no such item are left out). ``is_via`` and
    ``layer`` are what the item says it is: "Via …" ``(True, None)``, "Track
    [N] on B.Cu, …" ``(False, "B.Cu")``, anything else ``(None, None)``."""
    theirs = {_violation_key(v) for v in ((fr_report or {}).get("violations") or [])}
    out: list[tuple[str, list[tuple]]] = []
    for v in ((report or {}).get("violations") or []):
        if str(v.get("severity", "error")) != "error" or _violation_key(v) in theirs:
            continue
        if types is not None and str(v.get("type")) not in types:
            continue
        named: list[tuple] = []
        for item in v.get("items") or []:
            pos = item.get("pos") or {}
            if "x" not in pos or "y" not in pos:
                continue
            desc = str(item.get("description", ""))
            is_via = True if desc.startswith("Via") else (
                False if desc.startswith(("Track", "Arc")) else None)
            on_layer = re.search(r"\] on ([\w.]+)", desc) if is_via is False else None
            named += [(net, (float(pos["x"]), float(pos["y"])), is_via,
                       on_layer.group(1) if on_layer else None)
                      for net in re.findall(r"\[([^\]]+)\]", desc)]
        if named:
            out.append((str(v.get("type")), named))
    return out


def _fewest_to_remove(options: list[list[frozenset]]) -> list[frozenset]:
    """Per violation, the alternative pieces of finish copper whose removal
    cures it (a violation between two objects is gone when either is). Returns
    a small set of pieces that cures every violation: greedily the piece that
    cures the most still-uncured violations, ties to the smaller piece, then
    to a fixed order — so a via that is sub-fab AND too close to a track goes,
    and the track, which was only ever wrong next to that via, stays."""
    chosen: list[frozenset] = []
    todo = [opts for opts in options if opts]
    while todo:
        score: dict[frozenset, int] = {}
        for opts in todo:
            for piece in set(opts):
                score[piece] = score.get(piece, 0) + 1
        best = min(score, key=lambda piece: (-score[piece], len(piece), sorted(piece)))
        chosen.append(best)
        todo = [opts for opts in todo if best not in opts]
    return chosen


def _finish_delta(fr_blocks: list[str], fin_text: str, spans: list[tuple[int, int]]
                  ) -> tuple[list[tuple[int, int]], list[str], list[str]]:
    """One net's copper, split three ways by geometry: ``(added, kept,
    replaced)`` — finish spans Freerouting lacks, finish blocks Freerouting
    also has, Freerouting blocks the finish dropped."""
    fr_geo: dict[str, int] = {}
    for blk in fr_blocks:
        g = _geometry(blk)
        fr_geo[g] = fr_geo.get(g, 0) + 1
    added: list[tuple[int, int]] = []
    kept: list[str] = []
    for a, b in spans:
        g = _geometry(fin_text[a:b])
        if fr_geo.get(g, 0) > 0:
            fr_geo[g] -= 1
            kept.append(fin_text[a:b])
        else:
            added.append((a, b))
    replaced = []
    for blk in fr_blocks:
        g = _geometry(blk)
        if fr_geo.get(g, 0) > 0:
            fr_geo[g] -= 1
            replaced.append(blk)
    return added, kept, replaced


def offending_closures(fr_text: str, fin_text: str, report: dict | None,
                       fr_report: dict | None = None,
                       types: set[str] | None = None) -> list[dict[str, Any]]:
    """The closures of the finish that ``report``'s ERROR violations name.

    A violation names finish copper when one of its items says ``[NET]`` and
    its position lies on a track or via (whichever the item says it is, on the
    layer it says) of that net which ``fin_text`` has and ``fr_text`` does not.
    The *closure* is that copper plus the run of added copper left hanging
    without it (:func:`_hanging_run`). Violations the
    Freerouting board already has (same type, same items at the same places in
    ``fr_report``) are not the finish's and are skipped, as are types outside
    ``types`` when given. A violation that names TWO pieces of finish copper
    is cured by taking out either; the fewest pieces that cure every violation
    are the ones taken (:func:`_fewest_to_remove`).

    Returns, per offending closure, ``{net, spans, restore, tracks, vias,
    errors, at}``: ``spans`` are the closure's blocks in ``fin_text``;
    ``restore`` is the Freerouting copper of that net which the finish had
    replaced and which joins the closure (directly, or through other replaced
    copper) — it goes back in when the closure comes out, so taking a closure
    out never leaves the net with less than Freerouting gave it there.
    Empty when no violation can be traced to finish copper."""
    violations = _named_copper(report, fr_report, types)
    if not violations:
        return []
    names = _net_names(fin_text)
    fr_blocks = copper_by_net(fr_text)
    fin_spans: dict[str, list[tuple[int, int]]] = {}
    for a, b in _copper_spans(fin_text):
        fin_spans.setdefault(_block_net(fin_text[a:b], names), []).append((a, b))

    # each named net's copper, three ways; None = unreadable, the net goes back whole
    delta: dict[str, tuple | None] = {}
    for net in sorted({item[0] for _, named in violations for item in named}):
        added, kept_blocks, replaced = _finish_delta(
            fr_blocks.get(net, []), fin_text, fin_spans.get(net, []))
        shapes = [_shape(fin_text[a:b]) for a, b in added]
        kept = [_shape(blk) for blk in kept_blocks]
        old = [_shape(blk) for blk in replaced]
        readable = bool(added) and not any(s is None for s in shapes + kept + old)
        delta[net] = (added, shapes, kept, replaced, old) if readable else None

    # per violation: the finish copper each of its items sits on
    options: list[list[frozenset]] = []
    for _, named in violations:
        pieces = []
        for net, pos, is_via, layer in named:
            if delta[net] is not None:
                on = frozenset((net, i) for i, s in enumerate(delta[net][1])
                               if _on(pos, s) and is_via in (None, s["layers"] is None)
                               and (layer is None or s["layers"] == {layer}))
                if on:
                    pieces.append(on)
        options.append(pieces)
    chosen = _fewest_to_remove(options)
    why: dict[tuple[str, int], list[tuple[tuple[float, float], str]]] = {}
    for (vtype, named), pieces in zip(violations, options, strict=True):
        for piece in pieces:
            if piece in chosen:
                for net, i in piece:
                    why.setdefault((net, i), []).extend(
                        (pos, vtype) for n, pos, *_ in named
                        if n == net and _on(pos, delta[net][1][i]))

    out: list[dict[str, Any]] = []
    for net in sorted({net for net, _ in why}):
        added, shapes, kept, replaced, old = delta[net]
        seeds = {i for n, i in why if n == net}
        gone = sorted(_hanging_run(seeds, shapes, kept))
        # one record per connected piece taken out, with the replaced
        # Freerouting copper that joins it
        joint = _components([shapes[i] for i in gone] + old)
        for root in sorted(set(joint[:len(gone)])):
            members = [gone[k] for k in range(len(gone)) if joint[k] == root]
            blocks = [fin_text[a:b] for a, b in (added[i] for i in members)]
            named_here = [nv for i in members for nv in why.get((net, i), [])]
            out.append({
                "net": net, "spans": [added[i] for i in members],
                "restore": [replaced[k] for k in range(len(old))
                            if joint[len(gone) + k] == root],
                "vias": sum(blk.startswith("(via") for blk in blocks),
                "tracks": sum(not blk.startswith("(via") for blk in blocks),
                "errors": sorted({vt for _, vt in named_here}),
                "at": sorted({pos for pos, _ in named_here})})
    return out


def rollback_closures(fin_text: str, closures: list[dict[str, Any]]) -> str:
    """``fin_text`` with each closure's copper taken out and the Freerouting
    copper it had replaced put back (:func:`offending_closures`)."""
    spans = sorted({s for c in closures for s in c["spans"]})
    restore: list[str] = []
    for c in closures:
        restore += [blk for blk in c["restore"] if blk not in restore]
    return _append_blocks(_drop_spans(fin_text, spans), restore)


#: A graded candidate: the board, its DRC report and :func:`adoption_verdict`.
_Graded = tuple[Path, dict, dict]


def _roll_back(state: _Graded, fr_text: str, fr_report: dict, graded: Callable[[Path], _Graded],
               stem: Path, max_rounds: int, leave: frozenset[str] = frozenset()
               ) -> tuple[_Graded, list[dict[str, Any]], list[str]]:
    """The ladder of :func:`judge_finish`: closures, then whole nets, graded after each round,
    until the board is fit to adopt or no error is left that names finish copper. Errors of the
    types in ``leave`` name nothing. Also returns the closures and the nets put back."""
    rolled: list[str] = []
    closures: list[dict[str, Any]] = []

    def blamed() -> set[str]:
        return set() if state[2]["adopt"] else set(state[2]["errors_added_by_type"]) - leave

    for rnd in range(MAX_CLOSURE_ROUNDS):
        if not (types := blamed()):
            break
        cand_text = state[0].read_text()
        named = offending_closures(fr_text, cand_text, state[1], fr_report, types)
        if not named:
            break
        cand = stem.with_name(f"{stem.name}.cl{rnd + 1}.kicad_pcb")
        cand.write_text(rollback_closures(cand_text, named))
        closures += named
        state = graded(cand)
    for rnd in range(max_rounds):
        if not (types := blamed()):
            break
        cand_text = state[0].read_text()
        touched = set(changed_nets(fr_text, cand_text))
        nets = [n for n in violation_nets(state[1], types) if n in touched and n not in rolled]
        if not nets:
            break
        cand = stem.with_name(f"{stem.name}.rb{rnd + 1}.kicad_pcb")
        cand.write_text(rollback_nets(fr_text, cand_text, nets))
        rolled += nets
        state = graded(cand)
    return state, closures, rolled


def _spoked(state: _Graded, spokes: Callable[[Path], dict], graded: Callable[[Path], _Graded],
            out: Path, summary: dict[str, Any]) -> _Graded:
    """The board with a spoke for each starved pad that can have one, in ``out``, when those pads
    are all it adds and that makes it fit to adopt; otherwise ``state`` as it was.
    ``summary["pad_spokes"]`` says what was done."""
    if (set(state[2]["errors_added_by_type"]) != {_STARVED}
            or state[2]["finished_unrouted"] >= state[2]["fr_unrouted"]):
        return state
    shutil.copy(state[0], out)
    summary["pad_spokes"] = did = spokes(out)
    if not did.get("joined"):
        return state
    if (with_spokes := graded(out))[2]["adopt"]:
        return with_spokes
    did["kept"] = False
    return state


def judge_finish(fr_board: Path, finished: Path, *, fr_report: dict,
                 grade: Callable[[Path], dict], workdir: Path,
                 max_rounds: int = MAX_ROLLBACK_ROUNDS,
                 spokes: Callable[[Path], dict] | None = None
                 ) -> tuple[Path | None, dict[str, Any]]:
    """Grade ``finished`` against ``fr_board`` and, when it routes more but adds
    errors, roll the offending nets back and grade again (at most ``max_rounds``).

    ``grade(board)`` is the caller's refilled DRC against the ORIGINAL rules.
    Before any whole net goes back, the closures the added violations name are
    taken out on their own and the board graded (SR-1933, module docstring) —
    :data:`MAX_CLOSURE_ROUNDS` passes; a net that still offends is then rolled
    back whole as before. ``spokes(board)`` is the caller's
    :func:`..pad_spokes.add_pad_spokes`. With it starved pads are first left out of
    that ladder, and given spokes when they are all that is left. If the board is
    then still not fit to adopt, all of it is dropped (``pad_spokes["kept"]`` is
    false) and the finish goes through the ladder from its start, as without ``spokes``.
    Returns ``(board_to_adopt | None, summary)``; ``summary`` carries the raw
    finish (``finish_unrouted``, ``finish_drc_errors_added_by_type``), the
    candidate finally judged (``finished_unrouted``, ``fr_drc_errors_by_type``,
    ``finished_drc_errors_by_type``, ``errors_added_by_type``),
    ``rolled_back_closures`` (``{net, tracks, vias, restored, errors, at}`` per
    closure taken out), ``rolled_back_nets`` (nets put back WHOLE), and
    ``rejected_reason`` when nothing is adopted. ``pad_spokes`` is there when that
    step ran."""
    summary: dict[str, Any] = {}
    seen: set[str] = set()
    fr_text = fr_board.read_text()

    def graded(board: Path) -> _Graded:
        report = grade(board)
        verdict = adoption_verdict(fr_report, report)
        seen.update(verdict["errors_added_by_type"])
        return board, report, verdict

    def ladder(stem: str, leave: frozenset[str] = frozenset()):
        return _roll_back(first, fr_text, fr_report, graded, workdir / stem, max_rounds, leave)

    first = graded(finished)
    summary.update(finish_unrouted=first[2]["finished_unrouted"],
                   finish_drc_errors_added_by_type=first[2]["errors_added_by_type"])
    if spokes is None:
        (cand, _, verdict), closures, rolled = ladder(finished.stem)
    else:
        state, closures, rolled = ladder(finished.stem, frozenset({_STARVED}))
        cand, _, verdict = _spoked(state, spokes, graded,
                                   workdir / f"{finished.stem}.spokes.kicad_pcb", summary)
        if not verdict["adopt"] and _STARVED in seen:
            (cand, _, verdict), closures, rolled = ladder(f"{finished.stem}.again")
    summary.update({
        "finished_unrouted": verdict["finished_unrouted"],
        "fr_drc_errors_by_type": verdict["fr_drc_errors_by_type"],
        "finished_drc_errors_by_type": verdict["finished_drc_errors_by_type"],
        "errors_added_by_type": verdict["errors_added_by_type"],
        "rolled_back_closures": [
            {"net": c["net"], "tracks": c["tracks"], "vias": c["vias"],
             "restored": len(c["restore"]), "errors": c["errors"],
             "at": [list(p) for p in c["at"]]} for c in closures],
        "rolled_back_nets": rolled})
    if not verdict["adopt"]:
        summary["rejected_reason"] = verdict["reason"]
        return None, summary
    return cand, summary


# --------------------------------------------------------------------------
# SR-2478: no signal track copper on a plane layer ships from the batch finish
# --------------------------------------------------------------------------

def judge_finish_off_planes(fr_board: Path, finished: Path, *, fr_report: dict,
                            grade: Callable[[Path], dict], workdir: Path,
                            plane_info: dict | None,
                            max_rounds: int = MAX_ROLLBACK_ROUNDS,
                            spokes: Callable[[Path], dict] | None = None
                            ) -> tuple[Path | None, dict[str, Any]]:
    """:func:`judge_finish`, held to the SR-1824 plane-layer rule (SR-2478).

    KRT is handed ``--layer-costs -1`` on every plane layer, and on solar it
    still laid VBUS across the In1.Cu GND plane and TPS61235P_SW on In2.Cu: 10
    signal tracks, in a finish that was then adopted. So before the finish is
    judged, every net it gave a signal track on a plane layer
    (:func:`.plane_layers.signal_tracks_added_by_net`) is put back to its
    Freerouting copper (:func:`rollback_nets`), and the stripped board is the
    candidate the DRC grades — the verdict is a fresh DRC of exactly the
    copper that would ship, never an inference. Stripping, not refusing: the
    one net that strays is not a reason to throw away the 50 that do not.

    Afterwards the adopted board is checked once more (the rollbacks only put
    Freerouting copper back, so this cannot fire unless something upstream
    changed): a board that still carries added signal tracks on a plane layer
    is refused. ``plane_info`` is :func:`.plane_layers.detect_plane_layers` of
    the input board; ``None`` (or no plane layer) — the caller opted in to plane
    routing, or the board has none — makes this :func:`judge_finish` exactly.

    The summary gains ``plane_layer_guard``: ``{layers, nets: {net: {layer:
    n}}, rolled_back_nets}``."""
    from .plane_layers import signal_tracks_added_by_net
    layers = list((plane_info or {}).get("layers") or [])
    if not layers:
        return judge_finish(fr_board, finished, fr_report=fr_report, grade=grade,
                            workdir=workdir, max_rounds=max_rounds, spokes=spokes)
    off = signal_tracks_added_by_net(plane_info, fr_board, finished)
    cand = finished
    if off:
        cand = workdir / f"{finished.stem}.offplanes.kicad_pcb"
        cand.write_text(rollback_nets(fr_board.read_text(), finished.read_text(), off))
    adopt, summary = judge_finish(fr_board, cand, fr_report=fr_report, grade=grade,
                                  workdir=workdir, max_rounds=max_rounds, spokes=spokes)
    summary["plane_layer_guard"] = {"layers": layers, "nets": off,
                                    "rolled_back_nets": sorted(off)}
    if adopt is not None and (left := signal_tracks_added_by_net(plane_info, fr_board, adopt)):
        summary["plane_layer_guard"]["left_after_judging"] = left
        summary["rejected_reason"] = (f"the judged board still carries signal tracks on "
                                      f"plane layer(s) {left}")
        return None, summary
    return adopt, summary

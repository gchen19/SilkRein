"""Keep the stored fill of every zone a refill did not change (SR-2718).

KiCad 10's filler is bistable (SR-2698): refilling an unmodified ``solar_charger``
rewrites the GND / +VSYS / +BATT F.Cu fills to the other of two states that differ
by < 0.07 mm. So every caller that refills and SAVES a board — the routed board an
autoroute ships, ``repair_planes`` / ``route_planes`` / ``stitch_planes``, the KRT
arm's own refill, the cooperative finish — rewrote thousands of ``filled_polygon``
points it never touched, and a reviewer's diff of the shipped board was noise.

:func:`transplant_unchanged_fills` puts back the BASELINE's fill (the board the
caller started from) for every zone :func:`~kicad_mcp.zone_fill_diff.compare_zone_fills`
reads as ``jitter``, and leaves KiCad's fill for every ``changed`` one. The
tolerance alone does not prove the old fill still clears its neighbours — a track
moved 0.05 mm toward a pour moves that pour's fill by less than the jitter bound —
so a jitter zone keeps its old fill only when ALL of this holds, and otherwise
KiCad's fill is kept ("when in doubt, take KiCad's"):

* its own definition (outline, net, layers, priority, clearance, thermal and fill
  settings) is the same in both boards;
* the copper around it is the same: every track, arc, via, pad, copper graphic,
  board-edge line and other zone within its outline's bounding box grown by the
  board's largest clearance + 2 mm, compared as a multiset of normalised items
  (uuids, net numbers and the KiCad 9 → 10 spelling changes do not count);
* the design rules it was filled under are the same (``.kicad_pro`` design
  settings + net classes, ``.kicad_dru``);
* every other zone sharing a layer near it is kept or ``identical`` too (a
  higher-priority neighbour's fill knocks this one out).

:func:`refill_keeping_fills` is the one entry point the callers use (refill, then
transplant); :func:`refill_then_drc` adds the DRC backstop: when the after-DRC names
a restored zone in a clearance-class violation, or in any violation the before-DRC
did not have, the board is refilled again with KiCad's fill everywhere and DRC'd
again. Best-effort: a transplant that fails reports why and leaves KiCad's fill.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from .kicad_files import read_project
from .unrun_check import unrun
from .zone_fill_diff import compare_zone_fills, read_zone_fills

#: Added to the board's largest clearance to get how far around a zone's outline
#: a change of copper counts as a change of the zone's surroundings.
SURROUNDINGS_MARGIN_MM = 2.0

#: A restored zone named in one of these after-DRC violations is reverted to
#: KiCad's fill even when the before-DRC had the same violation: a stale stored
#: fill can be within the jitter tolerance and still too close.
CLEARANCE_TYPES = frozenset({
    "clearance", "copper_edge_clearance", "hole_clearance", "shorting_items",
    "tracks_crossing", "zones_intersect", "edge_clearance",
})

_TOP_START_RE = re.compile(r"^\t\(", re.MULTILINE)
_CHILD_START_RE = re.compile(r"^\t\t\(", re.MULTILINE)
_KIND_RE = re.compile(r"\((\w+)")
_NET_TABLE_RE = re.compile(r'^\t\(net (\d+) ("(?:[^"\\]|\\.)*")\)', re.MULTILINE)
_UUID_TOKEN_RE = re.compile(r'\((?:uuid|tstamp) "?[^"\s)]*"?\)')
_NET_NUM_ONLY_RE = re.compile(r"\(net (\d+)\)")
_NET_NUM_NAME_RE = re.compile(r'\(net \d+ ("(?:[^"\\]|\\.)*")\)')
_NET_NAME_RE = re.compile(r'\(net_name "(?:[^"\\]|\\.)*"\)')
#: Defaults KiCad 10 writes and KiCad 9 left implicit (applied after whitespace
#: is collapsed): a resave must not read as changed copper.
_DEFAULT_TOKENS_RE = re.compile(
    r" ?\((?:filled_areas_thickness no|island_removal_mode 0|capping no|filling no"
    r"|(?:covering|plugging) \(front no\) \(back no\))\)")
_FLOAT_RE = re.compile(r"(?<![\w.])-?\d+\.\d+(?![\w.])")
_COORD_RE = re.compile(r"\((?:at|xy|start|end|mid|center) (-?[\d.]+) (-?[\d.]+)")
_SIZE_RE = re.compile(r"\((?:width|size) ([\d.]+)(?: ([\d.]+))?\)")
_COPPER_ITEMS = frozenset({"segment", "arc", "via", "zone", "footprint"})
_FP_KEEP = frozenset({"pad", "zone", "at", "layer", "clearance", "zone_connect",
                      "thermal_width", "thermal_gap"})


def _blocks(text: str, start_re: re.Pattern, end: int | None = None) -> list[str]:
    """Children of one s-expression level, split on KiCad's tab indentation."""
    starts = [m.start() for m in start_re.finditer(text, 0, end or len(text))]
    stop = end if end is not None else text.rfind("\n)") + 1
    return [text[a:b] for a, b in zip(starts, [*starts[1:], stop], strict=True)]


def _num(m: re.Match) -> str:
    v = float(m.group(0))
    return str(int(v)) if v == int(v) else repr(v)


def _norm(s: str, nets: dict[str, str]) -> str:
    """Spelling-free form of an item: no uuids, nets by name, numbers canonical."""
    s = _UUID_TOKEN_RE.sub("", s)
    s = _NET_NAME_RE.sub("", s)
    s = _NET_NUM_NAME_RE.sub(r"(net \1)", s)
    s = _NET_NUM_ONLY_RE.sub(lambda m: f"(net {nets.get(m.group(1), m.group(1))})", s)
    s = _FLOAT_RE.sub(_num, s)
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"\(\s+", "(", re.sub(r"\s+\)", ")", s))
    return _DEFAULT_TOKENS_RE.sub("", s).strip()


def _bbox(s: str) -> tuple | None:
    pts = [(float(x), float(y)) for x, y in _COORD_RE.findall(s)]
    if not pts:
        return None
    grow = max((float(a) for m in _SIZE_RE.findall(s) for a in m if a), default=0.0)
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return (min(xs) - grow, min(ys) - grow, max(xs) + grow, max(ys) + grow)


def _footprint_bbox(kids: list[str], x0: float, y0: float) -> tuple:
    """Children are in footprint-local coords, rotated by the footprint: bound
    them by the farthest one from the origin, in any direction."""
    body = "".join(k for k in kids if not k.lstrip().startswith("(at "))
    pts = [(float(x), float(y)) for x, y in _COORD_RE.findall(body)]
    grow = max((float(a) for m in _SIZE_RE.findall(body) for a in m if a), default=0.0)
    r = max((math.hypot(x, y) for x, y in pts), default=0.0) + grow
    return (x0 - r, y0 - r, x0 + r, y0 + r)


def _zone_head(block: str) -> str:
    i = block.find("\n\t\t(filled_polygon")
    return block if i < 0 else block[:i + 1]


def _fp_kids(block: str) -> list[str]:
    return [k for k in _blocks(block, _CHILD_START_RE)
            if (_KIND_RE.match(k.lstrip()) or [None, ""])[1] in _FP_KEEP
            or ('.Cu"' in k and k.lstrip().startswith("(fp_"))]


def _layers(s: str, kind: str) -> frozenset[str]:
    """Copper layers an item lies on; ``{"*"}`` for all (vias, through pads,
    board-edge graphics, wildcard layer sets)."""
    if kind == "via" or '"Edge.Cuts"' in s:
        return frozenset({"*"})
    found = set(re.findall(r'"([^"\s]*\.Cu)"', s))
    return frozenset({"*"}) if not found or any(
        x.startswith(("*", "F&B")) for x in found) else frozenset(found)


def _item(block: str, nets: dict[str, str]) -> tuple | None:
    """``(kind, signature, bbox, layers)`` of a top-level item that can shape a fill."""
    kind = _KIND_RE.match(block.lstrip())
    kind = kind.group(1) if kind else ""
    if kind == "footprint":
        at = _COORD_RE.search(block)
        if not at:
            return None
        kids = _fp_kids(block)
        sig = "footprint " + " ".join(_norm(k, nets) for k in kids)
        return (kind, sig, _footprint_bbox(kids, float(at.group(1)), float(at.group(2))),
                _layers("".join(k for k in kids if not k.lstrip().startswith(("(at ", "(layer "))),
                        kind))
    if kind not in _COPPER_ITEMS and not (
            kind.startswith("gr_") and ('.Cu"' in block or '"Edge.Cuts"' in block)):
        return None
    body = _zone_head(block) if kind == "zone" else block
    bb = _bbox(body)
    return (kind, _norm(body, nets), bb, _layers(body, kind)) if bb else None


def _parse(text: str) -> dict[str, Any]:
    nets = dict(_NET_TABLE_RE.findall(text))
    items, zones = [], {}
    for block in _blocks(text, _TOP_START_RE):
        it = _item(block, nets)
        if it is None:
            continue
        items.append(it)
        if it[0] == "zone":
            uuid = re.search(r'\(uuid "?([^"\s)]+)"?\)', _zone_head(block))
            if uuid:
                zones[uuid.group(1)] = {"block": block, "sig": it[1], "layers": it[3]}
    return {"items": items, "zones": zones}


def _moved_items(base: dict, saved: dict) -> list[tuple]:
    """Items on one side only (multiset difference of signatures), as
    ``(bbox, layers)``: the copper the caller's edit added, removed or moved.

    KiCad 10 saves a KiCad 9 ``"F&B.Cu"`` pad layer set as ``"*.Cu"`` and, read
    back, that pad carves the INNER pours (SR-2698's testbed note: 0.24-3.38 mm² on
    In1/In2 around solar_charger's J1/J2/J7). An item that differs only by that
    spelling has moved on the inner layers alone."""
    ca = Counter(it[1] for it in base["items"])
    cb = Counter(it[1] for it in saved["items"])
    sides: list[list[tuple]] = [[], []]
    for side, items, only in ((0, base["items"], ca - cb), (1, saved["items"], cb - ca)):
        for kind, sig, bb, layers in items:
            if only.get(sig, 0) > 0 and kind != "zone":
                only[sig] -= 1
                sides[side].append((sig.replace('"F&B.Cu"', '"*.Cu"'), bb, layers))
    pairs = Counter(c for c, _, _ in sides[0]) & Counter(c for c, _, _ in sides[1])
    out = []
    for side in sides:
        budget = Counter(pairs)
        for c, bb, layers in side:
            inner = budget[c] > 0
            budget[c] -= inner
            out.append((bb, frozenset({"inner"}) if inner else layers))
    return out


def _edges(islands: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    if not islands:
        return np.zeros((0, 2)), np.zeros((0, 2))
    return np.vstack(islands), np.vstack([np.roll(p, -1, axis=0) for p in islands])


def _touches(boxes: np.ndarray, islands: list[np.ndarray]) -> bool:
    """Does any box ``(n, 4)`` meet the copper of ``islands`` — cross an edge of it,
    or sit inside it? Exact for segments vs axis-aligned boxes (separating axes:
    x, y and the edge's normal); inside is even-odd at the box centre."""
    p0, p1 = _edges(islands)
    if not len(p0) or not len(boxes):
        return False
    lo, hi = np.minimum(p0, p1), np.maximum(p0, p1)
    d = p1 - p0
    for i in range(0, len(boxes), 64):
        bx = boxes[i:i + 64, None, :]
        hit = ((lo[:, 0] <= bx[..., 2]) & (hi[:, 0] >= bx[..., 0])
               & (lo[:, 1] <= bx[..., 3]) & (hi[:, 1] >= bx[..., 1]))
        if hit.any():
            side = [np.sign(d[:, 0] * (bx[..., 1 + 2 * (c // 2)] - p0[:, 1])
                            - d[:, 1] * (bx[..., 2 * (c % 2)] - p0[:, 0])) for c in range(4)]
            split = (np.minimum.reduce(side) <= 0) & (np.maximum.reduce(side) >= 0)
            if (hit & split).any():
                return True
        cx = (bx[..., 0] + bx[..., 2]) / 2
        cy = (bx[..., 1] + bx[..., 3]) / 2
        cross = ((p0[:, 1] > cy) != (p1[:, 1] > cy)) & (
            cx < p0[:, 0] + (cy - p0[:, 1]) * d[:, 0] / np.where(d[:, 1] == 0, 1e-18, d[:, 1]))
        if (cross.sum(axis=1) % 2 == 1).any():
            return True
    return False


def _on(layers: frozenset[str], layer: str) -> bool:
    return "*" in layers or layer in layers or (
        "inner" in layers and layer.startswith("In"))


def _fills_of(fa: dict, fb: dict, z: str, layers: frozenset[str]) -> list[list]:
    """Zone ``z``'s fill on ``layers``, once per side (tested apart: even-odd
    over both at once would read copper both fills cover as outside)."""
    return [[p for layer, isl in (f.get(z) or {}).get("fills", {}).items()
             if _on(layers, layer) for p in isl] for f in (fa, fb)]


def _meets(boxes: np.ndarray, sides: list[list]) -> bool:
    return any(_touches(boxes, isl) for isl in sides)


def _moved_points(fa: dict, fb: dict, o: str) -> np.ndarray:
    """Vertices of zone ``o``'s fill that are on one side only: where it moved."""
    def pts(f):
        isl = [p for ps in (f.get(o) or {}).get("fills", {}).values() for p in ps]
        return {tuple(r) for r in np.vstack(isl).tolist()} if isl else set()
    diff = pts(fa) ^ pts(fb)
    return np.array(sorted(diff), dtype=float).reshape(-1, 2)


def _grow(boxes: list, margin: float) -> np.ndarray:
    a = np.array(boxes, dtype=float).reshape(-1, 4)
    return a + np.array([-margin, -margin, margin, margin])


def _decide(base: dict, saved: dict, fills: tuple[dict, dict], status: dict[str, str],
            margin: float, rules_same: bool) -> tuple[list[str], dict[str, str]]:
    """Which jitter zones keep the baseline fill, and why the others do not."""
    fa, fb = fills
    moved = _moved_items(base, saved)
    keep, why = [], {}
    for z, st in status.items():
        if st != "jitter":
            continue
        a, b = base["zones"].get(z), saved["zones"].get(z)
        if a is None or b is None:
            why[z] = "zone missing on one side"
        elif not rules_same:
            why[z] = "design rules differ"
        elif a["sig"] != b["sig"]:
            why[z] = "zone definition differs"
        elif _fill_section(a["block"]) is None or _fill_section(b["block"]) is None:
            why[z] = "fill block not in the expected shape"
        elif any(_meets(_grow([bb], margin), _fills_of(fa, fb, z, frozenset({layer})))
                 for bb, layers in moved for layer in fa[z]["fills"] if _on(layers, layer)):
            why[z] = "copper near the zone's fill was added, removed or moved"
        else:
            keep.append(z)
    return _drop_neighbours(keep, why, saved, fills, status, margin), why


def _drop_neighbours(keep: list[str], why: dict, saved: dict, fills: tuple[dict, dict],
                     status: dict[str, str], margin: float) -> list[str]:
    """A kept zone next to a zone that took KiCad's fill — where that one's fill
    moved — takes KiCad's fill too (a higher-priority neighbour knocks it out)."""
    fa, fb = fills
    changed = True
    while changed:
        changed = False
        for z in list(keep):
            zl = saved["zones"][z]["layers"]
            for o, oz in saved["zones"].items():
                if o == z or o in keep or status.get(o) in (None, "identical"):
                    continue
                if not ("*" in zl | oz["layers"] or zl & oz["layers"]):
                    continue
                pts = _moved_points(fa, fb, o)
                if len(pts) and _meets(_grow(np.hstack([pts, pts]), margin),
                                       _fills_of(fa, fb, z, oz["layers"])):
                    keep.remove(z)
                    why[z] = f"neighbouring zone {o} took KiCad's fill next to it"
                    changed = True
                    break
    return keep


def _rules(board: Path) -> tuple[Any, str]:
    """The design rules a fill of ``board`` reads, from its sidecars."""
    pro, dru = board.with_suffix(".kicad_pro"), board.with_suffix(".kicad_dru")
    settings: Any = None
    if pro.exists():
        try:
            data = read_project(pro)
            settings = [(data.get("board") or {}).get("design_settings"),
                        data.get("net_settings")]
        except (ValueError, OSError):
            settings = pro.read_text(errors="replace")
    return settings, (dru.read_text(errors="replace") if dru.exists() else "")


def _max_clearance(rules: tuple[Any, str]) -> float:
    vals = [float(v) for v in re.findall(r'clearance"\s*:\s*([\d.]+)', json.dumps(rules[0]))]
    vals += [float(v) for v in re.findall(r"\(min ([\d.]+)\s*mm\)", rules[1])]
    return max(vals, default=0.5)


def _fill_section(block: str) -> str | None:
    """The zone's ``(filled_polygon …)`` children, or ``None`` when anything else
    sits among or after them (then the block is not spliced)."""
    i = block.find("\n\t\t(filled_polygon")
    j = block.rstrip().rfind("\n\t)")
    if i < 0 or j < i:
        return None
    sec = block[i + 1:j + 1]
    heads = [ln for ln in sec.splitlines() if ln.startswith("\t\t(")]
    return sec if all(h.startswith("\t\t(filled_polygon") for h in heads) else None


def _status(cmp: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    rank = {"identical": 0, "jitter": 1, "changed": 2}
    for st in ("identical", "jitter", "changed"):
        for row in cmp.get(st, []):
            z = row["zone"]
            if rank[st] >= rank.get(out.get(z, "identical"), 0):
                out[z] = st
    return out


def transplant_unchanged_fills(board: Path | str, baseline: Path | str, *,
                               rules_from: Path | str | None = None) -> dict:
    """Put ``baseline``'s fill back into the refilled ``board`` (in place) for every
    zone the refill only jittered and whose surroundings did not change.

    ``rules_from`` is where the refill read its rules (default: ``board``'s own
    sidecars); they must match ``baseline``'s for any zone to be kept. Returns
    ``{checked, kept, kicad_fill, identical, changed, fill_lines_restored}``;
    ``kicad_fill`` maps each jitter zone left with KiCad's fill to the reason."""
    board, baseline = Path(board), Path(baseline)
    try:
        text_b, text_s = baseline.read_text(), board.read_text()
        fa, fb = read_zone_fills(text_b), read_zone_fills(text_s)
        status = _status(compare_zone_fills(fa, fb))
        base, saved = _parse(text_b), _parse(text_s)
        rules_b = _rules(baseline)
        rules_same = rules_b == _rules(Path(rules_from) if rules_from else board)
        margin = _max_clearance(rules_b) + SURROUNDINGS_MARGIN_MM
        keep, why = _decide(base, saved, (fa, fb), status, margin, rules_same)
    except Exception as exc:  # best-effort: KiCad's fill stays
        return unrun(exc, expected=(OSError,), what="zone-fill transplant")
    restored = 0
    for z in keep:
        old = saved["zones"][z]["block"]
        sec_new, sec_old = _fill_section(old), _fill_section(base["zones"][z]["block"])
        text_s = text_s.replace(old, old.replace(sec_new, sec_old, 1), 1)
        restored += sec_old.count("\n")
    if keep:
        board.write_text(text_s)
    return {"checked": True, "kept": sorted(keep), "kicad_fill": why,
            "identical": sorted(z for z, s in status.items() if s == "identical"),
            "changed": sorted(z for z, s in status.items() if s == "changed"),
            "fill_lines_restored": restored, "margin_mm": round(margin, 3)}


def refill_keeping_fills(cli, board: Path | str, *, baseline: Path | str | None,
                         rules_from: Path | str | None = None):
    """``cli.refill_zones(board)``, then :func:`transplant_unchanged_fills` from
    ``baseline`` (skipped when ``None``). Returns ``(refill result, transplant)``."""
    res = cli.refill_zones(Path(board), rules_from=rules_from)
    if baseline is None or not getattr(res, "ok", True):
        return res, None
    return res, transplant_unchanged_fills(board, baseline, rules_from=rules_from)


def _vkey(v: dict) -> tuple:
    return v.get("type"), tuple(sorted(i.get("uuid", "") for i in v.get("items", [])))


def kept_fill_violations(transplant: dict | None, before: dict | None,
                         after: dict | None) -> list[str]:
    """Restored zones the after-DRC names in a clearance-class violation, or in a
    violation the before-DRC (``baseline``'s, stored fills) did not have."""
    kept = set((transplant or {}).get("kept") or [])
    if not kept or not after:
        return []
    rows = lambda r: (r or {}).get("violations", []) + (r or {}).get("unconnected_items", [])  # noqa: E731
    seen = {_vkey(v) for v in rows(before)}
    bad = {i.get("uuid") for v in rows(after)
           if v.get("type") in CLEARANCE_TYPES or _vkey(v) not in seen
           for i in v.get("items", []) if i.get("uuid") in kept}
    return sorted(bad)


def refill_then_drc(cli, board: Path | str, *, baseline: Path | str | None,
                    rules_from: Path | str | None, drc: Callable[[], Any],
                    before_report: dict | None):
    """Refill keeping unchanged fills, DRC with ``drc()``, and fall back to KiCad's
    fill everywhere when that DRC flags a restored zone. Returns
    ``(refill result, transplant, drc result)``."""
    res, tr = refill_keeping_fills(cli, board, baseline=baseline, rules_from=rules_from)
    after = drc()
    bad = kept_fill_violations(tr, before_report, getattr(after, "report", None))
    if bad:
        res = cli.refill_zones(Path(board), rules_from=rules_from)
        tr = {**tr, "kept": [], "reverted": bad, "fill_lines_restored": 0}
        after = drc()
    return res, tr, after


def refill_and_drc(cli, board: Path | str, *, baseline: Path | str | None,
                   rules_from: Path | str | None, report_path: Path,
                   before_report: dict | None, refill: bool = True,
                   drc_rules_from: Path | str | None = None) -> tuple[Any, dict]:
    """The after-DRC of a board some router or repair wrote, refilled first when
    ``refill`` (kicad-cli DRC is zone-blind on an unfilled pour, SR-1450) and with
    ``baseline``'s fill kept wherever the refill only jittered it. Returns the DRC
    result and the keys the caller reports: ``refill_renetted_vias`` (SR-1753),
    ``refill_zone_ids`` (#661), ``zone_fill_transplant`` and ``refill_failed``, each only
    when there is something to say."""
    board = Path(board)

    def drc():
        return cli.drc(board, report_path=report_path, schematic_parity=False,
                       rules_from=drc_rules_from or rules_from)

    if not refill:
        return drc(), {}
    res, tr, after = refill_then_drc(cli, board, baseline=baseline, rules_from=rules_from,
                                     drc=drc, before_report=before_report)
    extra: dict[str, Any] = {}
    renet = getattr(res, "renetted_vias", None)
    if renet:
        extra["refill_renetted_vias"] = renet
    ids = getattr(res, "zone_ids", None)
    if ids:
        extra["refill_zone_ids"] = ids
    if tr is not None:
        extra["zone_fill_transplant"] = tr
    if not getattr(res, "ok", True):          # the DRC saw the pours as they were
        said = str(getattr(res, "stderr", "") or "").strip()[-200:]
        extra["refill_failed"] = said or f"kicad-cli ended with {getattr(res, 'returncode', '?')}"
    return after, extra


__all__ = ["CLEARANCE_TYPES", "SURROUNDINGS_MARGIN_MM", "kept_fill_violations",
           "refill_and_drc", "refill_keeping_fills", "refill_then_drc",
           "transplant_unchanged_fills"]

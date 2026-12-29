"""#491 — Trouting keeps the board's hole rule beside a plated pad with a thin ring.

Trouting (0.5.1, ``Board.collect_items``) keeps ``min_hole_clearance`` from an unplated
hole and from a via. From a plated pad it keeps the copper clearance from the pad's copper
and no more. That covers the hole as long as the pad's ring is wide enough. A mounting
hole drawn as a plated pad with little or no ring has none, and the track it lays 0.2 mm
from the copper is 0.2 mm from the hole, under a 0.25 mm rule. On an inner layer where a
pad has no copper (``remove_unused_layers``) it does not see the hole at all.

So the copy Trouting reads says it on the pad (:func:`stage_holes`): a thin-ringed pad gets
the clearance that covers its hole, a pad without inner copper gets it back, and
:func:`unstage_holes` takes both out of the board Trouting wrote. No other item on the
board is read differently.

A board whose ``.kicad_dru`` has routing rules is another matter. There a pad's own
clearance beats the rules, so it could lower one, and Trouting does keep the hole rule from
every plated pad as soon as a custom ``hole_clearance`` rule exists. It is given one, ahead
of the board's own: KiCad takes the last rule that matches. The cost, on those boards only,
is that Trouting sees a slot as a round hole of its longer side. The board a build of ours
writes already carries such a rule (#504).
"""
from __future__ import annotations

import json
import math
import re
import uuid
from pathlib import Path

from silkrein.core import sexpr
from silkrein.core.authoring.pad_holes import (
    KICAD_HOLE_MM,
    DrilledPad,
    read_drilled_pads,
)

from .derived_rules import _ceil_um10, _children, _read_footprint, _read_pad, class_clearance_of

RULE_NAME = "silkrein: board hole clearance (#491)"

_STATED = re.compile(r"\(constraint\s+hole_clearance\b")
#: The constraints that make Trouting work by the custom rules (its ``rules.ROUTING``).
_ROUTING = re.compile(r"\(constraint\s+(?:clearance|edge_clearance|hole_to_hole|track_width"
                      r"|via_diameter|hole_size)\b")
_CLEARANCE = re.compile(r"\(constraint\s+clearance\s+\(min\s+\"?([\d.]+)\s*(mm|mil|in)?")
_UNIT_MM = {"mm": 1.0, "mil": 0.0254, "in": 25.4}
_VERSION = re.compile(r"\(version\s+\d+\s*\)")
_COMMENT = re.compile(r"^[ \t]*#.*$", re.MULTILINE)


def _project(pcb: Path) -> dict | None:
    try:
        pro = json.loads(pcb.with_suffix(".kicad_pro").read_text())
    except (OSError, ValueError):
        return None
    return pro if isinstance(pro, dict) else None


def _figures(pro: dict) -> tuple[float, float]:
    """``(the board's minimum hole clearance, the smallest copper clearance a net has)``."""
    rules = ((pro.get("board") or {}).get("design_settings") or {}).get("rules") or {}
    hole = rules.get("min_hole_clearance")
    classes = (pro.get("net_settings") or {}).get("classes") or []
    least = min((float(c.get("clearance") or 0.0) for c in classes), default=0.0)
    return (KICAD_HOLE_MM if hole is None else float(hole),
            max(least, float(rules.get("min_clearance") or 0.0)))


def _covering_clearance(pad: DrilledPad, hole_mm: float) -> float:
    """The clearance from the pad's copper that is ``hole_mm`` from its hole everywhere,
    looking every 15 degrees around both ends of the hole."""
    reach = pad.hole.r + hole_mm
    around = ((cx + reach * math.cos(math.radians(d)), cy + reach * math.sin(math.radians(d)))
              for cx, cy in {pad.hole.a, pad.hole.b} for d in range(0, 360, 15))
    return max((pad.copper_gap(x, y) for x, y in around
                if pad.hole.gap(x, y) >= hole_mm - 1e-6), default=0.0)


def _rewrite(path: Path, text: str) -> None:
    """The staged file anew: copied from a read-only one, it is read-only itself."""
    path.unlink(missing_ok=True)
    path.write_text(text)


def stage_holes(pcb: Path) -> dict | None:
    """Tell Trouting, in the staged copy ``pcb`` and the files beside it, about the holes it
    would come too near. ``{mm, pads, how}``, with ``undo`` for :func:`unstage_holes` when
    pads were changed; ``None`` when nothing was needed."""
    pro = _project(pcb)
    if pro is None:
        return None
    hole, least = _figures(pro)
    dru = pcb.with_suffix(".kicad_dru")
    own = dru.read_text(errors="replace") if dru.exists() else ""
    read = _COMMENT.sub(lambda m: " " * len(m.group()), own)
    if _STATED.search(read):
        return None
    head = _VERSION.search(read)
    if head and _ROUTING.search(read):
        least = min([least, *(float(v) * _UNIT_MM[u or "mm"] for v, u in _CLEARANCE.findall(read))])
        pads = sorted({p["name"] for p in _pads(pcb.read_text(errors="replace"))
                       if p["bare_inside"] or _covering_clearance(p["hole"], hole) > least + 1e-6})
        if not pads:
            return None
        rule = f'\n(rule "{RULE_NAME}" (constraint hole_clearance (min {hole:g}mm)))\n'
        _rewrite(dru, own[:head.end()] + rule + own[head.end():])
        return {"mm": hole, "pads": pads, "how": "rule"}
    text, undo = _stage_pads(pcb.read_text(errors="replace"), pro, hole, least)
    if not undo:
        return None
    _rewrite(pcb, text)
    return {"mm": hole, "pads": sorted({u["name"] for u in undo.values()}),
            "how": "pad clearance", "undo": undo}


def _pads(text: str):
    """Every plated pad with a hole: its name, its spans and what it says of itself."""
    inner = '"In1.Cu"' in text
    for head, fb, _ in _children(text, text.index("(")):
        if head not in ("footprint", "module"):
            continue
        _, fp_clr, ref, pads = _read_footprint(text, fb)
        at = next((text[b:e] for h, b, e in _children(text, fb) if h == "at"), "(at 0 0)")
        for pb, pe in pads:
            spans = {h: (b, e) for h, b, e in _children(text, pb)}
            if "drill" not in spans or re.match(r'\(pad\s+(?:"[^"]*"|\S+)\s+np_', text[pb:pe]):
                continue
            on = [h for h in ("remove_unused_layers", "keep_end_layers")
                  if h in spans and not re.search(r"\bno\b", text[slice(*spans[h])])]
            hole = read_drilled_pads(
                sexpr.loads(f'(kicad_pcb (footprint "x" {at} {text[pb:pe]}))'), ref or "?")
            if hole:
                yield {**_read_pad(text, pb), "fp": fp_clr, "span": (pb, pe), "spans": spans,
                       "hole": hole[0], "name": hole[0].name,
                       "bare_inside": bool(on) and on[0] != "keep_end_layers"
                       and (inner or len(on) == 1)}


def _stage_pads(text: str, pro: dict, hole_mm: float, least: float) -> tuple[str, dict]:
    class_clr = class_clearance_of(pro)
    edits: list[tuple[int, int, str]] = []
    undo: dict[str, dict] = {}
    for pad in _pads(text):
        was: dict[str, str] = {}
        # KiCad: a pad's own clearance beats its footprint's beats its net class
        have = max(pad["own"] or pad["fp"] or class_clr(pad["net"] or ""), least)
        need = _covering_clearance(pad["hole"], hole_mm)
        end = pad["span"][1] - 1
        if need > have + 1e-6:
            b, e = pad["own_span"] or (end, end)
            was["clearance"] = text[b:e]
            edits.append((b, e, f"(clearance {_ceil_um10(need):g})"))
        if pad["bare_inside"]:
            spans = [pad["spans"][h] for h in ("remove_unused_layers", "keep_end_layers")
                     if h in pad["spans"]]
            was["remove_unused_layers"] = " ".join(text[b:e] for b, e in spans)
            edits += [(b, e, "" if i else "(remove_unused_layers no)")
                      for i, (b, e) in enumerate(spans)]
        if not was:
            continue
        name = pad["uuid"]
        if not name:                            # an old file: KiCad would make one up on saving
            name = str(uuid.uuid4())
            edits.append((end, end, f'(uuid "{name}")'))
        undo[name] = {"name": pad["name"], "was": was}
    for b, e, new in sorted(edits, reverse=True):
        text = text[:b] + new + text[e:]
    return text, undo


def unstage_holes(text: str, undo: dict) -> tuple[str, int]:
    """The routed board with the pads as they were, and how many were put back."""
    edits: list[tuple[int, int, str]] = []
    done = 0
    for head, fb, _ in _children(text, text.index("(")):
        if head not in ("footprint", "module"):
            continue
        for h, pb, pe in _children(text, fb):
            kept = undo.get(_read_pad(text, pb)["uuid"] or "") if h == "pad" else None
            if kept is None:
                continue
            done += 1
            for what, was in kept["was"].items():
                heads = (what, "keep_end_layers") if what == "remove_unused_layers" else (what,)
                spans = [(b, e) for k, b, e in _children(text, pb) if k in heads]
                edits += [(b, e, "" if i else was)
                          for i, (b, e) in enumerate(spans or [(pe - 1, pe - 1)])]
    for b, e, new in sorted(edits, reverse=True):
        text = text[:b] + new + text[e:]
    return text, done

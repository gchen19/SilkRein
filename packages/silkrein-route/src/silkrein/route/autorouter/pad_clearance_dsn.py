"""A pad's own clearance override, carried into the Specctra DSN (#489).

KiCad lets a pad (or its footprint) state a clearance of its own, and its DRC
grades other nets' copper against it. ``pcbnew.ExportSpecctraDSN`` drops it: the
DSN has one clearance per net class, so Freerouting keeps the class clearance to
a pad that asks for more. #446 stages exactly such overrides (a pad's solder-mask
opening), which made Freerouting the one engine that never saw them.

Specctra has the hook, and Freerouting reads it: a ``(place …)`` may give a pin
its own clearance class,

    (place J1 113225 -48250 back 90 (PN x) (pin 2 (clearance_class padclr210)))

and Freerouting names a clearance class after every net class that carries its
own clearance rule. So for each distinct override value this module writes

* an empty net class ``padclr<um>`` with that clearance (its only job is to
  make the clearance class exist),
* one ``class_class`` between it and every other net class, at the larger of
  the override and that class's own clearance,
* the ``(pin … (clearance_class …))`` entries.

Only an override **wider** than the pad's net-class clearance is carried: a
narrower one would let the router closer than the DSN's class rule already
does, which is not this module's business. A board with no such pad is left
byte-identical.

**An unplated hole is no pin (#491).** It reaches the DSN as a round keep-out of its
image, wide enough for the board's hole clearance and no more, so a mounting hole that
asks for 1.27 mm got copper at 1.08 mm. A place may give a keep-out a clearance class as
it does a pin, by name. KiCad writes none, so every keep-out of the image is named first:
with one left blank Freerouting renames them all, and drops the class without a word. Not
a hole with a pad nearer than it asks: nothing could then reach that pad. Not a slot.

The round trip (Freerouting keeps the distance) is checked by
``tests/test_pad_clearance_dsn_489.py``; like :mod:`dsn_si`, a jar other than
the pinned one is not covered.
"""
from __future__ import annotations

import math
import os
import re
from pathlib import Path

from .derived_rules import _children, _read_footprint, _read_pad, stated_clearance
from .dsn_si import (
    _detect_unit,
    _find_scope_close,
    _fmt,
    _mm_to_unit,
    _quote_if_needed,
)
from .edge_keepout import pad_discs_mm
from .edge_outline import from_polygon, pad_polygon

_TOKEN = r'(?:"(?:[^"\\]|\\.)*"|[^\s()]+)'


def pad_overrides(pcb_text: str) -> dict[tuple[str, str], float]:
    """``(reference, pad number) -> clearance override (mm)`` for every pad
    whose own or footprint clearance is set. Pads sharing a number in one
    footprint take the largest. Not a round hole without a copper ring: it is
    no pin in the DSN (:func:`hole_overrides`)."""
    out: dict[tuple[str, str], float] = {}
    for head, fb, _ in _children(pcb_text, pcb_text.index("(")):
        if head not in ("footprint", "module"):
            continue
        _margin, fp_clr, ref, pads = _read_footprint(pcb_text, fb)
        for pb, pe in pads:
            m = re.match(rf"\(pad\s+({_TOKEN})", pcb_text[pb:pe])
            if not m or not ref or _bare_hole(pcb_text[pb:pe]):
                continue
            clr = stated_clearance(_read_pad(pcb_text, pb)["own"], fp_clr)
            if clr:
                key = (ref, m.group(1).strip('"'))
                out[key] = max(out.get(key, 0.0), clr)
    return out


def _bare_hole(pad: str) -> bool:
    size, drill = (re.search(rf"\({key}\s+([\d.]+)", pad) for key in ("size", "drill"))
    return bool(re.match(rf"\(pad\s+{_TOKEN}\s+np_thru_hole\s+circle\b", pad)
                and size and drill and float(size[1]) <= float(drill[1]))


def hole_overrides(pcb_text: str) -> list[tuple[float, float, float, float]]:
    """``(x, y, drill, clearance)`` in mm of every round unplated hole whose own or
    footprint clearance is set, where it lies on the board."""
    return _unplated_overrides(pcb_text)[0]


def _unplated_overrides(pcb_text: str) -> tuple[list[tuple[float, float, float, float]], int]:
    """:func:`hole_overrides`, and how many slots state a clearance."""
    out, slots = [], 0
    for head, fb, _ in _children(pcb_text, pcb_text.index("(")):
        if head not in ("footprint", "module"):
            continue
        _margin, fp_clr, _ref, pads = _read_footprint(pcb_text, fb)
        fx, fy, turn = next((_at(pcb_text[b:e]) for h, b, e in _children(pcb_text, fb)
                             if h == "at"), (0.0, 0.0, 0.0))
        c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
        for pb, pe in pads:
            body = pcb_text[pb:pe]
            if not re.match(rf"\(pad\s+{_TOKEN}\s+np_thru_hole\b", body):
                continue
            clr = stated_clearance(_read_pad(pcb_text, pb)["own"], fp_clr)
            drill = re.search(r"\(drill\s+([\d.]+)", body)
            slots += bool(clr and re.search(r"\(drill\s+oval\b", body))
            if clr and drill:
                x, y, _ = _at(body)
                out.append((fx + x * c + y * s, fy - x * s + y * c, float(drill[1]), clr))
    return out, slots


def _at(text: str) -> tuple[float, float, float]:
    m = re.search(r"\(at\s+(-?[\d.]+)\s+(-?[\d.]+)(?:\s+(-?[\d.]+))?", text)
    return (float(m[1]), float(m[2]), float(m[3] or 0)) if m else (0.0, 0.0, 0.0)


_HOLE = re.compile(rf"\(keepout\s+({_TOKEN})\s+\(circle\s+{_TOKEN}\s+([\d.]+)"
                   r"(?:\s+(-?[\d.]+)\s+(-?[\d.]+))?\s*\)")
_BLANK = re.compile(r'\(\w*keepout\s+("")')
_PLACE = re.compile(rf"\(place\s+({_TOKEN})\s+(-?[\d.]+)\s+(-?[\d.]+)\s+(\w+)\s+(-?[\d.]+)")


def name_holes(dsn: str, holes: list[tuple[float, float, float, float]]
               ) -> tuple[str, dict[str, list[tuple[str, float]]], int]:
    """``dsn`` with a name for each round keep-out that is one of ``holes``
    (:func:`hole_overrides`), ``place -> [(name, clearance wanted from the keep-out)]`` in
    DSN units, and how many holes were left out for a pad nearer than they ask."""
    unit = _detect_unit(dsn)
    mm = 1.0 / _mm_to_unit(1.0, unit)
    pads = [_copper(discs) for _, discs in pad_discs_mm(dsn)] if holes else []
    asked: dict[str, list[tuple[str, float]]] = {}
    names: dict[tuple[int, int], str] = {}
    crowded = set()
    for image, places in _placements(dsn).items():
        start = re.search(rf"\(image\s+{re.escape(image)}(?=[\s)])", dsn) if holes else None
        if start is None:
            continue
        end = _find_scope_close(dsn, start.start())
        spots: dict[tuple[float, float], list[re.Match]] = {}
        for m in _HOLE.finditer(dsn, start.end(), end):
            spots.setdefault((float(m[3] or 0), float(m[4] or 0)), []).append(m)
        for ref, cx, cy, side, turn in places:
            c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
            for k, ((hx, hy), here) in enumerate(spots.items()):
                fx = -hx if side == "back" else hx
                at = (cx + fx * c - hy * s) * mm, -(cy + fx * s + hy * c) * mm
                hole = max((h for h in holes if math.dist(at, h[:2]) < _SAME_MM),
                           key=lambda h: h[2] / 2 + h[3], default=None)
                if hole is None:
                    continue
                ring = min(float(m[2]) for m in here) - _mm_to_unit(hole[2], unit)
                want = _mm_to_unit(hole[3], unit) - ring / 2
                if any(_nearer(pad, at, hole[2] / 2 + hole[3] - _SAME_MM) for pad in pads):
                    if want > 0:                        # else its keep-out covers it
                        crowded.add(hole)
                    continue
                asked.setdefault(ref, []).append((f"hole{k}", want))
                names |= {m.span(1): f"hole{k}" for m in here}
        if any(place[0] in asked for place in places):
            for n, m in enumerate(_BLANK.finditer(dsn, start.end(), end)):
                names.setdefault(m.span(1), f"area{n}")
    for (b, e), name in sorted(names.items(), reverse=True):
        dsn = dsn[:b] + f'"{name}"' + dsn[e:]
    return dsn, asked, len(crowded)


def _copper(discs) -> tuple:
    """``(middle, how far the copper goes from there, [(radius, shape between the discs)])``."""
    x, y = (sum(d[k] for d in discs) / len(discs) for k in (0, 1))
    return ((x, y), max(math.dist((x, y), d[:2]) + d[2] for d in discs),
            [(r, pad_polygon([(d[0], d[1], 0.0) for d in discs if d[2] == r]))
             for r in {d[2] for d in discs}])


def _nearer(pad: tuple, at: tuple[float, float], far: float) -> bool:
    middle, reach, shapes = pad
    return math.dist(at, middle) < reach + far and any(
        from_polygon(shape, *at) - r < far for r, shape in shapes)


#: Two readings of one hole's place: the DSN rounds to 0.1 um, a turned footprint adds a little.
_SAME_MM = 0.003


def _placements(dsn: str) -> dict[str, list[tuple[str, float, float, str, float]]]:
    """``image (as written) -> [(place, x, y, side, angle)]``."""
    out: dict[str, list] = {}
    for cm in re.finditer(rf"\(component\s+({_TOKEN})", dsn):
        out.setdefault(cm[1], []).extend(
            (_unq(m[1]), float(m[2]), float(m[3]), m[4], float(m[5]))
            for m in _PLACE.finditer(dsn, cm.end(), _find_scope_close(dsn, cm.start())))
    return out


def _unq(tok: str) -> str:
    return tok[1:-1] if tok.startswith('"') else tok


def _class_blocks(dsn: str) -> list[tuple[str, float | None, set[str]]]:
    """``(name, clearance or None, nets)`` of every ``(class …)`` in the network."""
    out = []
    for m in re.finditer(rf"\(class\s+({_TOKEN})", dsn):
        end = _find_scope_close(dsn, m.start())
        body = dsn[m.end():end]
        nets = re.match(rf"(?:\s*{_TOKEN})*", body).group(0)      # up to the first child scope
        clr = re.search(
            r"\(rule\b(?:[^()]|\((?!clearance\b)[^()]*\))*\(clearance\s+([\d.]+)\s*\)", body)
        out.append((_unq(m.group(1)), float(clr.group(1)) if clr else None,
                    {_unq(t) for t in re.findall(_TOKEN, nets)}))
    return out


def _pin_nets(dsn: str) -> dict[tuple[str, str], str]:
    """``(reference, pin) -> net`` from the network scope."""
    out: dict[tuple[str, str], str] = {}
    for m in re.finditer(rf"\(net\s+({_TOKEN})\s*\(pins\s+([^()]*)\)", dsn):
        for tok in re.findall(_TOKEN, m.group(2)):
            ref, _, pin = _unq(tok).rpartition("-")
            out[ref, pin] = _unq(m.group(1))
    return out


def augment_text(dsn: str, overrides: dict[tuple[str, str], float],
                 holes: list[tuple[float, float, float, float]] = ()) -> tuple[str, dict]:
    """``dsn`` with ``overrides`` (mm) written as pin clearance classes, ``holes``
    (:func:`hole_overrides`) as those of their keep-outs, and a report ``{pins, classes,
    skipped_not_wider}``, with ``{holes, holes_crowded}`` when there are any."""
    info: dict = {"pins": 0, "classes": {}, "skipped_not_wider": 0}
    if not overrides and not holes:
        return dsn, info
    dsn, asked, crowded = name_holes(dsn, holes)
    if holes:
        info |= {"holes": 0, "holes_crowded": crowded}
    unit = _detect_unit(dsn)
    classes = _class_blocks(dsn)
    net_clr = {net: clr or 0.0 for _n, clr, nets in classes for net in nets}
    pin_net = _pin_nets(dsn)
    default = re.search(r"\(structure\b.*?\(rule\b.*?\(clearance\s+([\d.]+)\s*\)", dsn, re.DOTALL)
    default_clr = float(default.group(1)) if default else 0.0

    by_place: dict[str, list[tuple[str, str, str]]] = {}
    values: dict[str, float] = {}
    # pin names per image, so a pad number maps to every DSN pin that carries it
    # (pcbnew names the second pad "3" of one footprint "3@1").
    image_pins: dict[str, list[str]] = {}
    for im in re.finditer(rf"\(image\s+({_TOKEN})", dsn):
        end = _find_scope_close(dsn, im.start())
        image_pins[_unq(im.group(1))] = [
            _unq(p) for p in re.findall(
                rf"\(pin\s+{_TOKEN}(?:\s+\(rotate\s+[-\d.]+\))?\s+({_TOKEN})\s", dsn[im.end():end])]
    place_image = {place[0]: _unq(image) for image, places in _placements(dsn).items()
                   for place in places}

    for (ref, number), mm in sorted(overrides.items()):
        want = _mm_to_unit(mm, unit)
        for pin in image_pins.get(place_image.get(ref, ""), []):
            if pin.split("@")[0] != number:
                continue
            have = net_clr.get(pin_net.get((ref, pin), ""), default_clr)
            if want <= have + 1e-6:
                info["skipped_not_wider"] += 1
                continue
            name = "padclr" + _fmt(want).replace(".", "p")
            values[name] = want
            by_place.setdefault(ref, []).append(("pin", pin, name))
    least = min([default_clr, *(clr for _n, clr, _nets in classes if clr)])
    for ref, wants in asked.items():
        for hole, want in wants:
            if want > least + 1e-6:
                name = "padclr" + _fmt(want).replace(".", "p")
                values[name] = want
                by_place.setdefault(ref, []).append(("keepout", hole, name))
                info["holes"] += 1
    if not by_place:
        return dsn, info

    for m in reversed(list(re.finditer(rf"\(place\s+({_TOKEN})", dsn))):
        pins = by_place.get(_unq(m.group(1)))
        if pins:                       # scope-scanned: a quoted PN may hold parentheses
            close = _find_scope_close(dsn, m.start())
            info["pins"] += sum(kind == "pin" for kind, _p, _c in pins)
            extra = "".join(f" ({kind} {_quote_if_needed(p)} (clearance_class {c}))"
                            for kind, p, c in pins)
            dsn = dsn[:close] + extra + dsn[close:]

    info["classes"] = dict(sorted(values.items()))
    return _with_classes(dsn, values, classes, default_clr), info


def _with_classes(dsn: str, values: dict[str, float], classes: list, default_clr: float) -> str:
    """``dsn`` with an empty net class per clearance in ``values``, paired with each of
    ``classes`` at the wider clearance of the two."""
    width = re.search(r"\(structure\b.*?\(rule\b.*?\(width\s+([\d.]+)\s*\)", dsn, re.DOTALL)
    blocks = []
    for name, want in sorted(values.items()):
        w = width.group(1) if width else "0"
        blocks.append(f"    (class {name}\n      (rule\n        (width {w})\n"
                      f"        (clearance {_fmt(want)})\n      )\n    )\n")
        for other, clr, _nets in classes:
            pair = _fmt(max(want, clr or default_clr))
            blocks.append(f"    (class_class (classes {name} {_quote_if_needed(other)})\n"
                          f"      (rule (clearance {pair}))\n    )\n")
    net_open = re.search(r"\(network\b", dsn)
    close = _find_scope_close(dsn, net_open.start())
    line = dsn.rfind("\n", 0, close) + 1
    return dsn[:line] + "".join(blocks) + dsn[line:]


def apply(dsn_path: Path | str, pcb: Path | str) -> dict:
    """Carry ``pcb``'s pad clearance overrides into the DSN at ``dsn_path``.
    Rewrites the file only when a pin gets a class or a hole. The report is
    :func:`augment_text`'s, with ``slots`` that state a clearance, if any.
    ``SILKREIN_PAD_CLEARANCE_DSN=off`` skips it (the A/B switch)."""
    if os.environ.get("SILKREIN_PAD_CLEARANCE_DSN", "").lower() == "off":
        return {"pins": 0, "classes": {}, "skipped_not_wider": 0, "off": True}
    pcb = Path(pcb)
    # a caller with a DSN and no board file has no override to carry
    board = pcb.read_text(errors="replace") if pcb.is_file() else ""
    overrides = pad_overrides(board) if board else {}
    holes, slots = _unplated_overrides(board) if board else ([], 0)
    untold = {"slots": slots} if slots else {}
    if not overrides and not holes:
        return {"pins": 0, "classes": {}, "skipped_not_wider": 0, **untold}
    dsn_path = Path(dsn_path)
    text, info = augment_text(dsn_path.read_text(), overrides, holes)
    if info["pins"] or info.get("holes"):
        dsn_path.write_text(text)
    return info | untold


def stamp_untold_holes(result: dict, info: dict | None) -> None:
    """Say on a route ``result`` which unplated holes state a clearance that Freerouting was
    not given (``info`` is :func:`apply`'s): ``hole_clearance_not_told`` and a warning."""
    crowded, slots = ((info or {}).get(k, 0) for k in ("holes_crowded", "slots"))
    if not crowded and not slots:
        return
    result["hole_clearance_not_told"] = {"pad_too_near": crowded, "slots": slots}
    said = [f"{n} {what}" for n, what in ((crowded, "round, with a pad nearer than it asks"),
                                          (slots, "slotted")) if n]
    result.setdefault("warnings", []).append(
        "Freerouting was given only the board's hole clearance for unplated holes that state "
        f"one of their own: {', '.join(said)}. Read hole_clearance in the DRC delta.")

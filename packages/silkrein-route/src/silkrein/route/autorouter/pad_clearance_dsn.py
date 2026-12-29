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
asks for 1.27 mm got copper at 1.08 mm. That keep-out is made as wide as the hole's own
clearance needs (:func:`widen_holes`). Not where a pad of the same footprint would then
lie in it, which would close the pad to its own net, and not for a slot.

The round trip (Freerouting keeps the distance) is checked by
``tests/test_pad_clearance_dsn_489.py``; like :mod:`dsn_si`, a jar other than
the pinned one is not covered.
"""
from __future__ import annotations

import math
import os
import re
from pathlib import Path

from .derived_rules import _children, _read_footprint, _read_pad
from .dsn_si import (
    _detect_unit,
    _find_scope_close,
    _fmt,
    _mm_to_unit,
    _quote_if_needed,
    _trace_defaults,
)
from .edge_keepout import _padstack_extent, _sexpr

_TOKEN = r'(?:"(?:[^"\\]|\\.)*"|[^\s()]+)'


def pad_overrides(pcb_text: str) -> dict[tuple[str, str], float]:
    """``(reference, pad number) -> clearance override (mm)`` for every pad
    whose own or footprint clearance is set. Pads sharing a number in one
    footprint take the largest."""
    out: dict[tuple[str, str], float] = {}
    for head, fb, _ in _children(pcb_text, pcb_text.index("(")):
        if head not in ("footprint", "module"):
            continue
        _margin, fp_clr, ref, pads = _read_footprint(pcb_text, fb)
        for pb, pe in pads:
            m = re.match(rf"\(pad\s+({_TOKEN})", pcb_text[pb:pe])
            if not m or not ref:
                continue
            own = _read_pad(pcb_text, pb)["own"]
            clr = own if own is not None else fp_clr
            if clr and clr > 0:
                key = (ref, m.group(1).strip('"'))
                out[key] = max(out.get(key, 0.0), clr)
    return out


def hole_overrides(pcb_text: str) -> list[tuple[str, float, float, float]]:
    """``(reference, from the footprint's origin, drill, clearance)`` in mm of every round
    unplated hole whose own or footprint clearance is set."""
    out = []
    for head, fb, _ in _children(pcb_text, pcb_text.index("(")):
        if head not in ("footprint", "module"):
            continue
        _margin, fp_clr, ref, pads = _read_footprint(pcb_text, fb)
        for pb, pe in pads:
            body = pcb_text[pb:pe]
            if not re.match(rf"\(pad\s+{_TOKEN}\s+np_thru_hole\b", body):
                continue
            own = _read_pad(pcb_text, pb)["own"]
            clr = own if own is not None else fp_clr
            at = re.search(r"\(at\s+(-?[\d.]+)\s+(-?[\d.]+)", body)
            drill = re.search(r"\(drill\s+([\d.]+)", body)
            if ref and clr and at and drill:
                out.append((ref, math.hypot(float(at[1]), float(at[2])), float(drill[1]), clr))
    return out


def widen_holes(dsn: str, holes: list[tuple[str, float, float, float]]) -> tuple[str, dict]:
    """``dsn`` with the keep-out of each of ``holes`` (:func:`hole_overrides`) as wide as its
    clearance needs beside the router's own, and ``{widened, not_widened}`` counts. An image
    is shared by its footprints, so the one that asks most counts."""
    unit = _detect_unit(dsn)
    router = min([_trace_defaults(dsn)[1], *(c for _n, c, _nets in _class_blocks(dsn) if c)])
    extent = {_unq(m.group(1)): max((math.hypot(x, y) + r for x, y, r in _padstack_extent(
        _sexpr(dsn[m.start():_find_scope_close(dsn, m.start()) + 1])[0])), default=0.0)
        for m in re.finditer(rf"\(padstack\s+({_TOKEN})", dsn)}
    edits, kept = [], 0
    for im in re.finditer(rf"\(image\s+({_TOKEN})", dsn):
        end = _find_scope_close(dsn, im.start())
        refs = _placed_as(dsn, _unq(im.group(1)))
        asked = [(_mm_to_unit(at, unit), _mm_to_unit(drill, unit), _mm_to_unit(clr, unit))
                 for ref, at, drill, clr in holes if ref in refs]
        pins = [(float(m[2]), float(m[3]), extent.get(_unq(m[1]), 0.0))
                for m in _PIN.finditer(dsn, im.end(), end)] if asked else []
        for m in _HOLE.finditer(dsn, im.end(), end) if asked else ():
            wide, x, y = float(m[2]), float(m[3] or 0), float(m[4] or 0)
            # pcbnew mirrors a back footprint; how far out the hole is stays the same
            need = max((drill + 2 * (clr - router) for at, drill, clr in asked
                        if abs(at - math.hypot(x, y)) <= _mm_to_unit(0.002, unit)
                        and drill <= wide + 1e-6), default=0.0)
            if need <= wide + 1e-6:
                continue
            if any(math.hypot(px - x, py - y) - r < need / 2 + router for px, py, r in pins):
                kept += 1
                continue
            edits.append((m.start(2), m.end(2), _fmt(math.ceil(need))))
    for b, e, new in reversed(edits):
        dsn = dsn[:b] + new + dsn[e:]
    return dsn, {"widened": len(edits), "not_widened": kept}


_HOLE = re.compile(rf'(\(keepout\s+{_TOKEN}\s+\(circle\s+{_TOKEN}\s+)([\d.]+)'
                   r'(?:\s+(-?[\d.]+)\s+(-?[\d.]+))?\s*\)')
_PIN = re.compile(rf"\(pin\s+({_TOKEN})(?:\s+\(rotate\s+[-\d.]+\))?\s+{_TOKEN}"
                  r"\s+(-?[\d.]+)\s+(-?[\d.]+)")


def _placed_as(dsn: str, image: str) -> set[str]:
    """The references placed with ``image``."""
    out: set[str] = set()
    for cm in re.finditer(rf"\(component\s+({_TOKEN})", dsn):
        if _unq(cm.group(1)) == image:
            body = dsn[cm.end():_find_scope_close(dsn, cm.start())]
            out |= {_unq(r) for r in re.findall(rf"\(place\s+({_TOKEN})", body)}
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


def augment_text(dsn: str, overrides: dict[tuple[str, str], float]) -> tuple[str, dict]:
    """``dsn`` with ``overrides`` (mm) written as pin clearance classes, and a
    report ``{pins, classes, skipped_not_wider}``."""
    info: dict = {"pins": 0, "classes": {}, "skipped_not_wider": 0}
    if not overrides:
        return dsn, info
    unit = _detect_unit(dsn)
    classes = _class_blocks(dsn)
    net_clr = {net: clr or 0.0 for _n, clr, nets in classes for net in nets}
    pin_net = _pin_nets(dsn)
    default = re.search(r"\(structure\b.*?\(rule\b.*?\(clearance\s+([\d.]+)\s*\)", dsn, re.DOTALL)
    default_clr = float(default.group(1)) if default else 0.0

    by_place: dict[str, list[tuple[str, str]]] = {}
    values: dict[str, float] = {}
    # pin names per image, so a pad number maps to every DSN pin that carries it
    # (pcbnew names the second pad "3" of one footprint "3@1").
    image_pins: dict[str, list[str]] = {}
    for im in re.finditer(rf"\(image\s+({_TOKEN})", dsn):
        end = _find_scope_close(dsn, im.start())
        image_pins[_unq(im.group(1))] = [
            _unq(p) for p in re.findall(
                rf"\(pin\s+{_TOKEN}(?:\s+\(rotate\s+[-\d.]+\))?\s+({_TOKEN})\s", dsn[im.end():end])]
    place_image: dict[str, str] = {}
    for cm in re.finditer(rf"\(component\s+({_TOKEN})", dsn):
        end = _find_scope_close(dsn, cm.start())
        for pl in re.finditer(rf"\(place\s+({_TOKEN})", dsn[cm.end():end]):
            place_image[_unq(pl.group(1))] = _unq(cm.group(1))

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
            by_place.setdefault(ref, []).append((pin, name))
    if not by_place:
        return dsn, info

    for m in reversed(list(re.finditer(rf"\(place\s+({_TOKEN})", dsn))):
        pins = by_place.get(_unq(m.group(1)))
        if pins:                       # scope-scanned: a quoted PN may hold parentheses
            close = _find_scope_close(dsn, m.start())
            info["pins"] += len(pins)
            extra = "".join(f" (pin {_quote_if_needed(p)} (clearance_class {c}))" for p, c in pins)
            dsn = dsn[:close] + extra + dsn[close:]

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
        info["classes"][name] = want
    net_open = re.search(r"\(network\b", dsn)
    close = _find_scope_close(dsn, net_open.start())
    line = dsn.rfind("\n", 0, close) + 1
    return dsn[:line] + "".join(blocks) + dsn[line:], info


def apply(dsn_path: Path | str, pcb: Path | str) -> dict:
    """Carry ``pcb``'s pad clearance overrides into the DSN at ``dsn_path``.
    Rewrites the file only when a pin gets a class or a hole a wider keep-out (``holes``).
    ``SILKREIN_PAD_CLEARANCE_DSN=off`` skips it (the A/B switch)."""
    if os.environ.get("SILKREIN_PAD_CLEARANCE_DSN", "").lower() == "off":
        return {"pins": 0, "classes": {}, "skipped_not_wider": 0, "off": True}
    pcb = Path(pcb)
    # a caller with a DSN and no board file has no override to carry
    overrides = pad_overrides(pcb.read_text(errors="replace")) if pcb.is_file() else {}
    if not overrides:
        return {"pins": 0, "classes": {}, "skipped_not_wider": 0}
    dsn_path = Path(dsn_path)
    text, info = augment_text(dsn_path.read_text(), overrides)
    if holes := hole_overrides(pcb.read_text(errors="replace")):
        text, info["holes"] = widen_holes(text, holes)
    if info["pins"] or info.get("holes", {}).get("widened"):
        dsn_path.write_text(text)
    return info

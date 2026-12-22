"""Verifying a footprint that is drawn turned against KiCad's (#575, #576).

EasyEDA draws an SOIC lying down with pin 1 at the bottom left, KiCad upright
with pin 1 at the top left; datasheets draw a DPAK tab-up. Every pad is where the
part needs it, so this is no contradiction; only a placement file's rotation is
counted from another zero.

The whole footprint is turned, body and marks with the pads. Turning the pads
alone would hide pads that sit beside the body or round the wrong end of a diode.
"""
from __future__ import annotations

import dataclasses
import math
import tempfile
from collections.abc import Callable
from pathlib import Path

import sexpdata
from silkroute.core import sexpr
from silkroute.parts.extraction.generate_part_result import GeneratePartResult

_GRAPHICS = ("fp_line", "fp_rect", "fp_poly", "fp_circle", "fp_arc")
_KEPT = ("attr", "layer", "pad", "net_tie_pad_groups", "solder_mask_margin",
         "solder_paste_margin", "solder_paste_ratio", *_GRAPHICS)
_POINTS = ("start", "mid", "end", "center", "xy")


def turned_footprint(text: str, degrees: int) -> str | None:
    """The footprint of ``text``, its pads and its drawing turned by ``degrees`` (a
    multiple of 90) counter-clockwise about its origin. Texts, zones and the 3D model
    are left out. None when it is not a footprint."""
    root = sexpr.loads(text)
    if sexpr.tag_of(root) not in ("footprint", "module"):
        return None
    cos, sin = round(math.cos(math.radians(degrees))), round(math.sin(math.radians(degrees)))

    def turn(node: list) -> None:
        x, y = float(node[1]), float(node[2])
        node[1:3] = [x * cos + y * sin, y * cos - x * sin]

    kept = [c for c in root[1:] if not isinstance(c, list) or sexpr.tag_of(c) in _KEPT]
    for node in (c for c in kept if isinstance(c, list)):
        if sexpr.tag_of(node) == "pad":
            at = sexpr.first(node, "at")
            if at is None:
                return None
            angle = float(at[3]) if len(at) > 3 else 0.0
            turn(at)
            at[3:] = [(angle + degrees) % 360]
        elif sexpr.tag_of(node) in _GRAPHICS:
            holder = sexpr.first(node, "pts") or node
            for point in holder[1:]:
                if isinstance(point, list) and sexpr.tag_of(point) in _POINTS:
                    turn(point)
    return sexpdata.dumps([root[0], *kept])


def verify_in_any_turn(
    res: GeneratePartResult, verify: Callable[[GeneratePartResult], None],
) -> None:
    """``verify(res)``; when that contradicts the part, once more with the footprint
    turned by 90, 180 and 270 degrees. A turn that is confirmed counts most, then the
    first that is not contradicted."""
    verify(res)
    if (res.verification or {}).get("status") != "contradicted" or res.kicad_mod_path is None:
        return
    mod = Path(res.kicad_mod_path)
    found: list[tuple[int, dict]] = []
    try:
        text = mod.read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / mod.name      # the name says which package it is
            for degrees in (90, 180, 270):
                turned = turned_footprint(text, degrees)
                if turned is None:
                    return
                copy.write_text(turned, encoding="utf-8")
                # fidelity and compliance are the file's own and stay.
                trial = dataclasses.replace(
                    res, ok=True, error=None, kicad_mod_path=copy, verification=None,
                    warnings=[])
                verify(trial)
                verdict = trial.verification
                if verdict and verdict["status"] != "contradicted":
                    found.append((degrees, verdict))
                    if verdict["status"] == "confirmed":
                        break
    except (OSError, ValueError):
        return
    if not found:
        return
    degrees, verdict = next((f for f in found if f[1]["status"] == "confirmed"), found[0])
    note = (f"the footprint is drawn turned: by {degrees} degrees it lies as KiCad's does. The "
            f"pads fit the part; check its rotation in the placement file")
    res.ok, res.error = True, None
    res.verification = {**verdict, "reasons": [*verdict["reasons"], note]}


__all__ = ["turned_footprint", "verify_in_any_turn"]

#!/usr/bin/env python
"""SR-1260 side-finding — property text on a mirrored symbol is modelled on the
WRONG SIDE of its anchor.

KiCad flips a mirrored symbol's field-text reading direction, so a
``(mirror y)`` part's Reference/Value glyphs render toward −X from the property
anchor. ``obstacle_pool_parser`` only learns about that flip from the
property's OWN ``(effects (justify … mirror))`` token — never from the parent
symbol's ``(mirror x|y)`` flag — and **no file in this repo writes that token**,
hand-authored and KiCad-saved ones included. So every visible property glyph on
a mirrored symbol gets an obstacle box a full text-width away from its ink:
real caption collisions go unseen, and blank canvas is defended.

This is the property-text twin of the SR-399 fix, which taught the same parser to
honour ``(mirror …)`` for PINS.

Usage:

    .venv/bin/python scripts/mirror_caption_census_1260.py <dir-or-file> [out.json]

Counts, per file, the mirrored symbols and the visible Reference/Value glyphs
whose box lands on the wrong side. See
``design/sch_gd_1260_soft_tier_adjudication_2026-08-29.md``.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import sexpdata


def _tag(node) -> str:
    if not (isinstance(node, list) and node):
        return ""
    head = node[0]
    return str(head.value() if hasattr(head, "value") else head)


def _child(node, name):
    for c in (node[1:] if isinstance(node, list) else []):
        if isinstance(c, list) and _tag(c) == name:
            return c
    return None


def _hidden(effects) -> bool:
    if effects is None:
        return False
    hide = _child(effects, "hide")
    return hide is not None and str(hide[1]) == "yes"


def audit(sch: Path) -> dict:
    tree = sexpdata.loads(sch.read_text())
    n_sym = n_mir = 0
    misplaced: list[str] = []
    for node in tree[1:]:
        if not (isinstance(node, list) and _tag(node) == "symbol"):
            continue
        if _child(node, "lib_id") is None:      # a lib_symbols entry, not a placement
            continue
        n_sym += 1
        if _child(node, "mirror") is None:
            continue
        n_mir += 1
        for prop in node[1:]:
            if not (isinstance(prop, list) and _tag(prop) == "property"):
                continue
            key, val = str(prop[1]), str(prop[2])
            effects = _child(prop, "effects")
            if _hidden(effects) or _hidden(prop) or not val.strip():
                continue
            justify = _child(effects, "justify") if effects is not None else None
            tokens = [str(t.value() if hasattr(t, "value") else t)
                      for t in (justify[1:] if justify else [])]
            if "mirror" not in tokens:
                misplaced.append(f"{key}={val}")
    return {"symbols": n_sym, "mirrored": n_mir,
            "misplaced_glyphs": len(misplaced), "glyphs": misplaced}


def main(root: Path, json_out: Path | None = None) -> None:
    files = sorted(root.rglob("*.kicad_sch")) if root.is_dir() else [root]
    per_file, tot_sym, tot_mir, tot_bad = {}, 0, 0, 0
    for f in files:
        try:
            rec = audit(f)
        except Exception as e:  # noqa: BLE001
            print(f"  parse fail {f}: {e!r}")
            continue
        tot_sym += rec["symbols"]
        tot_mir += rec["mirrored"]
        tot_bad += rec["misplaced_glyphs"]
        if rec["misplaced_glyphs"]:
            per_file[str(f.relative_to(root) if root.is_dir() else f)] = rec
    print(f"{len(files)} file(s): {tot_sym} placed symbols, {tot_mir} carry "
          f"(mirror ...), {tot_bad} visible property glyphs modelled on the WRONG SIDE")
    print(f"files affected: {len(per_file)}")
    for name, rec in sorted(per_file.items(), key=lambda kv: -kv[1]["misplaced_glyphs"]):
        print(f"  {name:56s} mirrored={rec['mirrored']:3d} "
              f"misplaced={rec['misplaced_glyphs']:3d}  {rec['glyphs'][:3]}")
    if json_out is not None:
        json_out.write_text(json.dumps(per_file, indent=2) + "\n")
        print(f"wrote {json_out}")


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        sys.exit(__doc__)
    main(Path(sys.argv[1]),
         Path(sys.argv[2]) if len(sys.argv) == 3 else None)

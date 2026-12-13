#!/usr/bin/env python3
"""SR-1522 — how much does the placer move when ONE footprint grows a little?

SR-1463 corrects the ``LQFN-40_RVF`` land: pads move 0.30 mm outward on every
side, so U1's courtyard grows 0.6 x 0.6 mm. The placement response to that small,
local, provably-correct change was a whole-board reshuffle, which tripped three
placement gates several steps downstream. This script answers the question that
makes that either a tps546c23 quirk or a corpus-wide property: **apply the same
perturbation to every board and compare.**

Usage (from ``kicad_mcp/``)::

    PYTHONPATH=$PWD .venv/bin/python scripts/placement_sensitivity.py OUTDIR \
        tps546c23 tps65263 adp5052 ...
    PYTHONPATH=$PWD .venv/bin/python scripts/placement_sensitivity.py OUTDIR --null lm2662

One JSON object per board on stdout.

⚠ Two things to keep straight when reading the numbers:

* This drives ``build_pcb(place_board=True, refine=True)`` — no recipe, no
  ``refine_seed``. That is NOT the ``build_project`` path the placement gates
  use, and it is far cheaper (seconds, against ~14 min per gate). Absolute
  millimetres are therefore not comparable with a gate's threshold; the
  instrument is consistent ACROSS boards, which is what a general-vs-specific
  question needs.
* ``--null`` is the control that licenses everything else: same spec, same land,
  built twice. It must report 0.0. Any displacement there is nondeterminism, and
  would mean the perturbed numbers are measuring the placer's mood rather than
  the footprint change. Measured 0.000 mm on 2026-09-07.
"""
from __future__ import annotations

import argparse
import copy
import json
import math
from pathlib import Path

from kicad_mcp import sexpr
from kicad_mcp.authoring.pcb import footprint_catalog as _fc
from kicad_mcp.authoring.pcb.board_emit import build_pcb

#: SR-1463's shape: every pad moves this far OUTWARD, growing the courtyard by 2x.
DELTA_MM = 0.30

_CORPUS = Path("tests/datasets/hand_authored_references")


def perturb_pads(pads: list) -> list:
    """Move every pad ``DELTA_MM`` outward along its dominant axis.

    Pads are ``(name, (x, y), (w, h))`` in footprint-local coords. A pad on the
    left/right side of a QFN has ``|x| > |y|`` and moves in x; a top/bottom pad
    moves in y. A pad centred on an axis (a thermal pad at the origin) does not
    move, which is what SR-1463 does too.
    """
    out = []
    for name, (x, y), wh in pads:
        if abs(x) >= abs(y):
            x = x + math.copysign(DELTA_MM, x) if x else x
        else:
            y = y + math.copysign(DELTA_MM, y) if y else y
        out.append((name, (x, y), wh))
    return out


def part_positions(pcb_path: Path | str) -> dict[str, tuple[float, float]]:
    root = sexpr.load(Path(pcb_path))
    out: dict[str, tuple[float, float]] = {}
    for fp in sexpr.find_all(root, "footprint"):
        ref = None
        for prop in sexpr.find_all(fp, "property"):
            if len(prop) > 2 and prop[1] == "Reference":
                ref = prop[2]
        at = next(iter(sexpr.find_all(fp, "at")), None)
        if ref and at:
            out[ref] = (float(at[1]), float(at[2]))
    return out


def largest_catalogued_footprint(spec: dict) -> tuple[str | None, int]:
    """The board's biggest land that the STATIC catalog knows about.

    ⚠ On many boards this is a passive (1206/0805): the IC's land is registered
    at runtime, not in ``FOOTPRINT_CATALOG``. Perturbing a passive grows EVERY
    instance of that package, which is a much larger input change than SR-1463's
    single IC — report those rows separately rather than pooling them.
    """
    best, best_n = None, -1
    for part in spec.get("parts", []):
        entry = _fc.FOOTPRINT_CATALOG.get(part.get("footprint"))
        if entry and len(entry.get("pads") or []) > best_n:
            best, best_n = part["footprint"], len(entry["pads"])
    return best, best_n


def _place(spec: dict, out: Path) -> dict:
    return build_pcb(copy.deepcopy(spec), out, place_board=True, refine=True,
                     strict_footprints=False)


def _displacements(a: dict, b: dict) -> dict[str, float]:
    return {r: math.dist(a[r], b[r]) for r in sorted(set(a) & set(b))}


def study(name: str, spec_path: Path, tmp: Path) -> dict:
    spec = json.loads(spec_path.read_text())
    fp_name, n_pads = largest_catalogued_footprint(spec)
    if not fp_name:
        return {"board": name, "skip": "no catalogued footprint"}

    original = _fc.FOOTPRINT_CATALOG[fp_name]["pads"]
    try:
        before = part_positions(_place(spec, tmp / f"{name}_base.kicad_pcb")["path"])
        _fc.FOOTPRINT_CATALOG[fp_name] = {**_fc.FOOTPRINT_CATALOG[fp_name],
                                          "pads": perturb_pads(original)}
        after = part_positions(_place(spec, tmp / f"{name}_grown.kicad_pcb")["path"])
    finally:
        _fc.FOOTPRINT_CATALOG[fp_name] = {**_fc.FOOTPRINT_CATALOG[fp_name],
                                          "pads": original}

    d = _displacements(before, after)
    ranked = sorted(d.items(), key=lambda kv: -kv[1])
    return {"board": name, "fp": fp_name, "npads": n_pads, "parts": len(d),
            "gt05": sum(1 for v in d.values() if v > 0.5),
            "gt2": sum(1 for v in d.values() if v > 2.0),
            "max": round(ranked[0][1], 3) if ranked else 0.0,
            "top": [(r, round(v, 2)) for r, v in ranked[:5]]}


def null_control(name: str, spec_path: Path, tmp: Path) -> dict:
    """Same spec, same land, twice. Must be 0.0 — see the module docstring."""
    spec = json.loads(spec_path.read_text())
    a = part_positions(_place(spec, tmp / f"{name}_n1.kicad_pcb")["path"])
    b = part_positions(_place(spec, tmp / f"{name}_n2.kicad_pcb")["path"])
    d = _displacements(a, b)
    return {"board": name, "null": True, "parts": len(d),
            "max": round(max(d.values()), 6) if d else 0.0}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("boards", nargs="+")
    ap.add_argument("--null", action="store_true",
                    help="determinism control: build twice UNPERTURBED")
    args = ap.parse_args()
    args.outdir.mkdir(parents=True, exist_ok=True)

    for name in args.boards:
        spec = _CORPUS / name / "spec.json"
        if not spec.exists():
            print(json.dumps({"board": name, "skip": "no spec.json"}), flush=True)
            continue
        fn = null_control if args.null else study
        try:
            print(json.dumps(fn(name, spec, args.outdir)), flush=True)
        except Exception as exc:                      # noqa: BLE001 — a survey
            print(json.dumps({"board": name,
                              "error": f"{type(exc).__name__}: {exc}"[:200]}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

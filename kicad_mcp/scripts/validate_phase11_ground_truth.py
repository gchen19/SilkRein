"""Validate Phase 11 ground_truth.json files for internal consistency.

Catches transcription errors in the hand-labeled oracle BEFORE the extractor
is graded against it. Checks, per file:

- JSON parses; required top-level keys present.
- Every net node's ``ref`` is a declared part.
- Every primary-IC pin name used in a net exists in ``primary_part_pinmap``.
- Every 2-terminal passive (R/C/L/D/LED) is used on exactly 2 distinct pins.
- ``io_ports`` are all real net names; a GND net exists.
- ``design_dependent_values`` / ``recommended_values`` reference declared parts.
- No part is fully dangling (appears on 0 nets).

Run from kicad_mcp/:  .venv/bin/python scripts/validate_phase11_ground_truth.py
Exit code is non-zero if any file fails — usable as a CI / pre-commit guard.
"""
from __future__ import annotations

import glob
import json
import os
import sys

CORPUS = os.path.join(os.path.dirname(__file__), "..", "tests", "datasets", "phase_11")
REQUIRED_KEYS = {"part_number", "topology", "primary_part", "parts", "nets",
                 "io_ports", "recommended_values"}
TWO_PIN_TYPES = {"resistor", "capacitor", "inductor", "diode", "led"}


def validate(path: str) -> list[str]:
    errs: list[str] = []
    try:
        gt = json.load(open(path))
    except (json.JSONDecodeError, OSError) as e:
        return [f"unreadable: {e}"]

    missing = REQUIRED_KEYS - set(gt)
    if missing:
        errs.append(f"missing keys: {sorted(missing)}")
        return errs

    parts = {p["ref"]: p for p in gt["parts"]}
    prim = gt["primary_part"]
    pm = gt.get("primary_part_pinmap", {})
    net_names = {n["name"] for n in gt["nets"]}

    if prim not in parts:
        errs.append(f"primary_part {prim} not in parts")

    pin_use: dict[str, set] = {}
    for net in gt["nets"]:
        for ref, pin in net["nodes"]:
            if ref not in parts:
                errs.append(f"net {net['name']}: undeclared ref {ref}")
            if ref == prim and pm and pin not in pm:
                errs.append(f"net {net['name']}: IC pin {pin!r} not in pinmap")
            pin_use.setdefault(ref, set()).add(pin)

    for ref, p in parts.items():
        pins = pin_use.get(ref, set())
        if not pins:
            errs.append(f"{ref} ({p['type']}) is dangling (on 0 nets)")
        elif p["type"] in TWO_PIN_TYPES and len(pins) != 2:
            errs.append(f"{ref} ({p['type']}) uses {len(pins)} pins {pins} (expected 2)")

    for io in gt["io_ports"]:
        if io not in net_names:
            errs.append(f"io_port {io!r} is not a net")
    if "GND" not in net_names:
        errs.append("no GND net")

    for ref in list(gt["recommended_values"]) + gt.get("design_dependent_values", []):
        if ref not in parts:
            errs.append(f"value for undeclared ref {ref}")

    return errs


def main() -> int:
    files = sorted(glob.glob(os.path.join(CORPUS, "*", "*", "ground_truth.json")))
    if not files:
        print("no ground_truth.json files found (none labeled yet)")
        return 0
    bad = 0
    for f in files:
        rel = os.path.relpath(f, CORPUS)
        errs = validate(f)
        if errs:
            bad += 1
            print(f"ERR  {rel}")
            for e in errs:
                print(f"       - {e}")
        else:
            gt = json.load(open(f))
            print(f"OK   {rel}  ({len(gt['parts'])} parts, {len(gt['nets'])} nets)")
    print(f"\n{len(files)-bad}/{len(files)} valid")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

"""Reduce the builds of ``run.py`` to what ``collect.py`` reads, so that they can be test data (#940).

    python reduce_builds.py OUT test_data/builds.json

Only the fields named in ``KEEP`` are written. The circuits (specs, sheets, boards), the logs and
tracebacks with their local paths, and the scorer's lists of parts and nets stay out.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from collect import ARMS, DRAWING, SLOTS

PART_LISTS = ("parts_missing", "parts_extra", "pins_missing", "pins_extra", "values_changed")
COUNTS = dict.fromkeys(DRAWING, True)
#: ``True``: the value itself, which has to be a plain one or an empty list. A text: written in place of
#: the value, whose own words may hold a local path.
KEEP = {
    "build.json": {**dict.fromkeys(("arm", "stage", "seconds", "error"), True),
                   "intake": {"ok": True, "reason": True}},
    "score.json": {
        "scorer_failed": "the scorer gave no score",
        "netlist": dict.fromkeys(("checked", "equivalent", "shorts", "opens", *PART_LISTS), True),
        "erc": dict.fromkeys(("checked", "new_errors", "new_warnings"), True),
        "drawing": {"checked": True, "original": COUNTS, "candidate": COUNTS, "delta": COUNTS}},
    "result.json": {"sheet_layout": {"drawn_by": True}},
}


def kept(value: object, keep: dict | bool | str, where: str) -> object:
    """``value`` with only what ``keep`` names; an exit when a kept value would carry a circuit."""
    if isinstance(keep, str):
        return keep
    if keep is True:
        if value and isinstance(value, (list, dict)):
            raise SystemExit(f"{where} is not a plain value: decide by hand what of it may be published")
        return value
    return {k: kept(value[k], sub, f"{where}.{k}") for k, sub in keep.items() if k in value}


def reduce_builds(out: Path) -> dict[str, dict]:
    """``{"S/shipped_1": {"build.json": {...}, ...}}`` for every build in ``out``."""
    homes = [h for s in SLOTS for arm in ARMS for h in sorted((out / s).glob(f"{arm}_*"))]
    return {f"{h.parent.name}/{h.name}": {
        name: kept(json.loads((h / name).read_text()), keep, f"{h.parent.name}/{h.name}/{name}")
        for name, keep in KEEP.items() if (h / name).is_file()} for h in homes}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out", type=Path)
    parser.add_argument("file", type=Path)
    a = parser.parse_args()
    a.file.parent.mkdir(parents=True, exist_ok=True)
    a.file.write_text(json.dumps(reduce_builds(a.out), indent=1) + "\n")


if __name__ == "__main__":
    main()

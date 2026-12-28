"""Does a change that means nothing change the drawing? (prototype, no product code)

    python invariance.py CIRCUITS --sample 48 --jobs 4 > invariance.jsonl

Each circuit is drawn three times by the rule layout:

* ``base``;
* ``order``: parts, nets and the pins in each net are listed in another order;
* ``names``: every letter in the name of a signal is swapped for another by one fixed table, so
  ``LED1`` and ``LED2`` stay alike and the names stay as long. Supplies, grounds (as the layout
  itself reads them) and names KiCad made up keep theirs.

A row gives, per variant: whether each part has the place and the turn of ``base``, the crossings,
the rules missed, and how many nets the layout read as another class. ``declined`` stands in their place
when the layout did not draw the circuit. ``order`` ought to change
nothing. ``names`` shows how much of the drawing hangs on what a net is called.
"""
from __future__ import annotations

import argparse
import copy
import json
import random
import string
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

_FROM = string.ascii_uppercase
_TO = "QWXJKZYUHFBMNLOARTSIEVGDCP"
_SWAP = str.maketrans(_FROM + _FROM.lower(), _TO + _TO.lower())


def _classes(spec: dict) -> dict:
    """Net name to ``G``, ``P`` or ``S``, as the layout reads it (use first, then the name)."""
    from silkrein.schematic.authoring.rule_layout.reading import Reading
    from silkrein.schematic.authoring.sch.rule_bridge import layout_spec
    read = Reading(layout_spec(copy.deepcopy(spec)))
    return {n["name"]: "G" if read._is_ground(n["name"]) else "P" if read._is_supply(n["name"]) else "S"
            for n in spec["nets"]}


def _shuffled(spec: dict, rng: random.Random) -> dict:
    out = copy.deepcopy(spec)
    rng.shuffle(out["parts"])
    rng.shuffle(out["nets"])
    for net in out["nets"]:
        rng.shuffle(net["nodes"])
    return out


def _renamed(spec: dict, classes: dict) -> tuple[dict, dict]:
    from silkrein.schematic.authoring.rule_layout.net_use import is_auto_name
    taken = {n["name"] for n in spec["nets"]}
    table = {}
    for name in sorted(taken):
        new = name.translate(_SWAP)
        if classes.get(name) == "S" and not is_auto_name(name) and new not in taken:
            table[name] = new
    out = copy.deepcopy(spec)
    for net in out["nets"]:
        net["name"] = table.get(net["name"], net["name"])
    return out, table


def _draw(spec: dict) -> dict:
    from silkrein.schematic.authoring.rule_layout import MAX_PARTS
    from silkrein.schematic.authoring.sch.rule_bridge import draw_sheet, layout_spec
    with tempfile.TemporaryDirectory() as td:
        got = draw_sheet(layout_spec(spec), Path(td, "s.kicad_sch"), sheet_uuid="0" * 8,
                         project="s", max_parts=MAX_PARTS, max_seconds=120)
    if got.drawing is None:
        return {"declined": True}
    parts = {r: (tuple(p.at_mm), p.rotation_deg, str(p.mirror)) for r, p in got.drawing.parts.items()}
    return {"parts": parts, "crossings": got.report.faults.get("crossing", 0),
            "missed": sorted(r.id for r in got.report.missed), "cut_short": got.report.cut_short}


def one(folder: Path) -> dict:
    spec = json.loads((folder / "spec.json").read_text())
    row = {"id": folder.name, "parts": len({p["ref"] for p in spec["parts"]})}
    try:
        classes = _classes(spec)
        renamed, table = _renamed(spec, classes)
        base = _draw(copy.deepcopy(spec))
        if "declined" in base:  # nothing to compare the variants with
            return row | base
        variants = {"order": (_shuffled(spec, random.Random(folder.name)), {})}
        if table:
            variants["names"] = (renamed, table)
        row |= {"names_swapped": len(table), "crossings": base["crossings"], "missed": base["missed"]}
        for kind, (changed, names) in variants.items():
            now, got = _classes(changed), _draw(changed)
            if "declined" in got:
                row[kind] = got
                continue
            row[kind] = {"same_places": got.get("parts") == base["parts"],
                         "crossings": got.get("crossings"), "missed": got.get("missed"),
                         "cut_short": got.get("cut_short"),
                         "classes_changed": sum(now.get(names.get(n, n)) != c
                                                for n, c in classes.items())}
    except Exception as e:  # noqa: BLE001 - a crash is a result
        row["crashed"] = type(e).__name__  # the text could hold a name of the circuit
    return row


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("circuits", type=Path)
    p.add_argument("--sample", type=int, default=0, help="so many circuits, seed 719; 0 is all")
    p.add_argument("--jobs", type=int, default=4)
    p.add_argument("--only", nargs="+")
    a = p.parse_args()
    folders = sorted(f.parent for f in a.circuits.glob("dev*/spec.json"))
    if a.only:
        folders = [f for f in folders if f.name in a.only]
    elif a.sample:
        folders = sorted(random.Random(719).sample(folders, a.sample))
    with ProcessPoolExecutor(a.jobs) as pool:
        for row in pool.map(one, folders):
            print(json.dumps(row), flush=True)


if __name__ == "__main__":
    main()

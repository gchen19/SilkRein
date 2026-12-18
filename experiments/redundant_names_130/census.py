"""#130 — redundant-name census over the committed sch_gd emit goldens.

usage (repo root): PYTHONPATH=kicad_mcp kicad_mcp/.venv/bin/python \
    experiments/redundant_names_130/census.py [OUT_DIR]

Reads every ``kicad_mcp/tests/goldens/sch_gd_emit/{,hier/}*.canon.sch``. These are the shipped
sheets, with uuids set to a placeholder. Each placeholder gets a fresh uuid, so the
obstacle-pool parser can key items apart. Geometry is untouched. The detector runs with no
distance cap, so every repeated name on one wire run is listed. Writes
``census.json`` (every instance) and ``sheets/<fixture>.kicad_sch`` (the parseable
sheets, for rendering) under OUT_DIR, and prints the distance distribution.
"""
from __future__ import annotations

import importlib
import itertools
import json
import math
import sys
import uuid as uuidlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
GOLDENS = HERE.parents[1] / "kicad_mcp/tests/goldens/sch_gd_emit"
NS = uuidlib.UUID("1f0e3c5a-0130-4d2b-9a77-5e1ab3c0d130")


def restore_uuids(canon: str, stem: str) -> str:
    """Replace each ``<UUID>`` placeholder with a distinct deterministic uuid."""
    n = itertools.count()
    parts = canon.split("<UUID>")
    out = [parts[0]]
    for p in parts[1:]:
        out += [str(uuidlib.uuid5(NS, f"{stem}/{next(n)}")), p]
    return "".join(out)


# importing kicad_mcp puts this checkout's packages/*/src on sys.path
importlib.import_module("kicad_mcp")


def main():
    from silkroute.schematic.authoring.sch.redundant_names import redundant_names_of_sch


    out = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "out"
    (out / "sheets").mkdir(parents=True, exist_ok=True)
    rows, joins, n_sheets = [], [], 0
    for canon in sorted(GOLDENS.glob("*.canon.sch")) + sorted(GOLDENS.glob("hier/*.canon.sch")):
        stem = canon.name.removesuffix(".canon.sch")
        sch = out / "sheets" / f"{stem}.kicad_sch"
        sch.write_text(restore_uuids(canon.read_text(), stem))
        n_sheets += 1
        rows += [{"fixture": stem, **r} for r in redundant_names_of_sch(sch, max_path_mm=math.inf)]
        joins += [{"fixture": stem, **j} for j in separate_run_pairs(sch)]
    (out / "census.json").write_text(json.dumps(
        {"sheets": n_sheets, "instances": rows, "separate_run_pairs": joins}, indent=1) + "\n")
    print(f"{n_sheets} sheets, {len(rows)} instances on "
          f"{len({r['fixture'] for r in rows})} sheets")
    for st in ("label_dup", "power_dup", "rail_label"):
        sub = [r for r in rows if r["subtype"] == st]
        print(f"\n{st}: {len(sub)} on {len({r['fixture'] for r in sub})} sheets")
        for key in ("path_mm", "euclid_mm"):
            print(f"  {key}: {sorted(r[key] for r in sub)}")
    print(f"\nsame-text naming items on DIFFERENT runs (joins, never flagged): {len(joins)}")
    eu = sorted(j["euclid_mm"] for j in joins)
    for cap in (2.54, 5.08, 10.16, 12.7, 25.4, 38.1, 50.8):
        print(f"  nearest other-run same name within {cap:5.2f} mm euclid: "
              f"{sum(1 for e in eu if e <= cap)}")
    for j in sorted(joins, key=lambda j: j["euclid_mm"])[:12]:
        print("  ", j["fixture"], j["net"], j["item"], j["other"], j["euclid_mm"])


def separate_run_pairs(sch: Path) -> list[dict]:
    """For each naming item, its nearest same-text naming item on ANOTHER run.

    These are the joins (two runs of one net bonded by name). A detector that grouped
    by proximity alone, without the run, would flag the close ones."""
    from silkroute.schematic.authoring.sch.connection_points import quantize_point
    from silkroute.schematic.authoring.sch.obstacle_pool import Kind
    from silkroute.schematic.authoring.sch.obstacle_pool_parser import (
        build_pool_from_sch,
    )
    from silkroute.schematic.authoring.sch.redundant_names import (
        _components,
        naming_items,
        run_graph,
    )
    pool = build_pool_from_sch(sch)
    items = naming_items(pool)
    keys = [quantize_point(ob.anchor) for ob in items]
    tips = [ob.anchor for ob in pool.iter_kind(Kind.PIN_TIP)]
    comp = _components(run_graph(pool, extra_points=keys + tips), keys)
    out = []
    for ob, k in zip(items, keys, strict=True):
        others = [(math.dist(ob.anchor, o.anchor), o) for o, ko in zip(items, keys, strict=True)
                  if o is not ob and o.name == ob.name and comp[ko] != comp[k]]
        if others:
            d, o = min(others, key=lambda t: t[0])
            out.append({"net": ob.name, "item": _kind(ob), "other": _kind(o),
                        "at": [round(v, 2) for v in ob.anchor], "euclid_mm": round(d, 3)})
    return out


def _kind(ob) -> str:
    return "power" if ob.kind.value == "power_symbol" else "label"


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""SR-1639 — score every generated ``good_placement`` scaffold sheet; write the ledger.

    python scripts/score_good_placement_scaffolds.py            # print the table
    python scripts/score_good_placement_scaffolds.py --update   # rewrite the committed ledger

``good_placement.kicad_sch`` is emitter output, not a hand drawing (#195): the
hand work in those projects is the board placement. The human reference sheets
are the 18 ``hand_wired.kicad_sch``, which this script does not read. (It and
its ledger were named ``score_hand_references.py`` and
``hand_reference_scores.json`` until then.)

This scores each sheet with the production lens, records its lex + its
lethal/HARD kinds, and separately counts how many of the
``inter_net_wire_crossing`` LETHALs sit on a JUNCTION.

No emit and no render: 43 checked-in sheets, ~45 s.

SR-1870: the ``eyeball`` column now carries the caption ruler
(``detect_wire_through_caption``, SR-1289, made honest in SR-1802) because it comes
from ``schematic_inspect._lens_kwargs("eyeball", ...)``, i.e. whatever
``EYEBALL_SCORE_KWARGS`` says. 17 of the 43 sheets moved on that column when
the flag was adopted. SR-1870 then
split the benign perpendicular half into ``wire_crosses_annotation_band``, which
moves no tier, so the column is unchanged by that split;
``production`` moved on none, which is why the ledger's ratchet — production-only
— stayed green. See ``design/data/sch_gd_1870/``.

SR-2451: that blind spot let 17 of 43 rows drift (eyeball LETHAL off by up to 3,
ltm4644 production COSMETIC 64 -> 46). ``test_every_recorded_column_matches_the_scorer``
now holds EVERY column this script writes to the ledger exactly, so a scorer
change that moves any of them re-records it in the same PR.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
for p in (str(PKG), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

FIXTURES = PKG / "tests" / "datasets" / "hand_authored_references"
LEDGER = PKG / "tests" / "goldens" / "good_placement_scaffold_scores.json"
#: ``(junction (at X Y)`` — KiCad's connection dot.
JUNCTION = re.compile(r"\(junction\s*\(at ([\d.-]+) ([\d.-]+)\)")
#: How close a violation's location must be to a junction to count as "on" it.
_ON_JUNCTION_MM = 0.3


def _spec_for(d: Path):
    from kicad_mcp.authoring.pcb_writer import parse_spec
    p = d / "spec.json"
    if not p.exists():
        return None
    try:
        return parse_spec(json.loads(p.read_text()), strict=False)
    except Exception:
        return None


def _score(d: Path, lens: str):
    from kicad_mcp import schematic_inspect
    from kicad_mcp.authoring.sch.boundary_score import score_schematic
    kw = schematic_inspect._lens_kwargs(lens, detect_net_merge=True,
                                        detect_annotation_stack=False)
    # SR-1699: a checked-in sheet is READ, not emitted — a crossing with no dot is
    # not a connection, so it is scored SOFT (the emitter keeps avoiding them).
    return score_schematic(d / "good_placement.kicad_sch", spec=_spec_for(d),
                           crossing_needs_junction=True, **kw)


def _junctions(d: Path) -> set:
    txt = (d / "good_placement.kicad_sch").read_text()
    return {(round(float(m.group(1)), 2), round(float(m.group(2)), 2))
            for m in JUNCTION.finditer(txt)}


def collect() -> dict:
    refs, cross_total, cross_on_junction, unloadable = {}, 0, 0, []
    for d in sorted(p for p in FIXTURES.iterdir() if p.is_dir()):
        if not (d / "good_placement.kicad_sch").exists():
            continue
        try:
            prod = _score(d, "production")
            eye = _score(d, "eyeball")
        except Exception as e:  # noqa: BLE001 — an unparseable sheet is a row, not a crash
            unloadable.append({"fixture": d.name, "error": f"{type(e).__name__}: {e}"})
            continue
        kinds: dict[str, int] = {}
        for v in list(prod.lethal) + list(prod.hard):
            k = f"{v.tier.name.lower()}:{v.kind.value}"
            kinds[k] = kinds.get(k, 0) + 1
        juncs = _junctions(d)
        for v in prod.lethal:
            if v.kind.value != "inter_net_wire_crossing":
                continue
            cross_total += 1
            loc = v.location
            if loc and any(abs(loc[0] - jx) < _ON_JUNCTION_MM
                           and abs(loc[1] - jy) < _ON_JUNCTION_MM for jx, jy in juncs):
                cross_on_junction += 1
        refs[d.name] = {"production": list(prod.lex_tuple()),
                        "eyeball": list(eye.lex_tuple()),
                        "junctions_on_sheet": len(juncs),
                        "kinds": dict(sorted(kinds.items()))}
    return {
        "scaffolds": refs,
        "unloadable": unloadable,
        "inter_net_wire_crossing": {"total": cross_total,
                                    "on_a_junction": cross_on_junction},
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--update", action="store_true", help="rewrite the committed ledger")
    a = ap.parse_args(argv)
    data = collect()
    refs = data["scaffolds"]
    tot = [sum(r["production"][i] for r in refs.values()) for i in range(4)]
    carriers = [k for k, r in refs.items() if r["production"][0] or r["production"][1]]
    print(f"{len(refs)} scaffold sheets scored; production L/H/S/C = {tot}")
    print(f"{len(carriers)} carry a LETHAL or HARD; "
          f"inter_net_wire_crossing {data['inter_net_wire_crossing']['total']} "
          f"({data['inter_net_wire_crossing']['on_a_junction']} on a junction)")
    for fx in sorted(carriers, key=lambda k: (-refs[k]["production"][0],
                                              -refs[k]["production"][1])):
        print(f"  {fx:30} prod={refs[fx]['production']} eye={refs[fx]['eyeball']}")
    for u in data["unloadable"]:
        print(f"  UNLOADABLE {u['fixture']}: {u['error'][:80]}")
    if a.update:
        # the dated ``note_*`` keys say why rows moved: keep them
        old = json.loads(LEDGER.read_text()) if LEDGER.exists() else {}
        data |= {k: v for k, v in old.items() if k.startswith("note_")}
        LEDGER.write_text(json.dumps(data, indent=1) + "\n")
        print(f"\n-> {LEDGER}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

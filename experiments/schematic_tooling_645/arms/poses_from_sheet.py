"""Read the symbol poses off an existing .kicad_sch into a sheet_tool SHEET.json (mechanics test only, never an arm).

    poses_from_sheet.py DRAWING.kicad_sch SPEC.json OUT.json [--captions]
"""
import json
import sys
from pathlib import Path

import sexpdata
from sheet_tool import Netspec


def child(node, tag):
    return next((c for c in node[1:] if isinstance(c, list) and c and str(c[0]) == tag), None)


def main(argv):
    sch, spec, out = argv[:3]
    ns, parts = Netspec(json.loads(Path(spec).read_text())), {}
    for n in sexpdata.loads(Path(sch).read_text())[1:]:
        if not (isinstance(n, list) and str(n[0]) == "symbol"):
            continue
        prop = {c[1]: c for c in n if isinstance(c, list) and str(c[0]) == "property"}
        ref = prop["Reference"][2]
        if ref.startswith("#"):
            continue
        unit = child(n, "unit")
        key = ref if ref in ns.parts else f"{ref}{chr(64 + int(unit[1]))}"
        at, mirror = child(n, "at"), child(n, "mirror")
        p = {"at": [at[1], at[2]], "rot": int(at[3]) if len(at) > 3 else 0}
        if mirror:
            p["mirror"] = str(mirror[1])
        if "--captions" in argv:
            for name, k in (("Reference", "ref_at"), ("Value", "value_at")):
                p[k] = [float(v) for v in child(prop[name], "at")[1:3]]
        if key in ns.parts:
            parts[key] = p
    Path(out).write_text(json.dumps({"parts": parts}, indent=1))
    print(len(parts), "of", len(ns.parts), "missing", sorted(set(ns.parts) - set(parts)))


if __name__ == "__main__":
    main(sys.argv[1:])

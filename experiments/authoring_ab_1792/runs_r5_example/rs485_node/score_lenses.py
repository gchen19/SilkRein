"""Schematic score through both lenses, with and without the spec. usage: score_lenses.py <dir> <spec.json> -> <dir>/score_lenses.json"""
import json, sys, collections
from kicad_mcp.tools import authoring
d, specf = sys.argv[1], sys.argv[2]
spec = json.load(open(specf)); out = {}
for lens in ("production", "eyeball"):
    for tag, sp in (("spec", spec), ("nospec", None)):
        try:
            r = authoring.score_schematic(f"{d}/rs485_node.kicad_sch", sp, lens=lens)
            kinds = collections.Counter(f"{t}:{v['kind']}" for t in ("lethal", "hard") for v in (r.get("violations") or {}).get(t, []))
            out[f"{lens}/{tag}"] = {"lex": r.get("lex"), "kinds": dict(kinds), "ok": r.get("ok"),
                                    "items": [{k: v.get(k) for k in ("kind", "detail", "description", "at", "location", "refs") if k in v}
                                              for t in ("lethal", "hard") for v in (r.get("violations") or {}).get(t, [])]}
        except Exception as ex:
            out[f"{lens}/{tag}"] = {"error": repr(ex)[:300]}
json.dump(out, open(f"{d}/score_lenses.json", "w"), indent=1, default=str)
for k, v in out.items(): print(k, v.get("lex"), v.get("kinds"), v.get("error"))

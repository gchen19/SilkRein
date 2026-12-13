"""The EMISSION-deciding frame: diagnose(..., ink_overlaps=False) — what
registry_rescue._final_frame_legibility, glue's refine guards, registry_frames
and ship_guard all score through. Digest + RESCUE_KINDS counts per fixture."""
from __future__ import annotations
import hashlib, json, sys
from pathlib import Path
SCH = Path(sys.argv[1]); OUT = Path(sys.argv[2])
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
from kicad_mcp.authoring.sch_gd.verification.golden import load_spec
from kicad_mcp.authoring.sch_gd.verification.legibility_floor import RESCUE_KINDS, tier_lex
res = {}
for p in sorted(SCH.glob("*.kicad_sch")):
    fx = p.stem
    try:
        d = diagnose(p, parse_spec(load_spec(fx), strict=False), ink_overlaps=False)
        rows = sorted([[v["tier"], v["kind"], sorted(v.get("items", [])),
                        round(v.get("overlap_area_mm2", 0.0), 6), v["description"]]
                       for v in d.get("violations", [])], key=lambda r: json.dumps(r, sort_keys=True))
        c = {}
        for v in d["violations"]:
            if v["kind"] in RESCUE_KINDS:
                c[v["kind"]] = c.get(v["kind"], 0) + 1
        res[fx] = {"lex": list(d["lex"]),
                   "digest": hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()[:16],
                   "rescue_counts": c, "rescue_tier": list(tier_lex(c))}
        print(f"{fx:28s} {res[fx]['lex']} rescue={res[fx]['rescue_tier']}", flush=True)
    except Exception as e:
        print(f"ERR {fx}: {e}", flush=True); res[fx] = {"error": str(e)}
OUT.write_text(json.dumps(res, indent=1, sort_keys=True)); print("WROTE", OUT, len(res))

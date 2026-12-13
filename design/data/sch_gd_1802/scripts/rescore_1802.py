"""SR-1802 step 1 — re-score the ALREADY-EMITTED SR-1781 sheets with the production
lens + detect_wire_through_caption=True, and record for every
label_over_annotation / annotation_over_annotation violation the two obstacles'
BBOXES (so the SVG-ink pass knows exactly what geometry the scorer priced).
Measurement only; no product change, no re-emit.
"""
from __future__ import annotations
import json, sys
from pathlib import Path

SCH = Path(sys.argv[1]).resolve()
OUT = Path(sys.argv[2]).resolve()

from kicad_mcp.authoring.sch_gd.verification.golden import load_spec
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch.boundary_score import score_schematic

WANT = ("label_over_annotation", "annotation_over_annotation",
        "annotation_over_foreign_body", "sub_threshold_graze")

res = {}
tot = {}
for p in sorted(SCH.glob("*.kicad_sch")):
    fx = p.stem
    try:
        pool = build_pool_from_sch(p, drop_hidden_pin_names=True)
        by_uuid = {ob.uuid: ob for ob in pool.iter_obstacles()}
        sc = score_schematic(p, spec=load_spec(fx), detect_net_merge=True,
                             detect_annotation_stack=True,
                             detect_wire_through_caption=True)
        d = sc.to_dict()
        lex = [d["summary"]["lethal"], d["summary"]["hard"],
               d["summary"]["soft"], d["summary"]["cosmetic"]]
        hits = []
        for tier, vs in d["violations"].items():
            for v in vs:
                tot[f"{tier}:{v['kind']}"] = tot.get(f"{tier}:{v['kind']}", 0) + 1
                if v["kind"] not in WANT:
                    continue
                items = []
                for u in v["items"]:
                    ob = by_uuid.get(u)
                    items.append({
                        "uuid": u,
                        "kind": ob.kind.value if ob else None,
                        "name": ob.name if ob else None,
                        "bbox": [round(c, 4) for c in ob.bbox] if ob else None,
                        "ink_bbox": ([round(c, 4) for c in ob.ink_bbox]
                                     if ob is not None and getattr(ob, "ink_bbox", None) else None),
                        "rot": getattr(ob, "rotation_deg", None),
                        "net": getattr(ob, "net", None),
                    })
                hits.append({"tier": tier, "kind": v["kind"],
                             "area": v["overlap_area_mm2"], "loc": v["location"],
                             "desc": v["description"], "items": items})
        res[fx] = {"lex": lex, "hits": hits}
        nh = sum(1 for h in hits if h["tier"] == "hard" and h["kind"] == "label_over_annotation")
        print(f"{fx:28s} lex={lex} loa_hard={nh}", flush=True)
    except Exception as e:  # noqa: BLE001
        import traceback
        res[fx] = {"error": f"{type(e).__name__}: {e}", "tb": traceback.format_exc()[-800:]}
        print(f"{fx:28s} ERR {e}", flush=True)

OUT.write_text(json.dumps(res, indent=1))
print("\nTOTALS by tier:kind")
for k, n in sorted(tot.items(), key=lambda kv: -kv[1]):
    print(f"  {n:5d}  {k}")

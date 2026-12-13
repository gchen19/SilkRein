"""SR-1802 census: re-score the 101 saved SR-1781 sheets three ways and record
(a) the DEFAULT-lens violation digest (byte-identity proof for the flag-off
path), (b) the eyeball lens with detect_wire_through_caption OFF, (c) the same
lens with it ON, plus every wire x caption / annotation-stack finding keyed so
it can be matched against design/data/sch_gd_1802's step-1 verdicts.

Usage: census_1802.py <sch_dir> <out.json>
"""
from __future__ import annotations
import hashlib, json, sys
from pathlib import Path

SCH = Path(sys.argv[1]).resolve()
OUT = Path(sys.argv[2]).resolve()

from kicad_mcp.authoring.sch_gd.verification.golden import load_spec
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch.boundary_score import score_schematic

WANT = ("label_over_annotation", "annotation_over_annotation",
        "annotation_over_foreign_body", "sub_threshold_graze")


def _digest(d: dict) -> str:
    """Stable digest of the whole violation list (tier, kind, items, area, loc,
    description) — moves if ANY scored verdict moves, not just the lex."""
    rows = []
    for tier, vs in sorted(d["violations"].items()):
        for v in vs:
            rows.append([tier, v["kind"], sorted(v["items"]),
                         round(v["overlap_area_mm2"], 6),
                         [round(c, 6) for c in v["location"]],
                         v["description"]])
    rows.sort(key=lambda r: json.dumps(r, sort_keys=True))
    return hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()


def _lex(d):
    s = d["summary"]
    return [s["lethal"], s["hard"], s["soft"], s["cosmetic"]]


def _hits(d, by_uuid):
    out = []
    for tier, vs in d["violations"].items():
        for v in vs:
            if v["kind"] not in WANT:
                continue
            obs = [by_uuid.get(u) for u in v["items"]]
            names = [(o.name if o else None) for o in obs]
            kinds = [(o.kind.value if o else None) for o in obs]
            boxes = [([round(c, 4) for c in o.bbox] if o else None) for o in obs]
            out.append({"tier": tier, "kind": v["kind"],
                        "area": round(v["overlap_area_mm2"], 4),
                        "names": names, "kinds": kinds, "boxes": boxes,
                        "desc": v["description"]})
    out.sort(key=lambda h: json.dumps(h, sort_keys=True))
    return out


res = {}
for p in sorted(SCH.glob("*.kicad_sch")):
    fx = p.stem
    try:
        spec = load_spec(fx)
        pool = build_pool_from_sch(p, drop_hidden_pin_names=True)
        by_uuid = {ob.uuid: ob for ob in pool.iter_obstacles()}
        dflt = score_schematic(p, spec=spec).to_dict()
        off = score_schematic(p, spec=spec, detect_net_merge=True,
                              detect_annotation_stack=True).to_dict()
        on = score_schematic(p, spec=spec, detect_net_merge=True,
                             detect_annotation_stack=True,
                             detect_wire_through_caption=True).to_dict()
        res[fx] = {"default_lex": _lex(dflt), "default_digest": _digest(dflt),
                   "off_lex": _lex(off), "off_digest": _digest(off),
                   "on_lex": _lex(on),
                   "off_hits": _hits(off, by_uuid),
                   "on_hits": _hits(on, by_uuid)}
        print(f"{fx:30s} dflt={_lex(dflt)} off={_lex(off)} on={_lex(on)}", flush=True)
    except Exception as e:  # noqa: BLE001
        import traceback
        res[fx] = {"error": f"{type(e).__name__}: {e}",
                   "tb": traceback.format_exc()[-1200:]}
        print(f"{fx:30s} ERR {e}", flush=True)

OUT.write_text(json.dumps(res, indent=1))

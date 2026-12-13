"""SR-1813 census — RE-SCORE (never re-emit) the 101 routine goldens emitted at
their recorded combos, in the three lenses a body x caption verdict can reach:

  default   score_schematic(p, spec=spec)              ink ON  (shipped_lex's ruler)
  selector  score_schematic(p, spec=spec, **selection_lens_kwargs())   ink OFF
  eyeball   corpus_render.diagnose(p, circuit)          ink ON  (the FLOOR's lens)

Digest = sha256 over the whole violation list (tier, kind, sorted item uuids,
area + location to 1e-6, description) so it moves if ANY verdict moves.

Usage: census_1813.py <sch_dir> <out.json>
"""
from __future__ import annotations
import hashlib, json, sys, traceback
from pathlib import Path

SCH = Path(sys.argv[1]).resolve()
OUT = Path(sys.argv[2]).resolve()

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch.boundary_score import score_schematic
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch_gd.scoring import selection_lens_kwargs
from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
from kicad_mcp.authoring.sch_gd.verification.golden import load_spec
from kicad_mcp.authoring.sch_gd.verification.legibility_floor import (
    LEGIBILITY_KINDS, RESCUE_KINDS, tier_lex)

WANT = ("annotation_over_foreign_body", "annotation_over_annotation",
        "sub_threshold_graze", "label_over_annotation",
        "wire_crosses_annotation_band")


def _digest(viol_rows) -> str:
    rows = sorted(viol_rows, key=lambda r: json.dumps(r, sort_keys=True))
    return hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()[:16]


def _rows_from_dict(d):
    out = []
    for tier, vs in sorted(d["violations"].items()):
        for v in vs:
            out.append([tier, v["kind"], sorted(v["items"]),
                        round(v["overlap_area_mm2"], 6),
                        [round(c, 6) for c in v["location"]], v["description"]])
    return out


def _rows_from_diag(d):
    return [[v["tier"], v["kind"], sorted(v.get("items", [])),
             round(v.get("overlap_area_mm2", 0.0), 6),
             [round(c, 6) for c in v.get("location", (0, 0))], v["description"]]
            for v in d.get("violations", [])]


def _hits(rows, by_uuid):
    out = []
    for tier, kind, items, area, loc, desc in rows:
        if kind not in WANT:
            continue
        obs = [by_uuid.get(u) for u in items]
        out.append({"tier": tier, "kind": kind, "area": area,
                    "names": [(o.name if o else None) for o in obs],
                    "kinds": [(o.kind.value if o else None) for o in obs],
                    "desc": desc})
    out.sort(key=lambda h: json.dumps(h, sort_keys=True))
    return out


res = {}
for p in sorted(SCH.glob("*.kicad_sch")):
    fx = p.stem
    try:
        spec = load_spec(fx)
        circuit = parse_spec(spec, strict=False)
        pool = build_pool_from_sch(p, drop_hidden_pin_names=True)
        by_uuid = {ob.uuid: ob for ob in pool.iter_obstacles()}
        row = {}
        for lens in ("default", "selector"):
            kw = {} if lens == "default" else selection_lens_kwargs()
            d = score_schematic(p, spec=spec, **kw).to_dict()
            rows = _rows_from_dict(d)
            s = d["summary"]
            row[lens] = {"lex": [s["lethal"], s["hard"], s["soft"], s["cosmetic"]],
                         "digest": _digest(rows), "hits": _hits(rows, by_uuid)}
        dg = diagnose(p, circuit)
        rows = _rows_from_diag(dg)
        counts, rcounts = {}, {}
        for v in dg.get("violations", []):
            k = v.get("kind")
            if k in LEGIBILITY_KINDS:
                counts[k] = counts.get(k, 0) + 1
            if k in RESCUE_KINDS:
                rcounts[k] = rcounts.get(k, 0) + 1
        row["eyeball"] = {"lex": list(dg["lex"]), "digest": _digest(rows),
                          "hits": _hits(rows, by_uuid),
                          "floor_counts": counts, "floor_tier": list(tier_lex(counts)),
                          "rescue_counts": rcounts, "rescue_tier": list(tier_lex(rcounts))}
        res[fx] = row
        print(f"{fx:28s} dflt={row['default']['lex']} sel={row['selector']['lex']} "
              f"eye={row['eyeball']['lex']} floor={row['eyeball']['floor_tier']}", flush=True)
    except Exception as e:  # noqa: BLE001
        print(f"ERR {fx}: {type(e).__name__}: {e}", flush=True)
        traceback.print_exc()
        res[fx] = {"error": f"{type(e).__name__}: {e}"}
OUT.write_text(json.dumps(res, indent=1, sort_keys=True))
print(f"WROTE {OUT} n={len(res)}", flush=True)

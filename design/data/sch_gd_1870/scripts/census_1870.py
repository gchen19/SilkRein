"""SR-1870 census — re-score the 101 saved SR-1781 sheets through the REAL EYEBALL
lens, before and after adopting ``detect_wire_through_caption``, plus the
DEFAULT (production/selector) lens as the identity control.

Same call shape and digest as design/data/sch_gd_1802/scripts/census_1802.py;
the one difference that matters is the lens: 1802's "off" row passed only
``detect_net_merge=True, detect_annotation_stack=True``, which is NOT the
eyeball frame. Here the eyeball kwargs are IMPORTED from
``kicad_mcp.schematic_inspect.EYEBALL_SCORE_KWARGS`` — the dict the SR-1439 guard
test ties to ``corpus_render.diagnose`` — so this census reads whatever the
shipped lens actually is, and the BEFORE/AFTER rows are taken by removing /
keeping the flag rather than by hand-listing nine kwargs.

Usage: census_1870.py <sch_dir> <out.json>
"""
from __future__ import annotations
import hashlib, json, sys
from pathlib import Path

SCH = Path(sys.argv[1]).resolve()
OUT = Path(sys.argv[2]).resolve()

from kicad_mcp.authoring.sch_gd.verification.golden import load_spec
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch.boundary_score import score_schematic
from kicad_mcp.schematic_inspect import EYEBALL_SCORE_KWARGS

FLAG = "detect_wire_through_caption"
# AFTER = the shipped lens as this checkout defines it. BEFORE = the same minus
# the flag under test, so the delta is attributable to the flag alone.
AFTER = dict(EYEBALL_SCORE_KWARGS)
BEFORE = {k: v for k, v in AFTER.items() if k != FLAG}
# A pre-adoption checkout has no flag in the dict; force it ON so one script
# produces both rows wherever it runs.
AFTER[FLAG] = True

WANT = ("label_over_annotation", "annotation_over_annotation",
        "annotation_over_foreign_body")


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
            out.append({"tier": tier, "kind": v["kind"],
                        "area": round(v["overlap_area_mm2"], 4),
                        "names": [(o.name if o else None) for o in obs],
                        "kinds": [(o.kind.value if o else None) for o in obs],
                        "desc": v["description"]})
    out.sort(key=lambda h: json.dumps(h, sort_keys=True))
    return out


res = {"_lens": {"before": BEFORE, "after": AFTER}}
for p in sorted(SCH.glob("*.kicad_sch")):
    fx = p.stem
    try:
        spec = load_spec(fx)
        pool = build_pool_from_sch(p, drop_hidden_pin_names=True)
        by_uuid = {ob.uuid: ob for ob in pool.iter_obstacles()}
        dflt = score_schematic(p, spec=spec).to_dict()
        before = score_schematic(p, spec=spec, **BEFORE).to_dict()
        after = score_schematic(p, spec=spec, **AFTER).to_dict()
        res[fx] = {
            "default_lex": _lex(dflt), "default_digest": _digest(dflt),
            "before_lex": _lex(before), "before_digest": _digest(before),
            "after_lex": _lex(after), "after_digest": _digest(after),
            "before_hits": _hits(before, by_uuid),
            "after_hits": _hits(after, by_uuid),
        }
        moved = "MOVED" if res[fx]["before_digest"] != res[fx]["after_digest"] else ""
        print(f"{fx:30s} dflt={_lex(dflt)} before={_lex(before)} "
              f"after={_lex(after)} {moved}", flush=True)
    except Exception as e:  # noqa: BLE001
        import traceback
        res[fx] = {"error": f"{type(e).__name__}: {e}",
                   "tb": traceback.format_exc()[-1200:]}
        print(f"{fx:30s} ERR {e}", flush=True)

OUT.write_text(json.dumps(res, indent=1))
print(f"\nwrote {OUT}")

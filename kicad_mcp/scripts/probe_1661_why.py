#!/usr/bin/env python3
"""SR-1661 — WHY does the ink ruler decline ``port_labels``?

SR-1548 measured the effect (the lever is dropped from 5 of 7 moved picks). Before
changing an acceptance rule, record which step actually says no: the lever's
trigger, its improvement predicate, or which guarded dimension — with both arms'
numbers on that dimension, so the fix targets the step that fires rather than the
step that looks likely.

    python scripts/probe_1661_why.py --fixture i2c_bidir_ports --ruler ink
    python scripts/probe_1661_why.py --fixture i2c_bidir_ports --ruler off
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
for p in (str(PKG), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

DIMS = ("lethal", "hard", "soft", "cosmetic")


def _dims(cand, chosen) -> dict:
    """The guard's comparable numbers for both arms."""
    out = {}
    for i, name in enumerate(DIMS):
        out[name] = [chosen[3][i], cand[3][i]]
    out["xnet"] = [chosen[4], cand[4]]
    out["overlay"] = [chosen[5], cand[5]]
    out["crossing"] = [chosen[6], cand[6]]
    return out


def _kinds_of(res, circuit) -> list:
    """lethal/HARD kinds of ``res`` in the SELECTION frame (the same serialize +
    score path ``scoring._serialized_lex`` uses)."""
    import tempfile
    from pathlib import Path as _P

    from kicad_mcp.authoring.sch.boundary_score import score_schematic
    from kicad_mcp.authoring.sch_gd.scoring import selection_lens_kwargs
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
    try:
        with tempfile.TemporaryDirectory() as td:
            out = _P(td) / "c.kicad_sch"
            serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                              driven_power_nets=getattr(res, "driven_power_nets", None))
            sc = score_schematic(out, spec=circuit, **selection_lens_kwargs())
            return [f"{v.tier.name}:{v.kind.value}:{str(v.description)[:90]}"
                    for v in sc.all() if v.tier.name in ("LETHAL", "HARD")]
    except Exception as e:
        return [f"error {e!r}"]


def _final_lex(spec, combo):
    """The FINAL emit's full-diagnose lex for ``combo`` — what actually ships."""
    from kicad_mcp.authoring.sch_gd.registry import _diag_lex_final
    try:
        return _diag_lex_final(spec, combo)
    except Exception as e:
        return f"error {e!r}"


def run(fixture: str, ruler: str) -> dict:
    from kicad_mcp.authoring.sch_gd import registry, scoring
    from kicad_mcp.authoring.sch_gd.layer3_judgment.detectors import _dropped_port_nets
    from kicad_mcp.authoring.sch_gd.verification.golden import select_combo

    if ruler == "ink":
        scoring.SELECTOR_INK_RULER = True

    log: list[dict] = []
    real_accept = registry.Lever.accept

    def traced_accept(self, ctx, cand, chosen):
        entry = {"lever": self.name, "improvement": None, "guard": None, "accepted": None}
        if self.improvement is not None:
            entry["improvement"] = bool(self.improvement.fn(ctx, cand, chosen))
        entry["guard"] = bool(self.guard.holds(ctx, cand, chosen))
        entry["dims"] = _dims(cand, chosen)
        if self.name == "port_labels":
            try:
                entry["dropped_chosen"] = sorted(_dropped_port_nets(chosen[1], ctx.circuit))
                entry["dropped_cand"] = sorted(_dropped_port_nets(cand[1], ctx.circuit))
            except Exception as e:
                entry["dropped_error"] = repr(e)
            # The kinds behind cand[3]: score the SELECTOR's own candidate object the
            # way _serialized_lex does, so a phantom (candidate-frame) lethal is named
            # rather than inferred from a rebuild that may differ (SR-628 frame split).
            for side, build in (("chosen", chosen), ("cand", cand)):
                entry[f"{side}_kinds"] = _kinds_of(build[1], ctx.circuit)
            entry["cand_final_lex"] = _final_lex(ctx.spec, cand[0])
            entry["chosen_final_lex"] = _final_lex(ctx.spec, chosen[0])
        entry["accepted"] = bool(real_accept(self, ctx, cand, chosen))
        log.append(entry)
        return entry["accepted"]

    registry.Lever.accept = traced_accept
    try:
        combo = select_combo(fixture)
    finally:
        registry.Lever.accept = real_accept
        scoring.SELECTOR_INK_RULER = False
    return {"fixture": fixture, "ruler": ruler, "combo": combo, "trace": log}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixture", required=True)
    ap.add_argument("--ruler", choices=("off", "ink"), default="ink")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    res = run(a.fixture, a.ruler)
    print(f"\n=== {res['fixture']} ruler={res['ruler']} -> combo {sorted(res['combo'])}")
    for e in res["trace"]:
        mark = "ACCEPT" if e["accepted"] else "decline"
        print(f"  {e['lever']:<28}{mark:<8}improvement={e['improvement']} guard={e['guard']}")
        if e["lever"] == "port_labels":
            print(f"      dims (chosen, cand): {json.dumps(e['dims'])}")
            print(f"      dropped chosen={e.get('dropped_chosen')} cand={e.get('dropped_cand')}")
            print(f"      chosen kinds: {e.get('chosen_kinds')}")
            print(f"      cand   kinds: {e.get('cand_kinds')}")
            print(f"      FINAL lex chosen={e.get('chosen_final_lex')} "
                  f"cand={e.get('cand_final_lex')}")
    if a.out:
        with open(a.out, "a") as fh:
            fh.write(json.dumps(res, default=str) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

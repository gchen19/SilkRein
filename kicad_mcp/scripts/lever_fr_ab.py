#!/usr/bin/env python3
"""SR-1313 — FR x3 bench for the three SR-1221 levers that shipped with their
ROUTING arm unrun.

Standing bar (PR SR-297): an intent/HPWL win alone proves nothing. `infer_decouples`
(SR-1230, **default ON**), `split_cap_roles_by_value` (SR-1226, opt-in) and
`thermal_via_field` (SR-1228, opt-in) were all decided on placement-side evidence.
This routes both arms and judges the manufacturable number.

**Why this cannot hold the placement fixed** (and `edge_ring_ab.py` can): the
edge ring is a ROUTING option, so that bench builds one board and routes it under
both arms. All three levers here are BUILD-time — two change the placement and
one changes stamped copper — so each arm needs its own `build_project`. The
builds are deterministic (`--selfcheck` asserts it by building each arm twice and
comparing SHA-256), so the arm difference is the lever, not build noise; the
ROUTE is the only stochastic step, and that is what the reps are for.

**Judged after a refill.** `kicad-cli drc` does not fill zones, so an unfilled
board is judged with no zone copper at all (38 vs 22 unconnected on the same BQ
board — the freerouting skill's session-13 L0). Every arm here refills the routed
board first, then counts the **top-level `unconnected_items`** key (the
`violations[type=="unconnected_items"]` form is ALWAYS empty — five capstones
passed vacuously on it) plus ERROR-severity violations BY TYPE.

**`thermal_via_field` needs the full loop, not a stamp probe.** New deterministic
copper can DISPLACE the router into new strands that the stamp-time oracle
structurally cannot see (session 14, BQ golden: a probe-clean Z-thread took the
floor 2 -> 3). So the arm is build -> stamp -> route -> refill -> count.

FANOUT=0 FR-alone, interleaved arms (off, on, off, on, ...) so machine load drifts
across both equally. One JSON line per sample, flushed, so a killed run keeps
every sample.

    cd kicad_mcp
    FREEROUTING_JAVA=~/.local/opt/jdk25/bin/java \
        .venv/bin/python scripts/lever_fr_ab.py <lever> <board> [reps=3] [--selfcheck]

    lever  : infer_decouples | thermal_via_field | split_cap_roles_by_value
    board  : a corpus gold name (spec at
             tests/datasets/hand_authored_references/<board>/spec.json), or a
             path to a spec .json (then --recipe <library-stem> is required)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
for p in (str(PKG), str(HERE), str(PKG / "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

from kicad_mcp.authoring import build_project                      # noqa: E402
from kicad_mcp.autorouter import FreeroutingJarBackend, autoroute  # noqa: E402
from kicad_mcp.cli import KiCadCli                                 # noqa: E402
from silkrein.core.run_report import require_report  # noqa: E402

CORPUS = PKG / "tests/datasets/hand_authored_references"
LIB = PKG / "../packages/silkrein-layout/src/silkrein/layout/authoring/recipes/library"

LEVERS = ("infer_decouples", "thermal_via_field", "split_cap_roles_by_value")


def build_kwargs(lever: str, on: bool, recipe: dict) -> tuple[dict, dict]:
    """``(build_project kwargs, recipe)`` for one arm.

    ``infer_decouples`` / ``thermal_via_field`` are build flags;
    ``split_cap_roles_by_value`` is a RECIPE field, so its arm edits the recipe.
    """
    rec = json.loads(json.dumps(recipe))          # own copy per arm
    kw: dict = {}
    if lever == "infer_decouples":
        kw["infer_decouples"] = on
    elif lever == "thermal_via_field":
        kw["thermal_via_field"] = on
    elif lever == "split_cap_roles_by_value":
        rec["split_cap_roles_by_value"] = on
    else:
        raise SystemExit(f"unknown lever {lever!r}; pick one of {LEVERS}")
    return kw, rec


def build_arm(spec, recipe, lever, on, out_dir, name, lib_symbols=None,
              bare=False) -> tuple[Path, dict]:
    kw, rec = build_kwargs(lever, on, recipe)
    if not bare:
        kw["layout_recipes"] = [rec]
        kw["place_considerations"] = True
    res = build_project(spec, out_dir, project_name=name, place_board=True,
                        extra_lib_symbols=lib_symbols, **kw)
    return Path(res["files"]["pcb"]), res


def census(routed: Path, cli: KiCadCli) -> dict:
    """Refill first (the final-board order), then count."""
    try:
        cli.refill_zones(routed, rules_from=routed)
    except Exception:                            # a board with no zones is fine
        pass
    rep = require_report(cli.drc(routed, report_path=routed.with_suffix(".drc.json"),
                                 schematic_parity=False, rules_from=routed))
    unc = rep.get("unconnected_items", []) or []
    errs = [v for v in rep.get("violations", []) if v.get("severity") == "error"]
    kinds: dict[str, int] = {}
    for v in errs:
        kinds[str(v.get("type"))] = kinds.get(str(v.get("type")), 0) + 1
    return {"unconnected": len(unc), "drc_errors": len(errs), "drc_kinds": kinds,
            "floor": len(unc) + len(errs)}


def copper(pcb: Path) -> dict:
    import math
    import re
    txt = pcb.read_text()
    vias = len(re.findall(r"\(via\s", txt))      # "(via " never matches: KiCad wraps
    seg = re.compile(r"\(segment\s*\(start (-?[\d.]+) (-?[\d.]+)\)\s*\(end (-?[\d.]+) (-?[\d.]+)\)")
    length = sum(math.hypot(float(m.group(3)) - float(m.group(1)),
                            float(m.group(4)) - float(m.group(2)))
                 for m in seg.finditer(txt))
    return {"vias": vias, "track_mm": round(length, 2)}


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()[:16]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("lever", choices=LEVERS)
    ap.add_argument("board")
    ap.add_argument("reps", nargs="?", type=int, default=3)
    ap.add_argument("--recipe", default=None,
                    help="library stem (required when board is a spec path)")
    ap.add_argument("--selfcheck", action="store_true",
                    help="build each arm TWICE and assert byte-identity first")
    ap.add_argument("--bare", action="store_true",
                    help="build with NO recipe bound. `infer_decouples` is a "
                         "FALLBACK for an un-annotated spec: when a recipe binds "
                         "companions explicitly its anchors win and the inference "
                         "never fires, so on a recipe build the lever is inert "
                         "(measured: max38641 emits a byte-identical board both "
                         "ways). The bare path is where SR-1230 measured its win and "
                         "the only place the lever can be benched.")
    a = ap.parse_args()

    if os.environ.get("FANOUT", "0") != "0":
        print("refusing: this A/B is defined at FANOUT=0 (FR-alone)", file=sys.stderr)
        return 2
    backend = FreeroutingJarBackend()
    ok, why = backend.available()
    if not ok:
        print(f"FR unavailable: {why}", file=sys.stderr)
        return 3
    cli = KiCadCli()

    lib_symbols = None
    if a.board.endswith(".json"):
        spec = json.loads(Path(a.board).read_text())
        stem = a.recipe or Path(a.board).stem
        name = Path(a.board).stem
    else:
        # Reuse test_corpus_pipeline's GOLDS table rather than guessing: a gold's
        # recipe stem is not always its name (tps61235 -> tps61235_2layer), and
        # some need a test module's ``_register()`` first or their footprint is
        # not in the catalog at all (tps61235's RWL0009A).
        from test_corpus_pipeline import GOLDS
        g = next((g for g in GOLDS if g["name"] == a.board), None)
        mod_name = g["mod"] if g else None
        if g is None:
            # Not every board with a corpus spec is in GOLDS — the gallery parts
            # (max38641 &c.) carry their registration module in
            # render_nogold_placements.PARTS instead. Fall back to that before
            # giving up, so a board is only refused when it has no spec at all.
            try:
                from render_nogold_placements import PARTS
                mod_name = next((m for n, _s, m, *_ in PARTS if n == a.board), None)
            except Exception:
                mod_name = None
            if not (CORPUS / a.board / "spec.json").exists():
                print(f"{a.board!r} has no spec: not in GOLDS "
                      f"({[x['name'] for x in GOLDS]}) and no "
                      f"{CORPUS / a.board / 'spec.json'}", file=sys.stderr)
                return 2
        if mod_name:
            mod = __import__(mod_name)
            if hasattr(mod, "_register"):
                mod._register()
            lib_symbols = getattr(mod, "LIB_SYMBOLS", None)
        spec = json.loads((CORPUS / a.board / "spec.json").read_text())
        stem = a.recipe or (g["recipe"] if g else a.board)
        name = a.board
    recipe = json.loads((LIB / f"{stem}.json").read_text())

    with tempfile.TemporaryDirectory(prefix=f"lever_{a.lever}_") as td:
        td = Path(td)
        arms = {}
        for on in (False, True):
            tag = "on" if on else "off"
            pcb, res = build_arm(spec, recipe, a.lever, on, td / f"b_{tag}", name,
                                 lib_symbols=lib_symbols, bare=a.bare)
            arms[tag] = pcb
            meta = {"board": name, "lever": a.lever, "arm": tag, "sha": sha(pcb),
                    "recipe": None if a.bare else stem, "bare": a.bare,
                    **copper(pcb)}
            lr = res.get("layout_recipes") or {}
            if a.lever == "thermal_via_field":
                meta["stamped"] = lr.get("thermal_via_field_stamped")
            print(json.dumps({"stage": "build", **meta}), flush=True)
            if a.selfcheck:
                pcb2, _ = build_arm(spec, recipe, a.lever, on, td / f"c_{tag}", name,
                                    lib_symbols=lib_symbols, bare=a.bare)
                same = sha(pcb2) == meta["sha"]
                print(json.dumps({"stage": "selfcheck", "arm": tag,
                                  "deterministic": same}), flush=True)
                if not same:
                    print("build is NOT deterministic — the arm delta would be "
                          "confounded by build noise", file=sys.stderr)
                    return 4
        if arms["off"].read_bytes() == arms["on"].read_bytes():
            print(json.dumps({"stage": "note", "board": name, "lever": a.lever,
                              "bare": a.bare, "inert": True,
                              "why": "both arms emit a byte-identical board — the "
                                     "lever does nothing on this design; routing "
                                     "it would measure only FR noise"}), flush=True)
            return 0

        rows = []
        for rep in range(1, a.reps + 1):
            for tag in ("off", "on"):            # INTERLEAVED
                out = td / f"{name}.{a.lever}.r{rep}.{tag}.kicad_pcb"
                t0 = time.time()
                r = autoroute(arms[tag], backend, options={"threads": 1, "passes": 25},
                              timeout_s=3600, out_pcb=out)
                row = {"board": name, "lever": a.lever, "rep": rep, "arm": tag,
                       "fr_arm": "fr-alone(FANOUT=0)", "secs": round(time.time() - t0, 1)}
                if not r.get("ok"):
                    row.update(ok=False, reason=r.get("reason"), stage=r.get("stage"))
                else:
                    row.update(ok=True, **census(out, cli), **copper(out))
                rows.append(row)
                print(json.dumps(row), flush=True)

        summary = {"stage": "summary", "board": name, "lever": a.lever,
                   "bare": a.bare, "reps": a.reps}
        for tag in ("off", "on"):
            s = [r for r in rows if r["arm"] == tag and r.get("ok")]
            summary[tag] = None if not s else {
                "n": len(s),
                "unconnected": sorted({r["unconnected"] for r in s}),
                "drc_errors": sorted({r["drc_errors"] for r in s}),
                "floor_worst": max(r["floor"] for r in s),   # SR-1045 ledger convention
                "floor_best": min(r["floor"] for r in s),
                "kinds": sorted({k for r in s for k in r["drc_kinds"]}),
                "vias": sorted({r["vias"] for r in s}),
                "track_mm": sorted({r["track_mm"] for r in s}),
                "secs": sorted({r["secs"] for r in s}),
            }
        if summary["off"] and summary["on"]:
            d = summary["on"]["floor_worst"] - summary["off"]["floor_worst"]
            summary["verdict"] = ("on-better" if d < 0 else
                                  "neutral" if d == 0 else "on-worse")
            summary["floor_delta_worst"] = d
        print(json.dumps(summary), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

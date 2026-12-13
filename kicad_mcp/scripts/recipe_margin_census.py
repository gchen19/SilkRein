"""SR-1362 / SR-1488 — what each library recipe still buys over the SHIPPED default
(``infer_decouples`` on), scored per LEVER and against the nuisance spread.

For each recipe with a same-name spec fixture, four arms
(``halves_census.ARMS``) are built once per ``nuisance_members(k)`` member:

  * bare       — no recipe at all (the shipped default)
  * placement  — ``split_recipe(recipe, "placement")``
  * copper     — ``split_recipe(recipe, "copper")``
  * full       — the whole recipe

Every board is graded against the SAME bound (full) recipe, on
  * hot_loop_placement_inductance_nh — normalised at one common return, so it
    isolates the pin->cap run placement controls
  * hot_loop_inductance_nh           — the raw loop, which prices the real return
    path (SR-1351) and so credits stitching too
  * hot_loop_area_mm2                — return-free by construction

and each margin is reported as the median paired delta with its spread, beside
the null control (bare vs bare at the next member). See ``halves_census`` for the
verdict rule. ``k=1`` reproduces SR-1362's single-build census and certifies
nothing.

    PYTHONPATH=$PWD nice -n 10 .venv/bin/python scripts/recipe_margin_census.py \\
        --k 8 --jobs 4 --out-dir /tmp/census1488
"""
from __future__ import annotations

import argparse
import json
import tempfile
import traceback
from concurrent.futures import ProcessPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path

import kicad_mcp

ROOT = Path(kicad_mcp.__file__).parent.parent
LIB = ROOT / "../packages/silkroute-layout/src/silkroute/layout/authoring/recipes/library"
FX = ROOT / "tests/datasets/hand_authored_references"


def recipe_names() -> list[str]:
    return sorted({p.stem for p in LIB.glob("*.json")}
                  & {p.name for p in FX.iterdir() if p.is_dir()})


def _register_fixture_footprints(name: str) -> list[str]:
    """Seed the fixture's own land patterns, the way its test module's
    ``_register()`` does — otherwise half the corpus dies on
    UnregisteredFootprintError, which is a HARNESS gap, not a recipe defect."""
    from kicad_mcp.authoring import pcb_writer
    from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
    from kicad_mcp.footprints.parse import parse_kicad_mod
    seeded = []
    for mod in sorted((FX / name / "footprints").glob("*.kicad_mod")):
        if mod.stem in pcb_writer.FOOTPRINT_CATALOG:
            continue
        entry, _warns = footprint_to_catalog_entry(parse_kicad_mod(mod))
        pcb_writer.FOOTPRINT_CATALOG[mod.stem] = entry
        seeded.append(mod.stem)
    return seeded


def census_one(name: str, k: int, work: str) -> dict:
    """All four arms × ``k`` members for one recipe, scored. One failed build is
    a ``None`` in its arm (that pairing drops); a failure before any build is a
    ``failed`` row."""
    from kicad_mcp.authoring import build_project
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.recipes import (
        bind_recipe, grade_recipe_compliance, library_recipe,
    )
    from kicad_mcp.authoring.recipes import halves_census as HC
    from kicad_mcp.authoring.recipes.place_nuisance import nuisance_members

    _register_fixture_footprints(name)
    spec = json.loads((FX / name / "spec.json").read_text())
    spec.setdefault("board", {"layers": 4, "fab_profile": "jlcpcb_4layer"})
    circ = parse_spec(spec)
    rec = library_recipe(name)
    bound = bind_recipe(circ, rec)[0]
    members = nuisance_members(k)
    d = Path(work) / name
    metrics: dict[str, list] = {a: [] for a in HC.ARMS}
    errors = []
    for mi, member in enumerate(members):
        for arm in HC.ARMS:
            r = HC.arm_recipe(rec, arm)
            try:
                res = build_project(
                    spec, d / f"{arm}{mi}", project_name="p", schematic=False,
                    place_board=True, layout_recipes=[r] if r is not None else None,
                    # member 0 IS the default config: build it exactly as shipped
                    placer_overrides=member if mi else None)
                g = grade_recipe_compliance(res["files"]["pcb"], bound, circ)
                metrics[arm].append(HC.grade_metrics(g))
            except Exception as e:  # noqa: BLE001 — one failed build is a census cell
                metrics[arm].append(None)
                errors.append(f"{arm}{mi}: {type(e).__name__}: {e}"[:300])
    row = HC.score_row(metrics, loop_applies=bool(rec.hot_loop))  # [] = no loop (LDOs)
    row.update(recipe=name, k=k, members=members, metrics=metrics, errors=errors)
    return row


_SHORT = {"win": "W", "loss": "L", "within_noise": "~", "n/a": "-"}


def report(out_dir: Path) -> str:
    """One line per (recipe, comparison): ``median [lo, hi] ±band verdict`` per
    axis. ``W``/``L`` = beyond the null band on every member, ``~`` = inside it."""
    lines = []
    if out_dir.is_file():  # a committed census, e.g. design/recipe_halves_census_*.json
        rows = json.loads(out_dir.read_text())["rows"]
    else:
        rows = [json.loads(f.read_text()) for f in sorted(out_dir.glob("*.json"))]
    for row in rows:
        if "failed" in row:
            lines.append(f"{row['recipe']:<26} FAILED {row['failed'][:90]}")
            continue
        # re-score from the stored metrics, so a verdict-rule change needs no rebuild
        from kicad_mcp.authoring.recipes import halves_census as HC
        row.update(HC.score_row(row["metrics"], loop_applies=row["loop_applies"]))
        if not row["loop_applies"]:
            lines.append(f"{row['recipe']:<26} n/a — hot_loop: null (not zero-margin)")
            continue
        for comp, axes in row["comparisons"].items():
            cells = []
            for axis in ("placement", "raw", "area"):
                v = axes[axis]
                if v["median"] is None:
                    cells.append(f"{axis[:4]} {'-':>27}")
                    continue
                cells.append(f"{axis[:4]} {v['median']:+6.1f} [{v['lo']:+6.1f},{v['hi']:+6.1f}]"
                             f" ±{v['band']:4.1f} {_SHORT[v['verdict']]}")
            lines.append(f"{row['recipe']:<26} {comp:<18} " + "  ".join(cells))
        lines.append(f"{'':<26} demote_placement={row['demote_placement']}"
                     f"  build errors={len(row['errors'])}")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--k", type=int, default=8, help="nuisance members per arm")
    ap.add_argument("--jobs", type=int, default=4, help="recipes built in parallel")
    ap.add_argument("--recipes", nargs="*", help="subset (default: every fixture)")
    ap.add_argument("--out-dir", type=Path, required=True,
                    help="one <recipe>.json per row lands here; existing rows are kept")
    ap.add_argument("--report", action="store_true",
                    help="print the table for --out-dir (a row dir, or a committed "
                         "census .json) and build nothing")
    a = ap.parse_args(argv)
    if a.report:
        print(report(a.out_dir))
        return 0
    a.out_dir.mkdir(parents=True, exist_ok=True)
    names = [n for n in (a.recipes or recipe_names())
             if not (a.out_dir / f"{n}.json").is_file()]
    work = tempfile.mkdtemp(prefix="census1488-")
    def _write(n, row):
        (a.out_dir / f"{n}.json").write_text(json.dumps(row, indent=1))
        print(f"{n}: {'FAILED ' + row['failed'] if 'failed' in row else 'ok'}",
              flush=True)

    if a.jobs <= 1:  # in-process: what an xargs -P fan-out of one recipe each runs
        for n in names:
            try:
                _write(n, census_one(n, a.k, work))
            except Exception as e:  # noqa: BLE001
                _write(n, {"recipe": n, "failed": f"{type(e).__name__}: {e}",
                           "trace": traceback.format_exc()[-2000:]})
        return 0
    with ProcessPoolExecutor(max_workers=a.jobs) as ex:
        futs = {ex.submit(census_one, n, a.k, work): n for n in names}
        for f in as_completed(futs):
            n = futs[f]
            try:
                row = f.result()
            except BrokenProcessPool:
                # a killed worker is not a census row — leave it to a re-run
                print(f"{n}: worker died, no row written", flush=True)
                continue
            except Exception as e:  # noqa: BLE001
                row = {"recipe": n, "failed": f"{type(e).__name__}: {e}",
                       "trace": traceback.format_exc()[-2000:]}
            _write(n, row)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

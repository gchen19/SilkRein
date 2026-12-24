"""Level 0: draw every fetched DEV circuit with the rule layout, by ``score.py`` unchanged (#719).

    RULE_TREE=<#366 checkout> python level0.py DEV_DIR OUT_DIR --jobs 4 > data/level0.jsonl

Each line is exactly what ``score.score`` returns, plus ``extra``: fields of the same drawing's
report that ``score.py`` does not print (unknown parts and why, the nets whose class the layout
inferred, nets joined by name, renamed nets, per-rule findings), and the machine's load before
and after the circuit. The extra fields are read from the report object the bridge returns to
``score.score``; nothing in the drawing or in score's own fields changes.
``--specs NAME`` draws ``DEV_DIR/<id>/NAME`` instead of ``spec.json`` (level 1 uses it).
``--force N`` raises the rule layout's part limit (``rule_layout.MAX_PARTS``, 15) to N, as
``sheet_layout="rule"`` does; ``--prefix big`` draws the scale-up set's ``big*`` folders.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import tempfile
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path

import _env

_env.setup()
import score
from silkrein.schematic.authoring.sch import rule_bridge

_SEEN: list = []
_DRAW = rule_bridge.draw_sheet


def _watched(*a, **k):
    sheet = _DRAW(*a, **k)
    _SEEN.append(sheet)
    return sheet


rule_bridge.draw_sheet = _watched


def _guessed_classes(spec: dict) -> dict:
    """``{net: class}`` the layout inferred for nets whose name does not decide (no drawing)."""
    from silkrein.schematic.authoring.rule_layout.reading import Reading
    try:
        return dict(Reading(rule_bridge.layout_spec(spec)).classes)
    except Exception as e:  # noqa: BLE001
        return {"_error": f"{type(e).__name__}: {e}"[:200]}


def _extra(report, spec) -> dict:
    return {
        "unknown": dict(report.unknown),
        "kinds": dict(report.kinds),
        "substitutions": [[s.ref, s.how, s.why] for s in report.substitutions],
        "joined_by_name": list(report.joined_by_name),
        "renamed": dict(report.renamed),
        "unnamed": list(report.unnamed),
        "left_out": {k: {str(u): list(p) for u, p in v.items()} if isinstance(v, dict) else str(v)
                     for k, v in report.left_out.items()},
        "exceptions": len(report.exceptions),
        "evaluated": report.evaluated,
        "rules": {r.id: {"met": r.met, "findings": list(r.findings)[:8],
                         "undecided": list(r.undecided)} for r in report.rules},
        "inferred_classes": _guessed_classes(spec),
    }


def one(out: Path, seconds: float, spec_name: str, force: int | None, folder: Path) -> dict:
    if force:
        import silkrein.schematic.authoring.rule_layout as rl
        rl.MAX_PARTS = force                     # score.score reads it at call time
    load0 = os.getloadavg()[0]
    _SEEN.clear()
    if spec_name != "spec.json":                 # score.score reads spec.json: give it a copy
        tmp = Path(tempfile.mkdtemp()) / folder.name
        tmp.mkdir()
        shutil.copy(folder / spec_name, tmp / "spec.json")
        folder = tmp
    spec = json.loads((folder / "spec.json").read_text())
    said = score.score(out, seconds, folder)
    if _SEEN:
        try:
            said["extra"] = _extra(_SEEN[-1].report, spec)
        except Exception as e:  # noqa: BLE001
            said["extra"] = {"_error": f"{type(e).__name__}: {e}"[:200]}
    said["load"] = [round(load0, 1), round(os.getloadavg()[0], 1)]
    return said


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("circuits", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--jobs", type=int, default=2)
    p.add_argument("--seconds", type=float, default=120)
    p.add_argument("--only", nargs="+", metavar="ID")
    p.add_argument("--specs", default="spec.json")
    p.add_argument("--force", type=int)
    p.add_argument("--prefix", default="dev", choices=("dev", "big"))
    a = p.parse_args()
    folders = sorted(q.parent for q in a.circuits.glob(f"{a.prefix}*/{a.specs}")
                     if not a.only or q.parent.name in a.only)
    assert all(f.name.startswith(("dev", "big")) for f in folders)
    with ProcessPoolExecutor(a.jobs) as pool:
        for said in pool.map(partial(one, a.out, a.seconds, a.specs, a.force), folders):
            print(json.dumps(said), flush=True)


if __name__ == "__main__":
    main()

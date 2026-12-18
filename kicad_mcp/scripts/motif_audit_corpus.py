"""Build example circuits and audit what the Layer-2 motif pass made of them.

Runs ``build_project`` on each example and prints ``layer2.audit``
(``sch_gd/motif_audit.py``): op-amps drawn with an opaque symbol, op-amp
stages posed by the wrong motif or only in part, filter caps taken as bypass
caps, motifs that fire but draw nothing, and nets a motif owns every part of
but leaves to the router's labels (#191, #197, #198).

Example sets:

* ``filters`` — the active filter corpus (``tests/datasets/filter_corpus``)
  plus the passive RC fixtures;
* ``references`` — the hand-authored references whose name is a motif
  (``tests/datasets/hand_authored_references/<motif>/spec.json``);
* ``templates`` — every ``synthesize_from_template`` template at its defaults;
* ``all`` — the three above.

Usage (from the repo root)::

    .venv/bin/python kicad_mcp/scripts/motif_audit_corpus.py --set filters -j 4
    .venv/bin/python kicad_mcp/scripts/motif_audit_corpus.py --only sk_lp_10k --json out.json

Exit status is 1 when any example has an ``error`` finding (so it can gate a
branch by hand), 0 otherwise. Report-only otherwise: nothing is written but the
build directories under ``--out`` (a temp dir by default) and ``--json``.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DATASETS = REPO / "kicad_mcp" / "tests" / "datasets"


def _filter_examples() -> dict:
    from silkroute.authoring.authoring import filter_fixtures as ff
    return {f"filter/{n}": ("fixture", n) for n in ff.FILTER_CORPUS
            if not n.startswith("lc_")}


def _reference_examples() -> dict:
    from silkroute.schematic.authoring.sch_gd.layer2_templates import iter_primitives
    motifs = {p.name for p in iter_primitives()}
    out = {}
    for d in sorted((DATASETS / "hand_authored_references").iterdir()):
        spec = d / "spec.json"
        if spec.is_file() and (d.name in motifs or d.name.startswith(("opamp_", "rc_"))):
            out[f"ref/{d.name}"] = ("spec", str(spec))
    return out


def _template_examples() -> dict:
    from silkroute.authoring.authoring.templates import TEMPLATES
    return {f"template/{n}": ("template", n) for n in sorted(TEMPLATES)}


def _spec_for(kind: str, arg: str) -> dict:
    if kind == "fixture":
        from silkroute.authoring.authoring import filter_fixtures as ff
        return ff.load_fixture(arg)["circuit_spec"]
    if kind == "template":
        from silkroute.authoring.authoring.templates import synthesize_from_template
        return synthesize_from_template(arg, {})["spec"]
    return json.loads(Path(arg).read_text())


def run_one(name: str, kind: str, arg: str, out_root: str) -> dict:
    """Build one example; return its Layer-2 engagement and audit."""
    from silkroute.authoring.authoring import build_project
    t0 = time.time()
    out = Path(out_root) / name.replace("/", "__")
    try:
        spec = _spec_for(kind, arg)
        res = build_project(spec, out, project_name=name.split("/")[-1])
    except Exception as exc:
        return {"name": name, "error": f"{type(exc).__name__}: {exc}",
                "seconds": round(time.time() - t0, 1)}
    l2 = res.get("layer2") or {}
    return {"name": name, "seconds": round(time.time() - t0, 1),
            "engaged": [{k: e.get(k) for k in ("template", "anchor_ref", "owns_refs",
                                               "owns_nets")}
                        for e in l2.get("engaged", [])],
            "fell_back_to_generic": l2.get("fell_back_to_generic", []),
            "audit": l2.get("audit")}


def _print(row: dict) -> None:
    head = f"== {row['name']} ({row.get('seconds')}s)"
    if row.get("error"):
        print(f"{head}  BUILD FAILED: {row['error']}")
        return
    audit = row.get("audit") or {}
    print(f"{head}  audit ok={audit.get('ok')}")
    for e in row["engaged"]:
        print(f"     {e['template']:24s} @{e['anchor_ref']:5s} owns {e['owns_refs']}")
    if row["fell_back_to_generic"]:
        print(f"     generic: {row['fell_back_to_generic']}")
    for f in audit.get("findings", []):
        print(f"   - {f['severity']:7s} {f['kind']:26s} {f['detail']}")
    if audit.get("error"):
        print(f"   - audit error: {audit['error']}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--set", default="filters",
                    choices=("filters", "references", "templates", "all"))
    ap.add_argument("--only", nargs="*", help="example names (substring match)")
    ap.add_argument("-j", "--jobs", type=int, default=1)
    ap.add_argument("--out", help="build root (default: a temp dir)")
    ap.add_argument("--json", help="write every row to this JSON file")
    args = ap.parse_args(argv)

    examples: dict = {}
    if args.set in ("filters", "all"):
        examples.update(_filter_examples())
    if args.set in ("references", "all"):
        examples.update(_reference_examples())
    if args.set in ("templates", "all"):
        examples.update(_template_examples())
    if args.only:
        examples = {k: v for k, v in examples.items()
                    if any(s in k for s in args.only)}
    out_root = args.out or tempfile.mkdtemp(prefix="motif_audit_")
    jobs = [(n, k, a, out_root) for n, (k, a) in sorted(examples.items())]
    if args.jobs > 1:
        with ProcessPoolExecutor(args.jobs) as ex:
            rows = list(ex.map(run_one, *zip(*jobs, strict=True)))
    else:
        rows = [run_one(*j) for j in jobs]
    for row in rows:
        _print(row)
    bad = [r["name"] for r in rows
           if r.get("error") or (r.get("audit") or {}).get("ok") is False]
    counts: dict = {}
    for r in rows:
        for f in (r.get("audit") or {}).get("findings", []):
            counts[f["kind"]] = counts.get(f["kind"], 0) + 1
    print(f"\n{len(rows)} examples, {len(bad)} with errors; findings by kind: "
          + (", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "none"))
    if args.json:
        Path(args.json).write_text(json.dumps(rows, indent=1, default=str) + "\n")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

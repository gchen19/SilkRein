#!/usr/bin/env python3
"""Run the sch_gd pipeline (glue) over the hand-authored reference fixtures and
print a diagnostic report. This is the sample-problem harness: it exercises the
new layers (Step-6 placement, Step-4 wire/label, Step-7 routing) + diagnostics on
real designs so we can see what tunes well and where another module is needed.

Usage:
    python scripts/run_sch_gd_pipeline.py [--router bendmin|lroute] [--verbose]

Run from the repo's kicad_mcp/ dir, or anywhere (it self-locates the package).
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
_PKG = _REPO / "kicad_mcp"
if str(_PKG) not in sys.path:
    sys.path.insert(0, str(_PKG))

from kicad_mcp.authoring.sch_gd.glue import run_on_spec  # noqa: E402

FIXTURES = _PKG / "tests" / "datasets" / "hand_authored_references"
FIXTURE_NAMES = [
    "bq25622_charger",
    "crystal_load_caps",
    "crystal_rotated",
    "dual_ldo_power_tree",
    "four_sided_chip",
    "mcu_quad_decoupling",
    "opamp_inverter",
    "signal_bus_crossing",
]


def _overlaps(diag) -> int:
    for r in diag.for_component("placement"):
        if r.rule == "nonoverlap_residual":
            return int(r.features.get("overlaps", 0))
    return 0


def _unroutable(diag) -> int:
    return sum(
        1 for r in diag.for_component("routing")
        if r.features.get("clear") is False
    )


def _fragile_classifications(diag) -> list:
    return [r for r in diag.anomalies() if r.component == "wire_label"]


def _iter_specs(broad: bool):
    """Yield (label, spec_path). Default = the 8 hand-authored references;
    --broad sweeps every *.spec.json across tests/datasets (denser corpus)."""
    if broad:
        import glob
        for p in sorted(glob.glob(str(_PKG / "tests" / "datasets" / "**" / "*.spec.json"),
                                  recursive=True)):
            yield Path(p).name, Path(p)
    else:
        for name in FIXTURE_NAMES:
            yield name, FIXTURES / name / "spec.json"


def run(router: str, verbose: bool, avoid_foreign_pins: bool, broad: bool) -> str:
    lines: list[str] = []

    def out(s: str = "") -> None:
        print(s)
        lines.append(s)

    out(f"# sch_gd pipeline run — {date.today()}  (router={router}, "
        f"foreign_pin_keepout={'on' if avoid_foreign_pins else 'off'})")
    out("")
    hdr = (f"{'fixture':22} {'parts':>5} {'nets':>4} "
           f"{'wire':>4} {'lbl':>4} {'pwr':>4} {'prt':>4} "
           f"{'ovlp':>4} {'ws_glob':>8} {'ws_net':>8} {'lex':>16} "
           f"{'frag':>4} {'unrt':>4}")
    out(hdr)
    out("-" * len(hdr))

    for name, spec_path in _iter_specs(broad):
        label = name[:22]
        if not spec_path.exists():
            out(f"{label:22}  (no spec.json)")
            continue
        spec = json.loads(spec_path.read_text())
        try:
            res = run_on_spec(spec, router_strategy=router,
                              avoid_foreign_pins=avoid_foreign_pins)
        except Exception as e:  # noqa: BLE001 — report, don't crash the sweep
            out(f"{label:22}  ERROR: {type(e).__name__}: {e}")
            continue
        name = label
        c = res.counts
        lex = res.score.lex_tuple() if res.score is not None else None
        out(
            f"{name:22} {len(res.positions):>5} {len(res.net_render):>4} "
            f"{c.get('wire', 0):>4} {c.get('label', 0):>4} "
            f"{c.get('power', 0):>4} {c.get('port', 0):>4} "
            f"{_overlaps(res.diag):>4} "
            f"{res.whitespace_global:>8.2f} {res.whitespace_netaware:>8.2f} "
            f"{str(lex):>16} "
            f"{len(_fragile_classifications(res.diag)):>4} "
            f"{_unroutable(res.diag):>4}"
        )
        if verbose:
            frag = _fragile_classifications(res.diag)
            if frag:
                out(f"    fragile wire/label calls:")
                for r in frag[:8]:
                    out(f"      {r.subject}: {r.decision} ({r.rule}) — {r.rationale}")
            unrt = [r for r in res.diag.for_component("routing")
                    if r.features.get("clear") is False]
            if unrt:
                out(f"    unroutable nets (router gave up clean path):")
                for r in unrt[:8]:
                    out(f"      {r.subject}: {r.rationale}")

    out("")
    out("legend: ovlp=body pairs still overlapping after placement; "
        "ws_glob/ws_net=whitespace penalty global vs net-aware; "
        "lex=(lethal,hard,soft,cosmetic) boundary score (bodies+wires+regions only); "
        "frag=fragile wire/label decisions; unrt=nets with no clean route.")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--router", default="bendmin", choices=["bendmin", "lroute"])
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--broad", action="store_true",
                    help="sweep every *.spec.json across tests/datasets (denser corpus)")
    ap.add_argument("--no-foreign-pin-keepout", dest="avoid_foreign_pins",
                    action="store_false",
                    help="disable the foreign-pin keepout (shows the raking LETHALs)")
    ap.add_argument("--save", action="store_true",
                    help="also write a dated report under renders/")
    args = ap.parse_args()

    report = run(args.router, args.verbose, args.avoid_foreign_pins, args.broad)

    if args.save:
        outdir = _REPO / "renders" / f"sch_gd_pipeline_{date.today():%Y%m%d}"
        outdir.mkdir(parents=True, exist_ok=True)
        (outdir / f"report_{args.router}.md").write_text(report + "\n")
        print(f"\n(report saved to {outdir})")


if __name__ == "__main__":
    main()

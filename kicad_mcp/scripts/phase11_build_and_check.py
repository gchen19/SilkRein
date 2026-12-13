"""Phase 11 M5 — circuit -> spec -> build_project -> ERC/DRC -> render.

Closes the loop: take a Phase-11 circuit (ground_truth.json as the stand-in
for a perfect 11a extraction, or a saved extraction checkpoint), resolve pins
+ footprints via circuit_to_spec (11b), emit a KiCad project with
build_project, run kicad-cli ERC + DRC, and render the schematic.

Exit criterion (per PHASES.md): for TPS61235P, the result passes ERC and DRC
with no manual edits beyond the user-supplied io_ports — i.e. ZERO ERC errors
and ZERO DRC rule-violations (unconnected_items on the unrouted board + the
single-pad io_ports are expected, not failures).

Usage (from kicad_mcp/, kicad-cli on PATH):
  .venv/bin/python scripts/phase11_build_and_check.py tps61235p_qfn
  .venv/bin/python scripts/phase11_build_and_check.py --all
  .venv/bin/python scripts/phase11_build_and_check.py --all --no-render
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

CORPUS = Path(__file__).resolve().parent.parent / "tests" / "datasets" / "phase_11"
RENDER_ROOT = Path(__file__).resolve().parent.parent / "renders" / "phase11"


def _find_part(slug: str) -> Path | None:
    for d in CORPUS.glob("*/" + slug):
        if (d / "ground_truth.json").is_file():
            return d
    return None


def build_one(slug: str, *, out_root: Path, label: str, do_render: bool) -> dict:
    from kicad_mcp.authoring import build_project, circuit_to_spec
    from kicad_mcp.cli import KiCadCli

    part_dir = _find_part(slug)
    if part_dir is None:
        return {"slug": slug, "ok": False, "error": "ground_truth.json not found"}
    gt = json.loads((part_dir / "ground_truth.json").read_text())
    meta = json.loads((part_dir / "meta.json").read_text())
    primary = gt["primary_part"]

    spec, report = circuit_to_spec(
        gt, {primary: gt["primary_part_pinmap"]},
        packages={primary: gt.get("package")},
        pin_counts={primary: meta.get("pin_count")},
    )

    out_dir = out_root / f"{slug}-{label}"
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        res = build_project(spec, out_dir, project_name=slug, strict_footprints=True)
    except Exception as e:
        # Footprint not in catalog (SOT/TO/DIP/SON) -> can't emit a PCB.
        return {"slug": slug, "ok": False, "stage": "build",
                "error": f"{type(e).__name__}: {e}",
                "resolution_ok": report.ok}

    sch, pcb = Path(res["files"]["sch"]), Path(res["files"]["pcb"])
    cli = KiCadCli()

    erc = cli.erc(sch, report_path=out_dir / "erc.json")
    erc_v = [v for s in erc.report.get("sheets", []) for v in s.get("violations", [])]
    erc_errors = [v for v in erc_v if v.get("severity") == "error"]
    erc_warn_types = sorted({v["type"] for v in erc_v if v.get("severity") == "warning"})

    drc = cli.drc(pcb, report_path=out_dir / "drc.json", schematic_parity=False,
                  rules_from=pcb)   # SR-1202: grade it where it lives
    drc_v = drc.report.get("violations", []) or []
    drc_v_types = sorted({v["type"] for v in drc_v})
    unconn = drc.report.get("unconnected_items", []) or []

    render_png = None
    if do_render:
        from kicad_mcp.rendering import render_schematic
        r = render_schematic(sch, out_dir / f"{slug}.png")
        render_png = r.get("png_path") if r.get("ok") else None

    clean = (erc.returncode == 0 and not erc_errors
             and drc.returncode == 0 and not drc_v)
    return {
        "slug": slug, "part_number": gt.get("part_number"), "ok": clean,
        "resolution_ok": report.ok,
        "erc": {"returncode": erc.returncode, "errors": len(erc_errors),
                "error_types": sorted({v["type"] for v in erc_errors}),
                "warning_types": erc_warn_types},
        "drc": {"returncode": drc.returncode, "violations": len(drc_v),
                "violation_types": drc_v_types, "unconnected_groups": len(unconn)},
        "render_png": render_png,
        "out_dir": str(out_dir),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("slug", nargs="?", help="corpus slug (e.g. tps61235p_qfn)")
    ap.add_argument("--all", action="store_true", help="build every corpus part")
    ap.add_argument("--no-render", action="store_true")
    ap.add_argument("--label", default="20260528", help="date-stamped render/build label")
    ap.add_argument("--out-root", help="build output root (default renders/phase11)")
    args = ap.parse_args(argv)

    out_root = Path(args.out_root) if args.out_root else RENDER_ROOT
    if args.all:
        index = json.loads((CORPUS / "corpus.json").read_text())
        slugs = [p["slug"] for p in index["parts"]]
    elif args.slug:
        slugs = [args.slug]
    else:
        ap.error("give a slug or --all")

    rows = [build_one(s, out_root=out_root, label=args.label, do_render=not args.no_render)
            for s in slugs]

    print(f"\n{'part':16} {'clean':5} {'ERC err':8} {'DRC viol':8} {'ERC warn / notes'}")
    print("-" * 92)
    n_clean = 0
    for r in rows:
        if not r.get("ok") and r.get("stage") == "build":
            print(f"{r['slug']:16} BUILD-FAIL  {r.get('error','')[:50]}")
            continue
        if "erc" not in r:
            print(f"{r['slug']:16} ERROR  {r.get('error','')}")
            continue
        clean = "yes" if r["ok"] else "NO"
        n_clean += 1 if r["ok"] else 0
        notes = ",".join(r["erc"]["warning_types"][:3]) or "-"
        if r["drc"]["violation_types"]:
            notes += " | DRC:" + ",".join(r["drc"]["violation_types"][:2])
        print(f"{r['slug']:16} {clean:5} {r['erc']['errors']:<8} {r['drc']['violations']:<8} {notes}")
    print("-" * 92)
    print(f"clean (0 ERC errors + 0 DRC violations): {n_clean}/{len(rows)}")
    (out_root / f"build_check_{args.label}.json").parent.mkdir(parents=True, exist_ok=True)
    (out_root / f"build_check_{args.label}.json").write_text(json.dumps(rows, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

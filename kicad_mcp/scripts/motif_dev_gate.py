#!/usr/bin/env python
"""Fast per-motif dev gate — the motif-library sprint inner loop.

ONE fixture, ONE build, ~1-3 min: emit -> serialize -> diagnose -> render +
annotate defects. Built to SURVIVE this box's contention (the full
``sch_gd_gate_train.sh`` is ~55 min and gets SIGTERM-killed under load); run THIS
in the inner loop and the full train only at PR time.

It is NOT a regression gate (that's the golden harness + corpus lethal floor +
legibility floor — run those at PR time). It is the eyeball+score loop CLAUDE.md
mandates: build the artifact, score the EXACT emitted file, and overlay the
scorer's verdict on the PNG so a human (or agent) can see what the motif did.

Usage (from the worktree's ``kicad_mcp/`` dir, venv python):

    .venv/bin/python scripts/motif_dev_gate.py <fixture|spec.json> [opts]

    <fixture>            a name under tests/datasets/hand_authored_references/
    <spec.json>          OR a path to a spec file (for a brand-new fixture)

Options:
    --combo k=v,k2=v2    lever combo to emit under (values: true/false/int/str).
                         Omit for the DEFAULT combo (the generic-fallback path).
    --auto               auto-select the lever combo (slow ~40-120s; the real
                         production pick) instead of an explicit/default combo.
    --compare-default    ALSO emit the default combo and print the lex delta, so
                         you can see whether the motif improved or regressed the
                         target fixture.
    --label NAME         render-folder label (default: <fixture>-<combo-ish>).
    --no-render          skip PNG render/annotate (score only — fastest).
    --include-soft       overlay soft-tier defects too (default: on).

Output goes to kicad_mcp/renders/schematic/<YYYY-MM-DD>/<label>/ :
    <fixture>.kicad_sch / .kicad_pro   the emitted artifact
    <fixture>.diag.json                lex + every violation
    <fixture>.annot.png(+.defects.txt) render with defects overlaid
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _parse_combo(s: str | None) -> dict:
    """``"comb_planner=true,array_origin=far"`` -> ``{...}`` (true/false/int/str)."""
    if not s:
        return {}
    out: dict = {}
    for tok in s.split(","):
        tok = tok.strip()
        if not tok:
            continue
        if "=" not in tok:
            out[tok] = True  # bare flag = on
            continue
        k, v = tok.split("=", 1)
        k, v = k.strip(), v.strip()
        if v.lower() in ("true", "false"):
            out[k] = v.lower() == "true"
        elif v.lstrip("-").isdigit():
            out[k] = int(v)
        else:
            out[k] = v
    return out


def _resolve_spec(arg: str):
    """(spec_dict, fixture_name). ``arg`` is a fixture name or a spec.json path."""
    from kicad_mcp.authoring.sch_gd.verification import golden

    p = Path(arg)
    if p.suffix == ".json" and p.exists():
        return json.loads(p.read_text()), p.parent.name or p.stem
    fx_dir = golden.CORPUS / arg
    if (fx_dir / "spec.json").exists():
        return golden.load_spec(arg), arg
    sys.exit(f"no fixture {arg!r} under {golden.CORPUS} and no such spec file")


def _emit_text(spec: dict, combo: dict, auto: bool) -> str:
    from kicad_mcp.authoring.sch_gd.verification import golden
    if auto:
        from kicad_mcp.authoring.sch_gd.glue import run_on_spec
        res = run_on_spec(spec)
    else:
        from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
        res = cached_run_once(spec, combo or None)
    # Mirror the golden/production serialization so the render == shipped artifact.
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    return serialize(res.geometry, res.parts, res.catalog, **golden.SERIALIZE_KW)


def _diag(sch_path: Path, spec: dict) -> dict:
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    return diagnose(sch_path, parse_spec(spec, strict=False))


def _kinds(diag: dict) -> dict[str, int]:
    out: dict[str, int] = {}
    for v in diag.get("violations", []):
        k = f"{v['tier']}:{v['kind']}"
        out[k] = out.get(k, 0) + 1
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target", help="fixture name or path to a spec.json")
    ap.add_argument("--combo", default=None)
    ap.add_argument("--auto", action="store_true")
    ap.add_argument("--compare-default", action="store_true")
    ap.add_argument("--label", default=None)
    ap.add_argument("--no-render", action="store_true")
    ap.add_argument("--include-soft", action="store_true", default=True)
    args = ap.parse_args(argv)

    spec, fx = _resolve_spec(args.target)
    combo = _parse_combo(args.combo)
    combo_str = ",".join(f"{k}={v}" for k, v in sorted(combo.items())) or ("auto" if args.auto else "default")

    from kicad_mcp.render_dir import category_render_dir
    from kicad_mcp.authoring.project_writer import build_pro
    from kicad_mcp.authoring.sch_gd.verification.netlist import _sheet_uuid_from_sch

    label = args.label or f"{fx}-{combo_str}".replace(",", "_").replace("=", "")
    out = category_render_dir("schematic", label)

    print(f"[motif-dev-gate] fixture={fx} combo={{{combo_str}}} -> {out}")
    sch_text = _emit_text(spec, combo, args.auto)
    sch_path = out / f"{fx}.kicad_sch"
    sch_path.write_text(sch_text)
    uuid = _sheet_uuid_from_sch(sch_text) or "00000000-0000-0000-0000-000000000000"
    build_pro(out / f"{fx}.kicad_pro", sheet_uuid=uuid, project_name=fx)

    diag = _diag(sch_path, spec)
    (out / f"{fx}.diag.json").write_text(json.dumps({"fixture": fx, "combo": combo, **diag}, indent=2) + "\n")
    lex = tuple(diag["lex"])
    kinds = _kinds(diag)

    print(f"  lex (L,H,S,C) = {lex}")
    if kinds:
        for k, n in sorted(kinds.items()):
            print(f"     {k} x{n}")
    else:
        print("     clean")

    if args.compare_default and (combo or args.auto):
        dpath = out / f"{fx}.default.kicad_sch"
        dpath.write_text(_emit_text(spec, {}, False))
        dlex = tuple(_diag(dpath, spec)["lex"])
        delta = tuple(a - b for a, b in zip(lex, dlex))
        verdict = "IMPROVED" if lex < dlex else ("REGRESSED" if lex > dlex else "EQUAL")
        print(f"  vs default {dlex} -> {verdict} (delta {delta})")

    if not args.no_render:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from annotate_schematic_defects import annotate_schematic
        annot = out / f"{fx}.annot.png"
        r = annotate_schematic(sch_path, spec, annot, include_soft=args.include_soft)
        print(f"  annotated render -> {r['png']}")
        print(f"  legend           -> {annot}.defects.txt")

    print(f"[motif-dev-gate] done: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

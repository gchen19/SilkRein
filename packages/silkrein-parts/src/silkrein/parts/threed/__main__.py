"""CLI entry for the 3D-model attachment subsystem.

  python -m silkrein.parts.threed install [--appimage PATH] [--cache-dir DIR] [--force]
    Extract the bundled KiCad ``share/kicad/3dmodels/`` tree out of an
    AppImage into a stable cache location. Prints the
    ``export KICAD10_3DMODEL_DIR=…`` line to paste into your shell rc.

  python -m silkrein.parts.threed find <footprint_stem>
    Show every index entry whose stem matches. Useful for "what STEPs do
    I have for SOIC-8?" before generating a part.

  python -m silkrein.parts.threed attach <kicad_mod_path> <step_path>
                                    [--path-style …] [--library-subdir …]
                                    [--project-dir …]
    Append a ``(model …)`` block to an existing .kicad_mod. Idempotent —
    re-running with the same target path replaces, doesn't duplicate.

  python -m silkrein.parts.threed validate <step_path> <kicad_mod_path>
    Pure-Python box check: does the STEP, attached with no offset or turn,
    fit the footprint in size, place, turn and height over the board?
    Exits 0 on pass, 1 on mismatch, 3 when the check could not be made.

  python -m silkrein.parts.threed index [--rebuild]
    Inspect or rebuild the cached index. Useful for debugging "why does
    resolve miss this part" without re-running the AppImage extract.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from silkrein.core.module_command import python_m
from silkrein.parts.threed.attach import (
    PATH_STYLE_ABSOLUTE,
    PATH_STYLE_KICAD_3D,
    PATH_STYLE_KIPRJMOD,
    attach_model,
)
from silkrein.parts.threed.generate import generate_and_attach, generate_body
from silkrein.parts.threed.index import build_index, detect_kicad_3dmodel_dir, discover_ul_roots
from silkrein.parts.threed.install import (
    DEFAULT_CACHE_DIR,
    extract_appimage_models,
    find_kicad_appimage,
)
from silkrein.parts.threed.resolve import FootprintSpec
from silkrein.parts.threed.validate import STATUS_OK, STATUS_UNCHECKED, validate_aabb

# --- install -------------------------------------------------------------


def _cmd_install(args: argparse.Namespace) -> int:
    appimage = Path(args.appimage).expanduser() if args.appimage else find_kicad_appimage()
    if appimage is None:
        print(
            "error: no KiCad AppImage found in ~/Applications/ or ~/Downloads/. "
            "Pass --appimage PATH explicitly.",
            file=sys.stderr,
        )
        return 2

    cache_dir = Path(args.cache_dir).expanduser()
    print(f"extracting {appimage.name} 3D-model tree → {cache_dir}")
    if args.force:
        print("  --force: wiping existing cache first")

    result = extract_appimage_models(appimage, cache_dir=cache_dir, force=args.force)

    for w in result.warnings:
        print(f"  warning: {w}")
    if not result.ok:
        print(f"error: {result.error}", file=sys.stderr)
        return 1

    print(f"\nok: {result.model_count} STEPs in cache ({_human_bytes(result.bytes_written)})")
    print("")
    print("Add the following to your shell rc and restart your shell:")
    print(f"  {result.env_hint}")
    return 0


# --- find ----------------------------------------------------------------


def _cmd_find(args: argparse.Namespace) -> int:
    idx = build_index(
        ul_roots=discover_ul_roots(*args.search_roots) if args.search_roots else (),
    )
    entries = idx.get(args.stem, [])
    if not entries:
        # Try a substring scan as a usability fallback.
        partial = {s: v for s, v in idx.items() if args.stem.lower() in s.lower()}
        if not partial:
            print(f"no entries for {args.stem!r} (and no substring matches)")
            return 1
        print(f"no exact match for {args.stem!r}; substring matches:")
        for stem, vs in sorted(partial.items())[: args.limit]:
            print(f"  {stem}")
            for v in vs:
                print(f"      [{v.source}] {v.path}")
        return 0

    print(f"{len(entries)} entry(s) for {args.stem!r}:")
    for e in entries:
        print(f"  [{e.source}] {e.path}")
    return 0


# --- attach --------------------------------------------------------------


def _cmd_attach(args: argparse.Namespace) -> int:
    style = args.path_style
    if style not in {PATH_STYLE_KIPRJMOD, PATH_STYLE_KICAD_3D, PATH_STYLE_ABSOLUTE}:
        print(f"error: unknown --path-style {style!r}", file=sys.stderr)
        return 2

    r = attach_model(
        Path(args.kicad_mod),
        Path(args.step),
        path_style=style,
        library_subdir=args.library_subdir,
        project_root=args.project_dir,
    )
    if not r.ok:
        print(f"error: {r.error}", file=sys.stderr)
        return 1
    for w in r.warnings:
        print(f"  warning: {w}")
    action = "replaced" if r.replaced_existing else "added"
    print(f"{action} (model …) block: {r.model_ref}")
    return 0


# --- validate ------------------------------------------------------------


def _cmd_validate(args: argparse.Namespace) -> int:
    r = validate_aabb(
        Path(args.step),
        Path(args.kicad_mod),
        tolerance_pct=args.tolerance,
    )
    if r.model_bbox_mm:
        x, y, z = r.model_bbox_mm
        print(f"model bbox:     {x:.2f} x {y:.2f} x {z:.2f} mm")
    else:
        print("model bbox:     <none>")
    if r.courtyard_bbox_mm:
        cx, cy = r.courtyard_bbox_mm
        print(f"courtyard bbox: {cx:.2f} x {cy:.2f} mm")
    else:
        print("courtyard bbox: <none>")
    if r.delta_pct:
        dx, dy = r.delta_pct
        print(f"delta:          Δx={dx:+.1f}%  Δy={dy:+.1f}%")
    for w in r.warnings:
        print(f"  warning: {w}")
    print(f"\n{r.status}")
    return {STATUS_OK: 0, STATUS_UNCHECKED: 3}.get(r.status, 1)


# --- generate ------------------------------------------------------------


def _cmd_generate(args: argparse.Namespace) -> int:
    spec = FootprintSpec(
        family_canonical=args.family,
        part_number=args.part_number,
        pincount=args.pincount,
        pitch_mm=args.pitch,
        body_l_mm=args.body_l,
        body_w_mm=args.body_w,
        body_h_mm=args.body_h,
    )
    if args.kicad_mod:
        r = generate_and_attach(
            spec,
            Path(args.kicad_mod),
            out_wrl=Path(args.out) if args.out else None,
            path_style=args.path_style,
        )
    else:
        if not args.out:
            print("error: provide --out PATH (or a footprint to attach to)", file=sys.stderr)
            return 2
        r = generate_body(spec, Path(args.out))

    if not r.ok:
        print(f"error: {r.error}", file=sys.stderr)
        return 1

    if r.geometry is not None:
        x, y, z = r.geometry.extents
        print(f"shape:      {r.shape}")
        print(f"bbox:       {x:.3f} x {y:.3f} x {z:.3f} mm")
        print(f"vertices:   {len(r.geometry.vertices)}  faces: {len(r.geometry.faces)}")
    print(f"wrl:        {r.wrl_path}")
    print(f"self-valid: {'ok' if r.self_valid else 'FAIL'}")
    for w in r.warnings:
        print(f"  warning: {w}")
    if r.attach is not None:
        action = "replaced" if r.attach.replaced_existing else "added"
        print(f"attach:     {action} (model …) → {r.attach.model_ref}")
    return 0 if (r.ok and r.self_valid) else 1


# --- index ---------------------------------------------------------------


def _cmd_index(args: argparse.Namespace) -> int:
    root = detect_kicad_3dmodel_dir()
    ul = discover_ul_roots(*args.search_roots) if args.search_roots else ()
    idx = build_index(
        kicad_3dmodel_dir=root,
        ul_roots=ul,
        use_cache=not args.rebuild,
    )
    print(f"kicad_3dmodel_dir: {root}")
    print(f"ul roots:          {[str(p) for p in ul]}")
    print(f"unique stems:      {len(idx)}")
    print(f"total entries:     {sum(len(v) for v in idx.values())}")
    by_source: dict[str, int] = {}
    for entries in idx.values():
        for e in entries:
            by_source[e.source] = by_source.get(e.source, 0) + 1
    print(f"by source:         {dict(sorted(by_source.items()))}")
    return 0


# --- helpers -------------------------------------------------------------


def _human_bytes(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


# --- main ----------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=python_m("silkrein.parts.threed"),
        description="3D-model attachment for generated KiCad footprints.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_install = sub.add_parser(
        "install",
        help="extract bundled KiCad 3D models from an AppImage into a stable cache",
    )
    p_install.add_argument(
        "--appimage", default=None,
        help="path to kicad-*.AppImage (default: auto-discover in ~/Applications, ~/Downloads)",
    )
    p_install.add_argument(
        "--cache-dir", default=str(DEFAULT_CACHE_DIR),
        help=f"where to write the extracted tree (default: {DEFAULT_CACHE_DIR})",
    )
    p_install.add_argument(
        "--force", action="store_true",
        help="wipe and rebuild the cache even if already populated",
    )
    p_install.set_defaults(fn=_cmd_install)

    p_find = sub.add_parser(
        "find",
        help="show index entries matching a footprint stem",
    )
    p_find.add_argument("stem", help="footprint stem (e.g. 'SOIC-8_3.9x4.9mm_P1.27mm')")
    p_find.add_argument(
        "--search-roots", nargs="*", default=[],
        help="extra dirs to scan for ul_*/ subfolders",
    )
    p_find.add_argument("--limit", type=int, default=20, help="max substring matches to show")
    p_find.set_defaults(fn=_cmd_find)

    p_attach = sub.add_parser(
        "attach",
        help="append a (model …) block to a .kicad_mod",
    )
    p_attach.add_argument("kicad_mod", help="path to .kicad_mod file")
    p_attach.add_argument("step", help="path to .step file")
    p_attach.add_argument(
        "--path-style", default=PATH_STYLE_KIPRJMOD,
        choices=[PATH_STYLE_KIPRJMOD, PATH_STYLE_KICAD_3D, PATH_STYLE_ABSOLUTE],
        help=f"how to render the path inside the (model …) block (default: {PATH_STYLE_KIPRJMOD})",
    )
    p_attach.add_argument(
        "--library-subdir", default=None,
        help="library directory name (only used with --path-style=kicad_3dmodel_dir)",
    )
    p_attach.add_argument(
        "--project-dir", default=None,
        help="directory ${KIPRJMOD} stands for (default: the nearest one above "
             "the footprint with a .kicad_pro, else the library's own)",
    )
    p_attach.set_defaults(fn=_cmd_attach)

    p_validate = sub.add_parser(
        "validate",
        help="AABB-compare a STEP vs a .kicad_mod's courtyard",
    )
    p_validate.add_argument("step", help="path to .step file")
    p_validate.add_argument("kicad_mod", help="path to .kicad_mod file")
    p_validate.add_argument(
        "--tolerance", type=float, default=15.0,
        help="max % the model may exceed the courtyard (default: 15)",
    )
    p_validate.set_defaults(fn=_cmd_validate)

    p_generate = sub.add_parser(
        "generate",
        help="synthesise a parametric .wrl body and optionally attach it (V2)",
    )
    p_generate.add_argument("family", help="canonical family, e.g. 'SOIC-8', 'QFN-20', 'TO-92'")
    p_generate.add_argument("--out", default=None, help="output .wrl path (default: next to footprint)")
    p_generate.add_argument(
        "--kicad-mod", default=None,
        help="footprint to attach the generated body to (omit to only write the .wrl)",
    )
    p_generate.add_argument("--part-number", default=None)
    p_generate.add_argument("--pincount", type=int, default=None)
    p_generate.add_argument("--pitch", type=float, default=None, help="lead pitch mm")
    p_generate.add_argument("--body-l", type=float, default=None, help="body length mm (X)")
    p_generate.add_argument("--body-w", type=float, default=None, help="body width mm (Y)")
    p_generate.add_argument("--body-h", type=float, default=None, help="body height mm (Z)")
    p_generate.add_argument(
        "--path-style", default=PATH_STYLE_KIPRJMOD,
        choices=[PATH_STYLE_KIPRJMOD, PATH_STYLE_KICAD_3D, PATH_STYLE_ABSOLUTE],
        help=f"path style for the attached (model …) block (default: {PATH_STYLE_KIPRJMOD})",
    )
    p_generate.set_defaults(fn=_cmd_generate)

    p_index = sub.add_parser(
        "index",
        help="inspect or rebuild the cached index",
    )
    p_index.add_argument(
        "--rebuild", action="store_true",
        help="ignore the on-disk cache and re-walk every root",
    )
    p_index.add_argument(
        "--search-roots", nargs="*", default=[],
        help="extra dirs to scan for ul_*/ subfolders",
    )
    p_index.set_defaults(fn=_cmd_index)

    args = parser.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":   # pragma: no cover
    raise SystemExit(main())

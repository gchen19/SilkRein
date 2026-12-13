#!/usr/bin/env python3
"""Board visual-review tool — render a .kicad_pcb to composite + per-copper-layer
PNGs in a dated folder, so a placed/routed board can actually be eyeballed.

This is the PCB analog of the schematic ``render_schematic`` + eyeball loop that
CLAUDE.md mandates: ERC/DRC-clean does not mean the copper is sane. Look at it.

Usage
-----
Review an existing board::

    python scripts/review_board.py <board.kicad_pcb> [--label LABEL] [--dpi 300]

Build a library recipe through the pipeline (recipe → bind → place), then
review the placed board::

    python scripts/review_board.py --recipe bq25622 [--label LABEL] [--dpi 300]

Output goes to ``renders/review/<LABEL>/`` (LABEL defaults to a dated slug). The
folder gets the composite ``<stem>.png``, one ``<stem>_<Layer>.png`` per copper
layer, and an ``INDEX.md`` listing them. Per CLAUDE.md every label carries a
date so re-runs don't silently overwrite a prior snapshot.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

# repo-root-relative imports work because this lives under kicad_mcp/
HERE = Path(__file__).resolve().parent
PKG_ROOT = HERE.parent  # .../kicad_mcp
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

from kicad_mcp.rendering import render_pcb  # noqa: E402
from kicad_mcp.render_dir import category_render_dir  # noqa: E402


def _build_recipe_board(recipe_name: str, out_dir: Path) -> Path:
    """Build a placed board from a library recipe, reusing the genuine-test spec
    when one exists (today: bq25622). Returns the emitted .kicad_pcb path."""
    from kicad_mcp.authoring import build_project
    from kicad_mcp.authoring.recipes import library_recipe

    recipe = library_recipe(recipe_name)  # validates the name early

    spec, lib_symbols = _spec_for(recipe_name)
    kw = dict(place_board=True, layout_recipes=[recipe_name])
    if lib_symbols:
        kw["extra_lib_symbols"] = lib_symbols
    res = build_project(spec, out_dir / "project", project_name=recipe_name, **kw)
    return Path(res["files"]["pcb"])


def _spec_for(recipe_name: str):
    """Resolve a (spec, lib_symbols) pair for a recipe. bq25622 reuses the real
    genuine-test fixture; extend here as more recipes get build fixtures."""
    fixtures = {"bq25622": "tests/test_bq25622_genuine.py"}
    rel = fixtures.get(recipe_name)
    if rel is None:
        raise SystemExit(
            f"no build fixture wired for recipe '{recipe_name}'. "
            f"Known: {sorted(fixtures)}. Pass a built .kicad_pcb instead, or "
            f"add a fixture in _spec_for()."
        )
    mod = _load_module(PKG_ROOT / rel)
    # genuine fixtures register their real footprint into the catalog on demand
    if hasattr(mod, "_register"):
        mod._register()
    return mod._spec(), getattr(mod, "LIB_SYMBOLS", None)


def _load_module(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    m = importlib.util.module_from_spec(spec)
    sys.modules[path.stem] = m
    spec.loader.exec_module(m)
    return m


def _write_index(out_dir: Path, board: Path, result: dict) -> Path:
    idx = out_dir / "INDEX.md"
    lines = [
        f"# Board review — {board.name}",
        "",
        f"- source: `{board}`",
        f"- dpi: {result.get('dpi')}",
        "",
        "## Composite",
        f"![composite]({Path(result['png_path']).name})",
        "",
        "## Copper layers",
    ]
    for layer, p in (result.get("layers") or {}).items():
        lines += [f"### {layer}", f"![{layer}]({Path(p).name})", ""]
    idx.write_text("\n".join(lines))
    return idx


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("board", nargs="?", help="path to a .kicad_pcb to review")
    ap.add_argument("--recipe", help="build this library recipe (placed) then review")
    ap.add_argument("--label", default=None, help="render subfolder label (dated by default)")
    ap.add_argument("--dpi", type=int, default=300)
    ap.add_argument("--no-crop", action="store_true", help="keep the sheet frame")
    args = ap.parse_args(argv)

    if not args.board and not args.recipe:
        ap.error("give a board path or --recipe")

    # Convention (see the render-outputs skill): PCB renders land under
    # kicad_mcp/renders/pcb/<YYYY-MM-DD>/<label>/ — date subfolder for
    # find-the-latest, label for the specific snapshot.
    label = args.label or (args.recipe or Path(args.board).stem)
    out_dir = category_render_dir("pcb", label)

    if args.recipe:
        board = _build_recipe_board(args.recipe, out_dir)
        print(f"built placed board: {board}")
    else:
        board = Path(args.board).resolve()
        if not board.is_file():
            ap.error(f"board not found: {board}")

    out_png = out_dir / f"{board.stem}.png"
    result = render_pcb(board, out_png, dpi=args.dpi,
                        crop=not args.no_crop, per_layer=True)
    if not result.get("ok"):
        print(json.dumps(result, indent=2))
        return 1
    idx = _write_index(out_dir, board, result)
    print(json.dumps(result, indent=2))
    print(f"index: {idx}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

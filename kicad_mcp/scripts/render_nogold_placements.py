#!/usr/bin/env python3
"""Gold-FREE placement gallery on the NO-GOLD parts.

The whole point of the datasheet-driven placer is that it wires a part it has
never seen a hand layout for. This script runs the pipeline — datasheet recipe →
``build_project(place_board=True)`` → render — on the corpus parts that have NO
gold board, picking the seed-best board (the seed-robustness fix), so a human can
eyeball where the placer is strong and where it needs work.

No hand reference is read. Where the recipe carries ``layout_considerations`` the
best board is chosen by those first-principles rules; otherwise by the datasheet-
intent rubric (hot-loop / proximity / side / isolation) — both gold-free.

Usage:  .venv/bin/python3 scripts/render_nogold_placements.py
Output: kicad_mcp/renders/pcb/<date>/nogold-generalization/{<part>.png, INDEX.md}
"""
from __future__ import annotations

import json
import sys
import tempfile
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
for p in (str(PKG), str(PKG / "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

from kicad_mcp.authoring import build_project                       # noqa: E402
from kicad_mcp.authoring.pcb_writer import parse_spec               # noqa: E402
from kicad_mcp.authoring.recipes import (bind_recipe,               # noqa: E402
                                         library_recipe,
                                         score_layout_considerations)
from kicad_mcp.authoring.recipes.datasheet_intent import score_datasheet_intent  # noqa: E402
from kicad_mcp.rendering import render_pcb                          # noqa: E402
from kicad_mcp.render_dir import category_render_dir                # noqa: E402

CORPUS = PKG / "tests/datasets/hand_authored_references"
LIB = PKG / "../packages/silkroute-layout/src/silkroute/layout/authoring/recipes/library"
N_SEEDS = 4

# (part, recipe stem, build-module or None for a catalog spec, archetype note)
PARTS = [
    ("tlv70033", "tlv70033", None, "LDO (tiny)"),
    ("tps59124", "tps59124", None, "dual-rail buck"),
    ("tps65263", "tps65263", None, "triple-rail buck (33 companions)"),
    ("lt3045", "lt3045", "lt3045_build", "ultra-low-noise LDO"),
    ("adp5052", "adp5052", None, "quad buck + LDO (multi-rail)"),
    ("max38641", "max38641", "max38641_build", "buck (SOT-23-6)"),
    ("tps546c23", "tps546c23", None, "synchronous buck"),
    ("stm32l451", "stm32l451", "stm32l451_build", "MCU rail decoupling"),
    ("tps22917", "tps22917", "tps22917_build", "load switch"),
    ("lt7826", "lt7826", "lt7826_build", "buck/LDO"),
]


def _load(name, stem, module):
    """Return (spec, bound, lib_symbols). Handles catalog specs and the
    _register/_spec and spec() fixture shapes."""
    lib_symbols = None
    if module is None:
        spec = json.loads((CORPUS / name / "spec.json").read_text())
    else:
        mod = __import__(module)
        if hasattr(mod, "_register"):
            mod._register()
        spec = (mod._spec() if hasattr(mod, "_spec") else mod.spec())
        lib_symbols = getattr(mod, "LIB_SYMBOLS", None)
    recipe = library_recipe(stem)
    bound = bind_recipe(parse_spec(spec, strict=True), recipe)[0]
    return spec, recipe, bound, lib_symbols


def _quality(pcb, bound, spec, part, recipe):
    """Gold-free quality score: the considerations rules if the recipe has them,
    else the datasheet-intent rubric. Returns (label, value)."""
    if recipe.layout_considerations:
        s = score_layout_considerations(pcb, bound, parse_spec(spec, strict=True), part=part)
        return ("rule-compliance", s.placement_mean or 0.0)
    s = score_datasheet_intent(pcb, bound, parse_spec(spec, strict=True), part=part)
    return ("intent-rubric", s.placement_score or 0.0)


# --- candidate selection (SR-594) ---------------------------------------------
#
# ``placement_score`` / ``placement_mean`` are ratios in [0, 1] accumulated from
# float geometry, so two candidates routinely land on the SAME value — measured
# on tps59124, seeds 0 and 1 score bit-identically (0.7899253800031358,
# 0x1.94711972c9a58p-1). The old selector was ``if best_key is None or key >
# best_key`` over ``(krt_sort, score)``, i.e. strict-greater with first-max-wins,
# so a tie was broken by nothing but ENUMERATION ORDER. That is not a stable
# order across platforms: a last-ulp difference in the score on a different libm
# hands the build to a different seed, a different placement, and a different
# verdict — which is exactly how
# ``test_overcrowded_multirail_boards_place_short_free[tps59124]`` came to pass
# on the Linux runner and fail on the macOS one (issue SR-594) while being
# perfectly reproducible on each box alone.
#
# The fix is to make the comparison TOTAL: quantize the score so differences
# below any plausible float-noise floor collapse to a tie, then decide that tie
# on an explicit stable key (lowest seed, then the un-stripped arm) instead of on
# whichever candidate the loop happened to visit first. On Linux this reproduces
# today's answer exactly — the enumeration already ran seeds ascending — but it
# now holds by construction rather than by luck.
SCORE_TIE_DIGITS = 9


def _selection_key(krt_sort, score, seed, strip):
    """Total order over placement candidates; GREATER wins.

    ``krt_sort`` is the routability arbiter's key (0.0 on the shipped
    non-arbiter path), ``score`` the gold-free quality score, ``seed`` the RNG
    seed and ``strip`` the ``strip_unreliable_side_hints`` arm (``None`` when
    the arbiter is off).

    The two tail components are NEGATED so that "greater key wins" resolves ties
    toward the LOWEST seed and the un-stripped arm — the deterministic choice,
    independent of the order candidates are generated in.
    """
    return (krt_sort, round(float(score), SCORE_TIE_DIGITS),
            -int(seed), -int(bool(strip)))



def main():
    out = category_render_dir("pcb", "nogold-generalization")
    index = ["# Gold-free placement on the NO-GOLD parts\n",
             "Each board is placed from its datasheet recipe ONLY (no hand reference),"
             " best of "
             f"{N_SEEDS} RNG seeds by the gold-free quality score. Eyeball for placer"
             " gaps.\n"]
    rows = []
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        for name, stem, module, note in PARTS:
            try:
                spec, recipe, bound, lib = _load(name, stem, module)
                if bound.unresolved:
                    raise RuntimeError(f"unresolved: {[u.role for u in bound.unresolved]}")
                rec = json.loads((LIB / f"{stem}.json").read_text())
                best = None
                for seed in range(N_SEEDS):
                    res = build_project(spec, td / f"{name}_s{seed}", project_name=name,
                                        place_board=True, layout_recipes=[rec],
                                        extra_lib_symbols=lib, refine_seed=seed)
                    pcb = Path(res["files"]["pcb"])
                    label, val = _quality(pcb, bound, spec, name, recipe)
                    # SR-594: same total order the wiring harness uses — quantize
                    # the score so float noise cannot decide a tie, then break it
                    # on the lowest seed instead of on enumeration order.
                    key = _selection_key(0.0, val, seed, None)
                    if best is None or key > best[0]:
                        best = (key, pcb, val, seed, label)
                _key, pcb, val, seed, label = best
                png = out / f"{name}.png"
                render_pcb(pcb, png, dpi=300, crop=True)
                rows.append((name, note, label, val, seed))
                index.append(f"## {name} — {note}\n{label} = **{val:.3f}** "
                             f"(best of {N_SEEDS} seeds; seed {seed})\n\n![{name}]({png.name})\n")
                print(f"  {name:11} {label}={val:.3f} (seed {seed})  → {png}")
            except Exception as e:
                print(f"  {name:11} SKIP — {type(e).__name__}: {str(e)[:80]}")
                index.append(f"## {name} — {note}\nSKIPPED: {type(e).__name__}: {str(e)[:120]}\n")
                traceback.print_exc(file=sys.stderr)
    (out / "INDEX.md").write_text("\n".join(index))
    print(f"\n{len(rows)}/{len(PARTS)} rendered → {out}/INDEX.md")


if __name__ == "__main__":
    main()

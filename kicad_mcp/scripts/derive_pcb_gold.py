#!/usr/bin/env python
"""Derive a trustworthy PCB-placement GOLD from a hand-placed GOOD board.

Step 0 of the placement-suite contract: the reference is *measured* from a
human-judged ``good_placement.kicad_pcb``, never hand-guessed. Given a fixture
under ``tests/datasets/hand_authored_references/<name>/`` that has a hand-placed
``good_placement.kicad_pcb`` + its ``spec.json``, and a library recipe, this:

  1. binds the recipe to the spec (must be 0 unresolved),
  2. measures the GOOD board's poses into a ``GoldPlacement`` (``derive_gold``),
  3. writes ``derived_reference.json`` (the frozen gold the suite ranks against),
  4. (``--intent``) distils the per-slot direction IntentRef into
     ``silkroute/layout/authoring/recipes/library/intent/<name>.json`` so a recipe can
     name it via ``intent_ref``.

Companion to ``design/hand_authored_pcb_golds_guide_2026-06-21.md`` (read that
first — it covers the GUI hand-placement step this script does NOT do).

Usage (from the ``kicad_mcp/`` dir, with the venv python):
    .venv/bin/python scripts/derive_pcb_gold.py <name> <recipe> [--intent] \
        [--register-module test_<name>_genuine]

  <name>    fixture dir under tests/datasets/hand_authored_references/
  <recipe>  library recipe key (silkroute/layout/authoring/recipes/library/<recipe>.json)
  --intent  also distil + write the IntentRef json
  --register-module  import this tests/ module and call ._register() first
                     (needed only for parts whose footprint/symbol is vendored,
                     e.g. the genuine bq25622 WQFN-HR18 — catalog parts like the
                     mcu_decoupling_congestion QFN-32 need nothing)

Re-run after any GOOD-board edit. The committed JSON is checked by
test_placement_suite::test_derived_reference_matches_frozen, so the suite fails
loudly if the gold drifts from the board.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CORPUS = REPO / "tests/datasets/hand_authored_references"
INTENT_LIB = REPO / "../packages/silkroute-layout/src/silkroute/layout/authoring/recipes/library/intent"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("name", help="fixture dir under hand_authored_references/")
    ap.add_argument("recipe", help="library recipe key")
    ap.add_argument("--intent", action="store_true",
                    help="also distil + write the IntentRef json")
    ap.add_argument("--register-module", default=None,
                    help="tests/ module whose _register() registers footprint+symbol")
    args = ap.parse_args()

    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.recipes import bind_recipe, library_recipe
    from kicad_mcp.authoring.recipes import placement_suite as ps

    fix = CORPUS / args.name
    good = fix / "good_placement.kicad_pcb"
    specf = fix / "spec.json"
    if not good.exists():
        print(f"ERROR: {good} not found — hand-place the GOOD board first "
              f"(see design/hand_authored_pcb_golds_guide_2026-06-21.md)")
        return 2
    if not specf.exists():
        print(f"ERROR: {specf} not found")
        return 2

    if args.register_module:
        sys.path.insert(0, str(REPO / "tests"))
        mod = __import__(args.register_module)
        if hasattr(mod, "_register"):
            mod._register()
            print(f"[register] {args.register_module}._register() OK")

    spec = json.loads(specf.read_text())
    circ = parse_spec(spec, strict=True)
    bound = bind_recipe(circ, library_recipe(args.recipe))[0]
    n_un = len(getattr(bound, "unresolved", []))
    print(f"[bind] ic={bound.ic_ref} companions={len(bound.companions)} unresolved={n_un}")
    if n_un:
        print(f"ERROR: recipe does not fully bind ({n_un} unresolved): "
              f"{bound.unresolved}. Fix the spec/recipe before deriving a gold.")
        return 3

    gold = ps.derive_gold(good, bound, spec, part=args.name,
                          source=f"{args.name} hand-authored GOOD board")
    out = fix / "derived_reference.json"
    out.write_text(json.dumps(gold.to_dict(), indent=2) + "\n")
    print(f"[gold] wrote {out.relative_to(REPO)}  "
          f"(poses={len(gold.to_dict().get('poses', {}))}, "
          f"columns={len(gold.to_dict().get('columns', []))}, "
          f"chains={len(gold.to_dict().get('chains', []))})")

    if args.intent:
        from kicad_mcp.authoring.recipes.datasheet_placement import IntentRef
        ref = IntentRef.from_gold(gold, name=args.name,
                                  source=f"{args.name} — distilled from hand-authored GOOD board")
        INTENT_LIB.mkdir(parents=True, exist_ok=True)
        ip = INTENT_LIB / f"{args.name}.json"
        ip.write_text(json.dumps(ref.to_dict(), indent=2) + "\n")
        print(f"[intent] wrote {ip.relative_to(REPO)}  (slots={len(ref.slots)})")
        print(f"         add  \"intent_ref\": \"{args.name}\"  to the recipe to use it")

    print("\nNext: eyeball the board — python kicad_mcp/scripts/review_board.py "
          f"{good.relative_to(REPO)}")
    print("Then register the fixture in tests/test_placement_suite.py REFS "
          "(see the guide §5) and run the suite.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

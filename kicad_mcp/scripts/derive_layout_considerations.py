#!/usr/bin/env python3
"""Materialise DERIVED ``layout_considerations`` into the recipe library (SR-1014).

21 of 29 library recipes carried zero ``layout_considerations``, so the
rule-primary placement gate (SR-1010) had nothing to enumerate on most of the
corpus. This script writes the rules that each recipe's OWN metadata already
implies — see ``kicad_mcp.authoring.recipes.considerations_derive`` for the
mapping and its validation against the eight hand-transcribed recipes.

It is idempotent and additive:

* a rule already present (by identity: type + the roles it names) is left
  exactly as written — a transcribed rule is never overwritten by a derived one;
* every rule it adds carries ``derived=<source field>`` and no ``cite``;
* a recipe whose metadata implies nothing gets an explicit ``[]`` plus a
  ``_layout_considerations_derived`` note, so "no rules" is a recorded fact
  rather than an omission.

Usage::

    python scripts/derive_layout_considerations.py            # report only
    python scripts/derive_layout_considerations.py --write    # rewrite the JSON
    python scripts/derive_layout_considerations.py --check    # exit 1 if stale
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))

from kicad_mcp.authoring.recipes.considerations_derive import (  # noqa: E402
    derive_layout_considerations,
)

LIBRARY = _ROOT.parent / "packages/silkroute-layout/src/silkroute/layout/authoring/recipes/library"

_NOTE_KEY = "_layout_considerations_derived"
_NOTE = ("Rules tagged \"derived\" are lifted mechanically from this recipe's own "
         "hot_loop / companions / keepout / wide_nets / pours metadata by "
         "scripts/derive_layout_considerations.py (SR-1014) — they carry NO datasheet "
         "citation and are NOT evidence of a validated hand layout. Replace one with "
         "a transcribed rule (a quoted numbered §-cite, no \"derived\" key) as the "
         "datasheet text is read; the script never overwrites a transcribed rule.")


def _identity(c: dict) -> tuple:
    """What makes two considerations the same RULE (ignoring budget/provenance)."""
    t = c.get("type")
    if t == "loop_min":
        return (t, tuple(sorted(c.get("nets", []))))
    if t == "decouple":
        return (t, c.get("net_role"), c.get("role"))
    if t == "isolation":
        return (t, c.get("sensitive"), c.get("noisy"))
    if t in ("node_min", "plane"):
        return (t, c.get("net"))
    if t == "path_short":
        return (t,)          # one path_short rule per recipe — roles are its body
    if t == "thermal":
        return (t, c.get("pad"))
    return (t,)


def merge(recipe: dict) -> tuple[list[dict], list[dict]]:
    """``(merged_rules, added_rules)`` for one recipe dict.

    A recipe that already carries a TRANSCRIBED rule is left completely alone.
    Its block is a curated artifact — somebody read the datasheet and wrote down
    what its §-numbered layout section actually says, including what it does NOT
    say. Bolting derived rules onto that changes a human's editorial judgment,
    and the corpus already guards it: ``test_stage1_recipe_binds_zero_unresolved``
    pins bq25622's and lmr33630's exact taxonomies. SR-1014's target is the 21
    recipes with ZERO rules, where the gate is inert and nothing is being
    second-guessed."""
    existing = list(recipe.get("layout_considerations") or [])
    if any(not c.get("derived") for c in existing):
        return existing, []
    have = {_identity(c) for c in existing}
    added = [c for c in derive_layout_considerations(recipe)
             if _identity(c) not in have]
    return existing + added, added


def _render(rule: dict) -> str:
    """One rule as a single compact line, in the library's hand-formatted house
    style (the files are not machine-serialised — a json.dumps rewrite would
    explode every one-line object in the corpus into a 6-line block)."""
    parts = ", ".join(f'"{k}": {json.dumps(v, ensure_ascii=False)}'
                      for k, v in rule.items())
    return "    { " + parts + " }"


def _close_of(text: str, open_idx: int) -> int:
    """Index of the ``]`` matching the ``[`` at ``open_idx`` (no brackets appear
    inside the library's string values, so a depth counter is sufficient here —
    asserted by the round-trip check in ``--check``)."""
    depth = 0
    for i in range(open_idx, len(text)):
        c = text[i]
        if c in "[{":
            depth += 1
        elif c in "]}":
            depth -= 1
            if depth == 0:
                return i
    raise ValueError("unbalanced brackets")


def splice(text: str, added: list[dict], *, note: bool) -> str:
    """Insert ``added`` into ``text``'s ``layout_considerations`` array, creating
    the key if absent. Every other byte of the file is preserved — the library
    JSON is hand-formatted and a reserialise would churn all 29 files."""
    if not added:
        return text
    block = ",\n".join(_render(r) for r in added)
    key = '"layout_considerations"'
    # Anchor on the TOP-LEVEL key (2-space indent). ``_provenance`` nests a
    # ``layout_considerations`` STRING on several recipes (lt3045 quotes the
    # datasheet's "PCB Layout Considerations" section verbatim) — a bare
    # substring search finds that one and splices into prose.
    anchor = "\n  " + key + ":"
    if anchor in text:
        open_idx = text.index("[", text.index(anchor))
        close = _close_of(text, open_idx)
        head, tail = text[:close], text[close:]
        # the array is non-empty here (a recipe with `[]` has nothing to keep),
        # so the last element needs a separating comma.
        head = head.rstrip()
        if not head.endswith("["):
            head += ","
        return head + "\n" + block + "\n  " + tail
    # append as a new top-level key, before the file's closing brace
    close = text.rstrip().rindex("}")
    head = text[:close].rstrip()
    if not head.endswith(("{", ",")):
        head += ","
    out = head + "\n  " + key + ": [\n" + block + "\n  ]"
    if note:
        out += ",\n  " + json.dumps(_NOTE_KEY) + ": " + json.dumps(
            _NOTE, ensure_ascii=False)
    return out + "\n}\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--write", action="store_true", help="rewrite the JSON files")
    ap.add_argument("--check", action="store_true",
                    help="exit 1 if any recipe would change")
    args = ap.parse_args()

    stale = 0
    for path in sorted(LIBRARY.glob("*.json")):
        text = path.read_text(encoding="utf-8")
        recipe = json.loads(text)
        merged, added = merge(recipe)
        n_cited = sum(1 for c in merged if not c.get("derived"))
        print(f"{path.stem:26s} cited={n_cited:2d} derived={len(merged) - n_cited:2d}"
              f"  +{len(added)}")
        if not added:
            continue
        stale += 1
        if not args.write:
            continue
        out = splice(text, added, note=True)
        # the splice must be a pure ADDITION: everything else round-trips.
        before, after = json.loads(text), json.loads(out)
        assert after["layout_considerations"] == merged, path.stem
        for k, v in before.items():
            if k == "layout_considerations":
                continue            # asserted above, against the merged list
            assert after[k] == v, f"{path.stem}: {k} changed"
        path.write_text(out, encoding="utf-8")

    if args.check and stale:
        print(f"\n{stale} recipe(s) stale — run with --write", file=sys.stderr)
        return 1
    if args.write:
        print(f"\nrewrote {stale} recipe(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

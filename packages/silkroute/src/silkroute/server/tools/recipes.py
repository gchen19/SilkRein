"""MCP tools — datasheet layout recipes (SR-1232).

The rule-primary placement path (SR-1010) scores a board against a recipe's
``layout_considerations``; until now the only ways to GET a recipe for a new
part were to hand-write ~100 lines of JSON or to call
:mod:`kicad_mcp.authoring.recipes.recipe_extractor` from a test harness. These
two tools close that gap for an agent: read the datasheet into a draft recipe,
then persist a finished recipe into the bundled library so
``build_project(use_library_recipes=True)`` finds it.

Importing this module REGISTERS its tools on the shared ``mcp`` instance.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from silkroute.server.mcp_app import mcp


@mcp.tool()
def extract_layout_recipe(
    pdf_path: str,
    part: str,
    payload: dict | None = None,
    components: list | None = None,
    model: str | None = None,
    name: str | None = None,
) -> dict:
    """Read a datasheet PDF into a DRAFT layout recipe (SR-1232).

    Two modes, mirroring ``extract_datasheet_layout``:

    * ``payload`` given — **you** are the reader. Open the PDF yourself (the
      result's ``pages`` tells you which pages hold PIN FUNCTIONS / the
      application circuit / LAYOUT GUIDELINES), and hand back a
      ``RecipeExtraction``-shaped dict: ``part_value_regex``, ``pin_map``
      (net_role → pin NUMBER), ``companions`` (``net_role``/``role``/optional
      ``side_hint``/``max_dist_mm``/``gnd_stitch``), optional ``keepout`` /
      ``guard_ring`` / ``pours`` / ``currents``, ``figure_type``
      (``labelled`` | ``artwork`` | ``none``) and ``notes``. Hermetic — no API
      key, no network. Side hints are dropped unless ``figure_type`` is
      ``labelled`` (an unlabelled artwork cannot give trustworthy sides).
    * no ``payload`` — the VLM pass runs live on the sliced PDF and needs
      ``ANTHROPIC_API_KEY``; without it the result is ``ok: False`` with the
      reason, never an exception.

    Returns ``{ok, pages, recipe, figure_type, notes, model, tokens, error}``
    (``pages`` are 0-indexed PDF page numbers: PIN FUNCTIONS ∪ APPLICATIONS ∪
    LAYOUT, from the same heuristic the live pass slices with)
    where ``recipe`` is the draft as a JSON dict ready for
    ``build_project(layout_recipes=[recipe])`` or ``register_layout_recipe``.

    **Provenance rule:** the draft carries NO ``layout_considerations``. A
    *transcribed* rule quotes the datasheet's numbered § (its ``cite``); add
    those yourself from the layout text, or let ``register_layout_recipe``
    derive the mechanical ones (tagged ``derived=…``, empty ``cite``) from the
    companions/hot_loop/pours you declare. A derived rule is the recipe
    restating itself, not evidence the datasheet said it.
    """
    from silkroute.authoring.authoring.recipes.recipe_extractor import (
        DEFAULT_MODEL,
        extract_recipe,
        find_recipe_pages,
    )
    pdf = Path(pdf_path)
    if not pdf.exists():
        return {"ok": False, "error": f"no such PDF: {pdf}"}
    try:
        pages = find_recipe_pages(pdf)
    except Exception as e:
        pages = None
        page_err = f"{type(e).__name__}: {e}"
    else:
        page_err = None
    comps = [str(c) for c in (components or [])]
    res = extract_recipe(pdf, part, comps, name=name or part.lower(),
                         model=model or DEFAULT_MODEL, payload=payload)
    out: dict[str, Any] = {
        "ok": res.ok, "pdf_path": res.pdf_path,
        "pages": pages, "page_finder_error": page_err,
        "figure_type": res.figure_type, "notes": res.notes,
        "model": res.model if payload is None else "agent-payload",
        "tokens": {"input": res.input_tokens, "output": res.output_tokens},
        "sliced_pages": res.sliced_pages,
    }
    if res.ok and res.recipe is not None:
        out["recipe"] = _recipe_to_dict(res.recipe, name or part.lower())
        out["companions"] = len(res.recipe.companions)
        out["pin_map_entries"] = len(res.recipe.pin_map)
    else:
        out["error"] = res.error
        if payload is None and res.error and (
                "ANTHROPIC_API_KEY" in res.error or "authentication" in res.error.lower()):
            out["hint"] = ("no API key on this box — read the pages yourself and "
                           "call again with payload=")
        elif payload is None:
            out["hint"] = ("the live VLM pass failed; read the pages listed in "
                           "`pages` yourself and call again with payload=")
    return out


def _recipe_to_dict(recipe, name: str) -> dict:
    """A :class:`LayoutRecipe` back to the library's JSON shape (only the
    fields the draft can carry — the extractor never produces considerations)."""
    d: dict[str, Any] = {
        "name": recipe.name or name,
        "part_match": {"value_regex": recipe.part_match.value_regex},
        "pin_map": dict(recipe.pin_map),
        "companions": [
            {k: v for k, v in {
                "net_role": c.net_role, "role": c.role, "side": c.side,
                "max_dist_mm": c.max_dist_mm, "order": c.order,
                "gnd_stitch": c.gnd_stitch or None, "side_hint": c.side_hint,
                "between": c.between,
            }.items() if v is not None and v is not False}
            for c in recipe.companions],
    }
    if recipe.hot_loop:
        d["hot_loop"] = list(recipe.hot_loop)
    if recipe.wide_nets:
        d["wide_nets"] = [
            {k: v for k, v in {"net_role": w.net_role, "width_mm": getattr(w, "width_mm", None),
                               "inner_layer": getattr(w, "inner_layer", None),
                               "current_a": getattr(w, "current_a", None)}.items()
             if v is not None}
            for w in recipe.wide_nets]
    if recipe.keepout is not None:
        d["keepout"] = {"aggressor": recipe.keepout.aggressor,
                        "victims": list(recipe.keepout.victims)}
    if recipe.pours:
        d["pours"] = [{"net_role": p.net_role, "layers": list(getattr(p, "layers", []) or [])}
                      for p in recipe.pours]
    return d


@mcp.tool()
def register_layout_recipe(
    recipe: dict,
    name: str,
    overwrite: bool = False,
    derive: bool = True,
) -> dict:
    """Persist a layout recipe into the bundled library (SR-1232), so every later
    ``build_project(use_library_recipes=True)`` / ``place_by_rules`` finds it
    by ``part_match`` without the caller passing the dict each time.

    * validates ``recipe`` with ``LayoutRecipe.from_dict`` (schema errors come
      back as ``ok: False``);
    * ``derive=True`` appends the mechanical ``layout_considerations`` the
      recipe's own metadata implies (``hot_loop`` → ``loop_min``, decouple
      companions → ``decouple``, ``keepout`` → ``isolation``, …), each tagged
      ``derived="<field>"`` — **only when the recipe carries no transcribed
      rule**; a hand-transcribed block (any rule without ``derived``) is left
      exactly as written (the SR-1014 editorial rule);
    * writes ``silkroute/layout/authoring/recipes/library/<name>.json``; refuses an
      existing file unless ``overwrite=True``.

    Returns ``{ok, path, name, part_match, n_rules, n_transcribed, n_derived,
    selected_for_value, warnings}`` — ``n_transcribed`` counts rules with a
    §-``cite`` and no ``derived`` tag. **Provenance rule:** a transcribed rule
    must quote the datasheet's numbered layout section in ``cite``; a rule
    without one is reported (not rejected) so the library never silently gains
    "datasheet says" claims nobody read.
    """
    from silkroute.layout.authoring.recipes.considerations_derive import (
        derive_layout_considerations,
    )
    from silkroute.layout.authoring.recipes.schema import _LIBRARY_DIR, LayoutRecipe

    if not name or "/" in name or name.endswith(".json"):
        return {"ok": False, "error": "name must be a bare library stem, e.g. 'tps62130'"}
    rec = json.loads(json.dumps(recipe))          # own copy; never mutate the caller's
    try:
        parsed = LayoutRecipe.from_dict(rec)
    except Exception as e:
        return {"ok": False, "error": f"recipe does not validate: {type(e).__name__}: {e}"}
    existing = list(rec.get("layout_considerations") or [])
    transcribed = [c for c in existing if not c.get("derived")]
    warnings: list[str] = [
        f"rule {c.get('rule')} ({c.get('type')}) has no cite — a transcribed rule "
        "must quote the datasheet §"
        for c in transcribed if not str(c.get("cite", "")).strip()]
    added: list[dict] = []
    if derive and not transcribed:
        have = {json.dumps(c, sort_keys=True) for c in existing}
        added = [c for c in derive_layout_considerations(rec)
                 if json.dumps(c, sort_keys=True) not in have]
        rec["layout_considerations"] = existing + added
    elif derive and transcribed and not any(c.get("derived") for c in existing):
        warnings.append("recipe carries transcribed rules — derivation skipped "
                        "(a hand block is never second-guessed)")
    if not rec.get("layout_considerations"):
        warnings.append("recipe has no layout_considerations — place_by_rules will "
                        "refuse it; add transcribed rules or declare companions/"
                        "hot_loop so they can be derived")
    path = Path(_LIBRARY_DIR) / f"{name}.json"
    if path.exists() and not overwrite:
        return {"ok": False, "error": f"{path.name} already exists in the library — "
                "pass overwrite=True to replace it", "path": str(path)}
    rec.setdefault("name", name)
    path.write_text(json.dumps(rec, indent=2, ensure_ascii=False) + "\n")
    rules = rec.get("layout_considerations") or []
    return {
        "ok": True, "path": str(path), "name": name,
        "part_match": rec.get("part_match"),
        "n_rules": len(rules),
        "n_transcribed": sum(1 for c in rules if not c.get("derived")),
        "n_derived": sum(1 for c in rules if c.get("derived")),
        "derived_added": len(added),
        "companions": len(parsed.companions),
        "warnings": warnings,
    }

"""The datasheet layout-considerations grade, as one call (SR-1010, SR-3091).

The ``grade_layout_considerations`` MCP tool's body, and the two helpers it
uses, moved here from the server in SR-3091: the placement portfolio and the
route-feedback acceptance gate both grade with it, and as layout code they may
not import the server. The tool stays a thin wrapper over
:func:`grade_considerations`; see its docstring for what is graded.
"""
from __future__ import annotations

from pathlib import Path


def resolve_recipe(recipe):
    """Recipe arg → LayoutRecipe: bundled-library name, JSON path, or dict."""
    from . import library_recipe, load_recipe
    if isinstance(recipe, dict):
        return load_recipe(recipe)
    s = str(recipe)
    if "/" not in s and not s.endswith(".json") and not Path(s).exists():
        return library_recipe(s)
    return load_recipe(s)


def considerations_score_dict(s) -> dict:
    """A :class:`ConsiderationScore` → agent-facing dict: the summary plus the
    FULL per-rule check list (counts and full lists, not a summary — the rules
    are the point, and a miss is only actionable if the agent can see which
    rule, what was measured, and against what budget)."""
    out = s.summary()
    out["checks"] = [c.to_dict() for c in s.checks]
    out["n_applicable"] = sum(1 for c in s.checks if c.applicable)
    out["n_rules"] = len(s.checks)
    # PROVENANCE SPLIT (SR-1014). A rule is either transcribed from a numbered
    # datasheet § or DERIVED mechanically from the recipe's own metadata. Both
    # grade identically, so without this the agent cannot tell "this board
    # satisfies the datasheet" from "this board satisfies what the recipe
    # already said about itself" — the SR-1011 lesson, at corpus scale.
    out["n_derived"] = sum(1 for c in s.checks if getattr(c, "derived", ""))
    out["n_transcribed"] = out["n_rules"] - out["n_derived"]
    if out["n_rules"] and out["n_derived"] == out["n_rules"]:
        out["provenance"] = ("every rule graded here is DERIVED from the recipe's "
                             "own metadata (companions/keepout/hot_loop/pours) — "
                             "no datasheet text backs this score")
    elif out["n_derived"]:
        out["provenance"] = (f"{out['n_transcribed']} rule(s) transcribed from the "
                             f"datasheet, {out['n_derived']} derived from recipe "
                             "metadata")
    return out


def grade_considerations(
    pcb_path: str,
    spec: dict,
    recipe: str | dict,
    baseline_pcb_path: str | None = None,
) -> dict:
    """Score a board against the recipe's datasheet layout considerations.

    The body of the ``grade_layout_considerations`` MCP tool, whose docstring
    is the full description. Returns ``{ok, part, grades: [...]}`` plus
    ``comparison`` / ``beats_baseline`` when ``baseline_pcb_path`` is given.
    """
    from ..pcb_writer import parse_spec
    from . import bind_recipe, score_layout_considerations

    circuit = parse_spec(spec, strict=False)
    rec = resolve_recipe(recipe)
    bounds = bind_recipe(circuit, rec)
    if not bounds:
        return {"ok": False, "reason": "recipe matched no IC in spec"}
    part = getattr(rec, "name", "") or ""
    scores = [score_layout_considerations(pcb_path, b, circuit, part=part)
              for b in bounds]
    out: dict = {"ok": True, "part": part,
                 "grades": [considerations_score_dict(s) for s in scores]}
    if not any(s.checks for s in scores):
        out["warning"] = (f"recipe {part!r} declares no layout_considerations — "
                          "nothing was graded")
    if baseline_pcb_path:
        base = [score_layout_considerations(baseline_pcb_path, b, circuit, part=part)
                for b in bounds]
        cmp_: list = []
        for s, b in zip(scores, base, strict=True):
            sr, br = s.rule_scores(), b.rule_scores()
            cmp_.append({
                "ic": s.ic_ref,
                "mean": s.mean, "baseline_mean": b.mean,
                "placement_mean": s.placement_mean,
                "baseline_placement_mean": b.placement_mean,
                "per_rule_delta": {k: round(v - br[k], 4)
                                   for k, v in sr.items() if k in br},
                "improved": (s.placement_mean is not None
                             and b.placement_mean is not None
                             and s.placement_mean > b.placement_mean),
            })
        out["comparison"] = cmp_
        out["beats_baseline"] = all(c["improved"] for c in cmp_)
    return out

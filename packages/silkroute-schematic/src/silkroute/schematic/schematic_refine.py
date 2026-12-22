"""Steerable region refinement of an emitted ``.kicad_sch`` (Phase R3).

R0 (``schematic_inspect``) gave agents a read-only legibility surface
(``score_schematic`` / ``describe_schematic_region``). R3 closes the loop with a
*write* primitive: ``refine_region(sch, bbox)`` re-orients the net labels and power
glyphs whose anchors fall inside a named rectangle to lower the honest legibility
cost, and returns a before/after score delta. It is the operator's "this section is
crowded — clean it up" lever, scoped so the rest of the sheet is held fixed.

Why rotation only (for now): a net label's anchor must stay on its wire and a power
glyph's origin must stay on its pin — moving either freely would break connectivity
(the stub wire wouldn't follow). ROTATION re-orients the glyph/text around the fixed
anchor, so it is connectivity-preserving on ANY ``.kicad_sch`` (including a
hand-edited one), which is exactly the safety property a steerable edit needs. Glyph
POSITION moves (with the stub wire following) are a documented follow-up.

Mechanism: parse the file with ``sexpdata`` (round-trips — verified score-identical),
mutate the ``(at x y rot)`` angle of in-region label/power nodes in place, and gate
each change on a real serialize→``build_pool_from_sch``→score (lethal/HARD held, SOFT
count not risen, honest ``area_weighted_legibility_cost`` strictly drops). Greedy
best-candidate descent to convergence; reverts every non-improving trial. So it
strictly lowers the honest cost in-region or no-ops, and never regresses the floor.
"""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Optional

import sexpdata
from silkroute.core.sexpr import tag_of

from .authoring.sch.boundary_score import Kind, score_pool
from .authoring.sch.incremental_score import IncrementalScorer
from .authoring.sch.obstacle_pool_parser import build_pool_from_sch
from .authoring.sch_gd.layer0_invariants.legibility import (
    area_weighted_legibility_cost,
)

_BBox = tuple[float, float, float, float]
_ROTS = (0.0, 90.0, 180.0, 270.0)
_EPS = 1e-6

# Node head → pool obstacle Kind, for mapping a region target to its scored glyph.
_NODE_KIND = {
    "label": Kind.LABEL,
    "global_label": Kind.GLOBAL_LABEL,
    "hierarchical_label": Kind.HIER_LABEL,
    "power_symbol": Kind.POWER_SYMBOL,
}


def _sym_value(node) -> Optional[str]:
    return node.value() if isinstance(node, sexpdata.Symbol) else None


def _at_node(node: list) -> Optional[list]:
    """The ``(at x y [rot])`` child of a label/symbol node, or None."""
    for child in node:
        if isinstance(child, list) and tag_of(child) == "at":
            return child
    return None


def _lib_id_of(symbol_node: list) -> Optional[str]:
    lib = None
    for child in symbol_node:
        if isinstance(child, list) and tag_of(child) == "lib_id" and len(child) >= 2:
            lib = child[1]
            break
    if isinstance(lib, sexpdata.Symbol):
        return lib.value()
    return lib if isinstance(lib, str) else None


def _label_text(label_node: list) -> str:
    # (label "NET" (at ...) ...) — the text is the first non-symbol atom.
    for child in label_node[1:]:
        if isinstance(child, (str,)):
            return child
        if isinstance(child, sexpdata.Symbol):
            return child.value()
        if not isinstance(child, list):
            return str(child)
    return "?"


def _collect_targets(tree: list, rect: _BBox) -> list[dict]:
    """In-region rotatable elements: net labels + power-symbol glyphs.

    Returns dicts ``{at_node, kind, name, anchor}`` referencing the LIVE ``at``
    node in ``tree`` (mutating ``at_node[3]`` rotates the element on dump)."""
    targets: list[dict] = []

    def walk(node):
        if not isinstance(node, list):
            return
        t = tag_of(node)
        if t in ("label", "global_label", "hierarchical_label"):
            at = _at_node(node)
            if at is not None and len(at) >= 3:
                x, y = float(at[1]), float(at[2])
                if rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]:
                    targets.append({"at": at, "kind": t, "name": _label_text(node),
                                    "anchor": (x, y)})
        elif t == "symbol":
            lib = _lib_id_of(node)
            if lib and lib.startswith("power:") and lib != "power:PWR_FLAG":
                at = _at_node(node)
                if at is not None and len(at) >= 3:
                    x, y = float(at[1]), float(at[2])
                    if rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]:
                        targets.append({"at": at, "kind": "power_symbol",
                                        "name": lib.split(":", 1)[1], "anchor": (x, y)})
        for child in node:
            if isinstance(child, list):
                walk(child)

    walk(tree)
    return targets


def _set_rotation(at: list, rot: float) -> None:
    """Set the angle element of an ``(at x y [rot])`` node (append if absent).

    Written as an INT (angles are always 0/90/180/270) to match the serializer's
    convention and so the evaluate set/restore can't gratuitously float-ify an
    untouched node's angle — keeping the fast and slow oracle paths byte-identical."""
    angle = int(round(rot))
    if len(at) >= 4:
        at[3] = angle
    else:
        at.append(angle)


def _get_rotation(at: list) -> float:
    return float(at[3]) if len(at) >= 4 else 0.0


def _score_tree(tree: list) -> tuple[tuple, float]:
    """Dump → parse → score the current tree. Returns (lex_tuple, honest cost)."""
    text = sexpdata.dumps(tree)
    with tempfile.NamedTemporaryFile("w", suffix=".kicad_sch", delete=False) as fh:
        fh.write(text)
        path = fh.name
    try:
        # SR-1290: this is score_pool, so the score_schematic default flip does
        # not reach it — set the flag here or the refine descent keeps
        # optimizing against pin-name keepouts nothing draws.
        pool = build_pool_from_sch(path, drop_hidden_pin_names=True)
        # SR-1534-SR-1536: the same frame the fast path scores (see IncrementalScorer).
        sc = score_pool(pool, detect_net_merge=True, detect_overlay_short=True,
                        detect_ink_overlaps=True)
        cost = area_weighted_legibility_cost(sc, pool)
        return sc.lex_tuple(), cost.total
    finally:
        Path(path).unlink(missing_ok=True)


def _greedy(targets, base_lex, base_cost, *, cur_rot, evaluate, commit, max_iters):
    """Shared greedy honest-cost descent over per-target rotation. The scoring
    oracle is injected (``evaluate``/``commit``/``cur_rot``) so the fast
    incremental path and the slow dump-reparse fallback share identical decision
    logic — gate: lethal/HARD held vs base, SOFT not risen vs current, cost
    strictly drops. Returns ``(cur_lex, cur_cost, moves)``."""
    cur_lex, cur_cost = base_lex, base_cost
    moves: list[dict] = []
    for _ in range(max_iters):
        improved = False
        for tgt in targets:
            orig_rot = cur_rot(tgt)
            best = None  # (rot, lex, cost)
            for rot in _ROTS:
                if abs(rot - orig_rot) < _EPS:
                    continue
                ev = evaluate(tgt, rot)
                if ev is None:
                    continue
                lex1, cost1 = ev
                if (lex1[0] <= base_lex[0] and lex1[1] <= base_lex[1]
                        and lex1[2] <= cur_lex[2] and cost1 < cur_cost - _EPS
                        and (best is None or cost1 < best[2] - _EPS)):
                    best = (rot, lex1, cost1)
            if best is not None:
                commit(tgt, best[0])
                cur_lex, cur_cost = best[1], best[2]
                improved = True
                moves.append({
                    "kind": tgt["kind"], "name": tgt["name"],
                    "anchor": [round(tgt["anchor"][0], 3), round(tgt["anchor"][1], 3)],
                    "rotation": f"{orig_rot:g}->{best[0]:g}",
                    "cost_after": round(cur_cost, 3),
                })
        if not improved:
            break
    return cur_lex, cur_cost, moves


def _try_attach_obstacles(targets, pool) -> bool:
    """Map each region target 1:1 to its pool obstacle (by kind + anchor) and
    attach it as ``tgt['_ob']``. Returns True iff EVERY target mapped to an
    obstacle carrying a ``bbox_at_rotation`` table (the precondition for the exact
    incremental fast path); False → caller uses the slow dump-reparse path."""
    by_key: dict = {}
    for ob in pool.iter_obstacles():
        if ob.kind in _NODE_KIND.values() and getattr(ob, "bbox_at_rotation", None):
            by_key.setdefault(
                (ob.kind, round(ob.anchor[0], 2), round(ob.anchor[1], 2)), ob)
    for tgt in targets:
        kind = _NODE_KIND.get(tgt["kind"])
        ob = by_key.get((kind, round(tgt["anchor"][0], 2), round(tgt["anchor"][1], 2)))
        if ob is None:
            return False
        tgt["_ob"] = ob
    return True


def refine_region(
    sch_path: str,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    *,
    out_path: Optional[str] = None,
    apply: bool = True,
    max_iters: int = 8,
) -> dict:
    """Re-orient in-region net labels + power glyphs to lower the honest cost.

    ``(x0,y0)``–``(x1,y1)`` is the region rect in schematic mm (order-insensitive).
    Greedy honest-cost descent over rotation of each in-region label/power glyph,
    gated lethal/HARD-held + SOFT-not-rising + cost-strictly-drops. With ``apply``
    (default) the refined sheet is written to ``out_path`` (or back to ``sch_path``)
    only if at least one move was accepted; with ``apply=False`` nothing is written
    (preview). Returns ``{ok, before, after, delta_cost, n_moves, moves, region}``
    or ``{ok: False, error}``.

    Not kept by a rebuild: ``build_project``'s lock holds part positions only, so
    the next emit of the sheet draws these labels / glyphs again and undoes the
    rotations; that build names them in ``drawn_edits`` (:mod:`.authoring.drawn_edits`).
    """
    p = Path(sch_path)
    if not p.is_file():
        return {"ok": False, "error": f"schematic not found: {sch_path}"}
    rect: _BBox = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
    try:
        tree = sexpdata.loads(p.read_text())
    except Exception as e:  # noqa: BLE001 — surface parse failure to the agent
        return {"ok": False, "error": f"parse failed: {type(e).__name__}: {e}"}

    targets = _collect_targets(tree, rect)

    # Fast path: build the pool + an IncrementalScorer ONCE, evaluate each
    # candidate rotation in O(N) (a single obstacle's bbox change) instead of a
    # full dump→reparse→score (~18 ms) per candidate. Behaviour-preserving — the
    # incremental score is byte-identical to the full score (test_incremental_score)
    # so the greedy makes identical decisions. Falls back to the slow dump-reparse
    # oracle if the pool can't be built or any target can't be mapped to a glyph.
    cur_lex = cur_cost = None
    moves: list[dict] = []
    if targets:
        fast_pool = None
        try:
            # SR-1290: SAME pool the report's `after` lex is compared against —
            # `refine_region` re-scores through `score_schematic`, whose default
            # now drops hidden pin names, so a bare pool here makes
            # `rep["after"]["lex"]` and the rescore describe different sheets
            # (measured: SOFT 10 vs 8 on the CI fixture).
            fast_pool = build_pool_from_sch(p, drop_hidden_pin_names=True)
            if not _try_attach_obstacles(targets, fast_pool):
                fast_pool = None
        except Exception:
            fast_pool = None

        if fast_pool is not None:
            # SR-1534-SR-1536: the MCP refine gate prices overlay shorts and ink
            # (the production score_schematic defaults), so a rotation that
            # parks a glyph on a foreign wire is refused, not written.
            scorer = IncrementalScorer(fast_pool, detect_net_merge=True,
                                       detect_overlay_short=True,
                                       detect_ink_overlaps=True)
            base_lex, base_cost = scorer.current()

            def _cur_rot(tgt):
                return float(int(tgt["_ob"].rotation_deg))

            def _eval(tgt, rot):
                ob = tgt["_ob"]
                nb = ob.bbox_at_rotation.get(int(rot))
                if nb is None:
                    return None
                return scorer.score_with_bbox(ob.uuid, tuple(nb))

            def _commit(tgt, rot):
                ob = tgt["_ob"]
                nb = tuple(ob.bbox_at_rotation[int(rot)])
                object.__setattr__(ob, "bbox", nb)
                object.__setattr__(ob, "rotation_deg", int(rot))
                scorer.rebuild()
                _set_rotation(tgt["at"], rot)

            cur_lex, cur_cost, moves = _greedy(
                targets, base_lex, base_cost,
                cur_rot=_cur_rot, evaluate=_eval, commit=_commit, max_iters=max_iters)
        else:
            base_lex, base_cost = _score_tree(tree)

            def _eval_slow(tgt, rot):
                at = tgt["at"]
                orig = _get_rotation(at)
                _set_rotation(at, rot)
                try:
                    return _score_tree(tree)
                finally:
                    _set_rotation(at, orig)

            cur_lex, cur_cost, moves = _greedy(
                targets, base_lex, base_cost,
                cur_rot=lambda t: _get_rotation(t["at"]),
                evaluate=_eval_slow,
                commit=lambda t, rot: _set_rotation(t["at"], rot),
                max_iters=max_iters)
    else:
        base_lex, base_cost = _score_tree(tree)
        cur_lex, cur_cost = base_lex, base_cost

    written = None
    if apply and moves:
        dest = Path(out_path) if out_path else p
        dest.write_text(sexpdata.dumps(tree))
        written = str(dest)

    return {
        "ok": True,
        "sch_path": str(p),
        "region": list(rect),
        "targets_in_region": len(targets),
        "n_moves": len(moves),
        "moves": moves,
        "before": {"lex": list(base_lex), "cost": round(base_cost, 3)},
        "after": {"lex": list(cur_lex), "cost": round(cur_cost, 3)},
        "delta_cost": round(base_cost - cur_cost, 3),
        "written": written,
    }

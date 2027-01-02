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

**A supply or ground symbol is turned only for a finding (#1167).** Down for ground and up
for a supply is how a reader knows them, so a lower cost alone does not turn one: a LETHAL,
HARD or SOFT finding has to go away with the turn. To turn one back to that pose, a cosmetic
finding is reason enough. The visible name of a turned symbol goes with it, past the end of
the glyph and level: KiCad draws a field at its own angle plus the symbol's, so an angle
written alone would leave the name behind, on its side. The score of a turn is that of the
sheet with the name there. A mirrored symbol is left as it is: the box model does not know
which way it points.

**Two lenses are held (#1304).** The cost and the gate above are those of the production
lens of ``schematic_inspect``. That lens does not see a label drawn along its own wire or a
supply arrow drawn back over its pin, which the eyeball lens has as HARD, so the turn that
wins is also scored in the eyeball lens, on the sheet as it would be written. One that adds
a LETHAL or a HARD finding there is passed over for the next best of the same symbol.

Mechanism: parse the file with ``sexpdata`` (round-trips — verified score-identical),
mutate the ``(at x y rot)`` angle of in-region label/power nodes in place, and gate
each change on a real serialize→``build_pool_from_sch``→score (lethal/HARD held in both
lenses, SOFT count not risen, honest ``area_weighted_legibility_cost`` strictly drops). Greedy
best-candidate descent to convergence; reverts every non-improving trial. So it
strictly lowers the honest cost in-region or no-ops, and adds no LETHAL or HARD finding.
"""
from __future__ import annotations

import copy
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

import sexpdata
from silkrein.core.sexpr import tag_of

from .authoring.sch.boundary_score import Kind, score_pool
from .authoring.sch.incremental_score import IncrementalScorer
from .authoring.sch.label_geometry import (
    POWER_VALUE_OFFSET_MM,
    bboxes_for_power_symbol_rotations,
    power_value_text_anchor,
)
from .authoring.sch.netclass_flags import _hidden
from .authoring.sch.obstacle_pool_parser import build_pool_from_sch
from .authoring.sch.obstacle_pool_parser_register import _boxes_with_name_across
from .authoring.sch.plain_crossing import drawn_by_rule
from .authoring.sch.text_layout import CHAR_WIDTH_RATIO
from .authoring.sch_gd.layer0_invariants.legibility import (
    area_weighted_legibility_cost,
)
from .schematic_inspect import score_schematic_report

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


def _child(node: list, tag: str) -> list | None:
    return next((c for c in node if isinstance(c, list) and tag_of(c) == tag), None)


def _at_node(node: list) -> Optional[list]:
    """The ``(at x y [rot])`` child of a label/symbol node, or None."""
    return _child(node, "at")


def _drawn_value(symbol_node: list) -> list | None:
    """The Value property of a power symbol when KiCad draws it, else None."""
    for c in symbol_node:
        if (isinstance(c, list) and tag_of(c) == "property" and len(c) >= 3 and c[1] == "Value"
                and isinstance(c[2], str)):
            return c if _at_node(c) is not None and not _hidden(c) else None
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

    Returns dicts ``{at, kind, name, anchor}`` referencing the LIVE ``at`` node in
    ``tree`` (:func:`_turn` rotates the element on dump). A power symbol also has
    ``lib_id``, ``node``, ``mirrored`` and, when its name is drawn, ``value``."""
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
                                        "name": lib.split(":", 1)[1], "anchor": (x, y),
                                        "lib_id": lib, "node": node,
                                        "mirrored": _child(node, "mirror") is not None,
                                        "value": (value := _drawn_value(node)),
                                        "first": (int(_get_rotation(at)) % 360,
                                                  copy.deepcopy(value))})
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


def _name_pose(tgt: dict, rot: int) -> list:
    """``[x, y, angle]`` that draws the name of a power symbol at ``rot`` level and past the
    end of the glyph, as far from it as the emitter puts it (``power_value_text_anchor``).
    Beside a lying glyph that is measured to the near end of the text, not to its middle."""
    text, effects = tgt["value"][2], _child(tgt["value"], "effects")
    size = _child(_child(effects or [], "font") or [], "size")
    height = float(size[2]) if size is not None and len(size) >= 3 else 1.27
    lying = rot % 180 == 90
    reach = POWER_VALUE_OFFSET_MM
    if lying:
        reach += (len(text) * CHAR_WIDTH_RATIO - 1.0) * height / 2.0
    x, y = power_value_text_anchor(text, tgt["anchor"], rot, lib_id=tgt["lib_id"],
                                   offset_mm=reach)
    return [round(x, 4), round(y, 4), 90 if lying else 0]


def _turn(tgt: dict, rot: float) -> None:
    """Set the angle of a target in the tree, and take the drawn name of a power symbol along.
    The angle the file came with brings the name back to where the file had it."""
    _set_rotation(tgt["at"], rot)
    value = tgt.get("value")
    if value is None:
        return
    first_rot, first_value = tgt["first"]
    value[:] = copy.deepcopy(first_value)
    if int(rot) % 360 == first_rot:
        return
    _at_node(value)[1:] = _name_pose(tgt, int(rot))
    effects = _child(value, "effects")
    if effects is not None:                       # the emitter centres the name on its anchor
        effects[:] = [c for c in effects if tag_of(c) != "justify"]


def _boxes_by_angle(tgt: dict, ob) -> dict:
    """The box of a target at each angle, as the parser will read the file :func:`_turn`
    writes. The pool's own table is for a symbol that leaves its name behind."""
    if tgt.get("value") is None:
        return ob.bbox_at_rotation
    here, boxes = int(_get_rotation(tgt["at"])), {}
    text = tgt["value"][2]
    for rot in map(int, _ROTS):
        if rot == here % 360:
            boxes[rot] = ob.bbox_at_rotation[rot]
            continue
        _turn(tgt, rot)
        table = (_boxes_with_name_across(tgt["node"], text, tgt["anchor"], tgt["lib_id"])
                 or bboxes_for_power_symbol_rotations(text, tgt["anchor"], lib_id=tgt["lib_id"]))
        boxes[rot] = table[rot]
    _turn(tgt, here)
    return boxes


@contextmanager
def _dumped(tree: list):
    """The path of a file with the current tree, for the scorers, which read files."""
    text = sexpdata.dumps(tree)
    with tempfile.NamedTemporaryFile("w", suffix=".kicad_sch", delete=False) as fh:
        fh.write(text)
        path = fh.name
    try:
        yield path
    finally:
        Path(path).unlink(missing_ok=True)


def _score_tree(tree: list) -> tuple[tuple, float]:
    """Dump → parse → score the current tree. Returns (lex_tuple, honest cost)."""
    with _dumped(tree) as path:
        # SR-1290: this is score_pool, so the score_schematic default flip does
        # not reach it — set the flag here or the refine descent keeps
        # optimizing against pin-name keepouts nothing draws.
        pool = build_pool_from_sch(path, drop_hidden_pin_names=True)
        # SR-1534-SR-1536: the same frame the fast path scores (see IncrementalScorer).
        sc = score_pool(pool, detect_net_merge=True, detect_overlay_short=True,
                        detect_ink_overlaps=True)
        cost = area_weighted_legibility_cost(sc, pool)
        return sc.lex_tuple(), cost.total


class _EyeballLens:
    """The LETHAL and HARD findings of the tree in the eyeball lens (#1304), as ``verify``
    counts them. ``lex`` is that of the tree as it stands, ``holds`` asks for one turn more."""

    def __init__(self, tree: list, by_rule: bool) -> None:
        self._tree, self._by_rule = tree, by_rule
        self.lex = self._score()

    def _score(self) -> list[int]:
        with _dumped(self._tree) as path:
            got = score_schematic_report(path, lens="eyeball", resolve_item_names=False,
                                         composition=False, by_rule=self._by_rule)
        if not got["ok"]:
            raise _EyeballUnreadError(got["error"])
        return got["lex"]

    def holds(self, tgt: dict, rot: float) -> bool:
        """Whether neither tier rises with ``tgt`` at ``rot``; ``lex`` then moves on to it,
        as the caller commits that turn."""
        here = _get_rotation(tgt["at"])
        _turn(tgt, rot)
        try:
            lex = self._score()
        finally:
            _turn(tgt, here)
        held = lex[0] <= self.lex[0] and lex[1] <= self.lex[1]
        if held:
            self.lex = lex
        return held


class _EyeballUnreadError(Exception):
    """The eyeball lens could not score the sheet, so nothing says that a turn holds it."""


def _worth_turning(rot: float, lex: tuple, cur_lex: tuple) -> bool:
    """Whether a finding goes away that is worth turning a power symbol to ``rot`` for
    (#1167). At 0 ground points down and a supply up."""
    tiers = 4 if rot == 0 else 3
    return tuple(lex[:tiers]) < tuple(cur_lex[:tiers])


def _greedy(targets, base_lex, base_cost, *, cur_rot, evaluate, commit, holds, max_iters):
    """Shared greedy honest-cost descent over per-target rotation. The scoring
    oracle is injected (``evaluate``/``commit``/``cur_rot``) so the fast
    incremental path and the slow dump-reparse fallback share identical decision
    logic — gate: lethal/HARD/SOFT not risen vs current, cost strictly drops; a
    power symbol also needs a finding to go away (#1167). ``holds(tgt, rot)`` is the
    eyeball lens's say (#1304), asked of the cheapest turn first.
    Returns ``(cur_lex, cur_cost, moves)``."""
    cur_lex, cur_cost = base_lex, base_cost
    moves: list[dict] = []
    for _ in range(max_iters):
        improved = False
        for tgt in targets:
            power = tgt["kind"] == "power_symbol"
            if power and tgt["mirrored"]:
                continue
            orig_rot = cur_rot(tgt)
            better = []  # (rounded cost, rot, lex, cost)
            for rot in _ROTS:
                if abs(rot - orig_rot) < _EPS:
                    continue
                ev = evaluate(tgt, rot)
                if ev is None:
                    continue
                lex1, cost1 = ev
                if power and not _worth_turning(rot, lex1, cur_lex):
                    continue
                if (all(new <= old for new, old in zip(lex1[:3], cur_lex[:3], strict=True))
                        and cost1 < cur_cost - _EPS):
                    better.append((round(cost1, 6), rot, lex1, cost1))
            best = next((b for b in sorted(better, key=lambda b: b[:2]) if holds(tgt, b[1])),
                        None)
            if best is not None:
                _rounded, turned, cur_lex, cur_cost = best
                commit(tgt, turned)
                improved = True
                moves.append({
                    "kind": tgt["kind"], "name": tgt["name"],
                    "anchor": [round(tgt["anchor"][0], 3), round(tgt["anchor"][1], 3)],
                    "rotation": f"{orig_rot:g}->{turned:g}",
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
        tgt["_boxes"] = _boxes_by_angle(tgt, ob)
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
    gated lethal/HARD-held (in the production AND the eyeball lens) + SOFT-not-rising +
    cost-strictly-drops; a power symbol is
    turned only when a finding goes away with it (LETHAL / HARD / SOFT, or cosmetic when
    it then points down as ground or up as a supply), and its drawn name goes along,
    level. With ``apply`` (default) the refined sheet is written to ``out_path`` (or back
    to ``sch_path``)
    only if at least one move was accepted; with ``apply=False`` nothing is written
    (preview). Returns ``{ok, before, after, delta_cost, n_moves, moves, region}``
    or ``{ok: False, error}``; ``before`` / ``after`` have ``lex`` and ``cost`` in the
    production lens and ``eyeball_lex`` in the other.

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
    try:
        eyeball = _EyeballLens(tree, drawn_by_rule(p))
        eyeball_before = eyeball.lex
        found = _descend(p, tree, targets, eyeball, max_iters)
    except _EyeballUnreadError as e:
        return {"ok": False, "error": f"the eyeball lens could not score the sheet: {e}"}
    base_lex, base_cost, cur_lex, cur_cost, moves = found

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
        "before": {"lex": list(base_lex), "cost": round(base_cost, 3),
                   "eyeball_lex": eyeball_before},
        "after": {"lex": list(cur_lex), "cost": round(cur_cost, 3),
                  "eyeball_lex": eyeball.lex},
        "delta_cost": round(base_cost - cur_cost, 3),
        "written": written,
    }


def _descend(p: Path, tree: list, targets: list[dict], eyeball: _EyeballLens,
             max_iters: int) -> tuple:
    """Turn the targets in ``tree`` while it pays. Returns ``(lex before, cost before,
    lex after, cost after, moves)``, production lens."""
    # Fast path: build the pool + an IncrementalScorer ONCE, evaluate each
    # candidate rotation in O(N) (a single obstacle's bbox change) instead of a
    # full dump→reparse→score (~18 ms) per candidate. Behaviour-preserving — the
    # incremental score is byte-identical to the full score (test_incremental_score)
    # so the greedy makes identical decisions. Falls back to the slow dump-reparse
    # oracle if the pool can't be built or any target can't be mapped to a glyph.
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
                nb = tgt["_boxes"].get(int(rot))
                if nb is None:
                    return None
                return scorer.score_with_bbox(ob.uuid, tuple(nb))

            def _commit(tgt, rot):
                ob = tgt["_ob"]
                nb = tuple(tgt["_boxes"][int(rot)])
                object.__setattr__(ob, "bbox", nb)
                object.__setattr__(ob, "rotation_deg", int(rot))
                scorer.rebuild()
                _turn(tgt, rot)

            cur_lex, cur_cost, moves = _greedy(
                targets, base_lex, base_cost,
                cur_rot=_cur_rot, evaluate=_eval, commit=_commit,
                holds=eyeball.holds, max_iters=max_iters)
        else:
            base_lex, base_cost = _score_tree(tree)

            def _eval_slow(tgt, rot):
                orig = _get_rotation(tgt["at"])
                _turn(tgt, rot)
                try:
                    return _score_tree(tree)
                finally:
                    _turn(tgt, orig)

            cur_lex, cur_cost, moves = _greedy(
                targets, base_lex, base_cost,
                cur_rot=lambda t: _get_rotation(t["at"]),
                evaluate=_eval_slow,
                commit=_turn,
                holds=eyeball.holds,
                max_iters=max_iters)
    else:
        base_lex, base_cost = _score_tree(tree)
        cur_lex, cur_cost = base_lex, base_cost

    return base_lex, base_cost, cur_lex, cur_cost, moves

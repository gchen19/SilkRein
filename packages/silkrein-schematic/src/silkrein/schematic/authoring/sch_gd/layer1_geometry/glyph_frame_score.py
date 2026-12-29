"""The power-glyph descent's score, computed in the parts its gate reads (#910).

``refine_power_glyphs`` scores the whole sheet once per move tried, in up to three
detector passes, and most moves are refused by what the first pass says. Two savings,
neither of which changes an answer:

* **Lazy parts.** A :class:`Frame` is one pose of the sheet. Its ``safety`` (guard lex,
  objective counters, lethal identities), ``pierce``, ``cost`` and ``crossing`` are each
  computed when first read, so the gate stops paying at the first part that refuses.
* **Reuse.** A pose met again returns the same frame (the last sweep of a descent, which
  accepts nothing, repeats the poses of the one before it). A new pose rebuilds only the
  symbols, wires and labels that moved (``PartRegistryCache``) and takes the connectivity
  and the overlapping box pairs from the last frame (``ScoreCache``): the memos the
  legibility descent has used since SR-3044, with their own shadow checks.

The caller still charges its work bound for every move it tries, a repeated one
included, so where a bounded descent stops does not depend on what was remembered.

``KICAD_MCP_GLYPH_FRAME_SHADOW=1`` recomputes every part without any reuse and asserts
that both agree.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

from ...sch import obstacle_pool_from_geometry as _pool_builder
from ...sch.boundary_score import score_pool
from ...sch.overlap_index import overlap_pairs
from ...sch.score_cache import ScoreCache
from ..layer0_invariants.legibility import area_weighted_legibility_cost
from . import flag_riders as _riders
from .refine_input_memo import score_input_key

PIERCE_KIND = "wire_through_own_power_body"
STACK_KIND = "inter_net_power_symbol_overlap"
BODY_KIND = "power_glyph_on_body"  # SR-325 — power glyph on a FOREIGN body

#: Poses remembered at once. :meth:`GlyphScorer.forget` empties the memo after an
#: accepted move, so it holds one sweep at most; this bounds a very large sheet's.
MAX_FRAMES = 2048

_SAFETY = {"detect_net_merge": True, "detect_wire_over_pin_stub": True,
           "detect_wire_body_lethal": True, "detect_overlay_short": True,
           "detect_annotation_stack": True}
_PARTS = ("safety", "pierce", "cost", "crossing")


@dataclass(frozen=True)
class Modes:
    """Which safety objectives the descent runs with (``refine_power_glyphs``)."""
    pierce: bool = False
    stack: bool = False
    body: bool = False

    def __bool__(self) -> bool:
        return self.pierce or self.stack or self.body


def _count(score, kind: str) -> int:
    return sum(1 for v in score.all() if v.kind.value == kind)


def safety_of(score, modes: Modes) -> tuple:
    """``(lex, stack, body, ids)`` of a safety-detector score.

    KIND-HONEST gate (measured on four_sided_chip): the stack / body kinds are
    themselves LETHAL under ``detect_overlay_short``, so a count-level lethal gate lets
    the descent TRADE one for a DIFFERENT lethal (wire_through_foreign_pin) at zero net
    count. The objective's OWN lethal kinds are subtracted from the lex — the gate then
    reads "no OTHER lethal may rise". (Pierce needs no such exclusion:
    ``detect_glyph_pierce`` is not in the safety set.)

    ``ids`` is the IDENTITY set of the other lethals (four_sided's second trap): the
    in-memory baseline can carry a lethal that serialize's ``relocate_crossing_stubs``
    fixes at emit time, so a pure count gate (1 <= 1) lets a candidate swap it for a
    lethal serialize can't fix."""
    own = {k for k, on in ((STACK_KIND, modes.stack), (BODY_KIND, modes.body)) if on}
    lex = score.lex_tuple()
    ids = frozenset()
    if own:
        lex = (lex[0] - sum(1 for v in score.lethal if v.kind.value in own), *lex[1:])
        ids = frozenset((v.kind.value, v.items) for v in score.lethal
                        if v.kind.value not in own)
    return (lex, _count(score, STACK_KIND) if modes.stack else 0,
            _count(score, BODY_KIND) if modes.body else 0, ids)


class Frame:
    """One pose of the sheet, scored part by part. Read a part only while the geometry
    still stands in that pose: a part not read yet is computed from it."""

    __slots__ = ("_known", "_pool", "_scorer")

    def __init__(self, scorer: GlyphScorer):
        self._scorer, self._known, self._pool = scorer, {}, None

    def _part(self, name: str):
        if name not in self._known:
            if self._pool is None:
                self._pool = self._scorer.build_pool()
            self._known[name] = self._scorer.compute(name, self._pool, self._known)
        return self._known[name]

    def release(self) -> None:
        """Drop the pool: what is known stays, and a part asked later rebuilds it."""
        self._pool = None
        self._known.pop("_base", None)

    @property
    def lex(self) -> tuple:
        return self._part("safety")[0]

    @property
    def stack(self) -> int:
        return self._part("safety")[1]

    @property
    def body(self) -> int:
        return self._part("safety")[2]

    @property
    def ids(self) -> frozenset:
        return self._part("safety")[3]

    @property
    def pierce(self) -> int:
        return self._part("pierce")

    @property
    def obj(self) -> tuple:
        """The objective vector ``(stack, pierce, body)``."""
        return self.stack, self.pierce, self.body

    @property
    def cost(self) -> float:
        """The honest cost, always off the base detector set, whatever the modes."""
        return self._part("cost")

    @property
    def crossing(self) -> float:
        """SR-2505's charge for plain labels drawn across a foreign wire."""
        return self._part("crossing")


class GlyphScorer:
    """The frames of one descent over ``geometry``."""

    def __init__(self, geometry, parts, catalog, *, driven_power_nets, weights,
                 modes: Modes, crossing_cost):
        self._geometry, self._parts, self._catalog = geometry, parts, catalog
        self._driven, self._weights, self._modes = driven_power_nets, weights, modes
        self._crossing_cost = crossing_cost
        self._part_cache, self._score_cache = _pool_builder.PartRegistryCache(), ScoreCache()
        self._frames: dict = {}
        self._last: Frame | None = None
        self._shadow = os.environ.get("KICAD_MCP_GLYPH_FRAME_SHADOW", "0") not in ("", "0")
        self.repeats = 0

    def frame(self) -> Frame:
        """The frame of the geometry as it stands. The one before it gives up its pool."""
        if self._last is not None:
            self._last.release()
        key = score_input_key(self._geometry, self._parts)
        try:
            seen = self._frames.get(key)
        except TypeError:              # a caller's point is a list: no key, no memo
            key, seen = None, None
        if seen is not None:
            self.repeats += 1
        else:
            seen = Frame(self)
            if key is not None:
                if len(self._frames) >= MAX_FRAMES:
                    self._frames.clear()
                self._frames[key] = seen
        self._last = seen
        return seen

    def forget(self) -> None:
        """An accepted move: every pose remembered differs from the new one in two
        places, so (bar the way back) none is met again."""
        self._frames.clear()

    def build_pool(self, *, reuse: bool = True):
        """The production honest pool (labels + PIN_TEXT + power glyphs) for the CURRENT
        geometry, built in memory: the obstacle set of serialize → build_pool_from_sch,
        without the text round-trip.

        SIDE-EFFECT-FREE: the build runs ``_joint_relocate_boxed_ics``, which MUTATES
        power symbols in place. The candidate loops restore only the ONE glyph under
        trial, so without the snapshot those relocations accumulate and the geometry
        DRIFTS — on four_sided_chip the drift silently grew a HARD the gate never
        accepted. The pool keeps the relocated state (correct); the geometry does not."""
        snap = _riders.snap_glyphs(self._geometry)
        try:
            return _pool_builder.build_pool_from_geometry(
                self._geometry, self._parts, self._catalog,
                driven_power_nets=self._driven,
                part_cache=self._part_cache if reuse else None)
        finally:
            _riders.restore_glyphs(snap)

    def compute(self, name: str, pool, known: dict):
        """Part ``name`` of the pose ``pool`` was built from. ``known`` lends the base
        score to the parts that share it."""
        value = self._compute(name, pool, known, self._score_cache)
        if self._shadow and name in _PARTS:
            plain = self._compute(name, self.build_pool(reuse=False), {}, None)
            assert plain == value, f"glyph frame {name}: reused {value!r}, plain {plain!r}"
        return value

    def _base(self, pool, known: dict, cache):
        if "_base" not in known:
            known["_base"] = score_pool(pool, detect_net_merge=True, cache=cache)
        return known["_base"]

    def _compute(self, name: str, pool, known: dict, cache):
        modes = self._modes
        if name == "safety":
            # Guard on the fuller detector set, so a relocation can't trade a pierce for
            # an overlay short / annotation stack that the base score is blind to.
            return safety_of(score_pool(pool, cache=cache, **_SAFETY) if modes
                             else self._base(pool, known, cache), modes)
        if name == "pierce":
            return _count(score_pool(pool, detect_net_merge=True, detect_glyph_pierce=True,
                                     cache=cache), PIERCE_KIND) if modes.pierce else 0
        if name == "cost":
            obs = list(pool.iter_obstacles())
            pairs = overlap_pairs(obs) if cache is None else cache.overlaps.pairs(obs)
            return area_weighted_legibility_cost(
                self._base(pool, known, cache), pool, self._weights, pairs=pairs).total
        return self._crossing_cost(pool)

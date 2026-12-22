"""Per-caller memo for :func:`score_pool`'s connectivity globals (S6-a0/S6-a, SR-197).

Every candidate-descent actor (legibility refine, glue rake/hop, pierce,
stub resolver) is shaped mutate-k-glyphs → full score → accept-or-revert.
The connectivity globals — :func:`_build_wire_connectivity` →
:func:`_infer_wire_nets` → :func:`_detect_lethal_net_merge` — are pure
functions of the wires' raw endpoints (+ synthetic net names) and the
label/power-symbol anchors' rounded ``(coord, net)`` pairs, in pool
iteration order. Two fast paths reuse their outputs:

S6-a0 — exact input equality (58–67 % of consecutive held-out frames, and
every rejected candidate's revert re-score): reuse byte-identically by
purity — same input including order, same pure function, same bytes.

S6-a — the locality test (research: ``design/sch_gd_197_s6_locality_test_
2026-07-11.md``; measured 64–97 % hit, 0 unsound in ~10k real frames): when
only k coordinate occurrences moved, conditions 1–6 prove the old→new coord
relabeling is a coincidence-graph isomorphism that fixes all unchanged
coords and preserves the span-coincidence fallback's input. The union-find
build consumes the SAME wire sequence with isomorphic coincidences, so the
fresh outputs are exactly the relabeled cached outputs: the wire-net map is
identical (no coords in it), and the component map / merge-violation
locations translate through the relabeling. Adoption therefore applies the
mapping and is bit-identical to a full recompute — not merely gate-safe.
Frames that add/remove wires or anchors (phase-2 stub appends, cross-actor
surface swaps) always full-recompute.

State lives in the CALLER (one :class:`ScoreCache` per descent, threaded via
``score_pool(cache=…)``), never in a module global: actors interleave within
one pipeline run (surface swaps), and a shared cache would thrash and risk
cross-actor reuse. ``cache=None`` keeps score_pool's original path untouched.

The cached component map is stored RESOLVED (``coord → root coord``), not as
the raw union-find forest: path-compressed parent POINTERS can reference
coords that a locality adoption has moved, so renaming the k moved keys of
the forest would leave stale pointer VALUES behind. The resolved form
relabels in O(W) dict comprehension and answers the two questions consumers
ask — membership and root equality — with the values a fresh forest would
give. Consumers see it through the ``conn_resolved`` seam of
:func:`_detect_lethal_wire_through_pin`.

Shadow mode (development gate): ``KICAD_MCP_SCORE_CACHE_SHADOW=N`` recomputes
the full globals on every Nth cache hit (exact or locality) and asserts the
served outputs equal the fresh ones bit-for-bit. N=1 is the per-candidate
soak used before trusting a slice.
"""
from __future__ import annotations

import os
from dataclasses import replace as _dc_replace
from typing import Optional

from .obstacle_pool import ObstaclePool
from .overlap_index import OverlapIndex

__all__ = ["ScoreCache", "FrameScoreMemo", "capture_connectivity_input",
           "frame_signature"]

# Grid for the condition-5/6 span queries. Cell size is a perf knob only;
# _PAD must be ≥ the 0.1 tol of _seg_passes_through_point so that any
# span within tol of a point registers in that point's cell.
_CELL = 5.08
_PAD = 0.1


def capture_connectivity_input(pool: ObstaclePool):
    """The exact input surface of the three connectivity globals, in pool
    iteration order.

    Wires: ``(uuid, raw_a, raw_b, ka, kb, name)`` per WIRE_SEGMENT with
    recoverable endpoints — RAW endpoints because :func:`_infer_wire_nets`'s
    uncolored-component fallback measures interior SPANS against them (two
    frames can share rounded keys yet differ in raw span coverage); ``name``
    because a synthetic wire's own net name colors its result. The rounded
    keys ride along (derived from raw, so they add nothing to the equality
    test) so hit-path index rebuilds skip the re-rounding.

    Anchors: ``(uuid, key, name)`` per label/power-symbol — rounded coord
    only, because both the group coloring and the span fallback consume the
    rounded anchor coord, never the raw one.
    """
    from .boundary_score import _LABEL_KINDS, Kind, _wire_endpoints

    anchor_kinds = (Kind.POWER_SYMBOL, *_LABEL_KINDS)
    wires = []
    for wire in pool.iter_kind(Kind.WIRE_SEGMENT):
        endpoints = _wire_endpoints(wire)
        if endpoints is None:
            continue
        a, b = endpoints
        ka = (round(a[0], 3), round(a[1], 3))
        kb = (round(b[0], 3), round(b[1], 3))
        wires.append((wire.uuid, a, b, ka, kb, wire.name))
    anchors = []
    for ob in pool.iter_obstacles():
        if ob.kind in anchor_kinds:
            key = (round(ob.anchor[0], 3), round(ob.anchor[1], 3))
            anchors.append((ob.uuid, key, ob.name))
    return (tuple(wires), tuple(anchors))


def _occupancy(wires, anchors):
    """coord → list of occurrence ids: ``(uuid, end)`` for wire endpoints,
    ``(uuid,)`` for anchors. Identity survives coordinate moves."""
    occ: dict = {}
    for u, _a, _b, ka, kb, _name in wires:
        occ.setdefault(ka, []).append((u, 0))
        occ.setdefault(kb, []).append((u, 1))
    for u, key, _net in anchors:
        occ.setdefault(key, []).append((u,))
    return occ


def _uncolored_wires(wires, anchors, comp):
    """The :func:`_infer_wire_nets` fallback population: nameless wires whose
    component has NO anchor at any endpoint coord. ``{uuid: (raw_a, raw_b)}``."""
    colored_roots = {comp[key] for _u, key, _net in anchors if key in comp}
    out = {}
    for u, a, b, ka, kb, name in wires:
        if name:
            continue
        if comp.get(ka) in colored_roots or comp.get(kb) in colored_roots:
            continue
        out[u] = (a, b)
    return out


def _cell(p):
    return (int(p[0] // _CELL), int(p[1] // _CELL))


def _span_cells(a, b):
    x0 = min(a[0], b[0]) - _PAD
    x1 = max(a[0], b[0]) + _PAD
    y0 = min(a[1], b[1]) - _PAD
    y1 = max(a[1], b[1]) + _PAD
    for cx in range(int(x0 // _CELL), int(x1 // _CELL) + 1):
        for cy in range(int(y0 // _CELL), int(y1 // _CELL) + 1):
            yield (cx, cy)


def _anchor_grid(anchors):
    """cell → list of (rounded coord, net name). One cell per anchor: any
    span within _PAD of the coord walks a padded cell range that covers it."""
    g: dict = {}
    for _u, key, net in anchors:
        g.setdefault(_cell(key), []).append((key, net))
    return g


def _span_anchor_nets(grid, a, b, seg):
    """Anchor-net set gathered on the raw span (a, b) — the fallback's input."""
    nets: set = set()
    for c in _span_cells(a, b):
        for coord, net in grid.get(c, ()):
            if seg(a, b, coord):
                nets.add(net)
    return nets


class _Entry:
    __slots__ = ("key", "detect_net_merge", "comp", "wire_keys", "occ",
                 "uncolored", "wire_nets", "merges",
                 "_anchor_grid", "_uncolored_grid")

    def __init__(self, key, detect_net_merge, comp, wire_keys, occ,
                 uncolored, wire_nets, merges):
        self.key = key
        self.detect_net_merge = detect_net_merge
        self.comp = comp                # coord → component root coord
        self.wire_keys = wire_keys      # wire uuid → (ka, kb)
        self.occ = occ                  # coord → [occurrence ids]
        self.uncolored = uncolored      # wire uuid → (raw_a, raw_b)
        self.wire_nets = wire_nets      # wire uuid → frozenset[net]
        self.merges = merges            # tuple[Violation] | None (flag off)
        self._anchor_grid = None        # lazy: cell → [(coord, net)]
        self._uncolored_grid = None     # lazy: cell → [wire uuid]

    def anchor_grid(self):
        if self._anchor_grid is None:
            self._anchor_grid = _anchor_grid(self.key[1])
        return self._anchor_grid

    def uncolored_grid(self):
        if self._uncolored_grid is None:
            g: dict = {}
            for u, (a, b) in self.uncolored.items():
                for c in _span_cells(a, b):
                    g.setdefault(c, []).append(u)
            self._uncolored_grid = g
        return self._uncolored_grid


class ScoreCache:
    """LRU memo of connectivity-global outputs for one descent.

    ``max_entries`` defaults to 4: the descent alternates candidate frames
    with revert-to-baseline re-scores, so the baseline entry must survive a
    rejected candidate's frame plus the occasional hygiene/caption re-probe.
    """

    def __init__(self, max_entries: int = 4):
        self._entries: list[_Entry] = []
        self._max = max_entries
        self.overlaps = OverlapIndex()   # SR-3044: the frame's overlapping bbox pairs
        self.hits = 0            # exact input equality (S6-a0)
        self.locality_hits = 0   # locality-test adoption (S6-a)
        self.misses = 0
        self._shadow_every = int(os.environ.get(
            "KICAD_MCP_SCORE_CACHE_SHADOW", "0") or 0)
        self._shadow_countdown = self._shadow_every

    def connectivity_globals(self, pool: ObstaclePool, *,
                             detect_net_merge: bool):
        """Return ``(conn, conn_resolved, wire_nets_by_uuid, merges)``.

        Exactly one of ``conn`` (fresh :func:`_build_wire_connectivity`
        tuple, miss path) and ``conn_resolved`` (``(comp, wire_keys)``, hit
        path) is non-None. ``merges`` is a materialized Violation sequence
        when ``detect_net_merge`` (cached or fresh), else None.
        """
        key = capture_connectivity_input(pool)
        for i, entry in enumerate(self._entries):
            if entry.detect_net_merge == detect_net_merge and entry.key == key:
                if i:
                    self._entries.insert(0, self._entries.pop(i))
                self.hits += 1
                self._maybe_shadow(pool, entry)
                return (None, (entry.comp, entry.wire_keys),
                        entry.wire_nets, entry.merges)
        for entry in self._entries:
            if entry.detect_net_merge != detect_net_merge:
                continue
            adopted = self._locality_adopt(entry, key)
            if adopted is not None:
                self._entries.insert(0, adopted)
                del self._entries[self._max:]
                self.locality_hits += 1
                self._maybe_shadow(pool, adopted)
                return (None, (adopted.comp, adopted.wire_keys),
                        adopted.wire_nets, adopted.merges)

        self.misses += 1
        from .boundary_score import (
            _build_wire_connectivity,
            _detect_lethal_net_merge,
            _infer_wire_nets,
        )
        conn = _build_wire_connectivity(pool)
        wire_nets = _infer_wire_nets(pool, conn)
        merges = (tuple(_detect_lethal_net_merge(pool, conn))
                  if detect_net_merge else None)
        parent, find, _wires_with_keys = conn
        comp = {coord: find(coord) for coord in parent}
        wires, anchors = key
        self._entries.insert(0, _Entry(
            key, detect_net_merge, comp,
            {w[0]: (w[3], w[4]) for w in wires},
            _occupancy(wires, anchors),
            _uncolored_wires(wires, anchors, comp),
            wire_nets, merges))
        del self._entries[self._max:]
        return conn, None, wire_nets, merges

    # ---------------------------------------------------------------- S6-a

    def _locality_adopt(self, entry: _Entry, key) -> Optional[_Entry]:
        """Run the locality test (conditions 1–6) between ``entry`` and the
        current frame; on PASS build the adopted entry by relabeling the
        cached outputs through the old→new coord mapping. None on FAIL —
        including every add/remove frame (uuid set or order change), which
        the substrate always full-recomputes."""
        from .boundary_score import _seg_passes_through_point as seg

        p_wires, p_anchors = entry.key
        c_wires, c_anchors = key
        # Condition 4 (+4b): same uuids in the same ORDER, no wire renamed,
        # no anchor net changed. Order matters: the isomorphism argument
        # relabels the union-find's input SEQUENCE, not just its set.
        if len(p_wires) != len(c_wires) or len(p_anchors) != len(c_anchors):
            return None
        changed = []            # (occ_id, old rounded coord, new rounded coord)
        span_changed = []       # (uuid, old raw span, new raw span)
        for pw, cw in zip(p_wires, c_wires):
            if pw is cw or pw == cw:
                continue
            if pw[0] != cw[0] or pw[5] != cw[5]:
                return None
            if pw[3] != cw[3]:
                changed.append(((pw[0], 0), pw[3], cw[3]))
            if pw[4] != cw[4]:
                changed.append(((pw[0], 1), pw[4], cw[4]))
            if pw[1] != cw[1] or pw[2] != cw[2]:
                span_changed.append((pw[0], (pw[1], pw[2]), (cw[1], cw[2])))
        for pa, ca in zip(p_anchors, c_anchors):
            if pa is ca or pa == ca:
                continue
            if pa[0] != ca[0] or pa[2] != ca[2]:
                return None
            changed.append(((pa[0],), pa[1], ca[1]))

        changed_ids = {c[0] for c in changed}
        # Conditions 1+2: no vacated/entered coord coincides with UNCHANGED
        # structure. An unchanged occupant sits at the same coord in both
        # frames, so the old frame's occupancy answers both directions.
        p_occ = entry.occ
        for _id, old, new in changed:
            for occ_id in p_occ.get(old, ()):
                if occ_id not in changed_ids:
                    return None
            if new != old:
                for occ_id in p_occ.get(new, ()):
                    if occ_id not in changed_ids:
                        return None
        # Condition 3: the grouping of changed occurrences by coord is the
        # same partition old vs new — mutual coincidences preserved, and the
        # old→new coord relabeling is a consistent bijection.
        by_old: dict = {}
        by_new: dict = {}
        for _id, old, new in changed:
            by_old.setdefault(old, set()).add(_id)
            by_new.setdefault(new, set()).add(_id)
        if sorted(tuple(sorted(g)) for g in by_old.values()) != \
           sorted(tuple(sorted(g)) for g in by_new.values()):
            return None
        mapping = {}
        for _id, old, new in changed:
            if mapping.setdefault(old, new) != new:
                return None

        # Condition 5: every changed wire in an UNCOLORED component gathers
        # the same anchor-net set on its old span (old anchors) as its new
        # span (new anchors) — the span fallback's exact input. RAW spans.
        cur_anchor_grid = None
        for u, old_span, new_span in span_changed:
            if u not in entry.uncolored:
                continue
            if cur_anchor_grid is None:
                cur_anchor_grid = _anchor_grid(c_anchors)
            old_nets = _span_anchor_nets(entry.anchor_grid(), *old_span, seg)
            new_nets = _span_anchor_nets(cur_anchor_grid, *new_span, seg)
            if old_nets != new_nets:
                return None
        # Condition 6: no changed anchor enters/leaves the span of an
        # UNCHANGED uncolored wire (changed ones are covered by 5).
        span_changed_ids = {u for u, _o, _n in span_changed}
        ug = None
        for _id, old, new in changed:
            if len(_id) != 1:
                continue
            if ug is None:
                ug = entry.uncolored_grid()
            for u in set(ug.get(_cell(old), ())) | set(ug.get(_cell(new), ())):
                if u in span_changed_ids:
                    continue
                a, b = entry.uncolored[u]
                if seg(a, b, old) != seg(a, b, new):
                    return None

        # PASS — relabel the cached outputs through the mapping. Fresh
        # outputs would BE these (see module docstring): wire_nets carries
        # no coords (shared); comp and merge locations translate.
        comp = {mapping.get(c, c): mapping.get(cid, cid)
                for c, cid in entry.comp.items()}
        merges = entry.merges
        if merges:
            merges = tuple(
                _dc_replace(v, location=mapping[v.location])
                if v.location in mapping else v
                for v in merges)
        # The uncolored SET is invariant under a passing test (partition and
        # coloring preserved); only the moved members' spans advance.
        new_spans = {u: ns for u, _os, ns in span_changed}
        uncolored = {u: new_spans.get(u, sp)
                     for u, sp in entry.uncolored.items()}
        c_wires_t, c_anchors_t = key
        return _Entry(
            key, entry.detect_net_merge, comp,
            {w[0]: (w[3], w[4]) for w in c_wires_t},
            _occupancy(c_wires_t, c_anchors_t),
            uncolored,
            entry.wire_nets, merges)

    # ------------------------------------------------------------- shadow

    def _maybe_shadow(self, pool, entry):
        if not self._shadow_every:
            return
        self._shadow_countdown -= 1
        if self._shadow_countdown > 0:
            return
        self._shadow_countdown = self._shadow_every
        self._shadow_check(pool, entry)

    def _shadow_check(self, pool, entry):
        """Recompute the full globals and assert the served outputs match
        bit-for-bit. Holds for BOTH hit kinds: exact hits by purity,
        locality adoptions by the relabeling isomorphism."""
        from .boundary_score import (
            _build_wire_connectivity,
            _detect_lethal_net_merge,
            _infer_wire_nets,
        )
        conn = _build_wire_connectivity(pool)
        wire_nets = _infer_wire_nets(pool, conn)
        assert wire_nets == entry.wire_nets, (
            "ScoreCache shadow: cached wire_nets diverged from full recompute")
        parent, find, wires_with_keys = conn
        comp = {coord: find(coord) for coord in parent}
        assert comp == entry.comp, (
            "ScoreCache shadow: cached component map diverged")
        assert {w.uuid: (ka, kb) for w, ka, kb in wires_with_keys} == \
            entry.wire_keys, "ScoreCache shadow: cached wire_keys diverged"
        if entry.detect_net_merge:
            fresh = tuple(_detect_lethal_net_merge(pool, conn))
            assert fresh == entry.merges, (
                "ScoreCache shadow: cached net-merge violations diverged")


# ---------------------------------------------------------------------------
# S6-c-exact (SR-197): whole-frame exact-input memo.
# ---------------------------------------------------------------------------


def frame_signature(pool: ObstaclePool, segments) -> tuple:
    """The COMPLETE input surface of a refine ``_score`` frame's scoring tail.

    ``score_pool`` + ``area_weighted_legibility_cost`` + ``detect_wire_hygiene``
    + the caption-overlap count are together a pure function of ``(pool,
    segments)``: the critical-attachment set derives from the pool's pin coords,
    and every detector flag is descent-constant. So two frames with an equal
    signature score byte-identically. Captures each obstacle's scorer-read
    fields in iteration order (uuid/kind/name/anchor/bbox/rotation/lib_id) plus
    the raw wire-segment list (which the pool's padded WIRE_SEGMENT bboxes do
    NOT fully recover — degenerate segments are dropped from ``segments`` but
    padded in the pool)."""
    obs = tuple(
        (o.uuid, o.kind.value, o.name, o.anchor, o.bbox, o.rotation_deg, o.lib_id)
        for o in pool.iter_obstacles())
    return (obs, tuple(segments))


class FrameScoreMemo:
    """Per-descent exact-input memo of a whole ``_score`` frame's aggregates
    (S6-c-exact, SR-197), keyed on :func:`frame_signature`.

    The candidate descent re-scores the running baseline between candidates and
    reverts rejected nudges, so the SAME pool signature recurs (revert-to-
    baseline re-scores, no-op frames). On a hit the cached
    ``(lex, pin_text_soft, cost_total, hyg, capt)`` replays byte-identically by
    purity, skipping the entire score+cost+hygiene tail. Complementary to
    :class:`ScoreCache`, which frees only the connectivity globals on these same
    frames — this frees the pairwise scan, the cost raw-scans, and hygiene too.

    LRU (default 8) so a handful of recent frames survive. **Adaptive
    self-disable**: after a probe window, if the hit rate is negligible (< 5 %,
    e.g. a descent that rarely re-scores an exact prior frame), it stops paying
    the O(N) signature cost entirely — so a low-revert board is never regressed.
    Disabling only skips the memo (always-compute), so it is byte-neutral.

    Shadow gate: ``KICAD_MCP_SCORE_FRAME_SHADOW=N`` forces the full recompute on
    every Nth hit and the caller asserts cached == fresh."""

    __slots__ = ("_entries", "_max", "hits", "misses", "enabled",
                 "_probe_left", "_shadow_every", "_shadow_countdown")

    def __init__(self, max_entries: int = 8, probe_frames: int = 256):
        self._entries: list = []           # [(sig, result_tuple)], MRU first
        self._max = max_entries
        self.hits = 0
        self.misses = 0
        self.enabled = True
        self._probe_left = probe_frames
        self._shadow_every = int(os.environ.get(
            "KICAD_MCP_SCORE_FRAME_SHADOW", "0") or 0)
        self._shadow_countdown = self._shadow_every

    def active(self) -> bool:
        return self.enabled

    def get(self, sig):
        """Cached result for ``sig`` (LRU-promoted) or None. No counting —
        the caller tallies hits/misses so a shadow-forced recompute still
        counts as the hit it was."""
        for i, (k, r) in enumerate(self._entries):
            if k == sig:
                if i:
                    self._entries.insert(0, self._entries.pop(i))
                return r
        return None

    def put(self, sig, result) -> None:
        self._entries.insert(0, (sig, result))
        del self._entries[self._max:]
        self.misses += 1
        if self._probe_left > 0:
            self._probe_left -= 1
            if self._probe_left == 0 and self.hits * 20 < (self.hits + self.misses):
                # < 5 % hit rate over the probe window → stop paying the sig
                # cost. Byte-neutral: disabled == always-compute.
                self.enabled = False
                self._entries.clear()

    def verify_due(self) -> bool:
        """True when a shadow recompute is due on THIS hit (forces the compute
        path so the caller can assert cached == fresh). False when shadow off."""
        if not self._shadow_every:
            return False
        self._shadow_countdown -= 1
        if self._shadow_countdown > 0:
            return False
        self._shadow_countdown = self._shadow_every
        return True

"""S6-a0 (SR-197): the score-cache connectivity-globals memo must be
BYTE-IDENTICAL to the uncached path — a hit replays the exact outputs a full
recompute would produce (same input including iteration order ⇒ same pure
function ⇒ same bytes), and anything that perturbs the connectivity input
(wire move, raw-span drift, anchor net change) must MISS.

The pool under test is built to exercise every cached consumer on the hit
path: the WTFP detector's terminal-pin exemption reads the RESOLVED
component map (membership + root equality), the foreign-pin violation reads
the cached wire-net map, and detect_net_merge replays the cached violation
stream.
"""
import pytest

from kicad_mcp.authoring.sch.boundary_score import (
    ViolationKind,
    score_pool,
)
from kicad_mcp.authoring.sch.obstacle_pool import (
    Kind,
    Mutability,
    Obstacle,
    ObstaclePool,
    make_pin_tip_obstacle,
    make_wire_obstacle,
)
from kicad_mcp.authoring.sch.score_cache import (
    ScoreCache,
    FrameScoreMemo,
    capture_connectivity_input,
    frame_signature,
)


def _label(uuid: str, name: str, anchor: tuple[float, float],
           kind: Kind = Kind.LABEL) -> Obstacle:
    x, y = anchor
    return Obstacle(
        uuid=uuid, kind=kind, name=name, anchor=anchor,
        bbox=(x, y - 0.6, x + 2.0, y + 0.6),
        mutability=Mutability.ANCHOR_LOCKED,
    )


def _mk_pool(*, trunk_y: float = 0.0, trunk_end_x: float = 20.0,
             label_a: str = "NETA", with_merge_label: bool = True,
             ) -> ObstaclePool:
    """One electrical component: trunk (0,y)→(end,y), riser (end,y)→(end,y+10),
    top (end,y+10)→(10,y+10), drop (10,y+10)→(10,y). The drop TERMINATES at
    (10,y) — interior to the trunk — so a JUNCTION pin tip there is the
    component's own terminal and the WTFP exemption must swallow it (this is
    the membership + root-equality read the resolved map must answer). A
    FOREIGN pin tip mid-trunk at (5,y) has no such terminal ⇒ WTFP LETHAL.
    One label per trunk end colors the component (two ⇒ a NET_MERGE)."""
    p = ObstaclePool()
    p.add(make_wire_obstacle("w-trunk", "", (0.0, trunk_y),
                             (trunk_end_x, trunk_y)))
    p.add(make_wire_obstacle("w-riser", "", (trunk_end_x, trunk_y),
                             (trunk_end_x, trunk_y + 10.0)))
    p.add(make_wire_obstacle("w-top", "", (trunk_end_x, trunk_y + 10.0),
                             (10.0, trunk_y + 10.0)))
    p.add(make_wire_obstacle("w-drop", "", (10.0, trunk_y + 10.0),
                             (10.0, trunk_y)))
    p.add(_label("l-a", label_a, (0.0, trunk_y)))
    if with_merge_label:
        p.add(_label("l-b", "NETB", (trunk_end_x, trunk_y)))
    p.add(make_pin_tip_obstacle("pt-foreign", "U1", "1", (5.0, trunk_y)))
    p.add(make_pin_tip_obstacle("pt-junction", "U1", "2", (10.0, trunk_y)))
    return p


def _kinds(sc) -> list[ViolationKind]:
    return [v.kind for v in sc.all()]


def test_hit_is_byte_identical_to_uncached():
    cache = ScoreCache()
    sc_miss = score_pool(_mk_pool(), detect_net_merge=True, cache=cache)
    sc_hit = score_pool(_mk_pool(), detect_net_merge=True, cache=cache)
    ref = score_pool(_mk_pool(), detect_net_merge=True)
    assert (cache.misses, cache.hits) == (1, 1)
    assert sc_hit.to_dict() == ref.to_dict()
    assert sc_miss.to_dict() == ref.to_dict()
    # The scenario actually exercises the cached consumers:
    kinds = _kinds(sc_hit)
    assert ViolationKind.NET_MERGE in kinds
    assert ViolationKind.WIRE_THROUGH_FOREIGN_PIN in kinds
    # ... and exactly ONE foreign-pin hit: the junction pin must be
    # exempted through the RESOLVED component map on the hit path too.
    assert kinds.count(ViolationKind.WIRE_THROUGH_FOREIGN_PIN) == 1


def test_wire_move_leaves_no_stale_reuse():
    # A whole-frame rigid translate is not an exact hit; S6-a adopts it via
    # the locality test (every occurrence moved, no coincidence changed) and
    # the result must still equal an uncached full score.
    cache = ScoreCache()
    score_pool(_mk_pool(), detect_net_merge=True, cache=cache)
    moved = _mk_pool(trunk_y=2.54)
    sc = score_pool(moved, detect_net_merge=True, cache=cache)
    ref = score_pool(_mk_pool(trunk_y=2.54), detect_net_merge=True)
    assert (cache.misses, cache.hits, cache.locality_hits) == (1, 0, 1)
    assert sc.to_dict() == ref.to_dict()


def test_lru_keeps_baseline_across_candidate_frames():
    # The descent pattern: baseline, candidate, revert-re-score. The third
    # call must HIT the baseline entry, not recompute it.
    cache = ScoreCache()
    score_pool(_mk_pool(), detect_net_merge=True, cache=cache)
    score_pool(_mk_pool(trunk_y=2.54), detect_net_merge=True, cache=cache)
    sc = score_pool(_mk_pool(), detect_net_merge=True, cache=cache)
    assert (cache.misses, cache.hits, cache.locality_hits) == (1, 1, 1)
    assert sc.to_dict() == score_pool(_mk_pool(), detect_net_merge=True).to_dict()


def test_anchor_net_change_misses():
    cache = ScoreCache()
    score_pool(_mk_pool(), detect_net_merge=True, cache=cache)
    sc = score_pool(_mk_pool(label_a="NETX"), detect_net_merge=True,
                    cache=cache)
    assert (cache.misses, cache.hits) == (2, 0)
    merge = [v for v in sc.all() if v.kind == ViolationKind.NET_MERGE]
    assert merge and "NETX" in merge[0].description


def test_capture_sees_sub_rounding_raw_span_drift():
    # Rounded endpoint keys are equal (both round to 20.0), but the raw
    # SPAN differs — the _infer_wire_nets fallback measures raw interiors,
    # so the capture key must distinguish them (⇒ miss, not stale reuse).
    a = capture_connectivity_input(_mk_pool(trunk_end_x=20.0))
    b = capture_connectivity_input(_mk_pool(trunk_end_x=20.0004))
    assert round(20.0004, 3) == round(20.0, 3) == 20.0
    assert a != b


def test_detector_flag_is_part_of_the_key():
    cache = ScoreCache()
    score_pool(_mk_pool(), detect_net_merge=False, cache=cache)
    sc = score_pool(_mk_pool(), detect_net_merge=True, cache=cache)
    assert cache.misses == 2  # flag-off entry must not satisfy flag-on call
    assert ViolationKind.NET_MERGE in _kinds(sc)


def test_shadow_mode_passes_on_honest_entries(monkeypatch):
    monkeypatch.setenv("KICAD_MCP_SCORE_CACHE_SHADOW", "1")
    cache = ScoreCache()
    score_pool(_mk_pool(), detect_net_merge=True, cache=cache)
    score_pool(_mk_pool(), detect_net_merge=True, cache=cache)  # hit + shadow
    assert cache.hits == 1


def test_shadow_mode_catches_poisoned_entry(monkeypatch):
    monkeypatch.setenv("KICAD_MCP_SCORE_CACHE_SHADOW", "1")
    cache = ScoreCache()
    score_pool(_mk_pool(), detect_net_merge=True, cache=cache)
    cache._entries[0].wire_nets = {"w-trunk": frozenset({"WRONG"})}
    with pytest.raises(AssertionError, match="wire_nets diverged"):
        score_pool(_mk_pool(), detect_net_merge=True, cache=cache)


# --------------------------------------------------------------- S6-a


def _mk_two_comp_pool(*, cap_dy: float = 0.0, cap_label: str = "NETC",
                      free_label_x: float = 50.0, free_label_y: float = 8.0,
                      ) -> ObstaclePool:
    """The _mk_pool component PLUS: a rigid 'cap' component (one wire, two
    labels ⇒ its own NET_MERGE whose location must TRANSLATE under moves),
    an UNCOLORED wire (no anchor in its component ⇒ the span-fallback
    population), and a free-floating label (colors nothing; its moves probe
    condition 6)."""
    p = _mk_pool()
    y = cap_dy
    p.add(make_wire_obstacle("w-cap", "", (30.0, y), (36.0, y)))
    p.add(_label("l-cap-1", cap_label, (30.0, y)))
    p.add(_label("l-cap-2", "NETD", (36.0, y)))
    p.add(make_wire_obstacle("w-orphan", "", (50.0, 0.0), (60.0, 0.0)))
    p.add(_label("l-free", "NETF", (free_label_x, free_label_y)))
    return p


def test_rigid_component_move_adopts_via_locality():
    cache = ScoreCache()
    score_pool(_mk_two_comp_pool(), detect_net_merge=True, cache=cache)
    moved = _mk_two_comp_pool(cap_dy=2.54)
    sc = score_pool(moved, detect_net_merge=True, cache=cache)
    ref = score_pool(_mk_two_comp_pool(cap_dy=2.54), detect_net_merge=True)
    assert (cache.misses, cache.hits, cache.locality_hits) == (1, 0, 1)
    # to_dict carries violation LOCATIONS — this pins the translated merge
    # location (the moved component's root coord) against a full recompute.
    assert sc.to_dict() == ref.to_dict()
    merge_nets = {frozenset(v.description.split("{")[1].split("}")[0]
                            .split(", "))
                  for v in sc.all() if v.kind == ViolationKind.NET_MERGE}
    assert frozenset({"NETC", "NETD"}) in merge_nets


def test_move_onto_unchanged_coord_full_recomputes():
    # The cap wire's endpoint lands ON the orphan wire's endpoint coord —
    # condition 2 (entered coord with unchanged occupant) must reject, and
    # the full recompute must see the new bond.
    cache = ScoreCache()
    score_pool(_mk_two_comp_pool(), detect_net_merge=True, cache=cache)
    p = _mk_pool()
    p.add(make_wire_obstacle("w-cap", "", (44.0, 0.0), (50.0, 0.0)))
    p.add(_label("l-cap-1", "NETC", (44.0, 0.0)))
    p.add(_label("l-cap-2", "NETD", (50.0, 0.0)))
    p.add(make_wire_obstacle("w-orphan", "", (50.0, 0.0), (60.0, 0.0)))
    p.add(_label("l-free", "NETF", (50.0, 8.0)))
    sc = score_pool(p, detect_net_merge=True, cache=cache)
    assert (cache.misses, cache.locality_hits) == (2, 0)
    ref_pool = _mk_pool()
    ref_pool.add(make_wire_obstacle("w-cap", "", (44.0, 0.0), (50.0, 0.0)))
    ref_pool.add(_label("l-cap-1", "NETC", (44.0, 0.0)))
    ref_pool.add(_label("l-cap-2", "NETD", (50.0, 0.0)))
    ref_pool.add(make_wire_obstacle("w-orphan", "", (50.0, 0.0), (60.0, 0.0)))
    ref_pool.add(_label("l-free", "NETF", (50.0, 8.0)))
    assert sc.to_dict() == score_pool(ref_pool, detect_net_merge=True).to_dict()


def test_anchor_crossing_uncolored_span_full_recomputes():
    # The free label slides onto the ORPHAN wire's interior: the span
    # fallback would now color it, so condition 6 must reject the shortcut.
    cache = ScoreCache()
    score_pool(_mk_two_comp_pool(), detect_net_merge=True, cache=cache)
    sc = score_pool(_mk_two_comp_pool(free_label_x=55.0, free_label_y=0.0),
                    detect_net_merge=True, cache=cache)
    ref = score_pool(_mk_two_comp_pool(free_label_x=55.0, free_label_y=0.0),
                     detect_net_merge=True)
    assert (cache.misses, cache.locality_hits) == (2, 0)
    assert sc.to_dict() == ref.to_dict()


def test_anchor_move_clear_of_spans_adopts():
    cache = ScoreCache()
    score_pool(_mk_two_comp_pool(), detect_net_merge=True, cache=cache)
    sc = score_pool(_mk_two_comp_pool(free_label_x=52.0),
                    detect_net_merge=True, cache=cache)
    ref = score_pool(_mk_two_comp_pool(free_label_x=52.0),
                     detect_net_merge=True)
    assert (cache.misses, cache.locality_hits) == (1, 1)
    assert sc.to_dict() == ref.to_dict()


def test_add_remove_frame_full_recomputes():
    cache = ScoreCache()
    score_pool(_mk_two_comp_pool(), detect_net_merge=True, cache=cache)
    extra = _mk_two_comp_pool()
    extra.add(make_wire_obstacle("w-new-stub", "", (70.0, 0.0), (75.0, 0.0)))
    sc = score_pool(extra, detect_net_merge=True, cache=cache)
    assert (cache.misses, cache.locality_hits) == (2, 0)
    ref = _mk_two_comp_pool()
    ref.add(make_wire_obstacle("w-new-stub", "", (70.0, 0.0), (75.0, 0.0)))
    assert sc.to_dict() == score_pool(ref, detect_net_merge=True).to_dict()


def test_shadow_mode_validates_locality_adoption(monkeypatch):
    monkeypatch.setenv("KICAD_MCP_SCORE_CACHE_SHADOW", "1")
    cache = ScoreCache()
    score_pool(_mk_two_comp_pool(), detect_net_merge=True, cache=cache)
    # Adoption + strict shadow: the relabeled comp / wire_keys / merges must
    # equal a fresh recompute BIT-FOR-BIT (the isomorphism claim, asserted).
    score_pool(_mk_two_comp_pool(cap_dy=2.54), detect_net_merge=True,
               cache=cache)
    assert cache.locality_hits == 1


def test_chained_adoptions_stay_exact():
    # Several successive rigid moves adopt from adopted entries — mapping
    # composition must not drift.
    cache = ScoreCache()
    dys = [0.0, 2.54, 5.08, 2.54, 7.62]
    last = None
    for dy in dys:
        last = score_pool(_mk_two_comp_pool(cap_dy=dy),
                          detect_net_merge=True, cache=cache)
    ref = score_pool(_mk_two_comp_pool(cap_dy=dys[-1]), detect_net_merge=True)
    assert last.to_dict() == ref.to_dict()
    # dy=2.54 re-appears at step 4: with a 4-deep LRU it is an EXACT hit.
    assert (cache.misses, cache.hits, cache.locality_hits) == (1, 1, 3)


# ---------------------------------------------------------------------------
# S6-c-exact (SR-197): FrameScoreMemo — whole-frame exact-input memo.
# ---------------------------------------------------------------------------


def _sig(pool, segs=()):
    return frame_signature(pool, segs)


def test_frame_memo_hit_returns_stored_result_on_matching_signature():
    memo = FrameScoreMemo()
    s = _sig(_mk_pool())
    assert memo.get(s) is None                 # miss before store
    memo.put(s, ((0, 1, 2, 3), 4, 5.5, 6, 7))
    # A fresh identical pool has the SAME signature (frame_signature reads only
    # obstacle fields, in order) → hit returns the exact stored tuple.
    got = memo.get(_sig(_mk_pool()))
    assert got == ((0, 1, 2, 3), 4, 5.5, 6, 7)


def test_frame_signature_distinguishes_moved_geometry():
    # Two frames differing only by a wire translate have DIFFERENT signatures,
    # so the memo cannot serve a stale result across a real move.
    assert _sig(_mk_pool(trunk_y=0.0)) != _sig(_mk_pool(trunk_y=2.54))
    assert _sig(_mk_pool(label_a="NETA")) != _sig(_mk_pool(label_a="NETX"))
    # ...and segments are part of the signature (degenerate segs the pool pads).
    assert _sig(_mk_pool(), segs=[((0.0, 0.0), (1.0, 0.0))]) != _sig(_mk_pool())


def test_frame_memo_lru_evicts_oldest():
    memo = FrameScoreMemo(max_entries=2)
    sigs = [_sig(_mk_pool(trunk_end_x=x)) for x in (10.0, 12.0, 14.0)]
    for i, s in enumerate(sigs):
        memo.put(s, (i,))
    assert memo.get(sigs[0]) is None           # evicted (LRU depth 2)
    assert memo.get(sigs[1]) == (1,)
    assert memo.get(sigs[2]) == (2,)


def test_frame_memo_adaptive_disable_on_low_hit_rate():
    # A descent that never re-scores an exact prior frame: every put is a fresh
    # signature → 0 hits → after the probe window the memo disables itself so it
    # stops paying the signature cost. Byte-neutral (disabled == always compute).
    memo = FrameScoreMemo(probe_frames=8)
    for x in range(8):
        assert memo.active()
        memo.put(_sig(_mk_pool(trunk_end_x=20.0 + x)), (x,))
    assert not memo.active()                    # < 5% hits over the window
    assert memo._entries == []                  # cleared on disable


def test_frame_memo_stays_enabled_when_hits_are_frequent():
    memo = FrameScoreMemo(probe_frames=4)
    base = _sig(_mk_pool())
    memo.put(base, (0,))
    for _ in range(6):                          # many exact re-hits
        memo.get(base)
        memo.hits += 1
    memo.put(_sig(_mk_pool(trunk_end_x=30.0)), (1,))
    assert memo.active()                        # hit rate well above 5%


def test_frame_memo_verify_due_cadence(monkeypatch):
    monkeypatch.setenv("KICAD_MCP_SCORE_FRAME_SHADOW", "2")
    memo = FrameScoreMemo()
    assert memo.verify_due() is False           # 1st hit: countdown 2→1
    assert memo.verify_due() is True            # 2nd hit: fires, resets
    assert memo.verify_due() is False


def test_frame_memo_no_shadow_never_forces_recompute():
    memo = FrameScoreMemo()                      # env unset ⇒ shadow off
    assert all(memo.verify_due() is False for _ in range(10))

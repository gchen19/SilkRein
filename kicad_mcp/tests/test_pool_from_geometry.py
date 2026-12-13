"""Step 1: build_pool_from_geometry must be IDENTICAL to the serialize→reparse path.

The honest-cost oracle in the refine passes pays a full serialize +
``sexpdata.loads`` (~8 ms) per candidate. ``build_pool_from_geometry`` constructs the
ObstaclePool directly from the in-memory IR, skipping that round-trip. Its contract:
on every fixture it must produce a pool that scores BYTE-IDENTICALLY to
``build_pool_from_sch(serialize(...))`` — same lex, same honest cost, same obstacle
multiset. This test is that contract (and the regression guard against future
serializer/parser drift silently desyncing the fast path)."""
import json
import tempfile
from collections import Counter
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.boundary_score import score_pool
from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
from kicad_mcp.authoring.sch_gd.glue import run_on_spec
from kicad_mcp.authoring.sch_gd.layer0_invariants.legibility import (
    area_weighted_legibility_cost,
)
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file

_FX = Path(__file__).parent / "datasets" / "hand_authored_references"
_FIXTURES = [
    "bq25622_charger", "crystal_load_caps", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "mcu_quad_decoupling",
    "opamp_inverter", "signal_bus_crossing",
    # SR-2246: two LM393s, each a comparator unit + the V± supply unit as
    # ``extra_units`` — the pool must draw each instance's own unit only.
    "window_comparator",
]


def _multiset(pool):
    """Multiset of (kind, rounded-bbox, name) — obstacle identity for equivalence
    (uuid/order don't matter to score_pool, geometry does)."""
    c = Counter()
    for ob in pool.iter_obstacles():
        c[(ob.kind.value, tuple(round(v, 2) for v in ob.bbox), ob.name)] += 1
    return c


def _pools(fx):
    spec = json.loads((_FX / fx / "spec.json").read_text())
    res = run_on_spec(spec)
    out = Path(tempfile.mkdtemp()) / f"{fx}.kicad_sch"
    # The fast path (build_pool_from_geometry) operates on the RAW geometry, so
    # compare against the un-centered, un-snapped, un-relocated serialize.
    # serialize_to_file centers the file by default (page-centering pass), snaps wire
    # endpoints (snap_wires), AND relocates foreign-net-crossing power stubs
    # (relocate_crossing_stubs); the refine oracle this contract guards never writes a
    # file — it pairs build_pool_from_geometry with the in-memory serialize()
    # (center_on_page=False, snap_wires=False, relocate_crossing_stubs=False), so both
    # stay uncentered / grid-raw / un-relocated, hence equivalent. Centering is rigid,
    # snapping moves free corners ≤0.635 mm, and relocation only fires on the two
    # crossing fixtures; score_pool is invariant to all three
    # (test_pool_from_geometry_scores_identically passes either way), but the obstacle
    # MULTISET is coordinate-exact, so it must read the same raw geometry.
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                      driven_power_nets=res.driven_power_nets,
                      center_on_page=False, snap_wires=False,
                      relocate_crossing_stubs=False)
    parsed = build_pool_from_sch(out)
    from kicad_mcp.authoring.sch.obstacle_pool_from_geometry import (
        build_pool_from_geometry,
    )
    direct = build_pool_from_geometry(
        res.geometry, res.parts, res.catalog,
        driven_power_nets=res.driven_power_nets)
    return parsed, direct


@pytest.mark.parametrize("fx", _FIXTURES)
def test_pool_from_geometry_scores_identically(fx):
    if not (_FX / fx / "spec.json").exists():
        pytest.skip("corpus not available")
    parsed, direct = _pools(fx)

    sp, sd = score_pool(parsed, detect_net_merge=True), score_pool(direct, detect_net_merge=True)
    assert sd.lex_tuple() == sp.lex_tuple(), f"{fx}: lex {sd.lex_tuple()} != {sp.lex_tuple()}"

    cp = area_weighted_legibility_cost(sp, parsed).total
    cd = area_weighted_legibility_cost(sd, direct).total
    assert abs(cd - cp) < 1e-6, f"{fx}: honest cost {cd} != {cp}"


@pytest.mark.parametrize("fx", _FIXTURES)
def test_pool_from_geometry_obstacle_multiset_matches(fx):
    if not (_FX / fx / "spec.json").exists():
        pytest.skip("corpus not available")
    parsed, direct = _pools(fx)
    mp, md = _multiset(parsed), _multiset(direct)
    missing = mp - md   # in parsed, not in direct
    extra = md - mp     # in direct, not in parsed
    assert not missing and not extra, (
        f"{fx}: multiset diff\n  MISSING (parsed-only): {list(missing)[:6]}\n"
        f"  EXTRA (direct-only): {list(extra)[:6]}")


# ---------------------------------------------------------------------------
# S6-b1 (SR-197): PartRegistryCache — per-part registration memo.
# The memo replays cached _register_symbol obstacles for unmoved parts across a
# descent. These guard that the cache is byte-identical (uuid + order + geometry)
# to the fresh cache-OFF build on baseline / moved-part / revert frames, and that
# the shadow gate catches a poisoned entry.
# ---------------------------------------------------------------------------
import copy

from kicad_mcp.authoring.sch.obstacle_pool_from_geometry import (
    build_pool_from_geometry, PartRegistryCache)


def _fingerprint(pool):
    """Order-sensitive obstacle identity — uuid embeds sym_idx, so this is the
    full byte-identity surface the descent's pool must preserve."""
    return [(ob.uuid, ob.kind.value, ob.name, ob.anchor,
             tuple(round(v, 6) for v in ob.bbox))
            for ob in pool.iter_obstacles()]


def _build(res, parts, cache=None):
    return build_pool_from_geometry(
        copy.deepcopy(res.geometry), copy.deepcopy(parts), res.catalog,
        driven_power_nets=res.driven_power_nets,
        destack=False, with_segments=False, part_cache=cache)


def _load(fx="mcu_quad_decoupling"):
    spec = json.loads((_FX / fx / "spec.json").read_text())
    return run_on_spec(spec)


def _nudge(parts, ref, dx, dy):
    p = copy.deepcopy(parts)
    x, y = p[ref].at_mm
    p[ref].at_mm = (x + dx, y + dy)
    return p


def test_part_cache_replay_is_byte_identical():
    """A second build reusing the cache replays every part and matches a
    fresh cache-OFF build exactly."""
    if not (_FX / "mcu_quad_decoupling" / "spec.json").exists():
        pytest.skip("corpus not available")
    res = _load()
    cache = PartRegistryCache()
    _build(res, res.parts, cache=cache)          # warm (all miss)
    replayed = _fingerprint(_build(res, res.parts, cache=cache))  # all hit
    fresh = _fingerprint(_build(res, res.parts, cache=None))
    assert replayed == fresh
    assert cache.misses == len(res.parts)        # first build stored each part
    assert cache.hits == len(res.parts)          # second build replayed each


def test_part_cache_moved_part_recomputes_others_hit():
    """Nudging one part misses only that part; the rest replay from cache and
    the pool stays byte-identical to a fresh build of the nudged frame."""
    if not (_FX / "mcu_quad_decoupling" / "spec.json").exists():
        pytest.skip("corpus not available")
    res = _load()
    ref = sorted(res.parts)[0]
    cache = PartRegistryCache()
    _build(res, res.parts, cache=cache)          # warm baseline
    hits0, misses0 = cache.hits, cache.misses
    moved = _nudge(res.parts, ref, 1.27, 0.0)
    got = _fingerprint(_build(res, moved, cache=cache))
    want = _fingerprint(_build(res, moved, cache=None))
    assert got == want
    # exactly one new miss (the moved part's new position), the rest hits
    assert cache.misses - misses0 == 1
    assert cache.hits - hits0 == len(res.parts) - 1


def test_part_cache_revert_rehits_baseline():
    """Reverting to the baseline position re-hits the original entry — the memo
    is a full per-key dict, not a small LRU that would evict the baseline."""
    if not (_FX / "mcu_quad_decoupling" / "spec.json").exists():
        pytest.skip("corpus not available")
    res = _load()
    ref = sorted(res.parts)[0]
    cache = PartRegistryCache()
    _build(res, res.parts, cache=cache)                       # baseline stored
    _build(res, _nudge(res.parts, ref, 1.27, 0.0), cache=cache)  # move away
    hits0 = cache.hits
    got = _fingerprint(_build(res, res.parts, cache=cache))   # revert
    want = _fingerprint(_build(res, res.parts, cache=None))
    assert got == want
    assert cache.hits - hits0 == len(res.parts)               # every part re-hit


def test_part_cache_shadow_catches_poisoned_entry(monkeypatch):
    """With the shadow gate on, a corrupted cache entry is caught by the
    in-build assert on the next hit."""
    if not (_FX / "mcu_quad_decoupling" / "spec.json").exists():
        pytest.skip("corpus not available")
    monkeypatch.setenv("KICAD_MCP_POOL_CACHE_SHADOW", "1")
    res = _load()
    cache = PartRegistryCache()
    _build(res, res.parts, cache=cache)          # warm
    # poison one stored entry: drop its last obstacle
    key = next(iter(cache._entries))
    cache._entries[key] = cache._entries[key][:-1]
    with pytest.raises(AssertionError, match="cached obstacles diverged"):
        _build(res, res.parts, cache=cache)


def test_part_cache_replays_multi_unit_parts_byte_identically():
    """SR-2246: a multi-unit part registers its primary unit AND each extra unit
    (one sym_idx apiece). A cache hit must replay all of them and advance sym_idx
    past them, or every later obstacle's uuid shifts."""
    if not (_FX / "window_comparator" / "spec.json").exists():
        pytest.skip("corpus not available")
    res = _load("window_comparator")
    assert any(getattr(p, "extra_units", ()) for p in res.parts.values())
    cache = PartRegistryCache()
    _build(res, res.parts, cache=cache)
    replayed = _fingerprint(_build(res, res.parts, cache=cache))
    fresh = _fingerprint(_build(res, res.parts, cache=None))
    assert replayed == fresh
    assert cache.hits == len(res.parts)

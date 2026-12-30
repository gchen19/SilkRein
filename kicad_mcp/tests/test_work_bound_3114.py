"""SR-3114 — a deterministic work bound over the whole schematic stage.

``sch_gd/work_bound.py`` gives every score-gated stage a limit, counted in moves tried
(never seconds, SR-708). These tests force a tiny limit per stage and hold:

* the build result names the stage, its count and its limit, and warns;
* the sheet emitted under the bound is valid: no ERC error the unbounded sheet does not
  have, and ``netlist_partition`` ok — or, where no valid sheet exists, the build is a
  structured refusal naming the stage;
* the same spec stops at the same place every time (byte-identical files);
* a build that reaches no bound is the build with the limits lifted, byte for byte.
"""
from __future__ import annotations

import inspect
import json
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp import server
from kicad_mcp.authoring.project_builder import build_project
from kicad_mcp.authoring.sch_gd import (
    glue,
    glue_stages_frame,
    registry_frames,
    registry_select,
    run_stats,
    selection,
    work_bound,
)
from kicad_mcp.authoring.sch_gd.layer1_geometry import legibility_refine
from kicad_mcp.authoring.sch_gd.verification import golden as G
from tests.util.product_tree import product_files

_DATA = Path(__file__).parent / "datasets"
_needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli")


def _limit(monkeypatch, name: str, limit: int) -> None:
    if name == "legibility_refine":                     # SR-1865 owns this one
        monkeypatch.setattr(legibility_refine, "DEFAULT_MAX_SCORES", limit)
    else:
        monkeypatch.setitem(work_bound.LIMITS, name, (limit, work_bound.LIMITS[name][1]))


def _combo(fixture: str) -> dict:
    """The recorded levers, pinned: one pass, no selection."""
    combo = json.loads((G.GOLDEN_DIR / f"{fixture}.combo.json").read_text())
    return combo.get("combo", combo) or {"align_decaps": False}


def _build(spec: dict, out: Path, **kw) -> dict:
    # i2c_pullup_pair's MCU numbers its supply pins 98 / 99, which its LQFP-48 has no pads
    # for: a refusal since #693. The committed spec stays (its hash is in a manifest).
    pads = {"MCUI": {"98": "48", "99": "47"}}
    spec = {**spec, "parts": [{**p, "pin_map": pads[p["value"]]} if p.get("value") in pads
                              else p for p in spec["parts"]]}
    return build_project(spec, out, project_name="p", strict_footprints=False, **kw)


def _sheets(out: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted(out.glob("*.kicad_sch"))}


def _erc_errors(sch: Path) -> int:
    rep = sch.with_suffix(".erc.json")
    subprocess.run(["kicad-cli", "sch", "erc", "--format", "json", "--severity-error",
                    "-o", str(rep), str(sch)], check=False, capture_output=True, timeout=120)
    return sum(len(s.get("violations", ())) for s in json.loads(rep.read_text())["sheets"])


def _hit(res: dict, stage: str) -> dict:
    hits = [h for h in res["work_bound"]["hits"] if h["stage"] == stage]
    assert len(hits) == 1, res["work_bound"]
    assert res["work_bound"]["ok"] is False
    return hits[0]


#: stage -> (fixture, tiny limit, levers added to its recorded ones)
_STAGES = {
    "power_glyph_pierce": ("crystal_load_caps", 1, {}),
    "legibility_refine": ("crystal_load_caps", 2, {}),
    "glyph_label_refine": ("ams1117", 3, {}),
    "crossing_reroute": ("i2c_pullup_pair", 1, {}),
    "trunk_to_label": ("i2c_pullup_pair", 1, {}),
    "pin_stub_maze": ("crystal_rotated", 0, {}),
    "power_column_bus": ("debug_header_cortex10", 0, {}),
    "emit_pierce_clear": ("debug_header_updi3", 0, {}),
    "one_global_label": ("rc_lowpass", 1, {}),
    "label_column_bus": ("lt3045", 0, {}),
    "host_nudge": ("four_sided_chip", 1, {}),
}


@_needs_cli
@pytest.mark.parametrize("stage", sorted(_STAGES))
def test_a_bounded_stage_is_named_and_the_sheet_is_valid(stage, tmp_path, monkeypatch):
    fixture, limit, extra = _STAGES[stage]
    spec, levers = G.load_spec(fixture), {**_combo(fixture), **extra}
    free = _build(spec, tmp_path / "free", sch_gd_levers=levers)
    assert free["work_bound"]["ok"], free["work_bound"]["hits"]
    assert free["work_bound"]["stages"][stage]["count"] > limit, "the fixture no longer asks"

    _limit(monkeypatch, stage, limit)
    res = _build(spec, tmp_path / "a", sch_gd_levers=levers)
    hit = _hit(res, stage)
    assert hit["limit"] == limit
    # the refine also pays its pass-2 baseline and final report score (SR-1865)
    assert hit["count"] == limit or (stage == "legibility_refine" and hit["count"] <= limit + 3)
    warned = [w for w in res["warnings"] if "work bound" in w and repr(stage) in w]
    assert len(warned) == 1 and f"of {limit} " in warned[0]
    # valid, and no worse at ERC than the same sheet unbounded
    assert res["ok"] and res["netlist_partition"]["ok"]
    assert (_erc_errors(tmp_path / "a" / "p.kicad_sch")
            <= _erc_errors(tmp_path / "free" / "p.kicad_sch"))
    # the same stop, every time
    again = _build(spec, tmp_path / "b", sch_gd_levers=levers)
    assert again["work_bound"] == res["work_bound"]
    assert _sheets(tmp_path / "a") == _sheets(tmp_path / "b")


@pytest.mark.parametrize("fixture", ["crystal_load_caps", "debug_header_cortex10"])
def test_a_build_that_hits_nothing_is_the_unlimited_build(fixture, tmp_path, monkeypatch):
    spec, levers = G.load_spec(fixture), _combo(fixture)
    res = _build(spec, tmp_path / "default", sch_gd_levers=levers)
    assert res["work_bound"]["ok"] and res["work_bound"]["hits"] == []
    assert not [w for w in res["warnings"] if "work bound" in w]
    for name, (_, unit) in list(work_bound.LIMITS.items()):
        monkeypatch.setitem(work_bound.LIMITS, name, (10**9, unit))
    _build(spec, tmp_path / "unlimited", sch_gd_levers=levers)
    assert _sheets(tmp_path / "default") == _sheets(tmp_path / "unlimited")


# -- stages whose loop is easier to reach directly ----------------------------

@pytest.fixture
def ledger():
    """A ledger of its own for a stage called outside a pass."""
    res = SimpleNamespace(work=work_bound.Ledger())
    with work_bound.on(res):
        yield res.work


def test_the_rake_half_of_crossing_reroute_is_bounded_too(ledger, monkeypatch):
    from kicad_mcp.authoring.sch_gd.layer1_geometry import routing as R
    straight = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0)]

    def run():
        scored = []

        def score(hops):
            scored.append(1)
            return (0, 0, 0, 0), sum(R._hop_rakes(h) for h in hops)
        hop = R._RoutedHop(net="A", points=list(straight), obstacles=[],
                           strict_obstacles=[(4.0, -1.0, 6.0, 1.0)])
        router = SimpleNamespace(route=lambda a, b, obs, **kw: R._route_of(
            [a, (0.0, 10.0), b], obs))
        R.resolve_pin_stub_rakes([hop], router=router, score_fn=score)
        return hop.points, len(scored)
    assert run() == ([(0.0, 0.0), (0.0, 10.0), (10.0, 10.0)], 3)
    _limit(monkeypatch, "crossing_reroute", 0)
    assert run() == (straight, 2)                        # before and after, no trial
    assert ledger.stages["crossing_reroute"]["hit"]


def test_member_body_repair_leaves_the_runs_past_its_limit(ledger, monkeypatch):
    from tests import test_2124_own_member_body_repair as M
    g = M._geom([M._A, M._B])
    before = list(g.wires)
    _limit(monkeypatch, "member_body_repair", 0)
    assert M._repair(g, {"U": M._U})["detour"] == 0
    assert list(g.wires) == before
    assert ledger.stages["member_body_repair"] == {
        "count": 0, "limit": 0, "unit": "cut runs tried", "hit": True}


@pytest.mark.parametrize(("stage", "measured", "baseline"), [
    ("power_glyph_pierce", "count_glyph_pierces", 1),        # once as found, once a trial
    # once as found; the report reads that same unmoved sheet, and #910 builds it once
    ("glyph_label_refine", "build_pool_from_geometry", 1),
])
def test_a_spent_glyph_stage_scores_nothing_at_any_of_its_offers(
        stage, measured, baseline, monkeypatch):
    """These two stages charge at several offers (straight, spun, lateral; place,
    rotate): with nothing to spend, none of them may score a sheet."""
    from kicad_mcp.authoring.sch import obstacle_pool_from_geometry, pair_classify
    from kicad_mcp.authoring.sch_gd.layer1_geometry import power_glyph_refine as P
    mod = next(m for m in (obstacle_pool_from_geometry, pair_classify) if hasattr(m, measured))
    spec = G.load_spec("four_sided_chip" if stage == "power_glyph_pierce" else
                       "i2c_bidir_ports")                # labels to rotate
    res = glue._run_once(spec, glyph_pierce_refine=False)
    builds, real = [], getattr(mod, measured)

    def counted(*a, **k):
        builds.append(1)
        return real(*a, **k)
    monkeypatch.setattr(mod, measured, counted)

    def run():
        builds.clear()
        kw = {"driven_power_nets": res.driven_power_nets}
        if stage == "power_glyph_pierce":
            from kicad_mcp.authoring.pcb.spec_parse import parse_spec
            P.refine_glyph_pierce(res.geometry, res.parts, res.catalog,
                                  spec=parse_spec(spec, strict=False), **kw)
        else:
            P.refine_power_glyphs(res.geometry, res.parts, res.catalog, max_iters=1, **kw)
        return len(builds)
    _limit(monkeypatch, stage, 0)
    assert run() == baseline
    with work_bound.on(res):
        run()
    assert [h["stage"] for h in work_bound.report(res)["hits"]] == [stage]
    _limit(monkeypatch, stage, 10**9)
    assert run() > baseline + 8


def test_interior_pin_leaders_keep_the_labels_past_their_limit(monkeypatch):
    from kicad_mcp.authoring.sch_gd.verification import netlist as NL
    from tests import test_interior_pin_labels_985 as T
    T._stage(monkeypatch)
    free = glue.run_on_spec(T._TOY_SPEC, interior_pin_labels=True)
    assert free.work.stages["interior_pin_leaders"]["count"] > 1
    assert work_bound.report(free)["ok"]
    _limit(monkeypatch, "interior_pin_leaders", 1)
    res = glue.run_on_spec(T._TOY_SPEC, interior_pin_labels=True)
    assert [h["stage"] for h in work_bound.report(res)["hits"]] == ["interior_pin_leaders"]
    assert NL.compare(NL.emitted_netlist_inprocess(res, T._TOY_SPEC),
                      NL.spec_netlist(T._TOY_SPEC))[0]


def test_divider_restack_leaves_the_dividers_past_its_limit(monkeypatch):
    from kicad_mcp.authoring.pcb.spec_parse import parse_spec
    from tests import test_sch_gd_divider_stack as T
    res, geo, parts, cat = T._emit_floater_geometry()
    labels = [(lab.net, lab.at) for lab in geo.labels]
    _limit(monkeypatch, "divider_restack", 0)
    with work_bound.on(res):
        assert T._stack_divider_floaters(geo, T._TOY, parts, cat,
                                         parse_spec(T._TOY, strict=False),
                                         res.driven_power_nets) == 0
    assert [(lab.net, lab.at) for lab in geo.labels] == labels
    assert [h["stage"] for h in work_bound.report(res)["hits"]] == ["divider_restack"]


def test_label_uncross_leaves_the_label_past_its_limit(ledger, monkeypatch):
    from collections import Counter

    from kicad_mcp.authoring.sch_gd import label_uncross as lu
    from tests import test_label_uncross_2461 as T
    g = T._port()
    at = g.labels[0].at
    reads = []

    def read(self):
        reads.append(1)
        return SimpleNamespace(prod=(0,) * 4, eye=(0,) * 4, pool=None,
                               crossed=Counter({0: 1}), named={}, n=1)
    monkeypatch.setattr(lu, "any_label_crossed", lambda geometry: True)
    monkeypatch.setattr(lu._Sheet, "read", read)
    monkeypatch.setattr(lu, "_slide_stub", lambda *a: None)
    monkeypatch.setattr(lu, "_walk_candidates", lambda *a: [((0.0, 0.0), 0, "")] * 3)
    _limit(monkeypatch, "label_uncross", 1)
    assert lu.uncross_labels(g, {}, None, None) == []
    assert len(reads) == 2 and g.labels[0].at == at        # the baseline and one try
    assert ledger.stages["label_uncross"] == {
        "count": 1, "limit": 1, "unit": "label moves tried", "hit": True}


def test_glyph_off_label_scores_nothing_past_its_limit(ledger, monkeypatch):
    from tests import test_glyph_off_label_rotation_2045 as T
    ps = T._rs485_5v()
    sheet = T.gol._Sheet.__new__(T.gol._Sheet)
    sheet.syms, sheet.zones, sheet.bodies = [ps], [], []
    sheet.carriers, sheet.pin_tips, sheet.geometry = set(), [], None
    monkeypatch.setattr(T.gol, "contacts", lambda *a, **k: frozenset())
    monkeypatch.setattr(T.gol._Sheet, "counts", lambda self: pytest.fail("scored"))
    _limit(monkeypatch, "glyph_off_label", 0)
    with work_bound.stage("glyph_off_label"):
        assert sheet.restub(ps, {T.gol._KIND: 1}) is None
    assert (ps.sym_at, ps.stub, ps.rotation) == (T._PIN, [], 270.0)
    assert ledger.stages["glyph_off_label"]["hit"]


def test_every_offer_of_the_promotion_charges_the_same_stage(ledger, monkeypatch):
    """The in-body net's choices, the glyph re-stub and the re-promotion score the sheet
    for the promotion too: with nothing left, each scores only its baseline."""
    from kicad_mcp.authoring.sch import in_body_promotion as I
    from kicad_mcp.authoring.sch import one_global_label as O
    from kicad_mcp.authoring.sch import promoted_glyph_repromote as P
    from kicad_mcp.authoring.sch import promoted_glyph_restub as R
    scored = []

    def lex(text):
        scored.append(text)
        return (1, 0, 0, 0)
    monkeypatch.setattr(I, "_promoted", lambda v, name: "u")
    monkeypatch.setattr(R, "_stuck", lambda *a: ["u"])
    monkeypatch.setattr(R, "_variants", lambda *a: ["v1", "v2"])
    monkeypatch.setattr(P, "_stuck_globals", lambda *a: [("N", "u")])
    monkeypatch.setattr(P, "_swaps", lambda *a: ["v1", "v2"])
    monkeypatch.setattr(P, "restub_glyphs_off_promoted", lambda v, *a: (v, []))

    def run():
        out = []
        with work_bound.stage("one_global_label"):
            for call in (lambda: I.scored_all(["a", "b"], "N", frozenset("u"), (), lex),
                         lambda: R.restub_glyphs_off_promoted("t", {"N"}, lex, None),
                         lambda: P.repromote_stuck_globals("t", "t", {"N"}, lex, None)):
                scored.clear()
                call()
                out.append(len(scored))
        return out
    assert run() == [2, 3, 3]
    _limit(monkeypatch, "one_global_label", 0)
    assert run() == [0, 1, 1]
    # … and a costly net is not offered a new flag
    monkeypatch.setattr(O, "_new_flag_if_cheaper", lambda *a, **k: pytest.fail("offered"))
    with work_bound.stage("one_global_label"):
        assert O._when_costly(((1,), "t"), False, "t", "N", "s", None, {}, None, (0, 0), None,
                              None, (), (0,), {}) == (((1,), "t"), False, (0, 0))


# -- the counter itself --------------------------------------------------------

def test_reaching_a_limit_is_not_a_hit_wanting_more_is(ledger, monkeypatch):
    _limit(monkeypatch, "divider_restack", 2)
    assert list(work_bound.within("divider_restack", "ab")) == ["a", "b"]
    assert not ledger.stages["divider_restack"]["hit"]
    assert list(work_bound.within("divider_restack", "abc")) == ["a", "b"]
    assert ledger.stages["divider_restack"] == {
        "count": 2, "limit": 2, "unit": "dividers tried", "hit": True}


def test_a_stage_counts_per_invocation_and_reports_the_largest(ledger):
    for n in (3, 1):
        with work_bound.stage("host_nudge"):
            assert all(work_bound.take("host_nudge") for _ in range(n))
    assert ledger.stages["host_nudge"]["count"] == 3
    assert ledger.total == 4
    assert work_bound.take("host_nudge")                 # no stage open: not bounded


def test_asking_whether_a_spent_stage_has_more_is_a_hit(ledger, monkeypatch):
    _limit(monkeypatch, "one_global_label", 1)
    with work_bound.stage("one_global_label"):
        assert not work_bound.spent("one_global_label")
        assert work_bound.take("one_global_label")
        assert work_bound.spent("one_global_label")
    assert ledger.stages["one_global_label"]["hit"]


def test_work_after_a_pass_is_not_charged_to_it():
    res = glue._run_once(G.load_spec("rc_lowpass"))
    before = dict(res.work.stages), res.work.total
    list(work_bound.within("label_column_bus", "abc"))   # e.g. a selector lens
    assert (dict(res.work.stages), res.work.total) == before


def test_every_limit_is_enforced_somewhere():
    src = "\n".join(p.read_text() for p in product_files("authoring").values()
                    if p.name != "work_bound.py" and "work_bound" in p.read_text())
    calls = set(re.findall(r'(?:within|stage|take|each|rerun_allowed|admit)\(\s*"(\w+)"', src))
    swept = {"lever_candidates", "lever_work"}
    assert set(work_bound.LIMITS) - swept == calls
    assert "sweep.admit()" in src


def test_the_limits_stand_clear_of_the_largest_default_build():
    """The largest count measured over every default build in the repo (SR-3114's PR has
    the sheets): a limit under four times it could move a shipped sheet."""
    measured = {"power_glyph_pierce": 1810, "glyph_off_label": 20, "glyph_label_refine": 1214,
                "crossing_reroute": 124, "pin_stub_maze": 5, "member_body_repair": 5,
                "label_column_bus": 8, "power_column_bus": 14, "trunk_to_label": 14,
                "host_nudge": 9, "divider_restack": 1, "label_uncross": 5,
                "emit_pierce_clear": 44, "one_global_label": 1895, "place_reruns": 1,
                "lever_candidates": 36, "lever_work": 255_357,
                "bus_run": 1,                 # SR-3146: rp2040_min E_opus, no corpus fixture
                "trunk_destrike": 8,          # SR-3292: MAX_NETS, reached on pcm2902
                "glyph_clear_for_flip": 2,    # #438: tps546c25
                "flag_body_clear": 2}         # #26: solar_charger_full sheet_p1
    assert set(measured) == set(work_bound.LIMITS) - {"interior_pin_leaders"}
    for name, n in measured.items():
        assert work_bound.LIMITS[name][0] >= 4 * n, name


def test_the_bound_reads_no_clock():
    for mod in (work_bound, registry_select, registry_frames):
        src = inspect.getsource(mod)
        for clock in ("import time", "monotonic", "perf_counter", "process_time",
                      "datetime.now"):
            assert clock not in src, (mod.__name__, clock)


# -- pipeline re-runs ------------------------------------------------------------

def _draw(name: str) -> dict:
    return json.loads((_DATA / "draw_corpus" / name / "spec.json").read_text())


def test_place_reruns_out_declines_the_rest_and_says_so(tmp_path, monkeypatch):
    spec = _draw("place_over_recognizer_declines")       # R1's place is declined …
    spec["draw"].append({"place": "J1", "relative_to": "U1", "side": "left",
                         "gap_mm": 20.32})               # … and J1's is not
    with run_stats.collecting() as st:
        res = _build(spec, tmp_path / "free")
    assert st["place_reruns"] >= 1
    assert [e["decision"] for e in res["draw"]["entries"]] == ["declined", "posed"]
    assert res["work_bound"]["stages"]["place_reruns"] == {
        "count": 1, "limit": work_bound.LIMITS["place_reruns"][0],
        "unit": "pipeline re-runs", "hit": False}
    _limit(monkeypatch, "place_reruns", 0)
    res = _build(spec, tmp_path / "a")
    assert _hit(res, "place_reruns")["limit"] == 0
    assert res["ok"] and res["netlist_partition"]["ok"]
    r1, j1 = res["draw"]["entries"]
    assert (r1["decision"], j1["decision"]) == ("declined", "declined")
    assert "re-runs are used up" in json.dumps(j1) and "re-runs are used up" not in json.dumps(r1)
    _build(spec, tmp_path / "b")
    assert _sheets(tmp_path / "a") == _sheets(tmp_path / "b")


def test_declash_out_of_rounds_is_a_structured_refusal(tmp_path, monkeypatch):
    """A ``place`` that lands two nets' pin tips on one point is declined by a re-run
    (SR-1821). With no re-run left the sheet merges the nets: there is no valid sheet, so
    the build is refused — as a result naming the stage, its count and its limit."""
    spec = _draw("place_shorts_pin_tips_1821")
    assert _build(spec, tmp_path / "free")["ok"]
    monkeypatch.setattr(glue_stages_frame, "_DECLASH_MAX_ROUNDS", 0)
    res = server.build_project(spec, str(tmp_path / "a"), project_name="p",
                               strict_footprints=False)
    assert res["ok"] is False and res["refused"] is True
    assert res["stage"] == "pin_tip_declash"
    assert res["pin_tip_declash"][0] == {"stage": "pin_tip_declash", "count": 0, "limit": 0,
                                         "unit": "pipeline re-runs"}
    assert res["work_bound"]["ok"] is False
    assert Path(res["files"]["sch"]).is_file()


# -- lever selection ---------------------------------------------------------------

@pytest.fixture
def cold_selector(monkeypatch):
    """Selection with empty memos, restored after."""
    from kicad_mcp.authoring.sch_gd import build_memo, registry_rescue, ship_guard

    def clear():
        for d in caches:
            d.clear()
        build_memo.clear()
    caches = [registry_frames._BUILD_CACHE, registry_frames._BUILD_COST,
              registry_frames._REGISTRY_COMBO_CACHE, registry_select._SWEEP_REPORTS,
              registry_rescue._RESCUE_COMBO_CACHE, ship_guard.SHIPPED_LEX_CACHE]
    saved = [dict(d) for d in caches]
    clear()
    yield clear
    clear()
    for d, s in zip(caches, saved, strict=True):
        d.update(s)


@pytest.mark.parametrize("name", ["lever_candidates", "lever_work"])
def test_selection_stops_at_its_bound_and_every_report_says_so(
        name, tmp_path, monkeypatch, cold_selector):
    spec = G.load_spec("ferrite_bead_pi")
    search = {"sheet_layout": "search"}
    free = _build(spec, tmp_path / "free", **search)
    row = free["work_bound"]["stages"][name]
    assert not row["hit"] and free["lever_selection"]["reason"] == "selected"
    _limit(monkeypatch, name, 2)
    assert row["count"] > 2
    cold_selector()
    res = _build(spec, tmp_path / "a", **search)
    hit = _hit(res, name)
    assert hit["limit"] == 2 and hit["count"] >= 2
    assert res["lever_selection"]["reason"] == "work_bound"
    assert res["ok"] and res["netlist_partition"]["ok"]
    # warm: the pick is memoised, the report is not lost with the search
    again = _build(spec, tmp_path / "b", **search)
    assert again["work_bound"] == res["work_bound"]
    assert again["lever_selection"] == res["lever_selection"]
    assert _sheets(tmp_path / "a") == _sheets(tmp_path / "b")


def test_a_warm_build_cache_does_not_buy_a_longer_search(monkeypatch, cold_selector):
    """The spend is charged per evaluation: a build served from the memo costs what
    building it did, so the stop is a function of the spec, not of the process."""
    spec = G.load_spec("ferrite_bead_pi")
    _limit(monkeypatch, "lever_work", 12)
    cold = registry_select.select_lever_combo_registry(spec)
    cold_spend = registry_select.sweep_report(spec).rows()
    registry_frames._REGISTRY_COMBO_CACHE.clear()        # the pick, not the builds
    warm = registry_select.select_lever_combo_registry(spec)
    assert warm == cold
    assert registry_select.sweep_report(spec).rows() == cold_spend


def test_a_spent_selection_does_not_climb_the_rescue_ladder(monkeypatch, cold_selector):
    from kicad_mcp.authoring.sch_gd import registry
    seen = []

    def rescue(spec, combo, res, **kw):
        seen.append(kw.get("max_builds"))
        return combo, res
    monkeypatch.setattr(registry, "rescue_levers", rescue)
    _limit(monkeypatch, "lever_candidates", 1)
    selection._auto_select_levers(G.load_spec("rc_lowpass"))
    assert seen == [0]


def test_candidates_that_stopped_early_are_reported(monkeypatch, cold_selector):
    """A bound hit inside candidate passes is on the shipped result, not only the ones
    the shipped pass hit itself."""
    spec = G.load_spec("crystal_load_caps")
    _limit(monkeypatch, "legibility_refine", 2)
    res = selection._auto_select_levers(spec)
    block = work_bound.report(res)
    assert block["candidate_hits"]["legibility_refine"] >= 2


# -- every sheet shape, and the MCP seam -----------------------------------------

def test_the_mcp_result_carries_the_bound(tmp_path, monkeypatch):
    _limit(monkeypatch, "one_global_label", 1)
    res = server.build_project(G.load_spec("rc_lowpass"), str(tmp_path), project_name="p",
                               strict_footprints=False,
                               sch_gd_levers={"align_decaps": False})
    assert _hit(res, "one_global_label")["count"] == 1
    assert any("work bound hit" in w for w in res["warnings"])
    json.dumps(res["work_bound"])                        # crosses the wire
    assert "work_bound" in server.build_project.__doc__


def test_a_hierarchy_names_the_sheet(tmp_path, monkeypatch):
    spec = json.loads((_DATA / "cross_sheet" / "two_sheet_signal_clean.spec.json").read_text())
    _limit(monkeypatch, "one_global_label", 0)
    res = _build(spec, tmp_path, sch_gd_levers={"align_decaps": False})
    block = res["work_bound"]
    names = {s["name"] for s in res["sub_sheets"]}
    assert set(block["sheets"]) == names and len(names) == 2
    assert block["hits"], block
    assert {h["sheet"] for h in block["hits"]} <= names
    assert not block["ok"] and res["netlist_partition"]["ok"]
    for h in block["hits"]:
        assert any(f"on sheet {h['sheet']!r}" in w and repr(h["stage"]) in w
                   for w in res["warnings"])


def test_a_reused_and_a_board_only_build_say_the_stage_did_not_run(tmp_path):
    spec = G.load_spec("rc_lowpass")
    kw = {"sch_gd_levers": {"align_decaps": False}}
    assert _build(spec, tmp_path / "r", **kw)["work_bound"]["stages"]
    reused = _build(spec, tmp_path / "r", reuse_schematic=True, **kw)
    assert reused["schematic_reused"]["schematic_reused"] is True
    assert reused["work_bound"]["ran"] is False and "reused" in reused["work_bound"]["reason"]
    assert "ok" not in reused["work_bound"]
    board = _build(spec, tmp_path / "b", schematic=False)
    assert board["work_bound"]["ran"] is False and "schematic=False" in (
        board["work_bound"]["reason"])


def test_a_bounded_auto_split_probe_is_said(monkeypatch):
    from kicad_mcp.authoring.authored_split_gate import _report_probe_bounds
    info, density = {"warnings": []}, {}
    hit = {"stage": "one_global_label", "count": 1, "limit": 1, "unit": "u"}
    _report_probe_bounds({"sub_sheets": [{"name": "mcu", "work_bound": {"hits": [hit]}}]},
                         density, info)
    assert density["work_bound_hits"] == [{"sheet": "mcu", **hit}]
    assert len(info["warnings"]) == 1

"""SR-1451 — routing engines as arms and the per-board winner.

Hermetic: the arms are faked; what is under test is the selection key, the
census, the copy of the winner, and the refusals. The live arms are exercised
by ``test_route_engines_live.py`` (KRT) and the freerouting-marked test.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.autorouter import engines


def _res(pcb_out: Path, *, unconnected, errors_by_type, vias=0, track=0.0,
         ok=True, reason=None):
    pcb_out.parent.mkdir(parents=True, exist_ok=True)
    pcb_out.write_text("(kicad_pcb)")
    return {"ok": ok, "reason": reason, "pcb_out": str(pcb_out),
            "unconnected_after": unconnected, "drc_errors_by_type": errors_by_type,
            "drc_after": {"unconnected_items": [{}] * unconnected,
                          "violations": [{"severity": "error", "type": t}
                                         for t, n in errors_by_type.items() for _ in range(n)]},
            "vias": vias, "track_mm": track}


def test_m5_key_orders_unconnected_then_errors_then_vias_then_track(tmp_path):
    a = engines.m5_key(_res(
        tmp_path / "a.kicad_pcb", unconnected=1, errors_by_type={}, vias=5, track=10))
    b = engines.m5_key(_res(
        tmp_path / "b.kicad_pcb", unconnected=0, errors_by_type={"hole_clearance": 16},
        vias=1, track=1))
    c = engines.m5_key(_res(
        tmp_path / "c.kicad_pcb", unconnected=0, errors_by_type={}, vias=30, track=99))
    d = engines.m5_key(_res(
        tmp_path / "d.kicad_pcb", unconnected=0, errors_by_type={}, vias=30, track=50))
    # a clean board beats a shorter one with errors, which beats an open net;
    # among clean boards fewer vias, then less track
    assert sorted([a, b, c, d]) == [d, c, b, a]
    assert d == (0, 0, 30, 50.0)


def test_m5_key_is_none_for_an_arm_that_produced_no_graded_board():
    assert engines.m5_key({"ok": False, "reason": "no jar"}) is None
    assert engines.m5_key({"ok": True}) is None          # verify=False: nothing to rank on


def test_select_best_never_picks_an_ungraded_arm_and_reports_every_arm(tmp_path):
    results = {
        "freerouting": _res(tmp_path / "fr.kicad_pcb", unconnected=3, errors_by_type={}),
        "krt": _res(tmp_path / "krt.kicad_pcb", unconnected=1, errors_by_type={}),
        "krt_then_fr": {"ok": False, "reason": "KRT timed out after 600s"},
    }
    winner, census = engines.select_best(results)
    assert winner == "krt"
    assert set(census) == {"freerouting", "krt", "krt_then_fr"}
    assert census["krt_then_fr"]["m5_key"] is None
    assert census["krt_then_fr"]["reason"].startswith("KRT timed out")
    assert census["freerouting"]["m5_key"] == [3, 0, 0, 0.0]


def test_select_best_never_picks_a_board_with_drc_errors_over_a_clean_one(tmp_path):
    """SR-1721 reverses SR-1451's rule that fewer open nets win even with errors.
    ``best`` returns ONE board, and a copper-to-hole graze is invisible until the
    fab rejects it; an open net is on the result and can be finished. Both
    measured census shapes that the old key got wrong:"""
    # adp5052, bench 2026-09-06: FR 7u/0e vs KRT-board 2u/16e hole_clearance
    results = {
        "freerouting": _res(tmp_path / "fr.kicad_pcb", unconnected=7, errors_by_type={}),
        "krt": _res(tmp_path / "krt.kicad_pcb", unconnected=2,
                    errors_by_type={"hole_clearance": 16}),
    }
    winner, census = engines.select_best(results)
    assert winner == "freerouting"
    assert census["krt"]["fab_veto"] is True and census["freerouting"]["fab_veto"] is False
    assert census["krt"]["drc_errors_by_type"] == {"hole_clearance": 16}   # still reported
    # tps65263 on the FR 2.4.1 jar (SR-118): krt_then_fr 3u/4e vs FR 4u/0e
    results = {
        "freerouting": _res(tmp_path / "fr2.kicad_pcb", unconnected=4, errors_by_type={},
                            vias=59, track=279.1),
        "krt_then_fr": _res(tmp_path / "ktf.kicad_pcb", unconnected=3,
                            errors_by_type={"clearance": 4}, vias=73),
    }
    assert engines.select_best(results)[0] == "freerouting"


def test_when_every_arm_has_errors_they_still_compete_on_the_m5_order(tmp_path):
    results = {
        "krt": _res(tmp_path / "k.kicad_pcb", unconnected=2, errors_by_type={"hole_clearance": 16}),
        "krt_then_fr": _res(tmp_path / "t.kicad_pcb", unconnected=5,
                            errors_by_type={"clearance": 1}),
    }
    winner, census = engines.select_best(results)
    assert winner == "krt"                        # both vetoed: fewer open nets wins, as before
    assert census["krt"]["fab_veto"] and census["krt_then_fr"]["fab_veto"]


def test_fab_key_is_the_m5_key_behind_an_error_veto():
    assert engines.fab_key((2, 16, 30, 90.0)) == (True, 2, 16, 30, 90.0)
    assert engines.fab_key([7, 0, 50, 140.0]) == (False, 7, 0, 50, 140.0)
    assert engines.fab_key((7, 0, 50, 140.0)) < engines.fab_key((0, 1, 0, 0.0))
    assert engines.fab_key((1, 0, 9, 9.0)) < engines.fab_key((2, 0, 0, 0.0))   # M5 order kept


def test_route_with_engine_rejects_unknown_engine(tmp_path):
    with pytest.raises(ValueError, match="engine must be one of"):
        engines.route_with_engine(tmp_path / "x.kicad_pcb", "quilter",
                                  out_pcb=tmp_path / "o.kicad_pcb",
                                  fr_route=lambda a, b, t=None: {})


def test_best_runs_every_arm_on_the_same_input_and_copies_the_winner(tmp_path, monkeypatch):
    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    pcb.with_suffix(".kicad_pro").write_text("{}")
    seen_inputs = []

    def fake_fr(pcb_in, out, timeout_s=None):
        seen_inputs.append(("freerouting", Path(pcb_in).name))
        return _res(Path(out), unconnected=3, errors_by_type={}, vias=17, track=35.3)

    def fake_krt(pcb_in, *, out_pcb, **kw):
        seen_inputs.append(("krt", Path(pcb_in).name))
        r = _res(Path(out_pcb), unconnected=1, errors_by_type={}, vias=24, track=43.9)
        Path(out_pcb).with_suffix(".kicad_pro").write_text('{"from": "krt"}')
        Path(out_pcb).write_text("(kicad_pcb krt)")
        return r

    def fake_krt_then_fr(pcb_in, *, out_pcb, **kw):
        seen_inputs.append(("krt_then_fr", Path(pcb_in).name))
        return _res(Path(out_pcb), unconnected=1, errors_by_type={"clearance": 1},
                    vias=20, track=40.0)

    monkeypatch.setattr(engines, "route_krt", fake_krt)
    monkeypatch.setattr(engines, "route_krt_then_fr", fake_krt_then_fr)
    monkeypatch.setattr(engines, "KiCadCli", object)
    out = tmp_path / "out" / "board.routed.kicad_pcb"
    res = engines.route_with_engine(pcb, "best", out_pcb=out, fr_route=fake_fr,
                                    best_arms=("freerouting", "krt", "krt_then_fr"))
    assert res["engine"] == "best" and res["engine_chosen"] == "krt"
    assert [n for _, n in seen_inputs] == ["board.kicad_pcb"] * 3        # same input every arm
    assert out.read_text() == "(kicad_pcb krt)"                          # the WINNER's board
    # SR-1864: with the INPUT board's project, never the arm's working copy
    assert out.with_suffix(".kicad_pro").read_text() == "{}"
    assert res["pcb_out"] == str(out) and res["pro_out"] == str(out.with_suffix(".kicad_pro"))
    assert res["engines"]["freerouting"]["m5_key"] == [3, 0, 17, 35.3]
    assert res["engines"]["krt_then_fr"]["m5_key"] == [1, 1, 20, 40.0]
    assert res["unconnected_after"] == 1                                  # the winner's verdict


def test_best_with_no_graded_arm_is_ok_false_with_every_reason(tmp_path, monkeypatch):
    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    monkeypatch.setattr(engines, "route_krt", lambda *a, **k: {"ok": False, "reason": "no KRT"})
    monkeypatch.setattr(engines, "route_krt_then_fr",
                        lambda *a, **k: {"ok": False, "reason": "no KRT"})
    monkeypatch.setattr(engines, "KiCadCli", object)
    res = engines.route_with_engine(pcb, "best", out_pcb=tmp_path / "o.kicad_pcb",
                                    fr_route=lambda a, b, t=None: {"ok": False, "reason": "no jar"})
    assert res["ok"] is False and res["engine_chosen"] is None
    assert "freerouting: no jar" in res["reason"] and "krt: no KRT" in res["reason"]
    assert not (tmp_path / "o.kicad_pcb").exists()


def test_best_refuses_without_verify(tmp_path):
    with pytest.raises(ValueError, match="verify=True"):
        engines.route_with_engine(tmp_path / "x.kicad_pcb", "best",
                                  out_pcb=tmp_path / "o.kicad_pcb",
                                  fr_route=lambda a, b, t=None: {}, verify=False)


def test_krt_then_fr_skips_freerouting_when_krt_left_nothing_open(tmp_path, monkeypatch):
    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    pcb.with_suffix(".kicad_pro").write_text("{}")

    def fake_krt(pcb_in, *, out_pcb, **kw):
        r = _res(Path(out_pcb), unconnected=0, errors_by_type={}, vias=24, track=43.9)
        Path(out_pcb).write_text("(kicad_pcb krt)")
        return r

    monkeypatch.setattr(engines, "route_krt", fake_krt)
    monkeypatch.setattr(engines, "KiCadCli", object)
    out = tmp_path / "o" / "board.routed.kicad_pcb"
    res = engines.route_with_engine(pcb, "krt_then_fr", out_pcb=out,
                                    fr_route=lambda a, b, t=None: pytest.fail("FR must not run"))
    assert res["ok"] and res["stage"] == "krt_complete_fr_skipped"
    assert out.read_text() == "(kicad_pcb krt)" and res["unconnected_after"] == 0


def test_krt_then_fr_bounds_the_freerouting_finish(tmp_path, monkeypatch):
    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    seen = {}

    def fake_krt(pcb_in, *, out_pcb, **kw):
        r = _res(Path(out_pcb), unconnected=1, errors_by_type={}, vias=24, track=43.9)
        Path(out_pcb).write_text("(kicad_pcb (segment) (via))")
        return r

    def fake_fr(pcb_in, out, timeout_s):
        seen["timeout"] = timeout_s
        seen["input"] = Path(pcb_in).name
        return {"ok": False, "reason": "bounded"}

    monkeypatch.setattr(engines, "route_krt", fake_krt)
    monkeypatch.setattr(engines, "KiCadCli", object)
    monkeypatch.setattr("kicad_mcp.autorouter.residual_route.lock_for_router",
                        lambda p, **k: {"u1", "u2"})
    res = engines.route_with_engine(pcb, "krt_then_fr", out_pcb=tmp_path / "o.kicad_pcb",
                                    fr_route=fake_fr, timeout_s=600)
    assert seen["timeout"] == engines.FR_FINISH_TIMEOUT_S      # 600 was capped
    assert seen["input"].endswith(".krt_locked.kicad_pcb")     # FR saw the LOCKED KRT board
    assert res["stage"] == "fr_around_locked_krt" and res["ok"] is False


def test_default_best_arms_include_krt_then_fr_since_it_wins_a_bench_board():
    # SR-1527 added it on tps65263 3u/4e (2 of 4 runs, FR 2.4.1). Since SR-1721 that
    # board is vetoed for its errors, so the arm's standing is the bq25622 tie; it
    # stays in the default because on 2.2.4 it refuses in ms (census: skipped).
    assert engines.DEFAULT_BEST_ARMS == ("freerouting", "krt", "krt_then_fr", "trouting",
                                        "trouting_then_krt")  # SR-3389
    assert set(engines.DEFAULT_BEST_ARMS) <= set(engines.known_engines())


@pytest.mark.parametrize("version,fit", [
    ("2.2.4", False), ("2.2.9", False), ("2.1.0", False),
    ("2.3.0", True), ("2.4.1", True), ("3.0.0", True),
    ("unknown", True), (None, True), ("", True),          # unparsable: let the 180 s bound decide
])
def test_fr_fit_for_locked_copper_is_a_version_floor_at_2_3_0(version, fit):
    ok, why = engines.fr_fit_for_locked_copper(version)
    assert ok is fit
    if not fit:
        assert "freerouting#759" in why and "2.3.0" in why and "FREEROUTING_JAR" in why
    else:
        assert why == ""


def test_krt_then_fr_refuses_an_unfit_freerouting_before_krt_even_runs(tmp_path, monkeypatch):
    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    monkeypatch.setattr(engines, "route_krt",
                        lambda *a, **k: pytest.fail("KRT must not run for an unfit FR"))
    monkeypatch.setattr(engines, "KiCadCli", object)
    res = engines.route_with_engine(pcb, "krt_then_fr", out_pcb=tmp_path / "o" / "o.kicad_pcb",
                                    fr_route=lambda a, b, t=None: pytest.fail("FR must not run"),
                                    fr_version="2.2.4")
    assert res["ok"] is False and res["stage"] == "fr_unfit_for_locked_copper"
    assert res["fr_version"] == "2.2.4" and "PolylineTrace.combine" in res["reason"]
    assert not (tmp_path / "o").exists()                   # nothing was written
    assert engines.m5_key(res) is None                     # never wins ``best``


def test_krt_then_fr_runs_on_a_fit_freerouting_and_hands_it_the_locked_board(tmp_path, monkeypatch):
    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    seen = {}

    def fake_krt(pcb_in, *, out_pcb, **kw):
        r = _res(Path(out_pcb), unconnected=6, errors_by_type={"hole_clearance": 4})
        Path(out_pcb).write_text("(kicad_pcb (segment) (via))")
        return r

    def fake_fr(pcb_in, out, timeout_s):
        seen["input"] = Path(pcb_in).name
        return {"ok": False, "reason": "stub"}

    monkeypatch.setattr(engines, "route_krt", fake_krt)
    monkeypatch.setattr(engines, "KiCadCli", object)
    monkeypatch.setattr("kicad_mcp.autorouter.residual_route.lock_for_router",
                        lambda p, **k: {"u1", "u2"})
    for version in ("2.4.1", "unknown", None):
        res = engines.route_with_engine(pcb, "krt_then_fr", out_pcb=tmp_path / "o.kicad_pcb",
                                        fr_route=fake_fr, fr_version=version)
        assert seen.pop("input").endswith(".krt_locked.kicad_pcb"), version
        assert res["stage"] == "fr_around_locked_krt"


def test_best_records_the_unfit_arm_as_a_census_row_and_still_picks_a_winner(tmp_path, monkeypatch):
    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text("(kicad_pcb)")
    pcb.with_suffix(".kicad_pro").write_text("{}")

    def fake_fr(pcb_in, out, timeout_s):
        return _res(Path(out), unconnected=4, errors_by_type={}, vias=66, track=279.1)

    def fake_krt(pcb_in, *, out_pcb, **kw):
        return _res(Path(out_pcb), unconnected=6, errors_by_type={"hole_clearance": 4})

    monkeypatch.setattr(engines, "route_krt", fake_krt)
    monkeypatch.setattr(engines, "KiCadCli", object)
    res = engines.route_with_engine(pcb, "best", out_pcb=tmp_path / "o" / "o.kicad_pcb",
                                    fr_route=fake_fr, fr_version="2.2.4")
    assert res["engine_chosen"] == "freerouting"
    row = res["engines"]["krt_then_fr"]
    assert row["m5_key"] is None and row["stage"] == "fr_unfit_for_locked_copper"
    assert row["skipped"] is True                        # SR-1721: inert on the jar, said so
    assert res["engines"]["freerouting"]["skipped"] is False
    assert "freerouting#759" in row["reason"]

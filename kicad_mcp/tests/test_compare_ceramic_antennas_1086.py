"""A ceramic antenna on a board: the drawn element, its reading, its bench, the comparison
(#1086). The solver is made up here; the real solves are the bench in chip_element_rigs.json."""
from __future__ import annotations

import math

import numpy as np
import pytest
from silkrein.em.openems import antenna_estimate as est
from silkrein.em.openems import chip_compare as cc
from silkrein.em.openems import chip_element as ce
from silkrein.parts.footprints.antenna_catalog import find_antennas
from silkrein.server.command.verdict import judge

BLE = [2.4e9, 2.4835e9]
CATALOG = {m["id"]: m for m in find_antennas(limit=1000)["matches"]}


def rig(name: str) -> dict:
    return next(r for r in ce.load_rigs() if name in r["id"])


# --- the data -------------------------------------------------------------------------

def test_every_rig_is_a_catalog_part_with_the_catalogs_size_and_figure():
    for r in ce.load_rigs():
        part = CATALOG[r["id"]]
        size = part["package_mm"]
        assert sorted(r["body_mm"]) == sorted([size["length"], size["width"], size["height"]])
        for c in r["cases"]:
            lo, hi = c["band_mhz"]
            band = next(b for b in part["bands"] if b["f_low_mhz"] < hi and b["f_high_mhz"] > lo)
            # a note says how the figure was made; a board beside the catalog's may have none
            if "note" not in c and not (r.get("variant") and c["efficiency_pct"] is None):
                assert c["efficiency_pct"] == pytest.approx(band["efficiency_pct"], abs=0.1), r


def test_the_vendors_network_is_the_catalogs_where_that_can_be_read():
    from silkrein.em.openems.chip_antenna_static import resolve_entry
    from silkrein.em.openems.chip_matching import network_from_catalog, parse_evb_values
    seen = 0
    for r in ce.load_rigs():
        net = network_from_catalog(resolve_entry(CATALOG[r["id"]]["mpn"]))
        for c in r["cases"]:
            if c.get("match") and net and not r.get("variant"):
                seen += 1
                here = [(e["role"], e["kind"], e["value_si"]) for e in parse_evb_values(c["match"])]
                assert here == [(e["role"], e["kind"], e["value_si"]) for e in net["elements"]], r
    assert seen >= 10
    ladder = [c["match"] for r in ce.load_rigs() if "0830" in r["id"] for c in r["cases"]]
    assert len(set(ladder)) == 4 and all(len(parse_evb_values(m)) == 7 for m in ladder)


def test_reference_boards_are_never_offered_as_parts():
    assert all(r["id"] in CATALOG for r in ce.load_rigs())
    extra = [r for r in ce.load_rigs(reference=True) if r.get("reference_only")]
    assert extra and not {r["id"] for r in extra} & set(CATALOG)


def test_the_bench_covers_every_board_and_keeps_its_misses():
    rows = ce.bench_rows()
    have = {(r["id"], r["variant"], tuple(r["band_mhz"])) for r in rows}
    for r in ce.load_rigs(reference=True):
        if r.get("same_as"):
            continue
        for c in r["cases"]:
            assert (r["id"], r.get("variant"), tuple(c["band_mhz"])) in have
    for r in rows:
        if r["published_pct"]:
            assert r["error_db"] == pytest.approx(
                10 * math.log10(r["model_pct"] / r["published_pct"]), abs=0.03)
    err = [r["error_db"] for r in rows if r["error_db"] is not None]
    spread = ce.bench_error_db(2.4e9), ce.bench_error_db(9e8)
    assert min(s["low"] for s in spread) <= min(
        r["error_db"] for r in rows if r["error_db"] is not None and not r["reference_only"])
    assert len(err) >= 13


# --- the drawing -----------------------------------------------------------------------

def span(polys):
    xs, ys = zip(*(p for q in polys for p in q["outer"]), strict=True)
    return [round(v, 2) for v in (min(xs), max(xs), min(ys), max(ys))]


def test_the_868_board_as_the_datasheet_draws_it():
    """Standing out from the ground, 1.5 mm off it, with a hook of trace on the far pad that
    ends 0.5 mm from the board's end and comes back to 1.9 mm from the ground."""
    m = ce.rig_model(rig("0868at43"))
    assert m["bodies"][0]["x_mm"] == [41.5, 48.5] and m["bodies"][0]["y_mm"] == [9, 11]
    assert m["bbox_mm"] == [0, 0, 49.5, 20]
    assert m["port"]["at"] == pytest.approx([40.2, 10])
    assert [ly["name"] for ly in m["layers"]] == ["B.Cu", "F.Cu", "element"]
    hook = m["layers"][1]["top"][1:-1]            # without the near land and the line
    assert span(hook) == [41.9, 49.0, 9.0, 16.0]
    drops = [v["at"] for v in m["vias"] if v["z_mm"][1] > 1.2]
    assert drops == [[41.75, 10], [48.25, 10]]    # the trace is joined to the part


def test_the_lte_part_is_fed_at_the_corner_with_its_trace_away_from_it():
    m = ce.rig_model(rig("0830at54"))
    assert m["bodies"][0]["y_mm"] == [1, 16] and m["port"]["at"][1] < 2
    assert span(m["layers"][1]["top"][1:-1]) == [125.5, 129.5, 15.5, 24.0]


def sound(m):
    """All copper of the part on the board, clear of the ground, and the port across the gap
    from the line to the ground's edge."""
    x0, x1, y0, y1 = span(m["layers"][1]["top"])
    _a, _b, x_end, width = m["bbox_mm"]
    assert x0 >= 0 and x1 <= x_end + 1e-6 and y0 >= -1e-6 and y1 <= width + 1e-6
    ground = [span([q]) for q in m["layers"][1]["base"]]
    for q in m["layers"][1]["top"]:
        a = span([q])
        assert not any(a[0] < g[1] - 0.01 and a[1] > g[0] + 0.01 and a[2] < g[3] - 0.01
                       and a[3] > g[2] + 0.01 for g in ground), (a, ground)
    p = m["port"]
    (ox, oy, _z), u, v = p["origin_mm"], p["u_mm"], p["v_mm"]
    px, py = sorted((ox, ox + u[0] + v[0])), sorted((oy, oy + u[1] + v[1]))

    def along_edge(g):
        return (abs(g[1] - px[0]) < 0.01 and g[2] - 0.01 <= py[0] and py[1] <= g[3] + 0.01
                if p["axis"] == "x" else
                abs(g[2] - py[1]) < 0.01 and g[0] - 0.01 <= px[0] and px[1] <= g[1] + 0.01)
    assert any(along_edge(g) for g in ground), (px, py, ground)


def test_every_board_of_the_bench_is_drawn_soundly():
    for r in ce.load_rigs(reference=True):
        sound(ce.rig_model(r))


def test_every_part_at_every_place_is_drawn_soundly_or_refused():
    drawn = 0
    for r in ce.load_rigs():
        for width in (12, 20, 27, 45):
            for clear in (None, 9, 15):
                for at in (None, 0, 0.3, 0.7, 3, 8):
                    ask = {"width": width, "ground": 40, "depth": 10, "clear": clear,
                           "place": None, "laminate": None}
                    if clear and clear > width:
                        continue
                    try:
                        m = cc._model(ask, r, at=at)
                    except ValueError as exc:
                        assert "does not fit" in str(exc) or "middle of the edge" in str(exc)
                        continue
                    drawn += 1
                    sound(m)
    assert drawn > 400


def test_ground_beside_a_corner_clearance_and_the_two_feeds():
    wide = {**rig("2450at18a"), "ground_mm": [40, 30]}
    inline = ce.rig_model(wide)
    assert len(inline["layers"][0]["base"]) == 2 and inline["port"]["axis"] == "y"
    side = ce.rig_model({**wide, "feed": "side"})
    assert side["port"]["axis"] == "x"
    whole = ce.element_model([40, 30], 6.5, [3.2, 1.6, 1.3], feed="inline")
    assert len(whole["layers"][0]["base"]) == 1 and whole["port"]["axis"] == "x"


@pytest.mark.parametrize(("ground", "strip", "clear"), [([40, 6], 9.5, None), ([40, 20], 2, None),
                                                        ([40, 20], 9.5, 6)])
def test_a_part_that_does_not_fit_is_refused(ground, strip, clear):
    with pytest.raises(ValueError, match="does not fit"):
        ce.element_model(ground, strip, [7, 2, 0.8], clear_mm=clear)


# --- the reading -----------------------------------------------------------------------

def made_up(q: float, r: float = 8.0, x: float = -150.0, eta: float = 0.9,
            f0: float = 2.44175e9) -> dict:
    """An element of quality ``q``: a resistance and a reactance with that slope."""
    f = np.linspace(0.6 * f0, 1.4 * f0, 401)
    slope = 2 * q * r - abs(x)                    # so that Q = (f X' + |X|) / 2R
    z = r + 1j * (x + slope * (f / f0 - 1))
    return {"ok": True, "freq_hz": f.tolist(), "re": z.real.tolist(), "im": z.imag.tolist(),
            "efficiency": {"radiation_efficiency": eta}}


def test_a_known_q_is_read_back():
    assert ce.figures(made_up(25.0), BLE)["q"] == pytest.approx(25.0, rel=0.01)


def test_the_tuning_loss_is_the_reactance_over_its_quality():
    """At one frequency nothing is mismatched: eta R / (R + |X|/Q_PARTS)."""
    got = ce.figures(made_up(25.0), [2.4416e9, 2.4419e9])
    r_loss = 150.0 / ce.Q_PARTS
    assert got["efficiency_pct"] == pytest.approx(90 * 8 / (8 + r_loss), rel=0.01)
    assert got["s11_worst_db"] < -30


def test_a_higher_q_or_a_wider_band_costs_match_and_efficiency():
    a, b = ce.figures(made_up(25.0), BLE), ce.figures(made_up(60.0), BLE)
    wide = ce.figures(made_up(25.0), [2.2e9, 2.7e9])
    assert b["s11_worst_db"] > a["s11_worst_db"] and wide["efficiency_pct"] < a["efficiency_pct"]


# --- the comparison ---------------------------------------------------------------------

@pytest.fixture
def solver(monkeypatch):
    """A longer ground lowers Q, as in the bench; every model solved is kept."""
    seen = []

    def solve(model, *, f0_hz, **_kw):
        ground = model["layers"][0]["base"][0]["outer"][1][0]
        seen.append((ground, model["bodies"][0]))
        return made_up(1200.0 / ground, f0=f0_hz)
    monkeypatch.setattr(est, "emerge_solve", solve)
    monkeypatch.setattr(est, "emerge_status", lambda: {"available": True})
    return seen


def test_the_answer_lies_between_the_model_and_the_vendors_figure_moved(solver):
    out = cc.compare_ceramic_antennas([30, 60], BLE, 8, parts=["2450AT18A0100001E"], max_solves=1)
    row = out["ranked"][0]
    bench = next(r for r in ce.bench_rows() if r["id"] == "johanson-2450at18a0100001e")
    ratio = bench["published_pct"] / bench["model_pct"]
    assert row["expected_efficiency_pct"] == pytest.approx(
        min(95, row["model_efficiency_pct"] * math.sqrt(ratio)), abs=0.2)
    low, high = row["range_pct"]
    assert low <= min(95, row["model_efficiency_pct"] * min(1, ratio)) <= high
    assert row["vendor_band_mhz"] == [2400, 2500] and out["is_verdict"] is False
    two = out["error"]["from_one_ground_to_another"]
    assert two["ceramic"]["n"] >= 4 and two["test_box"]["n"] >= 20


def test_the_range_would_have_held_every_part_known_on_two_grounds():
    """In both directions: from a short ground to a long one the miss has the other sign."""
    out = max(v["outside_db"] for v in cc.two_ground_error().values())
    rows = [r for r in ce.bench_rows() if r["published_pct"]]
    pairs = [(a, b) for a in rows for b in rows if a is not b and a["id"] == b["id"]
             and a["band_mhz"] == b["band_mhz"]]
    assert len(pairs) == 24
    for a, b in pairs:
        two = cc._moved_db(b["model_pct"], a["error_db"])
        said = 10 * math.log10(b["published_pct"] / 100)
        assert min(two) - out - 0.02 <= said <= max(two) + out + 0.02


def test_the_grounds_asked_for_get_their_solves(solver):
    """With the parts first, four solves went to four parts and the sweep to nobody."""
    out = cc.compare_ceramic_antennas([30, 50], BLE, 8, ground_lengths_mm=[30, 80], max_solves=4)
    assert [r["ground_length_mm"] for r in out["ground_sweep"]] == [30, 42, 80]
    assert len(solver) == 4 and out["ranked"]


def test_a_part_that_fails_leaves_the_solves_to_the_next(monkeypatch, solver):
    good, calls = est.emerge_solve, []

    def first_fails(*a, **k):
        calls.append(1)
        return good(*a, **k) if len(calls) > 1 else {"ok": False, "error": "no memory"}
    monkeypatch.setattr(est, "emerge_solve", first_fails)
    out = cc.compare_ceramic_antennas([30, 50], BLE, 8, ground_lengths_mm=[80, 90], max_solves=4)
    assert len(calls) == 4 and out["ranked"] and len(out["ground_sweep"]) == 3
    monkeypatch.setattr(est, "emerge_solve", lambda *_a, **_k: {"ok": False, "error": "no"})
    out = cc.compare_ceramic_antennas([30, 50], BLE, 8, ground_lengths_mm=[80], max_solves=2)
    assert out["ground_not_solved"] == [{"ground_length_mm": 80, "why": "no part solved"}]


def test_a_part_that_radiates_nothing_is_a_row_and_not_an_error(monkeypatch, solver):
    good = est.emerge_solve

    def dead(*a, **k):
        r = good(*a, **k)
        return {**r, "efficiency": {"radiation_efficiency": 1e-5}}
    monkeypatch.setattr(est, "emerge_solve", dead)
    out = cc.compare_ceramic_antennas([30, 50], BLE, 8, parts=["W3006"])
    assert out["ok"] and out["ranked"][0]["model_efficiency_pct"] == 0


def test_a_ground_reads_the_same_asked_for_or_swept(solver):
    """The sweep held on to the vendor board nearest to the first ground."""
    band, ask = [7e8, 8e8], {"parts": ["0830AT54A2200001E"], "max_solves": 2}
    a = cc.compare_ceramic_antennas([60, 70], band, 10, ground_lengths_mm=[120], **ask)
    b = cc.compare_ceramic_antennas([60, 130], band, 10, ground_lengths_mm=[60], **ask)
    assert a["ground_sweep"] == b["ground_sweep"] and len(a["ground_sweep"]) == 2


def test_a_part_without_a_published_figure_is_not_the_surer_one(solver):
    out = cc.compare_ceramic_antennas([30, 50], BLE, 8, max_solves=12)
    def below(r):
        return 10 * math.log10(r["range_pct"][0] / r["model_efficiency_pct"])
    rows = {r["mpn"]: below(r) for r in out["ranked"]}
    assert rows["ACAG0801-2450-T"] <= rows["2450AT18A0100001E"] + 0.05


@pytest.mark.parametrize("rig_", [r for r in ce.load_rigs() if not r.get("variant")],
                         ids=lambda r: r["id"])
def test_the_next_call_is_one_the_tool_takes(rig_, solver, tmp_path):
    from silkrein.em.openems.chip_board_tool import openems_emit_chip_antenna_board
    band = [v * 1e6 for v in rig_["cases"][0]["band_mhz"]]
    mpn = rig_["id"].split("-", 1)[1]
    out = cc.compare_ceramic_antennas([40, 80], band, 12, parts=[mpn], max_solves=0)
    call = out["next"][0].split("): ")[0].replace("...", repr(str(tmp_path / "a.kicad_pcb")))
    assert eval(call + ")", {
        "openems_emit_chip_antenna_board": openems_emit_chip_antenna_board})["ok"]


def test_ground_beside_the_strip_too_narrow_for_a_via_has_none():
    m = ce.element_model([40, 20], 9.5, [7, 2, 0.8], clear_mm=19.4)
    assert all(v["at"][1] <= 19.4 for v in m["vias"])
    m = ce.element_model([40, 20], 9.5, [7, 2, 0.8], clear_mm=18.5)
    assert {v["at"][1] for v in m["vias"] if v["at"][0] > 40 and v["at"][1] > 18} == {19.25}


def test_a_band_the_part_was_never_checked_in_is_not_modelled():
    out = cc.compare_ceramic_antennas([30, 60], [5.15e9, 5.85e9], 8, parts=["W3006"], max_solves=0)
    assert out["not_modelled"][0]["vendor_efficiency_pct"] == 80
    assert "never checked" in out["not_modelled"][0]["why"] and not out["not_solved"]


def test_every_part_without_a_model_says_why():
    out = cc.compare_ceramic_antennas([60, 120], BLE, 14, max_solves=0)
    why = {r["id"]: r["why"] for r in out["not_modelled"]}
    assert "no dimensions" in why["abracon-acag0301-2450-t"]
    assert "nobody" not in " ".join(why.values())


def test_a_part_of_the_middle_lies_in_the_middle_of_what_is_clear():
    out = cc.compare_ceramic_antennas([30, 60], [863e6, 870e6], 10, parts=["0868AT43A0020001E"],
                                      clear_width_mm=14, max_solves=0)
    assert out["not_solved"] and not out["not_fitting"]
    thin = cc.compare_ceramic_antennas([30, 60], [863e6, 870e6], 10, parts=["0868AT43A0020001E"],
                                       clear_width_mm=7, max_solves=0)
    assert "with its trace" in thin["not_fitting"][0]["why"]
    m = ce.element_model([50, 30], 10, [7, 2, 0.8], place="centre", clear_mm=12)
    assert m["bodies"][0]["y_mm"] == [2.5, 9.5]


def test_parts_of_one_shape_share_a_solve_and_each_solve_counts(solver):
    out = cc.compare_ceramic_antennas([30, 60], BLE, 8, max_solves=3)
    ids = {r["id"] for r in out["ranked"]}
    assert len(solver) == 3 and {"johanson-2450at18a0100001e", "johanson-2450at18b0100001e"} <= ids
    assert all("used up" in r["why"] for r in out["not_solved"])
    figures = [r["expected_efficiency_pct"] for r in out["ranked"]]
    assert figures == sorted(figures, reverse=True) and out["ranked"][0]["close_to_best"]


def test_what_is_left_of_the_solves_sweeps_the_ground(solver):
    out = cc.compare_ceramic_antennas([30, 48], BLE, 8, parts=["W3006"], max_solves=3,
                                      ground_lengths_mm=[20, 80, 120])
    sweep = out["ground_sweep"]
    assert [r["ground_length_mm"] for r in sweep] == [20, 40, 80]
    assert [r["expected_efficiency_pct"] for r in sweep] == sorted(
        r["expected_efficiency_pct"] for r in sweep)
    assert [r["ground_length_mm"] for r in out["ground_not_solved"]] == [120]
    assert "used up" in out["ground_not_solved"][0]["why"] and not out["not_solved"]


def test_without_solving_it_lists_what_fits_and_what_does_not():
    out = cc.compare_ceramic_antennas([30, 50], BLE, 8, max_solves=0)
    assert out["ok"] and not out["ranked"] and len(out["not_solved"]) >= 6
    assert {p["mpn"] for p in out["not_modelled"]} >= {"TSA5NA2K2G45NS001T"}
    thin = cc.compare_ceramic_antennas([30, 50], BLE, 2.2, max_solves=0)
    assert thin["not_fitting"] and all("does not fit" in r["why"] for r in thin["not_fitting"])
    other = cc.compare_ceramic_antennas([30, 50], BLE, 8, parts=["0868AT43A0020001E"],
                                        max_solves=0)
    assert other["not_fitting"][0]["why"] == "made for 858-878 MHz"


def test_a_solve_that_fails_is_reported_not_ranked(monkeypatch, solver):
    monkeypatch.setattr(est, "emerge_solve", lambda *_a, **_k: {"ok": False, "error": "no memory"})
    out = cc.compare_ceramic_antennas([30, 50], BLE, 8, parts=["W3006"])
    assert out["ok"] and not out["ranked"] and out["not_solved"][0]["why"] == "no memory"
    # nothing was compared: a note says so, and the command line does not read it as done
    assert out["solves_failed"] == 1 and any("NOTHING WAS COMPARED" in n for n in out["notes"])
    assert judge("compare_ceramic_antennas", out)[2] == 3


def test_one_failed_solve_of_several_is_counted(monkeypatch, solver):
    solve, calls = est.emerge_solve, []

    def second_fails(*a, **k):
        calls.append(1)
        return {"ok": False, "error": "no memory"} if len(calls) == 2 else solve(*a, **k)
    monkeypatch.setattr(est, "emerge_solve", second_fails)
    out = cc.compare_ceramic_antennas([30, 50], BLE, 8, max_solves=3)
    assert out["ranked"] and out["solves_failed"] == 1
    assert not any("NOTHING WAS COMPARED" in n for n in out["notes"])
    # what was never tried did not fail
    listed = cc.compare_ceramic_antennas([30, 50], BLE, 8, max_solves=0)
    assert listed["not_solved"] and listed["solves_failed"] == 0
    assert judge("compare_ceramic_antennas", listed)[2] == 0
    asked = cc.compare_ceramic_antennas([30, 50], BLE, 8, ground_lengths_mm=[20, 72], max_solves=0)
    assert [r["ground_length_mm"] for r in asked["ground_not_solved"]] == [20, 72]
    assert all(r["mpn"] for r in asked["not_solved"])


@pytest.mark.parametrize(("kw", "said"), [
    ({"board_mm": [30]}, "board_mm"), ({"band_hz": [2.5e9, 2.4e9]}, "band_hz"),
    ({"band_hz": [1e9, 2.4e9]}, "half an octave"), ({"antenna_depth_mm": 45}, "antenna_depth_mm"),
    ({"parts": ["nope"]}, "not in the catalog"), ({"parts": "W3006"}, "parts"),
    ({"place": "left"}, "place"), ({"clear_width_mm": 99}, "clear_width_mm"),
    ({"ground_lengths_mm": 40}, "ground_lengths_mm"), ({"max_solves": 50}, "max_solves"),
    ({"substrate": "cheese"}, "substrate")])
def test_a_bad_request_is_refused(kw, said):
    out = cc.compare_ceramic_antennas(**{"board_mm": [30, 50], "band_hz": BLE,
                                         "antenna_depth_mm": 8, "max_solves": 0, **kw})
    assert not out["ok"] and said in out["error"]


def test_the_server_registers_it_one_solve_at_a_time():
    from silkrein.server.tools import antenna
    fn = next(f for f in antenna._TOOLS if f.__name__ == "compare_ceramic_antennas")
    assert fn.one_solve_at_a_time and len(fn.__doc__) <= 2000


@pytest.mark.openems
@pytest.mark.skipif(not est.emerge_status()["available"], reason="no EMerge on this machine")
def test_one_vendor_board_solved_for_real():
    part = rig("0868at43")
    got = ce.figures(ce.solve_rig(part, [858e6, 878e6]), [858e6, 878e6])
    row = next(r for r in ce.bench_rows() if r["id"] == part["id"])
    assert got["q"] == pytest.approx(row["q"], rel=0.1)
    assert got["efficiency_pct"] == pytest.approx(row["model_pct"], abs=3)


# --- bandwidth, and the place along the edge (#1086, second round) ---------------------

def test_the_width_of_a_known_q():
    """Tuned to its best, a single resonance holds S = 2 over (S^2 - 1) / 2S of 1/Q: the match
    is set off 50 ohm at the middle so that the edges are at the bar too."""
    bar = 20 * math.log10(1 / 3)                                   # a standing wave of 2
    got = ce.bandwidth_hz(made_up(40.0, x=-1.0), BLE, bar) / 2.44175e9
    assert got == pytest.approx(0.75 / 40, rel=0.05)
    assert ce.bandwidth_hz(made_up(20.0), BLE, bar) > 1.8 * ce.bandwidth_hz(made_up(40.0), BLE, bar)
    assert ce.bandwidth_hz(made_up(40.0), BLE, -6) > ce.bandwidth_hz(made_up(40.0), BLE, -10)


def test_the_bench_gives_each_width_beside_the_vendors():
    rows = [r for r in ce.bench_rows() if r["s11_published_db"] is not None]
    assert len(rows) >= 15 and all(r["width_ratio"] > 0 for r in rows)
    for r in rows:
        lo, hi = r["band_mhz"]
        assert r["width_is"] == "plot" or r["vendor_width_mhz"] == pytest.approx(hi - lo)
        assert r["width_ratio"] == pytest.approx(r["model_width_mhz"] / r["vendor_width_mhz"],
                                                 abs=0.02)
        if r["width_is"] == "floor":                 # two readings of one sweep agree
            short = r["s11_model_db"] > r["s11_published_db"] + 0.3
            assert not short or r["width_ratio"] < 1, r
    high, low = ce.bench_width(2.4e9), ce.bench_width(9e8)
    assert high["n"] + low["n"] == len([r for r in rows if not r["reference_only"]])
    assert low["n_short"] >= low["n"] - 1            # nearly every board reads too narrow


def test_the_clear_window_moves_with_the_part():
    a = ce.element_model([40, 30], 6, [5, 2, 2], edge_mm=0.5, clear_mm=8)
    assert a == ce.element_model([40, 30], 6, [5, 2, 2], edge_mm=0.5, clear_mm=8, at_mm=0.5)
    m = ce.element_model([40, 30], 6, [5, 2, 2], edge_mm=0.5, clear_mm=8, at_mm=6)
    spans = [(p["outer"][0][1], p["outer"][2][1]) for p in m["layers"][0]["base"]]
    assert spans == [(0, 30), (13.5, 30), (0, 5.5)]  # the board, and the ground on both sides
    assert m["bodies"][0]["y_mm"] == [6, 11]
    end = ce.element_model([40, 30], 6, [5, 2, 2], edge_mm=0.5, clear_mm=8, at_mm=24)
    assert end["layers"][0]["base"][-1]["outer"][2][1] == 22       # no further than the board
    whole = ce.element_model([40, 30], 6, [5, 2, 2], at_mm=12.5)
    assert len(whole["layers"][0]["base"]) == 1 and whole["bodies"][0]["y_mm"] == [12.5, 17.5]


def test_a_pocket_has_ground_on_both_sides():
    m = ce.rig_model(rig("w3006"))
    spans = sorted((p["outer"][0][1], p["outer"][2][1]) for p in m["layers"][0]["base"])
    assert spans == [(0, 34.2), (0, 80), (pytest.approx(45.8), 80)]


def test_the_part_is_swept_along_the_edge(solver):
    out = cc.compare_ceramic_antennas([30, 48], BLE, 8, parts=["W3006"], max_solves=5,
                                      ground_lengths_mm=[80], edge_positions_mm=[10, 5, 12])
    assert [r["edge_position_mm"] for r in out["edge_sweep"]] == [0.8, 5, 10]
    assert [r["ground_length_mm"] for r in out["ground_sweep"]] == [40, 80]
    assert all(r["bandwidth_10db_mhz"] > 0 for r in out["edge_sweep"] + out["ranked"])
    assert [body["y_mm"][0] for _g, body in solver] == [pytest.approx(0.8)] * 2 + [10, 5]
    why = out["edge_not_solved"]
    assert [r["edge_position_mm"] for r in why] == [12] and "middle of the edge at 10" in why[0][
        "why"]
    assert len(solver) == 4                          # a place refused takes no solve


def test_places_past_the_solves_are_named(solver):
    out = cc.compare_ceramic_antennas([30, 48], BLE, 8, parts=["W3006"], max_solves=2,
                                      edge_positions_mm=[4, 8])
    assert "used up" in out["edge_not_solved"][0]["why"] and len(out["edge_sweep"]) == 2


def test_the_vendors_network_and_trace_come_with_the_answer(solver):
    out = cc.compare_ceramic_antennas([30, 60], [863e6, 870e6], 10, parts=["0868AT43A0020001E"])
    row = out["ranked"][0]
    assert row["vendor_match"] == "3.9 pF shunt, 18 nH series, 0.3 pF shunt"
    assert row["needs_trace"] and any("does not draw it" in n for n in out["notes"])


def test_the_board_with_a_published_figure_goes_before_a_nearer_one():
    """0900AT43 on a 35 mm ground has a plot and no efficiency; its 70 mm ground has one."""
    assert cc._nearest("johanson-0900at43a0070", 35)["ground_mm"] == [70, 30]


def test_a_part_goes_where_it_fits_and_the_answer_says_so():
    """The vendor's 2.8 mm from the corner leaves no room for the trace on a 25 mm board."""
    out = cc.compare_ceramic_antennas([25, 60], [858e6, 928e6], 10, parts=["0900AT43A0070"],
                                      max_solves=0)
    assert out["not_solved"] and not out["not_fitting"]
    assert any("taken 0.6 mm from the corner" in n for n in out["notes"])    # solved or not
    tight = cc.compare_ceramic_antennas([30, 50], BLE, 8, parts=["2450AT18A0100001E"],
                                        clear_width_mm=4, max_solves=0)
    assert tight["not_fitting"]                  # not pushed onto the board's very edge
    ask = cc._request([25, 60], [858e6, 928e6], 10, "fr4", None, None, None, 0)
    rig_, moved = cc._placed(ask, cc._nearest("johanson-0900at43a0070", 50))
    assert rig_["edge_mm"] < 2.8 and "does not fit where the vendor" in moved
    ask = cc._request([11, 60], [858e6, 878e6], 10, "fr4", None, None, None, 0)
    assert cc._placed(ask, rig("0868at43"))[0]["place"] == "corner"
    with pytest.raises(ValueError, match="does not fit"):        # a place asked for is kept
        cc._placed({**ask, "place": "centre"}, rig("0868at43"))


def test_what_a_sweep_cannot_use_goes_to_the_parts(solver):
    out = cc.compare_ceramic_antennas([30, 50], BLE, 8, max_solves=5,
                                      edge_positions_mm=[13, 13.5, 14])
    assert len(solver) == 5 and len(out["edge_not_solved"]) == 2
    assert all("used up" in r["why"] for r in out["not_solved"])


def test_the_board_as_it_is_is_not_solved_twice(solver):
    out = cc.compare_ceramic_antennas([30, 50], BLE, 8, parts=["2450AT18A0100001E"],
                                      edge_positions_mm=[1, 5], ground_lengths_mm=[42])
    assert len(solver) == 2
    assert [r["ground_length_mm"] for r in out["ground_sweep"]] == [42]
    assert [r["edge_position_mm"] for r in out["edge_sweep"]] == [1, 5]


def test_the_match_is_of_the_nearest_ground_drawn_alike():
    def match(board, band, depth, mpn):
        out = cc.compare_ceramic_antennas(board, band, depth, parts=[mpn], max_solves=0)
        assert len(out["not_solved"]) == 1
        ask = cc._request(board, band, depth, "fr4", None, None, None, 0)
        got = cc._match(cc._nearest(out["not_solved"][0]["id"], ask["ground"]), ask)
        return got["vendor_match"], got["vendor_match_ground_mm"]
    assert match([30, 45], [858e6, 928e6], 10, "0900AT43A0070") == ("2.2 pF shunt", [35, 30])
    assert match([30, 90], [858e6, 928e6], 10, "0900AT43A0070")[1] == [70, 30]
    assert match([20, 50], [1.561e9, 1.602e9], 10, "1575AT43A0040001E") == (None, None)


def test_what_is_clear_moves_along_and_the_answer_says_so(solver):
    out = cc.compare_ceramic_antennas([40, 50], BLE, 8, parts=["2450AT18A0100001E"],
                                      clear_width_mm=10, edge_positions_mm=[15])
    assert any("moved along" in n for n in out["notes"])
    out = cc.compare_ceramic_antennas([40, 50], BLE, 8, parts=["2450AT18A0100001E"],
                                      clear_width_mm=10, edge_positions_mm=[0.2])
    assert out["edge_sweep"] and not any("moved along" in n for n in out["notes"])


def test_a_place_that_cannot_be_says_so_whatever_is_left(solver):
    out = cc.compare_ceramic_antennas([30, 48], BLE, 8, parts=["W3006"], max_solves=1,
                                      edge_positions_mm=[12])
    assert "middle of the edge" in out["edge_not_solved"][0]["why"]


def test_the_widest_part_is_named_beside_the_most_efficient(solver):
    rows = cc.compare_ceramic_antennas([30, 50], BLE, 8, max_solves=12)["ranked"]
    widest = max(rows, key=lambda r: r["bandwidth_10db_mhz"])
    assert widest["bandwidth_rank"] == 1


def test_a_network_the_vendor_has_changed_is_named(solver):
    out = cc.compare_ceramic_antennas([30, 60], [902e6, 928e6], 10, parts=["0915AT43A0026001E"])
    assert any("4.7 nH inductor" in n for n in out["notes"])


def test_the_corner_the_tool_proposes_passes_the_mounting_rule(tmp_path):
    """Every part on its vendor's own board, at the place ``next`` would name."""
    from silkrein.em.openems.chip_antenna_static import (
        emit_chip_antenna_board,
        evaluate_chip_antenna,
    )
    seen = set()
    for r in ce.load_rigs():
        mpn, place = CATALOG[r["id"]]["mpn"], "corner" if r["place"] == "corner" else "end"
        if (mpn, place) in seen:
            continue
        seen.add((mpn, place))
        b = emit_chip_antenna_board(mpn, tmp_path / "b.kicad_pcb", matching=False, position=place,
                                    board_mm=[r["ground_mm"][0] + r["strip_mm"], r["ground_mm"][1]])
        rule = evaluate_chip_antenna(b["path"], mpn, "AE1")["rules"]["chip_mounting_location"]
        assert rule["status"] in ("pass", "skipped"), (mpn, place, rule["note"])
    assert len(seen) >= 12


def test_the_note_on_what_moved_is_of_the_part_that_was_swept(monkeypatch):
    """A solve the sweep cannot use goes to a part that turns out surer, and lies further in."""
    def solve(model, *, f0_hz, **_kw):
        size = model["bodies"][0]
        standing = size["y_mm"][1] - size["y_mm"][0] < 3
        return made_up(5.0 if standing else 60.0, f0=f0_hz)
    monkeypatch.setattr(est, "emerge_solve", solve)
    monkeypatch.setattr(est, "emerge_status", lambda: {"available": True})
    out = cc.compare_ceramic_antennas(
        [60, 100], [858e6, 878e6], 12, clear_width_mm=40, max_solves=3,
        parts=["0830AT54A2200001E", "0868AT43A0020001E"], edge_positions_mm=[5, 29])
    assert {r["mpn"] for r in out["edge_sweep"]} == {"0830AT54A2200001E"}
    assert out["ranked"][0]["mpn"] == "0868AT43A0020001E"        # solved after the sweep
    assert any("moved along" in n for n in out["notes"])


@pytest.mark.parametrize(("mpn", "band", "words"), [
    ("ANT3216LL00R2400A", BLE, "prints no values"),
    ("1575AT43A0040001E", [1.561e9, 1.602e9], "prints no values"),
])
def test_a_network_the_vendor_does_not_print_is_said(solver, mpn, band, words):
    out = cc.compare_ceramic_antennas([40, 80], band, 10, parts=[mpn])
    assert out["ranked"][0]["vendor_match"] is None
    assert any(mpn in n and words in n for n in out["notes"])
    assert "vendor's matching network in" not in out["next"][0]
    assert "leave room for a matching network" in out["next"][0]


def test_a_board_without_a_matching_part_is_not_told_to_draw_one():
    """1575AT43 CE1, the vendor's small board."""
    assert "has no matching part" in cc._draw_match("none")
    assert "vendor's matching network in" in cc._draw_match("1.5 nH shunt")


@pytest.mark.parametrize(("mpn", "band", "depth", "words"), [
    ("2450AT18A0100001E", BLE, 8, "the vendor's arrangement as a board"),
    ("0868AT43A0020001E", [858e6, 878e6], 10, "stands the chip out from the ground"),
    ("0830AT54A2200001E", [824e6, 960e6], 10, "feeds it at the corner"),
])
def test_the_emitted_board_is_the_vendors_only_where_it_is(mpn, band, depth, words):
    out = cc.compare_ceramic_antennas([60, 100], band, depth, parts=[mpn], max_solves=0)
    assert words in out["next"][0]
    assert ("the vendor's arrangement" in out["next"][0]) == (depth == 8)


@pytest.mark.parametrize(("board", "asked"), [
    ([30, 50], {"place": "centre"}),                          # its vendor has it in the corner
    ([30, 50], {"clear_width_mm": 4.5}),                      # moved nearer to the corner to fit
])
def test_a_chip_taken_from_its_vendors_place_is_not_called_the_vendors(board, asked):
    def said(**kw):
        return cc.compare_ceramic_antennas(board, BLE, 8, parts=["2450AT18A0100001E"],
                                           max_solves=0, **kw)["next"][0]
    assert "the vendor's arrangement" in said() and "the vendor's arrangement" in said(
        place="corner")
    assert "not at the place its vendor has it" in said(**asked)


@pytest.mark.parametrize("place", [None, "corner", "centre"])
def test_a_pocket_inside_the_edge_is_not_the_boards_corner(place):
    """W3006's vendor has it in the corner of a pocket, 34 mm along an 80 mm edge."""
    out = cc.compare_ceramic_antennas([30, 50], BLE, 8, parts=["W3006"], max_solves=0, place=place)
    assert "not at the place its vendor has it" in out["next"][0]

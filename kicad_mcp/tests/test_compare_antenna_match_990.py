"""#990: ideal, buyable and own parts side by side, on a catalogue made here."""
from __future__ import annotations

import functools
import json
from pathlib import Path

import numpy as np
import pytest
from silkrein.analysis.authoring.touchstone import write_touchstone
from silkrein.em.openems import match_compare as mc
from silkrein.em.openems import match_part_data as mpd
from silkrein.em.openems import match_supply as ms
from silkrein.em.openems import match_tuner as mt
from silkrein.em.openems.match_compare import compare_antenna_match
from silkrein.em.openems.match_tool import apply_antenna_match, tune_antenna_match
from silkrein.parts.footprints.jlc_series import JlcSeries

from tests.test_jlc_series_990 import Pages, hit
from tests.test_match_tuner_tool import BLE, as_sweep, rlc, ufl_board

STACK = {"h_mm": 1.0, "eps_r": 4.4}
ANT = as_sweep(rlc(18.0, 9.0, 2.62e9))
E24 = (1.0, 1.2, 1.5, 1.8, 2.2, 2.7, 3.3, 3.9, 4.7, 5.6, 6.8, 8.2)


def _n(v, mark):
    return f"{v:.1f}".replace(".", mark)


def catalogue():
    """Wire-wound dearer and tighter than multilayer, and one capacitor series."""
    rows = [hit(f"LQW15AN{_n(v, 'N')}B00D", code=f"C1{i}", price=0.10)
            for i, v in enumerate(E24)]
    rows += [hit(f"LQG15HS{_n(v, 'N')}S02D", code=f"C2{i}", price=0.02)
             for i, v in enumerate(E24)]
    rows += [hit(f"GJM1555C1H{_n(v, 'R')}WB01D", code=f"C3{i}", price=0.08)
             for i, v in enumerate(E24)]
    return rows


class Shop(Pages):
    """Answers a series by its prefix, as the endpoint does."""

    def __call__(self, body):
        every, self.hits = self.hits, [
            h for h in self.hits if h["componentModelEn"].startswith(body["keyword"])]
        try:
            return super().__call__(body)
        finally:
            self.hits = every


@pytest.fixture
def shop(tmp_path, monkeypatch):
    monkeypatch.setattr("silkrein.parts.footprints.jlc_catalog._MIN_REQUEST_INTERVAL_S", 0.0)
    for name in ("DIGIKEY_CLIENT_ID", "DIGIKEY_CLIENT_SECRET", "MOUSER_API_KEY"):
        monkeypatch.delenv(name, raising=False)

    def stock(hits, **kw):
        pages = Shop(hits, **kw)
        monkeypatch.setattr(ms, "JlcSeries", functools.partial(
            JlcSeries, transport=pages, cache_dir=tmp_path / "cache", sleep=lambda _s: None))
        return pages
    return stock


def compare(ant=ANT, bands=BLE, **kw):
    return compare_antenna_match(ant, bands, **{"topology": "pi", "stack": STACK,
                                                "suppliers": ["jlcpcb"], **kw})


def s2p(path, z, f, how="series"):
    s = np.empty((f.size, 2, 2), complex)
    if how == "series":
        s[:, 0, 0] = s[:, 1, 1] = z / (z + 100.0)
        s[:, 0, 1] = s[:, 1, 0] = 100.0 / (z + 100.0)
    else:
        s[:, 0, 0] = s[:, 1, 1] = -50.0 / (50.0 + 2.0 * z)
        s[:, 0, 1] = s[:, 1, 0] = 2.0 * z / (50.0 + 2.0 * z)
    write_touchstone(path, f, s)
    return str(path)


# --- the three sets -------------------------------------------------------------

def test_ideal_buyable_and_own_side_by_side(shop):
    shop(catalogue())
    out = compare(own_parts=["LQG15HS3N3S02D"])
    assert out["ok"] and out["verdict"] == "match_meets_bar", out
    ideal, options = out["ideal"], out["buyable"]["options"]
    assert ideal["same_values_built"]["s11_worst_db"] > ideal["s11_worst_db"]
    assert options[0]["chosen_for"][0] == "recommended" and options[0]["meets_bar"]
    for o in options:
        assert o["parts"] and set(o["parts"]) <= set(o["values"])
        for slot, p in o["parts"].items():
            assert p["basis"] == "typical" and p["jlcpcb"]["assembly_stock"] == 1000
            assert o["assignments"][slot] == {"value": p["value"], "mpn": p["mpn"],
                                              "lcsc": p["jlcpcb"]["lcsc"]}
        assert o["versus_ideal"]["delivered_db"] == pytest.approx(
            ideal["delivered_worst_db"] - o["delivered_worst_db"], abs=0.002)
    assert "LQG15HS3N3S02D" in {p["mpn"] for p in out["own"]["parts"].values()}
    assert out["comparison"][0]["set"].startswith("ideal")
    assert len(out["comparison"]) == len(options) + 2 == len(out["tradeoffs"])
    json.dumps(out)


def test_each_reason_is_true_of_its_option(shop):
    shop(catalogue())
    seen: set = set()
    for ant, bands in ((ANT, BLE),
                       (as_sweep(rlc(14.0, 6.0, 2.75e9)), [[2.3e9, 2.7e9]])):
        options = compare(ant, bands)["buyable"]["options"]
        lead = options[0]
        by = {why: o for o in options for why in o["chosen_for"]}
        seen |= set(by)

        def order(o):
            got = o["cost"]["order_usd_per_board"]
            assert got == pytest.approx(o["cost"]["parts_usd_per_board"]
                                        + o["cost"]["loading_fee_usd_per_order"] / 100)
            return got
        if "lowest part cost" in by:
            assert order(by["lowest part cost"]) == min(map(order, options)) < order(lead)
        if "most power" in by:
            assert by["most power"]["delivered_worst_db"] == max(
                o["delivered_worst_db"] for o in options)
        if "fewest parts" in by:
            assert by["fewest parts"]["n_parts"] == min(o["n_parts"] for o in options)
        if "most boards pass" in by:
            assert by["most boards pass"]["tolerance"]["yield_at_bar"] == max(
                o["tolerance"]["yield_at_bar"] for o in options)
        if lead["meets_bar"]:
            assert all(o["meets_bar"] for o in options if o["chosen_for"] != ["most power"])
    assert seen >= {"recommended", "lowest part cost", "most power"}, seen


def test_the_verdict_is_of_the_best_network_shown(shop):
    shop(catalogue())
    out = compare(as_sweep(rlc(14.0, 9.0, 2.8e9)), [[2.3e9, 2.6e9]])
    best = min(r["s11_worst_db"] for r in out["comparison"][1:])
    assert best > -10 and out["verdict"] != "match_meets_bar"
    assert any(f"{best:g}" in w or "TUNE" in w for w in out["warnings"])
    (of,) = [r for r in out["comparison"] if r["set"] == out["verdict_of"]]
    assert of["s11_worst_db"] == best
    good = compare(as_sweep(np.full(201, 48.0 + 1j)))
    assert good["verdict"] == "bypass_meets_bar"
    assert good["buyable"]["options"][0]["cost"]["parts_usd_per_board"] == 0


def test_only_stock_for_the_order_counts(shop):
    rows = catalogue()
    for h in rows:
        if h["componentModelEn"].startswith("LQW15AN"):
            h["stockCount"] = 500
    shop(rows)
    out = compare(boards=200)                        # 200 boards x 3 slots
    assert {s["series"]: s["part_numbers_in_stock"] for s in out["buyable"]["series"]} == {
        "LQW15AN": 0, "LQG15HS": 12, "GJM1555C1H": 12}
    assert all(not p["mpn"].startswith("LQW") for o in out["buyable"]["options"]
               for p in o["parts"].values())
    none = compare(boards=100_000)
    assert not none["buyable"]["ok"] and "in stock" in none["buyable"]["error"]


def test_parts_all_too_near_their_self_resonance_are_no_choice(shop):
    """#1097: this was ``ok`` with a recommended network of no parts."""
    shop([hit("LQG15HS82NJ02D", code="C1", price=0.02)])
    out = compare()
    assert out["ok"] and not out["buyable"]["ok"] and not out["buyable"]["options"]
    assert "self-resonance" in out["buyable"]["error"]


def test_a_shop_that_does_not_answer_leaves_the_rest_standing(shop):
    shop(catalogue(), dies_at=1)
    out = compare(own_parts=[{"value": "3.3nH"}])
    assert out["ok"] and not out["buyable"]["ok"] and "unreachable" in out["buyable"]["error"]
    assert out["own"]["ok"] and out["ideal"]["meets_bar"]
    assert any("no part in stock was looked at" in w for w in out["warnings"])
    assert not any("values only" in w for w in out["warnings"])
    alone = compare(suppliers=[])
    assert alone["buyable"]["options"] == [] and "not in suppliers" in alone["buyable"]["error"]
    assert alone["typical"]["values"] and len(alone["comparison"]) == 2
    assert any("not in suppliers" in w for w in alone["warnings"])
    assert any("values only" in w for w in alone["warnings"])
    assert alone["verdict_of"] == "typical parts (values only)"
    assert out["verdict_of"] == "your parts"
    assert alone["typical"]["values"] == tune_antenna_match(
        ANT, BLE, topology="pi", stack=STACK)["best"]["values"]


def test_no_key_is_said_and_a_keyless_run_asks_nobody_else(shop, monkeypatch):
    shop(catalogue())
    asked = []

    def supply(mpn, *, sources, limit):
        asked.append(mpn)
        return {"sources": {"digikey": {"skipped": "no key"},
                            "mouser": {"returned": 1}},
                "offers": [{"source": "mouser", "mpn": mpn, "unit_price": 0.1, "stock": 5,
                            "display_only": True, "attribution": "Mouser"},
                           {"source": "mouser", "mpn": mpn + "X", "unit_price": 0.01}]}
    monkeypatch.setattr(ms, "resolve_supply", supply)
    out = compare(suppliers=["jlcpcb", "digikey", "mouser"])
    assert out["not_asked"] == {"digikey": "no key"}
    assert out["display_only"] and out["attribution"] == "Mouser"
    rows = [p for o in out["buyable"]["options"] for p in o["parts"].values()]
    assert all(len(p["offers"]) == 1 for p in rows)
    assert sorted(asked) == sorted({p["mpn"] for p in rows})
    # Mouser's figures are shown, never put in what is written to a board.
    assert "0.1" not in json.dumps([o["assignments"] for o in out["buyable"]["options"]])


# --- a part the user brings -----------------------------------------------------

def test_a_makers_file_is_the_part_itself(shop, tmp_path):
    shop([])
    f = np.linspace(50e6, 6e9, 400)
    lossy = 6.0 + 2j * np.pi * f * 3.3e-9
    path = s2p(tmp_path / "part.s2p", lossy, f)
    poor = compare(own_parts=[{"s2p": path, "slot": "series"}])["own"]
    good = compare(own_parts=[{"value": "3.3nH", "slot": "series"}])["own"]
    assert poor["parts"]["series"]["basis"] == "measured"
    assert good["parts"]["series"]["basis"] == "typical"
    assert poor["values"]["series"] == good["values"]["series"] == "3.3nH"
    assert poor["delivered_worst_db"] < good["delivered_worst_db"] - 0.1


@pytest.mark.parametrize("how", ["series", "shunt"])
@pytest.mark.parametrize(("kind", "value", "family"), [
    ("L", 1e-9, "multilayer"), ("L", 22e-9, None), ("C", 0.3e-12, None), ("C", 10e-12, None)])
def test_a_file_gives_back_the_part_it_was_made_from(tmp_path, how, kind, value, family):
    f = np.linspace(50e6, 7e9, 500)
    part = mpd.typical(kind, value, family)
    got = mpd.measured(s2p(tmp_path / "p.s2p", part.curve(f, value), f, how),
                       need_hz=(2.4e9, 2.5e9))
    assert got.kind == kind and got.value_si == pytest.approx(value, rel=0.04)
    at = np.array([2.4e9, 2.45e9])
    np.testing.assert_allclose(got.curve(at, got.value_si), part.curve(at, value), rtol=2e-3)
    more = got.curve(at, got.value_si * 1.05) - got.curve(at, got.value_si)
    assert (np.sign(more.imag) == 1).all()


@pytest.mark.parametrize(("spec", "says"), [
    ({"s2p": "part.s2p", "value": "3.3pF"}, "measures an inductor"),
    ({"s2p": "part.s2p", "value": "10nH"}, "another part's file"),
    ({"s2p": "short.s2p"}, "covers"),
    ({"s2p": "pad.s2p"}, "neither"),
    ({"s2p": "gone.s2p"}, "gone.s2p"),
    ({"mpn": "0402HP-3N3XJLW"}, "give its value"),
    ({"mpn": "LQG15HS3N3S02D", "value": "3.9nH"}, "not the 3.9nH"),
    ({"value": "0R"}, "no inductor or capacitor"),
    ({"value": "3.3nH", "q": 30}, "q_hz"),
    ({"value": "3.3nH", "srf_hz": 4e9}, "srf_hz goes with q"),
    ({"value": "1.2pF", "q": 200, "q_hz": 1e9}, "for a capacitor give its s2p"),
    ({"value": "100nH", "q": 30, "q_hz": 1e9, "srf_hz": 9e8}, "at or over"),
    ({"value": "3.3nH", "tolerance": "0.1 pF"}, "±0.1 nH"),
    ({"value": "3.3nH", "slot": "series_antenna"}, "slots"),
    ({"value": "3.3nH", "tolerance": "tight"}, "tolerance"),
    ({"value": "3.3nH", "size": "0402"}, "unknown key"),
    ({}, "needs mpn, value or s2p"),
    (3, "part number or a dict"),
])
def test_an_own_part_that_cannot_be_used_says_why(shop, tmp_path, spec, says):
    shop(catalogue())
    f = np.linspace(50e6, 6e9, 200)
    s2p(tmp_path / "part.s2p", 0.5 + 2j * np.pi * f * 3.3e-9, f)
    g = np.linspace(50e6, 1e9, 200)
    s2p(tmp_path / "short.s2p", 0.5 + 2j * np.pi * g * 3.3e-9, g)
    write_touchstone(tmp_path / "pad.s2p", f, np.tile([[0.7, 0.1], [0.1, 0.7]], (200, 1, 1)))
    if isinstance(spec, dict) and "s2p" in spec:
        spec = {**spec, "s2p": str(tmp_path / spec["s2p"])}
    out = compare(own_parts=[spec])
    assert out["ok"] and out["buyable"]["options"]
    assert not out["own"]["ok"] and says in out["own"]["error"], out["own"]


def test_an_unknown_part_number_with_figures_in_the_catalogue(shop):
    shop([*catalogue(), hit("SDCL1005C3N3BTDF", Inductance="3.3nH", Tolerance="±0.1nH",
                            stock=0, **{"Q @ Frequency": "8@100MHz",
                                        "Frequency - Self Resonant": "6GHz"})])
    own = compare(own_parts=["SDCL1005C3N3BTDF"])["own"]
    (part,) = [p for p in own["parts"].values() if p["mpn"] == "SDCL1005C3N3BTDF"]
    assert part["basis"] == "datasheet" and part["tolerance"] == "±0.1 nH"
    assert part["jlcpcb"]["assembly_stock"] == 0
    assert any("0 in stock" in n for n in own["notes"])


@pytest.mark.parametrize(("value", "q", "q_hz", "srf_hz"), [
    (3.3e-9, 8, 1e8, 6e9), (22e-9, 60, 1.7e9, 3.8e9), (27e-9, 40, 9e8, 1.6e9)])
def test_figures_give_the_stated_q(value, q, q_hz, srf_hz):
    d = mpd.from_figures(value, q=q, q_hz=q_hz, srf_hz=srf_hz, dcr_ohm=0.1)
    z = d.curve(np.array([q_hz]), value)[0]
    assert z.imag / z.real == pytest.approx(q, rel=0.01)
    assert d.srf_hz == pytest.approx(srf_hz, rel=0.01)


def test_the_callers_figures_go_before_the_family_and_the_listings_do_not(shop):
    shop([hit("LQG15HS3N3S02D", Inductance="3.3nH", **{"Q @ Frequency": "8@100MHz"})])
    own = {"mpn": "LQG15HS3N3S02D"}
    ask = {"need_hz": (2.4e9, 2.5e9), "suppliers": ["jlcpcb"]}
    assert ms.own_part(own, **ask)[0].data.basis == "typical"
    mine = ms.own_part({**own, "q": 5, "q_hz": 1e8, "srf_hz": 4e9}, **ask)[0].data
    assert mine.basis == "datasheet" and mine.srf_hz == pytest.approx(4e9, rel=0.01)
    assert mine.tolerance == (0.0, 0.3e-9)


# --- a maker's file, up to its resonance and past it ----------------------------

WIDE = np.linspace(0.1e9, 20e9, 400)


@pytest.mark.parametrize(("kind", "value", "family"), [
    ("L", 22e-9, "multilayer"), ("L", 12e-9, "multilayer"), ("L", 47e-9, None),
    ("C", 10e-12, None), ("C", 18e-12, None), ("C", 100e-12, None)])
def test_a_resonance_inside_the_file_does_not_bend_the_value(tmp_path, kind, value, family):
    part = mpd.typical(kind, value, family)
    got = mpd.measured(s2p(tmp_path / "p.s2p", part.curve(WIDE, value), WIDE),
                       need_hz=(0.86e9, 0.87e9))
    assert got.value_si == pytest.approx(value, rel=0.02)


def test_a_resonance_past_the_end_of_the_file_is_still_named(shop, tmp_path):
    shop([])
    f = np.linspace(50e6, 2.6e9, 300)
    w = 2j * np.pi * f
    c = 1.0 / ((2 * np.pi * 2.7e9) ** 2 * 22e-9)
    path = s2p(tmp_path / "p.s2p", 1.0 / (1.0 / (2.0 + w * 22e-9) + w * c), f)
    assert mpd.measured(path, need_hz=(2.4e9, 2.5e9)).srf_hz == pytest.approx(2.7e9, rel=0.01)
    notes = compare(own_parts=[{"s2p": path}])["own"]["notes"]
    assert any("as measured" in n for n in notes), notes
    assert mpd.typical("C", 10e-9).srf_hz == pytest.approx(89e6, rel=0.12)


@pytest.mark.parametrize("f_end", [3.0e9, 6e9])
def test_a_measured_inductor_off_its_value_keeps_its_own_capacitance(tmp_path, f_end):
    c = 1.0 / ((2 * np.pi * 3.4e9) ** 2 * 12e-9)

    def z(f, v):
        w = 2j * np.pi * f
        return 1.0 / (1.0 / (2.0 + w * v) + w * c)
    f = np.linspace(50e6, f_end, 1200)
    got = mpd.measured(s2p(tmp_path / "p.s2p", z(f, 12e-9), f), value_si=12e-9,
                       need_hz=(2.4e9, 2.5e9))
    at = np.array([2.4e9, 2.45e9, 2.5e9])
    np.testing.assert_allclose(got.curve(at, 13.2e-9), z(at, 13.2e-9), rtol=0.01)


def test_a_part_keeps_one_circuit_through_its_tolerance():
    f = np.array([5.5e9])
    for value, family in ((2.4e-9, "multilayer"), (4.3e-9, "wire-wound")):
        data = mpd.typical("L", value, family)
        z = np.array([data.curve(f, v)[0] for v in np.linspace(0.88, 1.12, 49) * value])
        assert (np.diff(z.imag) > 0).all() and np.ptp(z.real) < 0.7 * z.real.max()


def test_a_file_without_a_value_is_graded_as_it_was_measured(tmp_path):
    f = np.linspace(50e6, 6e9, 1200)
    z = 0.4 + 2j * np.pi * f * 3.3178e-9
    path = s2p(tmp_path / "p.s2p", z, f)
    part, _slot, _notes = ms.own_part({"s2p": str(path)}, need_hz=(2.4e9, 2.5e9), suppliers=[])
    at = np.linspace(2.4e9, 2.5e9, 11)
    got = part.data.curve(at, part.value_si)
    assert part.label == "3.32nH"
    assert np.abs(got / np.interp(at, f, z) - 1.0).max() < 1e-4


def test_a_file_cannot_make_power(shop, tmp_path):
    shop([])
    f = np.linspace(50e6, 6e9, 400)
    path = s2p(tmp_path / "p.s2p", -2.0 + 1.0 / (2j * np.pi * f * 1e-12), f)
    own = compare(as_sweep(np.full(201, 10.0) + 2j * np.pi * np.linspace(2e9, 3e9, 201) * 4.2e-9),
                  own_parts=[{"s2p": path, "slot": "series"}])["own"]
    assert own["ok"] and own["delivered_worst_db"] <= 0
    assert "negative" in own["parts"]["series"]["basis_note"]


def test_a_band_between_two_file_points_is_still_checked(tmp_path):
    f = np.linspace(10e6, 3e9, 300)
    path = s2p(tmp_path / "p.s2p", -15.0 + 2j * np.pi * f * 22e-9, f)
    with pytest.raises(ValueError, match="reads negative"):
        mpd.measured(path, need_hz=(433.05e6, 434.79e6))
    assert "taken as zero" in mpd.measured(path, need_hz=(2.455e9, 2.455e9)).note


def test_a_files_tolerance_is_read_for_what_the_file_is(shop, tmp_path):
    shop([])
    f = np.linspace(50e6, 6e9, 300)
    path = s2p(tmp_path / "p.s2p", 0.2 + 1.0 / (2j * np.pi * f * 1.2e-12), f)
    own = compare(own_parts=[{"s2p": path, "tolerance": "±0.05 pF"}])["own"]
    assert "±0.05 pF" in {p["tolerance"] for p in own["parts"].values()}
    wrong = compare(own_parts=[{"s2p": path, "tolerance": "0.1 nH"}])["own"]
    assert not wrong["ok"] and "±0.1 pF" in wrong["error"]


# --- money and stock ------------------------------------------------------------

def test_every_stocked_value_is_offered(shop):
    """A dear 2.6 nH beside a cheap 2.7 nH: closeness is no reason to drop either."""
    shop([hit("LQW15AN2N6B00D", code="C1", price=0.3), hit("LQG15HS2N7S02D", code="C2")])
    pools = ms.buyable([2.5e9], mt.Rig(), boards=10, slots=3)
    assert [p.label for p in pools.cheapest] == [p.label for p in pools.closest] == [
        "2.6nH", "2.7nH"]


def test_stock_under_the_minimum_quantity_cannot_be_bought(shop):
    rows = [hit("LQW15AN2N3G80D", code="C1", stock=4), hit("LQW15AN3N3G80D", code="C2", stock=5)]
    shop([{**h, "leastPatchNumber": 5, "minPurchaseNum": 5} for h in rows])
    assert [p.label for p in ms.buyable([2.5e9], mt.Rig(), boards=1, slots=3).closest] == ["3.3nH"]


def test_one_number_in_two_slots_is_bought_together(shop):
    shop([*(h for h in catalogue() if h["componentModelEn"] != "GJM1555C1H1R2WB01D"),
          hit("GJM1555C1H1R2WB01D", code="C9", price=0.08, stock=100)])
    spec = [{"mpn": "GJM1555C1H1R2WB01D", "slot": s} for s in ("shunt_source", "shunt_antenna")]
    own = compare(boards=60, own_parts=spec)["own"]
    each = {s: p["jlcpcb"]["unit_price_usd"] for s, p in own["parts"].items()}
    assert each["shunt_source"] == each["shunt_antenna"] == 0.04         # 120 pieces' tier
    assert own["cost"]["parts_usd_per_board"] == pytest.approx(sum(each.values()))
    assert any("100 in stock at JLCPCB, 120 needed" in n for n in own["notes"])


def test_the_minimum_quantity_counts_in_the_choice():
    def part(moq, price):
        row = {"lcsc": f"C{moq}", "library_type": "extended", "preferred": False,
               "assembly_moq": moq,
               "price_tiers": [{"qty_from": 1, "qty_to": None, "unit_price": price}]}
        return mt.make_part("L", 2e-9)._replace(
            data=mpd.PartData("L", 2e-9, "typical", "", None, row=row))
    few, many = [part(5, 0.06)], [part(20, 0.02)]
    assert ms.order_cost(few, 2) == pytest.approx((0.30 + 3) / 2)
    assert ms.order_cost(few, 2) < ms.order_cost(many, 2)
    assert ms.order_cost(few, 100) > ms.order_cost(many, 100)


@pytest.mark.parametrize(("kind", "fee"), [("extended", 3.0), (None, 3.0), ("basic", 0.0)])
def test_a_part_of_unknown_type_is_not_taken_for_free_of_the_loading_fee(kind, fee):
    row = {"lcsc": "C1", "library_type": kind, "preferred": False, "assembly_moq": 1,
           "price_tiers": [{"qty_from": 1, "qty_to": None, "unit_price": 0.01}]}
    part = mt.make_part("L", 2e-9)._replace(
        data=mpd.PartData("L", 2e-9, "typical", "", None, row=row))
    assert ms.bill([part], 10)["loading_fee_usd_per_order"] == fee
    assert ms.order_cost([part], 10) == pytest.approx(0.01 + fee / 10)


def test_a_match_few_boards_hold_is_said(shop):
    shop(catalogue())
    s11 = compare()["buyable"]["options"][0]["s11_worst_db"]
    out = compare(bar_db=round(s11 + 0.02, 2))
    lead = out["buyable"]["options"][0]
    assert lead["meets_bar"] and lead["tolerance"]["yield_at_bar"] < 0.9, lead
    assert any("of boards hold" in w and w.startswith("only") for w in out["warnings"])


def test_a_supplier_that_fails_once_was_asked(shop, monkeypatch):
    shop(catalogue())
    monkeypatch.setattr(ms, "resolve_supply", lambda mpn, *, sources, limit: {
        "sources": {"digikey": {"error": "HTTP 429"}}, "offers": []})
    out = compare(suppliers=["jlcpcb", "digikey"])
    assert "not_asked" not in out
    assert any("digikey did not answer" in w and "429" in w for w in out["warnings"])


# --- what the answer must say ---------------------------------------------------

def test_the_cautions_of_the_tuner_are_given_here_too(shop):
    shop([*catalogue(), *(hit(f"LQW15AN{v}NG00D", code=f"C4{v}") for v in (27, 39, 47, 56, 62))])
    f = np.linspace(400e6, 470e6, 201)
    x = -200.0 * 434.5e6 / f
    ant = as_sweep(5.0 + 1j * x, f)
    out = compare(ant, [[433e6, 436e6]])
    assert any("burn" in w for w in out["warnings"]), out["comparison"]
    assert all("notes" in o for o in out["buyable"]["options"])


@pytest.mark.parametrize("topology", [None, "pi"])
def test_0402_parts_are_not_offered_for_0603_pads(shop, tmp_path, topology):
    shop(catalogue())
    pcb = ufl_board(tmp_path)
    pcb.write_text(pcb.read_text().replace('"lib:L1"', '"lib:L_0603_1608Metric"'))
    out = compare_antenna_match(ANT, BLE, pcb_path=str(pcb), antenna_ref="J1",
                                topology=topology, suppliers=["jlcpcb"])
    assert not out["buyable"]["ok"] and "L1 is 0603" in out["buyable"]["error"]
    assert any("0603" in w for w in out["warnings"])


def test_sizes_that_cannot_be_checked_are_said(shop, tmp_path):
    shop(catalogue())
    out = compare_antenna_match(ANT, BLE, pcb_path=str(ufl_board(tmp_path)), topology="pi",
                                suppliers=["jlcpcb"])
    assert out["buyable"]["ok"] and any("sizes on the board were not" in w
                                        for w in out["warnings"])


def test_ideal_has_no_largest_value_and_the_best_s11(shop):
    shop([hit("LQG15HS82NJ02D", code="C1"), hit("LQG15HSR27J02D", code="C2"), *catalogue()])
    f = np.linspace(160e6, 178e6, 201)
    for r, x, f0, layout in ((20.0, -350.0, 169e6, "l"), (13.0, 127.0, 169e6, "l")):
        ant = as_sweep(r + 1j * x * (f0 / f if x < 0 else f / f0), f)
        out = compare(ant, [[f0 * 0.995, f0 * 1.005]], topology=layout)
        for o in out["buyable"]["options"]:
            assert o["versus_ideal"]["delivered_db"] > -0.03, o
            assert o["versus_ideal"]["s11_db"] > -0.5, o


def test_ideal_is_not_beaten_for_want_of_a_tenth_of_a_picofarad(shop):
    shop([*catalogue(), hit("GJM1555C1HR10WB01D", code="C50")])
    out = compare(as_sweep(rlc(260.0, 9.0, 2.75e9)))
    for o in out["buyable"]["options"]:
        assert o["versus_ideal"]["delivered_db"] > -0.1
    ideal = {"s11_worst_db": -10.0, "same_values_built": {"s11_worst_db": -9.0}}
    row = {"s11_worst_db": -11.0, "versus_ideal": {"delivered_db": -0.04},
           "cost": {"parts_usd_per_board": None}, "tolerance": {"yield_at_bar": 1.0}}
    assert "0.04 dB more power than ideal" in mc._tradeoffs(ideal, [("x", row)], -10.0)[1]


def test_two_own_parts_and_their_own_tolerance(shop):
    shop(catalogue())
    out = compare(own_parts=["LQG15HS3N3S02D", {"value": "1.2pF", "tolerance": "10 %"}])
    placed = {p["value"]: p for p in out["own"]["parts"].values()}
    assert {"3.3nH", "1.2pF"} <= set(placed) and placed["1.2pF"]["tolerance"] == "±10 %"
    assert set(out["own"]["cost"].values()) == {None}
    assert any("no price" in t for t in out["tradeoffs"])


def test_a_parts_own_tolerance_drives_the_yield():
    f = np.linspace(2.4e9, 2.5e9, 11)
    z = rlc(18.0, 9.0, 2.62e9, f)
    tol = {"c_pct": 5.0, "c_pf": 0.1, "l_pct": 5.0, "l_nh": 0.1}

    def spread(own):
        data = mpd.typical("L", 3.3e-9, tolerance=own)
        part = mt.make_part("L", 3.3e-9)._replace(data=data)
        run = mt.tolerance_run(f, z, ("series",), (part,), mt.Rig(), tol, bar_db=-10, n=500,
                               seed=1)
        return run["delivered_worst_db_p5"]
    assert spread((0.0, 0.05e-9)) > spread(None) > spread((30.0, 0.0))


# --- arguments ------------------------------------------------------------------

@pytest.mark.parametrize(("kw", "says"), [
    ({"suppliers": ["lcsc"]}, "unknown supplier"),
    ({"suppliers": "jlcpcb"}, "suppliers is a list"),
    ({"boards": 0}, "boards"),
    ({"boards": True}, "boards"),
    ({"own_parts": "LQG15HS3N3S02D"}, "own_parts is a list"),
    ({"own_parts": ["a", "b", "c", "d"]}, "at most 3"),
    ({"topology": "ring"}, "ring"),
    ({"bar_db": 3}, "bar_db"),
])
def test_bad_arguments_are_refused_before_anybody_is_asked(shop, kw, says):
    pages = shop(catalogue())
    out = compare(**kw)
    assert out["ok"] is False and says in out["error"]
    assert pages.bodies == []


# --- onto the board -------------------------------------------------------------

def test_a_choice_goes_onto_the_board_with_its_part_numbers(shop, tmp_path):
    shop(catalogue())
    pcb = ufl_board(tmp_path, props='\t\t(property "MPN" "OLD"\n\t\t\t(at 0 2 0)\n\t\t)\n'
                                    '\t\t(property "Mouser" "81-OLD"\n\t\t\t(at 0 3 0)\n\t\t)\n')
    out = compare_antenna_match(
        ANT, BLE, pcb_path=str(pcb), antenna_ref="J1", suppliers=["jlcpcb"],
        own_parts=[{"mpn": "LQG15HS8N2S02D", "slot": "shunt_source"}])
    pick = out["own"]
    assert out["refs"] == {"shunt_source": "C1", "series": "L1", "shunt_antenna": "C2"}
    done = apply_antenna_match(str(pcb), pick["assignments"], antenna_ref="J1")
    assert done["ok"] and "MPN and LCSC" in done["warnings"][0], done
    text = (tmp_path / "ufl_match.kicad_pcb").read_text()
    for p in pick["parts"].values():
        assert text.count(f'(property "MPN" "{p["mpn"]}"') == 1
        assert text.count(f'(property "LCSC" "{p["jlcpcb"]["lcsc"]}"') == 1
    c1 = {c["ref"]: c for c in done["changes"]}["C1"]
    assert c1["order_fields"] == {"MPN": ["OLD", "LQG15HS8N2S02D"], "LCSC": [None, "C211"]}
    assert c1["stale_order_fields"] == {"Mouser": "81-OLD"}


def test_order_numbers_on_an_assignment(tmp_path):
    pcb = str(ufl_board(tmp_path))
    ok = apply_antenna_match(pcb, {"L1": {"value": "3.3nH", "mpn": 'A"B\\C'}})
    assert ok["ok"] and ok["changes"][0]["order_fields"] == {"MPN": [None, 'A"B\\C']}
    from silkrein.em.openems.match_board import _footprint_spans, _properties
    text = Path(ok["path"]).read_text(encoding="utf-8")
    ((a, b),) = _footprint_spans(text)["L1"]
    assert _properties(text[a:b])["MPN"][2] == 'A"B\\C'
    for bad, says in (({"mpn": "X"}, "no value"), ({"value": "0R", "mpn": "X"}, "order number"),
                      ({"value": "1nH", "mpn": 3}, "texts"), ({"value": "1nH", "qty": 1}, "qty")):
        got = apply_antenna_match(pcb, {"L1": bad}, overwrite=True)
        assert not got["ok"] and says in got["error"], got


def test_a_number_already_on_the_board_is_not_stale(tmp_path):
    pcb = str(ufl_board(tmp_path, props='\t\t(property "LCSC Part" "C1"\n\t\t)\n'))
    got = apply_antenna_match(pcb, {"C1": {"value": "1pF", "lcsc": "C1"}})
    assert got["changes"][0]["stale_order_fields"] == {}


def test_a_new_field_copies_no_other_one():
    from silkrein.em.openems.match_board import _properties, _with_property
    block = ('(footprint "x" (layer "B.Cu")\r\n\t(property "Reference" "L1") '
             '(property "Value" "1nH")\r\n\t(attr smd))')
    new = _with_property(block, "MPN", "X")
    assert new.count('"Reference"') == 1 and '(layer "B.Fab")' in new
    assert _properties(new)["MPN"][2] == "X"

"""#584: the op-amp ``synthesize_design`` writes into a filter can drive it.

The requirement is the synthesized filter's own ``opamp_profile``, and a part is
picked only when its published numbers pass that filter's ``opamp_check``.
Candidates are the repo's typical-value reference table and invented listings.
"""
from __future__ import annotations

import pytest
from silkrein.authoring.authoring import design_orchestrator as do
from silkrein.authoring.authoring.design_orchestrator import synthesize_design
from silkrein.authoring.authoring.filter_synth_opamp_select import (
    REFERENCE_OPAMPS,
    opamp_model,
    opamp_rails,
)
from silkrein.authoring.authoring.filter_synthesis import synthesize_filter
from silkrein.parts.footprints.triage_attributes import extract_fields

TABLE = {c["mpn"]: c for c in REFERENCE_OPAMPS}


def _req(supplies, *, gain_db=6, v_peak=0.7, **extra):
    signal = {"f_max_hz": 1e3, **({} if v_peak is None else {"v_peak": v_peak})}
    return {"bode_mask": {"kind": "lowpass", "cutoff_hz": 1e3, "stopband_hz": 10e3,
                          "stopband_atten_db": 40},
            "gain_db": gain_db, "signal": signal,
            "constraints": {"supplies_v": supplies}, **extra}


def _pick(req, parts, **kw):
    res = synthesize_design(req, part_selection="triage",
                            part_candidates={"opamp": list(parts)}, **kw)
    return res, res["part_selection"]["selections"][0]


def test_the_3v3_example_picks_a_part_that_passes_opamp_check():
    res, sel = _pick(_req([3.3]), REFERENCE_OPAMPS)
    assert res["ok"] and sel["selected"]
    assert sel["mpn"] != "LM358"
    # the check synthesize_filter itself runs, on the same filter and rails
    filt = {**res["filter"]["request"], "gain": res["handoff"]["request"]["gain"],
            "signal": {"v_peak": 0.7, "f_max_hz": 1e3},
            "opamp": opamp_model(TABLE[sel["mpn"]], {"vcc": 3.3, "vee": 0.0})}
    check = synthesize_filter(filt)["opamp_check"]
    assert check["ok"]
    assert sel["opamp_check"]["output_swing"] == check["output_swing"]


def test_lm358_is_refused_at_3v3_and_the_swing_is_named():
    res, sel = _pick(_req([3.3]), [TABLE["LM358"]])
    assert not sel["selected"]
    assert sel["refused"][0]["mpn"] == "LM358"
    assert "output_swing needs 0.25 to 3.05 V" in sel["why"]
    assert any("output_swing" in w for w in res["warnings"])
    assert all(p["value"] == "OPAMP" for p in res["circuit_spec"]["parts"]
               if p.get("spice"))


@pytest.mark.parametrize("supplies", [[3.3], [5.0], [5.0, -5.0], [15.0, -15.0]])
@pytest.mark.parametrize("mpn", ["OPA197", "MCP6002", "AD8628"])
def test_no_part_is_rejected_for_being_rail_to_rail(supplies, mpn):
    vcc, vee, _ = opamp_rails(supplies)
    model = opamp_model(TABLE[mpn], {"vcc": vcc, "vee": vee})
    runs = model["supply_min_v"] <= vcc - vee <= model["supply_max_v"]
    _, sel = _pick(_req(supplies), [TABLE[mpn]])
    assert sel["selected"] is runs, sel


def test_a_part_below_its_minimum_supply_is_not_picked():
    _, sel = _pick(_req([1.8], v_peak=0.2), [TABLE["AD8628"]])   # 2.7 V minimum
    assert not sel["selected"]
    _, sel = _pick(_req([1.8], v_peak=0.2), [TABLE["MCP6002"]])  # 1.8 V minimum
    assert sel["selected"]


MIN, MAX = "Voltage - Supply Span (Min)", "Voltage - Supply Span (Max)"


def _without(mpn, *names):
    part = TABLE[mpn]
    return {**part, "parameters": {k: v for k, v in part["parameters"].items()
                                   if k not in names}}


@pytest.mark.parametrize(("supplies", "missing", "named"), [
    ([1.8], MAX, "supply_span 1.8 V is outside the part's 2.7 to ? V"),
    ([15.0, -15.0], MIN, "supply_span 30 V is outside the part's ? to 5.5 V")])
def test_a_supply_limit_holds_when_the_listing_omits_the_other(supplies, missing, named):
    _, sel = _pick(_req(supplies, v_peak=0.2), [_without("AD8628", missing)])
    assert not sel["selected"] and named in sel["why"]


@pytest.mark.parametrize(("part", "supplies", "named"), [
    (_without("AD8628", MIN), [1.8], "at 1.8 V and the listing gives no minimum"),
    (_without("AD8628", MAX), [15.0, -15.0], "at 30 V and the listing gives no maximum"),
    (_without("AD8628", MIN, MAX), [1.8], "gives no minimum or maximum"),
    (_without("MCP6002", "Slew Rate"), [3.3], "slew_rate_v_per_us: must be >= ")])
def test_a_figure_the_listing_omits_is_reported(part, supplies, named):
    res, sel = _pick(_req(supplies, v_peak=0.2), [part])
    assert sel["selected"]
    first, *rest = sel["unverified"]
    assert named in first
    # and what the listing does give, it gives without a supply (#590)
    assert len(rest) == 1 and rest[0].startswith("gain_bandwidth_hz")
    assert f"not given for the {sum(map(abs, supplies)):g} V supply" in rest[0]
    assert any("not verified" in w and named in w for w in res["warnings"])


def test_a_better_ranked_part_that_fails_the_check_is_passed_over():
    """A listing that omits its output type is only marginal in triage; the
    check then holds it to a classic output stage."""
    cheap = {**TABLE["LM358"], "unit_price": 0.05}
    good = {**TABLE["MCP6002"], "unit_price": 0.40}
    # one status for both, so that price decides the rank
    good = {**good, "parameters": {k: v for k, v in good["parameters"].items()
                                   if k != "Current - Output / Channel"}}
    _, sel = _pick(_req([3.3]), [cheap, good])
    assert sel["mpn"] == "MCP6002"
    assert [r["mpn"] for r in sel["refused"]] == ["LM358"]
    assert "refused: LM358" in sel["rationale"]


def test_an_input_range_the_listing_omits_is_reported_not_assumed():
    """A unity-gain Sallen-Key input rides the signal. Distributors do not
    publish rail-to-rail input, so the pick says it was not verified."""
    req = _req([3.3], gain_db=0, v_peak=1.4)
    bare = {k: v for k, v in TABLE["MCP6002"].items() if k != "advisory"}
    res, sel = _pick(req, [bare])
    assert sel["selected"] and "common-mode" in sel["unverified"][0]
    assert sel["opamp_check"]["input_common_mode"]["ok"] is None
    assert any("not verified" in w for w in res["warnings"])
    # and one known not to reach the rails is refused
    known = {**bare, "advisory": {"rail_to_rail_input": False}}
    assert not _pick(req, [known])[1]["selected"]
    assert not any("common-mode" in u for u in _pick(req, [TABLE["MCP6002"]])[1]["unverified"])


def test_a_signal_no_part_can_drive_says_so():
    _, sel = _pick(_req([3.3], gain_db=20, v_peak=0.35), REFERENCE_OPAMPS)
    assert not sel["selected"] and "exceeds the rails" in sel["why"]


def _noise_limit(res):
    return [c["value"] for c in res["part_requirements"][0]["constraints"]
            if c["field"] == "input_noise_density_nv_sqrthz"]


@pytest.mark.parametrize("v_peak", [0.7, 0.01])
def test_an_snr_the_resistors_already_miss_picks_no_part(v_peak):
    """The noise clause cannot be written, and used to vanish: the noisiest part
    was then picked with the verdict 'meets' and no warning."""
    req = _req([12.0], v_peak=v_peak, snr_db=120)
    res, sel = _pick(req, REFERENCE_OPAMPS)
    assert _noise_limit(res) == [] and not sel["selected"]
    assert "resistors alone hold the output SNR" in sel["why"]
    assert sum("under the 120 dB asked" in w for w in res["warnings"]) == 1
    # without triage the requirement still comes back short of a clause
    bare = synthesize_design(req)
    assert sum("under the 120 dB asked" in w for w in bare["warnings"]) == 1


@pytest.mark.parametrize(("mpn", "snr_db", "picked"), [
    # nodal noise of this 14.7k/147k/7.32k stage, integrated to 100 kHz, gives
    # 96.0 dB with the NE5532 and 85.6 dB with the LM358
    ("NE5532", 85, True), ("NE5532", 90, True),
    ("LM358", 80, True), ("LM358", 90, False), ("LM358", 95, False)])
def test_the_noise_limit_counts_the_filters_gain(mpn, snr_db, picked):
    res, sel = _pick(_req([12.0], gain_db=20, v_peak=0.1, snr_db=snr_db), [TABLE[mpn]])
    assert sel["selected"] is picked, sel
    if picked:
        assert sel["opamp_check"]["noise"]["snr_db"] >= snr_db
    else:
        assert _noise_limit(res)[0] < 40


@pytest.mark.parametrize(("mpn", "supply", "f_max_hz"), [
    ("LM358", 12.0, 50e3), ("MCP6002", 5.0, 100e3)])
def test_a_signal_band_past_the_corner_refuses_no_part(mpn, supply, f_max_hz):
    """The filter attenuates 50 kHz by 68 dB: its output has no such swing."""
    req = _req([supply])
    req["signal"]["f_max_hz"] = f_max_hz
    _, sel = _pick(req, [TABLE[mpn]])
    assert sel["selected"], sel["why"]
    slew = sel["opamp_check"]["slew"]
    assert slew["large_signal_bandwidth_hz"] < f_max_hz and slew["margin"] > 1


def test_unstated_peak_is_synthesize_filters_default_and_says_so():
    res, sel = _pick(_req([15.0, -15.0], v_peak=None), [TABLE["LM358"]])
    assert sel["mpn"] == "LM358"
    assert any("signal.v_peak unstated" in w and "a 1 V peak" in w for w in res["warnings"])
    # 1 V would leave a 3.3 V rail at this gain: as much as the rail allows
    res, sel = _pick(_req([3.3], v_peak=None), REFERENCE_OPAMPS)
    assert sel["mpn"] in ("AD8628", "MCP6002")
    assert any("signal.v_peak unstated" in w and "a 0.775 V peak" in w
               for w in res["warnings"])


def _priced(mpn, price, currency):
    return {**TABLE[mpn], "unit_price": price, "currency": currency,
            "quantity_available": 9, "product_status": "Active"}


def test_two_currencies_keep_the_check_and_its_refusals():
    """Ranked without price instead of refused (#579), and still judged (#584)."""
    res, sel = _pick(_req([3.3]), [_priced("LM358", 0.1, "USD"),
                                   _priced("MCP6002", 0.4, "EUR")])
    assert sel["mpn"] == "MCP6002" and sel["opamp_check"]["ok"]
    left_out, advice = sel["warnings"]
    assert "left out of the ranking" in left_out and "one currency" in advice
    assert [f"part_selection (opamp): {w}" for w in sel["warnings"]] == [
        w for w in res["warnings"] if w.startswith("part_selection (opamp): ")]
    # nothing picked: the reason is the check's, not the currencies'
    _, sel = _pick(_req([3.3]), [_priced("LM358", 0.1, "USD"),
                                 {**_priced("LM358", 0.1, "EUR"), "mpn": "LM358B"}])
    assert not sel["selected"] and sel["warnings"]
    assert {r["mpn"] for r in sel.get("refused", [])} == {"LM358", "LM358B"}


def test_a_power_tree_stage_in_two_currencies_warns_in_its_own_record():
    parts = [{"mpn": m, "unit_price": p, "currency": c, "quantity_available": 9,
              "product_status": "Active", "parameters": {"Current - Output": "1A"}}
             for m, p, c in (("A", 1.0, "USD"), ("B", 2.0, "EUR"))]
    pipeline, warnings = [], []
    sel = do._triage_requirement(
        {"part_class": "ldo", "priorities": ["price"], "constraints": [
            {"field": "output_current", "op": ">=", "value": 0.5, "unit": "A"}]},
        parts, pipeline, warnings)
    assert sel["selected"] and sel["scope"] == "informational"
    assert "left out of the ranking" in sel["warnings"][0]
    assert warnings == []           # no part of the emitted spec


def test_the_reported_requirement_is_the_filters_own_profile():
    res = synthesize_design(_req([3.3], snr_db=80))
    fields = {c["field"]: c for c in res["part_requirements"][0]["constraints"]}
    assert fields["rail_to_rail_output"]["value"] is True
    assert fields["supply_voltage_v"]["value"] == [3.3, 3.3]
    assert "input_noise_density_nv_sqrthz" in fields      # snr_db is carried over
    # the bisected GBW of the realized stages, not the 100x-corner estimate
    assert fields["gain_bandwidth_hz"]["value"] == pytest.approx(
        res["filter"]["opamp_requirements"]["min_gbw_hz"], rel=1e-3)


def _fake_realize(monkeypatch):
    """Attempt 1 misses the stopband, attempt 2 passes; returns the op-amp
    values each attempt was built with."""
    seen = []

    def fake(spec, mask, out_dir, name, rail_map, pipeline, **kw):
        seen.append([p["value"] for p in spec["parts"] if p.get("spice")])
        ok = len(seen) == 2
        return {"verdict": "mask_pass" if ok else "mask_fail",
                "build": {"project": name, "files": {"sch": f"{name}.kicad_sch"}},
                "erc": {"ok": True, "error_count": 0, "warning_count": 0,
                        "violations": {}},
                "spice_ac": {"ok": True},
                "mask_check": {"ok": ok, "reference_db": 6.0, "bands": [
                    {"band": "stopband", "requirement": ">= 40 dB",
                     "margin_db": 1.0 if ok else -1.0, "ok": ok}]}}

    monkeypatch.setattr(do, "_realize_attempt", fake)
    return seen


def test_a_retry_judges_the_same_candidates_against_the_new_stages(tmp_path, monkeypatch):
    pulls, real = [], do.select_opamp

    def spy(request, candidates=None, **kw):
        pulls.append(candidates)
        return real(request, candidates, **kw)

    monkeypatch.setattr(do, "select_opamp", spy)
    seen = _fake_realize(monkeypatch)
    # 0.6 V, not 0.7: the order-3 stage peaks and would leave the rails
    res = synthesize_design(_req([3.3], v_peak=0.6), tmp_path, part_selection="triage",
                            part_candidates={"opamp": list(REFERENCE_OPAMPS)})
    assert res["ok"] and len(res["attempts"]) == 2
    assert {c["mpn"] for c in pulls[1]} == set(TABLE)
    assert all(v == res["part_selection"]["selections"][0]["mpn"]
               for parts in seen for v in parts)


def test_a_retry_does_not_search_the_distributor_again(tmp_path, monkeypatch):
    from silkrein.parts.footprints import triage_surface
    searches = []

    class Backend:
        def available(self):
            return True, None

        def search_parts(self, keywords, limit):
            searches.append(keywords)
            return list(REFERENCE_OPAMPS), {"total": len(REFERENCE_OPAMPS)}

    monkeypatch.setattr(triage_surface, "_default_backend_for", lambda source: Backend())
    seen = _fake_realize(monkeypatch)
    res = synthesize_design(_req([5.0, -5.0], v_peak=0.6), tmp_path, part_selection="triage")
    assert res["ok"] and len(res["attempts"]) == 2 and len(searches) == 1
    assert res["part_selection"]["selections"][0]["mpn"] in seen[1]


def test_a_retry_still_says_how_much_the_search_read(tmp_path, monkeypatch):
    from silkrein.parts.footprints import triage_surface

    class Backend:
        def available(self):
            return True, None

        def search_parts(self, keywords, *, limit, offset=0, **_ask):
            return ([] if offset else list(REFERENCE_OPAMPS)), {"total": 900}

    monkeypatch.setattr(triage_surface, "_default_backend_for", lambda source: Backend())
    _fake_realize(monkeypatch)
    res = synthesize_design(_req([5.0, -5.0], v_peak=0.6), tmp_path, part_selection="triage")
    assert len(res["attempts"]) == 2
    sel = res["part_selection"]["selections"][0]
    assert sel["source"]["total"] == 900
    for said in (sel["warnings"], res["warnings"]):
        assert sum("of 900 listings" in w for w in said) == 1


def test_the_pick_says_that_more_parts_matched_than_were_read(monkeypatch):
    """Also where it ranks again for a quantity, on parts it hands over itself (#696)."""
    from silkrein.parts.footprints import triage_surface

    class Backend:
        def available(self):
            return True, None

        def search_parts(self, keywords, *, limit, offset=0, **_ask):
            parts = [_listed("NE5532", 0.5, 0.05), _listed("LM358", 0.4, 0.3)]
            return ([] if offset else parts), {"total": 900}

    monkeypatch.setattr(triage_surface, "_default_backend_for", lambda source: Backend())
    real, picks = do.select_opamp, []
    monkeypatch.setattr(do, "select_opamp",
                        lambda *a, **kw: picks.append(real(*a, **kw)) or picks[-1])
    res = synthesize_design(_req([12.0]), part_selection="triage")
    [sel, *_] = res["part_selection"]["selections"]
    assert sel["selected"] and picks[0]["triage"]["price_basis"]["best_at_quantity"]
    assert sum("best of 2 of 900" in w for w in sel["warnings"]) == 1


@pytest.mark.parametrize(("listing", "why"), [
    ({"product_status": "Obsolete", "quantity_available": 0}, "lifecycle is Obsolete"),
    ({"product_status": "Obsolete", "quantity_available": 900}, "lifecycle is Obsolete"),
    ({"product_status": "Active", "quantity_available": 0}, "only 0 in stock")])
def test_a_part_nobody_can_buy_is_not_picked(listing, why):
    """The end-of-life listing is the cheapest, and price ranks."""
    gone = {**TABLE["NE5532"], "unit_price": 0.05, **listing}
    sold = {**TABLE["LM358"], "unit_price": 0.30, "product_status": "Not For New Designs",
            "quantity_available": 60_000}
    _, sel = _pick(_req([12.0]), [gone, sold])
    assert sel["mpn"] == "LM358"
    assert sel["refused"][0]["mpn"] == "NE5532" and why in sel["refused"][0]["why"]
    res, sel = _pick(_req([12.0]), [gone], require_real_parts=True)
    assert not res["ok"] and why in res["why"]


@pytest.mark.parametrize(("v_peak", "mpn", "said"), [
    (0.72, "LM358", True), (0.2, "LM358", False), (0.72, "MCP6002", False)])
def test_an_output_near_a_rail_is_named_as_assumed(v_peak, mpn, said):
    """The LM358 stops about 1.5 V under V+; the check assumes 1 V of headroom."""
    res, sel = _pick(_req([5.0], v_peak=v_peak), [TABLE[mpn]])
    assert sel["selected"]
    assert any("output swing: the output must come within" in w
               for w in res["warnings"]) is said


def test_a_retry_drops_the_first_attempts_warnings(tmp_path, monkeypatch):
    """The order-2 stages take the AD8628, the order-3 ones leave its swing."""
    seen = _fake_realize(monkeypatch)
    res = synthesize_design(_req([3.3]), tmp_path, part_selection="triage",
                            part_candidates={"opamp": [TABLE["AD8628"]]})
    assert seen == [["AD8628"], ["OPAMP"]]
    assert not any("AD8628 is recorded" in w or "AD8628 comes in" in w
                   for w in res["warnings"])
    assert any("mid-supply bias" in w for w in res["warnings"])   # not per attempt
    seen.clear()
    res = synthesize_design(_req([3.3], v_peak=None), tmp_path)
    assert len(seen) == 2
    assert sum("signal.v_peak unstated" in w for w in res["warnings"]) == 1


@pytest.mark.parametrize("supplies", [[5.0, -5.0], [3.3]])
def test_a_retry_from_an_rc_first_attempt_uses_the_supplied_candidates(
        tmp_path, monkeypatch, supplies):
    """Order 1 has no op-amp, so nothing is recorded or pooled before the retry."""
    seen = _fake_realize(monkeypatch)
    req = _req(supplies)
    req["bode_mask"]["stopband_atten_db"] = 15
    first = synthesize_design(req, part_selection="triage", part_candidates={"opamp": []})
    regulators = first["part_selection"]["selections"]
    res = synthesize_design(req, tmp_path, part_selection="triage",
                            part_candidates={"opamp": list(REFERENCE_OPAMPS)})
    assert res["ok"] and [a["order"] for a in res["attempts"]] == [1, 2]
    sel, *rest = res["part_selection"]["selections"]
    assert sel["part_class"] == "opamp" and sel["counts"]["candidates"] == len(TABLE)
    assert seen == [[], [sel["mpn"]]]
    assert rest == regulators                  # the power tree's records are kept
    assert bool(rest) is (len(supplies) == 1)


# -- the best part at quantity is one that may be used ------------------------------

def _listed(mpn, one, at_1000=None, **extra):
    breaks = [(1, one), *([(1000, at_1000)] if at_1000 else [])]
    return {**TABLE[mpn], "unit_price": one, "currency": "USD", "quantity_available": 1_000_000,
            "product_status": "Active",
            "price_breaks": [{"qty": q, "unit_price": p} for q, p in breaks], **extra}


def _params(mpn, name):
    return _without(mpn, name)["parameters"]


@pytest.mark.parametrize(("supplies", "parts", "pick"), [
    ([12], [_listed("NE5532", 0.5, 0.05, product_status="Obsolete"),
            _listed("LM358", 0.4, 0.3)], "LM358"),
    # passes triage, fails opamp_check
    ([3.3], [_listed("LM358", 0.5, 0.05, parameters=_params("LM358", "Output Type")),
             _listed("MCP6002", 0.4, 0.3,
                     parameters=_params("MCP6002", "Current - Output / Channel"))], "MCP6002"),
    ([12], [_listed("LM358", 0.3, quantity_available=0), _listed("OPA197", 2.0)], "OPA197"),
    ([12], [_listed("LM358", 0.3, quantity_available=0)], None)])
def test_no_warning_recommends_or_names_a_refused_part_at_quantity(supplies, parts, pick):
    res, sel = _pick(_req(supplies), parts)
    assert sel.get("mpn") == pick
    assert "warnings" not in sel
    assert not any("pieces the best part" in w for w in res["warnings"])


def test_a_usable_part_that_is_better_at_quantity_is_still_named():
    parts = [_listed("NE5532", 0.5, 0.05), _listed("LM358", 0.4, 0.3),
             _listed("OPA197", 0.45, 0.01, product_status="Obsolete")]
    res, sel = _pick(_req([12]), parts)
    want = ("ranked on the price of one piece; at 1000 pieces the best part is NE5532 "
            "instead of LM358")
    assert sel["mpn"] == "LM358" and sel["warnings"] == [want]
    assert f"part_selection (opamp): {want}" in res["warnings"]


def test_an_snr_target_says_the_current_noise_is_left_out():
    req = _req([15, -15], gain_db=0, v_peak=1.0)
    res, sel = _pick({**req, "snr_db": 110}, [TABLE["NE5532"]])
    assert sel["selected"] and "current noise" in sel["opamp_check"]["noise"]["note"]
    assert ["current noise" in u for u in sel["unverified"]] == [True, False]
    assert any("NE5532: not verified" in w and "current noise" in w for w in res["warnings"])
    # no SNR asked: nothing to verify
    assert not any("noise" in u for u in _pick(req, [TABLE["NE5532"]])[1]["unverified"])


def test_a_given_current_noise_is_counted_and_carries_no_note():
    filt = {"kind": "lowpass", "topology": "sallen_key", "order": 2, "cutoff_hz": 1e3,
            "signal": {"v_peak": 1.0, "f_max_hz": 1e3}}
    part = {"gbw_hz": 10e6, "en_nv_rthz": 5}
    without = synthesize_filter({**filt, "opamp": part})["opamp_check"]["noise"]
    given = synthesize_filter({**filt, "opamp": {**part, "in_pa_rthz": 0.7}})[
        "opamp_check"]["noise"]
    assert "note" in without and "note" not in given
    assert given["snr_db"] < without["snr_db"]


def test_the_power_budget_holds_for_every_package_placed():
    """Each stage gets a package of its own: an LM358 draws the current of both its
    amplifiers, 700 µA or 8.4 mW at 12 V, in a one-stage filter with 5 mW to spend."""
    req = _req([12], gain_db=0, v_peak=0.3)
    req["constraints"]["power_budget_w"] = 0.005
    _, sel = _pick(req, REFERENCE_OPAMPS)
    assert not sel["selected"], sel
    req["constraints"]["power_budget_w"] = 0.0085
    _, sel = _pick(req, REFERENCE_OPAMPS)
    assert sel.get("mpn") == "LM358"


def test_the_offline_duals_list_the_current_of_each_amplifier():
    """Typical supply current of the whole package, from each part's datasheet."""
    whole = {m: extract_fields("opamp", c)["quiescent_current"].value for m, c in TABLE.items()}
    assert whole == pytest.approx({
        "LM358": 700e-6, "NE5532": 8e-3, "OPA197": 1e-3, "OPA1612": 7.2e-3,
        "MCP6002": 200e-6, "AD8628": 850e-6})

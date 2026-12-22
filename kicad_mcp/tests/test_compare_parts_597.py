"""#597 — ``compare_parts``: what the page, the CSV and the JSON say, and what they never do."""
from __future__ import annotations

import csv
import itertools
import json
import re
from html import unescape
from html.parser import HTMLParser
from unittest.mock import patch

import pytest
from silkroute.parts.footprints.compare.model import build_model
from silkroute.parts.footprints.compare.page import inline_json, render_page
from silkroute.parts.footprints.compare.scales import scale_for
from silkroute.parts.footprints.compare.surface import compare_parts
from silkroute.parts.footprints.compare.table_csv import render_csv, safe
from silkroute.parts.footprints.compare.words import numbers_in, show, tidy_numbers
from silkroute.parts.footprints.mouser import MouserBackend
from silkroute.parts.footprints.supply_dates import date_of, now_utc
from silkroute.parts.footprints.triage_surface import triage_parts

from tests._compare_parts import AMPS, DAY, TABLES, amps, listing, merged, noise, q, spec


def run(tmp_path, sp=None, parts=None, **kw) -> dict:
    res = compare_parts(sp or spec(), amps() if parts is None else parts, out_dir=tmp_path, **kw)
    assert res["ok"], res
    return res


def model(res: dict) -> dict:
    with open(res["files"]["json"], encoding="utf-8") as f:
        return json.load(f)


def files(res: dict) -> str:
    out = []
    for path in res["files"].values():
        with open(path, encoding="utf-8") as f:
            out.append(f.read())
    return "\n".join(out)


def html(res: dict) -> str:
    with open(res["files"]["html"], encoding="utf-8") as f:
        return f.read()


def _csv(res: dict) -> list[dict]:
    with open(res["files"]["csv"], encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def cell(m: dict, label: str, mpn: str) -> dict:
    row = next(r for r in m["rows"] if r["label"] == label)
    return row["cells"][[c["mpn"] for c in m["candidates"]].index(mpn)]


def candidate(m: dict, mpn: str) -> dict:
    return next(c for c in m["candidates"] if c["mpn"] == mpn)


class Page(HTMLParser):
    """What a browser would make of a page."""

    def __init__(self, text: str) -> None:
        super().__init__()
        self.tags: list[tuple[str, dict]] = []
        self.text: list[str] = []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def handle_data(self, data):
        self.text.append(data)


# --- every parsed field -----------------------------------------------------

def test_five_op_amps_show_every_parsed_field_with_condition_and_source(tmp_path):
    held = []
    triage_parts(spec(), amps(), electrical_characteristics=str(TABLES), inspect=held.append)
    res = run(tmp_path, electrical_characteristics=str(TABLES))
    m, page = model(res), unescape(re.sub(r"<[^>]*>", " ", html(res)))
    table = _csv(res)
    assert sorted(c["mpn"] for c in m["candidates"]) == sorted(AMPS)
    seen = 0
    for e in held[0].entries:
        mpn = e["candidate"]["mpn"]
        for field, value in e["fields"].items():
            if field == "package_raw":
                continue
            row = next(r for r in m["rows"] if r["field"] == field)
            c = cell(m, row["label"], mpn)
            assert c["state"] == "value", (mpn, field)
            if field != "package":
                assert c["text"] == show(value, field)
                assert c["at"] and c["kind"], (mpn, field)
            assert c["from"].startswith("datasheet, p. ") or c["from"] == "DigiKey listing"
            for said in (c["text"], c["from"], c.get("at") or "", c.get("kind") or ""):
                assert said in page, (mpn, field, said)
            line = next(x for x in table if x["part"] == mpn and x["row"] == row["label"])
            assert (line["value"], line["conditions"]) == (safe(c["text"]), safe(c.get("at")))
            seen += 1
    assert seen >= 55


def test_a_value_says_whether_it_is_guaranteed_and_whether_a_person_checked_it(tmp_path):
    m = model(run(tmp_path, electrical_characteristics=str(TABLES)))
    offset = cell(m, "Input offset voltage", "TLV9062")
    assert offset["kind"] == "guaranteed maximum"
    assert offset["reviewed"] is False
    assert offset["page"] == 13
    assert "TA = -40 C to 125 C" in offset["at"]
    assert cell(m, "Gain-bandwidth product", "TLV9062")["kind"] == "typical"
    assert any("No person has checked the datasheet values" in n for n in m["verdict"]["notes"])


def _table(mpn: str, *, reviewed: bool) -> dict:
    return {"format": "kicad_mcp.electrical_characteristics/1", "mpn": mpn, "reviewed": reviewed,
            "parameters": [{"parameter": "Gain-bandwidth product", "quantity": "gain_bandwidth_hz",
                            "typ": 10, "unit": "MHz", "conditions": "VS = 5 V", "page": 5}]}


def test_not_published_takes_a_reviewed_table(tmp_path):
    parts = [listing("AAA111"), listing("BBB222"), listing("CCC333")]
    tables = [_table("AAA111", reviewed=True), _table("BBB222", reviewed=False)]
    sp = spec({"field": "input_offset_voltage", "op": "<=", "value": 2, "unit": "mV"})
    res = run(tmp_path, sp, parts, electrical_characteristics=tables)
    m = model(res)
    states = {n: cell(m, "Input offset voltage", n) for n in ("AAA111", "BBB222", "CCC333")}
    assert [c["text"] for c in states.values()] == ["not published", "unknown", "unknown"]
    assert all(c["status"] == "marginal" for c in states.values())
    assert "nobody has reviewed" in " ".join(states["BBB222"]["notes"])
    assert "<td></td>" not in html(res)
    assert all(c["text"] for r in m["rows"] for c in r["cells"])


def test_a_value_given_elsewhere_says_so(tmp_path):
    table = {**_table("AAA111", reviewed=True)}
    table["parameters"][0]["conditions"] = "VS = 1.8 V"
    m = model(run(tmp_path, spec({"field": "gain_bandwidth_hz", "op": ">=", "value": 1,
                                  "unit": "MHz"}), [listing("AAA111")],
                  electrical_characteristics=[table]))
    c = cell(m, "Gain-bandwidth product", "AAA111")
    assert c["elsewhere"] is True
    assert c["status"] == "marginal"
    assert "not given at your operating point" in " ".join(c["notes"])
    assert m["verdict"]["state"] == "marginal"
    assert "nothing here shows that it meets" in m["verdict"]["headline"]


# --- why, and what would change it -------------------------------------------

def test_every_other_part_has_a_reason_and_a_change(tmp_path):
    res = run(tmp_path, electrical_characteristics=str(TABLES))
    m = model(res)
    assert m["verdict"]["best"] == ["TLV9001"]
    for c in m["candidates"]:
        assert bool(c["why"]) is not c["best"], c["mpn"]
        assert bool(c["change"]) is not c["best"], c["mpn"]
    assert "Gain-bandwidth product must be ≥ 1 MHz; it has 350 kHz" in \
        candidate(m, "OPA333")["why"][0]
    assert candidate(m, "OPA333")["rank"] is None
    text = html(res)
    assert text.index("is the first choice") < text.index("Why the others") < text.index(
        "<h2>Values") < text.index("<h2>Curves")


def _change_price(parts, mpn, price):
    return [{**p, "unit_price": price} if p["mpn"] == mpn else p for p in parts]


def test_the_value_that_would_change_the_order_does_change_it(tmp_path):
    kw = {"electrical_characteristics": str(TABLES)}
    m = model(run(tmp_path, **kw))
    # at equal prices the larger stock decides, so the one needs less than the other
    for mpn, words, prices in (
            ("TLV9062", "at 0.38 USD or better", {0.3801: "TLV9001", 0.38: "TLV9062"}),
            ("OPA2350", "below 0.38 USD", {0.38: "TLV9001", 0.3799: "OPA2350"})):
        assert f"its unit price {words}; it has" in candidate(m, mpn)["change"][0]
        for price, best in prices.items():
            again = model(run(tmp_path, parts=_change_price(amps(), mpn, price), **kw))
            assert again["verdict"]["best"] == [best]


def test_a_failing_part_says_where_it_would_rank_if_it_just_met_the_limit(tmp_path):
    sp = spec({"field": "input_noise_density_nv_sqrthz", "op": "<=", "value": 30,
               "unit": "nV/sqrtHz"}, priorities=["price"])
    table = [{**_table(m, reviewed=True), "parameters": [
        {"parameter": "Noise", "quantity": "input_noise_density_nv_sqrthz", "typ": v,
         "unit": "nV/sqrtHz", "conditions": "VS = 5 V, f = 1 kHz", "page": 5}]}
        for m, v in (("CHEAP1", 40), ("DEAR22", 40), ("GOOD33", 10))]
    parts = [listing("CHEAP1", 0.1), listing("DEAR22", 9.0), listing("GOOD33", 1.0)]
    m = model(run(tmp_path, sp, parts, electrical_characteristics=table))
    assert "would rank ahead of GOOD33" in candidate(m, "CHEAP1")["change"][-1]
    assert "would still rank after GOOD33" in candidate(m, "DEAR22")["change"][-1]


@pytest.mark.parametrize(("mode", "extra"), [
    ("lexicographic", {}), ("weighted", {"weights": {"price": 1, "stock": 1}}), ("pareto", {})])
def test_the_order_of_the_candidates_changes_nothing(tmp_path, mode, extra):
    sp = spec(priorities=["price", "stock"])
    seen = set()
    for parts in itertools.islice(itertools.permutations(amps()), 0, 120, 23):
        m = model(run(tmp_path, sp, list(parts), ranking=mode, curves=[noise(n) for n in AMPS],
                      electrical_characteristics=str(TABLES), **extra))
        seen.add(json.dumps({**m, "created_at": ""}))
    assert len(seen) == 1


def test_pareto_names_all_best_parts_and_no_single_one(tmp_path):
    sp = spec(priorities=["price", "stock"])
    parts = [listing("AAA111", 1.0, 100), listing("BBB222", 2.0, 900), listing("CCC333", 2.5, 90)]
    sp["constraints"] = []
    m = model(run(tmp_path, sp, parts, ranking="pareto"))
    assert m["verdict"]["best"] == ["AAA111", "BBB222"]
    assert m["verdict"]["headline"].startswith("There is no single best part")
    loser = candidate(m, "CCC333")
    assert "AAA111 and BBB222 are each at least as good" in loser["why"][0]
    assert loser["change"] == ["No single value of AAA111's would put it ahead."] or \
        "It would be a best part with AAA111's" in loser["change"][0]


def test_no_part_fits(tmp_path):
    sp = spec({"field": "gain_bandwidth_hz", "op": ">=", "value": 1, "unit": "GHz"})
    res = run(tmp_path, sp, electrical_characteristics=str(TABLES))
    assert res["selection_ok"] is False
    assert res["verdict"]["headline"] == "None of these parts fits the requirement."
    assert all(c["rank"] is None for c in res["candidates"])


def test_without_a_requirement_nothing_is_said_to_be_met(tmp_path):
    sp = spec()
    sp["constraints"] = []
    res = run(tmp_path, sp)
    assert res["selection_ok"] is False
    assert "no requirement was given" in res["verdict"]["headline"]


# --- buying, size and heat ---------------------------------------------------

def test_every_supply_figure_has_its_retrieval_date(tmp_path):
    parts = [listing("AAA111", day="2026-12-18"), listing("BBB222", day=None)]
    res = run(tmp_path, spec(build={"boards": 100, "qty_per_board": 2}), parts)
    m = model(res)
    buying = [r for r in m["rows"] if r["group"] == "Buying"]
    assert {"Stock", "Lead time", "Lifecycle"} < {r["label"] for r in buying}
    for r in buying:
        a, b = r["cells"]
        assert "DigiKey, retrieved 2026-12-18" in a["from"], r["label"]
        assert "retrieval date unknown" in b["from"], r["label"]
    assert m["supply_dates"] == {"DigiKey": ["2026-12-18", "unknown"]}
    assert any("BBB222" in w and "no retrieval date" in w for w in m["warnings"])


def test_a_live_search_stamps_its_listings_and_a_merge_keeps_each_date():
    from tests.test_mouser_backend import _one_part_response

    for name, call in (("search_parts", "TPS62840"), ("search_part_numbers", ["TPS62840"])):
        with patch("silkroute.parts.footprints.mouser._http_post_json",
                   return_value=_one_part_response()):
            got, _ = getattr(MouserBackend(api_key="k"), name)(call)
        assert got, name
        assert date_of(got[0].to_dict()) == now_utc()[:10]
    both = merged(listing("AAA111", day="2026-12-18"),
                  listing("AAA111", source="lcsc", day="2026-12-01"))
    assert {o["source"]: date_of(o) for o in both["vendor_offers"]} == {
        "digikey": "2026-12-18", "lcsc": "2026-12-01"}


@pytest.mark.parametrize(("text", "day"), [
    ("2026-12-20T23:30:00-05:00", "2026-12-21"), ("2026-12-20", "2026-12-20"),
    ("last week", None), ("", None), (None, None), (20261220, None)])
def test_a_retrieval_date_is_read_in_utc_or_not_at_all(text, day):
    assert date_of({"retrieved_at": text}) == day


def test_a_vendor_that_gives_no_figure_needs_no_date(tmp_path):
    bare = {"mpn": "AAA111", "source": "lcsc", "parameters": {}, "manufacturer": "TI"}
    m = model(run(tmp_path, parts=[merged(listing("AAA111"), bare)]))
    assert m["supply_dates"] == {"DigiKey": [DAY]}
    assert not [w for w in m["warnings"] if "retrieval date" in w]


def test_curves_alone_ask_for_no_heat_of_an_op_amp(tmp_path):
    m = model(run(tmp_path, curves=[noise("TLV9062"), noise("TLV9001")]))
    assert not [r for r in m["rows"] if r["group"] == "Heat"]


def test_cost_at_the_build_quantity_and_stock_against_need(tmp_path):
    part = {**listing("AAA111", 1.0, 5000), "price_breaks": [
        {"qty": 1, "unit_price": 1.0}, {"qty": 1000, "unit_price": 0.4}]}
    m = model(run(tmp_path, spec(build={"boards": 500, "qty_per_board": 2}),
                  [part, listing("BBB222", None, None)]))
    assert cell(m, "Cost per board, for 500 boards", "AAA111")["text"] == "0.8 USD"
    assert cell(m, "Stock", "AAA111")["text"] == "5,000 for 1,000 needed"
    assert cell(m, "Cost per board, for 500 boards", "BBB222")["text"] == "unknown"
    assert cell(m, "Stock", "BBB222")["text"] == "unknown"


def test_area_and_height(tmp_path):
    parts = [listing("AAA111", package="8-DFN (3x3)",
                     **{"Height - Seated (Max)": '0.031" (0.80mm)'}),
             listing("BBB222", package="ODDPACK")]
    m = model(run(tmp_path, parts=parts))
    assert cell(m, "Area on the board", "AAA111")["text"] == "9 mm²"
    assert cell(m, "Area on the board", "BBB222")["text"] == "unknown"
    assert cell(m, "Height", "AAA111")["text"] == "0.8 mm"
    assert cell(m, "Height", "BBB222")["text"] == "unknown"


# --- curves -------------------------------------------------------------------

def test_curves_share_axes_only_at_the_same_conditions(tmp_path):
    parts = [listing(n) for n in ("AAA111", "BBB222", "CCC333", "DDD444", "EEE555")]
    curves = [noise("AAA111", 10), noise("BBB222", 20, unit="uV/sqrtHz"),
              noise("CCC333", 30, supply=1.8), noise("DDD444", reviewed=True)]
    curves[3]["plots"][0]["y"]["quantity"] = "psrr_db"
    curves[3]["plots"][0]["y"]["unit"] = "dB"
    res = run(tmp_path, parts=parts, curves=curves)
    m = model(res)
    chart = next(c for c in m["charts"] if len(c["series"]) > 1)
    assert [s["mpn"] for s in chart["series"]] == ["AAA111", "BBB222"]
    assert "5 V" in chart["at"]
    a, b = (s["read"] for s in chart["series"])
    ratios = [y / x for x, y in zip(a, b, strict=True) if x and y]
    assert ratios                                    # one is in nV, the other in µV
    assert all(r == pytest.approx(2, rel=0.02) for r in ratios)
    absent = {x["mpn"]: (x["word"], x["why"]) for x in chart["absent"]}
    assert absent["CCC333"][0] == "not comparable"
    assert "1.8 V" in absent["CCC333"][1]
    assert absent["DDD444"][0] == "not published"
    assert absent["EEE555"][0] == "unknown"
    page = html(res)
    for word in ("not comparable", "not published"):
        assert word in page


def test_curves_that_state_no_conditions_are_never_laid_over_each_other(tmp_path):
    curves = [noise("AAA111"), noise("BBB222")]
    for c in curves:
        c["plots"][0]["series"][0]["measured_at"] = {}
    m = model(run(tmp_path, parts=[listing("AAA111"), listing("BBB222")], curves=curves))
    assert m["charts"]
    assert all(len({s["mpn"] for s in c["series"]}) == 1 for c in m["charts"])
    assert all(c["at"] == "no condition stated" for c in m["charts"])


def test_a_part_keeps_its_colour_in_every_chart(tmp_path):
    parts = [listing(n, i + 1.0) for i, n in enumerate(("AAA111", "BBB222", "CCC333"))]
    curves = [noise(n) for n in ("AAA111", "BBB222", "CCC333")]
    for c in curves[1:]:
        more = json.loads(json.dumps(c["plots"][0]))
        more["series"][0]["measured_at"]["vs"] = {"min": 3, "max": 3, "unit": "V"}
        c["plots"].append({**more, "id": "p9-1", "page": 9})
    m = model(run(tmp_path, parts=parts, curves=curves))
    slots = {(s["mpn"], s["slot"]) for c in m["charts"] for s in c["series"]}
    assert len(m["charts"]) == 2
    assert len(slots) == 3


def test_a_chart_has_its_values_as_a_table_and_the_projects_own_place(tmp_path):
    sp = spec()
    sp["operating_point"]["frequency"] = q(3, "kHz")
    page = html(run(tmp_path, sp, [listing("AAA111"), listing("BBB222")],
                    curves=[noise("AAA111", 10), noise("BBB222", 20)]))
    assert "your frequency, 3 kHz" in page
    assert re.search(r"3 kHz \(yours\)</th><td>11\.4\d nV/√Hz</td><td>22\.8\d nV/√Hz", page)


@pytest.mark.parametrize("values", [[0.001, 3.2], [0.5, 1.2], [10, 1e5], [1, 1], [20, 21]])
def test_an_axis_holds_its_values_and_ends_on_round_ones(values):
    for log in (True, False):
        s = scale_for(values, log=log)
        assert s.low <= min(values)
        assert s.high >= max(values)
        assert s.low < s.high
        assert 2 <= len(s.ticks) <= 8
        assert all(s.low <= t <= s.high for t in s.ticks)


# --- a page of untrusted text -------------------------------------------------

EVIL = '"><img src=x onerror=alert(1)><script>alert(2)</script></script><!--\u2028\'&amp;'


def _evil(tmp_path):
    part = listing("AAA111" + EVIL, **{"Amplifier Type": EVIL})
    part.update(manufacturer=EVIL, lead_time=EVIL, product_status=EVIL, packaging=EVIL,
                product_url="javascript:alert(3)", datasheet_url='https://x.test/"onmouseover="a')
    table = _table("BBB222", reviewed=False)
    table["parameters"][0].update(conditions=EVIL, parameter=EVIL)
    curves = noise("BBB222")
    curves["plots"][0]["figure"] = EVIL
    curves["plots"][0]["series"][0]["label"] = EVIL
    return run(tmp_path, parts=[part, listing("BBB222"), listing("CCC333")], title=EVIL,
               curves=[curves, noise("CCC333")], electrical_characteristics=[table])


def test_no_text_of_a_vendor_becomes_markup(tmp_path):
    text = html(_evil(tmp_path))
    page = Page(text)
    assert [t for t, _ in page.tags].count("script") == 2       # the page's own two
    assert "img" not in [t for t, _ in page.tags]
    assert not [a for _, attrs in page.tags for a in attrs if a.startswith("on")]
    assert not [a for _, attrs in page.tags for a in attrs if a in ("src", "style")]
    assert "<img" not in text
    assert "alert(2)</script>" not in text
    # the text itself is shown, not dropped
    assert any("onerror=alert(1)" in t for t in page.text)


def test_only_web_addresses_become_links(tmp_path):
    hrefs = [a["href"] for t, a in Page(html(_evil(tmp_path))).tags if t == "a"]
    assert "javascript" not in " ".join(hrefs)
    assert all(h.startswith("https://") for h in hrefs)


def test_the_inline_data_cannot_end_its_element():
    data = {"a": EVIL, "b": "</script>\u2029"}
    text = inline_json(data)
    assert not set("<>&\u2028\u2029") & set(text)
    assert json.loads(text) == data


def test_the_page_needs_no_network_and_allows_only_its_own_script(tmp_path):
    text = html(run(tmp_path, curves=[noise("TLV9062"), noise("TLV9001")]))
    policy = next(a["content"] for t, a in Page(text).tags
                  if t == "meta" and a.get("http-equiv") == "Content-Security-Policy")
    assert "default-src 'none'" in policy
    assert "unsafe" not in policy
    assert policy.count("'sha256-") == 2
    assert not re.search(r"@import|url\(|<link|<iframe|fetch\(|XMLHttp|innerHTML", text)
    import base64
    import hashlib
    for tag in ("style", "script"):
        body = re.search(rf"<{tag}>(.*?)</{tag}>", text, re.DOTALL)[1]
        assert base64.b64encode(hashlib.sha256(body.encode()).digest()).decode() in policy


@pytest.mark.parametrize("text", ["=1+1", "+1", "-cmd", "@SUM(A1)", "\t=1", "\r=1", " =1",
                                  "\uff1d1+1", "\n=1", "-5+cmd|' /C calc'!A0"])
def test_a_cell_that_a_spreadsheet_would_run_is_marked_as_text(text):
    assert safe(text) == "'" + text


@pytest.mark.parametrize("text", ["-40", "-1.5e-05", "3.3 V", "a=1", "", "2N7002"])
def test_a_plain_value_stays_as_it_is(text):
    assert safe(text) == text


def test_the_csv_carries_no_formula(tmp_path):
    part = listing("=HYPERLINK(1)", **{"Amplifier Type": "@evil"})
    part.update(manufacturer="+x", lead_time="-2+3")
    res = run(tmp_path, parts=[part, listing("BBB222")])
    with open(res["files"]["csv"], encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    assert len({len(r) for r in rows}) == 1
    cells = {c for r in rows for c in r}
    assert {"'=HYPERLINK(1)", "'@evil", "'-2+3"} <= cells
    assert not [c for c in cells if c[:1] in "=+@\t\r" and c]


# --- Mouser -------------------------------------------------------------------

SECRET = {"unit_price": 0.123457, "quantity_available": 7654321, "lead_time": "77 Weeks"}


def _mouser(mpn: str, **more) -> dict:
    return {**listing(mpn, source="mouser", day="2026-11-11"), **SECRET, **more}


def _no_mouser(res: dict) -> str:
    text = files(res)
    assert "mouser" not in text.lower()
    saved = numbers_in(text)
    for secret in ("0.123457", "7654321", "77 Weeks", "2026-11-11", "0.1235", "7,654,321"):
        assert secret not in text, secret
    assert not {"0.123457", "0.1235", "7654321"} & saved
    return text


def test_a_mouser_only_value_reaches_the_result_and_no_file(tmp_path):
    part = merged(listing("AAA111"), _mouser(
        "AAA111", parameters={"Slew Rate": "9.87 V/us", "Voltage - Supply Span (Max)": "5.5 V"}))
    res = run(tmp_path, parts=[part, listing("BBB222")])
    text = _no_mouser(res)
    assert "9.87" not in text
    assert "9.87" in res["live_view"]["rows"]["Slew rate"]["AAA111"]
    assert res["live_view"]["display_only"] is True
    assert res["withheld_from_files"] is True
    assert "forbid storing" in html(res)


def test_a_mouser_value_that_won_a_merge_is_replaced_by_the_other_vendors(tmp_path):
    part = merged(listing("AAA111", 1.75, 5000), _mouser("AAA111"))
    assert part["unit_price"] == SECRET["unit_price"]        # Mouser is cheaper and won
    res = run(tmp_path, parts=[part, listing("BBB222", 1.5)])
    m = model(res)
    _no_mouser(res)
    assert cell(m, "Price of one piece", "AAA111")["text"] == "1.75 USD"
    assert m["verdict"]["best"] == ["BBB222"]                # Mouser's price would say AAA111
    live = res["live_view"]
    assert live["verdict"]["best"] == ["AAA111"]
    assert live["order_differs_from_the_files"] is True
    assert "Mouser" in live["attribution"]


def test_a_reason_that_quotes_a_mouser_value_is_not_saved(tmp_path):
    sp = spec(availability={"min_stock": 10_000_000})
    parts = [merged(listing("AAA111", 1.75, 5000), _mouser("AAA111")), listing("BBB222", 1.5)]
    res = run(tmp_path, sp, parts)
    live = next(c for c in res["live_view"]["candidates"] if c["mpn"] == "AAA111")
    assert "7,654,321" in " ".join(live["why"]) or "7654321" in " ".join(live["why"])
    _no_mouser(res)


def test_a_part_only_mouser_lists_is_in_no_file_not_even_by_name(tmp_path):
    res = run(tmp_path, parts=[_mouser("ZZZ999"), listing("BBB222")])
    assert "ZZZ999" not in _no_mouser(res)
    assert res["live_view"]["not_in_the_files"] == ["ZZZ999"]
    assert "ZZZ999" not in json.dumps({k: v for k, v in res.items() if k != "live_view"})
    alone = compare_parts(spec(), [_mouser("ZZZ999")], out_dir=tmp_path / "alone")
    assert alone["ok"] is True
    assert "files" not in alone
    assert not (tmp_path / "alone").exists()


def test_a_part_known_from_its_datasheet_too_stays_without_mousers_figures(tmp_path):
    res = run(tmp_path, parts=[_mouser("AAA111"), listing("BBB222")],
              electrical_characteristics=[_table("AAA111", reviewed=True)])
    m = model(res)
    _no_mouser(res)
    assert cell(m, "Gain-bandwidth product", "AAA111")["text"] == "10 MHz"
    assert cell(m, "Stock", "AAA111")["text"] == "unknown"


def test_the_files_do_not_depend_on_what_mouser_says(tmp_path):
    seen = set()
    for i, price in enumerate((0.01, 5.0, None)):
        part = merged(listing("AAA111", 1.75), _mouser(
            "AAA111", unit_price=price, quantity_available=i * 1000,
            parameters={"Voltage - Supply Span (Max)": f"{i + 3} V", "Slew Rate": f"{i} V/us"}))
        m = model(run(tmp_path, parts=[part, listing("BBB222", 1.5)]))
        seen.add(json.dumps({**m, "created_at": ""}))
    assert len(seen) == 1


def test_a_title_that_quotes_mouser_writes_nothing(tmp_path):
    parts = [merged(listing("AAA111"), _mouser("AAA111")), listing("BBB222")]
    for title in ("0.123457 USD each", "Best price at Mouser"):
        res = compare_parts(spec(), parts, out_dir=tmp_path / "no", title=title)
        assert res["ok"] is False
        assert "nothing was written" in res["error"]
        assert not list((tmp_path / "no").glob("*"))


def test_separate_listings_of_one_part_are_merged(tmp_path):
    res = run(tmp_path, parts=[_mouser("AAA111"), listing("AAA111", 1.75),
                               listing("AAA111", 1.6, source="lcsc", day="2026-12-01")])
    m = model(res)
    _no_mouser(res)
    assert [c["mpn"] for c in m["candidates"]] == ["AAA111"]
    assert m["supply_dates"] == {"DigiKey": [DAY], "LCSC": ["2026-12-01"]}


# --- input --------------------------------------------------------------------

@pytest.mark.parametrize(("parts", "kw", "words"), [
    ([], {}, "list of part records"), ([{"price": 1}], {}, "with an mpn"),
    ([listing(f"P{i:03}") for i in range(13)], {}, "at most 12"),
    ([listing("AAA111")], {"name": "../x"}, "letters, digits"),
    ([listing("AAA111")], {"ranking": "best"}, "ranking"),
    ([listing("AAA111")], {"sp": {"part_class": "toaster"}}, "toaster")])
def test_what_cannot_be_compared_is_refused(tmp_path, parts, kw, words):
    kw = dict(kw)
    res = compare_parts(kw.pop("sp", spec()), parts, out_dir=tmp_path / "x", **kw)
    assert res["ok"] is False
    assert words in json.dumps(res)
    assert not (tmp_path / "x").exists()


def test_a_bad_table_is_named_without_its_folder(tmp_path):
    folder = tmp_path / "secret_home"
    folder.mkdir()
    (folder / "AAA111.electrical_characteristics.json").write_text("{", encoding="utf-8")
    res = run(tmp_path, parts=[listing("AAA111")], electrical_characteristics=str(folder))
    assert any("AAA111.electrical_characteristics.json" in w for w in res["warnings"])
    assert "secret_home" not in files(res)


def test_the_page_and_the_csv_are_made_from_the_model_alone(tmp_path):
    res = run(tmp_path, electrical_characteristics=str(TABLES), curves=[noise("TLV9062")])
    m = model(res)
    assert render_page(m) == html(res)
    with open(res["files"]["csv"], encoding="utf-8", newline="") as f:
        assert render_csv(m) == f.read()
    assert callable(build_model)


def test_values_are_written_with_prefixes():
    assert tidy_numbers("it draws 5e-05 A at 3.3 V") == "it draws 50 µA at 3.3 V"


def test_the_tool_compares_and_writes(tmp_path):
    from silkroute.server.tools.part_selection import compare_parts as tool

    res = tool(spec(), amps(), str(tmp_path), electrical_characteristics_dir=str(TABLES))
    assert res["ok"] is True
    assert res["verdict"]["best"] == ["TLV9001"]
    assert sorted(res["files"]) == ["csv", "html", "json"]
    assert tool(spec(), amps(), str(tmp_path), part_thermal={"X": 1})["ok"] is False


def test_a_curve_left_out_for_room_is_not_called_incomparable(tmp_path):
    names = [f"PART{i}{i}{i}" for i in range(1, 10)]
    m = model(run(tmp_path, parts=[listing(n, i + 1.0) for i, n in enumerate(names)],
                  curves=[noise(n) for n in names]))
    [chart] = m["charts"]
    assert len(chart["series"]) == 8
    assert chart["not_drawn"] == ["PART999: Figure 12 p.8"]
    assert chart["absent"] == []

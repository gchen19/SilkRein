"""#597 — what an independent review of the comparison page and the selection record found.

Every sentence of the form "with this value it would rank ahead" is checked by giving the
part that value and comparing again."""
from __future__ import annotations

import hashlib
import itertools
import json
import os
import re
from pathlib import Path

import pytest
from silkrein.parts.footprints.compare import files as F
from silkrein.parts.footprints.compare.display_only import (
    holds_display_only,
    without_display_only,
)
from silkrein.parts.footprints.compare.selection import check_selections, record_selection
from silkrein.parts.footprints.compare.surface import compare_parts
from silkrein.parts.footprints.compare.words import digits, number

from tests._compare_parts import TABLES, amps, listing, merged, q, spec
from tests.test_compare_parts_597 import candidate, cell, html, model, run

GBW = {"field": "gain_bandwidth_hz", "op": ">=", "value": 1, "unit": "MHz"}
VOS = {"field": "input_offset_voltage", "op": "<=", "value": 2, "unit": "mV"}


def table(mpn: str, **typ: tuple) -> dict:
    return {"format": "kicad_mcp.electrical_characteristics/1", "mpn": mpn, "reviewed": True,
            "parameters": [{"parameter": f, "quantity": f, bound: v, "unit": u, "page": 5,
                            "conditions": "VS = 5 V, TA = 25 C"}
                           for f, (bound, v, u) in typ.items()]}


def compare(sp: dict, parts: list, *tables: dict, **kw) -> dict:
    res = compare_parts(sp, parts, electrical_characteristics=list(tables) or None, **kw)
    assert res["ok"], res
    return res


def best(sp: dict, parts: list, *tables: dict, **kw) -> list[str]:
    return compare(sp, parts, *tables, **kw)["verdict"]["best"]


def change(res: dict, mpn: str) -> str:
    return " ".join(candidate(res, mpn)["change"])


# --- an unknown value ----------------------------------------------------------

ACTIVE = "Its lifecycle is unknown. It would rank ahead if its lifecycle were Active"
UNKNOWN = {"price": ({"unit_price": None}, "Its unit price is unknown: 1 USD or better would"),
           "stock": ({"quantity_available": None}, "Its stock is unknown: 5,000 or better would"),
           "lifecycle": ({"product_status": None}, ACTIVE),
           "package": ({"parameters": {}}, "Its package is unknown: SOT-23-5 or better would")}


@pytest.mark.parametrize("mode", ["lexicographic", "weighted", "pareto"])
@pytest.mark.parametrize("axis", UNKNOWN)
def test_a_part_with_an_unknown_value_is_compared(axis, mode):
    change_, words = UNKNOWN[axis]
    sp = {"part_class": "opamp", "constraints": [], "priorities": [axis]}
    # the part whose value is unknown comes first by its part number alone
    parts = [{**listing("AAA111"), **change_}, listing("BBB222")]
    for order in (parts, parts[::-1]):
        res = compare(sp, order, ranking=mode)
        assert res["verdict"]["best"] == ["BBB222"]
        text = json.dumps(res["candidates"], ensure_ascii=False)
        assert "None" not in text
        said = change(res, "AAA111")
        assert words in said if mode == "lexicographic" else "BBB222's" in said


def test_an_unknown_stock_is_not_an_empty_one():
    sp = {"part_class": "opamp", "constraints": [], "priorities": ["stock"]}
    res = compare(sp, [listing("AAA111"), listing("BBB222", stock=0)])
    assert change(res, "BBB222") == "It would rank ahead with its stock above 5,000; it has 0."


# --- the value that would change it ---------------------------------------------

@pytest.mark.parametrize("mode", ["weighted", "pareto"])
def test_a_value_that_would_also_settle_a_requirement_is_named(mode):
    """AAA111 is first only because its offset is known; with it BBB222 is ahead."""
    sp = spec(VOS, priorities=["price", "input_offset_voltage"],
              operating_point={"supply": q(5, "V")})
    kw = {"ranking": mode, **({"weights": {"price": 3, "input_offset_voltage": 1}}
                              if mode == "weighted" else {})}
    offset = {"input_offset_voltage": ("max", 1, "mV")}
    dear, cheap = listing("AAA111", 2.0), listing("BBB222", 1.0)
    res = compare(sp, [dear, cheap], table("AAA111", **offset), **kw)
    assert res["verdict"]["best"] == ["AAA111"]
    given = best(sp, [dear, cheap], table("AAA111", **offset), table("BBB222", **offset), **kw)
    assert given == ["BBB222"]
    assert "No single value" not in change(res, "BBB222")


def test_two_parts_that_each_miss_a_figure():
    sp = spec(GBW, VOS, priorities=["price", "input_offset_voltage"])
    kw = {"ranking": "weighted", "weights": {"price": 3, "input_offset_voltage": 1}}
    parts = [listing("AAA111", 1.0), listing("BBB222", 2.0)]
    offset, gbw = {"input_offset_voltage": ("max", 1, "mV")}, {"gain_bandwidth_hz":
                                                               ("min", 5, "MHz")}
    res = compare(sp, parts, table("AAA111", **offset), table("BBB222", **gbw), **kw)
    assert res["verdict"]["best"] == ["AAA111"]
    said = change(res, "BBB222")
    assert "It would be first with AAA111's input offset voltage (1 mV)." in said
    assert "It takes a value that shows input offset voltage ≤ 2 mV." in said
    assert "If it only just met what it misses, it would rank ahead of AAA111." in said
    assert best(sp, parts, table("AAA111", **offset), table("BBB222", **gbw, **offset),
                **kw) == ["BBB222"]


def test_a_requirement_nothing_ranks_on_may_be_what_holds_a_part_back():
    sp = spec(GBW, VOS, priorities=["price", "stock"])
    parts = [listing("AAA111", 1.0), listing("BBB222", 2.0)]
    gbw = {"gain_bandwidth_hz": ("min", 5, "MHz")}
    offset = {"input_offset_voltage": ("max", 1, "mV")}
    res = compare(sp, parts, table("AAA111", **gbw), table("BBB222", **offset),
                  ranking="weighted")
    assert res["verdict"]["best"] == ["AAA111"]
    assert "gain-bandwidth product (5 MHz)" in change(res, "BBB222")
    assert best(sp, parts, table("AAA111", **gbw), table("BBB222", **offset, **gbw),
                ranking="weighted") == ["BBB222"]


@pytest.mark.parametrize(("first", "second"), [(0.37128, 0.37134), (0.1234567, 0.1234569),
                                               (1.00004, 1.00006), (12.345678, 12.3457)])
def test_the_price_that_is_said_to_be_enough_is_enough(first, second):
    parts = [listing("AAA111", first, 900), listing("BBB222", second, 900)]
    sp = spec(priorities=["price", "stock"])
    res = compare(sp, parts)
    [price] = re.findall(r"unit price (?:at|below) ([\d.]+) USD", change(res, "BBB222"))
    better = "or better" in change(res, "BBB222")
    assert float(price) <= first
    parts[1]["unit_price"] = float(price) if better else float(price) * .999
    parts[1]["mpn"] = "AAA000"          # level on everything, it is first by its name
    assert best(sp, parts) == ["AAA000"]


def test_a_rounded_limit_is_rounded_to_the_better_side():
    assert (digits(0.371284, 4, "lower"), digits(0.371284, 4, "higher")) == ("0.3712", "0.3713")
    assert (digits(-1.23456, 4, "lower"), digits(-1.23456, 4, "higher")) == ("-1.235", "-1.234")
    assert digits(0.3713, 4, "lower") == digits(0.3713, 4, "higher") == "0.3713"
    assert digits(0.0, 4, "lower") == "0"
    assert number(1.23456e-3, "V", "lower") == "1.234 mV"
    assert number(1.23456e-3, "V", "higher") == "1.235 mV"
    assert number(3.3e-3, "V", "higher") == number(3.3e-3, "V", "lower") == "3.3 mV"


@pytest.mark.parametrize("mode", ["weighted", "pareto"])
def test_the_single_values_named_are_those_that_are_enough(mode):
    """Every axis is tried, and only what is named makes the part one of the best."""
    keys = {"unit price": "unit_price", "stock": "quantity_available"}
    sp = {"part_class": "opamp", "constraints": [], "priorities": ["price", "stock"]}
    seen = set()
    for prices, stocks in itertools.product(itertools.permutations((1.0, 2.0, 2.5)),
                                            itertools.product((90, 100, 900), repeat=3)):
        parts = [listing(m, p, s) for m, p, s in zip(("AAA111", "BBB222", "CCC333"),
                                                     prices, stocks, strict=True)]
        res = compare(sp, parts, ranking=mode)
        first = next(p for p in parts if p["mpn"] == res["candidates"][0]["mpn"])
        for c in res["candidates"]:
            if c["best"]:
                continue
            for name, key in keys.items():
                other = [{**p, key: first[key]} if p["mpn"] == c["mpn"] else p for p in parts]
                enough = c["mpn"] in best(sp, other, ranking=mode)
                seen.add(enough)
                assert (f"{name} (" in c["change"][0]) is enough, (parts, c)
            assert ("No single value" in c["change"][0]) is ("(" not in c["change"][0])
    assert seen == {True, False}


# --- a vendor whose data may not be stored ----------------------------------------

def mouser(mpn: str, **kw) -> dict:
    return {**listing(mpn, source="mouser"), "unit_price": 0.12346,
            "quantity_available": 7654321, **kw}


@pytest.mark.parametrize("title", [
    "AAA111 at 0.1235 USD", "AAA111 at 0.2469 USD a board", "AAA111 at 0.12346 USD",
    "AAA111, 12 cents", "7.65M pieces", "ZZZ-999 or BBB222", "zzz 999"])
def test_a_title_has_no_figure_that_the_files_do_not_have(tmp_path, title):
    parts = [merged(listing("AAA111", 1.75), mouser("AAA111")), listing("BBB222"),
             mouser("ZZZ999")]
    res = compare_parts(spec(build={"boards": 100, "qty_per_board": 2}), parts,
                        out_dir=tmp_path / "x", title=title)
    assert res["ok"] is False and "nothing was written: the title has" in res["error"]
    assert not (tmp_path / "x").exists()


def test_a_title_with_the_files_own_figures_is_kept(tmp_path):
    parts = [merged(listing("AAA111", 1.75), mouser("AAA111")), listing("BBB222")]
    title = "AAA111 at 1.75 USD against BBB222, as of 2026-12-20"
    assert title in html(run(tmp_path, parts=parts, title=title))
    # without such data the title is the caller's own affair
    assert run(tmp_path / "own", parts=[listing("AAA111")], title="Rev 77, 0.99 USD")["ok"]


def test_the_name_of_the_files_has_no_part_that_only_mouser_lists(tmp_path):
    parts = [mouser("ZZZ999"), listing("BBB222")]
    for name in ("ZZZ999_vs_BBB222", "amp-zzz-999"):
        res = compare_parts(spec(), parts, out_dir=tmp_path / "x", name=name)
        assert res["ok"] is False and "the name has ZZZ999" in res["error"]
    assert not (tmp_path / "x").exists()
    assert run(tmp_path, parts=parts, name="BBB222_and_others")["ok"]


def test_a_title_does_not_vouch_for_a_figure_in_a_reason(tmp_path):
    parts = [merged(listing("AAA111", 1.75), mouser("AAA111")), listing("BBB222")]
    path = Path(run(tmp_path, parts=parts)["files"]["json"])
    path.write_text(json.dumps({**json.loads(path.read_text("utf-8")),
                                "title": "AAA111 at 0.1235 USD"}), encoding="utf-8")
    res = record_selection(path, "AAA111", project_path=tmp_path / "p.kicad_pro", refs=["U1"],
                           decided_by="me", reason="it costs 0.1235 USD")
    assert res["ok"] is False and "0.1235" in res["error"]


def test_a_parameter_that_only_mouser_states_marks_the_part():
    record = {"mpn": "AAA111", "sources": ["digikey"], "display_only": False,
              "parameters": {"Slew Rate": "9.87 V/us", "Gain Bandwidth": "1 MHz"},
              "parameter_sources": {"Slew Rate": ["mouser"], "Gain Bandwidth": ["digikey"]},
              "vendor_offers": [{"source": "digikey", "mpn": "AAA111", "unit_price": 1.0}]}
    assert holds_display_only(record)
    kept = without_display_only(record)
    assert not holds_display_only(kept)
    assert kept["parameters"] == {"Gain Bandwidth": "1 MHz"}


# --- who says what ----------------------------------------------------------------

def test_a_supply_figure_is_credited_to_the_vendor_that_gives_it(tmp_path):
    dk = {**listing("AAA111", 1.0, 120), "minimum_order_quantity": 1}
    lc = {**listing("AAA111", 0.5, 9000, source="lcsc", day="2026-12-01"),
          "minimum_order_quantity": 3000, "product_status": "NRND"}
    for offers in ((dk, lc), (lc, dk)):
        m = model(run(tmp_path, parts=[merged(*offers)]))
        for label, text, source, other in (
                ("Price of one piece", "1 USD", "DigiKey", "LCSC: 0.5 USD"),
                ("Stock", "120", "DigiKey", "LCSC: 9,000"),
                ("Minimum order", "1", "DigiKey", "LCSC: 3,000"),
                ("Lifecycle", "NRND", "LCSC", "DigiKey: Active")):
            c = cell(m, label, "AAA111")
            assert c["text"] == text
            assert c["from"].split(",")[0] == source and ";" not in c["from"]
            assert c["notes"] == [other]


def test_a_vendor_without_a_figure_is_not_credited_with_it(tmp_path):
    silent = {**listing("AAA111", None, None, source="lcsc", day="2026-12-01"),
              "product_status": None}
    dk = {**listing("AAA111", 1.0, 120), "minimum_order_quantity": 1}
    m = model(run(tmp_path, parts=[merged(dk, silent)]))
    for label in ("Price of one piece", "Stock", "Minimum order", "Lifecycle"):
        c = cell(m, label, "AAA111")
        assert "LCSC" not in c["from"] and not c["notes"]


def test_vendors_with_the_same_figure_share_the_credit(tmp_path):
    m = model(run(tmp_path, parts=[merged(listing("AAA111", 1.0, 500), listing(
        "AAA111", 1.0, 500, source="lcsc", day="2026-12-01"))]))
    assert cell(m, "Stock", "AAA111")["from"] == \
        "DigiKey, retrieved 2026-12-20; LCSC, retrieved 2026-12-01"


def test_what_vendors_and_a_datasheet_say_differently_is_in_the_cell(tmp_path):
    two = merged(listing("AAA111", **{"Slew Rate": "2 V/us"}),
                 listing("AAA111", source="lcsc", **{"Slew Rate": "3 V/us"}))
    rows = table("BBB222", slew_rate_v_per_us=("typ", 2, "V/us"))
    rows["parameters"].append({**rows["parameters"][0], "typ": 3})
    m = model(run(tmp_path, parts=[two, listing("BBB222")], electrical_characteristics=[rows]))
    note = " ".join(cell(m, "Slew rate", "AAA111")["notes"])
    assert "vendors differ: " in note and "DigiKey 2" in note and "LCSC 3" in note
    note = " ".join(cell(m, "Slew rate", "BBB222")["notes"])
    assert "its datasheet gives several values for this: " in note
    assert "2 V/µs (typ)" in note and "3 V/µs (typ)" in note


def test_a_table_of_a_shorter_part_number_is_named(tmp_path):
    m = model(run(tmp_path, parts=[listing("TLV9001IDBVR")],
                  electrical_characteristics=str(TABLES)))
    assert "from the table of TLV9001" in cell(
        m, "Gain-bandwidth product", "TLV9001IDBVR")["notes"]


# --- heat and warnings --------------------------------------------------------------

def test_the_page_has_the_loss_the_junction_and_the_warnings(tmp_path):
    from silkrein.parts.footprints.triage_board import BoardSolver

    sp = {"part_class": "ldo", "constraints": [
        {"field": "junction_margin", "op": ">=", "value": 10, "unit": "K"}],
        "operating_point": {"input_voltage": q(5, "V"), "output_voltage": q(3.3, "V"),
                            "load_current": q(.2, "A"), "ambient": q(50, "C")},
        "board": {"area": q(600, "mm2"), "layers": 2, "outer_copper": q(35, "um"),
                  "vias": {"count": 4, "drill": q(.3, "mm")}}}
    known = {"exposed_pad": {"size": [2, 2], "unit": "mm"}, "theta_jc_bottom": q(0, "K/W"),
             "junction_max": q(125, "C")}
    listed = {"Voltage - Output (Min/Fixed)": "3.3V", "Current - Quiescent (Iq)": "50uA",
              "Voltage - Input (Max)": "6V"}
    res = run(tmp_path, sp, [listing("AAA111", **listed), listing("BBB222", **listed)],
              part_thermal={"AAA111": known, "NOBODY1": known},
              board_solver=BoardSolver(theta=lambda *_: 40, band_pct=25))
    m = model(res)
    watts, temp, margin = (cell(m, n, "AAA111") for n in (
        "Loss in the part", "Junction temperature", "Margin to the junction limit"))
    assert watts["number"] == pytest.approx(.2 * 1.7 + 5 * 50e-6, rel=1e-3)
    assert temp["number"] == pytest.approx(50 + 40 * watts["number"], abs=.1)
    assert margin["number"] == pytest.approx(125 - temp["number"], abs=.1)
    assert margin["status"] == "meets"
    assert watts["at"].startswith("5 V in, 3.3 V out, 200 mA, ")
    high = 50 + 40 * 1.25 * watts["number"]         # at the far end of the model's band
    assert re.search(rf"\b{high:.1f} °C|\b{high:.0f} °C", json.dumps(temp, ensure_ascii=False))
    assert cell(m, "Margin to the junction limit", "BBB222")["status"] == "marginal"
    assert cell(m, "Junction temperature", "BBB222")["state"] == "unknown"
    assert m["verdict"]["best"] == ["AAA111"]
    # a warning of the triage reaches the result, the file and the page
    for said in (res["warnings"], m["warnings"]):
        assert any("NOBODY1" in w for w in said)
    assert "NOBODY1" in html(res)


def test_a_first_choice_that_is_not_shown_to_fit_says_what_is_open(tmp_path):
    m = model(run(tmp_path, spec(GBW), [listing("AAA111"), listing("BBB222", 2.0)]))
    assert m["verdict"]["state"] == "marginal"
    assert m["verdict"]["notes"][0] == \
        "Gain-bandwidth product, ≥ 1 MHz, is not shown: no value is known."


# --- the files ----------------------------------------------------------------------

def test_a_folder_that_cannot_be_written_is_an_answer_without_its_path(tmp_path):
    taken = tmp_path / "secret_home"
    taken.write_text("mine", encoding="utf-8")
    folder = tmp_path / "out"
    (folder / "part_comparison.html").mkdir(parents=True)
    for where, error in ((taken, "FileExistsError"), (taken / "x", "NotADirectoryError"),
                         (folder, "IsADirectoryError")):
        res = compare_parts(spec(), amps(), out_dir=where)
        assert res["ok"] is False
        assert res["error"] == f"nothing was written to out_dir: {error}"
    assert taken.read_text("utf-8") == "mine"
    assert [p.name for p in folder.iterdir()] == ["part_comparison.html"]


@pytest.mark.parametrize("bad", ["html", "csv", "json"])
def test_a_folder_in_the_place_of_one_file_keeps_the_other_two(tmp_path, bad):
    old = {p.name: p.read_bytes() for p in map(Path, run(tmp_path)["files"].values())}
    taken = tmp_path / f"part_comparison.{bad}"
    taken.unlink()
    taken.mkdir()
    del old[taken.name]
    assert compare_parts(spec(), [listing("ZZZ999")], out_dir=tmp_path)["ok"] is False
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()} == old


@pytest.mark.parametrize("bad", ["html", "csv", "json"])
def test_the_three_files_are_of_one_comparison(tmp_path, monkeypatch, bad):
    """A disk that fills up at any of them leaves the three that were there."""
    old = {p.name: p.read_bytes() for p in map(Path, run(tmp_path)["files"].values())}
    real = os.fdopen

    def full(fd, *a, **kw):
        if f".{bad}." in os.readlink(f"/proc/self/fd/{fd}"):
            os.close(fd)
            raise OSError(28, "No space left on device")
        return real(fd, *a, **kw)
    if not Path("/proc/self/fd").exists():
        pytest.skip("no /proc")
    monkeypatch.setattr(F.os, "fdopen", full)
    res = compare_parts(spec(), [listing("ZZZ999")], out_dir=tmp_path)
    assert res["ok"] is False and res["error"].endswith("OSError")
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == old


def test_a_comparison_that_is_replaced_is_said_to_be(tmp_path):
    first = run(tmp_path)
    assert "replaced" not in first and not any("replaced" in w for w in first["warnings"])
    again = run(tmp_path, parts=[listing("AAA111")])
    assert sorted(again["replaced"]) == [f"part_comparison.{k}" for k in ("csv", "html", "json")]
    assert any("have been replaced" in w for w in again["warnings"])
    assert "replaced" not in run(tmp_path, name="other")


def test_a_record_whose_comparison_was_replaced_is_reported(tmp_path):
    res = run(tmp_path, electrical_characteristics=str(TABLES))
    path = res["files"]["json"]
    kept = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    project = tmp_path / "amp.kicad_pro"
    made = record_selection(path, "TLV9001", project_path=project, refs=["U3"], decided_by="me")
    assert json.loads(Path(made["path"]).read_text("utf-8"))["comparison"]["sha256"] == kept
    design = {"parts": [{"ref": "U3", "mpn": "TLV9001"}]}
    checked = check_selections(design, tmp_path)
    assert checked["ok"] is True and checked["warnings"] == []
    run(tmp_path, parts=[listing("AAA111")])
    checked = check_selections(design, tmp_path)
    assert checked["ok"] is True            # the design still has the chosen part
    [warning] = checked["warnings"]
    assert warning.startswith("amp.part_selection.U3.json was made from another "
                              "part_comparison.json")
    Path(path).unlink()                     # kept elsewhere: nothing to say of it
    assert check_selections(design, tmp_path)["warnings"] == []


# --- a part of several units ------------------------------------------------------------

@pytest.mark.parametrize(("units", "changed", "found"), [
    (("TLV9001", "OPA333"), True, "OPA333"), (("TLV9001", None), False, "TLV9001"),
    (("TLV9001", "tlv-9001"), False, None), (("OPA333", "OPA333"), True, "OPA333"),
    (("TLV9001", "TLV9001", "OPA333"), True, "OPA333")])
def test_every_unit_of_a_part_counts(tmp_path, monkeypatch, units, changed, found):
    from silkrein.parts.footprints.compare import selection as S

    path = run(tmp_path, electrical_characteristics=str(TABLES))["files"]["json"]
    project = tmp_path / "amp.kicad_pro"
    assert record_selection(path, "TLV9001", project_path=project, refs=["U3"],
                            decided_by="me")["ok"]
    seen = set()
    for order in itertools.permutations(units):
        sp = {"parts": [{"ref": "U3", **({"mpn": m} if m else {})} for m in order]}
        parts = {"components": [{"ref": "U3", "properties": {"MPN": m} if m else {}}
                                for m in order]}
        monkeypatch.setattr(S, "describe_project", lambda _, parts=parts: parts)
        for res in (check_selections(sp, tmp_path), check_selections(str(project))):
            assert res["ok"] is not changed
            assert (res.get("changed") == ["U3"]) is changed
            assert found is None or res["parts"][0]["found"] == found
            seen.add(json.dumps([res["parts"][0]["found"], res["messages"]]))
    assert len(seen) == 1


# --- efficiency curves ----------------------------------------------------------------------

def _efficiency(mpn: str, **conditions: float) -> dict:
    return {"format": "kicad_mcp.curves/1", "mpn": mpn, "plots": [{
        "id": "p7-1", "page": 7, "figure": "Figure 5", "origin": "vector trace",
        "reviewed": False,
        "x": {"title": "Load", "unit": "A", "scale": "linear", "min": 0, "max": 1,
              "quantity": "iout", "fit_residual_pct": 0.01},
        "y": {"title": "Efficiency", "unit": "%", "scale": "linear", "min": 0, "max": 100,
              "quantity": "efficiency_pct", "fit_residual_pct": 0.01},
        "series": [{"label": None, "points": [[.1, 90], [1, 92]], "measured_at": {
            k: {"min": v, "max": v, "unit": "Hz" if k == "freq" else "V"}
            for k, v in conditions.items()}}]}]}


@pytest.mark.parametrize(("other", "together"), [
    ({"vin": 5, "vout": 1.8}, True), ({"vin": 5}, False), ({"vin": 12, "vout": 1.8}, False),
    ({"vin": 5, "vout": 1.8, "freq": 1e6}, False)])
def test_efficiency_curves_share_a_chart_that_says_what_they_leave_out(tmp_path, other,
                                                                       together):
    sp = {"part_class": "buck", "constraints": [], "priorities": ["price"]}
    m = model(run(tmp_path, sp, [listing("AAA111"), listing("BBB222")], curves=[
        _efficiency("AAA111", vin=5, vout=1.8), _efficiency("BBB222", **other)]))
    shared = [c for c in m["charts"] if len({s["mpn"] for s in c["series"]}) > 1]
    assert bool(shared) is together
    if shared:
        assert shared[0]["at"].endswith("; frequency and temperature not stated")


# --- what the caller adds to a listing ------------------------------------------------------

LOW = {"field": "height_mm", "op": "<=", "value": 1.2, "unit": "mm"}


@pytest.mark.parametrize("second", ["lcsc", "mouser"])
def test_a_height_on_one_vendors_listing_is_the_parts(tmp_path, second):
    parts = [listing("AAA111"), {**listing("AAA111", source=second), "height_mm": 1.1}]
    for order in (parts, parts[::-1]):
        res = run(tmp_path, spec(LOW), order)
        assert candidate(model(res), "AAA111")["status"] == "meets"
    res = compare_parts(spec(LOW), [{**parts[0], "height_mm": 1.0}, parts[1]])
    assert res["ok"] is False
    assert "a different height_mm" in res["error"]

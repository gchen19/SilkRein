"""#1050 — a hand-written model passed by ``lib_path`` is not compared as the vendor's.

``spice_compare_candidates`` called every model file ``vendor`` and put it in the vendors'
order. It now has the words and the key of ``spice_simulate`` (#1005). No simulator is needed:
the run is replaced, everything around it is the product's.
"""
from __future__ import annotations

import pytest
from silkrein.analysis.spice_compare import compare, overlay, rows, vendor
from silkrein.server.tools import spice

BENCH = {"kind": "ldo", "vin_v": 3.3, "vout_v": 1.8, "load_low_a": 0.01, "load_high_a": 0.1,
         "cout_f": 10e-6}
NODES = {"in": "VIN", "out": "OUT"}
URL = "https://www.ti.com/lit/part.lib"
OTHER_URL = "https://models.example.com/part.lib"


class Simulator:
    def available(self):
        return {"available": True, "version": "none"}


def _file(name, **model):
    if "url" not in model:
        model["lib_path"] = "hand.lib"
    return {"name": name, "model": {"nodes": NODES, **model}}


@pytest.fixture
def table(monkeypatch, tmp_path):
    """``table(*candidates)``: the comparison, with a droop that falls from part to part."""
    droops = iter((0.03, 0.02, 0.01))
    monkeypatch.setattr(compare, "_simulate", lambda *a, **k: {})
    monkeypatch.setattr(compare, "_measure", lambda *a: ({"droop_v": {
        "value": next(droops), "unit": "V", "reason": None}}, None))
    return lambda *cands: compare.compare_candidates(
        BENCH, list(cands), out_dir=tmp_path, backend=Simulator())


def test_a_local_file_is_user_supplied_and_not_in_the_vendors_order(table):
    got = table(_file("fetched", url=URL), _file("declared", fidelity="vendor"), _file("hand"))
    assert [r["fidelity"] for r in got["rows"]] == ["vendor", "vendor", "user_supplied"]
    assert [r["metrics"]["droop_v"]["fidelity"] for r in got["rows"]] == [
        "vendor", "vendor", "user_supplied"]
    vendors, hand = got["ranking"]["by_metric"]["droop_v"]
    assert [e["name"] for e in vendors["order"]] == ["declared", "fetched"]
    assert (hand["fidelity"], hand["not_ranked"]) == ("user_supplied", ["hand"])
    assert "nothing says who made these models" in hand["why"] and "order" not in hand
    assert set(got["fidelity"]) == {"vendor", "user_supplied"}
    assert any("different fidelity" in w for w in got["warnings"])


def test_two_files_of_unknown_make_get_no_order(table):
    [group] = table(_file("A"), _file("B"))["ranking"]["by_metric"]["droop_v"]
    assert group["not_ranked"] == ["A", "B"] and "order" not in group


def test_a_model_from_an_unknown_host_is_not_in_the_vendors_order(table):
    """#1294: a url proves the vendor's model only when the host is a vendor's."""
    got = table(_file("fetched", url=URL), _file("declared", url=OTHER_URL, fidelity="vendor"),
                _file("found", url=OTHER_URL))
    assert [r["fidelity"] for r in got["rows"]] == ["vendor", "vendor", "unverified"]
    vendors, found = got["ranking"]["by_metric"]["droop_v"]
    assert [e["name"] for e in vendors["order"]] == ["declared", "fetched"]
    assert (found["fidelity"], found["not_ranked"]) == ("unverified", ["found"])
    assert "no known vendor's" in found["why"] and "order" not in found
    assert set(got["fidelity"]) == {"vendor", "unverified"}


def test_the_plot_names_every_word():
    assert set(overlay._FIDELITY) == set(rows.FIDELITY)


@pytest.mark.parametrize("said", ["vendor", "from_datasheet", "generic"])
def test_the_declared_word_is_reported(table, said):
    [row] = table(_file("A", fidelity=said))["rows"]
    assert (row["fidelity"], row["metrics"]["droop_v"]["fidelity"]) == (said, said)


def test_a_fetched_model_may_be_declared_too():
    raw = {"url": URL, "nodes": NODES}
    nets = ("VIN", "OUT", "GND")
    assert vendor.read_model(raw, nets, "A")["fidelity"] == "vendor"
    assert vendor.read_model({**raw, "url": OTHER_URL}, nets, "A")["fidelity"] == "unverified"
    assert vendor.read_model({**raw, "fidelity": "generic"}, nets, "A")["fidelity"] == "generic"


@pytest.mark.parametrize("said", ["Vendor", "user_supplied", "", 1, ["vendor"]])
def test_another_word_is_refused_before_a_run(table, said):
    with pytest.raises(ValueError, match="is not one of vendor, from_datasheet, generic"):
        table(_file("A", fidelity=said))


def test_the_help_names_the_key_and_the_word():
    doc = getattr(spice.spice_compare_candidates, "fn", spice.spice_compare_candidates).__doc__
    assert "parts, fidelity}" in doc and "user_supplied" in doc and "unverified" in doc

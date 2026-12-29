"""#1005 — a model file passed by ``lib_path`` is not called the vendor's.

An ideal gain block written by hand came back as ``fidelity: "vendor"``. The entry
may now say what its model is; a local file that says nothing is ``user_supplied``.
"""
from __future__ import annotations

import shutil

import pytest
from silkrein.analysis import simulation
from silkrein.analysis import spice_models as sm
from silkrein.analysis.spice_compare import rows

HAND = """* hand-written gain block, not from any vendor
.subckt MY_AMP inp out
E1 out 0 inp 0 2
.ends
"""
DECK = "* bench\nV1 in 0 DC 1\nR1 out 0 10k\n.end\n"
URL = "https://models.example.com/my_amp.lib"


class NoSpice:
    """The version is all that is read here; the probe is replaced below."""

    def available(self):
        return {"available": False}


@pytest.fixture
def lib(tmp_path, monkeypatch):
    """The issue's file, with a model cache of its own."""
    monkeypatch.setattr(sm, "DEFAULT_MODEL_CACHE", tmp_path / "cache")
    path = tmp_path / "my_amp.lib"
    path.write_text(HAND)
    return path


@pytest.fixture
def probe_passes(monkeypatch):
    monkeypatch.setattr(sm, "probe_model_compat", lambda *a, **k: {
        "ok": True, "mode": "", "modes_tried": [], "diagnostic": []})


def _entry(lib, **over):
    return {"mpn": "TLV9001", "lib_path": str(lib), "subckt": "MY_AMP", "ref": "X1",
            "add": True, "nodes": {"inp": "in", "out": "out"}, **over}


def _resolve(entry):
    return sm.resolve_vendor_model(entry, backend=NoSpice())


# --- one entry, no simulator ---------------------------------------------------


def test_a_local_file_is_user_supplied_unless_the_entry_says(lib, probe_passes):
    assert _resolve(_entry(lib))["fidelity"] == "user_supplied"
    assert _resolve(_entry(lib, fidelity=None))["fidelity"] == "user_supplied"
    for said in ("vendor", "from_datasheet", "generic"):
        assert _resolve(_entry(lib, fidelity=said))["fidelity"] == said


def test_the_words_are_those_of_the_comparison():
    assert sm._DECLARED_FIDELITY == (rows.VENDOR, rows.DATASHEET, rows.GENERIC)


@pytest.mark.parametrize("said", ["Vendor", "user", "", 1, ["vendor"]])
def test_another_word_is_refused(lib, probe_passes, said):
    with pytest.raises(ValueError, match="is not one of vendor, from_datasheet, generic"):
        _resolve(_entry(lib, fidelity=said))


def test_a_kept_copy_of_a_local_file_is_still_user_supplied(lib, probe_passes):
    """The part number alone finds the file that an earlier call left in the cache."""
    _resolve(_entry(lib, fidelity="vendor"))
    kept = _entry(lib)
    del kept["lib_path"]
    assert _resolve(kept)["fidelity"] == "user_supplied"


def test_a_fetched_model_is_the_vendor_s_and_a_local_copy_of_it_is_not(
        lib, probe_passes, monkeypatch):
    real = sm.fetch_vendor_model
    monkeypatch.setattr(sm, "fetch_vendor_model", lambda mpn, **k: real(
        mpn, http_get=lambda url: HAND.encode(), **k))
    fetched = _entry(lib, url=URL)
    del fetched["lib_path"]
    assert _resolve(fetched)["fidelity"] == "vendor"
    assert _resolve({**fetched, "fidelity": "generic"})["fidelity"] == "generic"
    assert _resolve(_entry(lib))["fidelity"] == "user_supplied"    # same bytes, cache hit


def test_a_model_that_fails_the_probe_is_not_called_the_vendor_s(lib, monkeypatch):
    monkeypatch.setattr(sm, "probe_model_compat", lambda *a, **k: {
        "ok": False, "mode": None, "modes_tried": [], "diagnostic": ["no"]})
    got = _resolve(_entry(lib))
    assert (got["ok"], got["fidelity"]) == (False, "user_supplied")
    summary = sm.build_fidelity_summary([], [got])
    assert summary["overall"] == "generic"                         # nothing of it ran
    assert summary["devices"][0]["fidelity"] == "user_supplied"


# --- the summary ----------------------------------------------------------------


def _ran(fidelity):
    return {"ok": True, "fidelity": fidelity, "mpn": "A", "ref": "U1", "subckt": "A",
            "source": "file", "sha256": "ab" * 32}


@pytest.mark.parametrize(("generic", "kinds", "overall"), [
    ([], ["vendor", "vendor"], "vendor"),
    ([], ["user_supplied"], "user_supplied"),
    ([], ["from_datasheet"], "from_datasheet"),
    ([], ["generic"], "generic"),
    (["diode"], ["generic"], "generic"),
    ([], ["vendor", "user_supplied"], "mixed"),
    (["diode"], ["user_supplied"], "mixed"),
    ([], ["vendor", "generic_fallback"], "mixed"),
    ([], ["generic_fallback"], "generic"),
    ([], [], "generic"),
])
def test_overall_is_one_word_only_when_every_model_has_it(generic, kinds, overall):
    got = sm.build_fidelity_summary(generic, [_ran(k) for k in kinds])
    assert got["overall"] == overall
    assert [d["fidelity"] for d in got["devices"]] == [
        "generic" if k == "generic_fallback" else k for k in kinds]


# --- the issue's run --------------------------------------------------------------


@pytest.mark.skipif(shutil.which("ngspice") is None, reason="ngspice not on PATH")
def test_the_hand_written_gain_block_is_not_reported_as_the_vendor_s(lib, tmp_path):
    cir = tmp_path / "t.cir"
    cir.write_text(DECK)
    for over, said in (({}, "user_supplied"), ({"fidelity": "generic"}, "generic")):
        got = simulation.simulate(cir, {"kind": "op"}, probes=["out"],
                                  models=[_entry(lib, **over)])
        assert got["ok"], got
        assert got["data"]["out"] == pytest.approx(2.0)
        fid = got["model_fidelity"]
        assert fid["overall"] == said
        [device] = fid["devices"]
        assert (device["fidelity"], device["source"]) == (said, "file")

"""#700: a tolerance result says what it held fixed, and a synthesized design
says which model it was simulated with.

The zener deck is the reviewer's: a source, a zener reference and three
resistors, where only the resistors varied and the result read ``pass: true``.
"""
from __future__ import annotations

import pytest
from silkrein.analysis import spice_error_terms as et
from silkrein.analysis import spice_not_varied as nv
from silkrein.analysis import spice_tolerance as st
from silkrein.analysis.simulation import SpiceBackend
from silkrein.analysis.traceability.synthesis_trace import _key_fields, _note
from silkrein.authoring.authoring import simulated_model as sm

requires_ngspice = pytest.mark.skipif(
    not SpiceBackend().available()["available"], reason="ngspice not on PATH")

OP = {"kind": "op"}
ZENER = """* zener reference divided to an ADC input
V1 VIN 0 5
R1 VIN REF 470
D1 0 REF DZ
R2 REF OUT 10k
R3 OUT 0 10k
R9 VIN 0 1k
.model DZ D(IS=1e-14 BV=2.4 IBV=5m)
.end
"""
LIMITS = {"min": 1.1, "max": 1.3}


@pytest.fixture()
def zener(tmp_path):
    p = tmp_path / "zener.cir"
    p.write_text(ZENER)
    return p


def _describe(deck, probe="OUT", analysis=OP, varied=(), held=None, terms=None,
              sources=(), exact=()):
    return nv.describe(
        deck, probe=probe, analysis=analysis,
        variables={r: {"effects": [(r, "scale", 0.01)]} for r in varied},
        held=held or {}, terms=terms or {}, injected_terms=[], sources=list(sources),
        exact=set(exact))


def _paths(deck, **kw):
    return {r for r, d in _describe(deck, **kw)["not_varied"].items() if d["in_path"]}


# --- the verdict, on the real simulator ----------------------------------------

@requires_ngspice
@pytest.mark.parametrize("method", ["signed", "exhaustive"])
def test_a_held_zener_and_source_withhold_the_pass(zener, method):
    r = st.worst_case(zener, analysis=OP, measure={"probe": "OUT"}, limits=LIMITS,
                      method=method)
    assert r["ok"]
    assert set(r["not_varied"]) == {"D1", "V1"}
    assert all(d["reason"] and d["in_path"] for d in r["not_varied"].values())
    assert r["held_in_path"] == ["D1", "V1"] and r["partial"] is True
    assert r["pass"] is None and r["pass_varied_only"] is True
    assert "D1, V1" in r["warnings"][-1]


@requires_ngspice
def test_a_failed_limit_stays_a_failure(zener):
    r = st.worst_case(zener, analysis=OP, measure={"probe": "OUT"}, limits={"max": 1.2})
    assert r["pass"] is False and "pass_varied_only" not in r


@requires_ngspice
def test_declaring_the_devices_gives_the_pass_back(zener):
    tol = {"D1": 0}
    r = st.worst_case(zener, analysis=OP, measure={"probe": "OUT"}, limits=LIMITS,
                      tolerances=tol, error_terms={"V1": {"kind": "reference",
                                                          "tolerance_pct": 5}})
    assert r["held_in_path"] == [] and r["partial"] is False and r["pass"] is True
    assert r["not_varied"]["D1"]["reason"] == "declared exact (tolerance 0 %)"
    assert "V1" not in r["not_varied"]


@requires_ngspice
def test_an_exact_ref_the_deck_does_not_have_is_refused(zener):
    with pytest.raises(ValueError, match="D7"):
        st.worst_case(zener, analysis=OP, measure={"probe": "OUT"}, tolerances={"D7": 0})
    with pytest.raises(ValueError, match="V1"):         # a non-zero one is an error term
        st.worst_case(zener, analysis=OP, measure={"probe": "OUT"}, tolerances={"V1": 5})


@requires_ngspice
def test_monte_carlo_marks_its_pass_rate_partial(zener):
    r = st.monte_carlo(zener, analysis=OP, measure={"probe": "OUT"}, limits=LIMITS, runs=5)
    assert r["pass_rate"] == 1.0 and r["partial"] is True
    assert r["held_in_path"] == ["D1", "V1"] and "pass_rate" in r["warnings"][-1]


@requires_ngspice
def test_an_injected_source_and_a_failed_nominal_are_listed_too(tmp_path):
    p = tmp_path / "d.cir"
    p.write_text("* d\nR1 VIN OUT 1k\nR2 OUT 0 1k\n.end\n")
    src = [{"ref": "V1", "net_pos": "VIN", "dc_v": 5}]
    r = st.worst_case(p, analysis=OP, measure={"probe": "OUT"}, sources=src)
    assert "sources" in r["not_varied"]["V1"]["reason"]
    bad = st.worst_case(p, analysis=OP, measure={"probe": "NOPE"}, sources=src)
    assert not bad["ok"] and set(bad["not_varied"]) == {"V1"}
    none = st.worst_case(p, analysis=OP, measure={"probe": "OUT"}, sources=src,
                         tolerances={"R1": 0, "R2": 0})
    assert not none["ok"] and set(none["not_varied"]) == {"R1", "R2", "V1"}


@requires_ngspice
def test_over_temperature_carries_the_withheld_verdict(zener):
    kw = {"analysis": OP, "measure": {"probe": "OUT"}, "temperatures_c": [25, 60]}
    r = et.over_temperature(st.worst_case, zener, limits={"min": 1.0, "max": 1.4}, **kw)
    assert r["pass"] is None and r["pass_varied_only"] is True
    assert r["held_in_path"] == ["D1", "V1"]


def test_one_failing_temperature_fails_beside_a_withheld_one():
    withheld = {"pass": None, "pass_varied_only": True, "held_in_path": ["V1"]}
    out = nv.combine({}, [withheld, {"pass": False, "held_in_path": ["V1"]}])
    assert out["pass"] is False and "pass_varied_only" not in out
    assert nv.combine({}, [{"pass": True}, {"pass": True}])["pass"] is True
    no_limits = nv.combine({}, [{"pass": None}, {"pass": None}])
    assert no_limits["pass"] is None and "pass_varied_only" not in no_limits


# --- the path, no simulator ------------------------------------------------------

def test_a_load_on_a_source_tied_rail_is_not_in_the_path():
    assert _paths(ZENER) == {"V1", "R1", "D1", "R2", "R3"}
    assert _paths(ZENER, probe="VIN") == {"V1"}


def test_a_branch_current_depends_on_what_loads_the_branch():
    assert "R9" in _paths(ZENER, probe="v1#branch")


def test_a_probe_that_cannot_be_placed_counts_everything():
    assert _paths(ZENER, probe="ghost") == {"V1", "R1", "D1", "R2", "R3", "R9"}


BLOCKED = "* b\nV1 A 0 5\nR1 A B 1k\nR2 B 0 1k\nC1 B C 1u\nV2 C2 0 3\nR3 C2 C 1k\n.end\n"


def test_a_capacitor_blocks_dc_and_passes_a_transient():
    dc = _describe(BLOCKED, probe="B", varied=("R1", "R2"))
    assert dc["held_in_path"] == ["V1"]
    tran = _describe(BLOCKED, probe="B", varied=("R1", "R2"), analysis={"kind": "tran"})
    assert tran["held_in_path"] == ["C1", "R3", "V1", "V2"]


def test_ac_counts_a_held_capacitor_and_not_the_stimulus():
    deck = "* rc\nV1 IN 0 1\nR1 IN OUT 1k\nC1 OUT 0 {cx}\n.end\n"
    r = _describe(deck, analysis={"kind": "ac"}, varied=("R1",), held={"C1": "an expression"})
    assert r["held_in_path"] == ["C1"] and r["not_varied"]["C1"]["reason"] == "an expression"


def test_an_ammeter_and_a_swept_source_do_not_count():
    deck = "* m\nV1 IN 0 5\nVA IN X 0\nR1 X OUT 1k\nR2 OUT 0 1k\n.end\n"
    assert _describe(deck, varied=("R1", "R2"))["held_in_path"] == ["V1"]
    swept = {"kind": "dc", "source_ref": "V1"}
    assert _describe(deck, varied=("R1", "R2"), analysis=swept)["held_in_path"] == []


def test_ics_are_walked_on_every_pin_and_named_as_on_the_sheet():
    deck = ("* o\nVCC VCC 0 5\nVR REF 0 2.5\nXU1 REF OUT VCC 0\n+ OUT kicad_builtin_opamp\n"
            "MQ1 A OUT 0 NM\nR5 A 0 1k\nR6 B 0 1k\nMQ2 B OUT 0 NM\n.end\n")
    r = _describe(deck)
    assert r["not_varied"]["U1"]["reason"].startswith("generic op-amp kicad_builtin_opamp")
    assert set(r["held_in_path"]) == {"VCC", "VR", "U1", "Q1", "Q2", "R5", "R6"}
    # the shared model name NM is no node: B is not reached from A by it
    alone = deck.replace("MQ2 B OUT", "MQ2 B Z")
    assert "Q2" not in _paths(alone)


def test_expressions_and_sensed_currents_are_followed():
    deck = ("* e\nV1 IN 0 5\nR1 IN A 1k\nR2 A 0 1k\nE1 OUT 0 VOL='2*V(A)'\n"
            "VS S 0 0\nR7 T S 1k\nV7 T 0 1\nF1 OUT2 0 VS 2\nR8 OUT2 0 1k\n.end\n")
    assert _paths(deck) == {"E1", "V1", "R1", "R2"}
    assert _paths(deck, probe="OUT2") == {"F1", "R8", "VS", "R7", "V7"}


def test_a_declared_term_that_is_zero_at_this_temperature_does_not_count():
    r = _describe("* v\nV1 OUT 0 5\n.end\n", terms={"V1": {"kind": "reference"}})
    assert r["held_in_path"] == [] and "temperature" in r["not_varied"]["V1"]["reason"]


def test_devices_of_an_included_file_are_seen(tmp_path):
    (tmp_path / "ref.inc").write_text("V1 IN 0 5\n.subckt s a b\nR9 a b 1\n.ends\n")
    deck = tmp_path / "d.cir"
    deck.write_text("* d\n.include ref.inc\nR1 IN OUT 1k\nR2 OUT 0 1k\n.end\n")
    assert set(_describe(deck)["not_varied"]) == {"V1", "R1", "R2"}


# --- the synthesized design's model ----------------------------------------------

def test_the_status_says_when_a_generic_op_amp_was_simulated():
    rc = {"parts": [{"ref": "R1", "value": "1k"}]}
    assert sm.passed_status(sm.identity(rc)) == "verified"
    amp = {"parts": [*rc["parts"], {"ref": "U1", "value": "OPA1", "spice": {"x": 1}}]}
    model = sm.identity(amp, {"stand_ins": [{"subckt": "kicad_builtin_opamp",
                                             "assumes": {"gbw_hz": 4e5}}]})
    assert sm.passed_status(model) == "verified_generic_model"
    assert model["stands_in_for"] == {"U1": "OPA1"} and model["assumes"]["gbw_hz"] == 4e5


def test_the_trace_evidence_names_the_model():
    result = {"simulation_model": {"fidelity": "generic", "model": "kicad_builtin_opamp",
                                   "stands_in_for": {"U1": "OPA1"}}}
    assert "simulation_model.model" in _key_fields(result)
    assert "kicad_builtin_opamp standing in for U1 (OPA1)" in _note(result)
    assert _note({}) == "recorded by synthesize_design(trace_path=…)"

"""#586 — four ways an A/B model comparison in SPICE simulated the wrong circuit.

Each returned ``ok: true``:

1. ``spice_sweep_parameter`` over the model of a 5-pin op-amp line replaced the
   supply node, so both points simulated the first op-amp;
2. two libraries with a helper ``.subckt CORE`` each: the second model ran with
   the first one's helper;
3. a mistyped ``ref`` on a vendor-model entry added the candidate in parallel
   with the part it was meant to replace;
4. ``SR=`` / ``GBW=`` on the generic op-amp were accepted and ignored.

And two runs of decks in one folder wrote the same files. The circuits run
through real ngspice; every library here is hand-written.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from silkroute.analysis import spice_deck_audit as audit
from silkroute.analysis import spice_deck_edit as edit
from silkroute.analysis import spice_models as sm

from kicad_mcp.simulation import (
    SpiceBackend,
    _parse_print_all,
    simulate,
    sweep_parameter,
)

pytestmark = pytest.mark.skipif(
    not SpiceBackend().available()["available"], reason="ngspice not on PATH")

OP = {"kind": "op"}


def _opamp(name: str, gain: float, ports: str = "inp inn vcc vee out") -> str:
    return (f".subckt {name} {ports}\nE1 out 0 inp inn {gain:g}\n"
            f"Rb vcc vee 1Meg\n.ends\n")


#: The issue's follower: 1.0 V in, OPA gain 1e5, OPB gain 10.
OPAMPS = _opamp("OPA", 1e5) + _opamp("OPB", 10)
FOLLOWER = """\
* follower
VIN IN 0 1.0
VS VCC 0 5
XU1 IN OUT VCC 0 OUT OPA
RL OUT 0 10k
"""
OUT_A, OUT_B = 1e5 / (1e5 + 1), 10 / 11


@pytest.fixture(autouse=True)
def _own_model_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(sm, "DEFAULT_MODEL_CACHE", tmp_path / "model_cache")


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _follower(tmp_path, x_line="XU1 IN OUT VCC 0 OUT OPA", extra=OPAMPS) -> Path:
    return _write(tmp_path / "follower.cir",
                  FOLLOWER.replace("XU1 IN OUT VCC 0 OUT OPA", x_line)
                  + extra + ".end\n")


def _sweep(cir, values, ref="XU1", **kw):
    return sweep_parameter(cir, analysis=OP, parameter={
        "kind": "component", "ref": ref, "values": values}, **kw)


def _outs(s) -> dict:
    return {p["value"]: p["result"]["data"]["out"] for p in s["points"]}


# --- 1. sweeping a subcircuit's model ----------------------------------------


@pytest.mark.parametrize("ref", ["XU1", "xu1", "U1"])
def test_a_model_sweep_simulates_each_model(tmp_path, ref):
    s = _sweep(_follower(tmp_path), ["OPA", "OPB"], ref=ref)
    assert s["ok"], s
    assert _outs(s) == {"OPA": pytest.approx(OUT_A, rel=1e-6),
                        "OPB": pytest.approx(OUT_B, rel=1e-6)}
    assert [p["netlist_value"] for p in s["points"]] == ["OPA", "OPB"]
    assert s["values"]["unparsed"] == []           # a name is no unread value


@pytest.mark.parametrize("x_line", [
    "XU1 IN OUT VCC 0 OUT OPA ; the part",
    "XU1 IN OUT VCC\n+ 0 OUT\n+ OPA",
    "XU1 IN OUT VCC 0 OUT OPA K = 1",
])
def test_the_model_is_found_however_the_line_is_written(tmp_path, x_line):
    libs = OPAMPS.replace("vee out", "vee out K=1")
    s = _sweep(_follower(tmp_path, x_line, libs), ["OPB"])
    assert _outs(s) == {"OPB": pytest.approx(OUT_B, rel=1e-6)}


def test_a_model_that_does_not_exist_is_a_failure(tmp_path):
    s = _sweep(_follower(tmp_path), ["OPA", "NOPE"])
    assert not s["ok"] and list(_outs(s)) == ["OPA"]
    assert "nope" in json.dumps(s["failures"][0]["result"]["errors"]).lower()


def test_a_name_that_reads_as_a_number_stays_a_name(tmp_path):
    """``2N`` is a part, not two nano."""
    cir = _follower(tmp_path, extra=OPAMPS + _opamp("2N", 10))
    assert _outs(_sweep(cir, ["2N"])) == {"2N": pytest.approx(OUT_B, rel=1e-6)}


@pytest.mark.parametrize("line,ref", [
    ("Q1 OUT IN 0 QX", "Q1"), ("M1 OUT IN 0 0 MX", "M1"),
    ("E1 OUT 0 IN 0 2", "E1"),
])
def test_a_line_whose_fourth_field_is_a_node_is_refused(line, ref):
    """These had their fourth node replaced, exactly like the X line."""
    with pytest.raises(ValueError, match="cannot sweep"):
        edit.rewrite_component_value(f"* t\n{line}\n", ref, "NEW")


def test_a_top_level_part_wins_over_one_inside_a_subckt():
    text = "* t\n.subckt S a b\nR1 a b 1k\n.ends\nR1 x y 2k\n"
    assert edit.rewrite_component_value(text, "R1", "5k") == text.replace("2k", "5k")


@pytest.mark.parametrize("ports,needle", [
    ("inp inn vcc out", "4 ports"),
    ("inp inn out", "3 ports"),                     # the last nodes are dropped
    ("out vcc vee inp inn", "wired crosswise"),
])
def test_a_model_whose_ports_do_not_fit_the_line_is_a_failure(tmp_path, ports, needle):
    """ngspice runs the last two without a word."""
    odd = _opamp("ODD", 10, ports)
    s = _sweep(_follower(tmp_path, extra=OPAMPS + odd), ["OPB", "ODD"])
    assert not s["ok"] and list(_outs(s)) == ["OPB"]
    [f] = s["failures"]
    assert f["value"] == "ODD" and needle in f["error"]


def test_the_ports_checked_are_those_of_the_pasted_candidate(tmp_path):
    """The deck has an OPB with the right ports; the one pasted over it runs."""
    s = _sweep(_follower(tmp_path), ["OPA", "OPB"],
               directives=[_opamp("OPB", 10, "inn inp vcc vee out")])
    assert not s["ok"] and list(_outs(s)) == ["OPA"]
    assert "wired crosswise" in s["failures"][0]["error"]


def test_ports_that_cannot_be_compared_by_name_are_a_warning(tmp_path):
    odd = _opamp("NUM", 10).replace("inp inn", "1 2")
    s = _sweep(_follower(tmp_path, extra=OPAMPS + odd), ["NUM"])
    assert s["ok"] and _outs(s) == {"NUM": pytest.approx(OUT_B, rel=1e-6)}
    assert any("NUM names its ports" in w for w in s["warnings"])


def test_crosswise_ports_are_seen_when_the_candidates_share_an_mpn(tmp_path):
    """The second library replaced the first in the model cache, so there was no
    OPA left to compare with: out read 1.11."""
    entries = [{"mpn": "OPA340", "subckt": name,
                "lib_path": str(_write(tmp_path / name / "opa.lib", _opamp(name, g, ports)))}
               for name, g, ports in (("OPA", 1e5, "inp inn vcc vee out"),
                                      ("OPB", 10, "inn inp vcc vee out"))]
    s = _sweep(_follower(tmp_path, extra=""), ["OPA", "OPB"], models=entries)
    assert not s["ok"] and list(_outs(s)) == ["OPA"]
    assert "wired crosswise" in s["failures"][0]["error"]


def test_a_value_after_a_model_name_is_not_swept_past(tmp_path):
    """``R1 IN 0 RM 1k`` became ``R1 IN 0 2k 1k``, which is still 1k."""
    deck = "* r\nI1 0 IN 1m\n.model RM R(R=1)\nR1 IN 0 {}\nR2 IN N2 1k\nR3 N2 0 1T\n.end\n"
    for written in ("RM 1k", "RM R=1k"):
        with pytest.raises(ValueError, match="RM is a model name"):
            _sweep(_write(tmp_path / "r.cir", deck.format(written)), ["2k"], ref="R1")
    # a value first, KiCad's placeholder, and a model that carries the value
    for written in ("1k RM", "R", "RM ; 1k", "R=1k", "{1k}"):
        cir = _write(tmp_path / "r.cir", deck.format(written))
        [p] = _sweep(cir, ["2k"], ref="R1", probes=["IN"])["points"]
        assert p["result"]["data"]["in"] == pytest.approx(2.0, rel=1e-6), written


def _vendor(tmp_path, name, gain, **kw) -> dict:
    """A one-op-amp vendor library whose gain sits in a helper called CORE."""
    lib = _write(tmp_path / f"{name}.lib", (
        f".subckt {name} inp inn vcc vee out\nX1 inp inn out CORE\n.ends\n"
        f".subckt CORE p n o\nE1 o 0 p n {gain:g}\n.ends\n"))
    return {"mpn": f"MPN-{name}", "lib_path": str(lib), "subckt": name, **kw}


def test_a_sweep_loads_only_the_point_s_own_vendor_library(tmp_path):
    """The vendor way to run the A/B: both libraries bring a ``CORE``."""
    cir = _follower(tmp_path, extra="")
    s = _sweep(cir, ["OPA", "OPB"], models=[
        _vendor(tmp_path, "OPA", 1e5), _vendor(tmp_path, "OPB", 10)])
    assert s["ok"], s
    assert _outs(s) == {"OPA": pytest.approx(OUT_A, rel=1e-6),
                        "OPB": pytest.approx(OUT_B, rel=1e-6)}
    assert [p["result"]["model_fidelity"]["devices"][0]["mpn"]
            for p in s["points"]] == ["MPN-OPA", "MPN-OPB"]


def _sweep_vendor(tmp_path, values, entries, *, deck="", **kw):
    """A sweep of ``U1`` in the issue's follower, plus ``deck``, over libraries."""
    return _sweep(_follower(tmp_path, extra=deck), values, ref="U1", models=entries, **kw)


def test_a_part_that_is_not_swept_keeps_its_model(tmp_path):
    """The usual board: two op-amps of one type, of which one is swept. The point
    OPB left OPA's library out, and XU2 had no model."""
    libs = [{"mpn": n, "subckt": n, "lib_path": str(_write(tmp_path / f"{n}.lib", _opamp(n, g)))}
            for n, g in (("OPA", 1e5), ("OPB", 10))]
    second = "XU2 OUT O2 VCC 0 O2 OPA\nR2 O2 0 10k\n"
    s = _sweep_vendor(tmp_path, ["OPA", "OPB"], libs, deck=second)
    assert s["ok"], s
    assert [p["result"]["data"]["o2"] for p in s["points"]] == [
        pytest.approx(OUT_A**2, rel=1e-6), pytest.approx(OUT_B * OUT_A, rel=1e-6)]
    # the second part sits inside a subckt, wired by its own entry, or in directives
    inner = ".subckt BUF i o v\nX9 i o v 0 o OPA\n.ends\nXB OUT O2 VCC BUF\nR2 O2 0 10k\n"
    wired = {**libs[0], "ref": "U2", "nodes": ["OUT", "O2", "VCC", "0", "O2"]}
    for deck, entries, directives in (
            (inner, libs, []), ("", libs, [second]),
            ("XU2 OUT O2 VCC 0 O2 OLD\nR2 O2 0 10k\n", [wired, libs[1]], [])):
        s = _sweep_vendor(tmp_path, ["OPB"], entries, deck=deck, directives=directives)
        assert s["ok"], s
        assert s["points"][0]["result"]["data"]["o2"] == pytest.approx(OUT_B * OUT_A, rel=1e-6)


def test_the_model_the_deck_starts_with_may_have_an_entry_too(tmp_path):
    entries = [_vendor(tmp_path, n, g) for n, g in (("OPA", 1e5), ("OPB", 10), ("OPC", 4))]
    s = _sweep_vendor(tmp_path, ["OPB", "OPC"], entries)
    assert s["ok"], s
    assert _outs(s) == {"OPB": pytest.approx(OUT_B, rel=1e-6), "OPC": pytest.approx(0.8)}
    # an entry for a model that is neither swept nor used is still an error
    s = _sweep_vendor(tmp_path, ["OPB"], [entries[1], _vendor(tmp_path, "TYPO", 1)])
    assert not s["ok"] and "nothing in" in s["failures"][0]["error"]


def test_an_entry_may_leave_out_the_name_of_its_only_subckt(tmp_path):
    entries = [{"mpn": f"M{n}", "lib_path": str(_write(tmp_path / f"{n}.lib", _opamp(n, g)))}
               for n, g in (("OPA", 1e5), ("OPB", 10))]
    s = _sweep_vendor(tmp_path, ["OPA", "OPB"], entries)
    assert s["ok"], s
    assert _outs(s) == {"OPA": pytest.approx(OUT_A, rel=1e-6),
                        "OPB": pytest.approx(OUT_B, rel=1e-6)}


def test_port_orders_compared_only_with_each_other_are_said(tmp_path):
    """Both followers run with their inputs swapped: nothing here says what the
    order on the line is."""
    libs = "".join(_opamp(n, 1e3, "inn inp vcc vee out") for n in ("OPB", "OPC"))
    s = _sweep(_follower(tmp_path, extra=libs), ["OPB", "OPC"])
    [w] = s["warnings"]
    assert "OPA" in w and "inn" in w and "only with each other" in w
    s = _sweep(_follower(tmp_path, extra=libs + _opamp("OPA", 1e5)), ["OPB", "OPC"])
    assert not s["ok"] and s["points"] == []


def test_a_vendor_entry_that_rewires_the_swept_part_is_refused(tmp_path):
    """Its own X line would replace the swept one at every point."""
    entry = _vendor(tmp_path, "OPA", 1e5, ref="U1", nodes=["IN", "OUT", "VCC", "0", "OUT"])
    with pytest.raises(ValueError, match="at every point"):
        _sweep(_follower(tmp_path), ["OPA", "OPB"], models=[entry])


# --- 2. two definitions of one name ------------------------------------------


def _pair(tmp_path, a: str, b: str) -> list[str]:
    return [f".include {_write(tmp_path / 'a.lib', a)}",
            f".include {_write(tmp_path / 'b.lib', b)}"]


def _amp(name, core_gain):
    return (f".subckt {name} i o\nX1 i o CORE\n.ends\n"
            f".subckt CORE i o\nE1 o 0 i 0 {core_gain}\n.ends\n")


def _two_amps(tmp_path, xb="XB IN B AMPB") -> Path:
    return _write(tmp_path / "two.cir",
                  f"* two\nVIN IN 0 1\nXA IN A AMPA\n{xb}\nRA A 0 1k\nRB B 0 1k\n.end\n")


def test_a_shared_helper_subckt_is_refused_by_name(tmp_path):
    """B alone reads 5.0; beside A it read 2.0."""
    libs = _pair(tmp_path, _amp("AMPA", 2), _amp("AMPB", 5))
    alone = simulate(_write(tmp_path / "b.cir", "* b\nVIN IN 0 1\nXB IN B AMPB\nRB B 0 1k\n.end\n"),
                     OP, directives=libs[1:])
    assert alone["ok"] and alone["data"]["b"] == pytest.approx(5.0)
    both = simulate(_two_amps(tmp_path), OP, directives=libs)
    assert not both["ok"] and "data" not in both
    [err] = both["errors"]
    assert ".subckt CORE" in err and "a.lib:4" in err and "b.lib:4" in err
    assert Path(both["artifacts"]["cir"]).is_file() and both["log_tail"]


def test_two_vendor_entries_that_share_a_helper_are_refused(tmp_path):
    cir = _write(tmp_path / "v.cir", FOLLOWER
                 + "XU2 IN O2 VCC 0 O2 OPB\nR2 O2 0 10k\n.end\n")
    res = simulate(cir, OP, models=[
        _vendor(tmp_path, "OPA", 1e5), _vendor(tmp_path, "OPB", 10)])
    assert not res["ok"] and ".subckt CORE" in res["errors"][0]


def test_two_revisions_of_one_model_in_one_run_are_refused(tmp_path):
    """Both define ``OPA``. The model cache is keyed by MPN, so the second file
    used to replace the first there and nothing was left to compare."""
    entries = [_vendor(tmp_path / d, "OPA", g) for d, g in (("v1", 1e5), ("v2", 10))]
    entries[1]["mpn"] = entries[0]["mpn"]
    res = simulate(_follower(tmp_path, extra=""), OP, models=entries)
    assert not res["ok"] and ".subckt CORE has two" in res["errors"][0]


def test_the_same_library_included_twice_still_runs(tmp_path):
    a = _pair(tmp_path, _amp("AMPA", 2), _amp("AMPA", 2) + "* a comment\n")
    for libs in (a, [a[0], a[0]]):
        res = simulate(_two_amps(tmp_path, "XB IN B AMPA"), OP, directives=libs)
        assert res["ok"], res
        assert res["data"]["b"] == pytest.approx(2.0)


def test_a_helper_defined_inside_each_model_is_no_clash(tmp_path):
    def nested(name, gain):
        return (f".subckt {name} i o\nX1 i o CORE\n.subckt CORE i o\n"
                f"E1 o 0 i 0 {gain}\n.ends\n.ends\n")
    res = simulate(_two_amps(tmp_path), OP,
                   directives=_pair(tmp_path, nested("AMPA", 2), nested("AMPB", 5)))
    assert res["ok"], res
    assert (res["data"]["a"], res["data"]["b"]) == (pytest.approx(2.0), pytest.approx(5.0))


@pytest.mark.parametrize("pasted", [False, True])
def test_a_shared_model_card_is_refused(tmp_path, pasted):
    """No log line at all. Pasted into ``directives`` or included: the same."""
    texts = [f".model RM R(R={r})\n.subckt {amp} i o\nR1 i o RM\n.ends\n"
             for amp, r in (("AMPA", "1k"), ("AMPB", "3k"))]
    libs = texts if pasted else _pair(tmp_path, *texts)
    res = simulate(_two_amps(tmp_path), OP, directives=libs)
    assert not res["ok"] and ".model RM" in res["errors"][0]


def test_a_name_defined_twice_in_one_file_is_not_called_two_libraries(tmp_path):
    lib = _write(tmp_path / "v.lib", ".model DX D(IS=1e-14)\n.model DX D(IS=1e-15)\n")
    deck = "* d\nI1 0 A 1m\nD1 A 0 {}\n.end\n"
    res = simulate(_write(tmp_path / "d.cir", deck.format("DX")), OP,
                   directives=[f".include {lib}"])
    assert not res["ok"] and "separate runs" not in res["errors"][0]
    assert "Delete or rename one" in res["errors"][0]
    # the generic card and the caller's own
    cir = _write(tmp_path / "g.cir", deck.format("Dgen"))
    own = [".model Dgen D(IS=1e-9)"]
    res = simulate(cir, OP, models=["diode"], directives=own)
    assert not res["ok"] and "`models`" in res["errors"][0]
    assert simulate(cir, OP, directives=own)["ok"]


@pytest.mark.parametrize("a,b,same", [
    ("D(IS=1e-9 N=1)", "D( IS=1n N=1.0 )", True),
    ("D(IS=1e-9)", "D IS = 1e-9", True),
    ("D(BV=100k)", "D(BV=1e5)", True),
    ("D(IS=1m)", "D(IS=1Meg)", False),
    ("D(IS={(1+1)*2})", "D(IS={1+(1*2)})", False),
])
def test_one_model_card_written_two_ways_is_one_definition(tmp_path, a, b, same):
    deck = _write(tmp_path / "s.cir", f"* s\nD1 a 0 DZ\n.model DZ {a}\n.model dz {b}\n.end\n")
    assert (audit.audit_run(deck, "") == []) is same


def test_two_helpers_that_differ_only_in_a_node_name_that_starts_with_a_digit(tmp_path):
    """``1a`` and ``1b`` are nodes, not the number one."""
    core = ".subckt CORE 1a 1b\nR1 {} 0 1\n.ends\n"
    deck = _write(tmp_path / "s.cir", "* s\nX1 a b CORE\n"
                  + core.format("1a") + core.format("1b") + ".end\n")
    assert audit.audit_run(deck, "")


def test_only_the_requested_library_section_is_read(tmp_path):
    lib = _write(tmp_path / "corners.lib", "".join(
        f".lib {s}\n.subckt AMP i o\nE1 o 0 i 0 {g}\n.ends\n.endl {s}\n"
        for s, g in (("tt", 2), ("ff", 5))))
    deck = _write(tmp_path / "s.cir", f"* s\nXA IN A AMP\n.lib {lib} ff\n.end\n")
    [d] = audit.definitions(deck)
    assert d.name == "AMP" and "e1 o 0 i 0 5" in d.text
    assert audit.audit_run(deck, "") == []


def test_a_redefinition_only_the_log_shows_is_still_an_error(tmp_path):
    deck = _write(tmp_path / "s.cir", "* s\nR1 a 0 1\n.end\n")
    [err] = audit.audit_run(deck, "Warning: redefinition of .subckt core, ignored\n")
    assert ".subckt core" in err


@pytest.mark.parametrize("a_from", ["models", "include", "deck"])
@pytest.mark.parametrize("by_line", [False, True])
def test_a_library_pasted_in_directives_keeps_its_own_helper(tmp_path, a_from, by_line):
    """The pasted ``CORE`` was renamed as an override of A's, and the pasted
    AMPB went on calling A's: b read 2.0."""
    lib_a = _write(tmp_path / "a.lib", _amp("AMPA", 2))
    cir = _two_amps(tmp_path)
    models = []
    if a_from == "models":
        models = [{"mpn": "A", "lib_path": str(lib_a), "subckt": "AMPA"}]
    else:
        extra = f".include {lib_a}\n" if a_from == "include" else _amp("AMPA", 2)
        cir.write_text(cir.read_text().replace(".end\n", extra + ".end\n"))
    amp_b = _amp("AMPB", 5).replace("X1 i o CORE", "X1 i\n+ o core ; helper")
    res = simulate(cir, OP, models=models,
                   directives=amp_b.splitlines() if by_line else [amp_b])
    assert res["ok"], res
    assert (res["data"]["a"], res["data"]["b"]) == (pytest.approx(2.0), pytest.approx(5.0))
    assert not any("no top-level instance" in w for w in res.get("warnings", []))


def test_an_override_only_other_subckts_would_use_is_refused(tmp_path):
    """The deck's CORE is simulated and the caller's is not: 2.0, not 5.0."""
    cir = _write(tmp_path / "t.cir",
                 "* t\nVIN IN 0 1\nXA IN A AMPA\nRA A 0 1k\n" + _amp("AMPA", 2) + ".end\n")
    core = _amp("AMPA", 5).split(".ends\n")[1] + ".ends\n"
    res = simulate(cir, OP, directives=[core])
    assert not res["ok"] and "core changes nothing" in res["errors"][0]
    # the same definition again, or a pasted library nobody calls, is harmless
    for text in (core.replace(" 5", " 2"), _amp("AMPB", 5)):
        res = simulate(cir, OP, directives=[text])
        assert res["ok"], res
        assert res["data"]["a"] == pytest.approx(2.0)


def test_a_pasted_helper_that_also_takes_over_a_deck_part_is_said(tmp_path):
    cir = _two_amps(tmp_path)
    cir.write_text(cir.read_text().replace("XA IN A AMPA", "XA IN A CORE")
                   + _amp("AMPA", 2))
    res = simulate(cir, OP, directives=[_amp("AMPB", 5)])
    assert res["ok"], res
    assert res["data"]["a"] == res["data"]["b"] == pytest.approx(5.0)
    assert any("XA" not in w and "subckt core" in w and "A was pointed" in w
               for w in res["warnings"])


def test_a_clash_the_circuit_never_reaches_is_no_error(tmp_path):
    libs = _pair(tmp_path, ".model D1N4148 D(IS=1n)\n.model DA D(IS=1p)\n",
                 ".model D1N4148 D(IS=2n)\n.model DB D(IS=1f)\n")
    deck = "* d\nI1 0 A 1m\nI2 0 B 1m\nD1 A 0 {}\nD2 B 0 DB\n.end\n"
    res = simulate(_write(tmp_path / "d.cir", deck.format("DA")), OP, directives=libs)
    assert res["ok"], res
    assert res["data"]["a"] < res["data"]["b"] - 0.1
    res = simulate(_write(tmp_path / "d.cir", deck.format("D1N4148")), OP, directives=libs)
    assert not res["ok"] and "D1N4148" in res["errors"][0]


def test_a_clash_deep_inside_the_models_is_reached(tmp_path):
    """XA -> AMPA -> DRV -> the .model both libraries define."""
    def lib(name, r):
        return (f".model RM R(R={r})\n.subckt {name} i o\nX1 i o DRV{r}\n.ends\n"
                f".subckt DRV{r} i o\nR1 i o RM\n.ends\n")
    res = simulate(_two_amps(tmp_path), OP,
                   directives=_pair(tmp_path, lib("AMPA", 100), lib("AMPB", 300)))
    assert not res["ok"] and ".model RM" in res["errors"][0]


def test_a_binned_model_is_reached_by_its_base_name(tmp_path):
    deck = _write(tmp_path / "m.cir", "* m\nM1 d g 0 0 nch L=1u W=1u\n"
                  ".model nch.1 nmos level=1\n.model nch.1 nmos level=2\n.end\n")
    [err] = audit.audit_run(deck, "")
    assert "nch.1" in err


@pytest.mark.parametrize("how", ["include", "paste", "deck_last"])
def test_a_parameter_file_overrides_the_deck(tmp_path, how):
    """The last ``.param`` wins, which is what a corner file is for."""
    text = ".param RV=3k\n"
    lib = _write(tmp_path / "k.lib", text if how != "deck_last" else ".param RV=1k\n")
    cir = _write(tmp_path / "p.cir", "* p\n.param RV=1k\nV1 IN 0 1\n"
                 "R1 IN OUT {RV}\nR2 OUT 0 1k\n.end\n")
    res = simulate(cir, OP, directives={
        "include": [f".include {lib}"], "paste": [text],
        "deck_last": [f".include {lib}", text]}[how])
    assert res["ok"], res
    assert res["data"]["out"] == pytest.approx(0.25)


# --- 3. a ref that matches nothing -------------------------------------------


def _nodes_entry(tmp_path, **kw):
    return _vendor(tmp_path, "OPB", 10, nodes={
        "inp": "IN", "inn": "OUT", "vcc": "VCC", "vee": "0", "out": "OUT"}, **kw)


def test_a_mistyped_ref_is_refused_and_the_right_one_replaces(tmp_path):
    cir = _follower(tmp_path, extra=_opamp("OPA", 1e5))
    with pytest.raises(ValueError, match=r"'U2' matches no part.*XU1.*'add'"):
        simulate(cir, OP, models=[_nodes_entry(tmp_path, ref="U2")])
    res = simulate(cir, OP, models=[_nodes_entry(tmp_path, ref="U1")])
    assert res["ok"], res
    assert res["data"]["out"] == pytest.approx(OUT_B, rel=1e-6)


def test_add_appends_a_new_instance_and_only_a_new_one(tmp_path):
    cir = _follower(tmp_path, x_line="* no op-amp yet", extra="")
    res = simulate(cir, OP, models=[_nodes_entry(tmp_path, ref="U1", add=True)])
    assert res["ok"], res
    assert res["data"]["out"] == pytest.approx(OUT_B, rel=1e-6)
    with pytest.raises(ValueError, match="already has XU1"):
        simulate(_follower(tmp_path), OP,
                 models=[_nodes_entry(tmp_path, ref="U1", add=True)])
    with pytest.raises(ValueError, match="'add' requires"):
        sm.resolve_vendor_model({"mpn": "X", "add": True})


def test_a_part_kicad_left_without_a_model_is_replaced(tmp_path):
    """KiCad writes it ``U1 __U1``; the model was appended beside that line and
    ngspice stopped on it."""
    res = simulate(_follower(tmp_path, x_line="U1 __U1", extra=""), OP,
                   models=[_nodes_entry(tmp_path, ref="U1")])
    assert res["ok"], res
    assert res["data"]["out"] == pytest.approx(OUT_B, rel=1e-6)


def test_the_old_line_s_continuation_goes_with_it():
    out = sm.splice_instance("* t\nXU1 a b\n+ OLD\nR1 a 0 1\n", "U1", "XU1 p q NEW")
    assert out == "* t\nXU1 p q NEW\nR1 a 0 1\n"


def test_a_ref_without_nodes_is_checked_too(tmp_path):
    cir = _follower(tmp_path, extra="")
    entry = _vendor(tmp_path, "OPA", 1e5)
    assert simulate(cir, OP, models=[{**entry, "ref": "U1"}])["ok"]
    with pytest.raises(ValueError, match=r"names ref 'U7'.*XU1"):
        simulate(cir, OP, models=[{**entry, "ref": "U7"}])


def test_the_title_line_is_no_part(tmp_path):
    """ngspice reads the first line as the title. The candidate replaced it, and
    the part it was meant to replace was simulated."""
    cir = _follower(tmp_path, extra=_opamp("OPA", 1e5) + _opamp("OPB", 10))
    text = cir.read_text()
    cir.write_text(text.replace("* follower", "U7 follower test"))
    with pytest.raises(ValueError, match="'U7' matches no part"):
        simulate(cir, OP, models=[_nodes_entry(tmp_path, ref="U7")])
    cir.write_text(text.replace("* follower", "XU1 follower"))
    assert _outs(_sweep(cir, ["OPA", "OPB"])) == {
        "OPA": pytest.approx(OUT_A, rel=1e-6), "OPB": pytest.approx(OUT_B, rel=1e-6)}
    cir = _follower(tmp_path, x_line="* no op-amp yet", extra="")
    cir.write_text(cir.read_text().replace("* follower", "U1 op-amp test"))
    res = simulate(cir, OP, models=[_nodes_entry(tmp_path, ref="U1", add=True)])
    assert res["data"]["out"] == pytest.approx(OUT_B, rel=1e-6)


def test_a_title_that_starts_with_a_resistor(tmp_path):
    from kicad_mcp.spice_tolerance import worst_case
    cir = _write(tmp_path / "d.cir", "R1 R2 divider test\nVIN IN 0 1\n"
                 "R1 IN OUT 1k\nR2 OUT 0 1k\n.end\n")
    assert _outs(_sweep(cir, ["1k", "3k"], ref="R1")) == {
        "1k": pytest.approx(0.5), "3k": pytest.approx(0.25)}
    # R1 was left out of the corners: "more than one device line"
    wc = worst_case(cir, analysis=OP, measure={"probe": "OUT"}, tolerances={"R1": 1, "R2": 1})
    assert wc["ok"] and wc["max"]["value"] == pytest.approx(0.505)


# --- 4. parameters the generic op-amp does not have --------------------------


def _ideal(tmp_path, params: str) -> dict:
    return simulate(_follower(
        tmp_path, f"XU1 IN OUT VCC 0 OUT silkroute_ideal_opamp {params}", ""),
        OP, models=["opamp_ideal"])


@pytest.mark.parametrize("params,named", [
    ("SR=5", "SR"), ("GAIN=10 GBW=1Meg", "GBW"), ("GAIN = 10 SR = 5", "SR"),
    ("\n+ sr=5", "sr"),
])
def test_an_unknown_stand_in_parameter_is_refused(tmp_path, params, named):
    res = _ideal(tmp_path, params)
    assert not res["ok"] and "data" not in res
    [err] = res["errors"]
    assert "XU1" in err and f"no parameter {named} " in err and "POLE, GAIN" in err


@pytest.mark.parametrize("params", ["GAIN=10", "gain = 10 m=1", "\n+ GAIN={5 + 5}"])
def test_the_parameters_it_has_still_work(tmp_path, params):
    res = _ideal(tmp_path, params)
    assert res["ok"], res
    assert res["data"]["out"] == pytest.approx(OUT_B, rel=1e-3)
    [s] = res["model_fidelity"]["stand_ins"]
    assert s["ref"] == "U1" and s["assumes"]["open_loop_gain"] in (10.0, "{5 + 5}")


# --- 5. a folder per run -----------------------------------------------------


def test_two_runs_from_one_folder_keep_their_own_files(tmp_path):
    a = simulate(_write(tmp_path / "a.cir", "* a\nV1 IN 0 1\nR1 IN 0 1k\n.end\n"), OP)
    b = simulate(_write(tmp_path / "b.cir", "* b\nV1 IN 0 2\nR1 IN 0 1k\n.end\n"), OP)
    again = simulate(tmp_path / "a.cir", OP)
    decks = [Path(r["artifacts"]["cir"]) for r in (a, b, again)]
    assert len(set(decks)) == 3
    assert decks[0].read_text().startswith("* a\nV1 IN 0 1")
    assert decks[1].read_text().startswith("* b\nV1 IN 0 2")
    assert "1.00" in Path(a["artifacts"]["op_print"]).read_text()


def test_two_sweeps_and_their_points_keep_their_own_files(tmp_path):
    cir = _write(tmp_path / "a.cir", "* a\nR1 IN 0 1k\n.end\n")
    decks = []
    for values in ([-1, 1], [-1, 1]):               # both used to be ``v_1``
        s = sweep_parameter(cir, analysis=OP, sources=[{"ref": "V1", "net_pos": "IN"}],
                            parameter={"kind": "source", "ref": "V1", "values": values})
        decks += [Path(p["result"]["artifacts"]["cir"]) for p in s["points"]]
    assert len(set(decks)) == 4
    assert ["V1 IN GND DC -1" in d.read_text() for d in decks] == [True, False] * 2


def test_two_worst_cases_keep_their_own_files(tmp_path):
    from kicad_mcp.spice_tolerance import worst_case
    cir = _write(tmp_path / "a.cir", "* a\nV1 IN 0 1\nR1 IN OUT 1k\nR2 OUT 0 1k\n.end\n")
    dirs = {worst_case(cir, analysis=OP, measure={"probe": "OUT"})["artifacts"]["work_dir"]
            for _ in range(2)}
    assert len(dirs) == 2


def test_a_relative_include_still_names_the_same_file(tmp_path):
    """The deck lies one folder deeper; ``../`` was written against
    ``.spice_tmp`` (``../../`` in a sweep)."""
    _write(tmp_path / "ops.lib", OPAMPS)
    cir = _follower(tmp_path, extra=".include ../ops.lib\n")
    res = simulate(cir, OP)
    assert res["ok"], res
    cir = _follower(tmp_path, extra="")
    assert simulate(cir, OP, directives=[".include '../ops.lib'"])["ok"]
    assert _sweep(cir, ["OPB"], directives=[".include ../../ops.lib"])["ok"]


@pytest.mark.parametrize("in_deck", [True, False])
def test_a_relative_include_over_temperature(tmp_path, in_deck):
    """The decks lay in ``.spice_tolerance/t_25C/run`` and still lie three deep."""
    from silkroute.analysis.spice_error_terms import over_temperature

    from kicad_mcp.spice_tolerance import worst_case
    _write(tmp_path / "ops.lib", OPAMPS)
    line = ".include ../../../ops.lib"
    cir = _follower(tmp_path, extra=line + "\n" if in_deck else "")
    dirs = set()
    for _ in range(2):
        r = over_temperature(worst_case, cir, temperatures_c=[25, 85], analysis=OP,
                             measure={"probe": "OUT"}, directives=[] if in_deck else [line])
        assert r["ok"], r
        dirs |= {row["result"]["artifacts"]["work_dir"] for row in r["by_temperature"]}
    assert len(dirs) == 4


@pytest.mark.parametrize("name", [
    "my amp", "a,b", "amp$1", "Amp (final) v2", "amp[1]", "amp'1", "amp;1", "amp{1}",
    "verst\u00e4rker", "()"])
def test_a_source_name_ngspice_cannot_write_to_still_runs(tmp_path, name):
    """The name is in the run folder's path, and that is in ``wrdata <path>``."""
    from kicad_mcp.spice_tolerance import worst_case
    cir = _write(tmp_path / f"{name}.cir",
                 "* t\nVIN IN 0 1\nR1 IN OUT 1k\nR2 OUT 0 1k\n.end\n")
    assert simulate(cir, OP)["data"]["out"] == pytest.approx(0.5)
    dc = simulate(cir, {"kind": "dc", "source_ref": "VIN", "start_v": 0, "stop_v": 1,
                        "step_v": 1},
                  probes=["OUT"])
    assert dc["ok"] and dc["data"]["OUT"][-1] == pytest.approx(0.5)
    assert _outs(_sweep(cir, ["3k"], ref="R1")) == {"3k": pytest.approx(0.25)}
    assert worst_case(cir, analysis=OP, measure={"probe": "OUT"})["nominal"] == pytest.approx(0.5)


def test_a_saved_deck_keeps_the_model_revision_it_ran(tmp_path):
    """Two revisions of one part, compared under one MPN: running A's saved deck
    again after B gave B's answer."""
    cir = _follower(tmp_path, extra="")
    runs = [simulate(cir, OP, models=[{"mpn": "OPA340", "subckt": "OPA", "lib_path": str(
        _write(tmp_path / rev / "opa.lib", _opamp("OPA", gain)))}])
        for rev, gain in (("a", 1e5), ("b", 10))]
    assert [r["data"]["out"] for r in runs] == [pytest.approx(OUT_A), pytest.approx(OUT_B)]
    for run, out in zip(runs, (OUT_A, OUT_B), strict=True):
        printed = Path(run["artifacts"]["op_print"])
        printed.unlink()
        SpiceBackend().run(Path(run["artifacts"]["cir"]), timeout_s=60)
        assert _parse_print_all(printed)["out"] == pytest.approx(out, rel=1e-6)


def test_another_url_under_one_mpn_is_fetched(tmp_path):
    """The cache answered the second candidate with the first one's model."""
    texts = {f"https://example.com/{n}.lib": _opamp(n, 10) for n in "ab"}
    got = [sm.fetch_vendor_model("X", url=url, cache_dir=tmp_path / "c",
                                 http_get=lambda u: texts[u].encode())
           for url in [*texts, "https://example.com/b.lib"]]
    assert [g["cached"] for g in got] == [False, False, True]
    assert [Path(g["path"]).read_text() for g in got] == [*texts.values(), _opamp("b", 10)]


def test_an_out_dir_is_used_as_given(tmp_path):
    res = simulate(_follower(tmp_path), OP, out_dir=tmp_path / "mine")
    assert Path(res["artifacts"]["cir"]) == tmp_path / "mine" / "sim.cir"


# --- through the registered tools --------------------------------------------


def _call(tool: str, args: dict) -> dict:
    from kicad_mcp.server import mcp
    out = asyncio.run(mcp.call_tool(tool, args))
    content = out[0] if isinstance(out, tuple) else out
    return json.loads(content[0].text)


def test_the_issue_s_sweep_through_the_tool(tmp_path):
    s = _call("spice_sweep_parameter", {
        "source": str(_follower(tmp_path)), "analysis": OP,
        "parameter": {"kind": "component", "ref": "XU1", "values": ["OPA", "OPB"]}})
    assert s["ok"] and _outs(s)["OPB"] == pytest.approx(OUT_B, rel=1e-6)


def test_a_mistyped_ref_through_the_tool_is_an_input_error(tmp_path):
    res = _call("spice_simulate", {"source": str(_follower(tmp_path)), "analysis": OP,
                                   "models": [_nodes_entry(tmp_path, ref="U2")]})
    assert res["ok"] is False and res["error_type"] == "input"
    assert "'U2' matches no part" in res["reason"]

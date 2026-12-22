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

from kicad_mcp.simulation import SpiceBackend, simulate, sweep_parameter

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


def test_ports_that_cannot_be_compared_by_name_are_a_warning(tmp_path):
    odd = _opamp("NUM", 10).replace("inp inn", "1 2")
    s = _sweep(_follower(tmp_path, extra=OPAMPS + odd), ["NUM"])
    assert s["ok"] and _outs(s) == {"NUM": pytest.approx(OUT_B, rel=1e-6)}
    assert any("NUM names its ports" in w for w in s["warnings"])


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


def test_two_files_cached_under_one_mpn_are_refused(tmp_path):
    """The cache is keyed by MPN: the second file replaced the first."""
    entries = [_vendor(tmp_path / d, "OPA", g) for d, g in (("v1", 1e5), ("v2", 10))]
    res = simulate(_follower(tmp_path, extra=""), OP, models=entries)
    assert not res["ok"] and "own 'mpn'" in res["errors"][0]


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


@pytest.mark.parametrize("a,b,name", [
    (".model RM R(R=1k)\n", ".model RM R(R=3k)\n", ".model RM"),   # no log line at all
    (".param g0=2\n", ".param g0=5\n", ".param g0"),
    (".func fx(x) {x*2}\n", ".func fx(x) {x*3}\n", ".func fx"),
])
def test_other_shared_names_ngspice_says_nothing_about(tmp_path, a, b, name):
    libs = _pair(tmp_path, a + _amp("AMPA", 2),
                 b + _amp("AMPB", 5).replace("CORE", "CORE2"))
    res = simulate(_two_amps(tmp_path), OP, directives=libs)
    assert not res["ok"] and name in res["errors"][0]


def test_a_deck_may_override_a_library_parameter(tmp_path):
    lib = _write(tmp_path / "g.lib", ".param g0=2\n.subckt AMPA i o\nE1 o 0 i 0 {g0}\n.ends\n")
    res = simulate(_two_amps(tmp_path, "XB IN B AMPA"), OP,
                   directives=[f".include {lib}", ".param g0=5"])
    assert res["ok"], res
    assert res["data"]["a"] == pytest.approx(5.0)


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

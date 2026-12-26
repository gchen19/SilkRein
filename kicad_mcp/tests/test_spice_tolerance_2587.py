"""SR-2587 — ``spice_monte_carlo`` / ``spice_worst_case`` over component tolerances.

The acceptance list of the issue, one group per bullet:

* a resistor divider and an RC low-pass whose analytic worst case is known —
  the tool's extremes match within a STATED tolerance (see ``DIVIDER_REL`` /
  ``CUTOFF_REL`` / ``MAG_DB_ABS`` below, and why each is what it is);
* same seed ⇒ identical result, different seed ⇒ different samples;
* Monte Carlo extremes never leave the worst-case bounds on those fixtures;
* the divider agrees with ``analysis/derating``'s ``divider_tolerance``.

Plus the two properties that make the number usable in a review: the result
names every part that ran on a DEFAULT tolerance, and the corner method's
blind spot is both stated and — where it shows at the band's endpoints —
detected.
"""
from __future__ import annotations

import asyncio
import json
import math
import os
import subprocess
import sys
from pathlib import Path

import pytest

from kicad_mcp import spice_tolerance as st
from kicad_mcp.analysis.derating import check_derating
from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.simulation import SpiceBackend

REPO = Path(__file__).resolve().parents[2]

requires_ngspice = pytest.mark.skipif(
    not SpiceBackend().available()["available"],
    reason="ngspice not on PATH",
)

# --- stated tolerances ---------------------------------------------------------
# op: ngspice's `print all` carries 7 significant digits, so an op-point value
# is exact to ~1e-6 relative; 1e-5 leaves a digit of headroom.
DIVIDER_REL = 1e-5
# cutoff_hz is log-interpolated on a 100-points/decade grid and referenced to
# the level at the first swept point (1 Hz, 0.0002 dB below DC): measured
# error 0.05 %, asserted at 0.5 %.
CUTOFF_REL = 5e-3
# |H| read at a fixed frequency, interpolated on the same grid.
MAG_DB_ABS = 5e-3

# R1 = 30k ±1 % on top, R2 = 10k ±5 % on the bottom: deliberately asymmetric in
# both value and tolerance, so swapping the two parts or the two signs fails.
R_TOP, R_BOT, TOL_TOP, TOL_BOT = 30e3, 10e3, 1.0, 5.0
DIV_PARTS = [
    {"ref": "R1", "value": "30k", "footprint": "0402",
     "ratings": {"power_w": 0.0625, "tolerance_pct": TOL_TOP}},
    {"ref": "R2", "value": "10k", "footprint": "0402",
     "ratings": {"power_w": 0.0625, "tolerance_pct": TOL_BOT}},
]
DIV_SRC = [{"ref": "V1", "net_pos": "VIN", "net_neg": "0", "dc_v": 1.0}]
DIV_HI = R_BOT * 1.05 / (R_BOT * 1.05 + R_TOP * 0.99)
DIV_LO = R_BOT * 0.95 / (R_BOT * 0.95 + R_TOP * 1.01)

RC_R, RC_C, RC_TOL_R, RC_TOL_C = 10e3, 100e-9, 1.0, 10.0
RC_PARTS = [{"ref": "R1", "ratings": {"tolerance_pct": RC_TOL_R}},
            {"ref": "C1", "ratings": {"tolerance_pct": RC_TOL_C}}]
RC_SRC = [{"ref": "V1", "net_pos": "VIN", "net_neg": "0", "ac_mag_v": 1.0}]
RC_AC = {"kind": "ac", "start_hz": 1, "stop_hz": 100e3, "points_per_decade": 100}
RC_FC = 1 / (2 * math.pi * RC_R * RC_C)                      # 159.15 Hz
RC_FC_HI = RC_FC / ((1 - RC_TOL_R / 100) * (1 - RC_TOL_C / 100))
RC_FC_LO = RC_FC / ((1 + RC_TOL_R / 100) * (1 + RC_TOL_C / 100))


def _mag_db(f, rc):
    return -10 * math.log10(1 + (2 * math.pi * f * rc) ** 2)


@pytest.fixture()
def divider(tmp_path) -> Path:
    p = tmp_path / "div.cir"
    p.write_text("* divider\nR1 VIN VOUT 30k\nR2 VOUT 0 10k\n.end\n")
    return p


@pytest.fixture()
def rc(tmp_path) -> Path:
    p = tmp_path / "rc.cir"
    p.write_text("* rc low-pass\nR1 VIN VOUT 10k\nC1 VOUT 0 100n\n.end\n")
    return p


def _div_wc(divider, **kw):
    return st.worst_case(divider, analysis={"kind": "op"},
                         measure={"probe": "VOUT"}, sources=DIV_SRC,
                         parts=DIV_PARTS, **kw)


def _div_mc(divider, **kw):
    return st.monte_carlo(divider, analysis={"kind": "op"},
                          measure={"probe": "VOUT"}, sources=DIV_SRC,
                          parts=DIV_PARTS, **kw)


def _rc_cut(fn, rc, **kw):
    return fn(rc, analysis=RC_AC, measure={"probe": "VOUT", "stat": "cutoff_hz"},
              sources=RC_SRC, parts=RC_PARTS, **kw)


# --- no simulator needed: numbers and tolerance resolution ---------------------

@pytest.mark.parametrize("token,want", [
    ("10k", 1e4), ("100n", 1e-7), ("1meg", 1e6), ("1MEG", 1e6),
    ("4.7u", 4.7e-6), ("1e3", 1e3), ("2.2E-6", 2.2e-6), ("10kOhm", 1e4),
    ("100nF", 1e-7), ("47", 47.0), (".5", 0.5),
    # SR-2615: the schematic convention is authoritative — M is MEGA. (This row
    # used to assert 1e-3, the ngspice reading; the netlist is now respelled
    # to 1Meg on load, so the nominal and the simulator agree on 1e6.)
    ("1M", 1e6), ("1m", 1e-3), ("4k7", 4700.0), ("1R5", 1.5),
])
def test_nominals_are_read_by_the_shared_schematic_convention_parser(token, want):
    from kicad_mcp import component_values
    assert st.parse_value is component_values.parse_value      # not a second parser
    assert st.parse_value(token) == pytest.approx(want, rel=1e-12)


@pytest.mark.parametrize("token", ["{rval}", "Dgen", "", "10k5x", "4.7u/16V", "1MF"])
def test_the_parser_refuses_what_it_cannot_read(token):
    """A guess here would centre every run on the wrong circuit."""
    assert st.parse_value(token) is None


NETLIST = ("* t\nR2 a b 10k\nC1 b 0 100n\nR1 in a 1k\nL1 a c 10u\n"
           "R9 c 0 {rpar}\nV1 in 0 5\n"
           ".subckt blk p q\nR77 p q 1k\n.ends\n.end\n")


def test_tolerance_precedence_is_explicit_then_ratings_then_default():
    tol = st.resolve_tolerances(
        NETLIST,
        parts=[{"ref": "R1", "ratings": {"tolerance_pct": 0.5}},
               {"ref": "R2", "ratings": {"tolerance_pct": 0.5}},
               {"ref": "C1", "ratings": {"voltage_v": 16}}],   # no tolerance_pct
        tolerances={"R2": 0.1})
    v = tol["varied"]
    assert (v["R2"]["tolerance_pct"], v["R2"]["source"]) == (0.1, "explicit")
    assert (v["R1"]["tolerance_pct"], v["R1"]["source"]) == (0.5, "ratings")
    assert (v["C1"]["tolerance_pct"], v["C1"]["source"]) == (10.0, "default")
    assert (v["L1"]["tolerance_pct"], v["L1"]["source"]) == (20.0, "default")
    # THE contract: the parts that ran on an assumption are named.
    assert tol["defaulted"] == ["C1", "L1"]


def test_only_top_level_numeric_passives_vary_and_the_rest_say_why():
    tol = st.resolve_tolerances(NETLIST)
    assert list(tol["varied"]) == ["C1", "L1", "R1", "R2"]      # sorted by ref
    assert "R9" in tol["held"] and "{rpar}" in tol["held"]["R9"]
    assert "R77" not in tol["varied"] and "V1" not in tol["varied"]


def test_component_order_does_not_depend_on_netlist_line_order():
    lines = NETLIST.splitlines()
    shuffled = "\n".join([lines[0], *lines[1:5][::-1], *lines[5:]]) + "\n"
    assert (list(st.resolve_tolerances(shuffled)["varied"])
            == list(st.resolve_tolerances(NETLIST)["varied"]))


def test_a_whole_spec_is_accepted_as_parts_and_defaults_can_be_restated():
    tol = st.resolve_tolerances(
        NETLIST, parts={"parts": [{"ref": "R1", "ratings": {"tolerance_pct": 2}}]},
        default_tolerance_pct={"C": 5})
    assert tol["varied"]["R1"]["tolerance_pct"] == 2.0
    assert tol["varied"]["C1"]["tolerance_pct"] == 5.0
    assert tol["defaults_pct"] == {"R": 1.0, "C": 5.0, "L": 20.0}


def test_components_narrows_and_a_zero_tolerance_is_held():
    tol = st.resolve_tolerances(NETLIST, components=["r1", "C1"],
                                tolerances={"C1": 0})
    assert list(tol["varied"]) == ["R1"]
    assert tol["held"]["R2"] == "not in components"
    assert "0 %" in tol["held"]["C1"]


@pytest.mark.parametrize("kw,match", [
    ({"tolerances": {"R5": 1}}, "R5"),                # a typo must not be silent
    ({"components": ["R5"]}, "R5"),
    ({"tolerances": {"R1": -1}}, r"\[0, 100\)"),
    ({"parts": [{"ref": "R1", "ratings": {"tolerance_pct": 150}}]}, r"\[0, 100\)"),
    ({"default_tolerance_pct": {"Q": 1}}, "component classes"),
])
def test_bad_tolerance_input_is_refused(kw, match):
    with pytest.raises(ValueError, match=match):
        st.resolve_tolerances(NETLIST, **kw)


def test_a_wrong_type_is_a_type_error():
    with pytest.raises(TypeError, match="must be a number"):
        st.resolve_tolerances(NETLIST, tolerances={"R1": "1%"})
    with pytest.raises(TypeError, match="list of spec part dicts"):
        st.resolve_tolerances(NETLIST, parts=["R1"])


def test_bad_call_shapes_are_refused_before_any_simulation(divider):
    for kw, match in [
        ({"runs": 1}, "runs"), ({"runs": 10**6}, "runs"),
        ({"distribution": "normal"}, "distribution"),
        ({"limits": {"lo": 1}}, "limits"),
        ({"limits": {"min": 2, "max": 1}}, "above"),
    ]:
        with pytest.raises(ValueError, match=match):
            _div_mc(divider, **kw)
    for kw in ({"seed": "x"}, {"runs": 2.5}, {"runs": True}):
        with pytest.raises(TypeError, match="must be an integer"):
            _div_mc(divider, **kw)
    with pytest.raises(ValueError, match="method"):
        _div_wc(divider, method="rss")
    with pytest.raises(ValueError, match=r"measure\.stat"):
        st.worst_case(divider, analysis={"kind": "op"},
                      measure={"probe": "VOUT", "stat": "cutoff_hz"})
    with pytest.raises(ValueError, match="at_hz"):
        st.worst_case(divider, analysis=RC_AC,
                      measure={"probe": "VOUT", "stat": "magnitude_db_at"})


# --- acceptance: analytic worst case, divider ----------------------------------

@requires_ngspice
def test_divider_worst_case_matches_the_closed_form(divider):
    w = _div_wc(divider)
    assert w["ok"], w
    assert w["nominal"] == pytest.approx(0.25, rel=DIVIDER_REL)
    assert w["max"]["value"] == pytest.approx(DIV_HI, rel=DIVIDER_REL)
    assert w["min"]["value"] == pytest.approx(DIV_LO, rel=DIVIDER_REL)
    # ... and it found them at the right corner, not by luck.
    assert w["max"]["corner"] == {"R1": -1, "R2": +1}
    assert w["min"]["corner"] == {"R1": +1, "R2": -1}
    assert w["max"]["values"] == pytest.approx({"R1": 29700.0, "R2": 10500.0})
    assert w["defaulted"] == [] and w["non_monotonic"] == []
    assert not w["warnings"]


@requires_ngspice
def test_signed_corners_cost_2n_plus_3_runs_and_say_how_they_work(divider):
    w = _div_wc(divider)
    # nominal + parse check + 2 probes per part + 2 corners
    assert w["simulations"] == 2 * 2 + 4
    assert w["method"] == "sensitivity_signed_corners"
    assert "BLIND SPOT" in w["method_note"]
    assert "inside the box" in w["method_note"]


@requires_ngspice
def test_divider_sensitivity_ranks_the_looser_resistor_first(divider):
    w = _div_wc(divider)
    ranked = [e["ref"] for e in w["sensitivity"]]
    assert ranked == ["R2", "R1"]                    # 5 % beats 1 %
    by = {e["ref"]: e for e in w["sensitivity"]}
    assert by["R2"]["direction"] == 1 and by["R1"]["direction"] == -1
    # d(ratio)/ratio = (1 - ratio) * dR/R = 0.75 %/% at ratio 0.25
    assert by["R2"]["pct_per_pct"] == pytest.approx(0.75, abs=2e-3)
    assert by["R1"]["pct_per_pct"] == pytest.approx(-0.75, abs=2e-3)
    assert sum(e["share"] for e in w["sensitivity"]) == pytest.approx(1.0)


@requires_ngspice
def test_worst_case_pass_and_margin_against_a_stated_limit(divider):
    limits = {"min": 0.23, "max": 0.27}
    supply_held = _div_wc(divider, limits=limits)       # nothing says V1 is exact
    assert supply_held["pass"] is None and supply_held["held_in_path"] == ["V1"]
    inside = st.worst_case(divider, analysis={"kind": "op"}, measure={"probe": "VOUT"},
                           sources=DIV_SRC, limits=limits,
                           tolerances={"R1": TOL_TOP, "R2": TOL_BOT, "V1": 0})
    assert inside["pass"] is True
    assert inside["margin"]["to_max"] == pytest.approx(0.27 - DIV_HI, abs=1e-6)
    assert inside["margin"]["to_min"] == pytest.approx(DIV_LO - 0.23, abs=1e-6)
    tight = _div_wc(divider, limits={"max": 0.26})
    assert tight["pass"] is False and tight["margin"]["to_max"] < 0
    assert _div_wc(divider)["pass"] is None          # no limit, no verdict


@requires_ngspice
def test_exhaustive_agrees_with_the_signed_corners(divider, rc):
    for signed, full in [
        (_div_wc(divider), _div_wc(divider, method="exhaustive")),
        (_rc_cut(st.worst_case, rc), _rc_cut(st.worst_case, rc, method="exhaustive")),
    ]:
        assert full["ok"] and full["method"] == "exhaustive_corners"
        assert full["max"]["value"] == signed["max"]["value"]
        assert full["min"]["value"] == signed["min"]["value"]
        assert full["max"]["corner"] == signed["max"]["corner"]


# --- acceptance: agrees with derating's divider_tolerance -----------------------

@pytest.fixture(scope="module")
def divider_spec():
    return {"parts": [dict(p, at_mm=[100, 50 + 8 * i])
                      for i, p in enumerate(DIV_PARTS)],
            "nets": [{"name": "+12V", "nodes": [["R1", "1"]]},
                     {"name": "FB", "nodes": [["R1", "2"], ["R2", "1"]]},
                     {"name": "GND", "nodes": [["R2", "2"]]}]}


@requires_ngspice
def test_divider_agrees_with_derating_from_one_spec(divider_spec, tmp_path):
    """ONE spec feeds both: derating's closed form reads
    ``ratings.tolerance_pct`` off the parsed circuit; the SPICE worst case
    reads the same field off the same parts list and simulates the schematic
    ``build_project`` emits from it. Their answers must be the same number."""
    finding = next(
        f for f in check_derating(parse_spec(divider_spec, strict=True)).findings
        if f.check == "divider_tolerance")
    built = build_project(divider_spec, tmp_path, project_name="div2587",
                          sch_gd_levers={"wire_net_names": True})
    w = st.worst_case(
        built["files"]["sch"], analysis={"kind": "op"}, measure={"probe": "FB"},
        sources=[{"ref": "V1", "net_pos": "+12V", "dc_v": 12.0}],
        parts=divider_spec["parts"])
    assert w["ok"], w
    assert {r: (t["tolerance_pct"], t["source"]) for r, t in w["tolerances"].items()} \
        == {"R1": (TOL_TOP, "ratings"), "R2": (TOL_BOT, "ratings")}
    assert w["nominal"] == pytest.approx(3.0, rel=DIVIDER_REL)
    # derating reports the ±% output error, rounded to 4 dp
    assert finding.stress == pytest.approx(4.5226, abs=1e-4)      # the closed form
    assert w["max_deviation_pct"] == pytest.approx(finding.stress, abs=2e-3)
    # and the two ends individually, against the ratios in derating's detail
    assert w["max"]["value"] / 12.0 == pytest.approx(DIV_HI, rel=DIVIDER_REL)
    assert w["min"]["value"] / 12.0 == pytest.approx(DIV_LO, rel=DIVIDER_REL)
    assert f"{DIV_LO:.4f}..{DIV_HI:.4f}" in finding.detail


# --- acceptance: analytic worst case, RC low-pass --------------------------------

@requires_ngspice
def test_rc_cutoff_worst_case_matches_the_closed_form(rc):
    w = _rc_cut(st.worst_case, rc)
    assert w["ok"], w
    assert w["nominal"] == pytest.approx(RC_FC, rel=CUTOFF_REL)
    assert w["max"]["value"] == pytest.approx(RC_FC_HI, rel=CUTOFF_REL)   # 178.6 Hz
    assert w["min"]["value"] == pytest.approx(RC_FC_LO, rel=CUTOFF_REL)   # 143.3 Hz
    # f_c falls as either part grows: highest cutoff is both parts LOW.
    assert w["max"]["corner"] == {"C1": -1, "R1": -1}
    assert w["min"]["corner"] == {"C1": +1, "R1": +1}
    assert [e["ref"] for e in w["sensitivity"]] == ["C1", "R1"]   # 10 % vs 1 %
    for e in w["sensitivity"]:                                    # f_c ∝ 1/(RC)
        assert e["pct_per_pct"] == pytest.approx(-1.0, abs=0.02)


@requires_ngspice
def test_rc_attenuation_at_a_fixed_frequency_matches_the_closed_form(rc):
    f = 1000.0
    w = st.worst_case(rc, analysis=RC_AC,
                      measure={"probe": "VOUT", "stat": "magnitude_db_at", "at_hz": f},
                      sources=RC_SRC, parts=RC_PARTS)
    assert w["ok"], w
    rc_nom = RC_R * RC_C
    assert w["nominal"] == pytest.approx(_mag_db(f, rc_nom), abs=MAG_DB_ABS)
    assert w["min"]["value"] == pytest.approx(           # most attenuation: RC high
        _mag_db(f, rc_nom * 1.01 * 1.10), abs=MAG_DB_ABS)
    assert w["max"]["value"] == pytest.approx(
        _mag_db(f, rc_nom * 0.99 * 0.90), abs=MAG_DB_ABS)


@requires_ngspice
def test_a_part_on_a_default_tolerance_is_named_in_the_result(rc):
    """Only R1 declares a tolerance; C1 runs on the stated 10 % default and the
    result must say so, in the data AND in a warning a reader will see."""
    for fn, kw in ((st.worst_case, {}), (st.monte_carlo, {"runs": 5})):
        r = fn(rc, analysis=RC_AC, measure={"probe": "VOUT", "stat": "cutoff_hz"},
               sources=RC_SRC, parts=RC_PARTS[:1], **kw)
        assert r["ok"], r
        assert r["defaulted"] == ["C1"]
        assert r["tolerances"]["C1"] == {"nominal": pytest.approx(1e-7),
                                         "tolerance_pct": 10.0, "source": "default"}
        assert r["tolerances"]["R1"]["source"] == "ratings"
        assert r["default_tolerance_pct"]["C"] == 10.0
        assert any("DEFAULT tolerance (C1)" in w for w in r["warnings"])


# --- acceptance: seeded determinism ---------------------------------------------

@requires_ngspice
def test_same_seed_is_identical_and_a_different_seed_is_not(divider):
    a = _div_mc(divider, runs=40, seed=7, limits={"min": 0.245, "max": 0.255})
    b = _div_mc(divider, runs=40, seed=7, limits={"min": 0.245, "max": 0.255})
    c = _div_mc(divider, runs=40, seed=8, limits={"min": 0.245, "max": 0.255})
    assert a["ok"] and len(a["samples"]) == 40
    drop = ("artifacts",)
    assert ({k: v for k, v in a.items() if k not in drop}
            == {k: v for k, v in b.items() if k not in drop})
    assert a["samples"] != c["samples"]
    assert a["seed"] == 7 and c["seed"] == 8


@requires_ngspice
def test_the_draw_does_not_touch_the_global_rng(divider):
    import random
    random.seed(123)
    want = random.random()
    random.seed(123)
    _div_mc(divider, runs=5, seed=1)
    assert random.random() == want


@requires_ngspice
def test_samples_do_not_move_with_netlist_order_or_hash_seed(tmp_path):
    """Results on this repo have moved with PYTHONHASHSEED before. Components
    are drawn in sorted-ref order, so neither the hash seed nor the order of
    the device lines may change a sample."""
    code = (
        "import json, sys, pathlib\n"
        "from kicad_mcp import spice_tolerance as st\n"
        "p = pathlib.Path(sys.argv[1]); p.mkdir()\n"
        "c = p / 'd.cir'; c.write_text(sys.argv[2].replace('|', chr(10)))\n"
        "r = st.monte_carlo(c, analysis={'kind': 'op'}, measure={'probe': 'VOUT'},\n"
        "    sources=[{'ref': 'V1', 'net_pos': 'VIN', 'net_neg': '0', 'dc_v': 1.0}],\n"
        "    tolerances={'R1': 1, 'R2': 5, 'R3': 2}, runs=12, seed=3)\n"
        "print(json.dumps([r['ok'], r['samples'], [e['ref'] for e in r['sensitivity']]]))\n")
    fwd = "* d|R1 VIN VOUT 30k|R2 VOUT 0 10k|R3 VOUT 0 100k|.end|"
    rev = "* d|R3 VOUT 0 100k|R2 VOUT 0 10k|R1 VIN VOUT 30k|.end|"
    outs = []
    for i, (hashseed, net) in enumerate([("0", fwd), ("1", fwd), ("4242", rev)]):
        env = dict(os.environ, PYTHONHASHSEED=hashseed,
                   PYTHONPATH=str(REPO / "kicad_mcp"))
        res = subprocess.run([sys.executable, "-c", code, str(tmp_path / f"w{i}"), net],
                             capture_output=True, text=True, env=env, timeout=120,
                             check=False)
        assert res.returncode == 0, res.stderr
        outs.append(json.loads(res.stdout.strip().splitlines()[-1]))
    assert outs[0][0] is True and len(outs[0][1]) == 12
    assert outs[0] == outs[1] == outs[2]


# --- acceptance: Monte Carlo never leaves the worst-case bounds ------------------

@requires_ngspice
@pytest.mark.parametrize("distribution", ["uniform", "gaussian"])
def test_monte_carlo_stays_inside_the_worst_case_bounds_divider(divider, distribution):
    w = _div_wc(divider)
    m = _div_mc(divider, runs=300, seed=11, distribution=distribution)
    assert m["ok"] and m["failed_runs"] == 0 and m["stats"]["n"] == 300
    assert w["min"]["value"] <= m["stats"]["min"] <= m["stats"]["max"] <= w["max"]["value"]
    assert min(m["samples"]) == m["stats"]["min"]
    assert max(m["samples"]) == m["stats"]["max"]
    # not vacuous: the samples actually spread across a good part of the band
    span = w["max"]["value"] - w["min"]["value"]
    assert m["stats"]["max"] - m["stats"]["min"] > (0.6 if distribution == "uniform"
                                                    else 0.3) * span
    assert m["distribution"]["kind"] == distribution


@requires_ngspice
def test_monte_carlo_stays_inside_the_worst_case_bounds_rc(rc):
    w = _rc_cut(st.worst_case, rc)
    m = _rc_cut(st.monte_carlo, rc, runs=200, seed=5)
    assert m["ok"] and m["failed_runs"] == 0
    assert w["min"]["value"] <= m["stats"]["min"] <= m["stats"]["max"] <= w["max"]["value"]
    assert m["stats"]["max"] - m["stats"]["min"] > 0.6 * (w["max"]["value"]
                                                          - w["min"]["value"])
    assert m["nominal"] == w["nominal"]


# --- distribution, pass rate, sensitivity ---------------------------------------

@requires_ngspice
def test_monte_carlo_returns_the_distribution(divider):
    m = _div_mc(divider, runs=200, seed=1, histogram_bins=8)
    s = m["stats"]
    assert s["min"] <= s["p01"] <= s["p05"] <= s["median"] <= s["p95"] <= s["p99"] <= s["max"]
    assert s["mean"] == pytest.approx(sum(m["samples"]) / 200)
    assert s["mean"] == pytest.approx(0.25, abs=2e-3)
    # uniform ±5 % on R2 dominates: sigma ~ 0.75 * 5 % / sqrt(3) of 0.25
    assert s["std"] == pytest.approx(0.25 * 0.75 * 0.05 / math.sqrt(3), rel=0.15)
    h = m["histogram"]
    assert len(h["counts"]) == 8 and len(h["edges"]) == 9
    assert sum(h["counts"]) == 200
    assert h["edges"][0] == s["min"] and h["edges"][-1] == pytest.approx(s["max"])
    assert s["max_pct_of_nominal"] == pytest.approx((s["max"] - 0.25) / 0.25 * 100)
    assert "samples" not in _div_mc(divider, runs=5, return_samples=False)


@requires_ngspice
def test_pass_rate_counts_the_samples_inside_the_stated_limit(divider):
    lim = {"min": 0.245, "max": 0.255}
    m = _div_mc(divider, runs=200, seed=1, limits=lim)
    inside = sum(1 for v in m["samples"] if lim["min"] <= v <= lim["max"])
    assert m["pass_count"] == inside and 0 < inside < 200     # a real split
    assert m["pass_rate"] == inside / 200
    lo, hi = m["pass_rate_ci95"]
    assert 0 <= lo < m["pass_rate"] < hi <= 1
    assert _div_mc(divider, runs=50, limits={"min": 0.2, "max": 0.3})["pass_rate"] == 1.0
    assert _div_mc(divider, runs=50, limits={"max": 0.2})["pass_rate"] == 0.0
    none = _div_mc(divider, runs=5)
    assert none["pass_rate"] is None and "pass_count" not in none


@requires_ngspice
def test_monte_carlo_ranks_the_dominant_component_first(divider, rc):
    m = _div_mc(divider, runs=300, seed=2)
    sens = m["sensitivity"]
    assert [e["ref"] for e in sens] == ["R2", "R1"]
    assert sens[0]["correlation"] > 0.9 and sens[1]["correlation"] < 0
    # slope: 0.25 * 0.75 %/% = 1.875e-3 V per percent of R2
    assert sens[0]["slope_per_pct"] == pytest.approx(1.875e-3, rel=0.05)
    assert m["sensitivity_r_squared_sum"] == pytest.approx(1.0, abs=0.1)
    assert [e["ref"] for e in _rc_cut(st.monte_carlo, rc, runs=150, seed=2)
            ["sensitivity"]] == ["C1", "R1"]


# --- the blind spot, detected where it can be -----------------------------------

@requires_ngspice
def test_a_resonance_read_at_a_fixed_frequency_is_flagged_non_monotonic(tmp_path):
    """Series RLC, output across R, read at f0: the response PEAKS at nominal,
    so every corner is lower than the true maximum. Corner analysis cannot
    bound that — it must say so rather than report a tidy pair of numbers."""
    L, C = 1e-3, 1e-6
    f0 = 1 / (2 * math.pi * math.sqrt(L * C))                 # 5033 Hz
    cir = tmp_path / "rlc.cir"
    cir.write_text("* series rlc band-pass\nL1 VIN a 1m\nC1 a VOUT 1u\n"
                   "R1 VOUT 0 10\n.end\n")
    kw = {
        "analysis": {"kind": "ac", "start_hz": 1e3, "stop_hz": 30e3,
                  "points_per_decade": 400},
        "measure": {"probe": "VOUT", "stat": "magnitude_db_at", "at_hz": f0},
        "sources": RC_SRC, "tolerances": {"L1": 5, "C1": 5, "R1": 0}}
    w = st.worst_case(cir, **kw)
    assert w["ok"], w
    assert "R1" in w["held"]
    assert w["non_monotonic"] == ["C1", "L1"]
    assert any("non-monotonic in C1, L1" in x for x in w["warnings"])
    assert "Cross-check with spice_monte_carlo" in " ".join(w["warnings"])
    # every probe is BELOW nominal: the peak sits inside the box
    for e in w["sensitivity"]:
        assert e["delta_plus"] < 0 and e["delta_minus"] < 0
    # so the reported maximum is nominal itself (0 dB), never a corner above it
    assert w["max"]["value"] == pytest.approx(0.0, abs=0.01)
    assert w["max"]["value"] >= w["signed_corners"]["max"]
    # The true vertex minimum is L and C both LOW: X = Z0 (0.95 - 1/0.95),
    # Z0 = sqrt(L/C) = 31.6 ohm against R = 10 ⇒ -0.435 dB. Exhaustive finds
    # it; the signed pair is only guaranteed not to be deeper than that.
    z0 = math.sqrt(L / C)
    true_min = -10 * math.log10(1 + (z0 * (0.95 - 1 / 0.95) / 10) ** 2)
    full = st.worst_case(cir, method="exhaustive", **kw)
    assert full["min"]["value"] == pytest.approx(true_min, abs=0.01)
    assert full["min"]["corner"] == {"C1": -1, "L1": -1}
    assert w["min"]["value"] >= full["min"]["value"]
    assert full["non_monotonic"] == ["C1", "L1"]
    assert "vertices only" in full["method_note"]


# --- failure is reported, never averaged away -----------------------------------

@requires_ngspice
def test_a_probe_that_is_not_in_the_circuit_fails_the_call(divider):
    for r in (st.worst_case(divider, analysis={"kind": "op"},
                            measure={"probe": "NOPE"}, sources=DIV_SRC),
              st.monte_carlo(divider, analysis={"kind": "op"},
                             measure={"probe": "NOPE"}, sources=DIV_SRC, runs=3)):
        assert r["ok"] is False
        assert "nominal run failed" in r["errors"][0]
        assert "stats" not in r and "max" not in r


@requires_ngspice
def test_a_circuit_with_nothing_to_vary_is_not_reported_as_zero_spread(tmp_path):
    cir = tmp_path / "x.cir"
    cir.write_text("* nothing numeric\nR1 VIN VOUT {rtop}\n.param rtop=1k\n"
                   "R2 VOUT 0 1k\n.end\n")
    r = st.worst_case(cir, analysis={"kind": "op"}, measure={"probe": "VOUT"},
                      sources=DIV_SRC, components=["R1"])
    assert r["ok"] is False and "no component to vary" in r["errors"][0]
    assert "R1" in r["held"]


@requires_ngspice
def test_failed_runs_fail_the_result_and_are_not_counted_as_passes(divider, monkeypatch):
    real = st.simulation.simulate
    calls = {"n": 0}

    def flaky(*a, **kw):
        calls["n"] += 1
        if calls["n"] in (4, 7):                 # two of the Monte Carlo draws
            return {"ok": False, "errors": ["singular matrix"], "artifacts": {}}
        return real(*a, **kw)

    monkeypatch.setattr(st.simulation, "simulate", flaky)
    m = _div_mc(divider, runs=10, seed=1, limits={"min": 0.0, "max": 1.0})
    assert m["ok"] is False and m["failed_runs"] == 2
    assert m["stats"]["n"] == 8 and m["pass_count"] == 8
    assert [f["run"] for f in m["failures"]] == [1, 4]
    assert "singular matrix" in m["failures"][0]["error"]
    assert set(m["failures"][0]["values"]) == {"R1", "R2"}
    # the surviving samples are the SAME draws an unfailed run would have made
    monkeypatch.setattr(st.simulation, "simulate", real)
    clean = _div_mc(divider, runs=10, seed=1)["samples"]
    assert m["samples"] == [v for i, v in enumerate(clean) if i not in (1, 4)]


@requires_ngspice
def test_a_value_read_differently_from_ngspice_refuses_the_run(divider, monkeypatch):
    """Every perturbed run is centred on OUR reading of the value token. If
    that is not the simulator's reading, the distribution is of a different
    circuit — refuse, do not report."""
    real = st.parse_value
    monkeypatch.setattr(st, "parse_value",
                        lambda tok: 3e3 if tok == "30k" else real(tok))
    w = _div_wc(divider)
    assert w["ok"] is False and "value-parse check failed" in w["errors"][0]
    assert "max" not in w


# --- the MCP seam ---------------------------------------------------------------

def _call(name, args):
    import kicad_mcp.server as server
    out = asyncio.run(server.mcp._tool_manager.call_tool(name, args))
    return out


@requires_ngspice
def test_both_tools_answer_through_the_registered_server(divider):
    """The tools as an MCP client reaches them: JSON arguments in, the library
    result out, and the same numbers as the direct call."""
    args = {"source": str(divider), "analysis": {"kind": "op"},
            "measure": {"probe": "VOUT"}, "sources": DIV_SRC, "parts": DIV_PARTS,
            "limits": {"min": 0.245, "max": 0.255}}
    w = _call("spice_worst_case", args)
    assert w["ok"] and w["pass"] is False
    assert w["max"]["value"] == pytest.approx(DIV_HI, rel=DIVIDER_REL)
    assert w["min"]["value"] == pytest.approx(DIV_LO, rel=DIVIDER_REL)
    m = _call("spice_monte_carlo", {**args, "runs": 60, "seed": 9})
    assert m["ok"] and len(m["samples"]) == 60
    assert m["samples"] == _div_mc(divider, runs=60, seed=9)["samples"]
    assert 0 < m["pass_rate"] < 1
    assert w["min"]["value"] <= min(m["samples"]) and max(m["samples"]) <= w["max"]["value"]
    json.dumps(w), json.dumps(m)                  # the result is JSON all the way


def test_tools_are_registered_grouped_and_described_within_the_client_limit():
    import kicad_mcp.server as server
    tools = {t.name: t for t in server.mcp._tool_manager.list_tools()}
    groups = json.loads((REPO / "evals" / "tool_groups.json").read_text())["groups"]
    for name in ("spice_monte_carlo", "spice_worst_case"):
        assert name in tools and hasattr(server, name)
        assert name in groups["simulation"]["tools"]
        desc = tools[name].description
        assert len(desc) <= 2000                  # the client cuts at 2048 (SR-2196)
        for word in ("tolerance_pct", "defaulted", "limits", "measure"):
            assert word in desc, (name, word)
        required = tools[name].parameters["required"]
        assert set(required) == {"source", "analysis", "measure"}
    assert "BLIND SPOT" in tools["spice_worst_case"].description
    assert "seed" in tools["spice_monte_carlo"].description

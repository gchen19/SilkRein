"""Tests for the 555 design-template library (SR-326).

Three tiers:
  * synthesis unit tests — solving, E-series snapping, param validation
    (fast, no KiCad);
  * build + ERC + render — every template's emitted spec must build cleanly
    through ``build_project`` and pass ERC with zero errors (only the expected
    ``isolated_pin_label`` warnings on exposed interface pins);
  * a slow, ngspice-backed value check that the astable's achieved frequency
    matches an independent transient simulation within 10%.
"""
from __future__ import annotations

import math
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.templates import (
    TEMPLATES, TemplateError, list_templates, synthesize_from_template)

ALL_TEMPLATES = sorted(n for n in TEMPLATES if n.startswith("ne555_"))


# --- synthesis unit tests ----------------------------------------------------
class TestRegistry:
    def test_list_templates(self):
        names = {t["name"] for t in list_templates()}
        assert names == {"ne555_astable", "ne555_monostable", "ne555_pwm", "ble_soc_antenna"}
        assert all(t["summary"] for t in list_templates())

    def test_unknown_template(self):
        with pytest.raises(TemplateError, match="unknown template"):
            synthesize_from_template("ne555_bogus", {})

    def test_params_must_be_dict(self):
        with pytest.raises(TemplateError, match="params must be a dict"):
            synthesize_from_template("ne555_astable", [1, 2, 3])

    @pytest.mark.parametrize("name", ALL_TEMPLATES)
    def test_result_shape(self, name):
        r = synthesize_from_template(name, {})
        assert r["ok"] is True
        assert r["template"] == name
        assert set(r["spec"]) == {"parts", "nets"}
        assert r["spec"]["parts"] and r["spec"]["nets"]
        assert isinstance(r["achieved"], dict) and r["achieved"]
        assert isinstance(r["notes"], list) and r["notes"]
        assert r["available"] == sorted(TEMPLATES)

    @pytest.mark.parametrize("name", ALL_TEMPLATES)
    def test_unknown_param_rejected(self, name):
        with pytest.raises(TemplateError, match="unknown parameter"):
            synthesize_from_template(name, {"nonsense": 1})

    @pytest.mark.parametrize("name", ALL_TEMPLATES)
    def test_every_part_has_symbol_and_footprint(self, name):
        spec = synthesize_from_template(name, {})["spec"]
        for p in spec["parts"]:
            assert p["symbol"] and ":" in p["symbol"], p
            assert p["footprint"], p
            assert p["properties"]["Fab_Footprint"], p

    @pytest.mark.parametrize("name", ALL_TEMPLATES)
    def test_default_mount_is_tht(self, name):
        """SR-460: by default the emitted footprint IS the through-hole land.

        Library-qualified (``lib:name``) and identical to ``Fab_Footprint`` —
        no SMD placeholder in the buildable spec.
        """
        spec = synthesize_from_template(name, {})["spec"]
        for p in spec["parts"]:
            assert ":" in p["footprint"], p
            assert p["footprint"] == p["properties"]["Fab_Footprint"], p

    @pytest.mark.parametrize("name", ALL_TEMPLATES)
    def test_mount_smd_keeps_placeholders(self, name):
        """``mount="smd"`` preserves the historical compact placeholders."""
        spec = synthesize_from_template(name, {"mount": "smd"})["spec"]
        for p in spec["parts"]:
            assert ":" not in p["footprint"], p  # catalog name, not lib:name
            assert p["footprint"] != p["properties"]["Fab_Footprint"], p

    @pytest.mark.parametrize("name", ALL_TEMPLATES)
    def test_mount_invalid_rejected(self, name):
        with pytest.raises(TemplateError, match="mount must be"):
            synthesize_from_template(name, {"mount": "bga"})

    @pytest.mark.parametrize("name", ALL_TEMPLATES)
    def test_ne555_reset_tied_to_vcc(self, name):
        """RESET (pin 4) must sit on VCC on every 555 topology."""
        spec = synthesize_from_template(name, {})["spec"]
        vcc = next(n for n in spec["nets"] if n["name"] == "VCC")
        assert ["U1", "4"] in [list(x) for x in vcc["nodes"]]
        assert ["U1", "8"] in [list(x) for x in vcc["nodes"]]

    @pytest.mark.parametrize("name", ALL_TEMPLATES)
    def test_all_net_nodes_reference_real_parts(self, name):
        spec = synthesize_from_template(name, {})["spec"]
        refs = {p["ref"] for p in spec["parts"]}
        for net in spec["nets"]:
            for ref, _pad in net["nodes"]:
                assert ref in refs, f"{net['name']} references missing {ref}"


class TestAstableSolve:
    def test_freq_duty_snapped(self):
        r = synthesize_from_template("ne555_astable", {"freq": 1000, "duty": 0.6})
        a = r["achieved"]
        # solved + E-series snapped, achieved within 5% of the 1 kHz target
        assert abs(a["freq_hz"] - 1000) / 1000 < 0.05
        assert abs(a["duty_high"] - 0.6) < 0.03
        assert a["ra_ohm"] > 0 and a["rb_ohm"] > 0 and a["c_farad"] > 0

    def test_duty_below_half_rejected(self):
        with pytest.raises(TemplateError, match="ne555_pwm"):
            synthesize_from_template("ne555_astable", {"duty": 0.4})

    def test_unreachable_freq_reports_range(self):
        with pytest.raises(TemplateError, match="achievable range"):
            synthesize_from_template("ne555_astable", {"freq": 5e5, "duty": 0.9})

    def test_explicit_values_bypass_solver(self):
        r = synthesize_from_template(
            "ne555_astable", {"ra": 10e3, "rb": 47e3, "c": 10e-9})
        a = r["achieved"]
        expect = 1.44 / ((10e3 + 2 * 47e3) * 10e-9)
        assert math.isclose(a["freq_hz"], expect, rel_tol=1e-3)

    def test_partial_explicit_rejected(self):
        with pytest.raises(TemplateError, match="all of ra, rb, c"):
            synthesize_from_template("ne555_astable", {"ra": 10e3})


class TestMonostableSolve:
    def test_pulse_width_snapped(self):
        r = synthesize_from_template("ne555_monostable", {"pulse_width": 1e-3})
        a = r["achieved"]
        assert abs(a["pulse_width_s"] - 1e-3) / 1e-3 < 0.05
        assert a["r_ohm"] > 0 and a["c_farad"] > 0

    def test_trig_exposed_with_pullup(self):
        spec = synthesize_from_template("ne555_monostable", {})["spec"]
        trig = next(n for n in spec["nets"] if n["name"] == "TRIG")
        # TRIG carries the 555 input pin AND a pull-up leg (ERC driver).
        assert ["U1", "2"] in [list(x) for x in trig["nodes"]]
        assert len(trig["nodes"]) >= 2

    def test_explicit_rc(self):
        r = synthesize_from_template("ne555_monostable", {"r": 100e3, "c": 10e-9})
        assert math.isclose(r["achieved"]["pulse_width_s"], 1.1 * 100e3 * 10e-9,
                            rel_tol=1e-6)


class TestPwmSolve:
    def test_defaults(self):
        r = synthesize_from_template("ne555_pwm", {"freq": 1000})
        a = r["achieved"]
        assert abs(a["freq_hz"] - 1000) / 1000 < 0.15  # constant-freq approx
        assert a["duty_range"] == [0.0, 1.0]

    def test_two_steering_diodes_and_pot(self):
        spec = synthesize_from_template("ne555_pwm", {})["spec"]
        syms = [p["symbol"] for p in spec["parts"]]
        assert syms.count("Diode:1N4148") == 2
        assert "Device:R_Potentiometer" in syms
        assert "Connector_Generic:Conn_01x04" in syms

    def test_header_breaks_out_vcc_gnd_out_ctrl(self):
        spec = synthesize_from_template("ne555_pwm", {})["spec"]
        by_name = {n["name"]: [list(x) for x in n["nodes"]] for n in spec["nets"]}
        assert ["J1", "1"] in by_name["VCC"]
        assert ["J1", "2"] in by_name["GND"]
        assert ["J1", "3"] in by_name["OUT"]
        assert ["J1", "4"] in by_name["CV"]


# --- build + ERC + render ----------------------------------------------------
@pytest.fixture(scope="module")
def _kicad():
    from kicad_mcp.cli import KiCadCli
    cli = KiCadCli()
    if not cli.binary or not Path(cli.binary).exists():
        pytest.skip("kicad-cli not available")
    return cli


# SR-1800: on sch_gd (the one engine since SR-1732) the astable template carried an
# unconnected_wire_endpoint ERC error. Gone since SR-126 (e548242b, legibility guard
# default ON): kicad-cli ERC on the emit is 0 errors, one expected
# isolated_pin_label warning, and the strict xfail XPASSed. Kept as an empty map
# so a future template regression is re-declared here, strict again.
_ERC_XFAIL: dict[str, str] = {}


@pytest.mark.parametrize("name", [
    pytest.param(n, marks=pytest.mark.xfail(reason=_ERC_XFAIL[n], strict=True))
    if n in _ERC_XFAIL else n for n in ALL_TEMPLATES])
def test_template_builds_erc_clean(name, _kicad, tmp_path):
    """Each template's emitted spec builds and passes ERC with 0 errors.

    ``isolated_pin_label`` warnings on exposed interface pins (OUT / TRIG)
    are expected per CLAUDE.md and are not errors.
    """
    from kicad_mcp.authoring import build_project

    spec = synthesize_from_template(name, {})["spec"]
    out = tmp_path / name
    # SR-999: pinned to legacy to keep this gate measuring what it was
    # recorded against. NOT cosmetic — measured on 81b5027b, sch_gd emits
    # an extra `unconnected_wire_endpoint` warning on ne555_astable
    # (legacy: 1 violation / 0 errors; sch_gd: 2 / 0), i.e. a dangling wire
    # end. That is a real sch_gd emission defect tracked in SR-999 for the
    # SR-710 owners; pinning here restores the signal without hiding it.
    res = build_project(spec, out, project_name=name)
    assert res["ok"], res

    erc = _kicad.erc(Path(res["files"]["sch"]), report_path=out / "erc.json")
    assert erc.returncode == 0, erc.stderr
    violations = [v for sheet in erc.report.get("sheets", [])
                  for v in sheet.get("violations", [])]
    errors = [v for v in violations if v["severity"] == "error"]
    assert not errors, f"{name}: ERC errors: {[v['type'] for v in errors]}"
    # any warnings left must be the accepted isolated-interface-pin kind
    warn_types = {v["type"] for v in violations if v["severity"] == "warning"}
    assert warn_types <= {"isolated_pin_label"}, (name, warn_types)


def test_pwm_tht_board_drc_clean(_kicad, tmp_path):
    """SR-460: the default (tht) pwm spec yields a PCB with real TH pads, DRC=0.

    One template only — DRC costs ~1s and the footprint path is shared, so
    pwm (the richest part mix: DIP + axial + pot + diodes + header) covers it.
    """
    from kicad_mcp.authoring import build_project

    spec = synthesize_from_template("ne555_pwm", {})["spec"]
    out = tmp_path / "pwm_tht"
    res = build_project(spec, out, project_name="pwm_tht")
    assert res["ok"], res

    pcb = Path(res["files"]["pcb"])
    assert "thru_hole" in pcb.read_text(), "no thru_hole pads in emitted PCB"

    drc = _kicad.drc(pcb, report_path=out / "drc.json")
    assert drc.returncode == 0, drc.stderr
    violations = drc.report.get("violations", [])
    assert not violations, [v.get("type") for v in violations]


@pytest.mark.parametrize("name", ALL_TEMPLATES)
def test_template_renders_png(name, _kicad, tmp_path):
    from kicad_mcp.authoring import build_project
    from kicad_mcp.rendering import render_schematic

    if shutil.which("pdftoppm") is None:
        pytest.skip("pdftoppm not available for rasterization")
    spec = synthesize_from_template(name, {})["spec"]
    out = tmp_path / name
    res = build_project(spec, out, project_name=name)
    r = render_schematic(res["files"]["sch"], out / f"{name}.png")
    assert r["ok"], r
    assert Path(r["png_path"]).is_file()
    assert r["width_px"] > 0 and r["height_px"] > 0


# --- slow ngspice value check ------------------------------------------------
def _ngspice() -> str | None:
    return shutil.which("ngspice")


_ASTABLE_DECK = """\
* 555 astable timing check — behavioral relaxation oscillator.
* The 555's SR latch + comparators are exactly a Schmitt trigger on the
* timing cap at the 1/3 and 2/3 VCC thresholds; ngspice's SW model with
* hysteresis reproduces it. The discharge switch shorts the Ra/Rb node to
* ground while charging is blocked, so f is set purely by ngspice's RC
* integration — an independent check of f = 1.44 / ((Ra + 2*Rb) * C).
.param VCC={vcc} Ra={ra} Rb={rb} Ct={c}
Vcc vcc 0 {{VCC}}
Rra vcc n7 {{Ra}}
Rrb n7 ncap {{Rb}}
Ccap ncap 0 {{Ct}} ic=0
* SW on when Vctrl > vt+vh (=2/3 VCC), off when < vt-vh (=1/3 VCC).
Sdis n7 0 ncap 0 swmod
.model swmod sw vt={{VCC/2}} vh={{VCC/6}} ron=1 roff=1e12
.tran {tstep} {tstop} uic
.control
run
wrdata {outfile} v(ncap)
.endc
.end
"""


@pytest.mark.slow
def test_astable_frequency_matches_ngspice():
    ng = _ngspice()
    if ng is None:
        pytest.skip("ngspice not available")

    r = synthesize_from_template("ne555_astable", {"freq": 1000, "duty": 0.6})
    a = r["achieved"]
    ra, rb, c, vcc = a["ra_ohm"], a["rb_ohm"], a["c_farad"], a["vcc"]
    f_pred = a["freq_hz"]
    period = 1.0 / f_pred

    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        data = tdp / "ncap.dat"
        deck = _ASTABLE_DECK.format(
            vcc=vcc, ra=ra, rb=rb, c=c,
            tstep=period / 200, tstop=period * 25,
            outfile=str(data))
        deck_path = tdp / "astable.cir"
        deck_path.write_text(deck)
        proc = subprocess.run(
            [ng, "-b", str(deck_path)], capture_output=True, text=True,
            timeout=120)
        assert data.is_file(), f"ngspice produced no output:\n{proc.stderr}"

        # parse "t  v(ncap)" columns, find rising crossings of mid-rail.
        # (The 2/3-VCC peak is the switch trip point — the ramp turns around
        # exactly there, so sample it at the mid-rail where every cycle
        # clearly passes through.)
        thresh = vcc / 2.0
        ts, vs = [], []
        for line in data.read_text().splitlines():
            parts = line.split()
            if len(parts) >= 2:
                try:
                    ts.append(float(parts[0])); vs.append(float(parts[1]))
                except ValueError:
                    continue
        crossings = []
        for i in range(1, len(vs)):
            if vs[i - 1] < thresh <= vs[i]:
                # linear interpolate the crossing time
                frac = (thresh - vs[i - 1]) / (vs[i] - vs[i - 1])
                crossings.append(ts[i - 1] + frac * (ts[i] - ts[i - 1]))

    assert len(crossings) >= 4, f"too few periods captured: {len(crossings)}"
    # drop the first cycle (startup from ic=0), average the rest
    diffs = [b - a_ for a_, b in zip(crossings[1:], crossings[2:])]
    meas_period = sum(diffs) / len(diffs)
    f_meas = 1.0 / meas_period
    assert abs(f_meas - f_pred) / f_pred < 0.10, (
        f"ngspice {f_meas:.1f} Hz vs predicted {f_pred:.1f} Hz "
        f"(>10% off)")

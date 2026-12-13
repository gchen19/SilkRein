"""SR-319 — completeness-driven PWR_FLAG emission + per-net spec override.

The auto-PWR_FLAG pass historically decided "is this a power net that needs a
driver flag?" from a fixed rail-name table (``power_symbol_for``: GND / VCC /
+3V3 / …). Externally-supplied rails whose names aren't in that table — a USB
**VBUS** input, a **ferrite-isolated** analog supply (``+3V3A`` behind a
``Device:FerriteBead``) — were classified non-power, got no power symbol and no
flag, and left ``power_pin_not_driven`` ERC errors with no in-spec fix.

The fix keys the decision on the actual KiCad pin electrical types: a net with
≥1 ``power_in`` pin and 0 ``power_out`` pin gets exactly one PWR_FLAG.
``NetSpec.pwr_flag`` (alias ``driven_external``) overrides per net.

This is the regression fixture for the sch_gd engine (the engine the bug report
used). The unit-level tests below (decision helper + spec round-trip) don't need
kicad-cli; the ERC assertions are gated on it.
"""
from __future__ import annotations

import copy
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch.pwr_flag_completeness import (
    classify_pwr_flag_nets,
    net_power_pin_counts,
)
from kicad_mcp.cli import KiCadCli, find_kicad_cli


def _kicad_cli_available() -> bool:
    try:
        find_kicad_cli()
        return True
    except Exception:
        return False


need_kicad_cli = pytest.mark.skipif(
    not _kicad_cli_available(), reason="kicad-cli not found",
)


# --- The SR-319 repro fixture: a mixed-signal supply island -------------------
# U1 (AP2112K LDO): VIN(power_in) on VBUS, VOUT(power_out) drives +3V3.
# FB1 (FerriteBead, passive): +3V3 → +3V3A (isolated analog rail).
# U3 (AP2112K LDO): VIN(power_in) consumes +3V3A — no power_out on +3V3A.
# => VBUS and +3V3A each have power_in pins and ZERO power_out => each needs a
#    PWR_FLAG. +3V3 is driven by U1/VOUT (power_out) and must NOT get one.
_SPEC = {
    "parts": [
        {"ref": "U1", "value": "AP2112K-3.3", "footprint": "SOT-23-5",
         "symbol": "Regulator_Linear:AP2112K-3.3"},
        {"ref": "U3", "value": "AP2112K-3.3", "footprint": "SOT-23-5",
         "symbol": "Regulator_Linear:AP2112K-3.3"},
        {"ref": "FB1", "value": "FerriteBead", "footprint": "0603",
         "symbol": "Device:FerriteBead"},
        {"ref": "C1", "value": "10uF", "footprint": "0805", "symbol": "Device:C"},
        {"ref": "C2", "value": "1uF", "footprint": "0402", "symbol": "Device:C"},
        {"ref": "C3", "value": "1uF", "footprint": "0402", "symbol": "Device:C"},
    ],
    "nets": [
        {"name": "VBUS", "nodes": [["U1", "1"], ["C1", "1"]]},
        {"name": "+3V3", "nodes": [["U1", "5"], ["FB1", "1"], ["C2", "1"]]},
        {"name": "+3V3A", "nodes": [["FB1", "2"], ["U3", "1"], ["C3", "1"]]},
        {"name": "GND", "nodes": [["U1", "2"], ["U3", "2"], ["C1", "2"],
                                  ["C2", "2"], ["C3", "2"]]},
    ],
}


def _build(spec: dict, tmp_path: Path, engine: str = "sch_gd"):
    out = build_project(spec, tmp_path / "proj", project_name="pwrflag",
                        engine=engine)
    return Path(out["files"]["sch"])


def _erc_errors(sch: Path, tmp_path: Path):
    r = KiCadCli().erc(sch, tmp_path / "erc.json")
    report = r.report or {}
    return [(v.get("type"), v.get("description", ""))
            for sheet in report.get("sheets", [])
            for v in sheet.get("violations", [])
            if v.get("severity") == "error"]


def _flag_nets(sch: Path) -> list[str]:
    """Net names carried by the emitted ``power:PWR_FLAG`` symbol instances
    (skips the ``lib_symbols`` definition block)."""
    import re
    text = sch.read_text()
    # each top-level instance: (symbol (lib_id "power:PWR_FLAG") (at ...) ...
    #   (property "Value" "<net>" ...)
    nets = []
    for block in text.split("(symbol")[1:]:
        if '(lib_id "power:PWR_FLAG")' not in block:
            continue
        if "(lib_symbols" in block[:20]:
            continue
        m = re.search(r'\(property "Value" "([^"]*)"', block)
        if m:
            nets.append(m.group(1))
    return nets


# --- Decision helper (no kicad-cli) -----------------------------------------

def test_counts_and_decision():
    types = {
        ("U1", "1"): "power_in", ("U1", "5"): "power_out",
        ("U3", "1"): "power_in",
        ("FB1", "1"): "passive", ("FB1", "2"): "passive",
        ("C1", "1"): "passive", ("C1", "2"): "passive",
    }
    pt = lambda r, p: types.get((r, p))
    circuit = parse_spec(copy.deepcopy(_SPEC))
    n_in, n_out = net_power_pin_counts(circuit.nets[0].nodes, pt)  # VBUS
    assert (n_in, n_out) == (1, 0)
    d = classify_pwr_flag_nets(circuit.nets, pt)
    assert "VBUS" in d.need and "+3V3A" in d.need
    assert "+3V3" in d.driven and "+3V3" not in d.need   # driven → no auto-flag


def test_override_forces_and_suppresses():
    types = {("U1", "1"): "power_in", ("U1", "5"): "power_out",
             ("U3", "1"): "power_in"}
    pt = lambda r, p: types.get((r, p))
    spec = copy.deepcopy(_SPEC)
    spec["nets"][0]["pwr_flag"] = False       # suppress VBUS
    spec["nets"][1]["pwr_flag"] = True        # force +3V3 (heuristic would skip)
    circuit = parse_spec(spec)
    d = classify_pwr_flag_nets(circuit.nets, pt)
    assert "VBUS" in d.suppress and "VBUS" not in d.need
    assert "+3V3" in d.need                    # forced despite the power_out


# --- Spec round-trip (no kicad-cli) -----------------------------------------

def test_spec_parse_pwr_flag_and_alias():
    spec = copy.deepcopy(_SPEC)
    spec["nets"][0]["pwr_flag"] = True
    spec["nets"][2]["driven_external"] = False   # alias
    circuit = parse_spec(spec)
    by = {n.name: n for n in circuit.nets}
    assert by["VBUS"].pwr_flag is True
    assert by["+3V3A"].pwr_flag is False         # alias mapped
    assert by["GND"].pwr_flag is None            # absent → heuristic


def test_spec_parse_alias_conflict_raises():
    spec = copy.deepcopy(_SPEC)
    spec["nets"][0]["pwr_flag"] = True
    spec["nets"][0]["driven_external"] = False   # contradicts
    with pytest.raises(ValueError, match="conflicts with its alias"):
        parse_spec(spec)


def test_spec_parse_non_bool_raises():
    spec = copy.deepcopy(_SPEC)
    spec["nets"][0]["pwr_flag"] = "yes"
    with pytest.raises(ValueError, match="must be a boolean"):
        parse_spec(spec)


# --- End-to-end ERC (needs kicad-cli) ---------------------------------------

@need_kicad_cli
def test_repro_erc_clean_and_flags_placed(tmp_path):
    """The regression: the undriven VBUS + ferrite-isolated +3V3A rails now each
    carry exactly one PWR_FLAG and ERC is clean (0 errors)."""
    sch = _build(copy.deepcopy(_SPEC), tmp_path)
    errs = _erc_errors(sch, tmp_path)
    assert errs == [], f"expected ERC-clean, got {errs}"
    flags = _flag_nets(sch)
    assert "VBUS" in flags, f"VBUS got no PWR_FLAG; flags={flags}"
    assert "+3V3A" in flags, f"+3V3A got no PWR_FLAG; flags={flags}"
    # never double-flag: at most one flag per net
    assert len(flags) == len(set(flags)), f"duplicate flags: {flags}"
    # NB: we deliberately do NOT assert that a power_out-carrying rail (+3V3, fed
    # by U1/VOUT) is flag-free. Whether that rail's own glyph node is reached by
    # the regulator's power_out depends on the placer's rail layout, and the
    # emitter legitimately flags a rail glyph whose node has no driver. The real
    # harm of a redundant flag — two power_out pins on one net — is a
    # ``pin_to_pin`` ERC error, which the ``errs == []`` assertion above already
    # catches. Asserting flag-absence instead would encode a layout accident.


@need_kicad_cli
def test_suppress_reintroduces_error(tmp_path):
    """``pwr_flag=False`` withholds the flag — the escape hatch's suppress arm.
    ERC then reports the single expected ``power_pin_not_driven`` on VBUS."""
    spec = copy.deepcopy(_SPEC)
    spec["nets"][0]["pwr_flag"] = False          # suppress VBUS
    sch = _build(spec, tmp_path)
    errs = _erc_errors(sch, tmp_path)
    assert any(t == "power_pin_not_driven" for t, _ in errs), errs
    assert "VBUS" not in _flag_nets(sch)


@need_kicad_cli
def test_driven_external_alias_forces_flag(tmp_path):
    """``driven_external=True`` (the alias) on VBUS keeps ERC clean — the force
    arm reached through the alias spelling."""
    spec = copy.deepcopy(_SPEC)
    spec["nets"][0]["driven_external"] = True
    sch = _build(spec, tmp_path)
    assert _erc_errors(sch, tmp_path) == []
    assert "VBUS" in _flag_nets(sch)


# --- The same decision on the LEGACY engine (SR-1092) -------------------------


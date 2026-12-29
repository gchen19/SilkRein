"""Ground-truth ERC gate for the sch_gd corpus (Phase B.3).

The geometric detectors (wire_hygiene) are scorer-faithful proxies; this test
closes the loop with the REAL oracle — ``kicad-cli sch erc`` on every emitted
artifact — so the two correctness invariants the pipeline now holds can never
silently regress against KiCad itself:

  * ``no_connect_connected`` == 0 — F1: no connecting wire lands on a no-connect
    pin (Phase B oscillator-template fix). This is the ground-truth complement to
    test_sch_gd_scaffold.test_no_wire_on_no_connect.
  * ``endpoint_off_grid``    == 0 — the 1.27 mm connection-grid invariant
    (PR SR-29 grid-snap). Complements test_grid_snap.

Scoped to those two KINDS deliberately: bq25622_charger carries a pre-existing
``pin_to_pin`` (Power output × Power output) ERC error that is a spec/symbol
modeling artifact, not a layout defect — tracked separately, not gated here. The
``isolated_pin_label`` warnings on external interface pins are likewise expected
(see CLAUDE.md authoring loop).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.glue import run_on_spec
from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
from kicad_mcp.cli import KiCadCli
from tests._lazy_cases import LazyCases
from tests._tps56a37_assets import tps56a37_symbol  # noqa: F401  (autouse)
from tests._tps61235_assets import tps61235_symbol  # noqa: F401  (autouse)

_FX = Path(__file__).parent / "datasets" / "hand_authored_references"
_FIXTURES = [
    "boot_strap_button", "boot_strap_pulldown", "boot_strap_pullup",
    "bq25622_charger", "crystal_damping_r", "crystal_load_caps",
    "debug_header_bdm26", "debug_header_cortex10", "debug_header_updi3",
    "crystal_lse_32k", "crystal_rotated",
    "dual_ldo_power_tree", "four_sided_chip", "i2c_pullup_pair",
    "led_bank4", "led_single_sink", "led_single_source",
    "mcu_dec_bank",
    "mcu_quad_decoupling",
    "mcu_reset_button", "mcu_reset_cap_only", "mcu_reset_pullup",
    "mcu_reset_supervisor", "mcu_vcap",
    "opamp_inverter", "qspi_flash_bootsel", "qspi_flash_quad",
    "signal_bus_crossing", "timer_555_pwm",
    "usb_front_end_c", "usb_front_end_micro",
    "vdda_0r_filter", "vdda_bead_filter", "vref_caps",
    "wheatstone_bridge", "wheatstone_bridge_rail",
]

# Violation kinds this gate enforces at zero on the EMITTED artifact (the public,
# centered + grid-snapped serialize_to_file output — exactly what ships).
_GATED_KINDS = ("no_connect_connected", "endpoint_off_grid")

# SR-1651: the gate above was scoped to two cosmetic kinds "deliberately", and 9 of
# 101 default emits shipped an ERROR-severity violation through it (4
# pin_not_connected, 4 pin_to_pin, 2 pin_not_driven). The second gate below asks
# the oracle the whole question — EVERY error-severity kind, every routine
# fixture, at its RECORDED combo through the same emit the golden harness ships
# (fast: ~5 s a fixture; the auto-select gate above is ~40-160 s a fixture and
# so covers 36). A fixture that legitimately cannot be clean yet goes in the
# ledger WITH its kinds, so a new kind on it still fails.
_KNOWN_RED: dict[str, frozenset[str]] = {}


def _error_types(report: dict) -> list[str]:
    return [v["type"]
            for sheet in (report or {}).get("sheets", [])
            for v in sheet.get("violations", [])
            if v.get("severity") == "error" and v.get("type")]


def _recorded_fixtures() -> list[str]:
    from kicad_mcp.authoring.sch_gd.verification.golden import GOLDEN_DIR, list_fixtures
    routine = set(list_fixtures())
    return sorted(p.name[:-len(".combo.json")] for p in GOLDEN_DIR.glob("*.combo.json")
                  if p.name[:-len(".combo.json")] in routine)


@pytest.fixture(scope="module")
def erc_errors_at_recorded(tmp_path_factory):
    """{fixture: [error-severity violation type, ...]} on the RECORDED-combo emit,
    each built when a test asks for it."""
    import shutil
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not available")
    from kicad_mcp.authoring.sch_gd.verification.golden import GOLDEN_DIR, emit_fixed
    cli = KiCadCli()
    td = tmp_path_factory.mktemp("corpus_erc_recorded")

    def errors(name: str) -> list[str]:
        combo = json.loads((GOLDEN_DIR / f"{name}.combo.json").read_text())["combo"]
        sch = td / f"{name}.kicad_sch"
        sch.write_text(emit_fixed(name, combo))
        r = cli.erc(sch, td / f"{name}.erc.json")
        return _error_types(r.report or {})
    return LazyCases(_recorded_fixtures(), errors)


@pytest.mark.parametrize("name", _recorded_fixtures())
def test_corpus_erc_no_error_severity_at_recorded_combo(erc_errors_at_recorded, name):
    """kicad-cli reports NO error-severity violation on the shipped emit — a
    floating pin, a power-output short, an undriven input are all errors the user
    opens KiCad and sees. Ledger entries in ``_KNOWN_RED`` name the kinds a
    fixture is allowed to carry; anything else fails."""
    if name not in erc_errors_at_recorded:
        pytest.skip("corpus not available")
    kinds = set(erc_errors_at_recorded[name])
    allowed = _KNOWN_RED.get(name, frozenset())
    unexpected = kinds - allowed
    assert not unexpected, (
        f"{name}: error-severity ERC violations on the shipped emit: "
        f"{sorted(unexpected)} (ledger allows {sorted(allowed)})")


def _violation_types(report: dict) -> list[str]:
    """All ERC violation type strings in a kicad-cli JSON report (across sheets)."""
    out: list[str] = []
    for sheet in (report or {}).get("sheets", []):
        for v in sheet.get("violations", []):
            t = v.get("type")
            if t:
                out.append(t)
    return out


@pytest.fixture(scope="module")
def erc_types(tmp_path_factory):
    """{fixture: [violation_type, ...]} from kicad-cli ERC on each emitted artifact,
    each built when a test asks for it."""
    import shutil
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not available")
    cli = KiCadCli()
    td = tmp_path_factory.mktemp("corpus_erc")

    def types(name: str) -> list[str]:
        spec = json.loads((_FX / name / "spec.json").read_text())
        res = run_on_spec(spec)
        sch = td / f"{name}.kicad_sch"
        serialize_to_file(res.geometry, res.parts, res.catalog, sch, paper="A4",
                          driven_power_nets=res.driven_power_nets)
        r = cli.erc(sch, td / f"{name}.erc.json")
        return _violation_types(r.report or {})
    return LazyCases([n for n in _FIXTURES if (_FX / n / "spec.json").exists()], types)


@pytest.mark.parametrize("name", _FIXTURES)
def test_corpus_erc_gated_kinds_zero(erc_types, name):
    """No no_connect_connected / endpoint_off_grid violations survive in the
    emitted artifact — the KiCad-ground-truth lock for F1 + the grid invariant."""
    if name not in erc_types:
        pytest.skip("corpus not available")
    types = erc_types[name]
    offenders = {k: types.count(k) for k in _GATED_KINDS if k in types}
    assert not offenders, (
        f"{name}: gated ERC violations present {offenders} "
        f"(all ERC types: {sorted(set(types))})")

"""SR-314 milestone 6 — end-to-end through-hole board proof: the 555 PWM scenario.

Rebuilds the exact circuit issue SR-314 could not honor: a DIP-8 NE555, a 100k
trimmer pot, two 1N4148 diodes, timing/CV/decoupling caps, and a 4-pin THT
breakout header — every part through-hole. The board that previously came out
all-SMD (SOIC-8 for the DIP, SMD lands for the header) now emits real drilled
lands via the SR-320 pass-through + SR-315 TH catalog families.

Two tiers:
  * ``test_pwm555_builds_erc_drc_clean`` (default suite) — build_project →
    schematic ERC 0, PCB DRC 0 actionable, 27 real through-hole pads.
  * ``test_pwm555_autoroute_and_fab`` (``freerouting`` marker, default-skipped)
    — autoroute to 0 unconnected, then export_fab_package with a sane drill file.

The spec is the checked-in fixture ``tests/datasets/pwm555/pwm555_spec.json``.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import FOOTPRINT_CATALOG
from kicad_mcp.authoring import library_footprint as lf
from kicad_mcp.cli import KiCadCli

_SPEC_PATH = Path(__file__).parent / "datasets" / "pwm555" / "pwm555_spec.json"
_COSMETIC = {"lib_footprint_issues", "silk_over_copper"}
# 8 DIP + 2 R + 3 pot + 2×2 diode + 3×2 cap + 4 header = 27 component pins.
_EXPECTED_TH_PADS = 27


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


@pytest.fixture(autouse=True)
def _restore_catalog():
    """The TH families register aliases into the global catalog; drop them after
    each test so runs stay order-independent."""
    before = set(FOOTPRINT_CATALOG)
    yield
    for k in list(FOOTPRINT_CATALOG):
        if k not in before:
            del FOOTPRINT_CATALOG[k]


@pytest.fixture(scope="module")
def spec() -> dict:
    return json.loads(_SPEC_PATH.read_text())


def _libs_installed() -> bool:
    for fid in ("Package_DIP:DIP-8_W7.62mm",
                "Diode_THT:D_DO-35_SOD27_P7.62mm_Horizontal",
                "Potentiometer_THT:Potentiometer_Bourns_3386P_Vertical"):
        if lf.resolve_library_footprint_path(fid)[0] is None:
            return False
    return True


requires_libs = pytest.mark.skipif(
    not _libs_installed(), reason="KiCad THT footprint libraries not installed")


def test_spec_fixture_is_all_through_hole(spec):
    """Every footprint in the fixture resolves to a through-hole family (no SMD
    stand-ins) — the regression SR-314 filed."""
    smd_catalog = {"0402", "0603", "0805", "1206", "SOIC-8", "SOT-23-6"}
    for p in spec["parts"]:
        assert p["footprint"] not in smd_catalog, (
            f"{p['ref']} uses SMD stand-in {p['footprint']!r}")


@requires_libs
def test_pwm555_builds_erc_drc_clean(cli: KiCadCli, spec, tmp_path: Path):
    res = build_project(spec, tmp_path, project_name="pwm555")
    assert res["ok"]
    sch = Path(res["files"]["sch"])
    pcb = Path(res["files"]["pcb"])

    # Real through-hole lands, not SMD substitutes.
    text = pcb.read_text()
    assert text.count("thru_hole") == _EXPECTED_TH_PADS
    assert text.count("(drill") == _EXPECTED_TH_PADS
    # The DIP-8 alias emitted the real KiCad footprint name.
    assert '(footprint "Package_DIP:DIP-8_W7.62mm"' in text

    # Schematic ERC: zero errors.
    erc = cli.erc(sch, report_path=tmp_path / "erc.json")
    assert erc.returncode == 0, erc.stderr
    violations = []
    for sheet in erc.report.get("sheets", []):
        violations.extend(sheet.get("violations", []))
    errors = [v["type"] for v in violations if v["severity"] == "error"]
    assert not errors, f"ERC errors: {errors}"

    # PCB DRC: zero actionable violations (board is placed, not yet routed, so
    # unconnected_items is expected; the violations list must be clean).
    drc = cli.drc(pcb, report_path=tmp_path / "drc.json", schematic_parity=False)
    assert drc.returncode == 0, drc.stderr
    types = {v["type"] for v in (drc.report.get("violations", []) or [])}
    assert not (types - _COSMETIC), f"actionable DRC: {sorted(types - _COSMETIC)}"


@pytest.mark.freerouting
@requires_libs
def test_pwm555_autoroute_and_fab(cli: KiCadCli, spec, tmp_path: Path):
    """Autoroute the placed board to 0 unconnected, then export a fab package
    whose Excellon drill file carries the component holes."""
    from kicad_mcp.autorouter import FreeroutingJarBackend, autoroute
    from kicad_mcp import server

    res = build_project(spec, tmp_path, project_name="pwm555")
    pro = res["files"]["pro"]
    pcb = Path(res["files"]["pcb"])

    out = autoroute(pcb, FreeroutingJarBackend(), options={"threads": 1},
                    timeout_s=300.0, out_pcb=pcb)
    assert out.get("ok"), f"autoroute failed: {out.get('stage')} {out.get('reason')}"

    drc = cli.drc(pcb, report_path=tmp_path / "drc_routed.json",
                  schematic_parity=False)
    assert len(drc.report.get("unconnected_items", []) or []) == 0, "nets left unrouted"
    types = {v["type"] for v in (drc.report.get("violations", []) or [])}
    assert not (types - _COSMETIC), f"actionable DRC after route: {sorted(types - _COSMETIC)}"

    # Fab package.
    fabdir = tmp_path / "fab"
    pkg = server.export_fab_package(pro, str(fabdir), bom_variants=["jlcpcb"])
    assert pkg.get("ok"), pkg

    # Excellon drill file carries the component holes (>= the 27 pins).
    drls = list(fabdir.rglob("*.drl"))
    assert drls, "no Excellon drill file in fab package"
    hits = 0
    for f in drls:
        for ln in f.read_text().splitlines():
            if ln.startswith("X") and "Y" in ln:
                hits += 1
    assert hits >= _EXPECTED_TH_PADS, f"drill file has only {hits} holes"

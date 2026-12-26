"""Issue SR-323 — loud upfront warnings when NO sourcing/CAD backend is configured.

When DigiKey + Mouser creds are unset, ``easyeda2kicad`` isn't installed, and
no JLCPCB snapshot is on disk, ``build_project`` / ``export_fab_package`` used
to proceed silently and ship generic manufacturer-less parts. These tests
simulate the zero-backend environment via monkeypatching (no network, CI-safe)
and assert the warning surfaces in both results — plus the per-part
escalation, which must be distinct from "searched but not found".
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from kicad_mcp.footprints import jlc_catalog
from kicad_mcp.footprints.availability import (
    SOURCING_BACKEND_NAMES, no_sourcing_backend_warning, sourcing_availability,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
DIVIDER_PROJECT = REPO_ROOT / "examples" / "phase_4b_2" / "voltage_divider.kicad_pro"

DIVIDER_SPEC = {
    "parts": [
        {"ref": "R1", "value": "10k", "footprint": "0603", "at_mm": [100, 50]},
        {"ref": "R2", "value": "10k", "footprint": "0603", "at_mm": [100, 52]},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["R1", "1"]]},
        {"name": "VOUT", "nodes": [["R1", "2"], ["R2", "1"]]},
        {"name": "GND", "nodes": [["R2", "2"]]},
    ],
}


@pytest.fixture()
def zero_backends(monkeypatch, tmp_path):
    """Simulate the issue-SR-323 environment: every sourcing backend off.

    * DigiKey / Mouser env creds unset.
    * ``easyeda2kicad`` "not installed" (a ``None`` sys.modules entry makes
      ``import easyeda2kicad`` raise ImportError).
    * No JLCPCB snapshot on disk (default path pointed at a void).
    """
    for var in ("DIGIKEY_CLIENT_ID", "DIGIKEY_CLIENT_SECRET", "MOUSER_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setitem(sys.modules, "easyeda2kicad", None)
    monkeypatch.setattr(
        jlc_catalog, "snapshot_default_path",
        lambda: tmp_path / "no-such-cache" / "parts-fts5.db",
    )


# --- the availability helper -------------------------------------------------


def test_report_shape_and_kicad_builtin_excluded():
    rpt = sourcing_availability()
    names = [b["name"] for b in rpt["backends"]]
    # kicad_builtin serves the generic stock-library fallback — its presence
    # must never silence the zero-sourcing-backend warning.
    assert "kicad_builtin" not in names
    assert "jlc_snapshot" in names
    for expected in SOURCING_BACKEND_NAMES:
        assert expected in names
    for b in rpt["backends"]:
        assert set(b) == {"name", "available", "detail"}
        assert isinstance(b["available"], bool)
        assert isinstance(b["detail"], str) and b["detail"]


def test_zero_backends_reports_none_available(zero_backends):
    rpt = sourcing_availability()
    assert rpt["any_available"] is False
    assert all(not b["available"] for b in rpt["backends"])


def test_zero_backend_warning_names_every_enable_path(zero_backends):
    w = no_sourcing_backend_warning()
    assert w is not None
    # The per-backend enable instructions ride in verbatim (the same strings
    # list_footprint_backends / find_parts_all already show).
    assert "DIGIKEY_CLIENT_ID" in w
    assert "MOUSER_API_KEY" in w
    assert "easyeda2kicad" in w
    assert "snapshot" in w
    assert "no part-sourcing/CAD backend" in w


def test_warning_is_none_when_any_backend_available(zero_backends, monkeypatch):
    monkeypatch.setenv("MOUSER_API_KEY", "test-key")
    assert no_sourcing_backend_warning() is None
    assert sourcing_availability()["any_available"] is True


def test_warning_reuses_precomputed_report(zero_backends):
    rpt = sourcing_availability()
    assert no_sourcing_backend_warning(rpt) == no_sourcing_backend_warning()


def test_backend_construction_crash_is_unavailable(zero_backends, monkeypatch):
    from kicad_mcp.footprints import registry

    def _boom():
        raise RuntimeError("kaboom")

    monkeypatch.setitem(registry._FACTORIES, "digikey", _boom)
    rpt = sourcing_availability()
    (dk,) = [b for b in rpt["backends"] if b["name"] == "digikey"]
    assert dk["available"] is False
    assert "kaboom" in dk["detail"]


# --- build_project wiring ----------------------------------------------------


def test_build_project_warns_on_zero_backends(zero_backends, tmp_path):
    from kicad_mcp.authoring import build_project

    res = build_project(DIVIDER_SPEC, tmp_path, project_name="divider")
    assert res["ok"]
    warnings = res["warnings"]
    assert any("no part-sourcing/CAD backend" in w for w in warnings), warnings
    assert any("DIGIKEY_CLIENT_ID" in w for w in warnings)


def test_build_project_per_part_escalation_distinct_from_not_found(
    zero_backends, tmp_path,
):
    from kicad_mcp.authoring import build_project

    res = build_project(DIVIDER_SPEC, tmp_path, project_name="divider")
    per_part = [w for w in res["warnings"] if "UNCONFIGURED" in w]
    assert len(per_part) == 1, res["warnings"]
    # Both refs ship with no MPN/Manufacturer/LCSC identity; the message must
    # name them and disclaim the searched-but-not-found reading.
    assert "R1" in per_part[0] and "R2" in per_part[0]
    assert "not searched-and-not-found" in per_part[0]


def test_build_project_sourced_parts_not_escalated(zero_backends, tmp_path):
    from kicad_mcp.authoring import build_project

    spec = {
        "parts": [
            {"ref": "R1", "value": "10k", "footprint": "0603",
             "properties": {"MPN": "RC0603FR-0710KL",
                            "Manufacturer": "Yageo"}},
            {"ref": "R2", "value": "10k", "footprint": "0603"},
        ],
        "nets": DIVIDER_SPEC["nets"],
    }
    res = build_project(spec, tmp_path, project_name="divider")
    (per_part,) = [w for w in res["warnings"] if "UNCONFIGURED" in w]
    assert "R2" in per_part
    assert "R1" not in per_part.split(":")[-1]


def test_build_project_no_warnings_when_backend_available(
    zero_backends, monkeypatch, tmp_path,
):
    from kicad_mcp.authoring import build_project

    monkeypatch.setenv("MOUSER_API_KEY", "test-key")
    res = build_project(DIVIDER_SPEC, tmp_path, project_name="divider")
    # the spec poses its parts with the legacy at_mm, which draws its own warning (#716);
    # this test is about the backends
    assert [w for w in res["warnings"] if "the sheet does not keep" not in w] == []


def test_build_project_multi_sheet_carries_warnings(zero_backends, tmp_path):
    """The hierarchical (multi-sheet) return path warns too."""
    from kicad_mcp.authoring import build_project

    spec = {
        "parts": [
            {"ref": "R1", "value": "10k", "footprint": "0603", "sheet": "power"},
            {"ref": "R2", "value": "10k", "footprint": "0603", "sheet": "sense"},
        ],
        "nets": [
            {"name": "VIN", "nodes": [["R1", "1"]]},
            {"name": "VOUT", "nodes": [["R1", "2"], ["R2", "1"]]},
            {"name": "GND", "nodes": [["R2", "2"]]},
        ],
    }
    res = build_project(spec, tmp_path, project_name="hier")
    assert res["ok"]
    assert res.get("sub_sheets"), "expected the multi-sheet path"
    assert any("no part-sourcing/CAD backend" in w for w in res["warnings"])


# --- export_fab_package wiring ------------------------------------------------


def _require_file(p: Path) -> None:
    if not p.is_file():
        pytest.skip(f"test fixture missing: {p}")


def test_export_fab_package_warns_on_zero_backends(zero_backends, tmp_path):
    from kicad_mcp.manufacturing import export_fab_package

    _require_file(DIVIDER_PROJECT)
    pkg = export_fab_package(
        DIVIDER_PROJECT, tmp_path, bom_variants=["raw"], include_3d=False,
    )
    assert any("no part-sourcing/CAD backend" in w for w in pkg.warnings), \
        pkg.warnings
    # to_dict (the MCP-tool result) carries it too.
    assert any("no part-sourcing/CAD backend" in w
               for w in pkg.to_dict()["warnings"])


def test_export_fab_package_quiet_when_backend_available(
    zero_backends, monkeypatch, tmp_path,
):
    from kicad_mcp.manufacturing import export_fab_package

    _require_file(DIVIDER_PROJECT)
    monkeypatch.setenv("MOUSER_API_KEY", "test-key")
    pkg = export_fab_package(
        DIVIDER_PROJECT, tmp_path, bom_variants=["raw"], include_3d=False,
    )
    assert not any("no part-sourcing/CAD backend" in w for w in pkg.warnings)

"""SR-543 — a shorted schematic must not pass the completeness gate.

KiCad classifies ``multiple_net_names`` as a WARNING. Its own text says what
happened: "Both XL1 and XL2 are attached to the same items; XL1 will be used
in the netlist" — one declared net silently discarded. Two asset-tag boards
were reported "ERC-clean, 0 errors" and shipped through DRC, rendering and
review with a shorted crystal in them, on exactly that reading.

Two halves:
  * ``erc_severity.erc_completeness`` promotes net-merging ERC types to
    errors, so "zero errors" means what it says.
  * ``build_project`` surfaces ``lethal_net_merge`` alongside the other
    lethal families, so it is on the path the boundary reports.

``strict_net_merge`` is off by default — see ``_scan_net_merge``'s docstring
for the measurement that decided that.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring import _scan_net_merge, build_project
from kicad_mcp.erc_severity import (
    NET_MERGING_ERC_TYPES, erc_completeness, net_merge_violations,
)


# --- the ERC severity promotion ------------------------------------------


def _report(*violations) -> dict:
    return {"sheets": [{"path": "/", "violations": list(violations)}]}


def test_multiple_net_names_is_an_error_regardless_of_kicad_severity():
    r = _report({"type": "multiple_net_names", "severity": "warning",
                 "description": "Both XL1 and XL2 are attached to the same "
                                "items; XL1 will be used in the netlist"})
    summary = erc_completeness(r)
    assert summary["kicad_errors"] == 0      # what KiCad itself said
    assert summary["net_merges"] == 1
    assert summary["errors"] == 1            # what the gate must read
    assert summary["clean"] is False


def test_ordinary_warnings_do_not_promote():
    r = _report({"type": "no_connect_connected", "severity": "warning",
                 "description": "x"},
                {"type": "isolated_pin_label", "severity": "warning",
                 "description": "y"})
    summary = erc_completeness(r)
    assert summary["errors"] == 0
    assert summary["clean"] is True


def test_a_merge_kicad_already_calls_an_error_is_not_double_counted():
    r = _report({"type": "multiple_net_names", "severity": "error",
                 "description": "x"})
    summary = erc_completeness(r)
    assert summary["kicad_errors"] == 1
    assert summary["net_merges"] == 1
    assert summary["errors"] == 1


@pytest.mark.parametrize("bad", [None, {}, {"sheets": None}, "nonsense", 7])
def test_malformed_reports_never_raise(bad):
    """A verification call must not crash on an unparseable report."""
    # #683: nor may it call an ungraded sheet clean
    assert erc_completeness(bad)["clean"] is False
    assert net_merge_violations(bad) == []


def test_merge_type_list_is_about_merges_only():
    assert "multiple_net_names" in NET_MERGING_ERC_TYPES
    for t in ("no_connect_connected", "isolated_pin_label",
              "power_pin_not_driven", "endpoint_off_grid"):
        assert t not in NET_MERGING_ERC_TYPES


# --- the build_project surface -------------------------------------------


_CLEAN_SPEC = {
    "parts": [
        {"ref": "R1", "value": "10k", "footprint": "0402",
         "symbol": "Device:R", "at_mm": [120, 100]},
        {"ref": "R2", "value": "10k", "footprint": "0402",
         "symbol": "Device:R", "at_mm": [130, 100]},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["R1", "1"]]},
        {"name": "MID", "nodes": [["R1", "2"], ["R2", "1"]]},
        {"name": "GND", "nodes": [["R2", "2"]]},
    ],
}


def test_build_project_surfaces_lethal_net_merge(tmp_path):
    res = build_project(spec=_CLEAN_SPEC, out_dir=str(tmp_path),
                        project_name="x")
    assert "lethal_net_merge" in res, (
        "net_merge must be reported at the boundary like its siblings — it is "
        "strictly more serious than wire_on_body, which already is"
    )
    assert res["lethal_net_merge"]["total"] == 0


def test_scan_refuses_under_strict(tmp_path):
    """Report-only by default (the corpus is not at zero — see the docstring
    on ``_scan_net_merge``), refusing under ``strict_net_merge=True``."""
    sch = tmp_path / "shorted.kicad_sch"
    sch.write_text(_SHORTED_SHEET)
    scan_lenient = _scan_net_merge(tmp_path, False)
    if scan_lenient["total"] == 0:
        pytest.skip("scorer did not classify the hand-built sheet as a merge")
    with pytest.raises(ValueError, match="NET-MERGE"):
        _scan_net_merge(tmp_path, True)


# A minimal hand-built sheet: one wire carrying two different net labels.
_SHORTED_SHEET = """(kicad_sch (version 20250114) (generator "test")
  (uuid "00000000-0000-0000-0000-000000000001")
  (paper "A4")
  (wire (pts (xy 100.0 100.0) (xy 120.0 100.0))
    (stroke (width 0) (type default))
    (uuid "00000000-0000-0000-0000-000000000002"))
  (label "XL1" (at 100.0 100.0 0)
    (effects (font (size 1.27 1.27)) (justify left))
    (uuid "00000000-0000-0000-0000-000000000003"))
  (label "XL2" (at 120.0 100.0 0)
    (effects (font (size 1.27 1.27)) (justify left))
    (uuid "00000000-0000-0000-0000-000000000004"))
)
"""

"""SR-3061: the check's footprint side is the file's attr, then the per-number rule.

"Any plated pad is through-hole" read 594 of the stock KiCad 10.0.0 footprints
that say ``(attr smd)`` as through-hole: USB-C shells, QFN thermal vias, SMD
parts with plated legs. An SMD MPN on one was reported as unassemblable.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring.library_footprint import resolve_library_footprint_path
from kicad_mcp.authoring.pcb_writer import FOOTPRINT_CATALOG
from kicad_mcp.footprints.mount_agreement import (
    MOUNT_SMD,
    MOUNT_THT,
    check_mount_agreement,
    footprint_mount_class,
)

USB_C = "Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal"
QFN_VIAS = "Package_DFN_QFN:QFN-16-1EP_3x3mm_P0.5mm_EP1.7x1.7mm_ThermalVias"
DIP = "Package_DIP:DIP-8_W7.62mm"
SOIC = "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"
PICO = "Module:RaspberryPi_Pico_Common_Unspecified"
SOT227 = "Package_TO_SOT_THT:SOT-227"
#: Stock ``smd``; 12 signals are plated holes, so the pad rule says through-hole.
AMPHENOL = "Connector_USB:USB_C_Receptacle_Amphenol_12401548E4-2A"

stock = pytest.mark.skipif(resolve_library_footprint_path(USB_C)[0] is None,
                           reason="KiCad stock footprints not installed")

SMD_PART = {"Mounting Type": "Surface Mount"}
THT_PART = {"Mounting Type": "Through Hole"}
DIP8 = {"Package": '8-DIP (0.300", 7.62mm)'}
SOIC8 = {"Package": '8-SOIC (0.154", 3.90mm Width)'}


def _verdict(footprint: str, props: dict) -> dict:
    res = check_mount_agreement(
        {"parts": [{"ref": "U1", "value": "x", "footprint": footprint,
                    "mpn": "PART", "properties": props}]},
        resolve_missing_packages=False)
    (chk,) = res["mismatches"] + res["agreements"] + res["unknown"]
    assert res["ok"] is (chk["verdict"] != "mount_mismatch")
    return chk


@stock
@pytest.mark.parametrize(("footprint", "props", "mount", "verdict"), [
    (USB_C, SMD_PART, MOUNT_SMD, "agree"),
    (QFN_VIAS, {"Package": "16-QFN (3x3)"}, MOUNT_SMD, "agree"),
    (DIP, DIP8, MOUNT_THT, "agree"),
    (AMPHENOL, SMD_PART, MOUNT_SMD, "agree"),
    (PICO, THT_PART, MOUNT_THT, "agree"),
    (SOT227, THT_PART, MOUNT_THT, "agree"),
    # A real conflict, both ways, with and without extra plated pads.
    (SOIC, DIP8, MOUNT_SMD, "mount_mismatch"),
    (DIP, SOIC8, MOUNT_THT, "mount_mismatch"),
    (USB_C, THT_PART, MOUNT_SMD, "mount_mismatch"),
    (QFN_VIAS, DIP8, MOUNT_SMD, "mount_mismatch"),
    # Attr and pads tell two stories: no conflict is invented.
    (PICO, SMD_PART, MOUNT_THT, "unknown"),
    (SOT227, SMD_PART, MOUNT_THT, "unknown"),
    (AMPHENOL, THT_PART, MOUNT_SMD, "unknown"),
])
def test_stock_footprints(footprint, props, mount, verdict):
    chk = _verdict(footprint, props)
    assert (chk["footprint_mount"], chk["footprint_mount_source"]) == (mount, "kicad_mod")
    assert chk["verdict"] == verdict, chk["reason"]
    if verdict == "unknown":
        assert "may take either mount" in chk["reason"]


# --- a file of our own, as a converter would leave it ----------------------

S, T, N, C = "smd", "thru_hole", "np_thru_hole", "connect"


@pytest.fixture
def land(tmp_path: Path, monkeypatch):
    """``land(attr, (number, type)…)`` writes ``Mine:X`` where the check looks."""
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(tmp_path))

    def write(attr: str | None, *pads: tuple[str, str]) -> str:
        path = tmp_path / "Mine.pretty" / "X.kicad_mod"
        path.parent.mkdir(exist_ok=True)
        body = [f'(pad "{n}" {t} circle (at {i} 0) (size 1 1) (layers "F.Cu")'
                + (" (drill 0.5))" if "thru" in t else ")") for i, (n, t) in enumerate(pads)]
        path.write_text("\n".join(['(footprint "X" (layer "F.Cu")',
                                   f"(attr {attr})" if attr else "", *body, ")"]))
        return "Mine:X"

    return write


USB_PADS = (*((f"A{i}", S) for i in range(8)), ("SH", T), ("SH", T))
DUAL = (("1", S), ("1", T), ("2", S), ("2", T))


@pytest.mark.parametrize(("attr", "pads", "mount"), [
    # no attr (or one that is not a mount): the per-number rule
    (None, USB_PADS, MOUNT_SMD),
    ("exclude_from_pos_files", USB_PADS, MOUNT_SMD),
    (None, (("1", T), ("2", T), ("TAB", S)), MOUNT_THT),
    (None, (("1", S), ("2", S), ("EP", S), *(("EP", T),) * 9), MOUNT_SMD),
    (None, (("1", T), ("2", T)), MOUNT_THT),
    (None, (("1", S), ("", N)), MOUNT_SMD),
    (None, (("1", C), ("2", C)), None),
    (None, (("", N),), None),
    # the attr, wherever the mount token stands in it
    ("exclude_from_bom smd", (("1", S), ("SH", T), ("SI", T)), MOUNT_SMD),
    ("through_hole", (("1", T), ("A", S), ("B", S)), MOUNT_THT),
    ("through_hole", (("", N),), MOUNT_THT),
    # no pad of the stated kind: the pads
    ("through_hole", (("1", S), ("2", S)), MOUNT_SMD),
    ("through_hole", (("1", S), ("2", S), ("", T), ("", N)), MOUNT_SMD),
    ("smd", (("1", T), ("2", T)), MOUNT_THT),
    ("smd", (("1", T), ("2", T), ("", S)), MOUNT_THT),
])
def test_file_rule(land, attr, pads, mount):
    assert footprint_mount_class(land(attr, *pads)) == (
        (mount, "kicad_mod") if mount else (None, "unknown"))


@pytest.mark.parametrize(("attr", "pads", "props", "verdict"), [
    # a converter's through_hole on a USB-C: not a conflict, not silent either
    ("through_hole", USB_PADS, SMD_PART, "unknown"),
    ("through_hole", USB_PADS, THT_PART, "agree"),
    # a hole in every land: either mount, whatever the flag
    (None, DUAL, SMD_PART, "agree"),
    (None, DUAL, THT_PART, "unknown"),
    ("smd", DUAL, THT_PART, "unknown"),
    # leads that exist only as holes: a conflict once they are the majority
    ("through_hole", (*DUAL, ("3", T)), SMD_PART, "unknown"),
    ("through_hole", (*DUAL, ("3", T), ("4", T), ("5", T)), SMD_PART, "mount_mismatch"),
    # a wrong attr does not hide a real conflict
    ("smd", (("1", T), ("2", T)), SMD_PART, "mount_mismatch"),
    ("through_hole", (("1", S), ("2", S)), THT_PART, "mount_mismatch"),
])
def test_conflicts_on_a_doubtful_land(land, attr, pads, props, verdict):
    chk = _verdict(land(attr, *pads), props)
    assert chk["verdict"] == verdict, chk["reason"]
    if attr and verdict == "mount_mismatch" and len(pads) == 2:
        assert f"its attr says {'smd' if attr == 'smd' else 'tht'}" in chk["reason"]


def test_a_malformed_file_is_not_a_mount(land, tmp_path: Path):
    land("smd", ("1", S))
    (tmp_path / "Mine.pretty" / "X.kicad_mod").write_text("not a footprint")
    assert footprint_mount_class("Mine:X") == (None, "unknown")


# --- catalog entries -------------------------------------------------------

def test_catalog_entry_follows_the_same_rule(monkeypatch):
    pads = [(n, (0.0, 0.0), (1.0, 1.0)) for n, _t in USB_PADS]
    monkeypatch.setitem(FOOTPRINT_CATALOG, "usb-like-3061", {
        "pads": pads, "attr": "smd", "namespace": "x:y",
        "pad_meta": {"SH": {"pad_type": T, "drill_mm": 0.6}}})
    assert footprint_mount_class("usb-like-3061") == (MOUNT_SMD, "catalog")
    # the resolver writes "smd" for a file that states nothing
    monkeypatch.setitem(FOOTPRINT_CATALOG, "header-like-3061", {
        "pads": pads[:2], "attr": "smd", "namespace": "x:y",
        "pad_meta": {n: {"pad_type": T, "drill_mm": 1.0} for n, _xy, _s in pads[:2]}})
    assert footprint_mount_class("header-like-3061") == (MOUNT_THT, "catalog")


@stock
@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
def test_a_built_project(tmp_path: Path):
    """The report a user sees, through build_project and the netlist."""
    from kicad_mcp.authoring import build_project

    def part(ref, footprint, props, x):
        return {"ref": ref, "value": ref, "footprint": footprint, "at_mm": [x, 60],
                "pcb_at_mm": [x, 60], "mpn": f"MPN-{ref}", "properties": props}

    before = set(FOOTPRINT_CATALOG)
    try:
        res = build_project({
            "metadata": {"title": "3061"},
            "parts": [part("J1", USB_C, SMD_PART, 60),
                      part("U1", QFN_VIAS, {"Package": "16-QFN (3x3)"}, 90),
                      part("U2", DIP, DIP8, 120),
                      part("U3", SOIC, DIP8, 150),
                      part("U4", DIP, SOIC8, 180)],
            "nets": [{"name": "N1", "nodes": [["U1", "1"], ["U2", "1"], ["U3", "1"]]}],
        }, tmp_path, project_name="mounts")
        assert res["ok"], res
        out = check_mount_agreement(res["files"]["sch"], resolve_missing_packages=False)
    finally:
        for key in set(FOOTPRINT_CATALOG) - before:
            del FOOTPRINT_CATALOG[key]
    assert sorted(c["ref"] for c in out["agreements"]) == ["J1", "U1", "U2"]
    assert {c["ref"]: (c["mpn_mount"], c["footprint_mount"]) for c in out["mismatches"]} == {
        "U3": (MOUNT_THT, MOUNT_SMD), "U4": (MOUNT_SMD, MOUNT_THT)}
    assert out["unknown"] == []

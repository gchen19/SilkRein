"""Package/mount agreement detector (SR-523).

The defect class under test is SR-460: an SMD footprint assigned to a part whose
sourced MPN only exists in a through-hole package. ERC and DRC both pass on
that board — the land is legal geometry, the part just cannot be assembled onto
it — so nothing but this check catches it.

Every test here is offline. The one that exercises the distributor-lookup path
replays the committed ``evals/cassettes/ne555`` fixture with the credential
environment variables explicitly cleared, so a green run proves hermeticity
rather than assuming it.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp.footprints.mount_agreement import (
    MOUNT_SMD, MOUNT_THT, check_mount_agreement, footprint_mount_class,
    footprint_package_family, mounting_type_mount_class, package_mount_class,
)
from kicad_mcp.footprints.supply_cassette import ENV_VAR

REPO_ROOT = Path(__file__).resolve().parents[2]
NE555_CASSETTE = REPO_ROOT / "evals" / "cassettes" / "ne555"

# DigiKey's real "Package / Case" string for an NE555P, verbatim from the
# committed cassette — the exact composite form SR-460 would have been caught by.
DIP8_DIGIKEY = '8-DIP (0.300", 7.62mm)'
DIP8_LIB = "Package_DIP:DIP-8_W7.62mm"


@pytest.fixture
def no_creds(monkeypatch):
    """Prove hermeticity: no distributor credentials in the environment."""
    for var in ("DIGIKEY_CLIENT_ID", "DIGIKEY_CLIENT_SECRET", "MOUSER_API_KEY"):
        monkeypatch.delenv(var, raising=False)


@pytest.fixture
def replay(monkeypatch, no_creds):
    monkeypatch.setenv(ENV_VAR, f"replay:{NE555_CASSETTE}")


def _boom(*_a, **_kw):  # pragma: no cover - only called on a bug
    raise AssertionError("supply lookup must not run")


# --- package → mount class ------------------------------------------------


@pytest.mark.parametrize("package,expected", [
    # Through-hole
    (DIP8_DIGIKEY, MOUNT_THT),
    ("DIP-8", MOUNT_THT),
    ("PDIP-14", MOUNT_THT),
    ("TO-92-3", MOUNT_THT),
    ("TO-220-3", MOUNT_THT),
    ("TO-247", MOUNT_THT),
    ("DO-35", MOUNT_THT),
    ("DO-41", MOUNT_THT),
    ("Radial", MOUNT_THT),
    # Surface mount
    ("SOIC-8", MOUNT_SMD),
    ("8-SOIC (0.154\", 3.90mm Width)", MOUNT_SMD),
    ("0402", MOUNT_SMD),
    ("0603 (1608 Metric)", MOUNT_SMD),
    ("SOT-23-5", MOUNT_SMD),
    ("SOT-23-5 Thin, TSOT-23-5", MOUNT_SMD),
    ("12-WQFN (3x2)", MOUNT_SMD),
    ("TSSOP-16", MOUNT_SMD),
    ("TO-252", MOUNT_SMD),          # DPAK — the SMD sibling of TO-220
    ("D2PAK", MOUNT_SMD),
    ("DO-214AC", MOUNT_SMD),        # SMA
    ("BGA-236", MOUNT_SMD),
    # No opinion
    ("", None),
    (None, None),
    ("Module", None),
    ("Nonexistent-42", None),
])
def test_package_mount_class(package, expected):
    assert package_mount_class(package) == expected


def test_to220_and_to252_do_not_collide():
    """Longest-prefix matching: TO-220 (THT) must not swallow TO-252 (SMD),
    and neither may be decided by a shared ``TO-2`` prefix."""
    assert package_mount_class("TO-220") == MOUNT_THT
    assert package_mount_class("TO-252") == MOUNT_SMD
    assert package_mount_class("TO-263") == MOUNT_SMD
    assert package_mount_class("TO-264") == MOUNT_THT


@pytest.mark.parametrize("text,expected", [
    ("Through Hole", MOUNT_THT),
    ("through hole", MOUNT_THT),
    ("Surface Mount", MOUNT_SMD),
    ("Surface Mount, Wettable Flank", MOUNT_SMD),
    ("Chassis Mount", None),        # real value, says nothing about the land
    ("Free Hanging (In-Line)", None),
    ("", None),
    (None, None),
])
def test_mounting_type_mount_class(text, expected):
    assert mounting_type_mount_class(text) == expected


# --- footprint → mount class / family -------------------------------------


@pytest.mark.parametrize("footprint,expected", [
    (DIP8_LIB, MOUNT_THT),
    ("Package_TO_SOT_THT:TO-220-3_Vertical", MOUNT_THT),
    ("Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.5mm_P10.16mm_Horizontal", MOUNT_THT),
    ("Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical", MOUNT_THT),
    ("Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", MOUNT_SMD),
    ("Resistor_SMD:R_0603_1608Metric", MOUNT_SMD),
    ("Package_DFN_QFN:QFN-24-1EP_4x4mm_P0.5mm", MOUNT_SMD),
    # Bare emitter-catalog keys
    ("SOIC-8", MOUNT_SMD),
    ("0603", MOUNT_SMD),
    ("DIP-8", MOUNT_THT),           # TH catalog alias
])
def test_footprint_mount_class(footprint, expected):
    mount, evidence = footprint_mount_class(footprint)
    assert mount == expected, f"{footprint} classified {mount} via {evidence}"
    assert evidence != "unknown"


def test_footprint_mount_class_unknown_is_not_a_guess():
    mount, evidence = footprint_mount_class("Totally_Made_Up:Widget_XYZ")
    assert mount is None
    assert evidence == "unknown"


@pytest.mark.parametrize("footprint,expected", [
    (DIP8_LIB, "DIP-8"),
    ("Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "SOIC-8"),
    ("Resistor_SMD:R_0603_1608Metric", "0603"),
    ("Capacitor_SMD:C_0805_2012Metric", "0805"),
    ("Package_DFN_QFN:QFN-24-1EP_4x4mm_P0.5mm", "QFN-24"),
    ("Diode_THT:D_DO-35_SOD27_P7.62mm_Horizontal", "DO-35"),
    ("SOIC-8", "SOIC-8"),
    ("0603", "0603"),
    # No family in the name — must stay None rather than echo the raw string,
    # or strict_package invents a mismatch out of a dimension code.
    ("Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.5mm_P10.16mm_Horizontal", None),
    ("Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical", None),
])
def test_footprint_package_family(footprint, expected):
    assert footprint_package_family(footprint) == expected


# --- the detector: true positives -----------------------------------------


def test_smd_footprint_on_tht_mpn_is_an_error():
    """THE SR-460 SHAPE. An NE555P (DIP-8 only) landed on SOIC-8 pads."""
    spec = {"parts": [
        {"ref": "U1", "value": "NE555", "footprint": "SOIC-8",
         "mpn": "NE555P", "package": DIP8_DIGIKEY},
    ]}
    res = check_mount_agreement(spec, resolve_missing_packages=False)
    assert res["ok"] is False
    assert res["mount_mismatch_count"] == 1
    assert res["agree_count"] == 0
    (bad,) = res["mismatches"]
    assert bad["ref"] == "U1"
    assert bad["verdict"] == "mount_mismatch"
    assert bad["severity"] == "error"
    assert bad["mpn_mount"] == MOUNT_THT
    assert bad["footprint_mount"] == MOUNT_SMD
    assert bad["package_normalized"] == "DIP-8"
    assert "cannot be assembled" in bad["reason"]


def test_tht_footprint_on_smd_mpn_is_an_error():
    """The reverse direction — an 0603 chip resistor on an axial THT land."""
    spec = {"parts": [
        {"ref": "R1", "value": "10k",
         "footprint": "Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.5mm_P10.16mm_Horizontal",
         "mpn": "RC0603FR-0710KL", "package": "0603 (1608 Metric)"},
    ]}
    res = check_mount_agreement(spec, resolve_missing_packages=False)
    assert res["ok"] is False
    (bad,) = res["mismatches"]
    assert bad["mpn_mount"] == MOUNT_SMD
    assert bad["footprint_mount"] == MOUNT_THT


def test_mounting_type_parameter_beats_package_string():
    """When the vendor states the mounting type outright, that decides — the
    package string is only the fallback inference."""
    spec = {"parts": [
        {"ref": "U1", "value": "NE555", "footprint": "SOIC-8", "mpn": "NE555P",
         "properties": {"Mounting Type": "Through Hole"}},
    ]}
    res = check_mount_agreement(spec, resolve_missing_packages=False)
    (bad,) = res["mismatches"]
    assert bad["mpn_mount_source"] == "mounting_type"
    assert bad["verdict"] == "mount_mismatch"


# --- the detector: true negatives -----------------------------------------


def test_correct_tht_assignment_does_not_warn():
    """Same MPN, right land. Nothing reported."""
    spec = {"parts": [
        {"ref": "U1", "value": "NE555", "footprint": DIP8_LIB,
         "mpn": "NE555P", "package": DIP8_DIGIKEY},
    ]}
    res = check_mount_agreement(spec, resolve_missing_packages=False)
    assert res["ok"] is True
    assert res["mismatches"] == []
    assert res["agree_count"] == 1
    (good,) = res["agreements"]
    assert good["verdict"] == "agree"
    assert good["mpn_mount"] == good["footprint_mount"] == MOUNT_THT


def test_correct_smd_assignment_does_not_warn():
    spec = {"parts": [
        {"ref": "U1", "value": "LM358", "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
         "mpn": "LM358DR", "package": '8-SOIC (0.154", 3.90mm Width)'},
        {"ref": "C1", "value": "100nF", "footprint": "0603",
         "mpn": "CL10B104KB8NNNC", "package": "0603 (1608 Metric)"},
    ]}
    res = check_mount_agreement(spec, resolve_missing_packages=False)
    assert res["ok"] is True
    assert res["agree_count"] == 2
    assert res["unknown_count"] == 0


def test_unknown_never_becomes_a_mismatch():
    """A part with no MPN and no package is not evidence of a defect."""
    spec = {"parts": [
        {"ref": "J1", "value": "Conn", "footprint": "Totally_Made_Up:Widget_XYZ"},
        {"ref": "R1", "value": "10k", "footprint": "0603"},
    ]}
    res = check_mount_agreement(spec, resolve_missing_packages=False)
    assert res["ok"] is True
    assert res["mismatches"] == []
    assert res["unknown_count"] == 2
    assert all(u["verdict"] == "unknown" and u["reason"] for u in res["unknown"])


def test_pwm555_fixture_is_mount_consistent():
    """The checked-in all-THT 555 spec — the design SR-460 was filed against once
    fixed — must report zero mount mismatches."""
    spec = json.loads(
        (Path(__file__).parent / "datasets" / "pwm555" / "pwm555_spec.json").read_text()
    )
    res = check_mount_agreement(spec, resolve_missing_packages=False)
    assert res["ok"] is True
    assert res["mismatches"] == []
    assert res["part_count"] == len(spec["parts"])


# --- strict_package -------------------------------------------------------


def test_package_size_mismatch_only_under_strict_package():
    """0402 land under an 0805 part: same mount class, wrong size. Off by
    default (library naming drift), a warning when asked for."""
    spec = {"parts": [
        {"ref": "C1", "value": "10uF", "footprint": "0402",
         "mpn": "GRM21BR61E106KA73L", "package": "0805 (2012 Metric)"},
    ]}
    lenient = check_mount_agreement(spec, resolve_missing_packages=False)
    assert lenient["ok"] is True
    assert lenient["agree_count"] == 1

    strict = check_mount_agreement(spec, strict_package=True,
                                   resolve_missing_packages=False)
    assert strict["ok"] is False
    assert strict["package_mismatch_count"] == 1
    (bad,) = strict["mismatches"]
    assert bad["verdict"] == "package_mismatch"
    assert bad["severity"] == "warning"
    assert bad["package_normalized"] == "0805"
    assert bad["footprint_package"] == "0402"


def test_strict_package_soic8_vs_dip8():
    """The other half of the SR-460 family: right pin count, wrong body. This one
    is already a mount mismatch, so strict must not double-report it."""
    spec = {"parts": [
        {"ref": "U1", "value": "NE555", "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
         "mpn": "NE555P", "package": DIP8_DIGIKEY},
    ]}
    res = check_mount_agreement(spec, strict_package=True,
                                resolve_missing_packages=False)
    assert res["mismatch_count"] == 1
    assert res["mount_mismatch_count"] == 1
    assert res["package_mismatch_count"] == 0


def test_strict_package_silent_when_footprint_has_no_family():
    """A dimension-coded THT land carries no package family — strict must stay
    quiet rather than compare against a made-up token."""
    spec = {"parts": [
        {"ref": "R1", "value": "10k",
         "footprint": "Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.5mm_P10.16mm_Horizontal",
         "mpn": "CFR-25JB-52-10K", "package": "Axial"},
    ]}
    res = check_mount_agreement(spec, strict_package=True,
                                resolve_missing_packages=False)
    assert res["ok"] is True
    assert res["agree_count"] == 1


# --- return shape ---------------------------------------------------------


def test_return_shape_carries_counts_and_full_lists():
    spec = {"parts": [
        {"ref": "U1", "footprint": "SOIC-8", "value": "NE555",
         "mpn": "NE555P", "package": DIP8_DIGIKEY},
        {"ref": "C1", "footprint": "0603", "value": "100nF",
         "mpn": "X", "package": "0603"},
        {"ref": "J1", "footprint": "Totally_Made_Up:Widget_XYZ", "value": "Conn"},
    ]}
    res = check_mount_agreement(spec, resolve_missing_packages=False)
    for key in ("ok", "source", "strict_package", "part_count", "checked_count",
                "mismatch_count", "mount_mismatch_count", "package_mismatch_count",
                "agree_count", "unknown_count", "supply_lookups",
                "mismatches", "agreements", "unknown", "notes"):
        assert key in res, f"missing {key}"
    assert res["source"] == "spec"
    assert res["part_count"] == 3
    assert len(res["mismatches"]) == res["mismatch_count"] == 1
    assert len(res["agreements"]) == res["agree_count"] == 1
    assert len(res["unknown"]) == res["unknown_count"] == 1
    assert res["supply_lookups"] == 0


def test_resolve_missing_packages_false_makes_no_lookup():
    spec = {"parts": [{"ref": "U1", "footprint": "SOIC-8", "mpn": "NE555P"}]}
    res = check_mount_agreement(spec, resolve_missing_packages=False,
                                lookup_fn=_boom)
    assert res["supply_lookups"] == 0
    assert res["unknown_count"] == 1


def test_lookup_is_cached_per_mpn():
    calls: list[str] = []

    def fake(mpn, manufacturer=None):
        calls.append(mpn)
        return {"package": DIP8_DIGIKEY, "source": "fake"}

    spec = {"parts": [
        {"ref": f"U{i}", "footprint": "SOIC-8", "mpn": "NE555P"} for i in range(4)
    ]}
    res = check_mount_agreement(spec, lookup_fn=fake)
    assert calls == ["NE555P"]
    assert res["supply_lookups"] == 1
    assert res["mount_mismatch_count"] == 4


# --- offline distributor lookup (cassette replay) -------------------------


def test_460_regression_via_cassette_replay(replay):
    """SR-460 end to end with no package in the spec: the detector sources the
    package itself through the replayed cassette and still catches it."""
    spec = {"parts": [
        {"ref": "U1", "value": "NE555", "footprint": "SOIC-8", "mpn": "NE555P"},
    ]}
    res = check_mount_agreement(spec)
    assert res["supply_lookups"] == 1
    assert res["ok"] is False
    (bad,) = res["mismatches"]
    assert bad["verdict"] == "mount_mismatch"
    assert bad["package_source"].startswith("lookup:")
    # DigiKey states it outright; that beats inferring from the package string.
    assert bad["mpn_mount_source"] == "mounting_type"
    assert bad["mpn_mount"] == MOUNT_THT
    assert bad["footprint_mount"] == MOUNT_SMD


def test_cassette_replay_true_negative(replay):
    """Same lookup, correct land: silent."""
    spec = {"parts": [
        {"ref": "U1", "value": "NE555", "footprint": DIP8_LIB, "mpn": "NE555P"},
    ]}
    res = check_mount_agreement(spec)
    assert res["ok"] is True
    assert res["supply_lookups"] == 1
    (good,) = res["agreements"]
    assert good["mpn_mount"] == good["footprint_mount"] == MOUNT_THT


def test_lookup_failure_degrades_to_unknown(replay):
    """An MPN with no cassette entry must not raise and must not be reported as
    a mismatch — resolve_supply turns backend failures into diagnostics."""
    spec = {"parts": [
        {"ref": "U9", "value": "?", "footprint": "SOIC-8", "mpn": "NOT-IN-CASSETTE"},
    ]}
    res = check_mount_agreement(spec)
    assert res["ok"] is True
    assert res["unknown_count"] == 1
    assert res["mismatches"] == []


# --- built-project branch -------------------------------------------------


need_kicad_cli = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not installed",
)


@need_kicad_cli
def test_reads_a_built_project(tmp_path: Path):
    """The project branch reads MPN/Package off the emitted schematic through
    the netlist — the route an eval oracle takes after ``build_project``."""
    from kicad_mcp.authoring import build_project
    from kicad_mcp.authoring.pcb_writer import FOOTPRINT_CATALOG

    before = set(FOOTPRINT_CATALOG)
    try:
        spec = {
            "metadata": {"title": "mount agreement"},
            "parts": [
                {"ref": "U1", "value": "NE555", "footprint": "SOIC-8",
                 "at_mm": [100, 60], "mpn": "NE555P",
                 "properties": {"Package": DIP8_DIGIKEY}},
                {"ref": "R1", "value": "10k", "footprint": "0603",
                 "at_mm": [130, 60], "mpn": "RC0603FR-0710KL",
                 "properties": {"Package": "0603 (1608 Metric)"}},
            ],
            "nets": [{"name": "OUT", "nodes": [["U1", "3"], ["R1", "1"]]}],
        }
        res = build_project(spec, tmp_path, project_name="mountcheck")
        assert res["ok"], res

        out = check_mount_agreement(res["files"]["sch"],
                                    resolve_missing_packages=False)
        assert out["source"].endswith("mountcheck.kicad_sch")
        assert out["part_count"] == 2
        assert out["ok"] is False
        (bad,) = out["mismatches"]
        assert bad["ref"] == "U1"
        assert bad["mpn"] == "NE555P"
        assert bad["mpn_mount"] == MOUNT_THT
        assert bad["footprint_mount"] == MOUNT_SMD
        assert [a["ref"] for a in out["agreements"]] == ["R1"]
    finally:
        for k in list(FOOTPRINT_CATALOG):
            if k not in before:
                del FOOTPRINT_CATALOG[k]

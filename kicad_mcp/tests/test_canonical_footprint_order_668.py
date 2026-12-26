"""#668 — an extracted footprint name does not depend on earlier calls.

``sch_extractor._canonical_footprint`` searched the live, process-global
``FOOTPRINT_CATALOG``, so ``Package_DIP:DIP-8_W7.62mm`` came back as the full id
in a fresh process and as ``DIP-8`` once anything had parsed a spec that used the
alias. Each case below asks for one input before and after such calls.
"""
from __future__ import annotations

import pytest
from silkrein.parts.authoring.pcb.footprint_catalog import (
    STATIC_FOOTPRINT_FAMILIES,
    STATIC_KEY_FOR_NAMESPACE,
)

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring import library_footprint as lf
from kicad_mcp.authoring.pcb_writer import (
    _PASSIVE_FAMILIES,
    FOOTPRINT_CATALOG,
    footprint_namespace_for,
    parse_spec,
    register_footprint,
)
from kicad_mcp.authoring.sch_extractor import _canonical_footprint, extract_spec
from tests.conftest import seeded_footprints, shipped_footprints

DIP8 = "Package_DIP:DIP-8_W7.62mm"
HDR4 = "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical"
VENDOR_KEY, VENDOR_NAME = "11d:TEST668", "DBV0005A_TEST668"


@pytest.fixture(autouse=True)
def _shipped_catalog():
    """Each test starts from the shipped catalog and leaves it as it was."""
    with (shipped_footprints(),
          seeded_footprints("DIP-8", "PinHeader_1x4", "PinHeader_1x04",
                            DIP8, HDR4, VENDOR_KEY, "SOT-223", "ZZ668")):
        yield


def _entry(name: str) -> dict:
    return {**FOOTPRINT_CATALOG["SOT-23-5"], "namespace": name}


def _need(lib_id: str) -> None:
    if lf.resolve_library_footprint_path(lib_id)[0] is None:
        pytest.skip(f"{lib_id} not installed")


def _parse(footprint: str) -> None:
    parse_spec({"parts": [{"ref": "U1", "value": "x", "footprint": footprint}],
                "nets": []})


@pytest.mark.parametrize(("lib_id", "earlier"), [
    (DIP8, ["DIP-8"]),
    (DIP8, [DIP8]),
    (DIP8, ["DIP-8", DIP8]),
    (HDR4, ["PinHeader_1x4", "PinHeader_1x04"]),
    (HDR4, ["PinHeader_1x04", "PinHeader_1x4"]),
])
def test_library_id_is_the_full_id_whatever_was_parsed_before(lib_id, earlier):
    _need(lib_id)
    assert _canonical_footprint(lib_id) == lib_id
    for footprint in earlier:
        _parse(footprint)
        assert footprint in FOOTPRINT_CATALOG     # the earlier call did register it
        assert _canonical_footprint(lib_id) == lib_id


def test_a_registered_vendor_land_does_not_rename_its_footprint():
    assert _canonical_footprint(VENDOR_NAME) == VENDOR_NAME
    register_footprint(VENDOR_KEY, _entry(VENDOR_NAME))
    assert _canonical_footprint(VENDOR_NAME) == VENDOR_NAME


def test_a_registered_key_is_not_read_as_a_passive_size():
    assert _canonical_footprint("kicad_mcp:R_ZZ668") == "kicad_mcp:R_ZZ668"
    register_footprint("ZZ668", _entry("other"))
    assert _canonical_footprint("kicad_mcp:R_ZZ668") == "kicad_mcp:R_ZZ668"


def test_a_shipped_name_keeps_its_key_when_the_entry_is_replaced():
    name = FOOTPRINT_CATALOG["SOT-223"]["namespace"]
    assert _canonical_footprint(name) == "SOT-223"
    register_footprint("SOT-223", _entry("something_else"))
    register_footprint(VENDOR_KEY, _entry(name))
    assert _canonical_footprint(name) == "SOT-223"


def test_every_shipped_family_round_trips():
    assert set(STATIC_KEY_FOR_NAMESPACE.values()) == STATIC_FOOTPRINT_FAMILIES
    for key in STATIC_FOOTPRINT_FAMILIES:
        for ref in ("R1", "C1", "L1", "D1") if key in _PASSIVE_FAMILIES else ("U1",):
            assert _canonical_footprint(footprint_namespace_for(ref, key)) == key
        assert _canonical_footprint(key) == key
    assert _canonical_footprint("") == ""


def test_extract_then_rebuild_keeps_the_land(tmp_path):
    """build → extract → build: the alias comes back as the full id, in the
    process that registered the alias, and the second board has the same land."""
    _need(DIP8)
    spec = {
        "parts": [{"ref": "U1", "value": "NE555P", "footprint": "DIP-8",
                   "symbol": "Connector_Generic:Conn_01x08"},
                  {"ref": "R1", "value": "10k", "footprint": "0603"}],
        "nets": [{"name": "A", "nodes": [["U1", "1"], ["R1", "1"]]},
                 {"name": "B", "nodes": [["U1", "8"], ["R1", "2"]]}],
    }
    build_project(spec, tmp_path / "a", project_name="p")
    got = extract_spec(tmp_path / "a" / "p.kicad_sch")
    assert {p["ref"]: p["footprint"] for p in got["parts"]} == {"U1": DIP8, "R1": "0603"}
    build_project(got, tmp_path / "b", project_name="p")
    for side in "ab":
        assert f'(footprint "{DIP8}"' in (tmp_path / side / "p.kicad_pcb").read_text()

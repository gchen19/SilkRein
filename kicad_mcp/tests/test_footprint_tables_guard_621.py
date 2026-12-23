"""#621: a module that leaves the footprint tables changed fails, and names itself.

Also the evidence that a KiCad library footprint left in ``FOOTPRINT_CATALOG`` is
a cache: a parsed spec reads the same whether or not an earlier test cached it.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.library_footprint import (
    register_library_footprint,
    resolve_library_footprint_path,
)
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.footprint_catalog import FOOTPRINT_CATALOG
from kicad_mcp.authoring.pcb.footprint_registry import DEFAULT_SYMBOL_FOR_FOOTPRINT
from kicad_mcp.authoring.pcb.spec_parse import parse_spec
from tests import _catalog_guard as guard

_ENTRY = {"pads": [("1", (0.0, 0.0), (1.0, 1.0))], "attr": "smd", "namespace": "vendor:X"}

#: The ids ``test_pad_number_lookup_2826`` and ``test_smd_library_courtyard_envelope``
#: leave cached.
_LEFT_CACHED = (
    "Inductor_SMD:L_Coilcraft_XxL4020",
    "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
    "Package_TO_SOT_SMD:SOT-223-3_TabPin2",
    "Resistor_SMD:R_0603_1608Metric",
)


@pytest.fixture(autouse=True)
def _no_log(monkeypatch):
    monkeypatch.delenv(guard.LOG_ENV, raising=False)


def _add():
    FOOTPRINT_CATALOG["VENDOR_X"] = dict(_ENTRY)


def _replace():
    FOOTPRINT_CATALOG["SOT-223"] = dict(_ENTRY)


def _remove():
    del FOOTPRINT_CATALOG["SOT-223"]


def _edit_in_place():
    FOOTPRINT_CATALOG["SOT-223"]["pads"].reverse()


def _add_symbol():
    DEFAULT_SYMBOL_FOR_FOOTPRINT["VENDOR_X"] = "Device:R"


@pytest.mark.parametrize("leak, key", [
    (_add, "VENDOR_X"), (_replace, "SOT-223"), (_remove, "SOT-223"),
    (_edit_in_place, "SOT-223"), (_add_symbol, "VENDOR_X")])
def test_a_change_fails_the_module_and_is_undone(leak, key):
    before = guard.snapshot()
    leak()
    with pytest.raises(pytest.fail.Exception, match=rf"tests/test_x\.py left .*{key}"):
        guard.check("tests/test_x.py", before)
    assert guard.changes(before) == {}


def test_the_log_records_instead_of_failing(monkeypatch, tmp_path):
    monkeypatch.setenv(guard.LOG_ENV, str(tmp_path / "log"))
    before = guard.snapshot()
    _add()
    guard.check("tests/test_x.py", before)
    assert (tmp_path / "log").read_text() == (
        '{"module": "tests/test_x.py", "catalog": ["VENDOR_X"]}\n')
    assert guard.changes(before) == {}


@pytest.mark.parametrize("fp_id", _LEFT_CACHED)
def test_a_library_footprint_reads_the_same_cold_and_cached(monkeypatch, fp_id):
    if resolve_library_footprint_path(fp_id)[0] is None:
        pytest.skip("stock KiCad footprint libraries not installed")

    def read():
        part = parse_spec({"board": {"layers": 2}, "nets": [],
                           "parts": [{"ref": "X1", "value": "x", "footprint": fp_id}]}).parts[0]
        return dict(FOOTPRINT_CATALOG[fp_id]), geom.courtyard_offset_rect(part, rot_deg=0.0)

    monkeypatch.delitem(FOOTPRINT_CATALOG, fp_id, raising=False)
    before = guard.snapshot()
    cold = read()
    del FOOTPRINT_CATALOG[fp_id]
    register_library_footprint(fp_id)       # as an earlier test would have
    assert read() == cold
    guard.check("tests/test_x.py", before)  # and the guard lets it stay
    assert fp_id in FOOTPRINT_CATALOG

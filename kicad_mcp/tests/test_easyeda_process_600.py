"""``easyeda2kicad`` (AGPL) runs as a program of its own (#600).

The other LCSC tests answer in this process; these start the real one, with a stand-in
library, and check what passes between the two.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from silkroute.parts.footprints import lcsc
from silkroute.parts.footprints.backends import FootprintQuery

_LIBRARY = '''
import logging, os
from pathlib import Path
import parse, library, registry  # the caller's modules must not stand in for these

print("the library prints")

class EasyedaApi:
    def __init__(self, use_cache): self.use_cache = use_cache
    def search_jlcpcb_components(self, keyword, page, page_size):
        if keyword == "DEAD":
            logging.error("Failed to search: timed out")
            return {"total": 0, "results": []}
        if keyword == "CRASH":
            os._exit(3)
        if keyword == "RAISE":
            raise RuntimeError("bad reply")
        return {"total": 1, "results": [{"lcsc": "C7", "model": keyword, "brand": "TI",
                                         "package": f"{self.use_cache} \\u03a9"}]}
    def get_cad_data_of_component(self, lcsc_id):
        return {"C404": {}}.get(lcsc_id, {"title": "T", "uuid": "u"})

class EasyedaSymbolImporter:
    def __init__(self, cad): pass
    def get_symbol(self): return "sym"

class ExporterSymbolKicad:
    def __init__(self, symbol): pass
    def save_to_lib(self, path, name, overwrite):
        Path(path).write_text("(kicad_symbol_lib (version 20251024))")

class EasyedaFootprintImporter:
    def __init__(self, cad): pass
    def get_footprint(self):
        class F:
            class info: name = "SOIC-8_BL"
        return F

class ExporterFootprintKicad:
    def __init__(self, footprint): pass
    def export(self, path, models):
        Path(path).write_text('(footprint "x" (version 20241229) (generator "g")\\n'
                              '\\t(layer "F.Cu")\\n\\t(attr through_hole)\\n\\t(pad "1" smd rect '
                              '(at 0 0) (size 1 1) (layers "F.Cu")))')
'''


@pytest.fixture
def backend(tmp_path, monkeypatch) -> lcsc.LCSCBackend:
    package = tmp_path / "site" / "easyeda2kicad"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(_LIBRARY)
    for name in ("parse", "library", "registry"):
        (package.parent / f"{name}.py").write_text("")
    monkeypatch.setenv("PYTHONPATH", str(package.parent))
    return lcsc.LCSCBackend(use_cache=False)


def test_a_search_goes_through_the_process(backend):
    lcsc_id, meta = backend.resolve_lcsc_id(FootprintQuery(part_number="LM358DR"))
    assert lcsc_id == "C7"
    assert (meta["matched_brand"], meta["matched_package"]) == ("TI", "False Ω")


@pytest.mark.parametrize(("number", "said"), [
    ("DEAD", "Failed to search: timed out"), ("RAISE", "bad reply"),
    ("CRASH", "easyeda2kicad stopped with code 3")])
def test_a_search_that_did_not_run_is_said(backend, number, said):
    lcsc_id, meta = backend.resolve_lcsc_id(FootprintQuery(part_number=number))
    assert lcsc_id is None
    assert meta["network_error"] is True
    assert said in meta["error"]


def test_a_fetch_goes_through_the_process(backend, tmp_path):
    art = backend.fetch(FootprintQuery(part_number="C7"), tmp_path / "out")
    assert art.ok, art.reason
    text = art.kicad_mod_path.read_text(encoding="utf-8")
    assert text.startswith('(footprint "SOIC-8_BL"')
    assert "(attr smd)" in text
    assert art.symbol_path.is_file()
    assert art.step_path is None
    assert art.raw_metadata["title"] == "T"
    assert "3D model fetch failed for C7" in art.raw_metadata["model_3d_note"]


def test_a_part_easyeda_does_not_have(backend, tmp_path):
    art = backend.fetch(FootprintQuery(part_number="C404"), tmp_path)
    assert not art.ok
    assert "empty CAD data for C404" in art.reason


def test_a_process_that_hangs_is_a_failed_fetch(backend, tmp_path, monkeypatch):
    def hang(cmd, **_kw):
        raise subprocess.TimeoutExpired(cmd, 1)
    monkeypatch.setattr(lcsc.subprocess, "run", hang)
    art = backend.fetch(FootprintQuery(part_number="C7"), tmp_path)
    assert not art.ok
    assert "EasyEDA API call for C7 failed" in art.reason
    assert "timed out" in art.reason


def test_the_program_is_shipped_beside_its_caller():
    assert Path(lcsc._EASYEDA_PROGRAM).is_file()

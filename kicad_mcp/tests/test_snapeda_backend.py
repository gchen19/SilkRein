"""Unit tests for the SnapEDA / SnapMagic backend.

Every network call is mocked at the HTTP-helper boundary
(``_http_get_json`` / ``_http_get_bytes``) so the suite never hits the
network or needs a real ``SNAPEDA_API_KEY`` — mirroring
``test_digikey_backend.py``. Because the live API shape is UNVERIFIED, these
mocks encode our *assumed* response shape; when a real key lands, the first
live call confirms or corrects it (and these mocks get updated to match).
"""
import io
import zipfile
from pathlib import Path
from unittest.mock import patch

from kicad_mcp.footprints import FootprintQuery, SnapedaBackend
from kicad_mcp.footprints.snapeda import (
    _SnapHit, _extract_kicad_download, _looks_like_zip, _parse_search, _rank,
)


def _make_kicad_zip(*, with_sym=True, with_mod=True, with_step=False) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        if with_sym:
            zf.writestr("KiCad/LM358.kicad_sym", "(kicad_symbol_lib)")
        if with_mod:
            zf.writestr("KiCad/LM358.pretty/LM358.kicad_mod", '(footprint "LM358")')
        if with_step:
            zf.writestr("LM358.step", "ISO-10303-21;")
    return buf.getvalue()


def _search_response(**over) -> dict:
    result = {
        "part_number": "LM358",
        "manufacturer": "Texas Instruments",
        "uniqueid": "abc123",
        "has_symbol": True,
        "has_footprint": True,
        "author": "jane",
        "models": {"kicad": {"url": "https://api.snapeda.com/dl/abc123/kicad.zip"}},
    }
    result.update(over)
    return {"results": [result]}


# --- pure helpers -----------------------------------------------------------

def test_looks_like_zip():
    assert _looks_like_zip(b"PK\x03\x04....")
    assert not _looks_like_zip(b"<html>")
    assert not _looks_like_zip(b"")


def test_parse_search_extracts_hits_and_kicad_url():
    hits = _parse_search(_search_response())
    assert len(hits) == 1
    h = hits[0]
    assert h.part_number == "LM358"
    assert h.manufacturer == "Texas Instruments"
    assert h.uniqueid == "abc123"
    assert h.download_url.endswith("kicad.zip")
    assert h.author == "jane"


def test_parse_search_tolerates_camelcase_and_list_models():
    raw = {"Results": [{
        "PartNumber": "X1", "Manufacturer": {"name": "ACME"}, "id": 7,
        "downloads": [{"format": "Eagle", "url": "e"},
                      {"format": "KiCad v6", "url": "https://x/kc.zip"}],
    }]}
    hits = _parse_search(raw)
    assert len(hits) == 1
    assert hits[0].part_number == "X1"
    assert hits[0].manufacturer == "ACME"
    assert hits[0].uniqueid == "7"
    assert hits[0].download_url == "https://x/kc.zip"


def test_extract_kicad_download_none_when_absent():
    assert _extract_kicad_download({"models": {"altium": {"url": "a"}}}) is None
    assert _extract_kicad_download({}) is None


def test_rank_floats_exact_mpn_and_manufacturer():
    hits = [
        _SnapHit("LM358B", "OnSemi", "1", "u", True, True),
        _SnapHit("LM358", "Texas Instruments", "2", "u", True, True),
        _SnapHit("LM358", "STMicro", "3", "u", True, True),
    ]
    ranked = _rank(hits, FootprintQuery("LM358", manufacturer="Texas Instruments"))
    assert ranked[0].uniqueid == "2"  # exact MPN + matching mfg


# --- available() gate -------------------------------------------------------

def test_available_without_key(monkeypatch):
    monkeypatch.delenv("SNAPEDA_API_KEY", raising=False)
    ok, why = SnapedaBackend().available()
    assert ok is False and "SNAPEDA_API_KEY" in why


def test_available_with_key():
    ok, why = SnapedaBackend(api_key="k").available()
    assert ok is True and "UNVERIFIED" in why


# --- fetch() flow -----------------------------------------------------------

def test_fetch_refuses_without_key(monkeypatch, tmp_path):
    monkeypatch.delenv("SNAPEDA_API_KEY", raising=False)
    art = SnapedaBackend().fetch(FootprintQuery("LM358"), tmp_path)
    assert art.ok is False and "SNAPEDA_API_KEY" in (art.reason or "")


def test_fetch_happy_path_writes_files_and_attribution(tmp_path):
    backend = SnapedaBackend(api_key="k")
    with patch("kicad_mcp.footprints.snapeda._http_get_json",
               return_value=_search_response()), \
         patch("kicad_mcp.footprints.snapeda._http_get_bytes",
               return_value=_make_kicad_zip(with_step=True)):
        art = backend.fetch(FootprintQuery("LM358", manufacturer="TI"), tmp_path)
    assert art.ok is True, art.reason
    assert art.source == "snapeda"
    assert art.kicad_mod_path and Path(art.kicad_mod_path).is_file()
    assert art.symbol_path and Path(art.symbol_path).is_file()
    assert art.step_path and Path(art.step_path).is_file()
    # CC-BY-SA attribution is stamped for downstream re-share compliance.
    assert "CC-BY-SA" in art.raw_metadata["license"]
    assert "SnapMagic" in art.raw_metadata["attribution"]
    assert art.raw_metadata["matched_mpn"] == "LM358"


def test_fetch_no_match(tmp_path):
    backend = SnapedaBackend(api_key="k")
    with patch("kicad_mcp.footprints.snapeda._http_get_json",
               return_value={"results": []}):
        art = backend.fetch(FootprintQuery("NOPE"), tmp_path)
    assert art.ok is False and "no SnapMagic match" in (art.reason or "")


def test_fetch_matched_but_no_kicad_url(tmp_path):
    backend = SnapedaBackend(api_key="k")
    resp = _search_response(models={"altium": {"url": "a"}})
    with patch("kicad_mcp.footprints.snapeda._http_get_json", return_value=resp):
        art = backend.fetch(FootprintQuery("LM358"), tmp_path)
    assert art.ok is False
    assert "no KiCad CAD download URL" in (art.reason or "")


def test_fetch_download_not_a_zip(tmp_path):
    backend = SnapedaBackend(api_key="k")
    with patch("kicad_mcp.footprints.snapeda._http_get_json",
               return_value=_search_response()), \
         patch("kicad_mcp.footprints.snapeda._http_get_bytes",
               return_value=b"<html>login</html>"):
        art = backend.fetch(FootprintQuery("LM358"), tmp_path)
    assert art.ok is False and "not a ZIP" in (art.reason or "")


def test_fetch_search_network_error_is_structured(tmp_path):
    backend = SnapedaBackend(api_key="k")
    with patch("kicad_mcp.footprints.snapeda._http_get_json",
               side_effect=RuntimeError("503")):
        art = backend.fetch(FootprintQuery("LM358"), tmp_path)
    assert art.ok is False and "503" in (art.reason or "")


def test_fetch_symbol_only_bundle(tmp_path):
    backend = SnapedaBackend(api_key="k")
    with patch("kicad_mcp.footprints.snapeda._http_get_json",
               return_value=_search_response()), \
         patch("kicad_mcp.footprints.snapeda._http_get_bytes",
               return_value=_make_kicad_zip(with_sym=True, with_mod=False)):
        art = backend.fetch(FootprintQuery("LM358"), tmp_path)
    # mod-less bundle: ok=True (symbol present) with a symbol-only note.
    assert art.ok is True
    assert art.symbol_path is not None and art.kicad_mod_path is None
    assert "symbol-only" in (art.reason or "")

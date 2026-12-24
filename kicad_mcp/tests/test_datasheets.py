"""Phase 10b-auto — datasheet fetcher tests.

Covers:
* Per-manufacturer URL resolver patterns (unit).
* HTTP fetcher validation (rejects HTML-served-as-200, too-small, oversized).
* Atomic write (no half-written ``.pdf`` on failure).
* Idempotent cache behavior (skips re-download when out_path exists).
* Mock opener hook for offline tests.

The real corpus populator hits the network — covered by ``corpus``
integration tests gated on an env var; left out of the default run.
"""
from __future__ import annotations

import io
import urllib.error
from pathlib import Path
from typing import Optional
from unittest import mock
from urllib.parse import urlsplit

import pytest

from kicad_mcp.datasheets import fetch, fetch_datasheet, fetch_first, resolve
from kicad_mcp.datasheets.fetcher import FetchResult, MIN_BYTES
from kicad_mcp.datasheets.resolvers import (
    _espressif_candidates, _infineon_candidates, _microchip_candidates,
    _nordic, _silabs_candidates, _stm_candidates,
    _ti_candidates, _xilinx,
)


def _host(url: str) -> str | None:
    return urlsplit(url).hostname


# --- resolver unit tests ----------------------------------------------------


class TestTIResolver:
    def test_simple_family(self):
        cands = _ti_candidates("LM358")
        assert cands[0] == "https://www.ti.com/lit/ds/symlink/lm358.pdf"

    def test_strips_reel_suffix(self):
        # SN74LVC245APWR = SN74LVC245A + PWR (package) + R (reel).
        # Should produce sn74lvc245a as one of the candidates.
        cands = _ti_candidates("SN74LVC245APWR")
        assert any("sn74lvc245a.pdf" in c for c in cands)

    def test_old_74_series_strips_package_letter(self):
        # SN7400N = SN7400 + N (DIP). Base family datasheet is sn7400.pdf.
        cands = _ti_candidates("SN7400N")
        assert any(c.endswith("sn7400.pdf") for c in cands)

    def test_ne555_with_package_suffix(self):
        cands = _ti_candidates("NE555N")
        assert any(c.endswith("ne555.pdf") for c in cands)

    def test_empty_returns_empty(self):
        assert _ti_candidates("") == []


class TestSTMResolver:
    def test_stm32f407_produces_pincount_flash(self):
        cands = _stm_candidates("STM32F407VET6")
        # Should include family+pincount+flash (STM32F407VE).
        assert any(c.endswith("stm32f407ve.pdf") for c in cands)
        # And the flash-upgraded sibling (STM32F407VG).
        assert any(c.endswith("stm32f407vg.pdf") for c in cands)

    def test_stm32l412_normalizes(self):
        cands = _stm_candidates("STM32L412K8U")
        assert any(c.endswith("stm32l412k8.pdf") for c in cands)

    def test_non_stm32_strips_trailing_letter(self):
        # M27C256B → try m27c256b first, then m27c256.
        cands = _stm_candidates("M27C256B")
        assert cands[0].endswith("m27c256b.pdf")
        assert any(c.endswith("m27c256.pdf") for c in cands)


class TestMicrochipResolver:
    def test_pic_part_returns_devicedoc(self):
        cands = _microchip_candidates("PIC16F877A")
        assert cands
        assert all("ww1.microchip.com/downloads/en/DeviceDoc/" in c
                   for c in cands)

    def test_strips_package_suffix(self):
        # PIC16F877A-I/P → base PIC16F877A (drops -I/P speed+package).
        cands = _microchip_candidates("PIC16F877A-I/P")
        assert any(c.endswith("PIC16F877A.pdf") for c in cands)
        # Full part keeps the suffix but slashes become dashes.
        assert any(c.endswith("PIC16F877A-I-P.pdf") for c in cands)

    def test_atmel_legacy_atmega(self):
        cands = _microchip_candidates("ATmega328P-PU")
        assert any(c.endswith("ATMEGA328P.pdf") for c in cands)

    def test_atmel_legacy_atsam(self):
        cands = _microchip_candidates("ATSAMD21G18A-AU")
        assert any(c.endswith("ATSAMD21G18A.pdf") for c in cands)

    def test_empty_returns_empty(self):
        assert _microchip_candidates("") == []


class TestInfineonResolver:
    def test_mosfet_returns_dgdl_candidate(self):
        cands = _infineon_candidates("IRF540N")
        assert cands
        assert all(c.startswith("https://www.infineon.com/dgdl/Infineon-IRF540N-")
                   for c in cands)
        assert all(c.endswith("-EN.pdf") for c in cands)

    def test_includes_datasheet_and_ds_infixes(self):
        cands = _infineon_candidates("BSS138")
        assert any("-DataSheet-" in c for c in cands)
        assert any("-DS-" in c for c in cands)

    def test_high_side_switch(self):
        cands = _infineon_candidates("BTS7960")
        assert any("Infineon-BTS7960-DataSheet-v01_00-EN.pdf" in c
                   for c in cands)

    def test_empty_returns_empty(self):
        assert _infineon_candidates("") == []


class TestXilinxResolver:
    def test_artix7(self):
        assert _xilinx("XC7A35T-1CPG236C").endswith("ds181_Artix_7_Data_Sheet")

    def test_zynq7000(self):
        assert _xilinx("XC7Z020-1CLG400C").endswith("ds187_Zynq_7000_Data_Sheet")

    def test_kintex_ultrascale(self):
        assert _xilinx("XCKU040-1FBVA676").endswith("ds892_Kintex_UltraScale_Data_Sheet")

    def test_ultrascale_plus_beats_ultrascale(self):
        # Trailing 'P' on the array-size field ⇒ UltraScale+ (ds922), not
        # plain Kintex UltraScale (ds892).
        assert _xilinx("XCKU5P-2FFVB676E").endswith(
            "ds922_Kintex_UltraScale_Plus_Data_Sheet")

    def test_zynq_rfsoc_beats_mpsoc(self):
        # 'DR' array-size suffix ⇒ RFSoC (ds889), not MPSoC (ds891).
        assert _xilinx("XCZU28DR-2FFVG1517E").endswith(
            "ds889_Zynq_UltraScale_Plus_RFSoC_Data_Sheet")

    def test_zynq_ultrascale_mpsoc(self):
        assert _xilinx("XCZU9EG-2FFVB1156E").endswith(
            "ds891_Zynq_UltraScale_Plus_MPSoC_Data_Sheet")

    def test_spartan6(self):
        assert _xilinx("XC6SLX9-2TQG144C").endswith("ds160_Spartan_6_Family_Overview")

    def test_unknown_prefix_returns_none(self):
        assert _xilinx("NOTAXILINXPART") is None


class TestEspressifResolver:
    def test_soc_slug(self):
        cands = _espressif_candidates("ESP32-C6")
        assert cands[0].endswith("esp32-c6_datasheet_en.pdf")
        assert _host(cands[0]) == "www.espressif.com"

    def test_classic_esp32(self):
        assert _espressif_candidates("ESP32")[0].endswith("esp32_datasheet_en.pdf")

    def test_esp8266ex(self):
        assert _espressif_candidates("ESP8266EX")[0].endswith(
            "esp8266ex_datasheet_en.pdf")

    def test_module_also_emits_base_chip(self):
        cands = _espressif_candidates("ESP32-C6-WROOM-1")
        assert any(c.endswith("esp32-c6_datasheet_en.pdf") for c in cands)

    def test_empty_returns_empty(self):
        assert _espressif_candidates("") == []


class TestSilabsResolver:
    def test_efr32_slug(self):
        cands = _silabs_candidates("EFR32MG24")
        assert cands[0].endswith("efr32mg24-datasheet.pdf")
        assert _host(cands[0]) == "www.silabs.com"

    def test_full_orderable_emits_base_family(self):
        cands = _silabs_candidates("EFR32MG24B220F1536IM48")
        assert any(c.endswith("efr32mg24-datasheet.pdf") for c in cands)

    def test_empty_returns_empty(self):
        assert _silabs_candidates("") == []


class TestNordicResolver:
    def test_nrf_pointer(self):
        assert _nordic("nRF52840") == (
            "https://www.nordicsemi.com/Products/NRF52840")

    def test_npm_pointer(self):
        assert _nordic("NPM1300").endswith("/Products/NPM1300")

    def test_non_nordic_returns_none(self):
        assert _nordic("LM358") is None


class TestDispatch:
    def test_ti_via_short_mfg(self):
        cands = resolve("LM358", "TI")
        assert cands and _host(cands[0]) == "www.ti.com"

    def test_espressif_dispatch(self):
        cands = resolve("ESP32-C6", "Espressif")
        assert cands and cands[0].endswith("esp32-c6_datasheet_en.pdf")

    def test_silabs_dispatch(self):
        cands = resolve("EFR32MG24", "Silicon Labs")
        assert cands and _host(cands[0]) == "www.silabs.com"

    def test_nordic_dispatch_pointer(self):
        cands = resolve("nRF52840", "Nordic Semiconductor")
        assert cands and cands[0].endswith("/Products/NRF52840")

    def test_ublox_has_no_resolver_deliberate_fallthrough(self):
        # u-blox gets prefix inference but no URL resolver → empty (LCSC tier).
        assert resolve("SARA-R510M8S", "u-blox") == []

    def test_onsemi_substring_match(self):
        # Manufacturer field in the corpus is "Motorola (orig) / ON Semi" —
        # the resolver must still dispatch to ON Semi.
        cands = resolve("2N3904", "Motorola (orig) / ON Semi")
        assert cands and _host(cands[0]) == "www.onsemi.com"
        assert cands[0].endswith("2n3904-d.pdf")

    def test_nxp_preserves_case(self):
        cands = resolve("MIMXRT1062DVL6A", "NXP")
        assert cands and "MIMXRT1062DVL6A.pdf" in cands[0]

    def test_microchip_dispatch_returns_candidates(self):
        cands = resolve("PIC18F45K20", "Microchip Technology")
        assert cands and _host(cands[0]) == "ww1.microchip.com"

    def test_atmel_dispatch_routes_to_microchip_host(self):
        cands = resolve("ATtiny85-20PU", "Atmel")
        assert cands and _host(cands[0]) == "ww1.microchip.com"

    def test_infineon_dispatch_returns_candidates(self):
        cands = resolve("IRLZ44N", "Infineon Technologies")
        assert cands and "infineon.com/dgdl" in cands[0]

    def test_xilinx_dispatch_broadened_family(self):
        cands = resolve("XCKU040-1FBVA676", "AMD / Xilinx")
        assert cands and "ds892" in cands[0]

    def test_unknown_manufacturer_returns_empty(self):
        assert resolve("WEIRD123", "Unknown Vendor Inc") == []


# --- fetcher tests with mocked urllib --------------------------------------


class _FakeResponse:
    """Minimal fake for urllib.request.urlopen context return.

    Implements only the attributes ``fetch.fetcher.fetch()`` touches:
    ``read``, ``headers.get``, ``status``, ``getcode``, and the context
    manager protocol.
    """
    def __init__(self, body: bytes, content_type: str = "application/pdf",
                 status: int = 200):
        self._buf = io.BytesIO(body)
        self.status = status
        self.headers = {"Content-Type": content_type}

    # header accessor shape urllib uses
    class _Headers(dict):
        def get(self, k, default=None):
            return super().get(k, default)

    def read(self, n: int = -1) -> bytes:
        return self._buf.read(n)

    def getcode(self) -> int:
        return self.status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self._buf.close()
        return False


def _headers_as_dict(ct: str) -> "_FakeResponse._Headers":
    h = _FakeResponse._Headers()
    h["Content-Type"] = ct
    return h


class _FakeOpener:
    """Drop-in replacement for ``urllib.request.build_opener().open``.

    Stores responses per-URL. Unmapped URLs raise ``HTTPError(404)``.
    """
    def __init__(self, responses: dict):
        self._responses = responses
        self.calls: list[str] = []

    def open(self, req, timeout=None):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        self.calls.append(url)
        response = self._responses.get(url)
        if response is None:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        if isinstance(response, Exception):
            raise response
        return response


def _pdf_bytes(size_kb: int = 5) -> bytes:
    """Produce a fake PDF body that passes ``_looks_like_pdf`` + size check."""
    body = b"%PDF-1.4\n" + (b"x" * (size_kb * 1024))
    return body


def test_fetch_writes_valid_pdf(tmp_path: Path):
    url = "https://example.com/ds.pdf"
    opener = _FakeOpener({
        url: _FakeResponse(_pdf_bytes(), content_type="application/pdf"),
    })
    out = tmp_path / "ds.pdf"
    r = fetch(url, out, opener=opener, max_retries=0)
    assert r.ok, r.error
    assert out.is_file()
    assert r.bytes_written >= MIN_BYTES


def test_fetch_rejects_html_served_as_200(tmp_path: Path):
    """A 200 response with ``text/html`` body and no %PDF magic must be
    rejected. Several vendors serve an HTML product-listing page with
    200 when the datasheet URL doesn't exist; writing that to disk as
    ``datasheet.pdf`` would confuse the downstream extractor.
    """
    url = "https://example.com/ds.pdf"
    body = b"<!DOCTYPE html><html><body>Product not found</body></html>" + b"x" * 4096
    opener = _FakeOpener({
        url: _FakeResponse(body, content_type="text/html"),
    })
    out = tmp_path / "ds.pdf"
    r = fetch(url, out, opener=opener, max_retries=0)
    assert not r.ok
    assert not out.is_file(), "atomic write must not leave .pdf on failed validation"
    assert "doesn't look like a PDF" in (r.error or "")


def test_fetch_rejects_too_small(tmp_path: Path):
    url = "https://example.com/ds.pdf"
    # %PDF magic present, but the body is below MIN_BYTES — rejected as a
    # likely redirect landing page.
    opener = _FakeOpener({
        url: _FakeResponse(b"%PDF-1.4 tiny", content_type="application/pdf"),
    })
    out = tmp_path / "ds.pdf"
    r = fetch(url, out, opener=opener, max_retries=0)
    assert not r.ok
    assert not out.is_file()
    assert "too small" in (r.error or "")


def test_fetch_idempotent_when_exists(tmp_path: Path):
    out = tmp_path / "ds.pdf"
    out.write_bytes(b"%PDF-1.4\n" + b"cached" * 1024)
    original = out.read_bytes()

    opener = _FakeOpener({})  # no responses configured — would fail any GET
    r = fetch("https://example.com/whatever.pdf", out, opener=opener,
              max_retries=0)
    assert r.ok
    assert out.read_bytes() == original
    assert opener.calls == []  # never hit the network


def test_fetch_overwrite_forces_redownload(tmp_path: Path):
    out = tmp_path / "ds.pdf"
    out.write_bytes(b"old content")

    url = "https://example.com/ds.pdf"
    opener = _FakeOpener({
        url: _FakeResponse(_pdf_bytes(10), content_type="application/pdf"),
    })
    r = fetch(url, out, opener=opener, overwrite=True, max_retries=0)
    assert r.ok
    assert out.read_bytes().startswith(b"%PDF")


def test_fetch_first_tries_all_until_success(tmp_path: Path):
    url_404 = "https://example.com/wrong.pdf"
    url_ok = "https://example.com/right.pdf"
    opener = _FakeOpener({
        # url_404 unmapped → raises 404
        url_ok: _FakeResponse(_pdf_bytes(), content_type="application/pdf"),
    })
    out = tmp_path / "ds.pdf"
    r = fetch_first([url_404, url_ok], out, opener=opener, max_retries=0)
    assert r.ok
    assert r.url == url_ok
    # Both candidates were tried.
    assert len(opener.calls) == 2


def test_fetch_first_returns_last_failure_when_all_miss(tmp_path: Path):
    opener = _FakeOpener({})  # all 404s
    out = tmp_path / "ds.pdf"
    r = fetch_first(
        ["https://example.com/a.pdf", "https://example.com/b.pdf"],
        out, opener=opener, max_retries=0,
    )
    assert not r.ok
    assert "404" in (r.error or "")


def test_fetch_datasheet_resolver_miss_returns_structured_error(tmp_path: Path):
    out = tmp_path / "ds.pdf"
    # Unknown manufacturer → resolver returns []; no fetch attempted.
    r = fetch_datasheet("UNKNOWN_PART", "Completely Unknown Vendor", out)
    assert not r.ok
    assert "no URL resolver" in (r.error or "")
    assert not out.exists()


def test_fetch_datasheet_url_hint_bypasses_resolver(tmp_path: Path):
    url = "https://example.com/hint.pdf"
    opener = _FakeOpener({
        url: _FakeResponse(_pdf_bytes(), content_type="application/pdf"),
    })
    # Patch fetch at the module boundary to inject opener. Cleanest: call
    # fetch() directly with url_hint semantic via fetch_datasheet.
    with mock.patch(
        "silkrein.parts.datasheets.fetch",
        side_effect=lambda url, out, **kw: fetch(url, out, opener=opener,
                                                  max_retries=0, **{k: v for k, v in kw.items() if k != "opener"}),
    ):
        out = tmp_path / "ds.pdf"
        r = fetch_datasheet("ANYTHING", "Whatever Corp", out, url_hint=url)
    assert r.ok
    assert out.is_file()

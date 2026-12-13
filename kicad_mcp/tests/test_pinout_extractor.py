"""Tests for kicad_mcp.extraction.pinout_extractor.

Mirrors the test_extraction.py discipline: a fake Anthropic client returns
deterministic fixture PinoutExtractions so the whole call shape (system
prompt cache, structured-output parsing, error handling) exercises without
hitting the network or requiring ANTHROPIC_API_KEY.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

import pytest

pytest.importorskip("pypdf")  # optional dep — skip module cleanly if absent
from pypdf import PdfWriter

from kicad_mcp.extraction import (
    Pin, PinoutExtraction, PinoutExtractionResult, extract_pinout_table,
)


# --- fake Anthropic client (parallel to FakeAnthropic in test_extraction.py) -


@dataclass
class _FakeUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: Optional[int] = None
    cache_creation_input_tokens: Optional[int] = None


@dataclass
class _FakeParsedResponse:
    parsed_output: Optional[PinoutExtraction]
    usage: _FakeUsage


Resolver = Callable[[bytes, str], Optional[PinoutExtraction]]


class _FakeMessages:
    """Stub for ``client.messages``. Routes parse() calls through ``resolver``
    so each test can return a deterministic PinoutExtraction (or None) for
    its input PDF + prompt."""

    def __init__(self, resolver: Resolver, simulate_cache: bool = True):
        self._resolver = resolver
        self._call_count = 0
        self._simulate_cache = simulate_cache
        self.last_call: dict[str, Any] = {}

    def parse(
        self, *,
        model: str, max_tokens: int, system: Any, messages: list,
        output_format: Any, **kwargs,
    ) -> _FakeParsedResponse:
        # Save the inputs the test wants to inspect (cache settings, prompt
        # shape, etc.).
        self.last_call = {
            "model": model, "max_tokens": max_tokens,
            "system": system, "messages": messages,
            "output_format": output_format, "kwargs": kwargs,
        }
        content = messages[0]["content"]
        pdf_b64 = next(
            b["source"]["data"] for b in content if b["type"] == "document"
        )
        pdf_bytes = base64.standard_b64decode(pdf_b64)
        prompt_text = next(
            b["text"] for b in content if b["type"] == "text"
        )
        parsed = self._resolver(pdf_bytes, prompt_text)

        self._call_count += 1
        if self._simulate_cache and self._call_count > 1:
            usage = _FakeUsage(
                input_tokens=1500, output_tokens=800,
                cache_read_input_tokens=2200,
                cache_creation_input_tokens=0,
            )
        else:
            usage = _FakeUsage(
                input_tokens=1500, output_tokens=800,
                cache_read_input_tokens=0,
                cache_creation_input_tokens=2200,
            )
        return _FakeParsedResponse(parsed_output=parsed, usage=usage)


class _FakeAnthropic:
    """Drop-in replacement for anthropic.Anthropic."""
    def __init__(self, resolver: Resolver, simulate_cache: bool = True):
        self.messages = _FakeMessages(resolver, simulate_cache=simulate_cache)


# --- fixture builders ------------------------------------------------------


def _make_blank_pdf(out: Path, pages: int = 5) -> Path:
    """A minimal valid PDF so the extractor's file-not-found check passes."""
    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(width=400, height=400)
    with out.open("wb") as f:
        w.write(f)
    return out


def _lm358_pinout() -> PinoutExtraction:
    """Tiny fixture: 8-pin op-amp pinout."""
    return PinoutExtraction(
        part_number="LM358",
        package_family="SOIC-8",
        pin_count=8,
        pins=[
            Pin(number="1", name="OUT1", function="analog_io"),
            Pin(number="2", name="IN1-", function="analog_io"),
            Pin(number="3", name="IN1+", function="analog_io"),
            Pin(number="4", name="GND", function="ground"),
            Pin(number="5", name="IN2+", function="analog_io"),
            Pin(number="6", name="IN2-", function="analog_io"),
            Pin(number="7", name="OUT2", function="analog_io"),
            Pin(number="8", name="VCC", function="power_in"),
        ],
        source_pages=[3],
        overall_confidence="high",
    )


def _bga_pinout(rows: list[str] = None, cols: int = 16) -> PinoutExtraction:
    """Larger fixture: synthetic BGA with row × cols balls. Sanity test for
    the "BGAs span many pages" path — confirms the extractor handles
    hundreds of Pin entries without scaling issues."""
    rows = rows or list("ABCDEFGH")
    pins = []
    for r in rows:
        for c in range(1, cols + 1):
            # Simple synthetic signal naming.
            if c == 1:
                name, func = "VCC", "power_in"
            elif c == cols:
                name, func = "GND", "ground"
            else:
                name, func = f"GPIO_{r}{c}", "digital_io"
            pins.append(Pin(number=f"{r}{c}", name=name, function=func))
    return PinoutExtraction(
        part_number="SYNTH-BGA",
        package_family=f"FBGA-{len(rows) * cols}",
        pin_count=len(pins),
        pins=pins,
        source_pages=list(range(45, 55)),
        overall_confidence="high",
    )


# --- happy-path tests -----------------------------------------------------


def test_returns_pinout_on_happy_path(tmp_path: Path):
    pdf = _make_blank_pdf(tmp_path / "lm358.pdf")
    client = _FakeAnthropic(resolver=lambda pdf_bytes, prompt: _lm358_pinout())

    result = extract_pinout_table(pdf, client=client, slice_pdf=False)

    assert result.ok is True
    assert result.error is None
    assert result.extraction is not None
    assert result.extraction.part_number == "LM358"
    assert len(result.extraction.pins) == 8
    # Token bookkeeping is populated.
    assert result.input_tokens > 0
    assert result.output_tokens > 0
    assert result.wall_seconds >= 0


def test_uses_part_number_hint_in_prompt(tmp_path: Path):
    """The part_number_hint should land in the user prompt verbatim so the
    LLM disambiguates between family variants."""
    pdf = _make_blank_pdf(tmp_path / "x.pdf")
    seen_prompts: list[str] = []

    def resolver(pdf_bytes, prompt):
        seen_prompts.append(prompt)
        return _lm358_pinout()

    client = _FakeAnthropic(resolver=resolver)
    extract_pinout_table(
        pdf, client=client, slice_pdf=False, part_number_hint="LM358N",
    )
    assert any("LM358N" in p for p in seen_prompts)


def test_uses_package_hint_in_prompt(tmp_path: Path):
    """The package hint should also land in the prompt."""
    pdf = _make_blank_pdf(tmp_path / "x.pdf")
    seen_prompts: list[str] = []

    def resolver(pdf_bytes, prompt):
        seen_prompts.append(prompt)
        return _lm358_pinout()

    client = _FakeAnthropic(resolver=resolver)
    extract_pinout_table(
        pdf, client=client, slice_pdf=False, package_hint="UFBGA64",
    )
    assert any("UFBGA64" in p for p in seen_prompts)


def test_handles_large_bga_pinout(tmp_path: Path):
    """Sanity: 8×16 BGA = 128 pins. Schema-validates, all pins survive."""
    pdf = _make_blank_pdf(tmp_path / "bga.pdf")
    client = _FakeAnthropic(resolver=lambda pb, p: _bga_pinout())

    result = extract_pinout_table(pdf, client=client, slice_pdf=False)
    assert result.ok is True
    assert len(result.extraction.pins) == 128
    # Designators look like A1 .. H16.
    designators = {p.number for p in result.extraction.pins}
    assert "A1" in designators
    assert "H16" in designators


# --- failure-path tests ----------------------------------------------------


def test_missing_pdf_returns_clean_failure(tmp_path: Path):
    """No anthropic client is constructed if the file doesn't exist."""
    result = extract_pinout_table(tmp_path / "nope.pdf", client=object())
    assert result.ok is False
    assert "PDF not found" in (result.error or "")


def test_resolver_returns_none_is_treated_as_refusal(tmp_path: Path):
    """parsed_output=None means the model refused or returned non-schema
    text — surface as ok=False, don't crash."""
    pdf = _make_blank_pdf(tmp_path / "x.pdf")
    client = _FakeAnthropic(resolver=lambda pb, p: None)

    result = extract_pinout_table(pdf, client=client, slice_pdf=False)
    assert result.ok is False
    assert "parsed_output is None" in (result.error or "")
    # Token counts still recorded — the call did happen.
    assert result.input_tokens > 0


def test_handles_anthropic_api_exception(tmp_path: Path):
    """API errors come back as ok=False, not as raised exceptions."""
    import anthropic
    pdf = _make_blank_pdf(tmp_path / "x.pdf")

    class _FailingMessages:
        def parse(self, **_kw):
            # APIError takes (message, *, request, body) in modern SDKs;
            # fall back to base Exception if the signature changed under us.
            try:
                raise anthropic.APIError(
                    message="server exploded", request=None, body=None,
                )
            except TypeError:
                raise RuntimeError("server exploded") from None

    class _FailingClient:
        messages = _FailingMessages()

    result = extract_pinout_table(pdf, client=_FailingClient(), slice_pdf=False)
    assert result.ok is False
    assert "exploded" in (result.error or "")


# --- prompt-cache + slicing wiring ----------------------------------------


def test_system_prompt_is_cached(tmp_path: Path):
    """The system prompt must be wrapped in a cache_control block so prompt
    caching can hit on multi-call batches. Regression guard."""
    pdf = _make_blank_pdf(tmp_path / "x.pdf")
    client = _FakeAnthropic(resolver=lambda pb, p: _lm358_pinout())

    extract_pinout_table(pdf, client=client, slice_pdf=False)
    sys_blocks = client.messages.last_call["system"]
    assert isinstance(sys_blocks, list)
    assert sys_blocks[0].get("cache_control", {}).get("type") == "ephemeral"


def test_output_format_is_pinout_extraction(tmp_path: Path):
    """messages.parse() must be called with output_format=PinoutExtraction so
    the SDK validates against the right schema."""
    pdf = _make_blank_pdf(tmp_path / "x.pdf")
    client = _FakeAnthropic(resolver=lambda pb, p: _lm358_pinout())

    extract_pinout_table(pdf, client=client, slice_pdf=False)
    assert client.messages.last_call["output_format"] is PinoutExtraction


def test_slicing_picks_pinout_pages_when_outline_has_match(tmp_path: Path):
    """When the PDF has a 'Pin Description' bookmark, the sliced bytes
    should be smaller than the original AND sliced_pages reflect the
    outline-tier match."""
    w = PdfWriter()
    for _ in range(20):
        w.add_blank_page(width=400, height=400)
    w.add_outline_item("Pin Description", 5)
    w.add_outline_item("End", 8)
    pdf_path = tmp_path / "with-outline.pdf"
    with pdf_path.open("wb") as f:
        w.write(f)
    original_size = pdf_path.stat().st_size

    received_pdf: dict[str, bytes] = {}
    def resolver(pdf_bytes, prompt):
        received_pdf["bytes"] = pdf_bytes
        return _lm358_pinout()

    client = _FakeAnthropic(resolver=resolver)
    result = extract_pinout_table(pdf_path, client=client, slice_pdf=True)

    assert result.ok is True
    assert result.sliced_pages == [6, 7, 8]  # 1-indexed display
    assert len(received_pdf["bytes"]) < original_size


def test_no_slice_sends_full_pdf(tmp_path: Path):
    """slice_pdf=False should ship the original PDF bytes unchanged."""
    pdf = _make_blank_pdf(tmp_path / "x.pdf", pages=10)
    original = pdf.read_bytes()
    received: dict[str, bytes] = {}

    def resolver(pdf_bytes, prompt):
        received["bytes"] = pdf_bytes
        return _lm358_pinout()

    client = _FakeAnthropic(resolver=resolver)
    result = extract_pinout_table(pdf, client=client, slice_pdf=False)
    assert result.ok is True
    assert result.sliced_pages is None
    assert received["bytes"] == original


def test_slicing_falls_back_to_naive_when_heuristics_miss(tmp_path: Path):
    """No outline + no extractable text → page_finder returns None → caller
    falls back to slice_datasheet's naive front+back."""
    pdf = _make_blank_pdf(tmp_path / "blank.pdf", pages=30)
    received: dict[str, bytes] = {}

    def resolver(pdf_bytes, prompt):
        received["bytes"] = pdf_bytes
        return _lm358_pinout()

    client = _FakeAnthropic(resolver=resolver)
    result = extract_pinout_table(pdf, client=client, slice_pdf=True)
    assert result.ok is True
    assert result.sliced_pages is None  # heuristics didn't hit
    # Naive slice = 5 front + 12 back = 17 pages out of 30 — bytes are smaller.
    assert len(received["bytes"]) < pdf.stat().st_size


# --- result.to_dict round-trip --------------------------------------------


def test_to_dict_serializes_extraction(tmp_path: Path):
    """The result's JSON dump should include the extraction in a form that
    PinoutExtraction.model_validate can re-ingest."""
    pdf = _make_blank_pdf(tmp_path / "x.pdf")
    client = _FakeAnthropic(resolver=lambda pb, p: _lm358_pinout())

    result = extract_pinout_table(pdf, client=client, slice_pdf=False)
    d = result.to_dict()
    assert d["ok"] is True
    re_parsed = PinoutExtraction.model_validate(d["extraction"])
    assert re_parsed.part_number == "LM358"
    assert len(re_parsed.pins) == 8


def test_to_dict_omits_extraction_on_failure(tmp_path: Path):
    pdf = _make_blank_pdf(tmp_path / "x.pdf")
    client = _FakeAnthropic(resolver=lambda pb, p: None)

    result = extract_pinout_table(pdf, client=client, slice_pdf=False)
    d = result.to_dict()
    assert d["ok"] is False
    assert "extraction" not in d
    assert d["error"]

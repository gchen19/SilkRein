"""Tests for kicad_mcp.extraction.circuit_extractor (Phase 11a).

Mirrors test_pinout_extractor.py: a fake Anthropic client returns
deterministic fixture CircuitExtractions so the whole call shape (system
prompt cache, structured-output parsing, slicing, error handling) exercises
without hitting the network or requiring ANTHROPIC_API_KEY.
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
    CircuitExtraction, CircuitExtractionResult, CircuitNode,
    ExtractedNet, ExtractedPart, extract_circuit,
)


# --- fake Anthropic client (parallel to test_pinout_extractor.py) ----------


@dataclass
class _FakeUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: Optional[int] = None
    cache_creation_input_tokens: Optional[int] = None


@dataclass
class _FakeParsedResponse:
    parsed_output: Optional[CircuitExtraction]
    usage: _FakeUsage


Resolver = Callable[[bytes, str], Optional[CircuitExtraction]]


class _FakeMessages:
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
        prompt_text = next(b["text"] for b in content if b["type"] == "text")
        parsed = self._resolver(pdf_bytes, prompt_text)

        self._call_count += 1
        if self._simulate_cache and self._call_count > 1:
            usage = _FakeUsage(
                input_tokens=1500, output_tokens=800,
                cache_read_input_tokens=2200, cache_creation_input_tokens=0,
            )
        else:
            usage = _FakeUsage(
                input_tokens=1500, output_tokens=800,
                cache_read_input_tokens=0, cache_creation_input_tokens=2200,
            )
        return _FakeParsedResponse(parsed_output=parsed, usage=usage)


class _FakeAnthropic:
    def __init__(self, resolver: Resolver, simulate_cache: bool = True):
        self.messages = _FakeMessages(resolver, simulate_cache=simulate_cache)


# --- fixture builders ------------------------------------------------------


def _make_blank_pdf(out: Path, pages: int = 5) -> Path:
    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(width=400, height=400)
    with out.open("wb") as f:
        w.write(f)
    return out


def _boost_circuit() -> CircuitExtraction:
    """A small boost regulator, modeled on the MT3608 ground truth."""
    return CircuitExtraction(
        part_number="MT3608",
        topology="boost",
        primary_part="U1",
        parts=[
            ExtractedPart(ref="U1", type="MT3608", role="regulator"),
            ExtractedPart(ref="L1", type="inductor", role="boost_inductor", value="4.7uH"),
            ExtractedPart(ref="C1", type="capacitor", role="input_decoupling", value="22uF"),
            ExtractedPart(ref="D1", type="diode", role="boost_rectifier", value="Schottky"),
            ExtractedPart(ref="C2", type="capacitor", role="output_decoupling", value="22uF"),
            ExtractedPart(ref="R1", type="resistor", role="feedback_top",
                          value="190k", value_is_design_dependent=True),
            ExtractedPart(ref="R2", type="resistor", role="feedback_bottom",
                          value="10k", value_is_design_dependent=True),
        ],
        nets=[
            ExtractedNet(name="VIN", nodes=[
                CircuitNode(ref="U1", pin="IN"), CircuitNode(ref="U1", pin="EN"),
                CircuitNode(ref="C1", pin="1"), CircuitNode(ref="L1", pin="1"),
            ]),
            ExtractedNet(name="SW", nodes=[
                CircuitNode(ref="U1", pin="SW"), CircuitNode(ref="L1", pin="2"),
                CircuitNode(ref="D1", pin="A"),
            ]),
            ExtractedNet(name="VOUT", nodes=[
                CircuitNode(ref="D1", pin="K"), CircuitNode(ref="C2", pin="1"),
                CircuitNode(ref="R1", pin="1"),
            ]),
            ExtractedNet(name="FB", nodes=[
                CircuitNode(ref="U1", pin="FB"), CircuitNode(ref="R1", pin="2"),
                CircuitNode(ref="R2", pin="1"),
            ]),
            ExtractedNet(name="GND", nodes=[
                CircuitNode(ref="U1", pin="GND"), CircuitNode(ref="C1", pin="2"),
                CircuitNode(ref="C2", pin="2"), CircuitNode(ref="R2", pin="2"),
            ]),
        ],
        io_ports=["VIN", "VOUT", "GND"],
        source_pages=[1, 6],
        overall_confidence="high",
    )


# --- happy-path tests ------------------------------------------------------


def test_returns_circuit_on_happy_path(tmp_path: Path):
    pdf = _make_blank_pdf(tmp_path / "mt3608.pdf")
    client = _FakeAnthropic(resolver=lambda b, p: _boost_circuit())

    result = extract_circuit(pdf, "MT3608", client=client, slice_pdf=False)

    assert result.ok is True
    assert result.error is None
    assert result.extraction is not None
    assert result.extraction.part_number == "MT3608"
    assert result.extraction.topology == "boost"
    assert len(result.extraction.parts) == 7
    assert len(result.extraction.nets) == 5
    assert result.input_tokens > 0
    assert result.output_tokens > 0
    assert result.wall_seconds >= 0


def test_recommended_and_design_dependent_values():
    c = _boost_circuit()
    rv = c.recommended_values()
    assert rv["L1"] == "4.7uH"
    assert rv["C1"] == "22uF"
    assert rv["R1"] == "190k"
    # U1 has no value -> excluded from the map.
    assert "U1" not in rv
    # The two FB resistors are flagged design-dependent.
    assert set(c.design_dependent_values()) == {"R1", "R2"}


def test_to_spec_dict_shape():
    """to_spec_dict() emits the ground-truth / pre-resolution Phase-4a shape:
    nodes are [ref, pin] pairs with IC pins still labeled by NAME."""
    spec = _boost_circuit().to_spec_dict()
    assert spec["part_number"] == "MT3608"
    assert spec["primary_part"] == "U1"
    assert spec["draft"] is True
    assert spec["draft_notice"] == "agent draft, review before fab"
    # Nets carry [ref, pin] arrays, not objects.
    vin = next(n for n in spec["nets"] if n["name"] == "VIN")
    assert ["U1", "IN"] in vin["nodes"]
    assert ["L1", "1"] in vin["nodes"]
    assert spec["recommended_values"]["L1"] == "4.7uH"
    assert set(spec["design_dependent_values"]) == {"R1", "R2"}
    assert spec["io_ports"] == ["VIN", "VOUT", "GND"]


def test_to_dict_includes_spec(tmp_path: Path):
    pdf = _make_blank_pdf(tmp_path / "x.pdf")
    client = _FakeAnthropic(resolver=lambda b, p: _boost_circuit())
    d = extract_circuit(pdf, "MT3608", client=client, slice_pdf=False).to_dict()
    assert d["ok"] is True
    assert "extraction" in d
    assert "spec" in d
    assert d["spec"]["draft"] is True


# --- prompt / hint plumbing ------------------------------------------------


def test_part_number_lands_in_prompt(tmp_path: Path):
    pdf = _make_blank_pdf(tmp_path / "x.pdf")
    seen: list[str] = []
    client = _FakeAnthropic(resolver=lambda b, p: (seen.append(p), _boost_circuit())[1])
    extract_circuit(pdf, "TPS61235P", client=client, slice_pdf=False)
    assert any("TPS61235P" in p for p in seen)


def test_application_hint_lands_in_prompt(tmp_path: Path):
    pdf = _make_blank_pdf(tmp_path / "x.pdf")
    seen: list[str] = []
    client = _FakeAnthropic(resolver=lambda b, p: (seen.append(p), _boost_circuit())[1])
    extract_circuit(pdf, "LM2662", client=client, slice_pdf=False,
                    application_hint="voltage inverter")
    assert any("voltage inverter" in p for p in seen)


def test_package_hint_lands_in_prompt(tmp_path: Path):
    pdf = _make_blank_pdf(tmp_path / "x.pdf")
    seen: list[str] = []
    client = _FakeAnthropic(resolver=lambda b, p: (seen.append(p), _boost_circuit())[1])
    extract_circuit(pdf, "TPS62840", client=client, slice_pdf=False,
                    package_hint="SON-8")
    assert any("SON-8" in p for p in seen)


def test_application_variant_backfilled_from_hint(tmp_path: Path):
    """When the model leaves application_variant blank but the caller passed
    a hint, the extractor backfills it."""
    pdf = _make_blank_pdf(tmp_path / "x.pdf")
    # Fixture leaves application_variant=None.
    client = _FakeAnthropic(resolver=lambda b, p: _boost_circuit())
    result = extract_circuit(pdf, "LM2662", client=client, slice_pdf=False,
                             application_hint="voltage inverter")
    assert result.extraction.application_variant == "voltage inverter"


def test_model_set_variant_not_overwritten(tmp_path: Path):
    def resolver(b, p):
        c = _boost_circuit()
        c.application_variant = "doubler"
        return c
    pdf = _make_blank_pdf(tmp_path / "x.pdf")
    client = _FakeAnthropic(resolver=resolver)
    result = extract_circuit(pdf, "LM2662", client=client, slice_pdf=False,
                             application_hint="voltage inverter")
    assert result.extraction.application_variant == "doubler"


# --- prompt caching --------------------------------------------------------


def test_system_prompt_is_cached(tmp_path: Path):
    pdf = _make_blank_pdf(tmp_path / "x.pdf")
    client = _FakeAnthropic(resolver=lambda b, p: _boost_circuit())
    extract_circuit(pdf, "MT3608", client=client, slice_pdf=False)
    system = client.messages.last_call["system"]
    assert system[0]["cache_control"] == {"type": "ephemeral"}
    assert client.messages.last_call["output_format"] is CircuitExtraction


# --- slicing ---------------------------------------------------------------


def test_slice_pdf_false_sends_full_bytes(tmp_path: Path):
    pdf = _make_blank_pdf(tmp_path / "x.pdf", pages=5)
    full = pdf.read_bytes()
    captured: dict = {}
    def resolver(pdf_bytes, prompt):
        captured["bytes"] = pdf_bytes
        return _boost_circuit()
    client = _FakeAnthropic(resolver=resolver)
    result = extract_circuit(pdf, "MT3608", client=client, slice_pdf=False)
    assert captured["bytes"] == full
    assert result.sliced_pages is None


def test_slice_pdf_true_uses_front_page(tmp_path: Path):
    """With slicing on, find_application_pages unions the front page, so a
    blank PDF (no outline, no markers) slices to page 1 only."""
    pdf = _make_blank_pdf(tmp_path / "x.pdf", pages=8)
    client = _FakeAnthropic(resolver=lambda b, p: _boost_circuit())
    result = extract_circuit(pdf, "MT3608", client=client, slice_pdf=True)
    assert result.ok is True
    assert result.sliced_pages == [1]  # 1-indexed front page


# --- error handling --------------------------------------------------------


def test_missing_pdf_returns_structured_error(tmp_path: Path):
    result = extract_circuit(tmp_path / "nope.pdf", "X",
                             client=_FakeAnthropic(resolver=lambda b, p: None))
    assert result.ok is False
    assert "not found" in result.error.lower()
    assert result.extraction is None


def test_parsed_none_returns_not_ok(tmp_path: Path):
    """Model refusal / non-schema output -> parsed_output None -> ok=False."""
    pdf = _make_blank_pdf(tmp_path / "x.pdf")
    client = _FakeAnthropic(resolver=lambda b, p: None)
    result = extract_circuit(pdf, "X", client=client, slice_pdf=False)
    assert result.ok is False
    assert result.extraction is None
    assert "parsed_output is None" in result.error


def test_unexpected_exception_is_caught(tmp_path: Path):
    pdf = _make_blank_pdf(tmp_path / "x.pdf")
    def boom(b, p):
        raise RuntimeError("kaboom")
    client = _FakeAnthropic(resolver=boom)
    result = extract_circuit(pdf, "X", client=client, slice_pdf=False)
    assert result.ok is False
    assert "kaboom" in result.error

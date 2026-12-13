"""Phase 10b extractor tests.

Covers the extractor pipeline without hitting the real Claude API — the
mock client returns deterministic fixture extractions keyed on the part
number passed in the user prompt. This lets the whole bench flow (pydantic
validation → scoring → report rendering) run offline in CI.

A real extraction bench (against the live API) is intentionally NOT in this
file — it requires ``ANTHROPIC_API_KEY`` and would spend money per run.
Live-API tests live behind an env-var gate in a separate module when added.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Optional

import pytest

from kicad_mcp.extraction import (
    BallGrid, BenchmarkResult, BodyDimensions, ExposedPad,
    FootprintExtraction, Pad, Pin,
    extract_footprint_dims, render_json, render_markdown,
    run_benchmark, write_reports,
)


# --- fake Anthropic client --------------------------------------------------


@dataclass
class FakeUsage:
    """Duck-typed stand-in for ``anthropic.types.Usage`` — only the fields the
    extractor reads."""
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: Optional[int] = None
    cache_creation_input_tokens: Optional[int] = None


@dataclass
class FakeParsedResponse:
    """Duck-typed stand-in for ``anthropic.ParsedMessage`` — only what the
    extractor reads (``parsed_output`` + ``usage``)."""
    parsed_output: Optional[FootprintExtraction]
    usage: FakeUsage


Resolver = Callable[[bytes, str], Optional[FootprintExtraction]]


class FakeMessages:
    """Stub for ``client.messages``. ``parse()`` matches the real SDK's
    keyword signature enough to let the extractor call it unchanged."""

    def __init__(self, resolver: Resolver, simulate_cache: bool = True):
        self._resolver = resolver
        self._call_count = 0
        self._simulate_cache = simulate_cache

    def parse(
        self, *,
        model: str, max_tokens: int, system: Any, messages: list, **kwargs,
    ) -> FakeParsedResponse:
        """Route to the resolver. Simulates prompt caching: first call within
        a batch pays full system-prompt cost; subsequent calls report a
        cache read. Lets the benchmark surface realistic token totals."""
        # Extract the PDF bytes and user prompt text from the message shape.
        content = messages[0]["content"]
        pdf_b64 = next(
            b["source"]["data"] for b in content if b["type"] == "document"
        )
        import base64
        pdf_bytes = base64.standard_b64decode(pdf_b64)
        prompt_text = next(
            b["text"] for b in content if b["type"] == "text"
        )

        parsed = self._resolver(pdf_bytes, prompt_text)

        # Rough token bookkeeping. System prompt ~1500 tokens, PDF ~2000
        # tokens, output ~500 tokens — close enough to produce a realistic
        # report without needing exact parity with the real tokenizer.
        self._call_count += 1
        if self._simulate_cache and self._call_count > 1:
            usage = FakeUsage(
                input_tokens=2000,   # PDF + user prompt, uncached
                output_tokens=500,
                cache_read_input_tokens=1500,
                cache_creation_input_tokens=0,
            )
        else:
            usage = FakeUsage(
                input_tokens=2000,
                output_tokens=500,
                cache_read_input_tokens=0,
                cache_creation_input_tokens=1500,
            )
        return FakeParsedResponse(parsed_output=parsed, usage=usage)


class FakeAnthropic:
    """Drop-in replacement for ``anthropic.Anthropic`` for tests.

    Construct with a ``resolver`` — a function mapping ``(pdf_bytes, prompt_text)``
    to a :class:`FootprintExtraction` (or ``None`` to simulate a refusal).
    """

    def __init__(self, resolver: Resolver, simulate_cache: bool = True):
        self.messages = FakeMessages(resolver, simulate_cache=simulate_cache)


# --- resolver helpers -------------------------------------------------------


def make_resolver(fixture_map: dict[str, FootprintExtraction]) -> Resolver:
    """Resolver that matches by part-number hint embedded in the user prompt.

    Matches the hint extracted by the real extractor's ``part_number_hint``
    parameter — the prompt line is ``"The part we want is: <PN>."`` so we
    grep for that pattern.
    """
    def resolve(_pdf: bytes, prompt: str) -> Optional[FootprintExtraction]:
        m = re.search(r"The part we want is:\s+(\S+?)\.", prompt)
        if m is None:
            return None
        key = m.group(1)
        return fixture_map.get(key)
    return resolve


# --- sample fixture extractions --------------------------------------------
#
# Hand-crafted "what a perfect extractor would return" values for the 5
# committed PDFs. Real numbers from the corresponding datasheets' recommended
# land-pattern tables where I could verify; plausible IPC-7351 density-B
# defaults otherwise. These drive the sample-report smoke test and demo what
# the extractor output shape looks like when the API is live.

SAMPLE_FIXTURES: dict[str, FootprintExtraction] = {
    "LM358": FootprintExtraction(
        part_number="LM358", package_family="SOIC-8", pin_count=8,
        body_mm=BodyDimensions(width=3.9, length=4.9, height=1.75),
        pitch_mm=1.27,
        pads=[
            Pad(number=str(i + 1),
                position_mm=[-2.7 if i < 4 else 2.7,
                             (i if i < 4 else 7 - i) * 1.27 - 1.905],
                size_mm=[1.55, 0.6], shape="roundrect")
            for i in range(8)
        ],
        pins=[
            Pin(number="1", name="OUTA", function="analog_io"),
            Pin(number="2", name="INA-", function="analog_io"),
            Pin(number="3", name="INA+", function="analog_io"),
            Pin(number="4", name="VCC-", function="ground"),
            Pin(number="5", name="INB+", function="analog_io"),
            Pin(number="6", name="INB-", function="analog_io"),
            Pin(number="7", name="OUTB", function="analog_io"),
            Pin(number="8", name="VCC+", function="power_in"),
        ],
        source_page=3, overall_confidence="high",
    ),
    "NE555N": FootprintExtraction(
        part_number="NE555", package_family="DIP-8", pin_count=8,
        body_mm=BodyDimensions(width=7.62, length=9.81, height=3.3),
        pitch_mm=2.54,
        pads=[
            Pad(number=str(i + 1),
                position_mm=[-3.81 if i < 4 else 3.81,
                             (i if i < 4 else 7 - i) * 2.54 - 3.81],
                size_mm=[1.6, 1.6], shape="circle", drill_mm=0.8)
            for i in range(8)
        ],
        pins=[
            Pin(number="1", name="GND", function="ground"),
            Pin(number="2", name="TRIG", function="analog_io"),
            Pin(number="3", name="OUT", function="digital_io"),
            Pin(number="4", name="RESET", function="reset"),
            Pin(number="5", name="CTRL", function="analog_io"),
            Pin(number="6", name="THRES", function="analog_io"),
            Pin(number="7", name="DISCH", function="analog_io"),
            Pin(number="8", name="VCC", function="power_in"),
        ],
        source_page=1, overall_confidence="high",
    ),
    "SN7400N": FootprintExtraction(
        part_number="SN7400", package_family="DIP-14", pin_count=14,
        body_mm=BodyDimensions(width=6.35, length=19.3, height=3.3),
        pitch_mm=2.54,
        pads=[
            Pad(number=str(i + 1),
                position_mm=[-3.81 if i < 7 else 3.81,
                             (i if i < 7 else 13 - i) * 2.54 - 7.62],
                size_mm=[1.6, 1.6], shape="circle", drill_mm=0.8)
            for i in range(14)
        ],
        pins=[
            Pin(number=str(p), name=name, function=fn)
            for p, name, fn in [
                (1, "1A", "digital_io"), (2, "1B", "digital_io"),
                (3, "1Y", "digital_io"), (4, "2A", "digital_io"),
                (5, "2B", "digital_io"), (6, "2Y", "digital_io"),
                (7, "GND", "ground"),    (8, "3Y", "digital_io"),
                (9, "3A", "digital_io"), (10, "3B", "digital_io"),
                (11, "4Y", "digital_io"),(12, "4A", "digital_io"),
                (13, "4B", "digital_io"),(14, "VCC", "power_in"),
            ]
        ],
        source_page=2, overall_confidence="high",
    ),
    "2N3904": FootprintExtraction(
        part_number="2N3904", package_family="TO-92", pin_count=3,
        body_mm=BodyDimensions(width=4.52, length=5.2, height=5.33),
        pitch_mm=1.27,
        pads=[
            Pad(number="1", position_mm=[-1.27, 0.0], size_mm=[1.6, 1.6],
                shape="circle", drill_mm=0.8),
            Pad(number="2", position_mm=[0.0, 0.0], size_mm=[1.6, 1.6],
                shape="circle", drill_mm=0.8),
            Pad(number="3", position_mm=[1.27, 0.0], size_mm=[1.6, 1.6],
                shape="circle", drill_mm=0.8),
        ],
        pins=[
            Pin(number="1", name="E", function="analog_io"),
            Pin(number="2", name="B", function="analog_io"),
            Pin(number="3", name="C", function="analog_io"),
        ],
        source_page=5, overall_confidence="high",
    ),
    "SN74LVC245APWR": FootprintExtraction(
        part_number="SN74LVC245A", package_family="TSSOP-20", pin_count=20,
        body_mm=BodyDimensions(width=4.4, length=6.5, height=1.2),
        pitch_mm=0.65,
        pads=[
            Pad(number=str(i + 1),
                position_mm=[-2.85 if i < 10 else 2.85,
                             (i if i < 10 else 19 - i) * 0.65 - 2.925],
                size_mm=[1.5, 0.4], shape="roundrect")
            for i in range(20)
        ],
        pins=[
            Pin(number="1", name="DIR", function="digital_io"),
            *[Pin(number=str(i), name=f"A{i-1}", function="digital_io")
              for i in range(2, 10)],
            Pin(number="10", name="GND", function="ground"),
            *[Pin(number=str(i), name=f"B{18-i}", function="digital_io")
              for i in range(11, 19)],
            Pin(number="19", name="OE", function="enable"),
            Pin(number="20", name="VCC", function="power_in"),
        ],
        source_page=4, overall_confidence="high",
    ),
}


# --- unit tests -------------------------------------------------------------


def test_schema_roundtrip():
    """Pydantic model serializes + deserializes cleanly."""
    m = SAMPLE_FIXTURES["LM358"]
    payload = m.model_dump_json()
    m2 = FootprintExtraction.model_validate_json(payload)
    assert m == m2


def test_extract_uses_injected_client(tmp_path: Path):
    """The ``client`` hook wires through to ``extract_footprint_dims`` without
    reaching for the real Anthropic client. Important so tests can't leak
    API calls when a real key is set in the environment."""
    pdf = tmp_path / "fake.pdf"
    pdf.write_bytes(b"%PDF-1.4\n" + b"x" * 4096)  # PDF magic + filler

    resolver = make_resolver({"LM358": SAMPLE_FIXTURES["LM358"]})
    client = FakeAnthropic(resolver)
    result = extract_footprint_dims(
        pdf, client=client, part_number_hint="LM358",
    )
    assert result.ok
    assert result.extraction is not None
    assert result.extraction.part_number == "LM358"
    assert result.input_tokens == 2000
    assert result.cache_creation_tokens == 1500
    assert result.cache_read_tokens == 0


def test_extract_pdf_missing_returns_structured_error(tmp_path: Path):
    result = extract_footprint_dims(tmp_path / "nope.pdf")
    assert not result.ok
    assert "PDF not found" in (result.error or "")


def test_extract_resolver_miss_surfaces_as_none(tmp_path: Path):
    """When the mock returns None (simulating refusal), result.ok is False with
    a structured error — not an exception."""
    pdf = tmp_path / "fake.pdf"
    pdf.write_bytes(b"%PDF-1.4\n" + b"x" * 4096)
    client = FakeAnthropic(make_resolver({}))
    result = extract_footprint_dims(pdf, client=client, part_number_hint="MYSTERY")
    assert not result.ok
    assert "parsed_output is None" in (result.error or "")


def test_cache_simulation_drops_input_after_first_call():
    """Second call in a FakeAnthropic batch reports cache_read, not cache_creation.
    Confirms the mock behaves like the real SDK so token totals in the
    report look plausible."""
    client = FakeAnthropic(
        make_resolver(SAMPLE_FIXTURES), simulate_cache=True,
    )
    r1 = client.messages.parse(
        model="m", max_tokens=100,
        system=[{"type": "text", "text": "sys"}],
        messages=[{"role": "user", "content": [
            {"type": "document", "source": {"type": "base64",
                                            "media_type": "application/pdf",
                                            "data": "JVBERi0="}},
            {"type": "text", "text": "The part we want is: LM358."},
        ]}],
    )
    r2 = client.messages.parse(
        model="m", max_tokens=100,
        system=[{"type": "text", "text": "sys"}],
        messages=[{"role": "user", "content": [
            {"type": "document", "source": {"type": "base64",
                                            "media_type": "application/pdf",
                                            "data": "JVBERi0="}},
            {"type": "text", "text": "The part we want is: NE555N."},
        ]}],
    )
    assert r1.usage.cache_creation_input_tokens == 1500
    assert r1.usage.cache_read_input_tokens == 0
    assert r2.usage.cache_creation_input_tokens == 0
    assert r2.usage.cache_read_input_tokens == 1500


# --- integration test: full bench → report with mocked client --------------


def test_bench_runs_end_to_end_with_mocked_client(tmp_path: Path):
    """Runs the full ``run_benchmark`` → ``write_reports`` flow against the
    real committed corpus, mocked client. Smoke test that the whole
    pipeline (extractor → scoring → report rendering → disk write) works.
    """
    from kicad_mcp.corpus.phase_10b import load_corpus
    corpus = load_corpus()

    # Only parts that BOTH have a committed PDF AND a mock fixture — keeps
    # the smoke test decoupled from corpus growth. Live bench runs against
    # every PDF; this test only validates the pipeline end-to-end.
    fixture_keys = set(SAMPLE_FIXTURES.keys())
    parts_with_pdf = [
        p for p in corpus
        if p.has_datasheet() and p.part_number in fixture_keys
    ]
    if not parts_with_pdf:
        pytest.skip("no corpus PDFs with mock fixtures committed yet")

    client = FakeAnthropic(make_resolver(SAMPLE_FIXTURES))
    bench = run_benchmark(
        corpus=corpus, parts=parts_with_pdf,
        client=client, model="claude-mock",
    )

    assert bench.total_parts == len(parts_with_pdf)
    assert bench.model == "claude-mock"
    # Every mocked run should extract cleanly (fixtures are complete)
    assert bench.count("EXTRACT_FAILED") == 0
    # Token totals should be non-zero (the mock reports them)
    assert bench.total_input_tokens > 0
    assert bench.total_output_tokens > 0
    # Cache read should dominate after the first call — prompt caching sim
    assert bench.total_cache_read_tokens > 0

    # Write + re-load reports to confirm they're well-formed
    paths = write_reports(bench, tmp_path)
    md = Path(paths["md"]).read_text()
    assert "Phase 10b extractor — test report" in md
    assert "## Summary" in md
    assert "## Per-part results" in md

    doc = json.loads(Path(paths["json"]).read_text())
    assert doc["total_parts"] == len(parts_with_pdf)
    assert doc["model"] == "claude-mock"
    assert "counts" in doc and "token_usage" in doc
    # Every part should have its extraction captured
    for entry in doc["parts"]:
        assert entry["slug"]
        # EXTRACT_FAILED parts have no extraction; all others should
        if entry["extraction_ok"]:
            assert entry["extraction_json"] is not None


def test_render_markdown_no_parts_handles_empty_bench():
    """Defensive: empty bench doesn't crash the renderer — tests that
    division-by-zero / empty-list cases in aggregate properties are guarded.
    """
    bench = BenchmarkResult(
        started_at="2026-04-23T00:00:00Z",
        finished_at="2026-04-23T00:00:00Z",
        wall_seconds=0.0,
        model="claude-mock",
        corpus_root="/tmp/corpus",
    )
    md = render_markdown(bench)
    assert "**Parts run:** 0" in md
    js = render_json(bench)
    doc = json.loads(js)
    assert doc["total_parts"] == 0
    assert doc["pass_rate"] is None

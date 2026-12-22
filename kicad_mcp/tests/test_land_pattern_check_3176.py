"""SR-3176 — the opt-in land-pattern check pass and the bench's spend gate.

Hermetic: every model call goes to a fake client, and the CLI tests assert
that ``--dry-run`` / a ``--max-usd`` refusal reach no client at all.
"""
from __future__ import annotations

import json
import sys
import types
from types import SimpleNamespace

import pytest
from silkroute.parts.extraction.wire import WireLandPatternCheck

from kicad_mcp.extraction.land_pattern_check import (
    CHECK_SYSTEM_PROMPT,
    FieldCorrection,
    LandPatternCheck,
    check_land_pattern,
    diff_geometry,
)
from kicad_mcp.extraction.models import (
    BodyDimensions,
    FootprintExtraction,
    Pad,
    Pin,
)

# --- fixtures ---------------------------------------------------------------


def _soic8(*, rows_on_x: bool, pitch: float = 1.27,
           pin_fn: str = "analog_io") -> FootprintExtraction:
    """An SOIC-8 with its pad rows on ±X (groundtruth frame) or ±Y (the
    axis-swapped frame the last recorded bench produced)."""
    pads = []
    for i in range(8):
        along = (i if i < 4 else 7 - i) * pitch - 1.5 * pitch
        row = -2.7 if i < 4 else 2.7
        pos = [row, along] if rows_on_x else [along, row]
        size = [1.55, 0.6] if rows_on_x else [0.6, 1.55]
        pads.append(Pad(number=str(i + 1), position_mm=pos, size_mm=size,
                        shape="roundrect"))
    return FootprintExtraction(
        part_number="LM358", package_family="SOIC-8", pin_count=8,
        body_mm=BodyDimensions(width=3.9, length=4.9, height=1.75),
        pitch_mm=pitch, pads=pads,
        pins=[Pin(number=str(i + 1), name=f"P{i + 1}", function=pin_fn)
              for i in range(8)],
        source_page=3, overall_confidence="high",
    )


class _FakeMessages:
    def __init__(self, reply):
        self._reply = reply
        self.calls: list[dict] = []

    def parse(self, **kwargs):
        self.calls.append(kwargs)
        if isinstance(self._reply, Exception):
            raise self._reply
        return self._reply


def _client(parsed, *, stop_reason="end_turn"):
    usage = SimpleNamespace(input_tokens=30000, output_tokens=2500,
                            cache_read_input_tokens=0,
                            cache_creation_input_tokens=900)
    reply = SimpleNamespace(parsed_output=parsed, usage=usage,
                            stop_reason=stop_reason)
    return SimpleNamespace(messages=_FakeMessages(reply))


PDF = b"%PDF-1.4 fake"


# --- the check pass ---------------------------------------------------------


def test_check_pass_applies_corrections_and_records_changed_fields():
    original = _soic8(rows_on_x=False)
    corrected = _soic8(rows_on_x=True, pin_fn="digital_io")
    corrected = corrected.model_copy(update={
        "body_mm": BodyDimensions(width=3.9, length=4.9, height=1.5)})
    claims = [FieldCorrection(field="pads[1]", old_value="[-1.905, -2.7]",
                              new_value="[-2.7, -1.905]",
                              reason="p.12 land pattern draws rows left/right"),
              FieldCorrection(field="body_mm.height", old_value="1.75",
                              new_value="1.5", reason="p.11 A max typ")]
    client = _client(LandPatternCheck(corrected=corrected, changes=claims))

    res = check_land_pattern("unused.pdf", original, client=client,
                             pdf_bytes=PDF, part_number_hint="LM358")

    assert res.ok, res.error
    # Geometry comes from the reply ...
    assert res.extraction.pads[0].position_mm == [-2.7, -1.905]
    assert res.extraction.body_mm.height == 1.5
    # ... pins never do (a check pass must not move the pin score).
    assert {p.function for p in res.extraction.pins} == {"analog_io"}
    paths = {c["field"] for c in res.changed_fields}
    assert "body_mm.height" in paths
    assert {f"pads[{n}].position_mm" for n in range(1, 9)} <= paths
    assert {f"pads[{n}].size_mm" for n in range(1, 9)} <= paths
    assert not any(p.startswith("pins") for p in paths)
    reasons = {c["field"]: c["reason"] for c in res.changed_fields}
    assert reasons["body_mm.height"] == "p.11 A max typ"
    assert reasons["pads[1].position_mm"].startswith("p.12")  # parent-path reason
    assert reasons["pads[2].position_mm"] is None  # model named no reason
    assert len(res.claimed_changes) == 2
    assert (res.input_tokens, res.output_tokens) == (30000, 2500)
    assert res.cache_creation_tokens == 900


def test_check_pass_request_matches_the_opus_5_5_surface():
    original = _soic8(rows_on_x=True)
    client = _client(LandPatternCheck(corrected=original, changes=[]))
    check_land_pattern("unused.pdf", original, client=client, pdf_bytes=PDF,
                       model="claude-opus-5-5", effort="high")
    (kw,) = client.messages.calls
    for banned in ("temperature", "top_p", "top_k", "tool_choice", "tools"):
        assert banned not in kw
    assert kw["thinking"] == {"type": "adaptive"}
    assert kw["output_config"] == {"effort": "high"}
    # #576: LandPatternCheck itself has 61 optional fields, over the API's 24
    assert kw["output_format"] is WireLandPatternCheck
    assert kw["system"][0]["text"] == CHECK_SYSTEM_PROMPT
    assert kw["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert kw["messages"][-1]["role"] == "user"  # no assistant prefill
    content = kw["messages"][0]["content"]
    assert content[0]["type"] == "document"
    shown = json.loads(content[1]["text"].split("EXTRACTION (JSON):\n", 1)[1])
    assert shown["pitch_mm"] == 1.27 and len(shown["pads"]) == 8


def test_confirmed_extraction_has_no_changed_fields():
    original = _soic8(rows_on_x=True)
    client = _client(LandPatternCheck(corrected=original, changes=[]))
    res = check_land_pattern("unused.pdf", original, client=client, pdf_bytes=PDF)
    assert res.ok and res.changed_fields == []
    assert res.extraction == original


@pytest.mark.parametrize("reply, needle", [
    (_client(None, stop_reason="refusal"), "refusal"),
    (_client({"corrected": "not a model"}), "not a LandPatternCheck"),
    (SimpleNamespace(messages=_FakeMessages(RuntimeError("boom"))), "boom"),
])
def test_refused_malformed_or_failed_reply_keeps_the_original(reply, needle):
    original = _soic8(rows_on_x=False)
    res = check_land_pattern("unused.pdf", original, client=reply, pdf_bytes=PDF)
    assert not res.ok
    assert needle in res.error
    assert res.extraction is original
    assert res.changed_fields == []


def test_reply_that_drops_every_pad_is_refused():
    original = _soic8(rows_on_x=True)
    empty = original.model_copy(update={"pads": []})
    client = _client(LandPatternCheck(corrected=empty, changes=[]))
    res = check_land_pattern("unused.pdf", original, client=client, pdf_bytes=PDF)
    assert not res.ok and "no pads" in res.error
    assert res.extraction is original


def test_diff_reports_an_added_pad_once():
    before = _soic8(rows_on_x=True)
    extra = Pad(number="9", position_mm=[0, 0], size_mm=[2, 2], shape="rect")
    after = before.model_copy(update={"pads": [*before.pads, extra]})
    changes = diff_geometry(before, after)
    assert changes == [{"field": "pads[9]", "before": None,
                        "after": extra.model_dump()}]


# --- the bench: dry run, spend gate, check-pass report ----------------------


def _forbid_model_calls(monkeypatch) -> list[str]:
    """Make every route to a model call fail loudly, and count attempts."""
    from kicad_mcp.extraction import land_pattern_check, report
    calls: list[str] = []

    def boom(name):
        def _f(*a, **k):
            calls.append(name)
            msg = f"{name} called during a dry run"
            raise AssertionError(msg)
        return _f

    fake = types.ModuleType("anthropic")
    fake.Anthropic = boom("anthropic.Anthropic")
    monkeypatch.setitem(sys.modules, "anthropic", fake)
    monkeypatch.setattr(report, "extract_footprint_dims", boom("extract"))
    monkeypatch.setattr(land_pattern_check, "check_land_pattern", boom("check"))
    return calls


def _require_datasheets(*slugs: str) -> None:
    """The bench prices only parts whose datasheet PDF is in the checkout."""
    from kicad_mcp.corpus.phase_10b import load_corpus
    corpus = load_corpus()
    missing = [s for s in slugs if not corpus.by_slug(s).has_datasheet()]
    if missing:
        pytest.skip(f"datasheet not in this checkout: {', '.join(missing)}")


def test_bench_dry_run_prints_an_estimate_and_calls_nothing(
        monkeypatch, tmp_path, capsys):
    from kicad_mcp.extraction.__main__ import main
    _require_datasheets("LM358_SOIC8", "SN7400_DIP14")
    calls = _forbid_model_calls(monkeypatch)
    rc = main(["bench", "--dry-run", "--check-pass", "--model", "claude-opus-5-5",
               "--slug", "LM358_SOIC8", "--slug", "SN7400_DIP14",
               "--out", str(tmp_path)])
    out = capsys.readouterr().out
    assert rc == 0
    assert calls == []
    assert "TOTAL 2 part(s): $" in out
    assert "check pass on" in out
    assert "Dry run: no model was called." in out
    assert not (tmp_path / "extraction_report.md").exists()


def test_bench_max_usd_refuses_before_any_call(monkeypatch, tmp_path, capsys):
    from kicad_mcp.extraction.__main__ import main
    _require_datasheets("LM358_SOIC8")
    calls = _forbid_model_calls(monkeypatch)
    rc = main(["bench", "--max-usd", "0.01", "--slug", "LM358_SOIC8",
               "--out", str(tmp_path)])
    assert rc == 3
    assert calls == []
    assert "Refusing" in capsys.readouterr().out


def test_unpriced_model_with_max_usd_is_refused(monkeypatch, tmp_path, capsys):
    from kicad_mcp.extraction.__main__ import main
    calls = _forbid_model_calls(monkeypatch)
    rc = main(["bench", "--max-usd", "100", "--model", "claude-unknown-9",
               "--slug", "LM358_SOIC8", "--out", str(tmp_path)])
    assert rc == 3 and calls == []
    assert "no price on file" in capsys.readouterr().out


def test_estimate_falls_back_to_page_count(tmp_path):
    from kicad_mcp.extraction import bench_cost
    pdf = tmp_path / "datasheet.pdf"
    pdf.write_bytes(b"%PDF-1.4 not really a pdf")
    part = SimpleNamespace(slug="NEW_PART", part_number="NEW-PART", datasheet_path=pdf)
    est = bench_cost.estimate_bench([part], model="claude-opus-5-5",
                                    check_pass=False, recorded={})
    (p,) = est["parts"]
    assert p["source"] == "pages"
    assert p["prompt_tokens"] == (bench_cost.SYSTEM_PROMPT_TOKENS
                                  + 17 * bench_cost.TOKENS_PER_PAGE)
    assert est["usd"] == pytest.approx(p["usd"]) and est["usd"] > 0


def test_bench_with_check_pass_scores_before_and_after(tmp_path):
    """A full bench over one real corpus part with a fake client: the first
    pass returns an LM358 with the wrong pitch, the check pass returns the
    groundtruth one. (An axis-swapped first pass is no longer a case for the
    check pass: the first pass puts it in the KiCad frame itself, SR-3184.)"""
    pytest.importorskip("anthropic")  # extract_footprint_dims imports it
    from kicad_mcp.corpus.phase_10b import load_corpus
    from kicad_mcp.extraction.report import render_markdown, run_benchmark

    part = load_corpus().by_slug("LM358_SOIC8")
    if not part.has_datasheet():
        pytest.skip("LM358_SOIC8 datasheet not in this checkout")
    wrong, fixed = _soic8(rows_on_x=True, pitch=1.0), _soic8(rows_on_x=True)

    class Messages:
        def __init__(self):
            self.systems: list[str] = []

        def parse(self, **kw):
            system = kw["system"][0]["text"]
            self.systems.append(system)
            parsed = (LandPatternCheck(corrected=fixed, changes=[])
                      if system == CHECK_SYSTEM_PROMPT else wrong)
            return SimpleNamespace(
                parsed_output=parsed, stop_reason="end_turn",
                usage=SimpleNamespace(input_tokens=100, output_tokens=10,
                                      cache_read_input_tokens=0,
                                      cache_creation_input_tokens=0))

    client = SimpleNamespace(messages=Messages())
    bench = run_benchmark(parts=[part], client=client, check_pass=True,
                          checkpoint_dir=tmp_path)
    (rep,) = bench.part_reports
    assert len(client.messages.systems) == 2
    assert rep.check_pass_ran and rep.check_pass_ok
    assert rep.check_changed_fields
    assert rep.pre_check_geometric_pass_rate < rep.geometric_pass_rate
    assert (tmp_path / "LM358_SOIC8.check.json").is_file()
    md = render_markdown(bench)
    assert "Land-pattern check pass:** on" in md
    assert "## Land-pattern check pass" in md

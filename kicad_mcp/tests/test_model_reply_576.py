"""#576: a reply that is cut off, refused or broken says so and says what it cost.

These use the real SDK over a mock transport. The SDK reads the reply while it
streams, so a stand-in client that hands over a finished reply proves nothing here.
"""
from __future__ import annotations

import builtins
import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

pytest.importorskip("anthropic")
pytest.importorskip("pypdf")

import anthropic
from pydantic import BaseModel
from silkrein.parts.extraction.circuit_extractor import extract_circuit
from silkrein.parts.extraction.electrical_characteristics_extractor import (
    extract_electrical_characteristics,
)
from silkrein.parts.extraction.extractor import extract_footprint_dims
from silkrein.parts.extraction.land_pattern_check import check_land_pattern
from silkrein.parts.extraction.model_reply import ask
from silkrein.parts.extraction.pin_function_extractor import extract_pin_functions
from silkrein.parts.extraction.pin_limit_extractor import extract_pin_limits
from silkrein.parts.extraction.pinout_extractor import extract_pinout_table

from tests._text_pdf import write_text_pdf
from tests.test_generate_part_pinout_integration import _make_corpus_with_pdf
from tests.test_part_cascade_576 import soic, world  # noqa: F401 -- a fixture

PROMPT, OUTPUT = 50_000, 32_000


class Answer(BaseModel):
    value: int


def sdk_client(text: str, stop: str = "end_turn", *, fail_after: int | None = None,
               status: int = 200):
    """A real ``anthropic.Anthropic`` whose one reply is ``text``. ``fail_after``
    puts an ``overloaded_error`` after that many events."""
    base = anthropic._base_client
    httpx = getattr(base, "httpx2", None) or base.httpx         # its name went with a release
    start = {"id": "m", "type": "message", "role": "assistant", "model": "x", "content": [],
             "stop_reason": None, "stop_sequence": None, "usage": {
                 "input_tokens": PROMPT, "output_tokens": 1, "cache_read_input_tokens": 7,
                 "cache_creation_input_tokens": 0}}
    events = [
        {"type": "message_start", "message": start},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
         "usage": {"output_tokens": OUTPUT}},
        {"type": "message_stop"}]
    if fail_after is not None:
        events[fail_after:] = [{"type": "error", "error": {
            "type": "overloaded_error", "message": "Overloaded"}}]
    client = SimpleNamespace(asked=[])

    def handler(request):
        client.asked.append(json.loads(request.content))
        if status != 200:
            return httpx.Response(status, json={"type": "error", "error": {
                "type": "invalid_request_error", "message": "too long"}})
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text="".join(
            f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events))

    client.messages = anthropic.Anthropic(
        api_key="x", max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(handler))).messages
    return client


def _ask(client):
    return ask(client, output_format=Answer, model="m", max_tokens=9,
               output_config={"effort": "high"}, messages=[{"role": "user", "content": "?"}])


def test_a_whole_reply_is_parsed_and_the_schema_was_sent():
    client = sdk_client('{"value": 4}')
    reply = _ask(client)
    assert reply.error is None and reply.parsed == Answer(value=4)
    assert reply.usage == {"input_tokens": PROMPT, "output_tokens": OUTPUT,
                           "cache_read_tokens": 7, "cache_creation_tokens": 0}
    config = client.asked[0]["output_config"]
    assert config["effort"] == "high"
    assert config["format"]["type"] == "json_schema"
    assert config["format"]["schema"]["required"] == ["value"]


@pytest.mark.parametrize(("text", "stop", "said"), [
    ('{"val', "max_tokens", "cut off at max_tokens"),
    ('{"value": 4}', "max_tokens", "cut off at max_tokens"),    # it can parse and miss half
    ("I cannot help with that.", "refusal", "refused"),
    ("", "refusal", "refused"),
    ("", "end_turn", "no text"),
    ('{"val', "end_turn", "not Answer JSON"),
    ('{"value": "many"}', "end_turn", "value: "),
])
def test_a_reply_that_is_no_answer_says_why_and_what_it_cost(text, stop, said):
    reply = _ask(sdk_client(text, stop))
    assert reply.parsed is None
    assert said in reply.error and stop in reply.error
    assert (reply.usage["input_tokens"], reply.usage["output_tokens"]) == (PROMPT, OUTPUT)


@pytest.mark.parametrize(("fail_after", "prompt"), [(3, PROMPT), (0, 0)])
def test_a_stream_that_breaks_reports_the_tokens_it_had(fail_after, prompt):
    reply = _ask(sdk_client('{"val', fail_after=fail_after))
    assert reply.parsed is None and "Overloaded" in reply.error
    assert reply.usage["input_tokens"] == prompt


def test_a_rejected_request_is_a_reason():
    reply = _ask(sdk_client("", status=400))
    assert "BadRequestError" in reply.error and "too long" in reply.error


# --- the passes ----------------------------------------------------------------------


PASSES = {
    "footprint": extract_footprint_dims,
    "pinout": extract_pinout_table,
    "check": lambda pdf, client: check_land_pattern(pdf, soic(), client=client),
    "circuit": extract_circuit,
    "pin functions": extract_pin_functions,
    "pin limits": extract_pin_limits,
    "characteristics": extract_electrical_characteristics,
}


def _run(name, tmp_path, client):
    """The result as a dict; three of the passes answer with one."""
    pdf = write_text_pdf(tmp_path / "x.pdf", ["Pin Functions\n1 VCC P"])
    res = PASSES[name](pdf, client=client)
    return res if isinstance(res, dict) else vars(res)


@pytest.mark.parametrize("name", PASSES)
@pytest.mark.parametrize(("stop", "said"), [
    ("max_tokens", "cut off at max_tokens"), ("refusal", "refused")])
def test_every_pass_reports_a_reply_that_stopped_early(name, stop, said, tmp_path):
    client = sdk_client('{"part_number": "XY', stop)
    res = _run(name, tmp_path, client)
    assert not res["ok"]
    assert said in res["error"]
    assert (res["input_tokens"], res["output_tokens"]) == (PROMPT, OUTPUT)
    assert client.asked[0]["stream"] is True


def test_a_whole_circuit_is_read_over_a_stream(tmp_path):
    """It was asked for without streaming, which the HTTP timeout ends on a long reply."""
    pdf = write_text_pdf(tmp_path / "x.pdf", ["Typical Application"])
    client = sdk_client('{"part_number": "XY1", "io_ports": ["VIN"]}')
    res = extract_circuit(pdf, "XY1", client=client, application_hint="boost")
    assert res.ok, res.error
    assert res.extraction.io_ports == ["VIN"]
    assert res.extraction.application_variant == "boost"
    assert (res.input_tokens, res.output_tokens, res.cache_read_tokens) == (PROMPT, OUTPUT, 7)


@pytest.fixture
def no_sdk(monkeypatch):
    real = builtins.__import__

    def missing(name, *args, **kwargs):
        if name.split(".")[0] == "anthropic":
            raise ModuleNotFoundError(name, name="anthropic")
        return real(name, *args, **kwargs)
    monkeypatch.setattr(builtins, "__import__", missing)


@pytest.mark.parametrize("name", PASSES)
def test_every_pass_reports_a_missing_sdk(name, tmp_path, no_sdk):
    res = _run(name, tmp_path, None)
    assert not res["ok"] and "pip install -e './kicad_mcp[extract]'" in res["error"]


def test_a_missing_sdk_keeps_the_spare_part(world, no_sdk):  # noqa: F811
    """An LCSC part without a footprint waits for the datasheet; without the SDK
    there is none, and the reasons and that part must survive (#576)."""
    _make_corpus_with_pdf(world.corpus, "LM358DR", "LM358DR")
    world.lcsc_has().kicad_mod_path = None
    res = world.make()
    assert res.source == "lcsc"
    assert any("pip install -e './kicad_mcp[extract]'" in w for w in res.warnings), res.warnings


def test_the_cost_of_a_cut_off_reply_reaches_the_part(world):  # noqa: F811
    _make_corpus_with_pdf(world.corpus, "LM358DR", "LM358DR")
    client = sdk_client('{"part', "max_tokens")
    with patch.object(anthropic, "Anthropic", lambda: client):
        res = world.make()
    assert not res.ok and "cut off at max_tokens" in res.error
    assert res.output_tokens == OUTPUT
    # $4 and $20 per million tokens, and 7 cached ones
    assert res.estimated_cost_usd == pytest.approx(0.2 + 0.64, abs=1e-3)

"""The real Anthropic SDK on a transport that answers what a test says; no network."""
from __future__ import annotations

import json
import sys

import pytest


def streamed(text: str, stop: str, tokens: int, *, sent: int = 9500, cut: bool = False) -> bytes:
    """One streamed answer as the API sends it; ``cut``: the connection breaks off."""
    events = [
        {"type": "message_start", "message": {
            "id": "m", "type": "message", "role": "assistant", "model": "m", "content": [],
            "stop_reason": None, "stop_sequence": None,
            "usage": {"input_tokens": sent, "output_tokens": 1}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
         "usage": {"output_tokens": tokens}},
        {"type": "message_stop"}]
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n"
                   for e in (events[:3] if cut else events)).encode()


def install(monkeypatch, body: bytes | None, status: int = 200) -> list[dict]:
    """``anthropic.Anthropic`` on that transport, with the SDK's own number of retries;
    ``body`` ``None``: every request times out. Returns the requests, as they are sent."""
    anthropic = pytest.importorskip("anthropic")
    httpx = sys.modules[anthropic.Timeout.__init__.__module__.split(".")[0]]   # httpx or httpx2
    real, sent = anthropic.Anthropic, []

    def answer(request):
        sent.append(json.loads(request.content))
        if body is None:
            msg = "timeout"
            raise httpx.ReadTimeout(msg, request=request)
        return httpx.Response(status, headers={"content-type": "text/event-stream"}, content=body)

    monkeypatch.setattr(anthropic, "Anthropic", lambda **kw: real(**{
        "api_key": "not-a-key", **kw,
        "http_client": httpx.Client(transport=httpx.MockTransport(answer))}))
    return sent

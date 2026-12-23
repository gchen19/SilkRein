"""One structured-output request to the model, and what came back (#576).

The SDK can parse the reply itself (``output_format=``), but it does so while the
text block ends, before the stop reason and the output tokens have arrived: a
reply cut off at ``max_tokens`` is then a JSON error that seems to have cost
nothing. So the schema is sent and the text is parsed here, once the stop reason
and the usage are known.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ValidationError

NO_SDK = "the anthropic package is not installed (pip install -e './kicad_mcp[extract]')"

_USAGE = {"input_tokens": "input_tokens", "output_tokens": "output_tokens",
          "cache_read_tokens": "cache_read_input_tokens",
          "cache_creation_tokens": "cache_creation_input_tokens"}
# A reply that stopped for one of these can still parse and miss half the pads.
STOPPED_EARLY = {
    "refusal": "the model refused",
    "max_tokens": "the reply was cut off at max_tokens",
    "model_context_window_exceeded": "the reply was cut off: the context window is full",
    "schema_enforcement_failed": "the reply did not match the schema",
}


@dataclass(frozen=True)
class Reply:
    """``parsed`` or ``error``, never both. ``usage`` is what the request cost,
    also when it failed; its keys are the token fields of the result classes."""
    parsed: Any = None
    error: str | None = None
    usage: dict[str, int] = field(default_factory=lambda: dict.fromkeys(_USAGE, 0))
    stop_reason: str | None = None
    wall_seconds: float = 0.0

    def report(self, model: str, pages: list[int] | None) -> dict[str, Any]:
        """What the passes that answer with a dict say of a request, whatever came of
        it: the API's own names for the tokens, and the 0-indexed ``pages`` sent as
        page numbers."""
        out = {"ok": False, "model": model, "wall_seconds": round(self.wall_seconds, 2),
               "sliced_pages": [p + 1 for p in pages] if pages is not None else None}
        out |= {theirs: self.usage[ours] for ours, theirs in _USAGE.items()}
        return out if self.error is None else {**out, "error": self.error}


def _usage(response: Any) -> dict[str, int]:
    said = getattr(response, "usage", None)
    return {ours: getattr(said, theirs, 0) or 0 for ours, theirs in _USAGE.items()}


def _request(client: Any, schema: type[BaseModel], kwargs: dict[str, Any]
             ) -> tuple[Any, Exception | None]:
    """The response, or as much of it as had arrived, and what went wrong.

    Streamed: a long reply on a request that is not runs into the HTTP timeout.
    Only a stand-in client has no ``stream``."""
    if not callable(getattr(client.messages, "stream", None)):
        return client.messages.parse(output_format=schema, **kwargs), None
    from anthropic import transform_schema
    config = {**kwargs.pop("output_config", {}),
              "format": {"type": "json_schema", "schema": transform_schema(schema)}}
    with client.messages.stream(output_config=config, **kwargs) as stream:
        try:
            return stream.get_final_message(), None
        except Exception as exc:    # the tokens so far are reported with it
            return _so_far(stream), exc


def _so_far(stream: Any) -> Any:
    """The message as far as it came. The API counts the prompt when it starts."""
    try:
        return stream.current_message_snapshot
    except (AssertionError, AttributeError):
        return None


def _parse(response: Any, schema: type[BaseModel]) -> tuple[Any, str | None]:
    """``(parsed, None)`` or ``(None, why not)``."""
    stop = getattr(response, "stop_reason", None)
    if stop in STOPPED_EARLY:
        return None, STOPPED_EARLY[stop]
    parsed = getattr(response, "parsed_output", None)
    if parsed is not None:
        return parsed, None
    text = "".join(b.text for b in getattr(response, "content", None) or []
                   if getattr(b, "type", None) == "text")
    if not text.strip():
        return None, "the model refused or returned no text"
    try:
        return schema.model_validate_json(text), None
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(map(str, first["loc"]))
        return None, (f"the reply is not {schema.__name__} JSON: "
                      f"{where + ': ' if where else ''}{first['msg']}")


def _describe(exc: Exception) -> str:
    """``APIError (529): Overloaded``, or the class when the status says nothing."""
    said = getattr(exc, "message", None) or str(exc)
    status = getattr(exc, "status_code", None)
    # An error in the middle of a stream has the status of its start: 200.
    if status in (None, 200, 400):
        return f"{type(exc).__name__}: {said}"
    return f"APIError ({status}): {said}"


def ask(client: Any, *, output_format: type[BaseModel], **kwargs: Any) -> Reply:
    """Send one request whose answer is an ``output_format``. Never raises.

    ``client`` is an ``anthropic.Anthropic``, built from the environment when it
    is None. ``kwargs`` are those of ``client.messages.stream``."""
    started = time.monotonic()
    response = None
    try:
        if client is None:
            import anthropic
            client = anthropic.Anthropic()
        response, failed = _request(client, output_format, dict(kwargs))
    except ImportError as exc:
        failed = exc if exc.name != "anthropic" else ImportError(NO_SDK)
    except Exception as exc:    # the result reports it; the bench must go on
        failed = exc
    spent = {"usage": _usage(response), "wall_seconds": time.monotonic() - started,
             "stop_reason": getattr(response, "stop_reason", None)}
    if failed is not None:
        return Reply(error=NO_SDK if str(failed) == NO_SDK else _describe(failed), **spent)
    parsed, why = _parse(response, output_format)
    if why is not None:
        why = f"parsed_output is None: {why} (stop_reason {spent['stop_reason']})"
    return Reply(parsed, why, **spent)


__all__ = ["NO_SDK", "STOPPED_EARLY", "Reply", "ask"]

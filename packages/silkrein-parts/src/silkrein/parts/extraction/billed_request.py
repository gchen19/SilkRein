"""#592 — one paid structured-output request, and what is known of its cost.

The passes whose spending is capped (:mod:`.electrical_characteristics_extractor`,
:mod:`.pin_limit_extractor`) send through :func:`ask`. An answer that is cut off, does
not parse or breaks off is billed like any other, so its cost, or that it is not
known, is reported with every outcome.
"""
from __future__ import annotations

import time
from typing import Any

from pydantic import BaseModel, ValidationError
from silkrein.parts.extraction.model_reply import NO_SDK, STOPPED_EARLY

__all__ = ["ask", "output_format", "unsent"]

_COUNTS = ("input_tokens", "output_tokens", "cache_read_input_tokens",
           "cache_creation_input_tokens")


def output_format(schema: type[BaseModel]) -> dict:
    """``output_config["format"]`` for ``schema``. Not the SDK's ``output_format``
    argument: with it the SDK parses the text before the usage arrives, so an answer cut
    off at ``max_tokens`` would raise and leave a billed call without its cost."""
    from anthropic import transform_schema
    return {"type": "json_schema", "schema": transform_schema(schema)}


def unsent(e: Exception) -> dict:
    """The report of a request that ``e`` stopped before it was sent."""
    sdk = isinstance(e, ImportError) and e.name == "anthropic"
    return {"ok": False, "error": NO_SDK if sdk else f"{type(e).__name__}: {e}"}


def _send(client: Any, request: dict) -> Any:
    """One streamed request (32k ``max_tokens`` is refused unstreamed; SR-2617), without
    the SDK's retries: one that timed out may have been billed, and two more of it would
    cost three times what a cap counts."""
    if hasattr(client, "with_options"):
        client = client.with_options(max_retries=0)
    with client.messages.stream(**request) as s:
        return s.get_final_message()


def _may_be_billed(e: Exception) -> bool:
    """An error status is an answer that bills nothing; a stream cut short has 200. A
    ``TypeError`` is the SDK's own, for a missing credential: nothing was sent."""
    return getattr(e, "status_code", 200) < 400 and not isinstance(e, TypeError)


def _parsed(response: Any, schema: type[BaseModel]) -> BaseModel | None:
    text = "".join(b.text for b in response.content if b.type == "text")
    try:
        return schema.model_validate_json(text)
    except ValidationError:
        return None


def ask(client: Any, request: dict, schema: type[BaseModel]) -> tuple[dict, Any]:
    """``(report, extraction)``. The extraction is ``None`` when there is none, and the
    report then has the ``error``. It always has ``ok: False`` (the caller judges the
    content), ``model`` (the one asked for), ``wall_seconds`` and ``usage_unknown``: the
    call may have been billed and did not tell its usage. When there was an answer it has
    the token counts, and ``model_reported``: the model that the answer names, or ``None``."""
    started = time.monotonic()
    out: dict = {"ok": False, "model": request["model"]}
    try:
        response = _send(client, request)
    except Exception as e:
        return {**out, "error": f"{type(e).__name__}: {getattr(e, 'message', e)}",
                "usage_unknown": _may_be_billed(e),
                "wall_seconds": round(time.monotonic() - started, 2)}, None
    stop = response.stop_reason
    out |= {"usage_unknown": stop is None,      # the stream ended before its last count
            "wall_seconds": round(time.monotonic() - started, 2),
            "model_reported": getattr(response, "model", None),
            **{k: getattr(response.usage, k, 0) or 0 for k in _COUNTS}}
    parsed = None if stop in STOPPED_EARLY else _parsed(response, schema)
    if parsed is None:
        why = STOPPED_EARLY.get(stop, "the reply was cut off or is off-schema")
        out["error"] = f"no usable structured output: {why} (stop_reason {stop or '?'})"
    return out, parsed

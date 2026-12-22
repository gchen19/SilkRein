"""Claude model IDs, list prices and usage helpers for the paid evals (SR-3143).

Dependency-free on purpose: it imports neither ``anthropic`` nor ``kicad_mcp``,
so the offline tests, the dry runs and the summary job can import it with no API
key and no KiCad. Mirrors AnkusDrive's ``orchestration/claude_models.py``.

``SILKREIN_EVAL_MODEL`` takes a tier alias (``opus`` / ``sonnet`` / ``haiku``)
or a full model ID. Every paid harness resolves its model through
:func:`resolve_model`, which refuses an ID with no ``PRICING`` row before any
spend, so a report can always say what a run billed.
"""
from __future__ import annotations

import os

MODELS = {
    "opus": "claude-opus-5-5",
    "sonnet": "claude-sonnet-5-5",
    "haiku": "claude-haiku-5-5",
}
DEFAULT_TIER = "haiku"
ENV = "SILKREIN_EVAL_MODEL"
LEGACY_ENV = "SILKROUTE_EVAL_MODEL"  # legacy-name: its name before the rename

# USD per million tokens: (input, cache write 5-min, cache read, output).
# First-party API list prices as of 2026-11, the same table AnkusDrive uses.
# Haiku 5.5 is priced for prompts up to 100K tokens; a longer prompt bills at
# LONG_CONTEXT below. The full 218-tool surface (~125K tokens) is one of those.
PRICING = {
    "claude-opus-5-5": (4.00, 5.00, 0.20, 20.00),
    "claude-sonnet-5-5": (2.00, 2.50, 0.10, 10.00),
    "claude-haiku-5-5": (0.10, 0.125, 0.01, 0.50),
    "claude-fable-5-2": (8.00, 10.00, 0.20, 40.00),
}
LONG_CONTEXT = {
    # model -> (prompt-token threshold, price tuple above it)
    "claude-haiku-5-5": (100_000, (0.50, 0.625, 0.05, 2.50)),
}


class UnknownModelError(ValueError):
    """A model alias or ID that the paid evals cannot price."""

    def __init__(self, model: str):
        super().__init__(f"no price for {model!r}; known: {sorted(PRICING)}")


def resolve_model(choice: str | None = None, *, env: str = ENV,
                  default: str = DEFAULT_TIER) -> str:
    """An alias or full ID -> a priced model ID. Explicit > env > default."""
    raw = choice if choice is not None else (
        os.environ.get(env) or (os.environ.get(LEGACY_ENV) if env == ENV else None) or default)
    raw = raw.strip()
    if not raw:
        raise UnknownModelError(raw)
    model = MODELS.get(raw, raw)
    if model not in PRICING:
        raise UnknownModelError(model)
    return model


def prices_for(model: str, prompt_tokens: int = 0) -> tuple:
    """The price tuple a request of ``prompt_tokens`` bills at."""
    long = LONG_CONTEXT.get(model)
    if long and prompt_tokens > long[0]:
        return long[1]
    return PRICING[model]


def prompt_tokens(usage: dict) -> int:
    return (usage.get("input_tokens", 0) + usage.get("cache_creation_input_tokens", 0)
            + usage.get("cache_read_input_tokens", 0))


def cost_of(usage: dict, model: str) -> float:
    """USD for one response's ``usage`` at list price."""
    p_in, p_write, p_read, p_out = prices_for(model, prompt_tokens(usage))
    return (usage.get("input_tokens", 0) * p_in
            + usage.get("cache_creation_input_tokens", 0) * p_write
            + usage.get("cache_read_input_tokens", 0) * p_read
            + usage.get("output_tokens", 0) * p_out) / 1e6


def usage_dict(usage) -> dict:
    """An SDK ``Usage`` object (or a dict) -> the four counters as plain ints."""
    keys = ("input_tokens", "cache_creation_input_tokens",
            "cache_read_input_tokens", "output_tokens")
    get = usage.get if isinstance(usage, dict) else lambda k: getattr(usage, k, 0)
    return {k: int(get(k) or 0) for k in keys}

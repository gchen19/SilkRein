"""Cost estimate and spend gate for the Phase 10b extraction bench (SR-3176).

``python -m kicad_mcp.extraction bench --dry-run`` prints what a run would
cost and calls nothing; ``--max-usd`` refuses to start a run whose estimate
is above it. No model client is built here.

Token estimate per part, best source first:

1. **recorded** — the prompt / output tokens a previous run wrote to
   ``extraction_report.json`` for that slug (prompt = fresh + cache read +
   cache creation);
2. **pages** — the page count of the PDF slice the extractor would send,
   at :data:`TOKENS_PER_PAGE`, plus :data:`SYSTEM_PROMPT_TOKENS`, and
   :data:`FALLBACK_OUTPUT_TOKENS` of output.

Every prompt token is priced as fresh input (the cache discount is ignored,
so the estimate errs high) and output is multiplied by
:data:`OUTPUT_HEADROOM`, because adaptive thinking on a model the bench has
not run on can emit more than the recorded run did. The check pass resends
the same pages plus the first pass's JSON, so its prompt is the extraction's
prompt + its output + :data:`CHECK_OVERHEAD_TOKENS`, and its output is the
extraction's output again (a full corrected extraction + the change list).
"""
from __future__ import annotations

import io
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

__all__ = [
    "PRICES_USD_PER_MTOK", "PartEstimate", "auth_problem", "estimate_bench",
    "format_estimate", "load_recorded_tokens", "preflight", "usage_usd", "usd",
]

# Standard (non-batch) $/MTok: input, output, cache read, cache write. A model
# missing here has no estimate, and --max-usd then refuses to start rather than guess.
PRICES_USD_PER_MTOK: dict[str, tuple[float, float, float, float]] = {
    "claude-opus-5-6": (4.0, 20.0, 0.20, 5.0),
    "claude-opus-5-5": (4.0, 20.0, 0.20, 5.0),
    "claude-opus-5": (5.0, 25.0, 0.50, 6.25),
    "claude-opus-4-8": (5.0, 25.0, 0.50, 6.25),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10, 2.5),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
    "claude-fable-5-2": (8.0, 40.0, 0.20, 10.0),
}


def usage_usd(model: str, *, input_tokens: int, output_tokens: int,
              cache_read_tokens: int, cache_creation_tokens: int) -> float:
    """What the reported tokens cost at list price. A model without a price is
    counted at the dearest one here: too high shows, a zero would not."""
    price = PRICES_USD_PER_MTOK.get(model) or max(PRICES_USD_PER_MTOK.values())
    tokens = (input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens)
    return sum(n * usd for n, usd in zip(tokens, price, strict=True)) / 1e6


# Calibrated on the 6 parts of the last recorded run: 2,000-2,250 prompt
# tokens per sliced page once the ~4,800-token system prompt is taken out.
TOKENS_PER_PAGE = 2250
SYSTEM_PROMPT_TOKENS = 5000
FALLBACK_OUTPUT_TOKENS = 3000
OUTPUT_HEADROOM = 1.5
CHECK_OVERHEAD_TOKENS = 1500


def usd(model: str, tokens_in: float, tokens_out: float) -> float | None:
    """What a call costs with every prompt token at the fresh-input price, or
    ``None`` for a model with no price here."""
    price = PRICES_USD_PER_MTOK.get(model)
    return None if price is None else (tokens_in * price[0] + tokens_out * price[1]) / 1e6


@dataclass
class PartEstimate:
    """Estimated tokens + dollars for one part."""
    slug: str
    source: str  # "recorded" | "pages"
    prompt_tokens: int
    output_tokens: int
    check_prompt_tokens: int = 0
    check_output_tokens: int = 0
    usd: float | None = None


def load_recorded_tokens(*dirs: Path | str | None) -> dict[str, tuple[int, int]]:
    """``{slug: (prompt_tokens, output_tokens)}`` from the first
    ``extraction_report.json`` found in ``dirs``; ``{}`` when none is."""
    for d in dirs:
        if d is None:
            continue
        path = Path(d) / "extraction_report.json"
        try:
            doc = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        return {
            p["slug"]: (
                int(p.get("input_tokens", 0)) + int(p.get("cache_read_tokens", 0))
                + int(p.get("cache_creation_tokens", 0)),
                int(p.get("output_tokens", 0)),
            )
            for p in doc.get("parts", [])
            if p.get("extraction_ok") and p.get("slug")
        }
    return {}


def _sliced_page_count(pdf_path: Path, part_number: str) -> int:
    """Pages the extractor would send for this part."""
    from silkrein.parts.extraction.extractor import load_datasheet_bytes
    try:
        from pypdf import PdfReader
        sent = load_datasheet_bytes(pdf_path, part_number=part_number)
        return len(PdfReader(io.BytesIO(sent)).pages)
    except Exception:
        return 17  # the slicer's default front 5 + back 12


def _part_tokens(part: Any, recorded: dict[str, tuple[int, int]]) -> tuple[str, int, int]:
    if part.slug in recorded:
        prompt, output = recorded[part.slug]
        return "recorded", prompt, output
    pages = _sliced_page_count(Path(part.datasheet_path), part.part_number)
    return "pages", SYSTEM_PROMPT_TOKENS + pages * TOKENS_PER_PAGE, FALLBACK_OUTPUT_TOKENS


def estimate_bench(
    parts: list[Any], *, model: str, check_pass: bool,
    recorded: dict[str, tuple[int, int]] | None = None,
) -> dict:
    """Estimate one bench run over ``parts`` (corpus ``Part`` objects).

    Returns ``{model, check_pass, priced, usd, parts: [PartEstimate...]}``;
    ``usd`` is ``None`` when ``model`` has no entry in
    :data:`PRICES_USD_PER_MTOK`."""
    price = PRICES_USD_PER_MTOK.get(model)
    estimates = []
    for part in parts:
        source, prompt, output = _part_tokens(part, recorded or {})
        output = round(output * OUTPUT_HEADROOM)
        est = PartEstimate(slug=part.slug, source=source,
                           prompt_tokens=prompt, output_tokens=output)
        if check_pass:
            est.check_prompt_tokens = prompt + output + CHECK_OVERHEAD_TOKENS
            est.check_output_tokens = output
        if price is not None:
            tokens_in = est.prompt_tokens + est.check_prompt_tokens
            tokens_out = est.output_tokens + est.check_output_tokens
            est.usd = usd(model, tokens_in, tokens_out)
        estimates.append(est)
    total = (sum(e.usd or 0.0 for e in estimates)
             if price is not None else None)
    return {"model": model, "check_pass": check_pass,
            "priced": price is not None, "usd": total,
            "parts": [asdict(e) for e in estimates]}


def format_estimate(est: dict) -> str:
    """Human-readable estimate table."""
    lines = [(f"Estimate — model {est['model']}, check pass "
              f"{'on' if est['check_pass'] else 'off'} "
              f"(prompt priced uncached, output x{OUTPUT_HEADROOM})")]
    for p in est["parts"]:
        usd = f"${p['usd']:.3f}" if p["usd"] is not None else "n/a"
        check = (f" + check {p['check_prompt_tokens']:,}/{p['check_output_tokens']:,}"
                 if est["check_pass"] else "")
        lines.append(f"  {p['slug']:<28} {p['source']:<8} "
                     f"{p['prompt_tokens']:,}/{p['output_tokens']:,}{check}  {usd}")
    if est["usd"] is None:
        lines.append(f"  no price on file for {est['model']} — cannot estimate")
    else:
        lines.append(f"  TOTAL {len(est['parts'])} part(s): ${est['usd']:.2f}")
    return "\n".join(lines)


def auth_problem() -> str | None:
    """Why a paid run could not authenticate, or ``None`` when it can (SR-3202).

    Builds the client the way the extractor does (``anthropic.Anthropic()``
    with no arguments) and asks whether it resolved a credential: an
    ``ANTHROPIC_API_KEY``, an ``ANTHROPIC_AUTH_TOKEN``, or a profile /
    workload-identity config the SDK found. Construction makes no network
    call, so a valid-looking but revoked key still passes; what this stops is
    the run where every part fails at its first request."""
    try:
        import anthropic
    except ImportError:
        return "the anthropic SDK is not installed (pip install -e './kicad_mcp[extract]')"
    try:
        client = anthropic.Anthropic()
    except Exception as e:  # a broken explicit profile raises here
        return f"the Anthropic client could not be built: {type(e).__name__}: {e}"
    if client.api_key or client.auth_token or getattr(client, "credentials", None):
        return None
    return ("no Anthropic credential found — set ANTHROPIC_API_KEY (or "
            "ANTHROPIC_AUTH_TOKEN / an Anthropic profile)")


def preflight(est: dict, *, dry_run: bool, max_usd: float | None) -> int | None:
    """Exit code to stop with, or ``None`` to go ahead with the paid run.

    A dry run needs no credential. A real run is refused (exit 3) by the
    spend gate, then — before any part runs — when :func:`auth_problem` finds
    no credential, because every part would fail at its first request and the
    run would only overwrite reports. The spend gate goes first so its refusal
    still builds no client at all."""
    if dry_run:
        print("Dry run: no model was called.")
        return 0
    stop = _spend_gate(est, max_usd)
    if stop is not None:
        return stop
    problem = auth_problem()
    if problem is not None:
        print(f"Refusing: {problem}. No part was run and no file was written.")
        return 3
    return None


def _spend_gate(est: dict, max_usd: float | None) -> int | None:
    if max_usd is None:
        return None
    if est["usd"] is None:
        print(f"Refusing: --max-usd {max_usd} given but {est['model']} has no "
              "price on file, so the run cannot be checked against it.")
        return 3
    if not est["usd"] <= max_usd:           # so that a NaN is refused
        print(f"Refusing: estimate ${est['usd']:.2f} is above --max-usd "
              f"${max_usd:.2f}.")
        return 3
    return None

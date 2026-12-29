"""Phase 4c-text-4 review report generators.

JSON output is the machine-readable canonical form — the calling agent
parses it to decide what to act on. The Markdown form is for humans
running ``python -m silkrein.authoring.review`` interactively or skimming the
surface report.

Both renderers are pure functions over :class:`ReviewResult`; they
don't read the project. The renderer that wants raw rubric output
(diagnostic / debug) uses ``raw_count`` to flag when filtering
dropped a lot of mismatches.
"""
from __future__ import annotations

import json

from silkrein.authoring.review.models import ReviewResult


# Section order matches priority — errors land first because they're
# what the calling agent must act on; warnings next; infos last.
_SEVERITY_HEADERS: list[tuple[str, str]] = [
    ("error", "Errors"),
    ("warning", "Warnings"),
    ("info", "Info"),
]


def render_markdown(result: ReviewResult) -> str:
    """Human-readable Markdown report.

    Shape: header → meta table → counts table → per-severity sections
    with one row per mismatch. Empty sections are dropped so a clean
    review doesn't leave a wall of "(no mismatches)" placeholders.
    """
    lines: list[str] = []
    meta = result.meta

    title = "Self-review report"
    if meta:
        title = f"Self-review — {meta.project_name}"
    lines.append(f"# {title}")
    lines.append("")

    if not result.ok:
        lines.append("**Status:** failed")
        lines.append(f"**Error:** `{result.error}`")
        lines.append("")
        if meta is not None:
            lines.extend(_meta_lines(result))
        return "\n".join(lines) + "\n"

    if meta is not None:
        lines.extend(_meta_lines(result))

    lines.append("## Counts")
    lines.append("")
    lines.append("| Severity | Count |")
    lines.append("|---|---:|")
    lines.append(f"| Errors   | {len(result.errors)} |")
    lines.append(f"| Warnings | {len(result.warnings)} |")
    lines.append(f"| Info     | {len(result.infos)} |")
    lines.append(f"| **Filtered total** | **{len(result.mismatches)}** |")
    lines.append(f"| Raw (pre-threshold) | {result.raw_count} |")
    lines.append("")

    for sev, header in _SEVERITY_HEADERS:
        rows = [m for m in result.mismatches if m.severity == sev]
        if not rows:
            continue
        lines.append(f"## {header}")
        lines.append("")
        lines.append("| Subject | Category | Confidence | Claim | Observed | Recommendation |")
        lines.append("|---|---|---:|---|---|---|")
        for m in rows:
            lines.append(
                f"| `{m.subject}` | `{m.category}` | {m.confidence:.2f} | "
                f"{_md_escape(m.claim)} | {_md_escape(m.observed)} | "
                f"{_md_escape(m.recommendation or '')} |"
            )
        lines.append("")

    if not result.mismatches:
        lines.append("_No mismatches surfaced at this strictness level._")
        lines.append("")

    return "\n".join(lines) + "\n"


def _meta_lines(result: ReviewResult) -> list[str]:
    meta = result.meta
    if meta is None:
        return []
    lines: list[str] = []
    lines.append("## Meta")
    lines.append("")
    lines.append(f"- **Project:** `{meta.project_path}`")
    lines.append(f"- **Model:** `{meta.model}`")
    lines.append(f"- **Rubric version:** `{meta.rubric_version}`")
    lines.append(
        f"- **Strictness:** `{meta.strictness}` "
        f"(base threshold: {meta.base_threshold:.2f})"
    )
    lines.append(f"- **PNG present:** {meta.png_present}")
    if meta.nets_from is not None:
        checked = "compared" if meta.netlist_checked else "NOT compared"
        lines.append(f"- **Nets from:** `{meta.nets_from}` ({checked} with KiCad's netlist)")
        if meta.netlist_note:
            lines.append(f"- **Netlist note:** {meta.netlist_note}")
    lines.append(f"- **Wall time:** {meta.wall_seconds:.1f}s")
    lines.append(
        f"- **Tokens:** input={meta.input_tokens:,}, "
        f"output={meta.output_tokens:,}, "
        f"cache_read={meta.cache_read_tokens:,}, "
        f"cache_creation={meta.cache_creation_tokens:,}"
    )
    lines.append("")
    return lines


def _md_escape(s: str) -> str:
    """Pipe characters break Markdown table rows. Replace and shrink
    long values so the table stays scannable."""
    if not s:
        return ""
    out = s.replace("|", "\\|").replace("\n", " ")
    if len(out) > 140:
        out = out[:137] + "..."
    return out


def render_json(result: ReviewResult) -> str:
    """Machine-readable canonical form. Stable shape:
    ``{ok, raw_count, mismatches: [...], meta: {...}, error: ...}``."""
    return json.dumps(result.to_dict(), indent=2) + "\n"

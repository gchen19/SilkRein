"""CLI entry for the Phase 4c-text-4 self-review sub-agent.

    python -m silkrein.authoring.review <project_dir>
                              [--strictness low|medium|high]
                              [--model claude-...]
                              [--rubric-version v1]
                              [--out review.json]
                              [--skip-llm]

Prints the Markdown report to stdout. With ``--out``, also writes the
JSON form to disk (canonical machine-readable shape — what the
calling agent consumes).

``--skip-llm`` runs the deterministic structural pre-check only
(consumers / driver vs actual nodes). No API key required, no LLM
call. Useful for CI smoke tests and as a fast pre-flight before
spending tokens on the full rubric.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from silkrein.core.module_command import python_m
from silkrein.authoring.review import (
    DEFAULT_MODEL, RUBRIC_VERSION,
    render_json, render_markdown, self_review,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=python_m("silkrein.authoring.review"),
        description="Self-review a kicad_mcp-emitted project (Phase 4c-text-4).",
    )
    parser.add_argument(
        "project_dir",
        help="path to the project directory holding <name>.kicad_sch",
    )
    parser.add_argument(
        "--strictness",
        choices=("low", "medium", "high"),
        help="override ProjectSpec.review_strictness (default: medium)",
    )
    parser.add_argument(
        "--model",
        default=DEFAULT_MODEL,
        help=f"Claude model id (default: {DEFAULT_MODEL})",
    )
    parser.add_argument(
        "--rubric-version", default=RUBRIC_VERSION,
        help=f"rubric version stamp (default: {RUBRIC_VERSION})",
    )
    parser.add_argument(
        "--out", help="write the JSON report to this path",
    )
    parser.add_argument(
        "--skip-llm", action="store_true",
        help="run only the deterministic structural pre-check",
    )

    args = parser.parse_args(argv)
    result = self_review(
        Path(args.project_dir),
        model=args.model,
        strictness=args.strictness,
        rubric_version=args.rubric_version,
        skip_llm=args.skip_llm,
    )

    print(render_markdown(result), end="")

    if args.out:
        Path(args.out).write_text(render_json(result))

    if not result.ok:
        return 1
    # Non-zero exit when there are errors — lets callers gate on
    # `python -m silkrein.authoring.review project && commit`.
    return 2 if result.errors else 0


if __name__ == "__main__":
    sys.exit(main())

"""The self-review as a :class:`~kicad_mcp.cli.CliResult` (Phase 4c-text-4).

Returns what the ``python -m silkrein.authoring.review`` entry point prints: the
Markdown render on ``stdout``, the structured result on ``report``, and the CLI
exit contract on ``returncode``.
"""
from __future__ import annotations

from pathlib import Path
from silkrein.core.cli import CliResult
from silkrein.authoring.review.report import render_json, render_markdown
from silkrein.authoring.review.reviewer import DEFAULT_MODEL, self_review
from silkrein.authoring.review.rubric import RUBRIC_VERSION


def review_project(
    project_dir: Path | str,
    *,
    strictness: str | None = None,
    model: str | None = None,
    rubric_version: str | None = None,
    skip_llm: bool = False,
    out_json: Path | str | None = None,
    client: object | None = None,
) -> CliResult:
    """Run the Phase 4c-text-4 self-review on ``project_dir``, CLI-shaped.

    This was ``KiCadCli.review`` until SR-3087; it never ran kicad-cli, and
    the method made the kicad-cli wrapper (core) import the review package.

    Returns a :class:`CliResult` whose ``report`` carries the
    structured :class:`ReviewResult` as a dict, ``stdout`` carries
    the Markdown render, and ``returncode`` mirrors the CLI exit
    contract (0 = clean, 2 = errors surfaced, 1 = loop failed).

    ``out_json`` writes the JSON form to disk and adds it to the
    result's artifacts; when omitted, the JSON is only available
    via ``result.report``.
    """
    result = self_review(
        Path(project_dir),
        model=model or DEFAULT_MODEL,
        strictness=strictness,
        rubric_version=rubric_version or RUBRIC_VERSION,
        skip_llm=skip_llm,
        client=client,
    )

    artifacts: list[Path] = []
    if out_json is not None:
        out_json_path = Path(out_json)
        out_json_path.parent.mkdir(parents=True, exist_ok=True)
        out_json_path.write_text(render_json(result))
        artifacts.append(out_json_path)

    if not result.ok:
        returncode = 1
    elif result.errors:
        returncode = 2
    else:
        returncode = 0
    return CliResult(
        returncode=returncode,
        stdout=render_markdown(result),
        stderr=result.error or "",
        command=["kicad_mcp.review", str(project_dir)],
        report=result.to_dict(),
        artifacts=artifacts,
    )

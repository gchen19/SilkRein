"""Run the self-review over the planted-defect calibration set (SR-3179).

    python -m silkrein.authoring.review.calibration_run --out-dir runs/cal --dry-run
    python -m silkrein.authoring.review.calibration_run --out-dir runs/cal --max-usd 10

Steps, in order, and where each one stops:

1. write the set (``manifest.json`` + one ``spec.json`` per case) — free;
2. estimate the cost from the specs — free. ``--dry-run`` prints it and
   stops here: no build, no render, no client, nothing billed;
3. refuse (exit 2) when the WORST-case estimate (every reply at
   ``max_tokens``, no cache hits) is over ``--max-usd``;
4. build each case with ``build_project`` and render its PNG (needs kicad-cli);
5. review: by default one Message Batches request keyed by ``custom_id`` =
   case id (50% off; the scheduled lane's path), or ``--mode sync`` for one
   ``messages.parse`` call per case with a running spend stop;
6. score recall per defect class and false positives on the controls, and
   write ``reviews.json`` + ``score.json`` (+ a Markdown summary).

``--batch-id`` resumes step 5 on a batch already submitted (a cancelled job, a
runner that timed out polling) instead of paying for a second one.

Building and the client are injectable (``builder=`` / ``client=``) so the
tests run all of this without kicad-cli, the SDK or a key.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from silkrein.authoring.review.calibration import (
    DEFAULT_FIXTURES_ROOT,
    PRICING,
    CalibrationCase,
    UnknownModelError,
    estimate_cost,
    render_score_markdown,
    score_run,
    usage_cost,
    write_calibration_set,
)
from silkrein.authoring.review.models import ReviewResult
from silkrein.authoring.review.reviewer import (
    DEFAULT_MAX_TOKENS,
    DEFAULT_MODEL,
    ReviewInputs,
    _make_client,
    _usage_tuple,
    build_batch_request,
    finalize_review,
    parse_rubric_message,
    prepare_review,
    self_review,
)
from silkrein.core.module_command import python_m

EXIT_OK, EXIT_FAILED, EXIT_OVER_CAP = 0, 1, 2

# (case, project_dir) -> error string or None. The default runs build_project.
Builder = Callable[[CalibrationCase, Path], str | None]


def default_builder(case: CalibrationCase, project_dir: Path) -> str | None:
    """``build_project`` the case into ``project_dir``; the PNG is rendered
    later by ``prepare_review``. Returns an error string on failure."""
    from silkrein.authoring.authoring import build_project

    try:
        result = build_project(case.spec, project_dir, project_name=project_dir.name)
    except Exception as e:
        return f"build_project raised {type(e).__name__}: {e}"
    if isinstance(result, dict) and result.get("ok") is False:
        return f"build_project refused: {result.get('error') or result.get('reason')}"
    return None


def materialize(
    cases: list[CalibrationCase], out_dir: Path, builder: Builder,
) -> dict[str, str]:
    """Build every case under ``<out>/projects/<case_id>``; returns errors."""
    errors: dict[str, str] = {}
    for c in cases:
        project_dir = out_dir / "projects" / c.case_id
        project_dir.mkdir(parents=True, exist_ok=True)
        err = builder(c, project_dir)
        if err:
            errors[c.case_id] = err
    return errors


def run_sync(
    cases: list[CalibrationCase], out_dir: Path, *, client: Any, model: str,
    max_tokens: int, strictness: str | None, max_usd: float,
) -> tuple[dict[str, dict[str, Any]], float]:
    """One ``self_review`` call per case; stops once the bill reaches max_usd."""
    reviews: dict[str, dict[str, Any]] = {}
    billed = 0.0
    for c in cases:
        if billed >= max_usd:
            reviews[c.case_id] = ReviewResult(
                ok=False, error=f"skipped: --max-usd {max_usd} reached").to_dict()
            continue
        res = self_review(
            out_dir / "projects" / c.case_id, model=model, strictness=strictness,
            client=client, max_tokens=max_tokens,
        )
        if res.meta is not None:
            m = res.meta
            billed += usage_cost(
                (m.input_tokens, m.output_tokens, m.cache_read_tokens,
                 m.cache_creation_tokens), model, batch=False)
        reviews[c.case_id] = res.to_dict()
    return reviews, billed


def build_batch_requests(
    inputs: dict[str, ReviewInputs], *, model: str, max_tokens: int,
) -> list[dict[str, Any]]:
    return [
        build_batch_request(inp, custom_id=case_id, model=model, max_tokens=max_tokens)
        for case_id, inp in sorted(inputs.items())
    ]


def collect_batch_results(
    client: Any, batch_id: str, inputs: dict[str, ReviewInputs], *, model: str,
) -> tuple[dict[str, dict[str, Any]], float]:
    """Stream a finished batch's results and turn each into a review dict,
    keyed by ``custom_id`` (results arrive in any order)."""
    reviews: dict[str, dict[str, Any]] = {}
    billed = 0.0
    for item in client.messages.batches.results(batch_id):
        case_id = item.custom_id
        inp = inputs.get(case_id)
        if inp is None:
            continue
        result = item.result
        if result.type != "succeeded":
            reviews[case_id] = ReviewResult(
                ok=False, error=f"batch result {result.type}").to_dict()
            continue
        usage_obj = getattr(result.message, "usage", None)
        try:
            rows, usage = parse_rubric_message(result.message)
        except RuntimeError as e:
            billed += usage_cost(_usage_tuple(usage_obj), model, batch=True)
            reviews[case_id] = ReviewResult(ok=False, error=str(e)).to_dict()
            continue
        billed += usage_cost(usage, model, batch=True)
        reviews[case_id] = finalize_review(inp, rows, usage, model=model).to_dict()
    for case_id in inputs:
        reviews.setdefault(case_id, ReviewResult(
            ok=False, error="no result in batch").to_dict())
    return reviews, billed


def wait_for_batch(
    client: Any, batch_id: str, *, poll_seconds: float, max_wait_s: float,
    sleep: Callable[[float], None] = time.sleep,
) -> str:
    """Poll until the batch ends; returns the last ``processing_status``."""
    waited = 0.0
    while True:
        status = client.messages.batches.retrieve(batch_id).processing_status
        if status == "ended" or waited >= max_wait_s:
            return status
        sleep(poll_seconds)
        waited += poll_seconds


def run_batch(
    inputs: dict[str, ReviewInputs], out_dir: Path, *, client: Any, model: str,
    max_tokens: int, batch_id: str | None, poll_seconds: float, max_wait_s: float,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[dict[str, dict[str, Any]], float, str]:
    if batch_id is None:
        requests = build_batch_requests(inputs, model=model, max_tokens=max_tokens)
        batch = client.messages.batches.create(requests=requests)
        batch_id = batch.id
        (out_dir / "batch.json").write_text(json.dumps(
            {"batch_id": batch_id, "custom_ids": sorted(inputs)}, indent=2) + "\n")
        print(f"submitted batch {batch_id} ({len(requests)} requests)")
    status = wait_for_batch(client, batch_id, poll_seconds=poll_seconds,
                            max_wait_s=max_wait_s, sleep=sleep)
    if status != "ended":
        print(f"batch {batch_id} still {status}; resume with --batch-id {batch_id}")
        return {}, 0.0, batch_id
    reviews, billed = collect_batch_results(client, batch_id, inputs, model=model)
    return reviews, billed, batch_id


def _prepare_all(
    cases: list[CalibrationCase], out_dir: Path, strictness: str | None,
    errors: dict[str, str],
) -> dict[str, ReviewInputs]:
    inputs: dict[str, ReviewInputs] = {}
    for c in cases:
        if c.case_id in errors:
            continue
        try:
            inputs[c.case_id] = prepare_review(
                out_dir / "projects" / c.case_id, strictness=strictness)
        except FileNotFoundError as e:
            errors[c.case_id] = str(e)
    return inputs


def run(
    out_dir: Path | str,
    *,
    model: str = DEFAULT_MODEL,
    max_usd: float,
    dry_run: bool = False,
    mode: str = "batch",
    strictness: str | None = None,
    max_tokens: int = DEFAULT_MAX_TOKENS,
    cases_filter: list[str] | None = None,
    fixtures_root: Path | str = DEFAULT_FIXTURES_ROOT,
    batch_id: str | None = None,
    poll_seconds: float = 60.0,
    max_wait_s: float = 23 * 3600.0,
    summary_path: Path | str | None = None,
    client: Any = None,
    builder: Builder | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    cases, manifest = write_calibration_set(out, fixtures_root)
    if cases_filter:
        keep = set(cases_filter)
        cases = [c for c in cases if c.case_id in keep]
        manifest = {**manifest, "cases": [r for r in manifest["cases"] if r["case_id"] in keep]}
    batch = mode == "batch"
    try:
        est = estimate_cost(cases, model=model, max_tokens=max_tokens, batch=batch)
    except UnknownModelError as e:
        print(f"error: {e}")
        return EXIT_FAILED
    print(
        f"{len(cases)} cases ({sum(c.kind == 'defect' for c in cases)} defects, "
        f"{sum(c.kind == 'control' for c in cases)} controls) on {model}, "
        f"{'batch' if batch else 'sync'}: ~{est['input_tokens']:,} input tokens; "
        f"typical ${est['typical_usd']:.2f}, worst case ${est['worst_usd']:.2f} "
        f"(cap ${max_usd:.2f})"
    )
    (out / "estimate.json").write_text(json.dumps(est, indent=2, sort_keys=True) + "\n")
    if dry_run:
        print("dry run: nothing built, nothing called, nothing billed")
        return EXIT_OK
    if est["worst_usd"] > max_usd:
        print(f"worst-case estimate ${est['worst_usd']:.2f} is over --max-usd "
              f"{max_usd}; nothing billed")
        return EXIT_OVER_CAP

    errors = materialize(cases, out, builder or default_builder)
    if client is None:
        try:
            client = _make_client()
        except RuntimeError as e:
            print(f"error: {e}")
            return EXIT_FAILED
    reviews: dict[str, dict[str, Any]] = {}
    billed = 0.0
    if batch:
        inputs = _prepare_all(cases, out, strictness, errors)
        if inputs:
            reviews, billed, batch_id = run_batch(
                inputs, out, client=client, model=model, max_tokens=max_tokens,
                batch_id=batch_id, poll_seconds=poll_seconds,
                max_wait_s=max_wait_s, sleep=sleep,
            )
            if not reviews:
                return EXIT_FAILED
    else:
        built = [c for c in cases if c.case_id not in errors]
        reviews, billed = run_sync(
            built, out, client=client, model=model, max_tokens=max_tokens,
            strictness=strictness, max_usd=max_usd,
        )
    for case_id, err in errors.items():
        reviews[case_id] = ReviewResult(ok=False, error=err).to_dict()

    score = score_run(manifest, reviews)
    score["model"] = model
    score["mode"] = mode
    score["batch_id"] = batch_id
    score["billed_usd"] = round(billed, 4)
    (out / "reviews.json").write_text(json.dumps(reviews, indent=2, sort_keys=True) + "\n")
    (out / "score.json").write_text(json.dumps(score, indent=2, sort_keys=True) + "\n")
    md = render_score_markdown(score, {"billed_usd": billed})
    print(md, end="")
    if summary_path:
        with Path(summary_path).open("a") as fh:
            fh.write(md)
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog=python_m("silkrein.authoring.review.calibration_run"),
        description="Self-review recall / false-positive calibration.",
    )
    ap.add_argument("--out-dir", required=True, help="where the set, projects and reports go")
    priced = ", ".join(sorted(PRICING))
    ap.add_argument("--model", default=DEFAULT_MODEL,
                    help=f"model id (default {DEFAULT_MODEL}; priced: {priced})")
    ap.add_argument("--max-usd", type=float, required=True,
                    help="refuse to start when the worst-case estimate is above this")
    ap.add_argument("--dry-run", action="store_true",
                    help="write the set and print the estimate; build and call nothing")
    ap.add_argument("--mode", choices=("batch", "sync"), default="batch",
                    help="batch (default, 50%% off) or one call per case")
    ap.add_argument("--strictness", choices=("low", "medium", "high"))
    ap.add_argument("--max-tokens", type=int, default=DEFAULT_MAX_TOKENS)
    ap.add_argument("--cases", help="comma list of case ids to run (default: all)")
    ap.add_argument("--fixtures-root", default=str(DEFAULT_FIXTURES_ROOT))
    ap.add_argument("--batch-id", help="resume: collect this already-submitted batch")
    ap.add_argument("--poll-seconds", type=float, default=60.0)
    ap.add_argument("--max-wait-min", type=float, default=23 * 60.0)
    ap.add_argument("--summary",
                    help="append the Markdown summary here ($GITHUB_STEP_SUMMARY)")
    a = ap.parse_args(argv)
    return run(
        a.out_dir, model=a.model, max_usd=a.max_usd, dry_run=a.dry_run, mode=a.mode,
        strictness=a.strictness, max_tokens=a.max_tokens,
        cases_filter=[c.strip() for c in a.cases.split(",")] if a.cases else None,
        fixtures_root=a.fixtures_root, batch_id=a.batch_id,
        poll_seconds=a.poll_seconds, max_wait_s=a.max_wait_min * 60.0,
        summary_path=a.summary,
    )


if __name__ == "__main__":
    sys.exit(main())

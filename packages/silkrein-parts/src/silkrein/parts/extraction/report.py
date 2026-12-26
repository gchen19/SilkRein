"""Phase 10b extractor test report generator.

Runs the extractor against every part in the committed corpus that has a
``datasheet.pdf``, scores each result against ``groundtruth.json`` where
present, and emits a Markdown + JSON report pair.

Report design priorities:

* **Scales to many datasheets.** The corpus has 16 parts today; this
  pipeline needs to stay sane at 100+ without any per-report surgery. One
  row per part, summary table on top, detail sections below.

* **Distinguishes scoring states.** `PASS` / `FAIL` / `NO_GROUNDTRUTH` /
  `EXTRACT_FAILED` are kept separate so adding PDFs without groundtruth
  doesn't skew the pass rate.

* **Surfaces token + time budgets.** When running against 100 datasheets
  the cost matters; the summary reports total tokens + wall time so
  regressions in prompt length, model choice, or retry behavior show up
  immediately.

* **Dumps raw extractions to JSON.** The Markdown report is for humans;
  the JSON is for future scoring reruns, diffing two extractor versions,
  or inspecting a specific failure — same data, different lens.
"""
from __future__ import annotations

import json
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

from silkrein.parts.corpus.phase_10b import Corpus, Part, load_corpus
from silkrein.parts.corpus.score import ScoreCard, score_extraction
from silkrein.parts.extraction.built_check import check_built_footprint
from silkrein.parts.extraction.extractor import ExtractionResult, extract_footprint_dims
from silkrein.parts.extraction.symbol_check import SymbolCheck, check_built_symbol
from silkrein.parts.package_family import same_family

# --- per-part outcome ------------------------------------------------------


@dataclass
class PartReport:
    """Result of running + scoring the extractor on one part."""
    slug: str
    tier: str
    part_number: str
    package_family: str
    pin_count: Optional[int]
    extraction_ok: bool
    extraction_error: Optional[str] = None
    has_groundtruth: bool = False
    groundtruth_complete: bool = False
    score_total: Optional[float] = None
    score_passed: Optional[bool] = None
    geometric_pass_rate: Optional[float] = None
    pin_score_fraction: Optional[float] = None
    pin_count_match: Optional[bool] = None
    has_negative_pins: Optional[bool] = None
    geometric_failures: int = 0
    pin_failures: int = 0
    hard_failures: list[str] = field(default_factory=list)
    # The footprint built from the extraction, compared with the groundtruth's
    # pads up to a quarter turn (#576). matches None: no pads to compare with.
    built_ok: bool | None = None
    built_error: str | None = None
    built_matches: bool | None = None
    built_rotation_deg: int | None = None
    built_problems: list[str] = field(default_factory=list)
    # The same for the symbol's pin names and types (#680). matches None: the
    # groundtruth gives no pin types.
    symbol: SymbolCheck = field(default_factory=SymbolCheck)
    package_right: bool | None = None
    # What the extractor itself said to check, and the pages it read.
    review_reasons: list[str] = field(default_factory=list)
    pages_sent: list[int] | None = None
    variant: dict | None = None
    # Cost + time
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0
    wall_seconds: float = 0.0
    # Raw payload for the JSON report
    extraction_json: Optional[dict] = None
    # Land-pattern check pass (SR-3176) — only filled when the bench ran it.
    # The score fields above are then the POST-check score; the pre_check_*
    # fields score the first-pass extraction against the same groundtruth.
    check_pass_ran: bool = False
    check_pass_ok: bool | None = None
    check_pass_error: str | None = None
    check_changed_fields: list[dict] = field(default_factory=list)
    check_input_tokens: int = 0
    check_output_tokens: int = 0
    check_cache_read_tokens: int = 0
    check_cache_creation_tokens: int = 0
    check_wall_seconds: float = 0.0
    pre_check_score_total: float | None = None
    pre_check_geometric_pass_rate: float | None = None
    pre_check_passed: bool | None = None

    @property
    def status(self) -> str:
        """One of PASS / FAIL / NO_GROUNDTRUTH / NO_GROUNDTRUTH_PARTIAL / EXTRACT_FAILED."""
        if not self.extraction_ok:
            return "EXTRACT_FAILED"
        if not self.has_groundtruth:
            return "NO_GROUNDTRUTH"
        if not self.groundtruth_complete:
            return "NO_GROUNDTRUTH_PARTIAL"
        if (self.score_passed and self.built_ok is not False
                and self.built_matches is not False and self.symbol.matches is not False):
            return "PASS"
        return "FAIL"


# --- groundtruth completeness guard ----------------------------------------


def _groundtruth_is_complete(gt: dict) -> bool:
    """Return True if the committed groundtruth has enough filled-in fields to
    actually score against.

    The committed scaffold files carry placeholder strings like ``"TODO"``
    for dimensions that reviewers haven't measured yet. Scoring against
    those would spam the failure list with fake-looking diffs. Treat a
    part as ``NO_GROUNDTRUTH_PARTIAL`` when key geometric fields are still
    placeholders; the scorer can still run for debugging but the result
    won't count toward the aggregate pass rate.
    """
    # body_mm placeholders signal the reviewer hasn't measured yet
    body = gt.get("body_mm") or {}
    body_filled = all(
        isinstance(body.get(k), (int, float))
        for k in ("width", "length")
    )
    # pitch_mm: required to be numeric for non-BGAs. BGAs use ball_grid.pitch_mm
    # and may leave the top-level pitch_mm null; either is fine but a string
    # like "TODO_PITCH" would crash the scorer.
    pitch = gt.get("pitch_mm")
    pitch_ok = pitch is None or isinstance(pitch, (int, float))
    # At least one pad with real numeric position+size is required — the
    # scorer needs pads to compute geometric pass rate.
    pads = gt.get("pads") or []
    pads_filled = any(
        all(isinstance(x, (int, float)) for x in (pad.get("position_mm") or []))
        and all(isinstance(x, (int, float)) for x in (pad.get("size_mm") or []))
        for pad in pads
    )
    # For BGAs, ball_grid can substitute for pad enumeration
    ball_grid = gt.get("ball_grid")
    bga_filled = ball_grid is not None and isinstance(
        (ball_grid or {}).get("pitch_mm"), (int, float),
    )
    return body_filled and pitch_ok and (pads_filled or bga_filled)


# --- benchmark runner ------------------------------------------------------


@dataclass
class BenchmarkResult:
    """Aggregate result across all parts in the run."""
    started_at: str
    finished_at: str
    wall_seconds: float
    model: str
    corpus_root: str
    part_reports: list[PartReport] = field(default_factory=list)
    check_pass: bool = False

    # --- aggregates ---

    @property
    def total_parts(self) -> int:
        return len(self.part_reports)

    def count(self, status: str) -> int:
        return sum(1 for p in self.part_reports if p.status == status)

    @property
    def scorable_parts(self) -> list[PartReport]:
        """Parts with complete groundtruth + successful extraction."""
        return [
            p for p in self.part_reports
            if p.extraction_ok and p.has_groundtruth and p.groundtruth_complete
        ]

    @property
    def pass_rate(self) -> Optional[float]:
        scorable = self.scorable_parts
        if not scorable:
            return None
        passed = sum(1 for p in scorable if p.status == "PASS")
        return passed / len(scorable)

    @property
    def total_input_tokens(self) -> int:
        return sum(p.input_tokens for p in self.part_reports)

    @property
    def total_output_tokens(self) -> int:
        return sum(p.output_tokens for p in self.part_reports)

    @property
    def total_cache_read_tokens(self) -> int:
        return sum(p.cache_read_tokens for p in self.part_reports)

    @property
    def total_cache_creation_tokens(self) -> int:
        return sum(p.cache_creation_tokens for p in self.part_reports)

    @property
    def total_check_input_tokens(self) -> int:
        return sum(p.check_input_tokens + p.check_cache_read_tokens
                   + p.check_cache_creation_tokens for p in self.part_reports)

    @property
    def total_check_output_tokens(self) -> int:
        return sum(p.check_output_tokens for p in self.part_reports)


def bench_parts(
    parts: list[Part], *, skip_tiers: list[str] | None = None,
    only_with_datasheet: bool = True,
) -> list[Part]:
    """The parts :func:`run_benchmark` would run — also what the CLI's
    ``--dry-run`` estimates, so the two never disagree."""
    if skip_tiers:
        skip_set = set(skip_tiers)
        parts = [p for p in parts if p.tier not in skip_set]
    if only_with_datasheet:
        parts = [p for p in parts if p.has_datasheet()]
    return parts


def run_benchmark(
    corpus: Optional[Corpus] = None,
    parts: Optional[list[Part]] = None,
    *,
    model: Optional[str] = None,
    client: Any = None,
    only_with_datasheet: bool = True,
    skip_tiers: Optional[list[str]] = None,
    checkpoint_dir: Optional[Path] = None,
    check_pass: bool = False,
) -> BenchmarkResult:
    """Run the extractor over the corpus and build a :class:`BenchmarkResult`.

    ``parts`` overrides ``corpus`` when you want a curated slice (e.g. just
    tier-1 or a single part for debugging). ``only_with_datasheet`` skips
    parts whose PDF hasn't been dropped yet — scorable benchmarks need
    real input, and reporting "no PDF" isn't interesting for the extractor
    itself.

    ``checkpoint_dir``: if given, write each raw extraction to
    ``<dir>/<slug>.extraction.json`` as it comes back from the API. This is
    a safety net — if the scorer or report builder crashes downstream, the
    paid-for extraction JSON still survives on disk and can be re-scored
    without re-paying for tokens. A failed result never replaces an
    ``ok: true`` checkpoint; it goes to ``<slug>.extraction.failed.json``
    beside it (:func:`write_checkpoint`, SR-3202).

    ``check_pass`` (SR-3176): after each successful extraction, run the
    land-pattern check pass (:mod:`.land_pattern_check`) with the same model
    and score the corrected extraction; the first-pass score is kept in the
    ``pre_check_*`` fields and the changed fields in ``check_changed_fields``.
    """
    from silkrein.parts.extraction.extractor import DEFAULT_MODEL
    effective_model = model or DEFAULT_MODEL

    if parts is None:
        corpus = corpus or load_corpus()
        parts = list(corpus)

    parts = bench_parts(parts, skip_tiers=skip_tiers,
                        only_with_datasheet=only_with_datasheet)

    if checkpoint_dir is not None:
        checkpoint_dir = Path(checkpoint_dir)
        checkpoint_dir.mkdir(parents=True, exist_ok=True)

    started = time.time()
    started_str = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started))

    reports: list[PartReport] = []
    for part in parts:
        result = extract_footprint_dims(
            part.datasheet_path,
            client=client, model=effective_model,
            part_number_hint=part.part_number,
        )
        # Persist the raw extraction immediately — survives downstream crashes.
        if checkpoint_dir is not None:
            write_checkpoint(checkpoint_dir / f"{part.slug}.extraction.json",
                             result.to_dict())
        check = None
        if check_pass and result.ok and result.extraction is not None:
            check = _run_check(part, result, client, effective_model,
                               checkpoint_dir)
        try:
            report = _build_part_report(part, _checked(result, check))
            if check is not None:
                _record_check(report, part, result, check)
            reports.append(report)
        except Exception as e:
            # One bad part can't kill the bench. Build a minimal PartReport
            # marking the score-builder failure; raw extraction is preserved
            # both in the checkpoint file and in extraction_json below.
            import traceback
            print(f"[scorer] {part.slug} raised {type(e).__name__}: {e}",
                  flush=True)
            traceback.print_exc()
            fallback = PartReport(
                slug=part.slug, tier=part.tier,
                part_number=part.part_number,
                package_family=part.package_family,
                pin_count=part.pin_count,
                extraction_ok=result.ok,
                extraction_error=(
                    result.error or
                    f"scorer crashed: {type(e).__name__}: {e}"
                ),
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
                cache_read_tokens=result.cache_read_tokens,
                cache_creation_tokens=result.cache_creation_tokens,
                wall_seconds=result.wall_seconds,
            )
            if result.extraction is not None:
                fallback.extraction_json = result.extraction.model_dump()
            reports.append(fallback)

    finished = time.time()
    finished_str = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(finished))

    return BenchmarkResult(
        started_at=started_str, finished_at=finished_str,
        wall_seconds=round(finished - started, 2),
        model=effective_model,
        corpus_root=str((corpus or load_corpus()).root),
        part_reports=reports,
        check_pass=check_pass,
    )


def _run_check(part: Part, result: ExtractionResult, client: Any,
               model: str, checkpoint_dir: Path | None):
    """One check pass on a successful extraction; checkpointed like it."""
    from silkrein.parts.extraction.land_pattern_check import check_land_pattern
    check = check_land_pattern(
        part.datasheet_path, result.extraction,
        client=client, model=model, part_number_hint=part.part_number,
    )
    if checkpoint_dir is not None:
        write_checkpoint(checkpoint_dir / f"{part.slug}.check.json",
                         check.to_dict())
    return check


def failed_sidecar(ckpt_path: Path) -> Path:
    """Where a failed result goes when ``ckpt_path`` holds a good one:
    ``<slug>.extraction.json`` -> ``<slug>.extraction.failed.json``. The
    name does not match the ``*.extraction.json`` glob checkpoint readers use."""
    return ckpt_path.with_name(ckpt_path.name[: -len(".json")] + ".failed.json")


def _holds_ok_result(path: Path) -> bool:
    try:
        return json.loads(path.read_text()).get("ok") is True
    except (OSError, ValueError, AttributeError):
        return False


def write_checkpoint(ckpt_path: Path, payload: dict) -> Path | None:
    """Write one bench checkpoint without ever losing a paid-for result (SR-3202).

    A successful payload (``ok: true``) overwrites ``ckpt_path`` as before and
    clears a stale failure sidecar. A failed payload never replaces an
    ``ok: true`` file already there — it goes to :func:`failed_sidecar` beside
    it, so the failure is still on disk to read; with no good file to protect
    it is written to ``ckpt_path`` as before. Returns the path written, or
    ``None`` when the write failed (non-fatal: logged to stderr)."""
    target = ckpt_path
    if payload.get("ok") is not True and _holds_ok_result(ckpt_path):
        target = failed_sidecar(ckpt_path)
        print(f"[checkpoint] kept good {ckpt_path.name}; failure written to "
              f"{target.name}", file=sys.stderr)
    try:
        target.write_text(json.dumps(payload, indent=2) + "\n")
        if target == ckpt_path and payload.get("ok") is True:
            failed_sidecar(ckpt_path).unlink(missing_ok=True)
    except Exception as e:
        # Checkpoint failure is non-fatal — log to stderr and continue.
        print(f"[checkpoint] failed to write {target}: {e}", file=sys.stderr)
        return None
    return target


def _checked(result: ExtractionResult, check: Any) -> ExtractionResult:
    """The extraction result to score: the corrected one when a check ran.
    A failed check carries the original extraction, so this is always safe."""
    if check is None:
        return result
    from dataclasses import replace
    return replace(result, extraction=check.extraction)


def _record_check(report: PartReport, part: Part,
                  result: ExtractionResult, check: Any) -> None:
    """Fill the check-pass fields and score the pre-check extraction."""
    report.check_pass_ran = True
    report.check_pass_ok = check.ok
    report.check_pass_error = check.error
    report.check_changed_fields = list(check.changed_fields)
    report.check_input_tokens = check.input_tokens
    report.check_output_tokens = check.output_tokens
    report.check_cache_read_tokens = check.cache_read_tokens
    report.check_cache_creation_tokens = check.cache_creation_tokens
    report.check_wall_seconds = round(check.wall_seconds, 2)
    if report.groundtruth_complete and result.extraction is not None:
        card = score_extraction(
            groundtruth=part.load_groundtruth(),
            extractor_output=result.extraction.model_dump(),
            part_slug=part.slug,
        )
        report.pre_check_score_total = round(card.total, 3)
        report.pre_check_geometric_pass_rate = round(card.geometric_pass_rate, 3)
        report.pre_check_passed = card.passed


def _build_part_report(part: Part, result: ExtractionResult) -> PartReport:
    report = PartReport(
        slug=part.slug, tier=part.tier,
        part_number=part.part_number,
        package_family=part.package_family,
        pin_count=part.pin_count,
        extraction_ok=result.ok,
        extraction_error=result.error,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        cache_read_tokens=result.cache_read_tokens,
        cache_creation_tokens=result.cache_creation_tokens,
        wall_seconds=result.wall_seconds,
        review_reasons=list(result.review_reasons),
        pages_sent=result.pages_sent,
        variant=result.variant,
    )
    if result.extraction is not None:
        report.extraction_json = result.extraction.model_dump()

    # Score when we have both extraction and (complete) groundtruth
    if not result.ok or result.extraction is None:
        return report
    # Said for unscored parts too: their groundtruth has no pads that would fail.
    if same_family(part.package_family, result.extraction.package_family,
                   part.pin_count) is False:
        report.review_reasons.append(
            f"wrong package: the corpus part is {part.package_family}, the extraction "
            f"is {result.extraction.package_family}")

    try:
        gt = part.load_groundtruth()
    except (FileNotFoundError, json.JSONDecodeError):
        return report
    report.has_groundtruth = True

    if not _groundtruth_is_complete(gt):
        return report
    report.groundtruth_complete = True

    card: ScoreCard = score_extraction(
        groundtruth=gt,
        extractor_output=result.extraction.model_dump(),
        part_slug=part.slug,
    )
    report.score_total = round(card.total, 3)
    report.score_passed = card.passed
    report.geometric_pass_rate = round(card.geometric_pass_rate, 3)
    report.pin_score_fraction = round(card.pin_score_fraction, 3)
    report.pin_count_match = card.pin_count_match
    report.has_negative_pins = card.has_negative_pins
    report.geometric_failures = len(card.geometric_failures())
    report.pin_failures = len(card.pin_failures())
    report.hard_failures = [d.label for d in card.hard_failures]
    built = check_built_footprint(result.extraction, gt)
    report.built_ok = built.built
    report.built_error = built.error
    report.built_matches = built.matches
    report.built_rotation_deg = built.rotation_deg
    report.built_problems = built.problems
    report.symbol = check_built_symbol(result.extraction, gt)
    report.package_right = next((d.passed for d in card.geometric_diffs
                                 if d.category == "package_family"), None)
    return report


# --- report emitters --------------------------------------------------------


def render_markdown(bench: BenchmarkResult) -> str:
    """Human-readable Markdown report.

    Shape: summary table → status breakdown → per-part detail sections.
    Grows linearly with corpus size without needing restructuring; at 100+
    parts the summary table still fits on screen and the detail sections
    are searchable.
    """
    lines: list[str] = []
    lines.append("# Phase 10b extractor — test report")
    lines.append("")
    lines.append(f"- **Model:** `{bench.model}`")
    lines.append(f"- **Started:** {bench.started_at}")
    lines.append(f"- **Finished:** {bench.finished_at}")
    lines.append(f"- **Wall time:** {bench.wall_seconds}s")
    lines.append(f"- **Parts run:** {bench.total_parts}")
    lines.append(f"- **Corpus:** `{bench.corpus_root}`")
    lines.append(f"- **Land-pattern check pass:** "
                 f"{'on' if bench.check_pass else 'off'}")
    lines.append("")

    # --- aggregate summary ---
    lines.append("## Summary")
    lines.append("")
    lines.append("| Status | Count |")
    lines.append("|---|---:|")
    for status in (
        "PASS", "FAIL",
        "NO_GROUNDTRUTH_PARTIAL", "NO_GROUNDTRUTH",
        "EXTRACT_FAILED",
    ):
        lines.append(f"| `{status}` | {bench.count(status)} |")
    scorable = len(bench.scorable_parts)
    if scorable:
        lines.append(f"| **Scored (pass / total)** | "
                     f"**{bench.count('PASS')} / {scorable}** "
                     f"({bench.pass_rate:.0%})|")
    lines.append("")

    # --- token + cost summary ---
    lines.append("## Token usage")
    lines.append("")
    lines.append("| Metric | Total |")
    lines.append("|---|---:|")
    lines.append(f"| Input tokens (fresh) | {bench.total_input_tokens:,} |")
    lines.append(f"| Output tokens | {bench.total_output_tokens:,} |")
    lines.append(f"| Cache read | {bench.total_cache_read_tokens:,} |")
    lines.append(f"| Cache creation | {bench.total_cache_creation_tokens:,} |")
    if bench.check_pass:
        lines.append(f"| Check pass input (all) | {bench.total_check_input_tokens:,} |")
        lines.append(f"| Check pass output | {bench.total_check_output_tokens:,} |")
    lines.append("")

    # --- per-part table ---
    lines.append("## Per-part results")
    lines.append("")
    lines.append(
        "| Slug | Tier | Status | Score | Geom | Pin | Built | Input/Output | Time | Error |"
    )
    lines.append(
        "|---|---|---|---:|---:|---:|---|---|---:|---|"
    )
    for p in bench.part_reports:
        score = f"{p.score_total:.2f}" if p.score_total is not None else "—"
        geom = f"{p.geometric_pass_rate:.0%}" if p.geometric_pass_rate is not None else "—"
        pin = f"{p.pin_score_fraction:.0%}" if p.pin_score_fraction is not None else "—"
        tokens = f"{p.input_tokens:,}/{p.output_tokens:,}"
        err = (p.extraction_error or "")[:60] if not p.extraction_ok else ""
        lines.append(
            f"| `{p.slug}` | {p.tier} | `{p.status}` | {score} | {geom} | "
            f"{pin} | {_built_cell(p)} | {tokens} | {p.wall_seconds:.1f}s | {err} |"
        )
    lines.append("")

    lines.extend(_render_reading_section(bench))
    if bench.check_pass:
        lines.extend(_render_check_section(bench))

    # --- FAIL + EXTRACT_FAILED detail sections ---
    failures = [p for p in bench.part_reports if p.status in ("FAIL", "EXTRACT_FAILED")]
    if failures:
        lines.append("## Failure details")
        lines.append("")
        for p in failures:
            lines.append(f"### `{p.slug}` — {p.status}")
            lines.append("")
            lines.append(f"- Part: `{p.part_number}` ({p.package_family})")
            if p.extraction_error:
                lines.append(f"- Extraction error: `{p.extraction_error}`")
            if p.score_total is not None:
                lines.append(f"- Score: {p.score_total:.2f} "
                             f"(geom {p.geometric_pass_rate:.0%}, "
                             f"pin {p.pin_score_fraction:.0%})")
                lines.append(f"- Pin count match: {p.pin_count_match}")
                lines.append(f"- Negative pins: {p.has_negative_pins}")
                lines.append(f"- Geometric failures: {p.geometric_failures}, "
                             f"pin failures: {p.pin_failures}")
                if p.hard_failures:
                    lines.append(f"- Failed checks: {_shortened(p.hard_failures)}")
                if p.built_error:
                    lines.append(f"- Footprint not built: {p.built_error}")
                if p.built_problems:
                    lines.append(f"- Built footprint: {_shortened(p.built_problems)}")
                if p.symbol.problems:
                    lines.append(f"- Built symbol: {_shortened(p.symbol.problems, 12)}")
            lines.append("")

    to_review = [p for p in bench.part_reports if p.review_reasons]
    if to_review:
        lines += ["## To review", ""]
        lines += [f"- `{p.slug}`: {reason}" for p in to_review for reason in p.review_reasons]
        lines.append("")

    return "\n".join(lines) + "\n"


def _built_cell(p: PartReport) -> str:
    """One word on the footprint built from the extraction."""
    if p.built_ok is None:
        return "—"
    if not p.built_ok:
        return "not built"
    return {True: "match", False: "differs", None: "built"}[p.built_matches]


def _shortened(items: list[str], most: int = 6) -> str:
    more = f"; and {len(items) - most} more" if len(items) > most else ""
    return "; ".join(items[:most]) + more


def _render_reading_section(bench: BenchmarkResult) -> list[str]:
    """What was read right, one column per thing that can go wrong by itself (#680).
    A part that gave no reading has no row and is named below the table; a
    module has no package name to judge."""
    def yes(v: bool | None) -> str:
        return {True: "yes", False: "NO", None: "—"}[v]

    parts = [p for p in bench.part_reports if p.symbol.pins]
    if not parts:
        return []
    pins = sum(p.symbol.pins for p in parts)
    packages = [p.package_right for p in parts if p.package_right is not None]
    lines = ["## What was read right", "", "| Part | Package | Pads | Pin names | Pin types |",
             "|---|---|---|---:|---:|"]
    lines += [f"| `{p.slug}` | {yes(p.package_right)} | {yes(bool(p.built_matches))} | "
              f"{p.symbol.names_right}/{p.symbol.pins} | {p.symbol.types_right}/{p.symbol.pins} |"
              for p in parts]
    lines.append(f"| **Total** | {sum(packages)}/{len(packages)} | "
                 f"{sum(p.built_matches is True for p in parts)}/{len(parts)} | "
                 f"{sum(p.symbol.names_right for p in parts)}/{pins} | "
                 f"{sum(p.symbol.types_right for p in parts)}/{pins} |")
    lines.append("")
    failed = [p.slug for p in bench.part_reports if not p.extraction_ok]
    if failed:
        lines += [f"Not in the table, because no reading came back: {', '.join(failed)}.", ""]
    return lines


def _render_check_section(bench: BenchmarkResult) -> list[str]:
    """Per-part before/after of the land-pattern check pass + the fields it
    changed (SR-3176)."""
    def pct(v: float | None) -> str:
        return f"{v:.0%}" if v is not None else "—"

    lines = ["## Land-pattern check pass", "",
             ("| Slug | Ran | OK | Geom before | Geom after | Pass before | "
              "Pass after | Fields changed | Error |"),
             "|---|---|---|---:|---:|---|---|---:|---|"]
    for p in bench.part_reports:
        err = (p.check_pass_error or "")[:60]
        lines.append(
            f"| `{p.slug}` | {p.check_pass_ran} | {p.check_pass_ok} | "
            f"{pct(p.pre_check_geometric_pass_rate)} | "
            f"{pct(p.geometric_pass_rate)} | {p.pre_check_passed} | "
            f"{p.score_passed} | {len(p.check_changed_fields)} | {err} |")
    lines.append("")
    for p in bench.part_reports:
        if not p.check_changed_fields:
            continue
        lines.append(f"### `{p.slug}` — {len(p.check_changed_fields)} field(s) changed")
        lines.append("")
        lines.extend(
            f"- `{c['field']}`: `{c.get('before')}` → `{c.get('after')}`"
            + (f" — {c['reason']}" if c.get("reason") else "")
            for c in p.check_changed_fields)
        lines.append("")
    return lines


def render_json(bench: BenchmarkResult) -> str:
    """Machine-readable snapshot of the entire run.

    Includes every extraction payload, per-part scores, and aggregate
    metrics so downstream tools can re-score, diff two runs, or chart
    progress without re-running the extractor.
    """
    doc: dict[str, Any] = {
        "schema_version": 1,
        "started_at": bench.started_at,
        "finished_at": bench.finished_at,
        "wall_seconds": bench.wall_seconds,
        "model": bench.model,
        "corpus_root": bench.corpus_root,
        "total_parts": bench.total_parts,
        "pass_rate": bench.pass_rate,
        "counts": {
            status: bench.count(status)
            for status in (
                "PASS", "FAIL",
                "NO_GROUNDTRUTH_PARTIAL", "NO_GROUNDTRUTH",
                "EXTRACT_FAILED",
            )
        },
        "token_usage": {
            "input": bench.total_input_tokens,
            "output": bench.total_output_tokens,
            "cache_read": bench.total_cache_read_tokens,
            "cache_creation": bench.total_cache_creation_tokens,
            "check_input": bench.total_check_input_tokens,
            "check_output": bench.total_check_output_tokens,
        },
        "check_pass": bench.check_pass,
        "parts": [asdict(p) for p in bench.part_reports],
    }
    return json.dumps(doc, indent=2, sort_keys=False) + "\n"


def write_reports(
    bench: BenchmarkResult, out_dir: Path | str,
    *, base_name: str = "extraction_report",
) -> dict[str, str]:
    """Write both Markdown and JSON reports to ``out_dir``. Return their paths."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    md_path = out / f"{base_name}.md"
    json_path = out / f"{base_name}.json"
    md_path.write_text(render_markdown(bench))
    json_path.write_text(render_json(bench))
    return {"md": str(md_path), "json": str(json_path)}

"""The one way to run ``kicad-cli pcb drc`` — with the board's own rules (SR-1202).

``kicad-cli pcb drc`` resolves a board's design rules from the **same-stem**
sidecars beside it: ``<board>.kicad_pro`` (net classes, clearances, severities)
and ``<board>.kicad_dru`` (custom rules). When they are absent it silently falls
back to KiCad's **built-in** defaults — a 0.2 mm default clearance and nothing
else — and reports violations against rules the board never declared. It does
not warn. Measured on ``main@a93ab25c`` with ``--severity-error``:

===========  =========  ==========================================
board        in place   detached from its ``.kicad_pro``
===========  =========  ==========================================
bq25622      0 errors   19 ``clearance`` (all cite 0.2000 mm)
tps61235     0 errors   4  ``clearance``
max38641     0 errors   39 ``clearance``
===========  =========  ==========================================

Every one of those is a phantom: the projects declare 0.15 mm and every actual
gap clears it. A different-stem ``.kicad_pro`` sitting in the same directory does
**not** count — measured, it changes nothing.

So "run DRC on a ``.kicad_pcb``" is not a well-defined operation unless the rules
travel with the board. That knowledge used to live in ``shutil.copy`` lines at
seven call sites (SR-1195 reported a wrong count precisely because one measurement
took the un-staged path). It lives here now.

Contract
--------

:func:`run_drc` refuses to grade a board whose rules it cannot find:

* the board has a same-stem ``.kicad_pro`` beside it → run, nothing staged;
* ``rules_from=`` names where the rules live (the original board, its
  ``.kicad_pro``, or the project directory) → the missing sidecars are copied
  next to the board for the run and removed again afterwards;
* anything else → :class:`DetachedBoardError` (SR-2410 — this used to WARN when
  ``rules_from`` was given but supplied no project, so ``rules_from=pcb`` on a
  bare board graded it under the built-in 0.2 mm defaults: a verdict against
  rules nobody chose, shipped behind a warning nobody read, SR-2386).

A ``.kicad_pro`` that is there and cannot be read (cut off, empty, no JSON object) is no
project either: KiCad grades the board under the same built-in defaults and says nothing.
It is refused as :class:`UnreadableProjectError` (#1046), whose way out is to restore it.

The way out is to MAKE the project: :func:`kicad_mcp.project_file.ensure_project_file`
(MCP ``ensure_project_file``) writes the ``.kicad_pro`` beside the board, copied
from ``rules_from`` or generated from a fab profile, and says what it wrote.

``allow_builtin_rules=True`` is the explicit opt-in for a caller that genuinely
wants KiCad's defaults (a synthetic footprint-compliance board has no project and
no opinion). It warns rather than refuses, so it can never lie in silence.

Pass ``rules_from=pcb`` (the board itself) to say "grade this where it lives,
under whatever sits beside it": the right declaration for a user-supplied board
that HAS a project; on a bare board it refuses like any other.

A ``.kicad_dru`` KiCad does not load is refused the same way (#848,
:class:`RulesFileNotLoadedError`): one typo and KiCad drops the whole file in
silence. :mod:`.dru_load` asks KiCad; ``design_rules["dru_loaded"]`` is its answer.
"""
from __future__ import annotations

import contextlib
import json
import logging
import re
import shutil
import warnings
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from . import dru_load
from .dru_load import DesignRulesError, RulesFileNotLoadedError
from .kicad_files import KiCadFileError, project_error
from .legacy_keys import with_old_keys
from .unrun_check import TOOL_FAILURES, unrun

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .cli import CliResult, KiCadCli

logger = logging.getLogger(__name__)

#: Sidecars kicad-cli reads by same stem. ``.kicad_pro`` carries the net classes
#: and clearances; ``.kicad_dru`` the custom rules (isolation spacing, keep-outs).
SIDECAR_EXTS: tuple[str, ...] = (".kicad_pro", ".kicad_dru")

PathLike = str | Path
#: Where a board's rules come from: one place, or several searched in order.
RulesSource = PathLike | Sequence[PathLike]


class DetachedBoardError(DesignRulesError):
    """A board was handed to DRC with no design rules and no declared origin.

    Raised instead of silently grading against KiCad's built-in defaults. Fix by
    putting the ``.kicad_pro`` beside the board, passing ``rules_from=`` the
    place it came from, or — if built-in defaults are genuinely what you want —
    ``allow_builtin_rules=True``.
    """

    code = "detached_board"
    fix = "ensure_project_file(pcb_path, rules_from=... | fab_profile=...)"


class UnreadableProjectError(DetachedBoardError):
    """The board's ``.kicad_pro`` is there and cannot be read (#1046). KiCad would take it
    for an empty one, so the board is as detached as with none."""

    code = "unreadable_project"
    fix = ("restore the .kicad_pro named in reason (git, the newest .bak, the last build), or "
           "move it away and run ensure_project_file(pcb_path, rules_from=... | fab_profile=...)")


#: Why a DRC / refill legitimately does not run (SR-3328): no kicad-cli, no file, a
#: timeout, a truncated report, a board with no project, or whose project or rules file KiCad drops.
#: Anything else is a defect.
DRC_COULD_NOT_RUN = (*TOOL_FAILURES, DesignRulesError, json.JSONDecodeError)


def detached_board_result(pcb: PathLike | None, exc: Exception) -> dict:
    """The structured refusal every MCP surface returns for a detached board
    (SR-2386 shape; SR-2410 makes it every DRC surface's), and for one whose rules
    file KiCad drops (#848): ``error`` and ``fix`` are the exception's own."""
    kind = exc if isinstance(exc, DesignRulesError) else DetachedBoardError
    return {"ok": False, "stage": "design_rules", "error": kind.code,
            "pcb_in": str(pcb) if pcb is not None else None, "reason": str(exc),
            "fix": kind.fix}


class BuiltinDesignRulesWarning(UserWarning):
    """DRC ran under KiCad's built-in defaults, not the board's own rules."""


@dataclass(frozen=True)
class DesignRules:
    """Which rule files are in force for one DRC run."""

    pcb: Path
    project: Path | None = None
    dru: Path | None = None
    #: sidecars this context copied in and will remove again
    staged: tuple[Path, ...] = field(default_factory=tuple)
    #: a KiCad 5 board (SR-2296): its netclasses and clearances live in the
    #: ``.kicad_pcb`` itself, and kicad-cli 10 enforces them with no project.
    rules_in_board: bool = False
    #: why the project beside the board is not in force: it cannot be read (#1046)
    unreadable: KiCadFileError | None = None

    @property
    def builtin(self) -> bool:
        """True when kicad-cli will fall back to its built-in defaults."""
        return self.project is None and not self.rules_in_board

    def to_dict(self) -> dict:
        return {
            "project": str(self.project) if self.project else None,
            "dru": str(self.dru) if self.dru else None,
            "staged": [str(p) for p in self.staged],
            "builtin_rules": self.builtin,
            "rules_in_board": self.rules_in_board,
        }


#: ``.kicad_pcb`` format versions before KiCad 6 (which moved the design rules out
#: of the board into ``.kicad_pro``) — KiCad 5.x writes 20171130.
_FIRST_PROJECT_RULES_VERSION = 20200000
_PCB_VERSION_RE = re.compile(rb"^\(kicad_pcb\s+\(version\s+(\d+)\)")


def rules_in_board(pcb: PathLike) -> bool:
    """True for a pre-KiCad-6 board, whose rules are part of the board file.

    Measured on kicad-cli 10.0.0 (SR-2296): a KiCad 5 board with no ``.kicad_pro``
    whose in-file Default netclass clearance is raised to 5 mm reports 156
    ``clearance`` violations; the unedited board reports none. The rules ARE in
    force — warning that built-in defaults apply would be false.
    """
    try:
        with open(pcb, "rb") as fh:
            m = _PCB_VERSION_RE.match(fh.read(64))
    except OSError:
        return False
    return bool(m) and int(m.group(1)) < _FIRST_PROJECT_RULES_VERSION


def sidecar_sources(
    rules_from: RulesSource, exts: Sequence[str] = SIDECAR_EXTS
) -> dict[str, Path]:
    """Map ``".kicad_pro"``/``".kicad_dru"`` to the files ``rules_from`` provides.

    Each source may be a ``.kicad_pcb``, a ``.kicad_pro``, any file whose stem
    names the project, or a directory holding exactly one project. A sequence of
    sources is searched in order and the FIRST hit wins **per extension** — the
    routed-copy case, where the ``.kicad_pro`` is already beside the copy but the
    ``.kicad_dru`` only exists beside the original. Only files that exist are
    returned.
    """
    if isinstance(rules_from, (str, Path)):
        candidates: list[Path] = [Path(rules_from)]
    else:
        candidates = [Path(p) for p in rules_from]
    out: dict[str, Path] = {}
    for cand_src in candidates:
        if cand_src.is_dir():
            pros = sorted(cand_src.glob("*.kicad_pro"))
            if len(pros) != 1:
                continue
            src = pros[0]
        else:
            src = cand_src
        for ext in exts:
            if ext in out:
                continue
            cand = src.with_suffix(ext)
            if cand.is_file():
                out[ext] = cand
    return out


def board_project(pcb: PathLike) -> Path | None:
    """The ``.kicad_pro`` kicad-cli will read for ``pcb``, or ``None``.

    Same-stem sibling only — that is the whole of KiCad's resolution rule, and
    the reason a differently-named project in the same directory does not help.
    """
    cand = Path(pcb).with_suffix(".kicad_pro")
    return cand if cand.is_file() else None


def stage_design_rules(
    pcb: PathLike, *, rules_from: RulesSource, exts: Sequence[str] = SIDECAR_EXTS
) -> list[Path]:
    """Copy ``pcb``'s missing same-stem sidecars in from ``rules_from`` and LEAVE
    them there. Returns the paths written (empty when nothing was missing).

    The durable form of :func:`board_design_rules`, for a staged board that has
    to keep looking like a project after the call — a routed copy that later
    steps read, import into, and ship. A sidecar already beside ``pcb`` is never
    overwritten. Narrow ``exts`` to stage only some of them.
    """
    pcb = Path(pcb)
    written: list[Path] = []
    for ext, src in sidecar_sources(rules_from, exts).items():
        dest = pcb.with_suffix(ext)
        if dest.exists() or src.resolve() == dest.resolve():
            continue
        shutil.copy(src, dest)
        written.append(dest)
    return written


def carry_project(out_pcb: PathLike, origin: PathLike) -> dict:
    """Give a board a tool wrote FROM ``origin`` the project ``origin`` has (SR-3263).

    Every board-writing tool that saves a new ``.kicad_pcb`` beside (or away
    from) its input calls this on the file it wrote, so the next tool in a chain
    — DRC, a refill, another writer's verification — finds a ``.kicad_pro``
    instead of raising :class:`DetachedBoardError`. ``generate_antenna_keepout``
    used to write ``<stem>.keepout.kicad_pcb`` bare, and ``generate_rf_fence``
    on it refused until the agent called ``ensure_project_file`` by hand.

    The same copy ``ensure_project_file(out_pcb, rules_from=origin)`` makes
    (:func:`stage_design_rules`): a sidecar already beside ``out_pcb`` — a
    ``.kicad_dru`` the tool wrote itself — is never overwritten, and a board
    written over its own input is left alone. Returns ``{project, written}``:
    the ``.kicad_pro`` now beside ``out_pcb`` (``None`` when ``origin`` had
    none either — the output is then exactly as detached as the input) and the
    paths this call created.
    """
    written = stage_design_rules(out_pcb, rules_from=origin)
    project = board_project(out_pcb)
    return {"project": str(project) if project else None,
            "written": [str(p) for p in written]}


def _rules_beside(pcb: Path, staged: Sequence[Path] = ()) -> DesignRules:
    """The rules kicad-cli will grade ``pcb`` under, from the files beside it now. A project
    that cannot be read is none, and then nothing is said about rules in the board."""
    project = board_project(pcb)
    why = project_error(project) if project else None
    dru = pcb.with_suffix(".kicad_dru")
    return DesignRules(
        pcb=pcb, project=None if why else project, dru=dru if dru.is_file() else None,
        staged=tuple(staged), rules_in_board=project is None and rules_in_board(pcb),
        unreadable=why)


@contextmanager
def board_design_rules(
    pcb: PathLike,
    *,
    rules_from: RulesSource | None = None,
    allow_builtin_rules: bool = False,
    what: str = "DRC",
) -> Iterator[DesignRules]:
    """Make ``pcb``'s design rules readable by kicad-cli for the duration.

    Stages whichever same-stem sidecars are missing from ``rules_from``, removes
    exactly what it staged on the way out (so a caller's own copies and the
    user's tree are never touched), and enforces the contract in the module
    docstring. See :func:`run_drc`.
    """
    pcb = Path(pcb)
    staged: list[Path] = []
    try:
        if rules_from is not None:
            staged = stage_design_rules(pcb, rules_from=rules_from)

        rules = _rules_beside(pcb, staged)
        if rules.builtin:
            _no_rules(rules, rules_from, allow_builtin_rules, what)
        yield rules
    finally:
        _unstage(staged)


def require_design_rules(
    pcb: PathLike,
    *,
    rules_from: RulesSource | None = None,
    allow_builtin_rules: bool = False,
    what: str = "autoroute",
) -> list[Path]:
    """Refuse to ROUTE a board no project governs (SR-2386); stage what it lacks.

    Stricter than :func:`board_design_rules`, on purpose. A grader that is told
    ``rules_from=<the board itself>`` may honestly grade a bare board where it
    lives; a router may not: everything downstream of it (the DSN's net classes,
    the refill, the shipped verdict) is computed against whatever project sits
    beside the input, so a ``rules_from`` that supplies none is no declaration at
    all. Round 7 of SR-1792 shipped two boards routed and graded that way (one at
    856 DRC violations against its own project) behind a warning nobody read.

    ``rules_from`` names where the rules live; its missing sidecars are copied
    beside ``pcb`` and LEFT there (:func:`stage_design_rules`) so the routed board
    downstream is a project too. Returns the paths written. Raises
    :class:`DetachedBoardError` when, after that, kicad-cli would still read the
    built-in defaults — unless ``allow_builtin_rules`` (warns instead). A KiCad 5
    board carries its rules in the file and passes (SR-2296).
    """
    pcb = Path(pcb)
    staged = stage_design_rules(pcb, rules_from=rules_from) if rules_from is not None else []
    rules = _rules_beside(pcb)
    if rules.builtin:
        try:
            _no_rules(rules, rules_from, allow_builtin_rules, what, strict=True)
        except DetachedBoardError:
            _unstage(staged)            # a lone .kicad_dru helps nobody; leave no trace
            raise
    dru = pcb.with_suffix(".kicad_dru")
    if dru.is_file():                   # #848: before minutes of routing, not after
        with contextlib.suppress(FileNotFoundError):    # no kicad-cli: the route will say so
            try:
                dru_load.check_loaded(pcb, dru, _resolve_cli(None))
            except RulesFileNotLoadedError:
                _unstage(staged)
                raise
    return staged


def require_readable_project(pcb: PathLike, *, allow_builtin_rules: bool = False,
                             what: str = "autoroute") -> None:
    """Refuse a board whose ``.kicad_pro`` is there and cannot be read, before a router's
    staging step parses it (#1061). ``allow_builtin_rules`` warns instead: the caller then
    goes on as with no project. A board with none is :func:`require_design_rules`'s to refuse."""
    rules = _rules_beside(Path(pcb))
    if rules.unreadable:
        _no_rules(rules, None, allow_builtin_rules, what)


def _unstage(staged: Sequence[Path]) -> None:
    """Remove copies this module made; one already gone is not a failure."""
    for path in staged:
        with contextlib.suppress(OSError):
            path.unlink()


def _no_rules(
    rules: DesignRules,
    rules_from: RulesSource | None,
    allow_builtin_rules: bool,
    what: str,
    *,
    strict: bool = False,
) -> None:
    """Refuse (or, with ``allow_builtin_rules``, warn loudly) when no project
    file governs the board. ``strict`` is kept for :func:`require_design_rules`'
    callers; since SR-2410 every path refuses."""
    pcb, why = rules.pcb, rules.unreadable
    head = (
        f"{what} on {pcb.name}: no design rules — there is no "
        f"{pcb.with_suffix('.kicad_pro').name} beside it"
    )
    if why:
        copied = f" (copied from {rules_from})" if why.path in rules.staged else ""
        head = f"{what} on {pcb.name}: no design rules — {str(why).rstrip('.')}{copied}"
    elif rules_from is not None:
        where = (str(rules_from) if isinstance(rules_from, (str, Path))
                 else ", ".join(str(p) for p in rules_from))
        head += f" and none at {where}"
    consequence = (
        "kicad-cli would fall back to KiCad's BUILT-IN defaults (0.2 mm "
        "clearance), which invents violations against rules the board never "
        "declared"
    )
    if why and not allow_builtin_rules:
        refusal = (f"{head}. {consequence}. Restore it, or move it away and make a new one "
                   "with ensure_project_file, or pass allow_builtin_rules=True if built-in "
                   "defaults are genuinely what you want.")
        raise UnreadableProjectError(refusal)
    if not allow_builtin_rules:
        refusal = (
            f"{head}. {consequence}. Make the project with ensure_project_file("
            f"pcb, rules_from=<the board/project it came from> or fab_profile=<key>), "
            f"pass rules_from=<the board/project it came from>, or pass "
            f"allow_builtin_rules=True if built-in defaults are genuinely what you want."
        )
        raise DetachedBoardError(refusal)
    msg = f"{head}, so {consequence}."
    logger.warning(msg)
    warnings.warn(msg, BuiltinDesignRulesWarning, stacklevel=4)


def _check_rules_file(pcb: PathLike, cli: KiCadCli) -> dict:
    """The ``dru_*`` keys of ``design_rules`` (#848): did KiCad load the custom rules, and
    which names in them match nothing on the board. Raises
    :class:`RulesFileNotLoadedError` when KiCad drops the file."""
    dru = Path(pcb).with_suffix(".kicad_dru")
    if not dru.is_file():
        return {}
    out = dru_load.check_loaded(pcb, dru, cli)
    said = []
    if out["dru_loaded"] is None:
        said.append(f"DRC on {Path(pcb).name}: could not tell whether KiCad loads {dru.name} "
                    f"({out['dru_not_checked']}); it drops a file it cannot read in silence")
    try:
        rows = dru_load.unmatched_names(pcb, dru)
    except Exception as exc:
        out["dru_names"] = unrun(exc, expected=(OSError,), what="names in the rules file")
        rows = []
    if rows:
        out["dru_unmatched"] = rows
        more = f" (and {len(rows) - 3} more)" if len(rows) > 3 else ""
        said.append("; ".join(r["message"] for r in rows[:3]) + more)
    for msg in said:
        logger.warning(msg)
        warnings.warn(msg, stacklevel=4)
    if said:
        out["dru_warnings"] = said
    return out


def _resolve_cli(cli: KiCadCli | None) -> KiCadCli:
    if cli is not None:
        return cli
    from .cli import KiCadCli

    return KiCadCli()


def run_drc(
    pcb: PathLike,
    *,
    cli: KiCadCli | None = None,
    report_path: PathLike | None = None,
    severity: str = "all",
    schematic_parity: bool = True,
    rules_from: RulesSource | None = None,
    allow_builtin_rules: bool = False,
    refill_zones: bool = False,
) -> CliResult:
    """Run ``kicad-cli pcb drc`` under the board's OWN design rules.

    The single entry point for DRC in this package — ``KiCadCli.drc`` delegates
    here, so there is one implementation of the staging contract and one place
    the refusal lives. Returns the usual :class:`~kicad_mcp.cli.CliResult`, with
    ``design_rules`` recording which project/dru were in force.

    Args:
        pcb: the board to grade.
        cli: an existing :class:`~kicad_mcp.cli.KiCadCli` (one is made if omitted).
        report_path: JSON report destination; defaults to ``<pcb>.drc.json``.
        severity: ``all`` | ``error`` | ``warning`` — passed straight through.
        schematic_parity: add ``--schematic-parity`` (needs the ``.kicad_sch``).
        rules_from: where this board's rules live — the original ``.kicad_pcb``,
            its ``.kicad_pro``, or the project directory. Missing sidecars are
            staged beside ``pcb`` for the run and removed afterwards. Pass the
            board itself to grade it in place under whatever sits beside it.
        allow_builtin_rules: explicit opt-in to KiCad's built-in defaults when no
            project can be found. Warns; never silent.
        refill_zones: add ``--refill-zones`` (refilled in memory for the check;
            the board file is NOT saved) — what a fab plot sees (SR-2288).

    Raises:
        DetachedBoardError: no project beside the board, no ``rules_from``, and
            no ``allow_builtin_rules``.
        UnreadableProjectError: the project is there and cannot be read (#1046).
        RulesFileNotLoadedError: KiCad does not load the ``.kicad_dru`` (#848).
    """
    cli = _resolve_cli(cli)
    parity_skipped = None
    if schematic_parity:
        from .legacy_schematic import legacy_sibling
        legacy = legacy_sibling(pcb)
        if legacy is not None:
            # kicad-cli 10.0.0 SEGFAULTS (rc 139, no report) on --schematic-parity
            # when the board's schematic is a KiCad 5 legacy .sch (SR-2296); and that
            # sheet's symbols never link, so there is nothing to compare anyway.
            schematic_parity = False
            parity_skipped = (
                f"{legacy.name} is a KiCad 5 legacy schematic: kicad-cli 10 crashes "
                "on --schematic-parity against it and links none of its symbols, "
                "so DRC ran without parity")
            logger.warning("DRC on %s: %s", Path(pcb).name, parity_skipped)
    with board_design_rules(
        pcb,
        rules_from=rules_from,
        allow_builtin_rules=allow_builtin_rules,
        what="DRC",
    ) as rules:
        dru_check = _check_rules_file(pcb, cli)
        res = cli._drc_raw(
            pcb,
            report_path=report_path,
            severity=severity,
            schematic_parity=schematic_parity,
            refill_zones=refill_zones,
        )
        res.legacy_npth = _legacy_npth_check(
            pcb, res, cli, severity=severity, refill_zones=refill_zones)
    _declared_short_check(pcb, res, severity)
    res.design_rules = {**rules.to_dict(), **dru_check}
    res.parity_skipped = parity_skipped
    return res


def _legacy_npth_check(pcb: PathLike, res: CliResult, cli: KiCadCli, *,
                       severity: str, refill_zones: bool) -> dict | None:
    """DRC the ``F&B.Cu`` NPTH pads the way KiCad 10 saves them (SR-2727).

    Loaded from the legacy token, kicad-cli 10.0.0 checks no inner-layer hole
    clearance for them, so a pour drawn straight across the hole passes. When the
    board has such pads, DRC a copy with them written ``*.Cu`` (no parity: the copy
    has no schematic) and merge the violations that only the copy shows and that
    name one of those pads into ``res.report`` (and its file). ``None`` = no such
    pads; must run while the board's rule sidecars are beside it."""
    import tempfile

    from . import npth_layers
    uuids = npth_layers.legacy_npth_pads(pcb)
    if not uuids or res.report is None:
        return None
    out: dict = {"pads": uuids, "checked": False, "hidden_violations": 0}
    with tempfile.TemporaryDirectory(prefix="npth_2727_") as tmp:
        copy = npth_layers.normalized_copy(pcb, tmp)
        chk = cli._drc_raw(copy, report_path=Path(tmp) / "npth.drc.json", severity=severity,
                           schematic_parity=False, refill_zones=refill_zones)
    if chk.report is None:
        out["reason"] = f"normalised-copy DRC gave no report: {chk.stderr[-300:]}"
        return out
    hidden = npth_layers.hidden_violations(res.report, chk.report, uuids)
    out.update(checked=True, hidden_violations=len(hidden))
    if hidden:
        res.report.setdefault("violations", []).extend(
            with_old_keys({**v, "silkrein_note": "legacy F&B.Cu NPTH pad, seen as *.Cu"})
            for v in hidden)
        if res.artifacts:
            Path(res.artifacts[0]).write_text(json.dumps(res.report, indent=2))
        msg = (f"DRC on {Path(pcb).name}: {len(hidden)} violation(s) at {len(uuids)} "
               "F&B.Cu NPTH pad(s) that kicad-cli misses on the legacy token and reports "
               "once the pads read *.Cu, as KiCad 10 saves them -- merged into the report. "
               "A refill (refill_zones) carves the pours clear of the holes.")
        logger.warning(msg)
        warnings.warn(msg, stacklevel=3)
    return out


def _declared_short_check(pcb: PathLike, res: CliResult, severity: str) -> None:
    """Merge the different-net contacts that kicad-cli re-nets away (SR-3375, SR-3400,
    SR-3401).

    kicad-cli gives copper whose net has no pad in its cluster the net of whatever
    it touches, so two netted ``gr_poly`` that abut, or a pad-less track crossing
    another net's track, pass with nothing reported. :mod:`.drc_graphic_shorts`
    (copper graphics), :mod:`.drc_track_shorts` (tracks, vias, pads) and
    :mod:`.drc_nonet_chains` (two nets joined through copper with no net) check
    that geometry by the nets the file declares, off one parse of the board, and
    the contacts KiCad did not report join ``res.report`` (and its file) as
    ``shorting_items`` errors. Sets ``res.graphic_shorts`` / ``res.track_shorts`` /
    ``res.chain_shorts``; all stay ``None`` with no report or on a warnings-only
    run."""
    if res.report is None or severity == "warning":
        return
    from . import drc_track_shorts
    try:
        out = drc_track_shorts.merge_into_report(
            pcb, res.report, res.artifacts[0] if res.artifacts else None)
    except Exception as exc:
        res.graphic_shorts = unrun(
            exc, expected=(OSError,), what="declared-net short check")
        res.track_shorts = dict(res.graphic_shorts)
        res.chain_shorts = dict(res.graphic_shorts)
        return
    res.graphic_shorts, res.track_shorts = out["graphic"], out["track"]
    res.chain_shorts = out["chain"]
    for n, what in ((out["graphic"]["shorts"], "through a copper graphic"),
                    (out["track"]["shorts"], "between tracks, vias and pads"),
                    (out["chain"]["shorts"], "through a chain of no-net copper")):
        if n:
            msg = (f"DRC on {Path(pcb).name}: {n} short(s) between different nets {what} "
                   "that kicad-cli does not report (it re-nets copper whose net has no "
                   "pad) -- merged into the report as shorting_items")
            logger.warning(msg)
            warnings.warn(msg, stacklevel=3)


def run_refill_zones(
    pcb: PathLike,
    *,
    cli: KiCadCli | None = None,
    rules_from: RulesSource | None = None,
    allow_builtin_rules: bool = False,
) -> CliResult:
    """Refill copper pours in place (``drc --refill-zones --save-board``).

    Same rule-staging contract as :func:`run_drc`, and for the same reason: the
    fill is computed against the netclass clearances, so filling a sub-default
    board under KiCad's 0.2 mm default voids real copper into fragments and
    phantom-reports the plane's pads as unconnected.

    ``res.zone_fills`` compares every zone's fill before and after (SR-2698): KiCad's
    filler is not reproducible run to run, so read ``copper_changed`` and the
    ``changed`` rows, not a text diff of the saved board.

    Zones that share an id are each given their own first, or KiCad never finishes
    (:mod:`.zone_ids`): ``res.zone_ids`` and a warning say so, and a refill that fails
    leaves the file as it was.
    """
    from . import zone_ids
    cli = _resolve_cli(cli)
    with board_design_rules(
        pcb,
        rules_from=rules_from,
        allow_builtin_rules=allow_builtin_rules,
        what="zone refill",
    ) as rules:
        dru_check = _check_rules_file(pcb, cli)
        before = via_nets(pcb)
        with zone_ids.distinct_ids(pcb) as ids:
            fills_before = _read_fills(pcb)
            res = _refill_normalized(pcb, cli)
            ids["keep"] = getattr(res, "ok", True)
        res.zone_ids = zone_ids.record(ids["new_ids"], board_changed=ids["keep"])
    res.design_rules = {**rules.to_dict(), **dru_check}
    _declared_short_check(pcb, res, "error")
    res.zone_fills = _fill_delta(fills_before, pcb) if getattr(res, "ok", True) else None
    res.renetted_vias = renetted_vias(before, via_nets(pcb))
    if res.zone_ids and res.zone_ids["board_changed"]:
        msg = zone_ids.changed_warning(Path(pcb).name, res.zone_ids["renumbered"])
        logger.warning(msg)
        warnings.warn(msg, stacklevel=2)
    if res.renetted_vias:
        msg = (f"zone refill of {Path(pcb).name} CHANGED the net of "
               f"{len(res.renetted_vias)} via(s), e.g. {res.renetted_vias[0]} — the "
               "board most likely carried stale zone fills; strip them "
               "(strip_tracks_and_vias drops them by default) and re-route")
        logger.warning(msg)
        warnings.warn(msg, stacklevel=2)
    return res


def _refill_normalized(pcb: PathLike, cli: KiCadCli) -> CliResult:
    """Refill-and-save with the ``F&B.Cu`` NPTH pads already written ``*.Cu`` (SR-2727).

    KiCad 10's save makes that rewrite itself, but only AFTER filling against the
    legacy reading -- pours across the holes -- so the next refill would carve
    them. Rewriting first makes the first refill the carved, DRC-clean one. The
    original bytes come back if the refill fails (nothing was saved)."""
    from . import npth_layers
    original = Path(pcb).read_text() if npth_layers.legacy_npth_pads(pcb) else None
    uuids = npth_layers.normalize(pcb) if original is not None else []
    res = cli._refill_zones_raw(pcb)
    if uuids and not getattr(res, "ok", True):
        Path(pcb).write_text(original)
    res.legacy_npth = {"pads": uuids, "normalized": bool(uuids)} if uuids else None
    return res


def _read_fills(pcb: PathLike) -> dict | tuple[dict]:
    """The board's zone fills before a refill, or ``(the un-run record,)``."""
    from .zone_fill_diff import read_zone_fills
    try:
        return read_zone_fills(Path(pcb))
    except Exception as exc:  # best-effort, never a reason to fail a refill
        return (unrun(exc, expected=(OSError,), what="zone-fill read before a refill"),)


def _fill_delta(before: dict | tuple[dict] | str, pcb: PathLike) -> dict:
    """What the refill did to each zone's fill, tolerant to filler jitter (SR-2698)."""
    from .zone_fill_diff import compare_zone_fills
    if isinstance(before, tuple):
        return before[0]
    if isinstance(before, str):
        return {"checked": False, "reason": before}
    try:
        return compare_zone_fills(before, Path(pcb))
    except Exception as exc:
        return unrun(exc, expected=(OSError,), what="zone-fill delta of a refill")


_VIA_BLOCK_RE = re.compile(r"^\t\(via\b.*?^\t\)", re.DOTALL | re.MULTILINE)
_NET_TABLE_RE = re.compile(r'^\t\(net (\d+) "((?:[^"\\]|\\.)*)"\)', re.MULTILINE)
_VIA_NET_RE = re.compile(r'\(net (?:(\d+)|"((?:[^"\\]|\\.)*)")')
_VIA_AT_RE = re.compile(r"\(at (-?[\d.]+) (-?[\d.]+)\)")
_VIA_UUID_RE = re.compile(r'\(uuid "([^"]+)"\)')


def via_nets(pcb: PathLike) -> dict[str, str]:
    """``{via key: net name}`` for every top-level via of a ``.kicad_pcb`` (SR-1753).

    The key is the via's uuid, or its position when it has none. The net is
    resolved whether the file writes it as a code (``(net 45)``, KRT's output,
    looked up in the board's ``(net N "name")`` table) or as a name
    (``(net "GND")``, KiCad 10's own save). Returns ``{}`` for a missing or
    unreadable file: the check is best-effort, never a reason to fail a refill."""
    try:
        text = Path(pcb).read_text(errors="replace")
    except OSError:
        return {}
    table = dict(_NET_TABLE_RE.findall(text))
    out: dict[str, str] = {}
    for block in _VIA_BLOCK_RE.findall(text):
        net = _VIA_NET_RE.search(block)
        if not net:
            continue
        name = table.get(net.group(1), f"#{net.group(1)}") if net.group(1) else net.group(2)
        uuid = _VIA_UUID_RE.search(block)
        at = _VIA_AT_RE.search(block)
        key = uuid.group(1) if uuid else (f"{float(at.group(1)):.4f},{float(at.group(2)):.4f}"
                                          if at else None)
        if key:
            out[key] = name
    return out


def renetted_vias(before: dict[str, str], after: dict[str, str]) -> list[dict]:
    """The vias present in both snapshots whose net differs."""
    return [{"via": k, "before": before[k], "after": after[k]}
            for k in sorted(before.keys() & after.keys()) if before[k] != after[k]]

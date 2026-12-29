"""Thin structured wrapper around `kicad-cli`.

Every high-level method returns a :class:`CliResult` with stdout/stderr/returncode,
plus a parsed JSON `report` (for erc/drc) or an `artifacts` list of produced files.
"""
from __future__ import annotations

import csv
import json
import os
import shutil
import subprocess
import tempfile
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .run_report import clear_report

DEFAULT_MAC_PATH = "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"

# Bounded retry for transient kicad-cli *launch* failures (Windows spawn races
# under Defender + high process concurrency — WinError 232 and friends). Small
# enough to be invisible on the happy path; see KiCadCli._run.
_LAUNCH_RETRIES = 4
_LAUNCH_BACKOFF = 0.25  # seconds, ×(attempt+1)

_CLI_TIMEOUT_S = 600.0


def _cli_timeout_s() -> float:
    """Wall-clock ceiling for a single ``kicad-cli`` invocation, in seconds.

    Backs every erc/drc/export/render call. 600s (10 min) is generous — long
    enough for a gerber/STEP export or a DRC pass on a large board — while still
    bounding an infinite hang so a wedged kicad-cli can't freeze the single
    stdio MCP server forever. Override with ``KICAD_MCP_CLI_TIMEOUT_S`` for
    unusually slow installs / huge boards; a malformed value falls back to the
    default rather than crashing the server.
    """
    raw = os.environ.get("KICAD_MCP_CLI_TIMEOUT_S")
    if raw:
        try:
            val = float(raw)
            if val > 0:
                return val
        except ValueError:
            pass
    return _CLI_TIMEOUT_S


# POSIX fallback locations checked after PATH. Windows installs live under
# versioned Program Files dirs and are enumerated dynamically (see
# ``_windows_fallback_paths``) since the version is not known ahead of time.
# KICAD_BIN env var overrides all heuristics for callers with non-standard
# installs (custom-built KiCad, Snap with a quirky mount, etc.).
_POSIX_FALLBACK_PATHS = (
    DEFAULT_MAC_PATH,
    "/usr/bin/kicad-cli",
    "/usr/local/bin/kicad-cli",
    "/opt/kicad/bin/kicad-cli",
    "/snap/bin/kicad-cli",
)


def _version_sort_key(path: Path) -> tuple:
    """Sort key that orders a ``.../KiCad/<ver>/bin/kicad-cli.exe`` path by
    its numeric version, newest first. ``<ver>`` is the grandparent dir name
    (e.g. ``10.0``, ``9.0``). Non-numeric components sort last so a stray dir
    never shadows a real versioned install."""
    ver_dir = path.parent.parent.name  # <ver> in <ver>/bin/kicad-cli.exe
    parts = []
    for comp in ver_dir.split("."):
        parts.append((0, int(comp)) if comp.isdigit() else (1, 0))
    return tuple(parts)


def _windows_fallback_paths() -> list[str]:
    """Enumerate installed ``kicad-cli.exe`` under the standard Windows
    install roots, newest KiCad version first.

    KiCad installs to ``<ProgramFiles>\\KiCad\\<major.minor>\\bin`` (system) or
    ``<LocalAppData>\\Programs\\KiCad\\<major.minor>\\bin`` (per-user). The
    version dir is ``major.minor`` (``10.0``), so any 10.0.x patch resolves
    through the same path — no pin. Globbing keeps this generic across future
    KiCad versions installed side by side; results are version-sorted so the
    newest wins.
    """
    import os

    roots: list[Path] = []
    for env_var, subdir in (
        ("ProgramFiles", "KiCad"),
        ("ProgramFiles(x86)", "KiCad"),
        ("ProgramW6432", "KiCad"),
        ("LocalAppData", "Programs/KiCad"),
    ):
        base = os.environ.get(env_var)
        if base:
            roots.append(Path(base) / subdir)

    found: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        if not root.is_dir():
            continue
        for cli in root.glob("*/bin/kicad-cli.exe"):
            key = str(cli).lower()
            if cli.is_file() and key not in seen:
                seen.add(key)
                found.append(cli)

    found.sort(key=_version_sort_key, reverse=True)
    return [str(p) for p in found]


class KiCadCliNotFoundError(FileNotFoundError):
    """No ``kicad-cli`` binary resolves on this machine (SR-3332).

    A ``FileNotFoundError`` so every existing ``except FileNotFoundError``
    around :func:`find_kicad_cli` keeps working; its own type so the MCP
    boundary can say WHAT is missing instead of reporting a bad input path."""

    missing = "kicad-cli"


def find_kicad_cli() -> str:
    """Return a usable path to the kicad-cli binary.

    Resolution order: ``$KICAD_BIN`` env var → ``shutil.which("kicad-cli")``
    on PATH → conventional install paths. On POSIX those are the macOS app
    bundle, ``/usr/bin``, ``/usr/local/bin``, ``/opt/kicad/bin``, and Snap; on
    Windows the versioned ``Program Files\\KiCad\\<ver>\\bin`` (and per-user)
    installs, newest version first. Raises ``FileNotFoundError`` with an
    install hint when none resolve.
    """
    import os

    env = os.environ.get("KICAD_BIN")
    if env and Path(env).is_file():
        return env

    # shutil.which honors PATHEXT on Windows, so "kicad-cli" resolves the .exe
    # when KiCad's bin is on PATH.
    on_path = shutil.which("kicad-cli")
    if on_path:
        return on_path

    fallbacks = (
        _windows_fallback_paths() if os.name == "nt" else _POSIX_FALLBACK_PATHS
    )
    for cand in fallbacks:
        if Path(cand).is_file():
            return cand

    raise KiCadCliNotFoundError(
        "kicad-cli not found on PATH or at conventional install paths. "
        "Install KiCad, set $KICAD_BIN, or pass binary=... to KiCadCli()."
    )


def _strip_mcp_columns(csv_path: Path) -> None:
    """Drop ``MCP_*``-prefixed columns from a kicad-cli BOM CSV in place.

    Phase 4c-text-2 Decision #5 implementation. The agent uses
    ``MCP_PlacementHint`` / ``MCP_Criticality`` etc. as internal
    metadata; surfacing those columns to the BOM consumer (vendor /
    contract manufacturer) leaks design IP and clutters the diff.

    Best-effort: malformed / empty / non-CSV files are left untouched
    silently. kicad-cli's BOM templates vary in delimiter (``,`` vs
    ``;``), quoting, and presence of a header row; the ``csv`` module
    autodetects via ``Sniffer`` with a comma fallback.
    """
    try:
        raw = csv_path.read_text()
    except OSError:
        return
    if not raw.strip():
        return
    try:
        dialect = csv.Sniffer().sniff(raw[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.reader(raw.splitlines(), dialect=dialect))
    if not rows or not rows[0]:
        return
    header = rows[0]
    keep_cols = [
        i for i, col in enumerate(header) if not str(col).startswith("MCP_")
    ]
    if len(keep_cols) == len(header):
        return  # nothing to strip
    filtered = [[row[i] if i < len(row) else "" for i in keep_cols] for row in rows]
    with csv_path.open("w", newline="") as fh:
        writer = csv.writer(fh, dialect=dialect)
        writer.writerows(filtered)


#: Passed on EVERY ``kicad-cli pcb drc`` this package runs (SR-3423). Without
#: ``--all-track-errors`` KiCad's copper test leaves a track or via at the first
#: clearance / short it finds on it, so a via whose ring meets two pads of two
#: nets is reported against one of them and the list an agent fixes from is short
#: by the other. With it every colliding pair is named (and a via short also
#: carries its ``hole_clearance``), so the error COUNT of a board that already
#: fails rises; a board with no copper error gains nothing.
DRC_COMPLETENESS_ARGS: tuple[str, ...] = ("--all-track-errors",)


@dataclass
class CliResult:
    returncode: int
    stdout: str
    stderr: str
    command: list[str] = field(default_factory=list)
    report: Optional[dict] = None
    artifacts: list[Path] = field(default_factory=list)
    #: DRC/refill only (SR-1202): which ``.kicad_pro`` / ``.kicad_dru`` were in
    #: force, what was staged for the run, and whether KiCad's built-in defaults
    #: were used. ``None`` for every other kicad-cli call.
    design_rules: dict | None = None
    #: Refill only (SR-1753): vias whose NET the refill-and-save changed,
    #: ``[{"via": key, "before": net, "after": net}]``. An empty list means
    #: checked and clean; ``None`` means not checked.
    renetted_vias: list | None = None
    #: DRC only (SR-2296): why ``--schematic-parity`` was NOT passed although it was
    #: asked for. ``None`` when parity ran as requested (or was never asked for).
    parity_skipped: str | None = None
    #: Refill only (SR-2698): :func:`kicad_mcp.zone_fill_diff.compare_zone_fills` of
    #: the board before vs after — per-zone ``identical`` / ``jitter`` / ``changed``,
    #: so a refill that moved no copper reads ``copper_changed: false`` although
    #: KiCad's filler rewrote some point lists. ``None`` means not checked.
    zone_fills: dict | None = None
    #: 3D export with ``on_escaping_models="strip"`` only (SR-2740): every
    #: ``(model …)`` left out of the exported copy, ``[{"ref", "path",
    #: "reason"}]``. ``[]`` means nothing escaped; ``None`` means not asked.
    stripped_models: list | None = None
    #: DRC / refill only (SR-2727): the board's ``F&B.Cu`` NPTH pads, which kicad-cli
    #: 10.0.0 reads with no inner-layer hole. DRC: ``{"pads", "checked",
    #: "hidden_violations"}`` (merged into ``report``); refill: ``{"pads",
    #: "normalized"}``. ``None`` = the board has none.
    legacy_npth: dict | None = None
    #: DRC only (SR-3375): the check of different-net copper in contact through a
    #: board-level copper graphic, which kicad-cli re-nets instead of reporting.
    #: ``{"checked", "copper_graphics", "shorts", "already_reported", ...}``; the
    #: ``shorts`` are merged into ``report`` as ``shorting_items`` errors. ``None`` =
    #: no report or a warnings-only run.
    graphic_shorts: dict | None = None
    #: DRC only (SR-3400): the same for a track or via against another net's track,
    #: via or pad with no graphic involved. ``{"checked", "tracks", "vias", "pads",
    #: "candidates", "shorts", "already_reported", ...}``.
    track_shorts: dict | None = None
    #: DRC only (SR-3401): the same for two nets joined through a chain of copper
    #: with no net (graphics, tracks, vias). ``{"checked", "links", "groups",
    #: "shorts", "already_reported", ...}``.
    chain_shorts: dict | None = None
    #: DRC / refill only (SR-3435): the byte-identical repeats kicad-cli wrote and
    #: :func:`~silkrein.core.drc_duplicates.collapse_duplicates` dropped from
    #: ``report`` (and its file): ``{"collapsed", "by_list", "by_type"}``; each kept
    #: entry carries ``silkrein_duplicates``. ``None`` = no report.
    duplicate_violations: dict | None = None
    #: A run that refills zones, on a board whose zones shared an id (#661):
    #: ``{"renumbered", "shared_ids", "board_changed"}``. KiCad waits forever on such
    #: zones, so kicad-cli read the board with an id on each. ``board_changed``: the
    #: new ids are in the caller's file (a refill that saves it). ``None`` = none shared.
    zone_ids: dict | None = None

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    def to_dict(self) -> dict:
        out = {
            "ok": self.ok,
            "returncode": self.returncode,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "command": self.command,
            "report": self.report,
            "artifacts": [str(p) for p in self.artifacts],
        }
        if self.design_rules is not None:
            out["design_rules"] = self.design_rules
        if self.renetted_vias is not None:
            out["renetted_vias"] = self.renetted_vias
        if self.parity_skipped is not None:
            out["parity_skipped"] = self.parity_skipped
        if self.zone_fills is not None:
            out["zone_fills"] = self.zone_fills
        if self.stripped_models is not None:
            out["stripped_models"] = self.stripped_models
        if self.legacy_npth is not None:
            out["legacy_npth"] = self.legacy_npth
        if self.graphic_shorts is not None:
            out["graphic_shorts"] = self.graphic_shorts
        if self.track_shorts is not None:
            out["track_shorts"] = self.track_shorts
        if self.chain_shorts is not None:
            out["chain_shorts"] = self.chain_shorts
        if self.duplicate_violations is not None:
            out["duplicate_violations"] = self.duplicate_violations
        if self.zone_ids is not None:
            out["zone_ids"] = self.zone_ids
        return out


def _load_drc_report(res: CliResult, report_path: Path) -> None:
    """Read a ``pcb drc`` JSON report into ``res`` -- the one parse of it (SR-3435).

    kicad-cli writes some violations twice, byte-identical; they are collapsed
    here, the file rewritten to match, and the count kept on
    ``res.duplicate_violations`` so an error count weighs each collision once. A run
    that failed has no report: a file at ``report_path`` is then not its verdict."""
    if not res.ok or not report_path.exists():
        return
    from .drc_duplicates import collapse_duplicates
    res.report = json.loads(report_path.read_text())
    res.artifacts.append(report_path)
    res.duplicate_violations = collapse_duplicates(res.report)
    if res.duplicate_violations["collapsed"]:
        report_path.write_text(json.dumps(res.report, indent=2))


def _child_env(tmp_dir: Path | None = None) -> dict[str, str] | None:
    """:func:`_subprocess_env`, with the child's temporary directory moved to
    ``tmp_dir`` when one is given (wxWidgets reads all three names)."""
    env = _subprocess_env()
    if tmp_dir is None:
        return env
    return {**(os.environ if env is None else env),
            **dict.fromkeys(("TMPDIR", "TMP", "TEMP"), str(tmp_dir))}


def _subprocess_env() -> Optional[dict[str, str]]:
    """Environment for kicad-cli children: define ``KICAD10_3DMODEL_DIR``
    and the unversioned ``KICAD_3DMODEL_DIR`` when unset (SR-318).

    Emitted footprints reference bundled 3D shapes through the
    ``${KICAD10_3DMODEL_DIR}`` path variable; kicad-cli usually resolves it
    from its own install, but a headless/CI shell (or a relocated install)
    may not have it configured — then STEP/GLB exports silently drop every
    component body. Point it at the detected 3dmodels root so the
    substitution always resolves. KiCad never defines the unversioned name,
    which footprints attached by an earlier release carry, so it gets the same
    directory. A variable the caller set is never changed. Returns ``None``
    (inherit parent env unchanged) when both are set or no models directory
    exists — never fatal when KiCad isn't installed.
    """
    from .kicad_install import (
        MODEL_DIR_VAR,
        UNVERSIONED_MODEL_DIR_VAR,
        detect_kicad_3dmodel_dir,
    )
    unset = [v for v in (MODEL_DIR_VAR, UNVERSIONED_MODEL_DIR_VAR) if not os.environ.get(v)]
    if not unset:
        return None
    root = os.environ.get(MODEL_DIR_VAR)
    if not root:
        try:
            root = detect_kicad_3dmodel_dir()
        except Exception:
            return None
    if root is None:
        return None
    return {**os.environ, **dict.fromkeys(unset, str(root))}


class KiCadCli:
    def __init__(self, binary: Optional[str] = None):
        self.binary = binary or find_kicad_cli()

    def _run(self, *args: str, tmp_dir: Path | None = None) -> CliResult:
        # Each run has a temporary directory of its own (#1022). kicad-cli keeps a lock
        # file there; a run that reads one another run is still writing logs that, and
        # then drops its next message: a load error, or that parity was not compared.
        if tmp_dir is not None:
            return self._run_in(tmp_dir, *args)
        with tempfile.TemporaryDirectory(prefix="silkrein_kicad_",
                                         ignore_cleanup_errors=True) as own:
            return self._run_in(Path(own), *args)

    def _run_in(self, tmp_dir: Path, *args: str) -> CliResult:
        cmd = [self.binary, *args]
        # stdin=DEVNULL: kicad-cli never reads stdin, and inheriting the
        # parent's stdin is actively harmful on Windows. When the parent has no
        # valid console stdin — GitHub Actions runners, a service, or pytest
        # output capture — Popen's default (stdin=None) tries to duplicate an
        # invalid STD_INPUT_HANDLE and dies with OSError [WinError 6] "The
        # handle is invalid". DEVNULL sidesteps that entirely and is harmless
        # on POSIX.
        #
        # Retry the *launch* on transient OSErrors. On Windows, spawning
        # kicad-cli under Defender with capture pipes intermittently fails at
        # high process concurrency (e.g. pytest-xdist -n 16) with WinError 232
        # (ERROR_NO_DATA, "The pipe is being closed") or similar spawn-time
        # races. These are not kicad-cli errors — a real tool failure returns a
        # nonzero code, captured below — so a short bounded retry clears them
        # without masking anything. No-op on the common (first-try) path.
        #
        # timeout=: a wedged kicad-cli must not freeze the single stdio MCP
        # server forever (SR-238). A timeout is NOT a transient launch race, so it
        # returns immediately rather than retrying.
        timeout_s = _cli_timeout_s()
        proc = None
        for attempt in range(_LAUNCH_RETRIES):
            try:
                proc = subprocess.run(
                    cmd, capture_output=True, text=True,
                    stdin=subprocess.DEVNULL, timeout=timeout_s,
                    env=_child_env(tmp_dir),
                )
                break
            except subprocess.TimeoutExpired as exc:
                # Map the timeout onto the same CliResult shape callers already
                # handle (nonzero returncode + stderr message).
                # TimeoutExpired.stdout / .stderr can come back as bytes even
                # under text=True (Python quirk) — decode defensively before
                # surfacing, or a TypeError would mask the real timeout.
                def _dec(x: object) -> str:
                    if x is None:
                        return ""
                    if isinstance(x, bytes):
                        return x.decode("utf-8", errors="replace")
                    return str(x)
                return CliResult(
                    returncode=124,  # conventional shell exit code for timeout
                    stdout=_dec(exc.stdout),
                    stderr=(
                        f"kicad-cli timed out after {timeout_s:g}s: "
                        f"{' '.join(cmd)}\n" + _dec(exc.stderr)
                    ),
                    command=cmd,
                )
            except OSError:
                if attempt == _LAUNCH_RETRIES - 1:
                    raise
                time.sleep(_LAUNCH_BACKOFF * (attempt + 1))
        return CliResult(
            returncode=proc.returncode,
            stdout=proc.stdout,
            stderr=proc.stderr,
            command=cmd,
        )

    # --- meta ---

    def version(self) -> str:
        return self._run("version").stdout.strip()

    # --- verification ---

    def erc(
        self,
        sch: Path | str,
        report_path: Optional[Path] = None,
        severity: str = "all",
    ) -> CliResult:
        """``kicad-cli sch erc``. Raises ``UnreadableProjectError`` when the schematic's
        ``.kicad_pro`` is there and cannot be read (#1061, :mod:`.erc_project`)."""
        from .erc_project import require_readable_erc_project

        sch = Path(sch)
        require_readable_erc_project(sch)
        if report_path is None:
            report_path = sch.with_suffix(".erc.json")
        report_path = Path(report_path)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        clear_report(report_path)
        res = self._run(
            "sch", "erc", str(sch),
            "-o", str(report_path),
            "--format", "json",
            f"--severity-{severity}",
        )
        if res.ok and report_path.exists():
            from .erc_sheets import file_findings_by_sheet  # lazy: it needs sexpdata

            res.report = file_findings_by_sheet(json.loads(report_path.read_text()), sch)
            res.artifacts.append(report_path)
        return res

    def drc(
        self,
        pcb: Path | str,
        report_path: Optional[Path] = None,
        severity: str = "all",
        schematic_parity: bool = True,
        *,
        rules_from: Path | str | None = None,
        allow_builtin_rules: bool = False,
        refill_zones: bool = False,
    ) -> CliResult:
        """Run DRC under the board's OWN design rules — see :mod:`kicad_mcp.drc`.

        Thin delegation to :func:`kicad_mcp.drc.run_drc`, which owns the
        rule-staging contract: a board with no same-stem ``.kicad_pro`` is graded
        against KiCad's built-in defaults and silently invents violations
        (SR-1202), so this refuses unless ``rules_from=`` says where the rules live
        or ``allow_builtin_rules=True`` opts in.
        """
        from .drc import run_drc

        return run_drc(
            pcb,
            cli=self,
            report_path=report_path,
            severity=severity,
            schematic_parity=schematic_parity,
            rules_from=rules_from,
            allow_builtin_rules=allow_builtin_rules,
            refill_zones=refill_zones,
        )

    def _drc_raw(
        self,
        pcb: Path | str,
        report_path: Path | None = None,
        severity: str = "all",
        schematic_parity: bool = True,
        refill_zones: bool = False,
    ) -> CliResult:
        """The bare ``kicad-cli pcb drc`` invocation. Private on purpose: it
        reads whatever rules happen to be beside the board. Only
        :func:`kicad_mcp.drc.run_drc` may call it."""
        pcb = Path(pcb)
        if report_path is None:
            report_path = pcb.with_suffix(".drc.json")
        report_path = Path(report_path)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        clear_report(report_path)
        args = [
            "pcb", "drc", str(pcb),
            "-o", str(report_path),
            "--format", "json",
            f"--severity-{severity}",
            *DRC_COMPLETENESS_ARGS,
        ]
        if schematic_parity:
            args.append("--schematic-parity")
        if refill_zones:
            # In-memory refill only — never ``--save-board`` here (SR-2288).
            args.append("--refill-zones")
            from .zone_ids import shared_zone_ids
            if shared_zone_ids(pcb):
                return self._drc_distinct_zones(pcb, args, report_path)
        res = self._run(*args)
        _load_drc_report(res, report_path)
        return res

    def _drc_distinct_zones(self, pcb: Path, args: list[str], report_path: Path) -> CliResult:
        """The refilling DRC ``args`` of a board whose zones share an id (#661), run on
        a copy with an id on each; the report names the board's own ids. The copy has no
        schematic, so parity, which no fill changes, comes from a second run on the
        board itself without the refill."""
        import tempfile

        from . import zone_ids
        with tempfile.TemporaryDirectory(prefix="zone_ids_") as tmp:
            copy, new_ids = zone_ids.renumbered_copy(pcb, tmp)
            res = self._run(*[str(copy) if a == str(pcb) else a for a in args
                              if a != "--schematic-parity"])
            _load_drc_report(res, report_path)
            res.zone_ids = zone_ids.record(new_ids, board_changed=False)
            if res.report is None:
                return res
            res.report = zone_ids.restore_report_ids(res.report, new_ids)
            if "--schematic-parity" in args:
                side = Path(tmp) / "parity.json"
                parity = self._run(*[str(side) if a == str(report_path) else a for a in args
                                     if a != "--refill-zones"])
                _load_drc_report(parity, side)
                if parity.report is None:
                    # The caller asked for parity: without it this is not that DRC.
                    parity.zone_ids = res.zone_ids
                    report_path.unlink(missing_ok=True)
                    return parity
                res.report["schematic_parity"] = parity.report.get("schematic_parity", [])
                res.stdout += parity.stdout
                res.stderr += parity.stderr
        report_path.write_text(json.dumps(res.report, indent=2))
        return res

    def refill_zones(
        self,
        pcb: Path | str,
        *,
        rules_from: Path | str | None = None,
        allow_builtin_rules: bool = False,
    ) -> CliResult:
        """Refill copper pours under the board's OWN rules — see :mod:`kicad_mcp.drc`.

        Delegates to :func:`kicad_mcp.drc.run_refill_zones`; same staging
        contract as :meth:`drc`, because the fill geometry is computed from the
        netclass clearances (SR-1202)."""
        from .drc import run_refill_zones

        return run_refill_zones(
            pcb, cli=self, rules_from=rules_from,
            allow_builtin_rules=allow_builtin_rules,
        )

    def _refill_zones_raw(self, pcb: Path | str) -> CliResult:
        """The bare ``drc --refill-zones --save-board`` invocation (Phase 16 B′.2).

        Private: it reads whatever rules happen to be beside the board. Only
        :func:`kicad_mcp.drc.run_refill_zones` may call it.

        Generated zones (``build_pcb(generate_pours=True)``) carry only their
        outline; KiCad computes the ``filled_polygon`` (anti-pads + thermal
        reliefs) on refill. Without this the pour is inert in gerbers / plots /
        DRC connectivity — analysis (``pdn``/``ac_pdn`` mesh the outline) sees it,
        but fabrication does not. Runs ``drc --refill-zones --save-board`` (the
        only headless refill kicad-cli exposes). Returns the DRC ``CliResult``."""
        pcb = Path(pcb)
        report_path = pcb.with_suffix(".refill.drc.json")
        report_path.unlink(missing_ok=True)      # as in _drc_raw
        res = self._run(
            "pcb", "drc", str(pcb), "-o", str(report_path), "--format", "json",
            "--refill-zones", "--save-board", "--severity-error",
            *DRC_COMPLETENESS_ARGS)
        _load_drc_report(res, report_path)
        return res

    def resave_board(self, pcb: Path | str) -> CliResult:
        """Load ``pcb`` and write it back (``pcb upgrade --force``), in place: no
        refill, no DRC. What the file then says is what KiCad made of it, nets of
        re-netted vias included (#264, :mod:`.via_net_check`)."""
        return self._run("pcb", "upgrade", "--force", str(pcb))

    def upgrade_footprint_library(self, pretty_dir: Path | str) -> CliResult:
        """Rewrite every ``.kicad_mod`` in a ``*.pretty`` dir to the current format.

        Third-party generators (notably ``easyeda2kicad``, behind the LCSC
        backend) still emit the KiCad-5 ``(module …)`` form. The authoring PCB
        emitter needs a ``(footprint …)`` block, so a "successfully generated"
        part is otherwise unusable (SR-494). ``kicad-cli fp upgrade`` is the
        authoritative converter — the legacy format differs by more than its head
        token (``(fp_text reference REF**`` vs ``(property "Reference"``), so this
        is not a text substitution we should hand-roll.

        Operates in place on the directory. Returns the ``CliResult``."""
        return self._run("fp", "upgrade", str(Path(pretty_dir)))

    # --- exports ---

    def export_gerbers(
        self, pcb: Path | str, out_dir: Path | str, *, check_zones: bool = True,
        extra_layers: Iterable[str] = (),
    ) -> CliResult:
        """Plot the fab layers (copper, mask, paste, silkscreen, outline) plus any
        ``extra_layers`` by KiCad name; ``("all",)`` plots every declared layer
        (:mod:`.gerber_layers`, #708)."""
        from .gerber_layers import layer_args
        layers = layer_args(extra_layers)
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        # --check-zones refills pours at plot time so generated copper pours
        # (Phase 16 B′.2) reach the fab output even if the saved board's zones
        # were never materialized in an editor. It also redraws a stored fill
        # under KiCad 10's rules — check_zones=False plots the stored fill as
        # released (SR-2309; kicad_mcp.zone_refill measures the difference).
        if check_zones:
            from .npth_layers import legacy_npth_pads
            from .zone_ids import shared_zone_ids
            uuids = legacy_npth_pads(pcb)
            if uuids or shared_zone_ids(pcb):
                return self._export_gerbers_copy(pcb, out_dir, uuids, layers)
        args = ["pcb", "export", "gerbers", str(pcb), "-o", str(out_dir) + "/", *layers]
        if check_zones:
            args.append("--check-zones")
        res = self._run(*args)
        if res.ok:
            res.artifacts = sorted(p for p in out_dir.iterdir() if p.is_file())
        return res

    def _export_gerbers_copy(self, pcb: Path | str, out_dir: Path, uuids: list[str],
                             layers: list[str]) -> CliResult:
        """Plot-time refill of a board with ``F&B.Cu`` NPTH pads (SR-2727): plot a copy
        with them written ``*.Cu``, or kicad-cli 10.0.0 refills the inner pours
        straight across the holes. Zones that share an id get their own on that copy
        too, or the refill never ends (#661). Same file names (same stem); the board is
        not touched."""
        import tempfile

        from . import zone_ids
        from .npth_layers import normalized_copy
        with tempfile.TemporaryDirectory(prefix="npth_gerbers_2727_") as tmp:
            copy = normalized_copy(pcb, tmp)
            new_ids = zone_ids.renumber(copy)
            res = self._run("pcb", "export", "gerbers", str(copy), "-o", str(out_dir) + "/",
                            *layers, "--check-zones")
        res.legacy_npth = {"pads": uuids, "normalized": True} if uuids else None
        res.zone_ids = zone_ids.record(new_ids, board_changed=False)
        if res.ok:
            res.artifacts = sorted(p for p in out_dir.iterdir() if p.is_file())
        return res

    def export_drill(
        self,
        pcb: Path | str,
        out_dir: Path | str,
        *,
        generate_map: bool = False,
        generate_report: bool = False,
        map_format: str = "pdf",
        separate_plating: bool = True,
    ) -> CliResult:
        """Export Excellon drill files: ``<stem>-PTH.drl`` with the plated holes and
        ``<stem>-NPTH.drl`` with the others (KiCad writes both, a hole-free one
        too). ``separate_plating=False`` writes one ``<stem>.drl``, where only a
        comment per tool says which holes are not plated (#708).

        ``generate_map`` adds a drill-hit map (default PDF) — useful for
        reviewers who want to eyeball hole locations without loading the
        gerbers into a CAM viewer. ``generate_report`` adds a plaintext
        ``*-drl.report`` with per-tool hit counts (diameters × count,
        plated vs unplated) — a standard fab-submission artifact that
        previously was rolled into the output directory with nothing
        making the hit counts easy to audit.
        """
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        args = ["pcb", "export", "drill", str(pcb), "-o", str(out_dir) + "/"]
        if separate_plating:
            args.append("--excellon-separate-th")
        if generate_map:
            args += ["--generate-map", "--map-format", map_format]
        if generate_report:
            # kicad-cli puts the report inside out_dir unless an explicit path
            # is given; --generate-report alone lands on the default filename.
            args += ["--generate-report"]
        res = self._run(*args)
        if res.ok:
            res.artifacts = sorted(p for p in out_dir.iterdir() if p.is_file())
        return res

    def export_step(self, pcb: Path | str, out_file: Path | str) -> CliResult:
        """Back-compat alias for ``export_pcb_3d(..., fmt="step")``."""
        return self.export_pcb_3d(pcb, out_file, fmt="step")

    # Valid 3D formats accepted by ``kicad-cli pcb export <FMT>`` that produce
    # a single-file output (so an ``-o <path>`` invocation makes sense). Kept
    # as a module-local list so unsupported formats surface as ValueErrors at
    # call sites rather than opaque kicad-cli failures.
    _PCB_3D_FORMATS = ("step", "stl", "glb", "vrml", "ply", "brep", "xao")

    def export_pcb_3d(
        self,
        pcb: Path | str,
        out_file: Path | str,
        *,
        fmt: str = "step",
        force: bool = True,
        on_escaping_models: str = "refuse",
    ) -> CliResult:
        """Export a 3D model of ``pcb`` in the given format.

        Unified router over KiCad's per-format subcommands. Formats honor
        ``-o`` for a single output path; multi-file formats (3dpdf, u3d)
        aren't supported here — drop to ``_run`` directly if you need them.

        Under a workspace root a ``(model …)`` path outside it is refused
        (SR-2699); ``on_escaping_models="strip"`` exports a temp copy without
        those models instead and lists them in ``stripped_models`` (SR-2740).
        """
        if fmt not in self._PCB_3D_FORMATS:
            raise ValueError(
                f"unsupported 3D format {fmt!r}; try one of {self._PCB_3D_FORMATS}"
            )
        from .threed.model_strip import board_copy_for_3d
        with board_copy_for_3d(pcb, on_escaping_models) as (board, stripped):
            res = self._export_3d_file(board, out_file, fmt=fmt, force=force)
        res.stripped_models = stripped
        return res

    def _export_3d_file(self, pcb: Path, out_file: Path | str, *, fmt: str,
                        force: bool) -> CliResult:
        out_file = Path(out_file)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        args = ["pcb", "export", fmt, str(pcb), "-o", str(out_file)]
        if force:
            args.append("--force")
        res = self._run(*args)
        if res.ok and out_file.exists():
            res.artifacts = [out_file]
        return res

    def export_pos(
        self,
        pcb: Path | str,
        out_file: Path | str,
        *,
        fmt: str = "csv",
        side: str = "both",
        units: str = "mm",
        use_drill_origin: bool = False,
        smd_only: bool = False,
        exclude_dnp: bool = True,
    ) -> CliResult:
        """Export a pick-and-place file for SMT assembly.

        Defaults match the "send this to a contract manufacturer" shape:
        csv format, mm units, both sides, DNP parts excluded, and the page
        origin, which is what ``export_gerbers`` and ``export_drill`` write:
        ``use_drill_origin=True`` puts the file off from both by the board's
        drill/place origin. Set ``smd_only=True`` to
        drop through-hole parts entirely.
        """
        out_file = Path(out_file)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        args = [
            "pcb", "export", "pos", str(pcb),
            "-o", str(out_file),
            "--format", fmt,
            "--side", side,
            "--units", units,
        ]
        if use_drill_origin:
            args.append("--use-drill-file-origin")
        if smd_only:
            args.append("--smd-only")
        if exclude_dnp:
            args.append("--exclude-dnp")
        res = self._run(*args)
        if res.ok and out_file.exists():
            res.artifacts = [out_file]
        return res

    # --- CAM interchange formats (SR-2588) ---

    def export_ipc2581(
        self, pcb: Path | str, out_file: Path | str, *,
        version: str = "C", units: str = "mm", compress: bool = False,
    ) -> CliResult:
        """``kicad-cli pcb export ipc2581`` — one XML file carrying copper,
        stackup, drill, netlist and BOM. ``version`` is ``"B"`` or ``"C"``;
        ``compress=True`` makes KiCad write a zip instead of bare XML."""
        if version not in ("B", "C"):
            msg = f"IPC-2581 version must be 'B' or 'C', got {version!r}"
            raise ValueError(msg)
        args = ["--version", version, "--units", units]
        if compress:
            args.append("--compress")
        return self._export_one_file("ipc2581", pcb, out_file, *args)

    def export_ipcd356(self, pcb: Path | str, out_file: Path | str) -> CliResult:
        """``kicad-cli pcb export ipcd356`` — the IPC-D-356 bare-board
        electrical-test netlist (one record per pad / via, with its net)."""
        return self._export_one_file("ipcd356", pcb, out_file)

    def export_odb(
        self, pcb: Path | str, out_file: Path | str, *,
        compression: str = "zip", units: str = "mm",
    ) -> CliResult:
        """``kicad-cli pcb export odb`` — an ODB++ job. ``compression`` is
        ``"zip"`` (default), ``"tgz"`` or ``"none"``; with ``"none"`` the
        output path is a directory tree, not a file. Runs may overlap, and a
        damaged job is a failed result: see :mod:`silkrein.core.odb_job`."""
        if compression not in ("zip", "tgz", "none"):
            msg = f"ODB++ compression must be zip, tgz or none, got {compression!r}"
            raise ValueError(msg)
        from . import odb_job

        return odb_job.export(self, pcb, out_file, compression=compression, units=units)

    def _export_one_file(self, kind: str, pcb: Path | str,
                         out_file: Path | str, *extra: str) -> CliResult:
        out_file = Path(out_file)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        res = self._run("pcb", "export", kind, str(pcb), "-o", str(out_file), *extra)
        if res.ok and out_file.exists():
            res.artifacts = [out_file]
        return res

    # Non-copper fab-drawing layers appended to the copper stack by default.
    # Edge.Cuts is the common layer so the outline repeats on every page.
    _NONCU_PDF_LAYERS = "F.SilkS,B.SilkS,F.Mask,B.Mask,F.Fab,B.Fab,Edge.Cuts"
    _DEFAULT_PCB_PDF_COMMON_LAYERS = "Edge.Cuts"
    _PDF_MODES = ("single", "multipage", "separate")

    @staticmethod
    def pcb_copper_layers(pcb: Path | str) -> list[str]:
        """Copper-layer names from a board's ``(layers …)`` table, in order.

        Reads the declared layer ordinals (``(0 "F.Cu" signal)`` …), so a 4-/
        6-layer board yields its inner ``In*.Cu`` layers too — pad references
        (``(layers "F.Cu" …)``, no ordinal) are ignored. Falls back to the
        2-layer pair if nothing parses.
        """
        import re
        txt = Path(pcb).read_text()
        found = re.findall(r'\(\d+\s+"([A-Za-z0-9_]+\.Cu)"', txt)
        return list(dict.fromkeys(found)) or ["F.Cu", "B.Cu"]

    def _default_pcb_pdf_layers(self, pcb: Path | str) -> str:
        """Fab-drawing default: every copper layer on the board + silk/mask/fab/
        outline. Includes inner copper so multilayer boards plot completely."""
        return ",".join(self.pcb_copper_layers(pcb)) + "," + self._NONCU_PDF_LAYERS

    def export_pcb_pdf(
        self,
        pcb: Path | str,
        out_file: Path | str,
        *,
        layers: Optional[str] = None,
        common_layers: Optional[str] = None,
        mode: str = "single",
        include_border: bool = True,
    ) -> CliResult:
        """Export the PCB to PDF.

        KiCad's CLI requires ``--layers`` (no useful default on their side).
        When ``layers`` is omitted we read the board's own copper layers (so a
        4-/6-layer board includes its ``In*.Cu`` layers) and append the
        silk/mask/fab/outline layers. Override ``layers`` for a custom view —
        e.g. ``"F.Cu"`` for a single checkplot.

        ``mode`` selects KiCad's plot layout:

        * ``"single"`` (default) — all requested layers composited on **one**
          page (``--mode-single``); the board as you'd see it. ``common_layers``
          is ignored by KiCad in this mode.
        * ``"multipage"`` — **one page per layer** in a single PDF
          (``--mode-multipage``); the right mode for inspecting each layer.
        * ``"separate"`` — one PDF **file** per layer (``--mode-separate``).

        In multipage / separate modes ``common_layers`` (default ``Edge.Cuts``)
        repeats on every page so the outline is always visible.
        """
        out_file = Path(out_file)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        if mode not in self._PDF_MODES:
            mode = "single"
        args = [
            "pcb", "export", "pdf", str(pcb),
            "-o", str(out_file),
            "--layers", layers or self._default_pcb_pdf_layers(pcb),
            "--common-layers", common_layers or self._DEFAULT_PCB_PDF_COMMON_LAYERS,
            f"--mode-{mode}",
        ]
        if include_border:
            args.append("--include-border-title")
        res = self._run(*args)
        if res.ok and out_file.exists():
            res.artifacts = [out_file]
        return res

    def export_bom(self, sch: Path | str, out_file: Path | str) -> CliResult:
        """Export BOM via ``kicad-cli sch export bom``, then strip
        ``MCP_*``-prefixed columns from the CSV.

        Phase 4c-text-1 / 4c-text-2 Decision #5: properties prefixed with
        ``MCP_`` (e.g. ``MCP_PlacementHint``, ``MCP_Criticality``) are
        agent / placer metadata, not for the manufacturer. The post-
        processor walks the CSV after kicad-cli writes it, drops any
        column whose header starts with ``MCP_``, and re-writes in
        place. Properties without the prefix (``Purpose``, ``Role``,
        ``Subsystem``, ``Driver``, ``Consumers``, ``LengthClass``)
        survive — they're reviewable by humans.

        The strip is best-effort: if the file isn't a recognizable
        CSV (kicad-cli failed, or the BOM template wrote something
        weird), the file is left untouched and the CliResult still
        reports the underlying CLI return.
        """
        out_file = Path(out_file)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        res = self._run("sch", "export", "bom", str(sch), "-o", str(out_file))
        if res.ok and out_file.exists():
            _strip_mcp_columns(out_file)
            res.artifacts = [out_file]
        return res

    def export_netlist(
        self,
        sch: Path | str,
        out_file: Path | str,
        fmt: str = "kicadxml",
    ) -> CliResult:
        out_file = Path(out_file)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        res = self._run(
            "sch", "export", "netlist", str(sch),
            "-o", str(out_file), "--format", fmt,
        )
        if res.ok and out_file.exists():
            res.artifacts = [out_file]
        return res

    def export_sch_pdf(
        self,
        sch: Path | str,
        out_file: Path | str,
        *,
        include_border: bool = True,
    ) -> CliResult:
        """Export the schematic to PDF.

        ``include_border=False`` plots without the drawing sheet
        (``--exclude-drawing-sheet``) — the frame is ink spanning the full
        page, so any content-based crop downstream needs it gone. Default
        keeps the historical output byte-identical.
        """
        out_file = Path(out_file)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        args = ["sch", "export", "pdf", str(sch), "-o", str(out_file)]
        if not include_border:
            args.append("--exclude-drawing-sheet")
        res = self._run(*args)
        if res.ok and out_file.exists():
            res.artifacts = [out_file]
        return res


class LazyKiCadCli(KiCadCli):
    """A :class:`KiCadCli` that looks for the binary on first use (SR-3332).

    The MCP server holds one process-wide instance, built when the module is
    imported. Resolving there made ``import`` itself raise on a machine with
    no KiCad, taking down every tool — including the ones that never run
    kicad-cli. Here the lookup happens when ``binary`` is first read, i.e.
    inside the tool call that needs it, and a miss is retried on the next
    call (KiCad may have been installed, or ``$KICAD_BIN`` exported, since).
    """

    def __init__(self, binary: str | None = None):
        self._binary = binary

    @property
    def binary(self) -> str:
        if not self._binary:
            self._binary = find_kicad_cli()
        return self._binary

    @binary.setter
    def binary(self, value: str | None) -> None:
        self._binary = value

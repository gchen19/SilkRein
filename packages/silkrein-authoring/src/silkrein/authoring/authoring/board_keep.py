"""#251 — a rebuild never destroys a board a human edited, silently.

The lock file (Phase 4b-4) keeps a human's SCHEMATIC edits; the board side used to be
re-emitted from the spec on every ``build_project`` run, so a board placed or routed in
KiCad and saved under the project's own name was replaced by a fresh, unrouted one with
``ok: true``. This module is the guard (not a merge — merging placement and copper is a
separate job):

* every build records the SHA-256 of the board files it leaves —
  ``<project>.kicad_pcb``, ``<project>.kicad_pro`` and, when the build wrote one,
  ``<project>.kicad_dru`` — in the sidecar ``<project>.kicad_mcp.board.json``; beside a
  ``.kicad_dru`` it also keeps the text of the routing rules the build wrote into it
  (``dru_rules``), which is how the next build knows them from the user's
  (:mod:`silkrein.core.authoring.dru_build_rules`; it also notes there, while a build
  runs, the rules a build that never finishes leaves behind);
* a build that stops half way records nothing, so each file's hash is also noted just
  before it is written (:mod:`silkrein.core.authoring.board_record`). The next build
  knows those bytes for a build's, and any other for an edit, a stopped build's file
  that somebody changed afterwards included. An edited file the stopped build replaced
  is named by the next build that finishes;
* the next build, BEFORE anything is written, compares the files on disk with that
  record. A file whose hash differs (or, with a record, a file the record does not
  list) was edited after the last build. With no record at all (a project built before
  #251, or a deleted sidecar) only a board that carries tracks (``segment`` / ``arc``)
  counts as edited — the emitter lays none unless a copper recipe asks for it.

What happens to an edited file is ``on_board_edited``:

* ``"backup"`` (default): it is copied to ``<file>.<YYYYmmdd-HHMMSS>.bak`` beside it,
  the build goes on, and the result names it in ``board_preserved`` and ``warnings``.
  A backup the build turned out not to need — the file is byte-identical after the
  build (a hand-made ``.kicad_dru`` this build did not write) — is removed again.
  An edited board is copied with its ``.kicad_pro`` and ``.kicad_dru``, edited or not, under
  the same stamp (#1299): put back alone it would be graded under the rules of another
  build. A board sync changes all three for a renamed net, and only the board is then an
  edit. A rule file the build leaves as it was needs no copy and keeps none.
* ``"refuse"``: :class:`BoardEditedError` before any file of the bundle is written.
* ``"overwrite"``: today's behaviour before #251 — replaced, but still warned.

The record of a board whose sheet the rule layout drew (#366) also holds ``net_names``,
``{spec net: board net}``: that board carries the names of its sheet. A net somebody named can
stand there under a name KiCad made up, and a ground or supply the spec left unnamed under a
proper name. ``board_net_names.followed_names`` reads it.

The user's rules in the ``.kicad_dru`` stay as they are, and may name a net this build has
under another name (a board sync had renamed it, #1246). :func:`note_dead_rules` says so.

A first build, and a rebuild of an untouched bundle, find nothing: no backup, no
warning, and the same files as before.
"""
from __future__ import annotations

import shutil
import time
from collections.abc import Iterable
from pathlib import Path

from silkrein.core.authoring.board_record import (
    edits_of_stopped_builds,
    pending_hashes,
    read_record,
    record_path,
    sha256,
    write_record,
)
from silkrein.core.authoring.dru_build_rules import rule_names, users_rules
from silkrein.core.dru_load import unmatched_names

__all__ = ["MODES", "BoardEditedError", "guard_edited_board", "note_dead_rules",
           "record_path", "settle_and_record"]

MODES = ("backup", "refuse", "overwrite")
_RECORD_VERSION = 1


class BoardEditedError(ValueError):
    """``on_board_edited="refuse"`` and a board file was edited since the last build."""

    def __init__(self, edited: list[dict]):
        self.edited = edited
        names = ", ".join(f"{e['file']} ({e['reason']})" for e in edited)
        super().__init__(
            f"refusing to overwrite hand-edited board files: {names}. Pass "
            "on_board_edited='backup' to keep a timestamped copy and rebuild, or "
            "'overwrite' to replace them")


def _board_files(pcb_path: Path, pro_path: Path) -> list[Path]:
    return [Path(pcb_path), Path(pro_path), Path(pcb_path).with_suffix(".kicad_dru")]


def _carries_tracks(pcb: Path) -> bool:
    text = pcb.read_text(errors="replace")
    return "(segment" in text or "(arc" in text


def _edit_reason(path: Path, record: dict) -> str | None:
    """Why ``path`` counts as edited since the last build, or ``None`` if it does not."""
    if not path.is_file():
        return None
    files, known = record.get("files"), pending_hashes(record, path.name)
    if not isinstance(files, dict) and not known:
        if path.suffix == ".kicad_pcb" and _carries_tracks(path):
            return "no build record, and the board carries tracks"
        return None
    if isinstance(files, dict) and path.name in files:
        known = [*known, files[path.name]]
    if not known:
        return "not written by the last build"
    return None if sha256(path) in known else "changed since the last build"


def _backup_name(path: Path, stamp: str) -> Path:
    candidate = path.with_name(f"{path.name}.{stamp}.bak")
    n = 1
    while candidate.exists():
        candidate = path.with_name(f"{path.name}.{stamp}-{n}.bak")
        n += 1
    return candidate


def _rules_of(files: list[Path], edited: list[dict], stopped: list[dict]) -> list[dict]:
    """The rule files an edited board was under that are no edits themselves (#1299). A build
    that stopped before it came to the board may have replaced them: then its copy
    (``stopped``) is the one that belongs to this board, and the file here is not."""
    board, *rules = files
    found = {e["file"]: e for e in edited}
    if str(board) not in found:
        return []
    of = found[str(board)]["sha256_before"]
    for p in rules:
        if str(p) in found:
            found[str(p)]["board_sha256"] = of
    kept = {e["file"] for e in stopped if e.get("board_sha256") == of}
    return [{"file": str(p), "reason": f"the rules of the edited {board.name}", "backup": None,
             "sha256_before": sha256(p), "kept_with": board.name, "board_sha256": of}
            for p in rules if p.is_file() and str(p) not in {*found, *kept}]


def guard_edited_board(mode: str, pcb_path: Path | str, pro_path: Path | str) -> list[dict]:
    """Run BEFORE the build writes anything. Returns one entry per edited board file:
    ``{file, reason, backup, sha256_before}`` (``backup`` is ``None`` under ``"overwrite"``).
    Under ``"backup"`` the rule files of an edited board follow it, with ``kept_with``,
    and ``board_sha256`` says which board they are the rules of.
    Raises :class:`BoardEditedError` under ``"refuse"`` when any file was edited. The
    entries of edited files that builds replaced before they stopped come first."""
    if mode not in MODES:
        msg = f"on_board_edited must be one of {MODES}, got {mode!r}"
        raise ValueError(msg)
    record = read_record(pcb_path)
    files = _board_files(Path(pcb_path), Path(pro_path))
    edited = [{"file": str(p), "reason": why, "backup": None, "sha256_before": sha256(p)}
              for p in files
              if (why := _edit_reason(p, record)) is not None]
    if edited and mode == "refuse":
        raise BoardEditedError(edited)
    stopped = edits_of_stopped_builds(record, pcb_path)
    if mode == "backup":
        edited += _rules_of(files, edited, stopped)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        for entry in edited:
            src = Path(entry["file"])
            dst = _backup_name(src, stamp)
            shutil.copy2(src, dst)
            entry["backup"] = str(dst)
    now = {(e["file"], e["sha256_before"]) for e in edited}
    return [*(e for e in stopped
              if (e["file"], e["sha256_before"]) not in now), *edited]


def _settled(kept: list[dict]) -> list[dict]:
    """Drop the entries (and delete the backups) of files the build left untouched."""
    out = []
    for entry in kept:
        src = Path(entry["file"])
        if src.is_file() and sha256(src) == entry["sha256_before"]:
            if entry["backup"]:
                Path(entry["backup"]).unlink(missing_ok=True)
            continue
        out.append(entry)
    return out


def _warning(entry: dict) -> str:
    name = Path(entry["file"]).name
    if board := entry.get("kept_with"):
        return (f"{name} changed in this build: the one with the rules of the edited {board} is "
                f"kept at {entry['backup']}. Restore the two together")
    if name.endswith(".kicad_dru"):
        copy = (f"the edited file is kept at {entry['backup']}" if entry["backup"] else
                "no copy was kept (on_board_edited='overwrite')")
        return (f"{name} was edited outside this build ({entry['reason']}): this build "
                f"brought its own rules in it up to date and left yours; {copy}")
    if entry["backup"]:
        return (f"{name} was edited outside this build ({entry['reason']}): it was "
                f"replaced, and the edited file kept at {entry['backup']}")
    return (f"{name} was edited outside this build ({entry['reason']}) and was "
            "overwritten (on_board_edited='overwrite') — no copy kept")


def _unlike_names(pcb_result: dict) -> dict[str, str]:
    """``{spec net: board net}`` of the nets nothing on the sheet names (#159), and of those only
    the sheet names (#366): the two that the board alone does not tell from a rename."""
    sync = pcb_result.get("schematic_sync") or {}
    return {f["spec_net"]: f["board_net"] for f in sync.get("auto_names_followed") or ()
            if f.get("why") in ("unnamed_wire", "named_on_sheet")}


def settle_and_record(kept: list[dict], pcb_result: dict, pcb_path: Path | str,
                      pro_path: Path | str, dru_path, *, names: bool = False,
                      dru_rules: Iterable[str] = ()) -> None:
    """Run when the board tail has written its last byte: keep only the backups the
    build needed, say each in ``pcb_result["warnings"]`` and
    ``pcb_result["board_preserved"]``, and record the hashes of what this build left
    (the ``.kicad_dru`` only when this build wrote it). ``names`` records ``net_names``;
    ``dru_rules`` are the build's own rules in the ``.kicad_dru``."""
    kept = _settled(kept)
    if kept:
        pcb_result["warnings"] = [*(pcb_result.get("warnings") or []),
                                  *map(_warning, kept)]
        pcb_result["board_preserved"] = kept
    written = [Path(pcb_path), Path(pro_path), *([Path(dru_path)] if dru_path else [])]
    files = {p.name: sha256(p) for p in written if p.is_file()}
    record = {"version": _RECORD_VERSION, "files": files}
    if names and (unlike := _unlike_names(pcb_result)):
        record["net_names"] = unlike
    if Path(pcb_path).with_suffix(".kicad_dru").is_file():
        record["dru_rules"] = list(dru_rules)
    write_record(pcb_path, record)


def note_dead_rules(pcb_result: dict, pcb_path: Path | str) -> None:
    """Run after :func:`settle_and_record`, whose record tells the build's rules from the
    user's: a warning for each rule of the user's that names a net the board does not have."""
    dru = Path(pcb_path).with_suffix(".kicad_dru")
    theirs = set(rule_names(users_rules(pcb_path)))
    if not theirs:
        return
    dead = [f"{row['message']}. The rule is yours, so this build left it as it stands: "
            "correct the name there"
            for row in unmatched_names(pcb_path, dru)
            if row["kind"] == "net" and row["rule"] in theirs]
    if dead:
        pcb_result["warnings"] = [*(pcb_result.get("warnings") or []), *dead]

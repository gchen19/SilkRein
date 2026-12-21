"""KiCad IPC API client (slice c).

Prerequisites:
  - KiCad 9+ running with the PCB Editor open on the target project.
  - ``api.enable_server: true`` in ``kicad_common.json``:
      macOS: ~/Library/Preferences/kicad/<version>/kicad_common.json
  - ``pip install kicad-python`` (the official IPC client, imports as ``kipy``).

All entry points return plain dicts so they're JSON-serializable for MCP.

Mutation pattern: every mutating call writes the in-memory board to a temp
``.kicad_pcb`` (via ``board.get_as_string()``) before and after the commit,
runs ``kicad-cli pcb drc`` on each, and returns a structured delta. This
avoids modifying the user's on-disk project files. The DRC refills the board's
pours in memory first, so both sides are graded against the fill KiCad would
draw now, not the one stored before the mutation (#248).
"""
from __future__ import annotations

import shutil
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from . import footprint_flip
from .cli import KiCadCli
from .drc import DRC_COULD_NOT_RUN
from .drc_delta import match_violations
from .footprint_items import (
    pad_positions,
    read_back,
    set_orientation_keeping_items,
    side_check,
    snapshot,
)
from .unrun_check import CHECK_ERROR_KEY, check_error, mark, unrun
from .via_net_check import attach, check_via_nets


@dataclass
class _BatchState:
    """In-flight batch: one kipy commit + per-op echoes + snapshot DRC."""
    board: Any
    commit: Any
    cli: KiCadCli
    workdir: Path
    label: str
    drc_before: Optional[dict] = None
    operations: list[dict] = field(default_factory=list)
    #: Vias staged by ``add_via``, ``{id: {at_mm, net}}``: what ``end_batch`` checks (#264).
    vias: dict[str, dict] = field(default_factory=dict)


_active_batch: Optional[_BatchState] = None

# Serializes the batch lifecycle and every batched mutation. Only one batch may
# be active per process, and its single kipy client owns one open commit slot —
# concurrent access (possible once tool bodies run in a worker-thread pool,
# issue SR-244) would race the check-then-act in ``begin_batch`` and drive the
# shared commit/connection from two threads. Reentrant so a future nested
# acquire is safe. The unbatched path opens a fresh connection per call and
# needs no lock.
_BATCH_LOCK = threading.RLock()


def _check_constraint(
    ref: str, constraints_path: Optional[str], force: bool, *, op: str,
    new_x_mm: Optional[float] = None,
    new_y_mm: Optional[float] = None,
    new_rotation_deg: Optional[float] = None,
    new_layer: Optional[str] = None,
) -> Optional[dict]:
    """Load constraints if given and return a refusal dict if ``ref`` is fixed.

    Imported lazily so IPC clients without the constraints module aren't
    penalized. Returns ``None`` (proceed) when no constraints path is set
    or the ref isn't fixed or ``force=True``.

    The proposed pose (``new_x_mm`` / ``new_y_mm`` / ``new_rotation_deg`` /
    ``new_layer``) is forwarded to :func:`constraints.refuse_if_fixed` so a
    move that stays within the ref's recorded tolerance is allowed instead of
    refused. Omitting the pose preserves the legacy refuse-any-move behavior.
    """
    if not constraints_path:
        return None
    from . import constraints as _c
    try:
        loaded = _c.load_constraints(constraints_path)
    except _c.ConstraintsSchemaError as exc:
        return {"ok": False, "reason": f"constraints file invalid: {exc}"}
    return _c.refuse_if_fixed(
        loaded, ref, op=op, force=force,
        new_x_mm=new_x_mm, new_y_mm=new_y_mm,
        new_rotation_deg=new_rotation_deg, new_layer=new_layer,
    )


def _import_kipy():
    try:
        import kipy  # type: ignore

        return kipy
    except ImportError as exc:
        raise ImportError(
            "kicad-python (import name: kipy) is not installed. "
            "Install with: pip install kicad-python"
        ) from exc


def check() -> dict:
    """Diagnostic: verify we can connect to a running KiCad's IPC server.

    Always returns a dict; never raises. The MCP tool layer calls this first.
    """
    try:
        kipy = _import_kipy()
    except ImportError as exc:
        return {"ok": False, "stage": "import", "reason": str(exc)}

    try:
        kicad = kipy.KiCad()
    except Exception as exc:  # nng socket error, env missing, etc.
        return {
            "ok": False,
            "stage": "connect",
            "reason": (
                f"{type(exc).__name__}: {exc}. "
                "Ensure KiCad is running and api.enable_server is true in "
                "kicad_common.json (then restart KiCad)."
            ),
        }

    try:
        version = str(kicad.get_version())
    except Exception as exc:
        return {
            "ok": False,
            "stage": "get_version",
            "reason": f"{type(exc).__name__}: {exc}",
        }

    board_info: dict[str, Any] = {}
    try:
        board = kicad.get_board()
        board_info = {
            "connected": True,
            "filename": getattr(board, "filename", None),
        }
    except Exception as exc:
        board_info = {"connected": False, "reason": str(exc)}

    return {"ok": True, "version": version, "board": board_info}


def list_footprints() -> dict:
    """List footprints on the currently-open board.

    Returns a dict with either ``footprints`` (list of dicts) or ``error``.
    Field extraction is best-effort — kipy's schema is the source of truth
    and evolves across KiCad versions, so we probe attributes defensively.
    """
    try:
        kipy = _import_kipy()
        kicad = kipy.KiCad()
        board = kicad.get_board()
    except Exception as exc:
        return {"ok": False, "reason": f"{type(exc).__name__}: {exc}"}

    out = []
    for fp in board.get_footprints():
        out.append(_footprint_summary(fp))
    return {"ok": True, "count": len(out), "footprints": out}


def _footprint_summary(fp) -> dict:
    """Extract a footprint's headline fields as JSON-safe primitives.

    kipy's schema: fp.reference_field / fp.value_field are ``Field`` objects
    whose ``.text`` is a ``BoardText`` whose ``.value`` is the actual string.
    ``fp.layer`` is an int — we resolve it via the ``BoardLayer`` enum for a name.
    Coordinates are stored internally in nanometers; we also surface mm.
    """
    from kipy.board_types import BoardLayer

    def safe(fn, default=None):
        try:
            return fn()
        except Exception:
            return default

    pos = safe(lambda: fp.position)
    layer_int = safe(lambda: int(fp.layer))
    # BoardLayer is a protobuf EnumTypeWrapper (Name/Value), not a stdlib Enum.
    layer_name = safe(lambda: BoardLayer.Name(layer_int)) if layer_int is not None else None

    x_nm = pos.x if pos is not None else None
    y_nm = pos.y if pos is not None else None

    return {
        "reference": safe(lambda: fp.reference_field.text.value),
        "value": safe(lambda: fp.value_field.text.value),
        "layer": layer_name,
        "layer_id": layer_int,
        "x_nm": x_nm,
        "y_nm": y_nm,
        "x_mm": x_nm / 1_000_000 if x_nm is not None else None,
        "y_mm": y_nm / 1_000_000 if y_nm is not None else None,
        "rotation_deg": safe(lambda: float(fp.orientation.degrees)),
    }


# --- mutation + DRC delta loop ---


def _find_footprint(board, reference: str):
    for fp in board.get_footprints():
        try:
            if fp.reference_field.text.value == reference:
                return fp
        except Exception:
            continue
    return None


def _find_track_by_id(board, track_id: str):
    for t in board.get_tracks():
        try:
            if t.id.value == track_id:
                return t
        except Exception:
            continue
    return None


def _find_via_by_id(board, via_id: str):
    for v in board.get_vias():
        try:
            if v.id.value == via_id:
                return v
        except Exception:
            continue
    return None


def _resolve_layer(layer_name: str) -> int:
    """Resolve a layer name ("F.Cu", "B.Cu", "BL_F_Cu", ...) to a BoardLayer int."""
    from kipy.board_types import BoardLayer
    if hasattr(BoardLayer, layer_name):
        return getattr(BoardLayer, layer_name)
    alt = f"BL_{layer_name.replace('.', '_')}"
    if hasattr(BoardLayer, alt):
        return getattr(BoardLayer, alt)
    raise ValueError(f"unknown board layer {layer_name!r}")


def _layer_name(layer_int: int) -> str:
    from kipy.board_types import BoardLayer
    try:
        return BoardLayer.Name(layer_int)
    except Exception:
        return str(layer_int)


def _connect_board():
    """Shared connect helper. Returns (board, None) or (None, error_dict)."""
    try:
        kipy = _import_kipy()
        kicad = kipy.KiCad()
        return kicad.get_board(), None
    except Exception as exc:
        return None, {"ok": False, "reason": f"{type(exc).__name__}: {exc}"}


def _get_board_for_mutation(batched: bool):
    """Pick the board for a mutation.

    When ``batched=True``, uses the active batch's board — required because one
    kipy client only owns one commit slot, and mutations must stage into the
    batch's open commit, not a fresh connection. When ``batched=False``, opens
    a new connection (the standard one-off path).

    Returns ``(board, error_dict_or_None)``.
    """
    if batched:
        if _active_batch is None:
            return None, {"ok": False,
                          "reason": "batched=True but no active batch — call begin_batch first"}
        return _active_batch.board, None
    return _connect_board()


def _lookup_net(board, name: str):
    for n in board.get_nets():
        if n.name == name:
            return n
    return None


def _project_path(board) -> Optional[Path]:
    """Resolve the .kicad_pro path for the open board, if available."""
    try:
        proj = board.document.project
        proj_dir = Path(proj.path)
        candidate = proj_dir / f"{proj.name}.kicad_pro"
        return candidate if candidate.exists() else None
    except Exception:
        return None


def _snapshot_and_drc(board, cli: KiCadCli, workdir: Path, label: str) -> dict:
    """Serialize the in-memory board to a temp .kicad_pcb and run DRC on it.

    Returns the parsed DRC report (or ``{"error": ...}``). A board with a filled
    zone is refilled in memory for the check (#248): the stored fill predates the
    mutation, so a track laid through a pour would be a clearance error that the
    next refill carves away. ``zones_refilled`` on the report says whether it was;
    a board with no filled zone skips the cost.
    """
    pcb_path = workdir / f"{label}.kicad_pcb"
    text = board.get_as_string()
    pcb_path.write_text(text)
    refill = "(filled_polygon" in text

    # SR-1202: the open project's rules travel with the temp snapshot, through
    # the shared helper. A board with no project on disk is refused (SR-2410):
    # save the project, or make one with ensure_project_file.
    proj_src = _project_path(board)
    report_path = workdir / f"{label}.drc.json"
    res = cli.drc(pcb_path, report_path=report_path, schematic_parity=False,
                  rules_from=proj_src if proj_src is not None else pcb_path,
                  refill_zones=refill)
    if res.report is None:
        return {"error": res.stderr or res.stdout, "returncode": res.returncode}
    res.report["zones_refilled"] = refill
    return res.report


def _drc_delta(before: dict, after: dict) -> dict:
    """Compute added/removed/moved/unchanged violation lists + headline counts.

    Violations are matched by their items' uuids (:mod:`.drc_delta`), so one that
    only changed place or measured value is under ``moved`` with both readings, and
    ``added`` holds only violations that did not exist before. ``refilled`` is true
    when every report was graded after a zone refill.
    """
    def bucket(report: dict, kind: str) -> list[dict]:
        return report.get(kind, []) if isinstance(report, dict) else []

    delta: dict[str, Any] = {"by_kind": {}, "totals": {}}
    for kind in ("violations", "unconnected_items"):
        before_items = bucket(before, kind)
        after_items = bucket(after, kind)
        m = match_violations(before_items, after_items,
                             opens=kind == "unconnected_items")

        delta["by_kind"][kind] = {
            "before_count": len(before_items),
            "after_count": len(after_items),
            "added_count": len(m.added),
            "removed_count": len(m.removed),
            "moved_count": len(m.moved),
            "unchanged_count": m.unchanged,
            "added": m.added,
            "removed": m.removed,
            "moved": m.moved,
        }

    totals_before = sum(d["before_count"] for d in delta["by_kind"].values())
    totals_after = sum(d["after_count"] for d in delta["by_kind"].values())
    totals_added = sum(d["added_count"] for d in delta["by_kind"].values())
    totals_removed = sum(d["removed_count"] for d in delta["by_kind"].values())
    totals_moved = sum(d["moved_count"] for d in delta["by_kind"].values())
    delta["totals"] = {
        "before": totals_before,
        "after": totals_after,
        "added": totals_added,
        "removed": totals_removed,
        "moved": totals_moved,
        "net": totals_after - totals_before,
    }
    graded = [rep for rep in (before, after) if rep]
    delta["refilled"] = bool(graded) and all(rep.get("zones_refilled") for rep in graded)
    return delta


def _snapshot_failures() -> tuple[type[BaseException], ...]:
    """Why a DRC snapshot legitimately does not run (SR-3354): the DRC reasons,
    plus KiCad's IPC refusing or dropping the call that serialises the board."""
    try:
        from kipy import errors
    except ImportError:
        return DRC_COULD_NOT_RUN
    return (*DRC_COULD_NOT_RUN, errors.ApiError, errors.ConnectionError)


def _check_live_vias(board, cli: KiCadCli, vias: list[dict]) -> dict:
    """:func:`.via_net_check.check_via_nets` on the live board (#264). KiCad may have
    put a via that touches another net's fill on that net already, so ``vias``
    carries the nets that were ASKED for."""
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_live_vias_") as td:
        path = Path(td) / "board.kicad_pcb"
        try:
            path.write_text(board.get_as_string())
        except Exception as exc:
            return unrun(exc, expected=_snapshot_failures(), what="via net check")
        return check_via_nets(path, expected=vias, cli=cli)


def _delta_or_unrun(before: dict | None, after: dict | None) -> dict:
    """:func:`_drc_delta`, or ``{"checked": False, "reason": …}`` when a side is
    an ``{"error": …}`` snapshot rather than a report (SR-3354). A delta against
    one counts every violation of the other side as removed (or added): a DRC
    that did not run would read as a board that came out clean."""
    for side, rep in (("before", before), ("after", after)):
        if isinstance(rep, dict) and "error" in rep and "violations" not in rep:
            out = {"checked": False,
                   "reason": f"the {side} DRC did not run: {rep['error']}"[:300]}
            if check_error(rep):
                out[CHECK_ERROR_KEY] = rep[CHECK_ERROR_KEY]
            return out
    return _drc_delta(before or {}, after or {})


def _run_with_drc(
    board,
    cli: KiCadCli,
    label: str,
    apply_fn,
    run_drc: bool,
    batched: bool = False,
) -> dict:
    """Shared harness for mutations, with two modes.

    **Unbatched** (``batched=False``): open a new kipy commit, snapshot DRC,
    run ``apply_fn(commit)``, push the commit, snapshot DRC again, compute a
    delta. Returns ``{ok, drc_before, drc_after, drc_delta, **apply_result}``.

    **Batched** (``batched=True``): stage into the active batch's commit
    without touching DRC. ``board`` is ignored — the batch's board is used so
    the stage lands in the batch's commit slot (kipy binds commits to clients).
    Appends a per-op echo to ``_active_batch.operations`` and returns
    ``{ok, batched: True, **apply_result}``.

    ``apply_fn`` receives the open commit (unbatched) or ``None`` (batched) and
    must stage its changes via ``board.update_items`` / ``create_items`` /
    ``remove_items``. Its return dict is merged into the final result.
    """
    if batched:
        # Hold the batch lock across the whole stage: ``apply_fn`` drives the
        # batch's shared kipy commit slot, so concurrent batched mutations must
        # be serialized (issue SR-244).
        with _BATCH_LOCK:
            if _active_batch is None:
                return {"ok": False,
                        "reason": f"{label}: batched=True but no active batch"}
            try:
                apply_result = apply_fn(None) or {}
            except Exception as exc:
                return {"ok": False,
                        "reason": f"{label}: stage failed: {type(exc).__name__}: {exc}"}
            op_record = {"op": label}
            op_record.update(apply_result)
            _active_batch.operations.append(op_record)
            out: dict[str, Any] = {"ok": True, "batched": True, "op": label}
            out.update(apply_result)
            return out

    with tempfile.TemporaryDirectory(prefix=f"kicad_mcp_{label}_") as td:
        workdir = Path(td)
        drc_before = _snapshot_and_drc(board, cli, workdir, "before") if run_drc else None

        commit = board.begin_commit()
        try:
            apply_result = apply_fn(commit) or {}
            board.push_commit(commit, label)
        except Exception as exc:
            try:
                board.drop_commit(commit)
            except Exception:
                pass
            return {"ok": False, "reason": f"commit failed: {type(exc).__name__}: {exc}"}

        drc_after = _snapshot_and_drc(board, cli, workdir, "after") if run_drc else None

    out = {"ok": True}
    out.update(apply_result)
    if run_drc:
        out["drc_delta"] = _delta_or_unrun(drc_before, drc_after)
        out["drc_before"] = drc_before
        out["drc_after"] = drc_after
    return out


# --- batch lifecycle (Phase 2) ---


def begin_batch(label: str = "batch", run_drc: bool = True) -> dict:
    """Open a new batch: one kipy commit absorbs multiple mutations.

    While a batch is active, mutations called with ``batched=True`` stage into
    the same commit and skip DRC. ``end_batch`` pushes and runs DRC once.

    ``run_drc`` controls whether the "before" snapshot is taken; set False to
    skip DRC on both sides for a pure-commit batch.

    Only one batch may be active per process. Call ``end_batch`` or
    ``rollback_batch`` before starting another.
    """
    global _active_batch
    with _BATCH_LOCK:
        if _active_batch is not None:
            return {"ok": False,
                    "reason": f"batch {_active_batch.label!r} already active — end or rollback it first"}

        board, err = _connect_board()
        if err:
            return err

        cli = KiCadCli()
        # SR-867 audit — OWNED by the batch, not by this function: it has to
        # survive until ``end_batch`` / ``rollback_batch`` takes the "after"
        # snapshot, and both remove it (as does the failure path below). At
        # most one batch exists at a time (``_BATCH_LOCK`` + ``_active_batch``),
        # so this is bounded at one directory, not one per call.
        workdir = Path(tempfile.mkdtemp(prefix="kicad_mcp_batch_"))
        try:
            drc_before = _snapshot_and_drc(board, cli, workdir, "before") if run_drc else None
            commit = board.begin_commit()
        except Exception as exc:
            shutil.rmtree(workdir, ignore_errors=True)
            return {"ok": False, "reason": f"begin_batch failed: {type(exc).__name__}: {exc}"}

        _active_batch = _BatchState(
            board=board, commit=commit, cli=cli, workdir=workdir,
            label=label, drc_before=drc_before,
        )
        return {"ok": True, "label": label, "drc_before_count": _total_drc_count(drc_before) if drc_before is not None else None}


def end_batch(run_drc: bool = True) -> dict:
    """Push the active batch's commit and return the aggregate DRC delta.

    Returns per-operation echoes plus the structured DRC delta the same shape
    as single mutations. If ``begin_batch`` was called with ``run_drc=False``,
    only the ``after`` snapshot is taken (delta is against an empty baseline).
    Vias the batch added are checked as in :func:`add_via` (``via_net_check``).
    """
    global _active_batch
    with _BATCH_LOCK:
        if _active_batch is None:
            return {"ok": False, "reason": "no active batch"}

        batch = _active_batch
        try:
            batch.board.push_commit(batch.commit, batch.label)
        except Exception as exc:
            try:
                batch.board.drop_commit(batch.commit)
            except Exception:
                pass
            shutil.rmtree(batch.workdir, ignore_errors=True)
            _active_batch = None
            return {"ok": False, "reason": f"push failed: {type(exc).__name__}: {exc}"}

        drc_after = None
        defect: list[str] = []
        if run_drc:
            try:
                drc_after = _snapshot_and_drc(batch.board, batch.cli, batch.workdir, "after")
            except Exception as exc:
                drc_after = {"error": f"{type(exc).__name__}: {exc}"}
                defect = mark(drc_after, exc, expected=_snapshot_failures(),
                              what="end_batch DRC")

        result: dict[str, Any] = {
            "ok": True,
            "label": batch.label,
            "operation_count": len(batch.operations),
            "operations": batch.operations,
        }
        if batch.drc_before is not None or drc_after is not None:
            result["drc_before"] = batch.drc_before
            result["drc_after"] = drc_after
            result["drc_delta"] = _delta_or_unrun(batch.drc_before, drc_after)
        if defect:
            result["warnings"] = defect

        if batch.vias:
            attach(result, _check_live_vias(batch.board, batch.cli, list(batch.vias.values()))
                   if run_drc else {"checked": False, "skipped": True,
                                    "reason": "run_drc=False"})

        shutil.rmtree(batch.workdir, ignore_errors=True)
        _active_batch = None
        return result


def rollback_batch() -> dict:
    """Drop the active batch's commit without applying anything.

    Returns the dropped operations list for the agent's audit trail.
    """
    global _active_batch
    with _BATCH_LOCK:
        if _active_batch is None:
            return {"ok": False, "reason": "no active batch"}

        batch = _active_batch
        try:
            batch.board.drop_commit(batch.commit)
            drop_err = None
        except Exception as exc:
            drop_err = f"drop failed: {type(exc).__name__}: {exc}"

        shutil.rmtree(batch.workdir, ignore_errors=True)
        _active_batch = None
        return {
            "ok": drop_err is None,
            "rolled_back": True,
            "label": batch.label,
            "operations_dropped": len(batch.operations),
            "operations": batch.operations,
            "reason": drop_err,
        }


def batch_status() -> dict:
    """Return whether a batch is active and its pending operation count."""
    with _BATCH_LOCK:
        if _active_batch is None:
            return {"ok": True, "active": False}
        return {
            "ok": True,
            "active": True,
            "label": _active_batch.label,
            "operation_count": len(_active_batch.operations),
        }


def _total_drc_count(report: Optional[dict]) -> int:
    if not isinstance(report, dict):
        return 0
    return len(report.get("violations", []) or []) + len(report.get("unconnected_items", []) or [])


# --- mutations ---


def _check_items_kept(result: dict, before: dict, fp_after, verb: str) -> dict:
    """Read the footprint's children back after ``verb`` and fail loudly if any
    went missing (#421): ``footprint_items`` always, and ``ok: False`` with a
    reason when a kind lost an item or a 3D model vanished. The commit has
    already been pushed then, so the reason says how to get the part back."""
    check = read_back(before, fp_after)
    result["footprint_items"] = check
    if not check["ok"]:
        result["ok"] = False
        lost = check["lost"] if check["after"] is not None else "unreadable"
        result["reason"] = (
            f"{verb} was committed but the footprint came back without some of "
            f"its items (lost: {lost}; models missing: "
            f"{check['models_missing']}). Undo it in KiCad (Ctrl+Z, or "
            "rollback_batch for a batch) to get them back.")
    return result



def move_footprint(
    reference: str,
    x_mm: float,
    y_mm: float,
    run_drc: bool = True,
    batched: bool = False,
    constraints_path: Optional[str] = None,
    force: bool = False,
) -> dict:
    """Move a footprint to an absolute (x_mm, y_mm) position.

    When ``batched=True``, stages into the active batch instead of pushing its
    own commit; ``run_drc`` is ignored in that case (DRC runs once in
    ``end_batch``). Returns ``before``/``after`` positions and, for unbatched
    calls, the usual DRC delta.

    When ``constraints_path`` points at a ``.constraints.json`` sidecar, refs
    listed in the ``fixed`` block refuse to move with a structured reason.
    Pass ``force=True`` to override per call. Constraint violations return
    early — no kipy commit is pushed.
    """
    refusal = _check_constraint(reference, constraints_path, force, op="move",
                                new_x_mm=x_mm, new_y_mm=y_mm)
    if refusal is not None:
        return refusal

    board, err = _get_board_for_mutation(batched)
    if err:
        return err
    from kipy.geometry import Vector2

    fp = _find_footprint(board, reference)
    if fp is None:
        return {"ok": False, "reason": f"footprint {reference!r} not found"}

    before_pos = {"x_nm": fp.position.x, "y_nm": fp.position.y,
                  "x_mm": fp.position.x / 1e6, "y_mm": fp.position.y / 1e6}

    def apply(commit):
        fp.position = Vector2.from_xy_mm(x_mm, y_mm)
        board.update_items(fp)

    result = _run_with_drc(board, KiCadCli(), f"move {reference}", apply, run_drc, batched=batched)
    if not result["ok"]:
        return result
    fp_after = _find_footprint(board, reference)
    after_pos = {"x_nm": fp_after.position.x, "y_nm": fp_after.position.y,
                 "x_mm": fp_after.position.x / 1e6, "y_mm": fp_after.position.y / 1e6}
    result["reference"] = reference
    result["before"] = before_pos
    result["after"] = after_pos
    return result


def rotate_footprint(reference: str, degrees: float, run_drc: bool = True,
                     batched: bool = False,
                     constraints_path: Optional[str] = None,
                     force: bool = False) -> dict:
    """Rotate a footprint by ``degrees`` (relative; positive = counter-clockwise).

    To set an absolute orientation, read the current value via ``list_footprints``
    and pass ``degrees = target - current``. Honors
    ``constraints_path`` — fixed refs refuse unless ``force=True``.

    A fixed ref's rotation tolerance is checked against the *magnitude* of this
    relative turn: because the refusal must short-circuit before any kipy call
    (no board read), we evaluate ``|degrees|`` against ``rot_tolerance_deg``
    rather than the resulting absolute orientation. A rotation by more than the
    ref's ``rot_tolerance_deg`` (default 0 → any turn) refuses.

    The footprint's children are rotated on the client (KiCad's IPC takes them
    in board coordinates) by :func:`footprint_items.set_orientation_keeping_items`,
    which keeps every child — kipy 0.9.3's own setter drops the 3D model and
    anything else it does not rotate (#421). Afterwards the part is read back:
    ``footprint_items`` holds the per-kind item counts before and after, and a
    lost item or 3D model makes the result ``ok: False`` with a reason, though
    the commit has been pushed. A child the client cannot rotate (a dimension,
    a barcode) keeps its board position and is named in ``unrotated_items``
    and ``warnings``.
    """
    refusal = None
    if constraints_path and not force:
        # Express the relative turn as an angular delta off the pinned rotation
        # so the tolerance check sees |degrees| without needing the live pose.
        from . import constraints as _c
        try:
            _loaded = _c.load_constraints(constraints_path)
        except _c.ConstraintsSchemaError as exc:
            return {"ok": False, "reason": f"constraints file invalid: {exc}"}
        _c_entry = _loaded.get(reference)
        _pinned = _c_entry.rotation_deg if _c_entry is not None else None
        _new_rot = (_pinned + degrees) if _pinned is not None else None
        refusal = _c.refuse_if_fixed(
            _loaded, reference, op="rotate", force=force,
            new_rotation_deg=_new_rot,
        )
    if refusal is not None:
        return refusal
    board, err = _get_board_for_mutation(batched)
    if err:
        return err
    from kipy.geometry import Angle

    fp = _find_footprint(board, reference)
    if fp is None:
        return {"ok": False, "reason": f"footprint {reference!r} not found"}

    before_deg = float(fp.orientation.degrees)
    target_deg = before_deg + degrees
    before_items = snapshot(fp)
    unrotated: list[str] = []

    def apply(commit):
        # Not ``fp.orientation = …``: kipy 0.9.3's setter drops every child it
        # does not rotate, the 3D model included (#421).
        unrotated.extend(set_orientation_keeping_items(
            fp, Angle.from_degrees(target_deg)))
        board.update_items(fp)

    result = _run_with_drc(board, KiCadCli(), f"rotate {reference} {degrees:+g}",
                           apply, run_drc, batched=batched)
    if not result["ok"]:
        return result
    fp_after = _find_footprint(board, reference)
    result["reference"] = reference
    result["before"] = {"rotation_deg": before_deg}
    result["after"] = {"rotation_deg": (float(fp_after.orientation.degrees)
                                        if fp_after is not None else None)}
    if unrotated:
        result["unrotated_items"] = unrotated
        result.setdefault("warnings", []).append(
            f"{reference}: {len(unrotated)} footprint item(s) of a kind the "
            f"IPC client cannot rotate kept their board position: {unrotated}")
    return _check_items_kept(result, before_items, fp_after, "the rotation")


def _flip(board, fp, reference: str, run_drc: bool, batched: bool, label: str) -> dict:
    """Flip ``fp`` with KiCad's own flip and read it back (#424). Refuses,
    committing nothing, where this KiCad cannot flip."""
    refusal = footprint_flip.refusal(board, reference)
    if refusal is not None:
        return refusal
    from kipy.board_types import BoardLayer
    from kipy.errors import ApiError
    from kipy.proto.common import ApiStatusCode

    before_layer = int(fp.layer)
    side = "B" if before_layer == BoardLayer.BL_F_Cu else "F"
    before_items = snapshot(fp)
    centre = (int(fp.position.x), int(fp.position.y))
    pads_before = pad_positions(fp)
    unhandled: list[str] = []

    def apply(commit):
        try:
            flipped = board.flip_items(fp)
        except ApiError as exc:
            if exc.code in (ApiStatusCode.AS_UNHANDLED, ApiStatusCode.AS_UNIMPLEMENTED):
                unhandled.append(str(exc))
            raise
        if not flipped:
            raise footprint_flip.NotFlippedError(reference)

    result = _run_with_drc(board, KiCadCli(), label, apply, run_drc, batched=batched)
    if unhandled:
        return footprint_flip.unhandled_refusal(reference, unhandled[0])
    if not result["ok"]:
        return result
    fp_after = _find_footprint(board, reference)
    result["reference"] = reference
    result["before"] = {"layer": _layer_name(before_layer), "layer_id": before_layer}
    if fp_after is not None:
        result["after"] = {"layer": _layer_name(int(fp_after.layer)),
                           "layer_id": int(fp_after.layer)}
    result = _check_items_kept(result, before_items, fp_after, "the flip")
    sides = side_check(fp_after, side, centre=centre, pads_before=pads_before)
    result["side_check"] = sides
    why = footprint_flip.side_failure(sides, reference)
    if why:
        result["ok"] = False
        result["reason"] = "; ".join(filter(None, [result.get("reason"), why]))
    return result


def _outer_copper(layer: str) -> tuple[int | None, dict | None]:
    """``(layer id, None)`` for ``"F.Cu"`` / ``"B.Cu"``, else ``(None, refusal)``."""
    from kipy.board_types import BoardLayer
    try:
        target = _resolve_layer(layer)
    except ValueError as e:
        return None, {"ok": False, "reason": str(e)}
    if target not in (BoardLayer.BL_F_Cu, BoardLayer.BL_B_Cu):
        return None, {"ok": False, "reason": (
            f"a footprint sits on F.Cu or B.Cu, not {layer!r}; nothing was changed")}
    return target, None


def set_footprint_layer(reference: str, layer: str, run_drc: bool = True,
                        batched: bool = False,
                        constraints_path: Optional[str] = None,
                        force: bool = False) -> dict:
    """Put a footprint on ``"F.Cu"`` or ``"B.Cu"``.

    A footprint's side is not a field to set: moving it to the other side is
    KiCad's flip, and that is what this does (:func:`flip_footprint`, with the
    same refusal on a KiCad older than 10.0.6 and the same read-back). The
    part's current side is a no-op (``changed: False``, nothing committed); any
    other layer is refused. It never writes the layer field alone, which left
    the pads and graphics on the old side (#424). Honors ``constraints_path`` —
    fixed refs refuse unless ``force=True``.
    """
    refusal = _check_constraint(reference, constraints_path, force,
                                op="set_layer", new_layer=layer)
    if refusal is not None:
        return refusal
    board, err = _get_board_for_mutation(batched)
    if err:
        return err
    fp = _find_footprint(board, reference)
    if fp is None:
        return {"ok": False, "reason": f"footprint {reference!r} not found"}
    target, bad = _outer_copper(layer)
    if bad:
        return bad
    current = int(fp.layer)
    if current == target:
        here = {"layer": _layer_name(current), "layer_id": current}
        return {"ok": True, "changed": False, "reference": reference,
                "before": here, "after": dict(here)}
    return _flip(board, fp, reference, run_drc, batched, f"set_layer {reference}")


def flip_footprint(reference: str, run_drc: bool = True, batched: bool = False,
                   constraints_path: Optional[str] = None,
                   force: bool = False) -> dict:
    """Move a footprint to the other side of the board with KiCad's own flip.

    Calls ``Board.flip_items`` (left-right, as the PCB Editor's F key), which
    needs KiCad 10.0.6 or newer; on an older KiCad, or one that answers that it
    has no ``FlipItems`` handler, it refuses (``refused: "flip_unsupported"``,
    ``committed: False``) before anything is committed. In a batch the flip
    joins the batch's open commit, as KiCad's handler takes the client's
    current commit.

    After the flip the part is read back: ``footprint_items`` counts its items
    by kind (#421) and ``side_check`` (#424) confirms the footprint, every SMD
    pad's copper / mask / paste and every silk / courtyard / fab child is on
    the new side and the pads were mirrored. Either failing makes the result
    ``ok: False`` with what is wrong, though the commit was pushed.

    Honors ``constraints_path`` — fixed refs refuse unless ``force=True``.
    """
    refusal = _check_constraint(reference, constraints_path, force, op="flip")
    if refusal is not None:
        return refusal
    board, err = _get_board_for_mutation(batched)
    if err:
        return err
    fp = _find_footprint(board, reference)
    if fp is None:
        return {"ok": False, "reason": f"footprint {reference!r} not found"}
    return _flip(board, fp, reference, run_drc, batched, f"flip {reference}")


# --- track mutations ---


def _track_summary(t) -> dict:
    return {
        "id": t.id.value,
        "net": t.net.name,
        "layer": _layer_name(int(t.layer)),
        "layer_id": int(t.layer),
        "start_mm": [t.start.x / 1e6, t.start.y / 1e6],
        "end_mm": [t.end.x / 1e6, t.end.y / 1e6],
        "width_nm": int(t.width),
        "width_mm": int(t.width) / 1e6,
    }


def _via_summary(v) -> dict:
    drill = v.padstack.drill
    return {
        "id": v.id.value,
        "net": v.net.name,
        "position_mm": [v.position.x / 1e6, v.position.y / 1e6],
        "diameter_nm": int(v.diameter),
        "drill_diameter_nm": int(v.drill_diameter),
        "layer_from": _layer_name(int(drill.start_layer)),
        "layer_to": _layer_name(int(drill.end_layer)),
    }


# Fallback track width when the netclass lookup gives nothing (#279: it is
# reported as ``width_source: "default"``, with a warning).
_DEFAULT_TRACK_WIDTH_NM = 200_000


def _netclass_entry(board, net):
    """``net``'s kipy ``NetClass``, or ``None`` when KiCad does not give one."""
    from kipy import errors
    try:
        nc = board.get_netclass_for_nets(net)
    except (errors.ApiError, errors.ConnectionError):
        return None
    return nc.get(net.name) if isinstance(nc, dict) else None


def _resolve_track_width(board, net, width_mm: float | None = None) -> tuple[int, str]:
    """``(width_nm, source)``; source is ``explicit`` (caller), ``netclass`` or
    ``default`` (#279)."""
    if width_mm is not None:
        return round(float(width_mm) * 1e6), "explicit"
    # kipy's NetClass.track_width is ``None`` when the class does not set it.
    width = getattr(_netclass_entry(board, net), "track_width", None)
    return (int(width), "netclass") if width else (_DEFAULT_TRACK_WIDTH_NM, "default")


def _report_track_width(result: dict, created: list[dict], requested_nm: int,
                        source: str) -> None:
    """Say how wide the created tracks are and where that number came from (#279).

    ``width_nm`` is what KiCad made, not the request: one number when every
    segment agrees, else ``None`` (each ``created`` entry has its own).
    """
    widths = {t["width_nm"] for t in created}
    result["width_nm"] = next(iter(widths)) if len(widths) == 1 else None
    result["requested_width_nm"] = requested_nm
    result["width_source"] = source
    if source == "default":
        result.setdefault("warnings", []).append(
            f"no netclass track width for this net: used the built-in "
            f"{requested_nm / 1e6:g} mm")
    if widths - {requested_nm}:
        result.setdefault("warnings", []).append(
            f"created track widths are {sorted(widths)} nm, requested {requested_nm} nm")


# Fallback via size when the netclass lookup gives nothing (issue #247: it is
# reported as ``size_source: "default"``, never as a netclass value).
_DEFAULT_VIA_DIAMETER_NM = 450_000
_DEFAULT_VIA_DRILL_NM = 300_000


def _netclass_via(board, net) -> tuple[int | None, int | None]:
    """(via_diameter, via_drill) in nm from ``net``'s netclass.

    Either value is ``None`` when the lookup fails or the class does not set
    it — the caller decides the fallback and reports it (#247).
    """
    entry = _netclass_entry(board, net)
    if entry is None:
        return None, None
    dia = getattr(entry, "via_diameter", None)
    drill = getattr(entry, "via_drill", None)
    return (int(dia) if dia else None), (int(drill) if drill else None)


def _resolve_via_size(board, net, diameter_mm, drill_mm):
    """Pick the via size ``add_via`` will commit, and say where each number
    came from: ``explicit`` (caller), ``netclass`` or ``default`` (#247).

    Returns ``(diameter_nm, drill_nm, sources, error)``; ``error`` is a
    reason string when an explicit size is unusable.
    """
    nc_dia, nc_drill = (None, None)
    if diameter_mm is None or drill_mm is None:
        nc_dia, nc_drill = _netclass_via(board, net)
    sources = {}
    picked = []
    for key, given, from_nc, fallback in (
        ("diameter", diameter_mm, nc_dia, _DEFAULT_VIA_DIAMETER_NM),
        ("drill", drill_mm, nc_drill, _DEFAULT_VIA_DRILL_NM),
    ):
        if given is not None:
            picked.append(round(float(given) * 1e6))
            sources[key] = "explicit"
        elif from_nc is not None:
            picked.append(from_nc)
            sources[key] = "netclass"
        else:
            picked.append(fallback)
            sources[key] = "default"
    dia, drill = picked
    if dia <= 0 or drill <= 0:
        return dia, drill, sources, "via diameter and drill must be positive"
    if drill >= dia:
        return dia, drill, sources, (
            f"via drill {drill / 1e6:.3f} mm must be smaller than its "
            f"diameter {dia / 1e6:.3f} mm")
    return dia, drill, sources, None


def _overall_size_source(sources: dict) -> str:
    """One word for ``size_source``: ``default`` if any number fell back,
    else ``netclass`` if any came from the netclass, else ``explicit``."""
    for word in ("default", "netclass"):
        if word in sources.values():
            return word
    return "explicit"


def add_track(
    net: str,
    layer: str,
    points_mm: list,
    width_mm: Optional[float] = None,
    run_drc: bool = True,
    batched: bool = False,
) -> dict:
    """Add a chain of tracks connecting ``points_mm`` on ``net`` / ``layer``.

    ``points_mm`` is a list of ``[x, y]`` pairs. For N points, N-1 straight
    segments are created. ``width_mm`` defaults to the net's netclass width, else
    0.2 mm; ``width_source`` says which, with a warning on the fallback (#279).
    ``width_nm`` is the width of the tracks KiCad created. Returns the list of
    created track summaries.
    """
    board, err = _get_board_for_mutation(batched)
    if err:
        return err
    from kipy.board_types import Track
    from kipy.geometry import Vector2

    pts = [(float(p[0]), float(p[1])) for p in points_mm]
    if len(pts) < 2:
        return {"ok": False, "reason": "need at least 2 points"}

    n = _lookup_net(board, net)
    if n is None:
        return {"ok": False, "reason": f"net {net!r} not found"}
    try:
        layer_id = _resolve_layer(layer)
    except ValueError as e:
        return {"ok": False, "reason": str(e)}

    width_nm, width_source = _resolve_track_width(board, n, width_mm)

    tracks_to_create = []
    for a, b in zip(pts[:-1], pts[1:]):
        t = Track()
        t.start = Vector2.from_xy_mm(*a)
        t.end = Vector2.from_xy_mm(*b)
        t.layer = layer_id
        t.width = width_nm
        t.net = n
        tracks_to_create.append(t)

    created_summaries: list[dict] = []

    def apply(commit):
        # Build summaries from the create_items() return. In batched mode the
        # commit hasn't been pushed yet, so board.get_tracks() won't see them —
        # the returned wrappers are our only handle.
        for c in board.create_items(tracks_to_create):
            created_summaries.append(_track_summary(c))

    result = _run_with_drc(
        board, KiCadCli(),
        f"add_track {net} ({len(tracks_to_create)} seg)", apply, run_drc,
        batched=batched,
    )
    if not result["ok"]:
        return result
    result["net"] = net
    result["layer"] = _layer_name(layer_id)
    _report_track_width(result, created_summaries, width_nm, width_source)
    result["created_count"] = len(created_summaries)
    result["created"] = created_summaries
    return result


def delete_track(track_id: str, run_drc: bool = True, batched: bool = False) -> dict:
    """Remove a single track by its KIID string."""
    board, err = _get_board_for_mutation(batched)
    if err:
        return err
    t = _find_track_by_id(board, track_id)
    if t is None:
        return {"ok": False, "reason": f"track {track_id!r} not found"}
    summary = _track_summary(t)

    def apply(commit):
        board.remove_items(t)

    result = _run_with_drc(board, KiCadCli(), f"delete_track {track_id[:8]}",
                           apply, run_drc, batched=batched)
    if not result["ok"]:
        return result
    result["deleted"] = summary
    return result


def reroute_net(net: str, strategy: str = "straight_line", run_drc: bool = True,
                batched: bool = False) -> dict:
    """Delete all tracks on ``net`` and re-route via the chosen strategy.

    Strategies:
      * ``"delete_only"`` — just remove all existing tracks; add nothing.
      * ``"straight_line"`` — delete existing tracks, then chain pad centers
        (pad0 → pad1 → … → padN-1) with straight segments on F.Cu using the
        netclass default width. Dumbest-possible placeholder so the agent
        can observe DRC without calling a real autorouter.

    This is not a real autorouter. DRC violations are expected for anything
    more complex than a 2-pad net; straight_line ignores obstacles. The width is
    reported as in :func:`add_track` (``width_nm``, ``width_source``).
    """
    board, err = _get_board_for_mutation(batched)
    if err:
        return err
    from kipy.board_types import Track
    from kipy.geometry import Vector2

    if strategy not in ("delete_only", "straight_line"):
        return {"ok": False, "reason": f"unknown strategy {strategy!r}"}

    n = _lookup_net(board, net)
    if n is None:
        return {"ok": False, "reason": f"net {net!r} not found"}

    items = board.get_items_by_net(n)
    existing_tracks = [it for it in items if type(it).__name__ == "Track"]
    pads = [it for it in items if type(it).__name__ == "Pad"]

    deleted_summaries = [_track_summary(t) for t in existing_tracks]
    new_tracks: list = []
    layer_id = None

    if strategy == "straight_line":
        if len(pads) < 2:
            return {"ok": False,
                    "reason": f"straight_line needs ≥2 pads on {net!r}, found {len(pads)}"}
        from kipy.board_types import BoardLayer
        layer_id = BoardLayer.BL_F_Cu
        width_nm, width_source = _resolve_track_width(board, n)
        pad_positions = [(p.position.x, p.position.y) for p in pads]
        for (ax, ay), (bx, by) in zip(pad_positions[:-1], pad_positions[1:]):
            t = Track()
            t.start = Vector2.from_xy(ax, ay)
            t.end = Vector2.from_xy(bx, by)
            t.layer = layer_id
            t.width = width_nm
            t.net = n
            new_tracks.append(t)

    created_summaries: list[dict] = []

    def apply(commit):
        if existing_tracks:
            board.remove_items(existing_tracks)
        if new_tracks:
            for c in board.create_items(new_tracks):
                created_summaries.append(_track_summary(c))

    result = _run_with_drc(
        board, KiCadCli(),
        f"reroute_net {net} ({strategy})", apply, run_drc,
        batched=batched,
    )
    if not result["ok"]:
        return result
    result["net"] = net
    result["strategy"] = strategy
    result["deleted_count"] = len(deleted_summaries)
    result["deleted"] = deleted_summaries
    result["created_count"] = len(created_summaries)
    result["created"] = created_summaries
    if strategy == "straight_line":
        result["layer"] = _layer_name(layer_id)
        result["pad_count"] = len(pads)
        _report_track_width(result, created_summaries, width_nm, width_source)
    return result


# --- via mutations ---


def _copper_span(board, layer_from: str,
                 layer_to: str) -> tuple[list[int], list[int], str | None]:
    """``(span, all_copper, error)``: the enabled copper layers a via from
    ``layer_from`` to ``layer_to`` passes, top to bottom, and the board's whole
    copper stack.

    ``BoardLayer`` numbers copper in stack order (F.Cu, In1 … In30, B.Cu).
    """
    from kipy import errors
    from kipy.board_types import is_copper_layer
    try:
        from_id, to_id = _resolve_layer(layer_from), _resolve_layer(layer_to)
        copper = sorted(int(x) for x in board.get_enabled_layers() if is_copper_layer(int(x)))
    except (errors.ApiError, errors.ConnectionError) as exc:
        return [], [], f"cannot read the board's layers: {type(exc).__name__}: {exc}"
    except ValueError as exc:
        return [], [], str(exc)
    for layer in (from_id, to_id):
        if layer not in copper:
            return [], copper, f"{_layer_name(layer)} is not a copper layer of this board"
    if from_id == to_id:
        return [], copper, "a via needs two different copper layers"
    lo, hi = sorted((from_id, to_id))
    return [x for x in copper if lo <= x <= hi], copper, None


#: Via build options of ``add_via``: option -> (proto enum, set, not set, left to
#: the board's own setting).
_VIA_OPTIONS = {
    "tented": ("SolderMaskMode", "SMM_MASKED", "SMM_UNMASKED", "SMM_FROM_DESIGN_RULES"),
    "filled": ("ViaDrillFillingMode", "VDFM_FILLED", "VDFM_UNFILLED",
               "VDFM_FROM_DESIGN_RULES"),
    "capped": ("ViaDrillCappingMode", "VDCM_CAPPED", "VDCM_UNCAPPED",
               "VDCM_FROM_DESIGN_RULES"),
}


def _build_via_padstack(v, span: list[int], dia_nm: int, drill_nm: int,
                        options: dict[str, bool | None]) -> None:
    """Write every padstack field of a new via (#247, #279).

    No via already on the board is copied: its fill, cap, tenting, zone
    connection and layer set used to reach the new via silently. What the caller
    leaves at ``None`` is ``*_FROM_DESIGN_RULES``, KiCad's "use the board setup".
    """
    from kipy.proto.board import board_types_pb2 as bt

    def mode(option: str) -> int:
        enum, on, off, board_default = _VIA_OPTIONS[option]
        given = options.get(option)
        return getattr(bt, enum).Value(board_default if given is None else on if given else off)

    ps = v.padstack.proto
    ps.Clear()
    v.diameter = dia_nm  # makes it PST_NORMAL: one size on every copper layer
    v.drill_diameter = drill_nm
    v.padstack.layers = span
    ps.copper_layers[0].shape = bt.PSS_CIRCLE
    ps.drill.start_layer, ps.drill.end_layer = span[0], span[-1]
    ps.drill.shape = bt.DS_CIRCLE
    ps.drill.filled = mode("filled")
    ps.drill.capped = mode("capped")
    ps.unconnected_layer_removal = bt.ULR_KEEP
    ps.zone_settings.zone_connection = bt.ZCS_INHERITED
    for side in (ps.front_outer_layers, ps.back_outer_layers):
        side.solder_mask_mode = mode("tented")
        side.solder_paste_mode = bt.SPM_FROM_DESIGN_RULES
        side.plugging_mode = bt.VPM_FROM_DESIGN_RULES
        side.covering_mode = bt.VCM_FROM_DESIGN_RULES


def _via_build(v) -> dict:
    """How a via is built: its type, padstack layers and the ``_VIA_OPTIONS``, each
    ``True``, ``False`` or ``"board_default"``."""
    from kipy.board_types import ViaType
    from kipy.proto.board import board_types_pb2 as bt

    def read(option: str, value: int) -> bool | str:
        enum, on, off, _default = _VIA_OPTIONS[option]
        values = getattr(bt, enum)
        return {values.Value(on): True, values.Value(off): False}.get(value, "board_default")

    ps = v.padstack.proto
    return {
        "type": ViaType.Name(v.type),
        "padstack_layers": [_layer_name(int(x)) for x in ps.layers],
        "filled": read("filled", ps.drill.filled),
        "capped": read("capped", ps.drill.capped),
        "tented_front": read("tented", ps.front_outer_layers.solder_mask_mode),
        "tented_back": read("tented", ps.back_outer_layers.solder_mask_mode),
    }


def _option_mismatches(got: dict, options: dict[str, bool | None]) -> list[str]:
    """Warnings for build options the caller set and the created via does not have."""
    keys = {"filled": ["filled"], "capped": ["capped"], "tented": ["tented_front", "tented_back"]}
    return [f"created via has {key}={got.get(key)!r}, requested {given}"
            for option, given in options.items() if given is not None
            for key in keys[option] if got.get(key) is not given]


def _read_back_via(board, summary: dict, batched: bool) -> tuple[dict, str]:
    """The created via as the board holds it after the commit (#247).

    Unbatched, the via is looked up on the board by id; batched, the commit
    is not pushed yet, so the ``create_items`` reply is the only handle.
    """
    from kipy import errors
    if not batched:
        try:
            on_board = _find_via_by_id(board, summary["id"])
        except (errors.ApiError, errors.ConnectionError):
            on_board = None
        if on_board is not None:
            return {**_via_summary(on_board), **_via_build(on_board)}, "board"
    return summary, "create_items"


def add_via(
    net: str,
    layer_from: str,
    layer_to: str,
    x_mm: float,
    y_mm: float,
    run_drc: bool = True,
    batched: bool = False,
    diameter_mm: float | None = None,
    drill_mm: float | None = None,
    tented: bool | None = None,
    filled: bool | None = None,
    capped: bool | None = None,
) -> dict:
    """Create a through-or-blind via at (x_mm, y_mm) on ``net``.

    Diameter and drill are ``diameter_mm`` / ``drill_mm`` when given, else the
    net's netclass via size, else 0.45 / 0.30 mm; ``size_source`` (and the
    per-number ``size_sources``) say which (#247). ``layer_from`` /
    ``layer_to`` define the copper layer span (e.g. ``"F.Cu"`` → ``"B.Cu"``
    is a through via, whatever lies between); both must be copper layers this
    board has.

    ``tented`` / ``filled`` / ``capped`` left at ``None`` follow the board setup.
    The padstack is built from these arguments alone: nothing is copied from a
    via already on the board (#279).

    The reported ``diameter_nm`` / ``drill_nm`` are read back from the
    created via, not echoed from the request; ``requested_*`` carry what was
    asked for and ``size_matches_request`` compares the two. ``created[0]``
    also carries the via's type, padstack layers and build flags as KiCad holds
    them; a flag that differs from the request is a warning.

    With ``run_drc`` the board is read back for the via's net (#264): ``ok`` is
    ``False`` with ``error: "via_net_changed"`` when KiCad holds it on another net
    or it meets another net's copper, which DRC does not report. The via is still
    on the board. A batched via is checked by ``end_batch``.
    """
    board, err = _get_board_for_mutation(batched)
    if err:
        return err
    from kipy.board_types import Via, ViaType
    from kipy.geometry import Vector2

    n = _lookup_net(board, net)
    if n is None:
        return {"ok": False, "reason": f"net {net!r} not found"}
    span, copper, span_err = _copper_span(board, layer_from, layer_to)
    if span_err:
        return {"ok": False, "reason": span_err}

    via_dia, via_drill, sources, size_err = _resolve_via_size(
        board, n, diameter_mm, drill_mm)
    if size_err:
        return {"ok": False, "reason": size_err}

    v = Via()
    v.position = Vector2.from_xy_mm(x_mm, y_mm)
    v.net = n
    v.type = ViaType.VT_THROUGH if span == copper else ViaType.VT_BLIND_BURIED
    options = {"tented": tented, "filled": filled, "capped": capped}
    _build_via_padstack(v, span, via_dia, via_drill, options)

    created_summaries: list[dict] = []

    def apply(commit):
        for c in board.create_items(v):
            created_summaries.append({**_via_summary(c), **_via_build(c)})
        if batched and _active_batch is not None:
            _active_batch.vias.update((s["id"], asked) for s in created_summaries)

    asked = {"at_mm": [x_mm, y_mm], "net": net}
    cli = KiCadCli()
    result = _run_with_drc(
        board, cli,
        f"add_via {net} @ ({x_mm:.2f},{y_mm:.2f})", apply, run_drc,
        batched=batched,
    )
    if not result["ok"]:
        return result
    read_from = "create_items"
    if created_summaries:
        created_summaries[0], read_from = _read_back_via(
            board, created_summaries[0], batched)
    got = created_summaries[0] if created_summaries else {}
    result["net"] = net
    result["layer_from"] = _layer_name(span[0])
    result["layer_to"] = _layer_name(span[-1])
    result["diameter_nm"] = got.get("diameter_nm")
    result["drill_nm"] = got.get("drill_diameter_nm")
    result["size_read_from"] = read_from
    result["requested_diameter_nm"] = via_dia
    result["requested_drill_nm"] = via_drill
    result["size_source"] = _overall_size_source(sources)
    result["size_sources"] = sources
    result["padstack_source"] = "fresh"  # never a copy of another via (#279)
    result["size_matches_request"] = (
        result["diameter_nm"] == via_dia and result["drill_nm"] == via_drill)
    if not result["size_matches_request"]:
        result.setdefault("warnings", []).append(
            f"created via is {result['diameter_nm']}/{result['drill_nm']} nm, "
            f"requested {via_dia}/{via_drill} nm")
    if got and (off := _option_mismatches(got, options)):
        result.setdefault("warnings", []).extend(off)
    result["created_count"] = len(created_summaries)
    result["created"] = created_summaries
    if not batched:
        attach(result, _check_live_vias(board, cli, [asked]) if run_drc else {
            "checked": False, "skipped": True, "reason": "run_drc=False"})
    return result


def delete_via(via_id: str, run_drc: bool = True, batched: bool = False) -> dict:
    """Remove a single via by its KIID string."""
    board, err = _get_board_for_mutation(batched)
    if err:
        return err
    v = _find_via_by_id(board, via_id)
    if v is None:
        return {"ok": False, "reason": f"via {via_id!r} not found"}
    summary = _via_summary(v)

    def apply(commit):
        board.remove_items(v)
        if batched and _active_batch is not None:
            _active_batch.vias.pop(summary["id"], None)

    result = _run_with_drc(board, KiCadCli(), f"delete_via {via_id[:8]}",
                           apply, run_drc, batched=batched)
    if not result["ok"]:
        return result
    result["deleted"] = summary
    return result

"""``build_sch`` — the single-sheet schematic entry point, sch_gd only since SR-1732.

Until SR-1732 ``build_sch`` was the 3,520-line legacy writer (``sch/legacy_emit.py``) with the
sch_gd pipeline reached through an ``engine=`` switch and an ``"auto"`` resolver that fell
back to legacy for a ``CircuitSpec`` or a duplicate-ref spec (SR-1768). The legacy writer is
deleted (decision ``design/legacy_engine_decision_2026-09-23.md``, tracking SR-1727), so this
is the thin entry that is left: it validates, then hands the dict spec to
:func:`~.gd_bridge._build_sch_via_sch_gd`.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from .gd_bridge import _build_sch_via_sch_gd
from .uuids import sheet_uuid_for

REMOVED_ENGINE_MESSAGE = (
    "engine='legacy' was removed (decision design/legacy_engine_decision_2026-09-23.md). "
    "Use engine='auto' / 'sch_gd' for a schematic — pass the JSON dict "
    "spec — or build_project(schematic=False) for the board only")


def check_engine(engine: str, where: str) -> None:
    """Refuse an engine that no longer exists, naming the replacement."""
    if engine == "legacy":
        msg = f"{where}: {REMOVED_ENGINE_MESSAGE}"
        raise ValueError(msg)
    if engine not in ("auto", "sch_gd"):
        msg = f"{where}: unknown engine {engine!r} (expected 'auto' or 'sch_gd')"
        raise ValueError(msg)


def build_sch(
    spec: dict,
    out_path: Path | str,
    *,
    sheet_uuid: Optional[str] = None,
    stock_library_root: Optional[Path | str] = None,
    preserve_edits: bool = True,
    extra_lib_symbols: Optional[dict[str, str]] = None,
    hierarchical_nets: Optional[dict[str, str]] = None,
    global_nets: Optional[dict[str, str]] = None,
    one_global_nets: dict[str, str] | None = None,
    instance_path: Optional[str] = None,
    emit_sheet_instances_block: bool = True,
    instance_project: str = "",
    skip_pwr_flag_for: Optional[set[str]] = None,
    engine: str = "auto",
    lever_budget_seconds: float | None = None,
    sch_gd_levers: dict | None = None,
) -> dict:
    """Emit a ``.kicad_sch`` from the JSON ``spec`` through the sch_gd pipeline.

    ``engine`` is ``"auto"`` or ``"sch_gd"`` (the same thing); ``"legacy"`` raises with the
    replacement. ``spec`` must be the dict — sch_gd reads ``_lib_symbols`` and the placement /
    motif hints off it, which a ``CircuitSpec`` does not carry (SR-1729 / SR-1768).
    ``stock_library_root`` is refused by the pipeline (preloaded symbols only). The other
    keywords are the hierarchy contract ``build_multi_sheet_project`` uses per sub-sheet,
    the SR-708 lever budget and the SR-1155 pinned levers — see ``_build_sch_via_sch_gd``.

    Returns ``{ok, path, part_count, net_count, sheet_uuid, bytes, lock_path,
    preserved_refs, placed_refs, layer2, lever_selection}``.
    """
    check_engine(engine, "build_sch")
    if not isinstance(spec, dict):
        msg = ("build_sch requires the JSON dict spec (the sch_gd pipeline reads "
               "_lib_symbols and the placement / motif hints off it); got "
               f"{type(spec).__name__}. The legacy writer that took a CircuitSpec was "
               "removed.")
        raise ValueError(msg)
    out = Path(out_path)
    if sheet_uuid is None:
        sheet_uuid = sheet_uuid_for(out.stem)
    return _build_sch_via_sch_gd(
        spec, out, sheet_uuid,
        extra_lib_symbols=extra_lib_symbols,
        stock_library_root=stock_library_root,
        preserve_edits=preserve_edits,
        instance_project=instance_project,
        hierarchical_nets=hierarchical_nets,
        global_nets=global_nets,
        one_global_nets=one_global_nets,
        instance_path=instance_path,
        emit_sheet_instances_block=emit_sheet_instances_block,
        skip_pwr_flag_for=skip_pwr_flag_for,
        lever_budget_seconds=lever_budget_seconds,
        sch_gd_levers=sch_gd_levers,
    )

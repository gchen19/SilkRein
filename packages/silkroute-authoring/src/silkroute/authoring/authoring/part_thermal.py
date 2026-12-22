"""#594 — the board model and the part files behind ``triage_parts``' junction temperature.

Triage lives in ``silkroute-parts``, which may not import the board solver of
``silkroute-analysis``. This module may import both and hands one to the other:

* :data:`BOARD_SOLVER` is the model of ``rank_thermal_via_arrays_tool``
  (:func:`~silkroute.analysis.analysis.thermal.rank_via_arrays`), for one exposed pad on the
  spec's board.
* :func:`resolve_part_thermal` replaces the two file paths a caller may give for a part, a
  footprint and a datasheet, by the pad size and the θJC(bottom) read from them.
"""
from __future__ import annotations

from typing import Any

from silkroute.analysis.analysis.thermal import MODEL_NOTE, rank_via_arrays
from silkroute.analysis.analysis.thermal_geometry import thermal_geometry_from_footprint
from silkroute.core.thermal_kinds import THETA_JC_BOTTOM
from silkroute.parts.datasheets.thermal_table import extract_thermal_data
from silkroute.parts.footprints.triage_board import Board, BoardSolver


def _theta(board: Board, pad_mm: tuple[float, float], power_w: float,
           ambient_c: float) -> float:
    out = rank_via_arrays(
        pad_mm, power_w, [board.vias], board_area_mm2=board.area_mm2,
        board_thickness_mm=board.thickness_mm, drill_mm=board.drill_mm, filled=board.filled,
        copper_layers=board.layers, outer_cu_um=board.outer_copper_mm * 1000,
        inner_cu_um=board.inner_copper_mm * 1000, plane_coverage=board.coverage,
        ambient_c=ambient_c)
    return out["candidates"][0]["theta_ja_k_w"]


BOARD_SOLVER = BoardSolver(theta=_theta, band_pct=MODEL_NOTE["band_pct"])


def _pad_of(path: str) -> tuple[Any, str]:
    """``(exposed_pad, note)`` from a ``.kicad_mod``."""
    geometry = thermal_geometry_from_footprint(path)
    if not geometry.has_exposed_pad:
        return "none", "the footprint has no exposed pad"
    width, length = geometry.source_size_mm()
    return ({"size": [width, length], "unit": "mm"},
            f"exposed pad {width:g} x {length:g} mm from the footprint")


def _theta_jc_of(path: str, mpn: str, package: str | None) -> tuple[dict | None, str]:
    """``(theta_jc_bottom, note)`` from a datasheet's thermal table (#585). Only the
    junction-to-case (bottom) figure will do, and only where the table leaves no doubt
    which one is meant."""
    got = extract_thermal_data(path, part=mpn, package_hint=package).composable_theta_jc(
        package=package, has_exposed_pad=True)
    if got["value_k_w"] is None or got["kind"] != THETA_JC_BOTTOM or not got["confident"]:
        return None, f"no θJC(bottom) taken from the datasheet: {got['reason']}"
    return {"value": got["value_k_w"], "unit": "K/W"}, f"θJC(bottom): {got['reason']}"


def resolve_part_thermal(data: dict | None) -> dict | None:
    """``part_thermal`` with each part's ``footprint`` and ``datasheet_pdf`` (and the
    ``package`` its thermal table lists it under) read. A figure the caller states is kept.
    Raises ``ValueError`` for a file that cannot be read."""
    if not isinstance(data, dict):
        return data
    out = {}
    for mpn, given in data.items():
        if not isinstance(given, dict):
            out[mpn] = given
            continue
        part = dict(given)
        footprint, pdf, package = (part.pop(k, None) for k in (
            "footprint", "datasheet_pdf", "package"))
        if package and not pdf:
            msg = f"part_thermal[{str(mpn)!r}]: package is a column of datasheet_pdf: give both"
            raise ValueError(msg)
        notes = list(part.get("notes") or ())
        try:
            if footprint and part.get("exposed_pad") is None:
                part["exposed_pad"], note = _pad_of(footprint)
                notes.append(note)
            if pdf and part.get("theta_jc_bottom") is None:
                part["theta_jc_bottom"], note = _theta_jc_of(pdf, str(mpn), package)
                notes.append(note)
        except (OSError, RuntimeError) as e:
            msg = f"part_thermal[{str(mpn)!r}]: {e}"
            raise ValueError(msg) from e
        out[mpn] = {**part, **({"notes": notes} if notes else {})}
    return out

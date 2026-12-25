"""``schematic_overrides`` — the authored poses the shipped schematic did not keep (#403).

sch_gd seeds its solver from a spec ``at_mm`` only on a sheet whose layout plan is
ONE block; a sheet of two or more blocks is band-seeded and the position is
discarded (``glue_stages_place._stage_place_parts``). Even a kept seed may be moved
by the solve. ``rotation_deg`` is every symbol's starting rotation; a motif or the
orient lever may turn the part afterwards. None of that used to be said.

This reads the answer off what shipped, not off the engine's internals: each sheet's
lock file records every part's emitted position and rotation. A position counts as
kept when it lies within :data:`KEEP_MM` of the authored one after the one
translation that keeps the most authored parts on that sheet (sch_gd re-centres a
sheet). A translation that keeps only one of two or more is no evidence of
anything: then every position on the sheet is reported. A build that writes no lock
(``preserve_edits=False``) is read off the ``.kicad_sch`` itself. A sheet with ONE
authored position always keeps it — a lone point cannot tell a move from the
re-centring.

Only what the author wrote is compared: a part with no ``at_mm`` is not an
override, nor one with no ``rotation_deg``. A ref the spec lists once per unit is
compared unit by unit, under the name ``draw`` gives a unit (``U1#u2``). A ref the
lock path preserved from a hand edit is skipped.

A legacy ``at_mm`` / ``rotation_deg`` that was not kept is also one warning naming the
parts and the ``sch_*`` keys that do hold a symbol (:func:`legacy_pose_warning`, #716).
"""
from __future__ import annotations

import json
import math
from collections import Counter
from pathlib import Path

from silkrein.core.authoring.sch.pose import schematic_view
from silkrein.core.sch_build_error import override_row
from silkrein.schematic.authoring.sch.unit_pins import emitted_poses, unit_name

__all__ = ["KEEP_MM", "legacy_pose_warning", "schematic_overrides",
           "with_schematic_overrides"]

#: A position within this of the authored one (after the sheet's translation) is
#: kept — half a 2.54 mm grid step, PR #395's measure.
KEEP_MM = 1.27
_GRID = 1.27
_SHOWN = 12


def _listed_per_unit(parts) -> set:
    count = Counter(p.get("ref") for p in parts)
    return {ref for ref, n in count.items() if n > 1}


def _authored(spec) -> dict[str, dict]:
    """``{ref: {"at_mm": (x, y)?, "rotation_deg": r?}}`` for keys the author wrote,
    read through the schematic view (#404): a ``sch_*`` key stands in for the legacy
    one, and ``key_at`` / ``key_rot`` name the key the author wrote. An entry of a
    part listed once per unit goes under its unit's name."""
    spec = schematic_view(spec)
    parts = (spec.get("parts") or []) if isinstance(spec, dict) else []
    multi = _listed_per_unit(parts)
    out: dict[str, dict] = {}
    for p in parts:
        ref = p.get("ref")
        if not isinstance(ref, str):
            continue
        if ref in multi:
            ref = unit_name(ref, p.get("unit"))
        keys = {}
        at = p.get("at_mm")
        if isinstance(at, (list, tuple)) and len(at) == 2:
            keys["at_mm"] = (float(at[0]), float(at[1]))
            keys["key_at"] = "sch_at_mm" if p.get("sch_at_mm") is not None else "at_mm"
        if p.get("rotation_deg") is not None:
            keys["rotation_deg"] = float(p["rotation_deg"])
            keys["key_rot"] = ("sch_rotation_deg" if p.get("sch_rotation_deg") is not None
                               else "rotation_deg")
        if keys:
            out[ref] = keys
    return out


def _shipped(lock: str | None) -> dict[str, tuple[tuple[float, float], float]]:
    """``{ref: ((x, y), rotation)}`` from a lock file; ``{}`` when there is none."""
    if not lock or not Path(lock).is_file():
        return {}
    try:
        parts = json.loads(Path(lock).read_text(encoding="utf-8")).get("parts") or {}
    except (OSError, ValueError):
        return {}
    return {ref: ((float(e["at_mm"][0]), float(e["at_mm"][1])),
                  float(e.get("rotation_deg") or 0.0))
            for ref, e in parts.items() if isinstance(e, dict) and e.get("at_mm")}


def _best_shift(pairs: list[tuple[str, tuple, tuple]]) -> tuple[float, float] | None:
    """The translation, among each pair's own, that keeps the most pairs; ties go to
    the smallest shift, then the first ref. ``None`` when no translation keeps two
    of two or more pairs: then no position was kept, the shift is unknown."""
    best, best_key = (0.0, 0.0), None
    for _ref, asked, got in sorted(pairs):
        dx, dy = got[0] - asked[0], got[1] - asked[1]
        kept = sum(1 for _r, a, g in pairs
                   if math.hypot(g[0] - a[0] - dx, g[1] - a[1] - dy) <= KEEP_MM)
        key = (-kept, round(math.hypot(dx, dy), 6))
        if best_key is None or key < best_key:
            best, best_key = (dx, dy), key
    if len(pairs) >= 2 and best_key is not None and -best_key[0] < 2:
        return None
    return best


def _sheet_rows(authored: dict, shipped: dict, sheet: str | None) -> list[dict]:
    rows: list[dict] = []
    pairs = [(r, authored[r]["at_mm"], shipped[r][0]) for r in sorted(authored)
             if r in shipped and "at_mm" in authored[r]]
    shift = _best_shift(pairs) if pairs else (0.0, 0.0)
    for ref, asked, got in pairs:
        if shift is None:
            why = "no two authored positions on this sheet kept their relative placement"
        else:
            off = math.hypot(got[0] - asked[0] - shift[0], got[1] - asked[1] - shift[1])
            if off <= KEEP_MM:
                continue
            why = (f"{off:.2f} mm from the authored position after the sheet's shift "
                   f"({shift[0]:+.2f}, {shift[1]:+.2f}) mm")
        rows.append(override_row(
            ref, authored[ref]["key_at"], list(asked), [round(got[0], 4), round(got[1], 4)],
            f"not kept: {why}. sch_gd seeds from at_mm only on a one-block sheet, and "
            "the solve may move a seed", sheet=sheet))
    for ref in sorted(authored):
        if ref not in shipped or "rotation_deg" not in authored[ref]:
            continue
        asked, got = authored[ref]["rotation_deg"], shipped[ref][1]
        if round((got - asked) % 360.0, 6) not in (0.0, 360.0):
            rows.append(override_row(
                ref, authored[ref]["key_rot"], asked, got,
                "the shipped symbol is turned: a motif or the orient lever rotated it",
                sheet=sheet))
    return rows


def _locks(result: dict) -> list[tuple[str | None, str | None, str | None, set]]:
    """``[(sheet, lock path, sheet path, preserved refs)]`` of a schematic build's result."""
    files = result.get("files") or {}
    subs = files.get("sub_sheets") or []
    if subs:
        kept = {s.get("name"): set(s.get("preserved_refs") or ())
                for s in result.get("sub_sheets") or () if isinstance(s, dict)}
        return [(s.get("name"), s.get("lock"), s.get("path"), kept.get(s.get("name"), set()))
                for s in subs]
    return [(None, files.get("lock"), files.get("sch"), set(result.get("preserved_refs") or ()))]


def schematic_overrides(spec, result: dict) -> list[dict]:
    """Every authored ``at_mm`` / ``rotation_deg`` the shipped sheets did not keep,
    one :func:`~silkrein.core.sch_build_error.override_row` each, sheet by sheet."""
    authored = _authored(spec)
    rows: list[dict] = []
    if not authored:
        return rows
    multi = _listed_per_unit(spec["parts"])
    for sheet, lock, path, preserved in _locks(result):
        poses = _shipped(lock) or (emitted_poses(path, multi) if path else {})
        shipped = {r: v for r, v in poses.items() if r not in preserved}
        mine = {r: authored[r] for r in authored if r in shipped}
        rows.extend(_sheet_rows(mine, shipped, sheet))
    return rows


def with_schematic_overrides(spec, result: dict) -> dict:
    """``result`` with its ``schematic_overrides`` list (a schematic build only), and a
    warning for the legacy poses in it."""
    rows = result["schematic_overrides"] = schematic_overrides(spec, result)
    warning = legacy_pose_warning(rows)
    if warning:
        result.setdefault("warnings", []).append(warning)
    return result


def _named(refs: list[str]) -> str:
    return ", ".join(refs[:_SHOWN]) + (
        f" and {len(refs) - _SHOWN} more" if len(refs) > _SHOWN else "")


def legacy_pose_warning(rows: list[dict]) -> str | None:
    """One warning for the ``at_mm`` / ``rotation_deg`` rows of ``schematic_overrides``:
    which parts, and what to write instead. ``None`` with no such row."""
    lost = {key: sorted({r["part"] for r in rows if r["key"] == key})
            for key in ("at_mm", "rotation_deg")}
    if not any(lost.values()):
        return None
    listed = "; ".join(f"{key} of {_named(refs)}" for key, refs in lost.items() if refs)
    row = next(r for r in rows if r["key"] in lost)
    if row["key"] == "at_mm":
        value = json.dumps([round(round(v / _GRID) * _GRID, 2) for v in row["asked"]])
        example = f'"sch_at_mm": {value}'
    else:
        example = f'"sch_rotation_deg": {row["asked"] % 360:g}'
    ref, _, unit = row["part"].partition("#u")
    named = f'"ref": "{ref}"' + (f', "unit": {unit}' if unit else "")
    return (
        f"schematic: the sheet does not keep {listed}. at_mm / rotation_deg are only a "
        "starting point for the symbol. To hold a symbol where you want it, write "
        "sch_at_mm (multiples of 1.27 mm) / sch_rotation_deg (0, 90, 180 or 270), for "
        f"example {{{named}, ..., {example}}}; the build keeps those exactly or refuses. "
        "at_mm / rotation_deg still place the footprint where no pcb_at_mm / "
        "pcb_rotation_deg is given. Asked and drawn poses: schematic_overrides.")

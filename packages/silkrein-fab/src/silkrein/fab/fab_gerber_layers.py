"""#708 — do the gerbers an export just wrote cover the board?

``export_fab_package`` plots the fab layers (:mod:`silkrein.core.gerber_layers`).
Two things can then be missing from the folder with every kicad-cli call at exit 0:

* a layer the board USES and does not declare: a pad on ``F.Paste`` where the
  ``(layers …)`` table has none gets no paste gerber, so no stencil opening;
* something drawn on the board on a layer that is not a fab layer (a note on
  ``Dwgs.User``), which is in the package only when its layer is asked for.

The files read are the ones this run wrote, in their staging folder: a gerber
left in the output folder by an earlier export must not stand in for a missing one.
"""
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from silkrein.core.gerber_layers import ALL_LAYERS, FAB_LAYERS
from silkrein.core.unrun_check import TOOL_FAILURES, check_error_warnings, unrun

#: What the board itself carries; a footprint's own courtyard and fab art is not
#: something a fab was meant to read.
_BOARD_ITEMS = ("gr_line", "gr_rect", "gr_circle", "gr_arc", "gr_poly", "gr_curve",
                "gr_text", "gr_text_box", "dimension")


def gerber_layers(folder: Path) -> set[str]:
    """KiCad names of the fab layers with a gerber in ``folder``, from each file's
    own ``%TF.FileFunction`` (or its name): no gerbonara, no geometry."""
    from silkrein.fab import gerber_inspect as gi
    found = set()
    for path in gi._gather_fab_files(folder):
        if gi._is_excellon(path):
            continue
        with path.open(errors="replace") as fh:
            layer = gi._classify_gerber_text(path.name, fh.read(16384))
        if layer is not None:
            found.add(gi._kicad_layer_name(*layer))
    return found


def board_items_not_plotted(root: list, extra_layers: Iterable[str]) -> dict[str, int]:
    """``{layer: count}`` of the board's own drawings on a layer nobody asked for."""
    from silkrein.core import sexpr
    extra = set(extra_layers)
    if ALL_LAYERS in extra:
        return {}
    plotted = {*FAB_LAYERS, *extra}
    counts: dict[str, int] = {}
    for node in root[1:]:
        if isinstance(node, list) and node and sexpr.tag_of(node) in _BOARD_ITEMS:
            layer = str(sexpr.value_of(node, "layer"))
            if layer not in plotted:
                counts[layer] = counts.get(layer, 0) + 1
    return dict(sorted(counts.items()))


def check(pcb: Path, folder: Path, extra_layers: Iterable[str] = ()) -> dict:
    """``{checked, ok, plotted, extra, missing, not_plotted, unknown_layers}``
    for the gerbers of ``pcb`` in ``folder``. ``plotted`` is read off the files;
    ``extra`` is the layers asked for beside the fab ones that the board declares;
    ``missing`` is ``layer_check``'s list."""
    from silkrein.core import sexpr
    from silkrein.fab import fab_completeness as fc
    extra = list(extra_layers)
    have = gerber_layers(folder)
    root = sexpr.load(pcb)
    _, declared = fc._declared(root)
    row = fc.layer_check(pcb, folder, have=have)
    others = declared - {*FAB_LAYERS}
    return {"checked": True, "ok": row["ok"], "plotted": sorted(have),
            "extra": sorted(others if ALL_LAYERS in extra else others & {*extra}),
            "missing": row["missing"],
            "not_plotted": board_items_not_plotted(root, extra),
            "unknown_layers": sorted({*extra} - declared - {ALL_LAYERS})}


def warnings(row: dict, name: str) -> list[str]:
    """What a person ordering the board has to know of a :func:`check` result."""
    out = []
    for m in row.get("missing", ()):
        used = ", ".join(f"{n} {kind}" for kind, n in m["used_by"].items())
        why = ("" if m["declared"] else
               f": the board's layer table has no {m['layer']}, so KiCad plots none. "
               "Add the layer in Board Setup and export again")
        out.append(f"gerbers: {name} has {used} on {m['layer']} and no "
                   f"{m['layer']} gerber was written{why}")
    if row.get("not_plotted"):
        items = ", ".join(f"{lay} ({n})" for lay, n in row["not_plotted"].items())
        out.append(f"gerbers: {name} has drawings on layers that are not plotted: {items}. "
                   "If the fab needs one, name it in extra_gerber_layers")
    if row.get("unknown_layers"):
        out.append(f"gerbers: extra_gerber_layers {row['unknown_layers']} not on {name}; "
                   "nothing was plotted for them")
    return out


def add_to_package(pkg: Any, pcb: Path, folder: Path, extra_layers: Iterable[str] = (),
                   *, panel: bool = False) -> None:
    """Set ``pkg.gerber_layers`` (its ``panel`` key for a panel) and warn. A check
    that cannot run says so and never fails the export."""
    try:
        row = check(pcb, folder, extra_layers)
    except Exception as exc:  # diagnostics never sink an export
        row = unrun(exc, expected=TOOL_FAILURES, what="gerber layer check",
                    limit=None, reason=f"gerber layer check failed: {exc}")
        pkg.warnings.append(row["reason"])
        pkg.warnings += check_error_warnings(row, "gerber_layers")
    pkg.warnings += warnings(row, pcb.name)
    pkg.gerber_layers = {**(pkg.gerber_layers or {}), "panel": row} if panel else row


__all__ = ["add_to_package", "board_items_not_plotted", "check", "gerber_layers", "warnings"]

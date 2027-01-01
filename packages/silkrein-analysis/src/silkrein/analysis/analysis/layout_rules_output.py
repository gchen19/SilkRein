"""Patch application to ``.kicad_pro`` and the human-readable rules report.

Split out of :mod:`layout_rules` (SR-1682); re-exported there.
"""
from __future__ import annotations

import contextlib
import json
from pathlib import Path

from silkrein.core.kicad_files import read_project
from silkrein.core.netclass_floors import clamp_netclass_to_floors
from silkrein.core.netclass_floors import project_netclass_floors as _project_netclass_floors
from silkrein.core.netclass_patterns import board_nets, exact_patterns

from .layout_rules_classes import netclass_clamp_warnings
from .layout_rules_derive import (
    LayoutRulesPatch,
    NetClassAssignment,
)

# --- patch application -----------------------------------------------------


def apply_layout_rules_to_pro(
    pro_path: Path | str,
    patch: LayoutRulesPatch,
    *,
    dry_run: bool = False,
) -> dict:
    """Merge ``patch`` into the ``net_settings`` block of a ``.kicad_pro``.

    Reads the existing project JSON, replaces the ``net_settings.classes``
    list with the patch's classes (preserving the ``Default`` class's schema
    even when the patch overrides its fields), and replaces
    ``netclass_patterns`` with one literal-name entry per assignment, written so that it
    holds that net alone among those of the board beside the project (#1309).

    When ``dry_run=True`` the file is not modified — the return dict still
    contains ``before`` and ``after`` so callers can preview the change.

    Returns ``{ok, path, before, after, changed_fields}`` where
    ``changed_fields`` is a list of top-level ``net_settings`` keys that
    differ between before/after.
    """
    pro = Path(pro_path)
    doc = read_project(pro)

    before = json.loads(json.dumps(doc.get("net_settings", {})))  # deep copy

    new_net_settings = dict(doc.get("net_settings", {}))
    # Preserve KiCad's net_settings meta block if present — it carries the
    # schema version and KiCad will otherwise rewrite it on next save.
    meta = new_net_settings.get("meta", {"version": 4})
    new_net_settings["meta"] = meta

    new_net_settings["classes"] = [c.to_kicad_dict() for c in patch.classes]
    # SR-1895: the class templates are fixed numbers; the project they land in
    # has its own DRC floors. Never write a class the same file forbids.
    floors = _project_netclass_floors(doc)
    clamps: list[dict] = []
    for cls in new_net_settings["classes"]:
        clamps += clamp_netclass_to_floors(cls, floors)
    new_net_settings["netclass_patterns"] = [
        {"pattern": a.pattern, "netclass": a.netclass}
        for a in patch.assignments
    ]
    with contextlib.suppress(OSError):
        new_net_settings = exact_patterns(
            new_net_settings, board_nets(pro.with_suffix(".kicad_pcb")))
    # KiCad writes `null` here when no explicit assignments exist; leave the
    # existing value alone unless the caller already populated it.
    new_net_settings.setdefault("netclass_assignments", None)
    new_net_settings.setdefault("net_colors", None)

    doc["net_settings"] = new_net_settings

    changed: list[str] = []
    for key in ("classes", "netclass_patterns"):
        if before.get(key) != new_net_settings.get(key):
            changed.append(key)

    if not dry_run:
        pro.write_text(json.dumps(doc, indent=2) + "\n")

    return {
        "ok": True,
        "path": str(pro),
        "before": before,
        "after": new_net_settings,
        "changed_fields": changed,
        "dry_run": dry_run,
        "netclass_fab_clamps": clamps,
        "warnings": netclass_clamp_warnings(clamps),
    }


# --- human-readable report --------------------------------------------------


def render_rules_report(patch: LayoutRulesPatch) -> str:
    """Render the patch as a Markdown table for review.

    Groups assignments by class so a reviewer can scan which nets landed in
    each bucket. Widths / clearances appear per class so the electrical
    implications are visible alongside the net membership.
    """
    lines: list[str] = ["# Layout rules derived from classification", ""]

    by_class: dict[str, list[NetClassAssignment]] = {}
    for a in patch.assignments:
        by_class.setdefault(a.netclass, []).append(a)

    for cls in patch.classes:
        lines.append(f"## `{cls.name}` class")
        lines.append("")
        lines.append(
            f"- track width: **{cls.track_width} mm** · "
            f"clearance: **{cls.clearance} mm** · "
            f"via Ø/drill: **{cls.via_diameter}/{cls.via_drill} mm**"
        )
        if cls.diff_pair_gap is not None:
            lines.append(
                f"- diff-pair gap/width: **{cls.diff_pair_gap}/{cls.diff_pair_width} mm**"
            )
        assigned = by_class.get(cls.name, [])
        if assigned:
            lines.append("")
            lines.append("| Net | Why |")
            lines.append("|-----|-----|")
            for a in assigned:
                lines.append(f"| `{a.pattern}` | {a.rationale} |")
        elif cls.name == "Default":
            lines.append("")
            lines.append("_(catch-all — no explicit assignments)_")
        else:
            lines.append("")
            lines.append("_(no nets assigned)_")
        lines.append("")

    if patch.switcher_keepouts:
        lines.append("## Switching-regulator keep-out guidance")
        lines.append("")
        lines.append(
            "_Advisory only — net-level guidance + netclass hints, **not** "
            "geometric keep-out zones. Placing a zone needs component x/y "
            "from the placement-constraints layer (see PHASES.md 12d)._"
        )
        lines.append("")
        for k in patch.switcher_keepouts:
            lines.append(f"### `{k.ref}` — {k.value} ({k.kind})")
            lines.append("")
            lines.append(f"- switch node(s): {', '.join(f'`{n}`' for n in k.switch_nets)}")
            lines.append(f"- inductor(s): {', '.join(f'`{n}`' for n in k.inductors) or '_none_'}")
            if k.bootstrap_nets:
                lines.append(
                    f"- bootstrap net(s): {', '.join(f'`{n}`' for n in k.bootstrap_nets)}"
                )
            lines.append(
                f"- switching loop: {', '.join(f'`{c}`' for c in k.loop_components)}"
            )
            lines.append(f"- suggested keep-out radius: **{k.keepout_radius_mm:g} mm**")
            if k.sensitive_nets:
                shown = k.sensitive_nets[:8]
                more = "" if len(k.sensitive_nets) <= 8 else f" (+{len(k.sensitive_nets) - 8} more)"
                lines.append(
                    "- route away (sensitive): "
                    + ", ".join(f"`{n}`" for n in shown) + more
                )
            lines.append(f"- _{k.rationale}_")
            lines.append("")

    s = patch.summary
    lines.append(
        f"_Summary: {s.get('total', 0)} nets · "
        f"{s.get('ground', 0)} ground · "
        f"{s.get('power_high_current', 0)} high-current power · "
        f"{s.get('power', 0)} power · "
        f"{s.get('diff_pair_usb', 0)} USB diff · "
        f"{s.get('diff_pair', 0)} diff-pair · "
        f"{s.get('default', 0)} default · "
        f"{s.get('unnamed_skipped', 0)} skipped._"
    )
    return "\n".join(lines)

"""Controlled-impedance track width rules (SR-544 / SR-546): derive, render, read back, check.

Split out of :mod:`layout_rules` (SR-1682); re-exported there.
"""
from __future__ import annotations

import re
from typing import Optional

from silkroute.core.authoring.impedance_width import (
    dru_layer_clause,
)
from silkroute.core.board_route_rules import (  # noqa: F401 — moved to core (#338)
    _DRU_IMPEDANCE_RULE_RE,
    ImpedanceWidthRule,
    impedance_rules_from_dru,
)

from .layout_rules_dru import (
    _dru_quote,
    _uniq_rule_name,
)

# --- SR-544 / SR-546: controlled-impedance track width -------------------------
#
# ``board.impedance_targets`` was used to back-solve the stackup and then
# DROPPED. Freerouting routed a declared 50 Ω net at the 0.25 mm default track
# width — about 116 Ω on the asset tag's 0.6 mm 2-layer stackup, into a 50 Ω
# antenna, on a feed that is ~λ/4 at 2.45 GHz — and the board still reported
# 0 DRC errors because no rule checked width against the impedance intent.
#
# Two halves, both needed. The DRU rule below makes KiCad's own DRC enforce
# the width post-route; ``dsn_si.impedance_class_blocks`` makes Freerouting
# produce it in the first place.
#
# The ``min`` is deliberately the NECK width, not the target width (SR-546): an
# impedance width wide enough for a thin 2-layer stackup is routinely wider
# than the pad pitch of the part it connects to (0.90 mm target vs a 0.65 mm
# pitch on the asset tag's module), so the correct geometry — narrow at the
# pad, widening once clear — must not be flagged as a width violation. The
# taper is short relative to λ; the mismatch from NOT tapering, or from
# routing the whole net narrow, is far worse.


def impedance_width_dru_rules(rules: "list[ImpedanceWidthRule]") -> list[str]:
    """``(rule …)`` blocks constraining each impedance net's track width.

    ``min`` is the neck (SR-546) so a legal pad escape isn't flagged; ``opt``
    and ``max`` are the impedance width, so anything the router leaves at the
    board default trips the rule instead of passing silently.

    A target solved on a layer other than F.Cu gets a ``(layer …)`` clause
    (SR-3162): it is the record of the layer the width was solved for, which the
    impedance table reads back on an unrouted board, and it scopes KiCad's
    check to that layer — the width that makes Z0 on In1 is not the width that
    makes it on F.Cu. An F.Cu target is written as before.
    """
    seen: set[str] = set()
    blocks: list[str] = []
    for r in rules:
        rname = _uniq_rule_name(
            re.sub(r"[^A-Za-z0-9]+", "_", f"z{r.z0_ohm:g}_{r.net}"), seen)
        blocks.append(
            f'(rule "{rname}"\n'
            f"\t(condition \"A.NetName == '{_dru_quote(r.net)}'\")\n"
            + dru_layer_clause(r.layer)
            + f"\t(constraint track_width (min {r.min_width_mm:.4g}mm) "
            f"(opt {r.width_mm:.4g}mm) (max {r.width_mm:.4g}mm)))")
    return blocks


def impedance_width_rules_from_board(
    board, ci_report=None, pad_neck_for=None,
) -> "list[ImpedanceWidthRule]":
    """Read ``board.impedance_targets`` into :class:`ImpedanceWidthRule`.

    ``ci_report`` is :func:`board_spec.solve_impedance_stackup`'s result when
    available; its per-target ``width_mm`` is authoritative because it is the
    width measured against the stackup that was actually emitted.

    ``pad_neck_for(net) -> Optional[float]`` (SR-546) supplies a neck width
    derived from the net's own pad geometry, used only when the target does
    not declare ``pad_width_mm``. Requiring the author to compute the neck by
    hand is the wrong default: the pad is right there, and "0.90 mm cannot
    leave a 0.65 mm-pitch pad" is geometry, not a layout mistake.
    """
    from silkroute.core.authoring.impedance_width import solved_targets
    targets = solved_targets(
        list(getattr(board, "impedance_targets", None) or ()), ci_report)
    if not targets:
        return []
    solved: dict[str, float] = {}
    for t in (ci_report or {}).get("targets", ()) or ():
        net = t.get("net") if isinstance(t, dict) else None
        w = t.get("width_mm") if isinstance(t, dict) else None
        if net and w:
            solved[str(net)] = float(w)
    out: list[ImpedanceWidthRule] = []
    for t in targets:
        get = t.get if isinstance(t, dict) else (lambda k, d=None: getattr(t, k, d))
        net = get("net") or get("name")
        if not net:
            continue
        net = str(net)
        z0 = get("z0") or get("z0_ohm") or get("impedance_ohm")
        width = solved.get(net) or get("width_mm") or get("width")
        if not width:
            continue
        pad_w = get("pad_width_mm")
        taper = get("taper_len_mm")
        if pad_w is None and pad_neck_for is not None:
            try:
                derived = pad_neck_for(net)
            except Exception:
                derived = None
            # Only a neck NARROWER than the target is meaningful; a pad wider
            # than the trace needs no taper.
            if derived and float(derived) < float(width):
                pad_w = float(derived)
        out.append(ImpedanceWidthRule(
            net=net, z0_ohm=float(z0) if z0 else 0.0, width_mm=float(width),
            pad_width_mm=float(pad_w) if pad_w else None,
            taper_len_mm=float(taper) if taper else None,
            layer=str(get("layer") or "F.Cu"),
            rationale=f"controlled impedance {float(z0):g} Ω" if z0 else
                      "controlled impedance",
        ))
    return out


def check_impedance_widths(
    pcb_path, rules: "Optional[list[ImpedanceWidthRule]]" = None,
) -> dict:
    """Compare each impedance net's ACTUAL routed track widths against intent.

    SR-544's second half. The failure this exists for is silent: the router laid
    ``RF_FEED`` at ``default_track_width_mm`` instead of the declared 0.90 mm,
    and the board reported 0 DRC errors because nothing checked. A width that
    is wrong by 3.6× is a 116 Ω line into a 50 Ω antenna — the single most
    consequential number on the board, produced with no warning at all.

    ``rules`` defaults to whatever the sibling ``.kicad_dru`` records. Segment
    widths within ``tol`` of the target count as met; anything at or below the
    SR-546 neck is reported as ``neck`` rather than a miss, since a tapered pad
    escape is the correct geometry, not a defect.

    Returns ``{"ok", "checked", "nets": [...], "mismatched_nets": [...]}``.
    ``ok`` is False when any impedance net carries copper at a width that is
    neither the target nor a legal neck. An UNROUTED net is not a mismatch —
    it has no width yet — but it is reported with ``segments: 0``.
    """
    from pathlib import Path as _Path
    pcb = _Path(pcb_path)
    if rules is None:
        rules = impedance_rules_from_dru(pcb.with_suffix(".kicad_dru"))
    if not rules:
        return {"ok": True, "checked": 0, "nets": [], "mismatched_nets": []}
    try:
        text = pcb.read_text()
    except OSError:
        # Rules to check and no board to check them on is not a pass (SR-1931).
        return {"ok": False, "checked": 0, "nets": [], "mismatched_nets": [],
                "error": f"cannot read {pcb}"}

    # Track widths per net NAME, read through the shared parser so both net
    # dialects resolve (SR-1905). The regex this replaces wanted a top-level
    # ``(net N "name")`` table AND a one-line ``(segment … (net N))``: any board
    # KiCad had saved — which is every routed board — matched nothing, and
    # "no segments" is reported as *unrouted*, i.e. ``ok: True``.
    from silkroute.core import sexpr
    from silkroute.core.analysis.pdn_parse import (
        _loads_board_text,
        _net_name_of,
        _net_tables,
    )

    doc = _loads_board_text(text)
    id_to_net, _ = _net_tables(doc)
    pads = sexpr.find_all(doc, "pad")
    if pads and not any(_net_name_of(p, id_to_net) for p in pads):
        return {"ok": False, "checked": len(rules), "nets": [],
                "mismatched_nets": [],
                "error": (f"{pcb}: {len(pads)} pads but none resolves to a "
                          "named net — the board's nets could not be read, so "
                          "no width was checked")}
    widths: dict[str, list[tuple[float, object]]] = {}
    for tag in ("segment", "arc"):
        for seg in sexpr.find_all(doc, tag):
            name = _net_name_of(seg, id_to_net)
            w = sexpr.value_of(seg, "width")
            if name and isinstance(w, (int, float)):
                widths.setdefault(name, []).append((float(w), sexpr.value_of(seg, "layer")))

    tol = 0.01
    nets: list[dict] = []
    bad: list[str] = []
    for r in rules:
        # SR-3162: a rule solved off F.Cu is scoped to its layer, as KiCad's is
        scoped = bool(dru_layer_clause(r.layer))
        got = [w for w, lay in widths.get(r.net, []) if not scoped or lay == r.layer]
        neck = r.min_width_mm
        off = sorted({
            round(w, 4) for w in got
            if abs(w - r.width_mm) > tol and w < neck - tol
        } | {
            round(w, 4) for w in got
            if abs(w - r.width_mm) > tol and w > neck + tol
        })
        entry = {
            "net": r.net,
            "target_width_mm": r.width_mm,
            "neck_width_mm": neck if neck < r.width_mm else None,
            "segments": len(got),
            "widths_mm": sorted({round(w, 4) for w in got}),
            "off_target_widths_mm": off,
            "ok": not off,
        }
        nets.append(entry)
        if off:
            bad.append(r.net)
    return {"ok": not bad, "checked": len(rules), "nets": nets,
            "mismatched_nets": bad}

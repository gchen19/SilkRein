"""_run_once's small opt-in lever stages: the SR-79 host-part nudge, same-net pin-label grouping, and
the S2 divider restack. Each is extracted verbatim from _run_once and reads its knobs off a
_RunOptions.

Split out of :mod:`glue` (SR-1669); re-exported there.
"""
from __future__ import annotations

from ..sch.geometry import body_world_bbox
from ._util import _lib_id
from .glue_divider import _stack_divider_floaters
from .glue_occupancy import _group_same_net_pin_labels, _nudge_pierced_hosts
from .glue_options import _RunOptions


def _stage_divider_restack(
    opts: _RunOptions,
    *,
    geometry,
    spec,
    parts,
    catalog,
    circuit,
    driven_power_nets,
    diag,
    ref_bboxes,
    pin_tips,
    pin_xy,
):
    """S2 (SR-182, opt-in): restack a 2-R divider drawn as two separated floaters into a wired
    R-over-R column, final-frame gated.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    stack_divider_floaters = opts.stack_divider_floaters
    # --- OPT-IN (S2, SR-182): restack floater dividers into a wired R-over-R column --
    # Genuine LAST geometry actor: runs after every wire/label/glyph actor so its
    # per-leg final-frame gate scores the TRUE serialized geometry. Default OFF ⇒
    # byte-identical for non-enrolling goldens. Moves resistors + adds wires, so
    # refresh the moved bodies' bboxes / pin tips for the do_score pool below.
    if stack_divider_floaters:
        if _stack_divider_floaters(geometry, spec, parts, catalog, circuit,
                                   driven_power_nets, diag=diag):
            for ref, part in parts.items():
                try:
                    ref_bboxes[ref] = body_world_bbox(part, _lib_id(part), catalog)
                except Exception:
                    pass
            for (ref, pad) in list(pin_tips.keys()):
                p = pin_xy(ref, pad)
                if p is not None:
                    pin_tips[(ref, pad)] = p


def _stage_group_pin_labels(
    opts: _RunOptions,
    *,
    geometry,
    diag,
):
    """Group same-net collinear pin labels (opt-in, a genuine last actor): collapse a run of
    identical labels on one edge into one label plus the wires that join the run.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    group_same_net_pin_labels = opts.group_same_net_pin_labels
    # --- OPT-IN: group same-net collinear pin labels (genuine last actor) -----
    # Runs after every geometry+label actor so it collapses the FINAL label
    # positions (matches the prototype, which grouped the emitted geometry). The
    # selector scores the serialized frame, so this needs no local gate. Default
    # OFF ⇒ byte-identical for non-enrolling goldens.
    if group_same_net_pin_labels:
        _group_same_net_pin_labels(geometry, diag=diag)


def _stage_host_nudge(
    opts: _RunOptions,
    *,
    spec,
    geometry,
    parts,
    catalog,
    circuit,
    driven_power_nets,
    diag,
):
    """SR-79 host-part nudge (opt-in, combo-gated): slide a small passive host part so its power
    glyph, pierced by a routed FOREIGN wire (wire_through_own_power_body), comes off that wire;
    final-frame scored and tier-gated, and a failure never blocks the run.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    host_nudge = opts.host_nudge
    # --- SR-79 host-part nudge (opt-in, combo-gated, golden-safe) --------------
    # Slide a small passive host to clear its pierced power glyph off a routed
    # foreign wire (wire_through_own_power_body). Final-frame-scored + tier-gated.
    if host_nudge:
        try:
            _nudge_pierced_hosts(spec, geometry, parts, catalog, circuit,
                                 driven_power_nets, diag)
        except Exception:
            pass  # never block the run on the host-nudge pass

"""SR-864: alignment groups that SURVIVE the post-solve cap-owning passes.

``solve_layout`` projects every :class:`~kicad_mcp.authoring.sch_gd.ir.AlignConstraint`
onto an exact shared coordinate (SR-831) and holds it through the settle. The
post-solve cap-owning passes then re-place each decoupling cap PIN-LOCALLY and
silently destroy the row: measured on ``mcu_quad_decoupling`` with
``align_rail_banks=True`` (main@4cd69e30), the solver ships ``C1..C4``/``Cbulk``
all at ``y = 107.95`` and the decoupler snap scatters them to
``113.03 / 92.71 / 133.35 / 72.39 / 107.95``, leaving ``rail_lines`` at 6 — the
same number the lever produces when it is OFF. The lever was MEASURABLY INERT
because nothing downstream of the solve had ever heard of ``align_constraints``.

This module is the contract those passes now honour, and it has exactly two
outcomes per group:

* **move as a group** — the pass proposes a new position for EVERY member, and
  the group takes a single per-group offset along the constrained axis (the mean
  of the members' proposed offsets), so the shared coordinate is preserved and
  the row simply translates. The free axis keeps each member's own proposal, so
  a fan/spread along the row is unaffected — exactly how ``solve_layout``'s own
  non-overlap projection resolves inside a row.
* **decline** — the pass does not own every member (moving the rest is not its
  call), or the only motion available to it is along the constrained axis. Then
  NOTHING in the group moves and a ``diag`` entry names the group.

A group is only "formed" when its members are ALREADY collinear at the moment
the pass runs. That keeps this honest: it preserves a row the solver built, it
never manufactures one, and with ``align_rail_banks`` off (the default) there
are no constraints at all, every entry point short-circuits on an empty list,
and the corpus emit is byte-identical.
"""

from __future__ import annotations

from dataclasses import dataclass

from .ir import Axis

# Positions are grid-snapped to 1.27 mm well before any of these passes run, so a
# formed row is collinear to floating-point noise, not to a tolerance band. 1 µm
# is "the same coordinate" without being exact-equality brittle.
_TOL_MM = 1e-3


@dataclass(frozen=True)
class FormedGroup:
    """An :class:`AlignConstraint` that is currently HOLDING — its members share
    ``shared`` on ``axis`` right now."""

    refs: tuple[str, ...]
    axis: Axis
    shared: float
    reason: str = ""

    @property
    def index(self) -> int:
        """0 for an x-aligned column, 1 for a y-aligned row."""
        return 0 if self.axis is Axis.X else 1


def formed_groups(align_constraints, positions, *, tol: float = _TOL_MM) -> list[FormedGroup]:
    """The subset of ``align_constraints`` that is collinear in ``positions``.

    ``positions`` is ``{ref: (x, y)}``. A constraint whose members have drifted
    apart is NOT returned: there is no row left to preserve, so the caller runs
    unconstrained rather than snapping parts onto a coordinate no stage chose.
    """
    out: list[FormedGroup] = []
    for con in align_constraints or ():
        axis = getattr(con, "axis", None)
        if axis is None:
            continue
        idx = 0 if axis is Axis.X else 1
        members = tuple(r for r in con.refs if r in positions)
        if len(members) < 2:
            continue
        vals = [positions[r][idx] for r in members]
        if max(vals) - min(vals) > tol:
            continue
        out.append(FormedGroup(members, axis, vals[0], getattr(con, "reason", "")))
    return out


def locked_axes(groups) -> dict[str, frozenset]:
    """``{ref: {axis, …}}`` — the axes a ref may NOT be moved along alone.

    A pass that nudges one member of a formed row is free along the row and
    frozen across it. Two groups can claim the same ref on different axes (a row
    AND a column), which leaves it with no free axis at all — the caller then has
    to decline rather than pick one.
    """
    out: dict[str, set] = {}
    for g in groups:
        for r in g.refs:
            out.setdefault(r, set()).add(g.axis)
    return {r: frozenset(a) for r, a in out.items()}


def group_of(groups) -> dict[str, FormedGroup]:
    """``{ref: group}`` for single-axis membership (last group wins a tie)."""
    return {r: g for g in groups for r in g.refs}


def describe(group: FormedGroup) -> str:
    """Stable ``diag`` subject naming the group — refs, axis, shared coordinate."""
    return (f"{{{','.join(group.refs)}}} {group.axis.value}={group.shared:.2f}")


def reconcile_group_moves(
    pre: dict, proposed: dict, groups, *, owned=None,
    diag=None, component: str = "", rule: str = "align_group_move",
    aggregate: str = "mean", tol: float = _TOL_MM,
) -> dict:
    """Apply the move-as-a-group-or-decline contract to a pass's proposal.

    ``pre``/``proposed`` are ``{ref: (x, y)}``; ``owned`` is the ref set this
    pass is entitled to move (``None`` ⇒ everything it proposed). Returns a new
    proposal dict; refs outside every formed group pass through untouched, so an
    empty ``groups`` returns ``proposed`` unchanged.

    ``aggregate`` picks how the members' individual offsets collapse into the
    ONE per-group offset:

    * ``"mean"`` — the row settles at the average of what the members wanted.
      Right for a placement pass, where each proposal is a preference.
    * ``"extreme"`` — the largest-magnitude offset, and a DECLINE when the
      members disagree on direction. Right for a keepout pass, where a proposal
      is a minimum a member must clear: averaging would leave the member with
      the largest deficit still inside the keepout, i.e. silently wrong.
    """
    if not groups:
        return proposed
    out = dict(proposed)
    own = set(proposed) if owned is None else set(owned)
    for g in groups:
        members = [r for r in g.refs if r in pre]
        if len(members) < 2:
            continue
        idx = g.index
        touched = [r for r in members
                   if r in proposed and abs(proposed[r][idx] - pre[r][idx]) > tol]
        if not touched:
            continue                       # the row already survived this pass
        if not set(members) <= own:
            for r in members:              # DECLINE — revert the whole group
                if r in pre:
                    out[r] = pre[r]
            if diag is not None:
                diag.record(
                    component=component, subject=describe(g), decision="declined",
                    rule=rule,
                    rationale=(f"pass owns only "
                               f"{sorted(set(members) & own)} of the alignment "
                               f"group {list(g.refs)} ({g.reason or 'align'}); "
                               f"a partial move would break the "
                               f"{g.axis.value}={g.shared:.2f} row, so the "
                               f"group stays put"))
            continue
        deltas = [proposed.get(r, pre[r])[idx] - pre[r][idx] for r in members]
        if aggregate == "extreme":
            signs = {d > 0 for d in deltas if abs(d) > tol}
            if len(signs) > 1:          # DECLINE — members pull opposite ways
                for r in members:
                    if r in pre:
                        out[r] = pre[r]
                if diag is not None:
                    diag.record(
                        component=component, subject=describe(g),
                        decision="declined", rule=rule,
                        rationale=(f"alignment group {list(g.refs)} "
                                   f"({g.reason or 'align'}) needs offsets in "
                                   f"BOTH directions along {g.axis.value} "
                                   f"({[round(d, 2) for d in deltas]}); no single "
                                   f"group offset satisfies it, so the group "
                                   f"stays put"))
                continue
            offset = max(deltas, key=abs)
        else:
            offset = sum(deltas) / len(deltas)
        shared_new = g.shared + offset
        for r in members:
            px, py = proposed.get(r, pre[r])
            out[r] = (px, shared_new) if idx == 1 else (shared_new, py)
        if diag is not None:
            diag.record(
                component=component, subject=describe(g), decision="grouped",
                rule=rule,
                rationale=(f"{len(members)} member(s) moved as ONE group "
                           f"({g.reason or 'align'}); {g.axis.value} "
                           f"{g.shared:.2f} → {shared_new:.2f} ({aggregate} "
                           f"offset {offset:+.2f} mm), free axis keeps each "
                           f"member's own placement"))
    return out

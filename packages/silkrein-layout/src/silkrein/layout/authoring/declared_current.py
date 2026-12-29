"""What happens to a declared ``nets[].current_a`` (#685): never dropped silently.

Two ways a declared current used to vanish. A spec with no ``board`` block gets
no net settings at all, so its currents sized nothing; and a net NAMED like half
of a differential pair (``MOTOR_P`` / ``MOTOR_N``) kept the 0.2 mm pair class
whatever it declared. Now :func:`net_settings_board` gives a board-less spec that
declares a current the default board's rules, the deriver lets the current
replace a pair class that is too narrow for it, and
:func:`declared_current_warnings` says when that happened and when a class is
still narrower than its current needs (a pair, trace or recipe width the spec
asked for by other means).
"""
from __future__ import annotations


def declared_currents(circuit) -> dict[str, float]:
    """Net name -> declared amperes, for the nets that declare one."""
    return {n.name: float(n.current_a) for n in getattr(circuit, "nets", ()) or ()
            if n.name and getattr(n, "current_a", None)}


def net_settings_board(circuit):
    """The ``BoardSpec`` the net settings are built from: the spec's own, else the
    default one when a net declares a current, its class or its pair (#702). ``None``
    when the spec has none of them, so any other board-less spec still emits no ``net_settings``."""
    from .declared_net_rules import declares_classes
    board = getattr(circuit, "board", None)
    if board is not None or not (declared_currents(circuit) or declares_classes(circuit)):
        return board
    from silkrein.core.authoring.board_spec import BoardSpec
    return BoardSpec()


def held_pair_targets(board) -> frozenset[str]:
    """The net and class names a differential ``impedance_targets`` entry names on a
    ``controlled_impedance`` board: the spec declared that geometry, so a declared
    current does not replace it (it is warned about instead)."""
    if not getattr(board, "controlled_impedance", False):
        return frozenset()
    from silkrein.core.authoring.diff_pair_impedance import is_differential_target, target_zdiff
    held: set[str] = set()
    for t in getattr(board, "impedance_targets", None) or ():
        if is_differential_target(t) and target_zdiff(t) is not None:
            named = [t["netclass"]] if t.get("netclass") else t.get("pair") or ()
            held.update(str(n) for n in named)
    return frozenset(held)


def _single_ended_targets(board) -> frozenset[str]:
    """The nets whose track width a single-ended impedance target sets."""
    if not getattr(board, "controlled_impedance", False):
        return frozenset()
    from silkrein.core.authoring.diff_pair_impedance import is_differential_target
    return frozenset(str(t.get("net") or t.get("name"))
                     for t in getattr(board, "impedance_targets", None) or ()
                     if not is_differential_target(t))


def _narrow_impedance_line(net: str, amps: float, need: float, cname: str, have: float) -> str:
    """A declared current on a net whose width its impedance target set (#831)."""
    return (f"net {net!r} declares {amps:g} A, which needs a {need:.3f} mm track, but its "
            f"net class {cname!r} is {have:g} mm, the width its impedance target gives: the "
            f"impedance width was kept and does not carry the current; use a stackup with "
            f"more dielectric under the trace, or impedance_solve: 'height' with width_mm "
            f"{need:.3f} or more (a custom stackup)")


def _replaced_pair_line(rec: dict, currents: dict[str, float]) -> str:
    partner = rec["partner"]
    alone = "" if not partner or partner in currents else (
        f"; its partner {partner!r} declares no current and is not widened")
    return (f"net {rec['net']!r} is named like a differential pair but declares "
            f"{rec['current_a']:g} A: net class {rec['netclass']!r} replaces "
            f"{rec['replaced']!r}, whose {rec['replaced_width_mm']:g} mm track is narrower "
            f"than the {rec['required_width_mm']:.3f} mm the current needs{alone}")


def declared_current_warnings(circuit, net_settings: dict | None,
                              replaced: list[dict] = ()) -> list[str]:
    """One line per net whose current replaced a pair class (``replaced``, the
    deriver's records) and per net whose FINAL class track is still narrower than
    its declared current needs on the board's outer copper."""
    currents = declared_currents(circuit)
    if not currents or not net_settings:
        return []
    from silkrein.analysis.analysis.pdn import trace_min_width_mm

    from .net_settings import _outer_copper_m
    copper = _outer_copper_m(net_settings_board(circuit))
    widths = {c.get("name"): c.get("track_width") for c in net_settings.get("classes") or ()}
    net_class = {p.get("pattern"): p.get("netclass")
                 for p in net_settings.get("netclass_patterns") or ()}
    held = _single_ended_targets(net_settings_board(circuit))
    lines = [_replaced_pair_line(r, currents) for r in replaced
             if net_class.get(r["net"]) == r["netclass"]]
    for net, amps in currents.items():
        cname = net_class.get(net, "Default")      # KiCad's class for a net in no pattern
        have = widths.get(cname)
        need = trace_min_width_mm(amps, copper_thickness_m=copper)
        if have is None or have >= need - 1e-6:
            continue
        if net in held and cname != "Default":
            lines.append(_narrow_impedance_line(net, amps, need, cname, have))
        else:
            lines.append(
                f"net {net!r} declares {amps:g} A, which needs a {need:.3f} mm track, but its "
                f"net class {cname!r} is {have:g} mm: the class width was kept; "
                f"widen it, or carry the current in a pour")
    return lines

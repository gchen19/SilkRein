"""SR-2031 — the copper clearance KiCad DRC will hold two pads to.

The placer's legality verdict (:mod:`outline_fit`) judged pad contact only —
two pads touching or sharing copper (SR-2009) — because that needs no rules. Two
pads of different nets that are APART but closer than the board's clearance
rule are a KiCad ``clearance`` error too (measured: two pad-only ``"0603"``
parts with pads of two nets 0.1 mm apart, ``clearance 0.1500 mm; actual
0.1000 mm`` x 2), and judging that needs the rule: the board's per-net-class
``clearance`` from the project's ``net_settings``.

What KiCad does with them, and what is done here:

* a net has the clearance of the first of its classes, by KiCad's priority, that states
  one (:class:`~silkrein.core.netclass_patterns.NetClasses`), else ``Default``'s; a pad in no
  net is ``Default`` too;
* two items of two nets (or of none) must be ``max(clearance of the one's
  class, of the other's)`` apart — and at least the board's
  ``design_settings.rules.min_clearance`` (KiCad's default for that is 0);
* with no ``net_settings`` at all KiCad's own ``Default`` is 0.2 mm;
* copper of others keeps ``design_settings.rules.min_hole_clearance`` from a hole (KiCad's
  default: 0.25 mm), and ``min_copper_edge_clearance`` (0.5) from a slot without a plating,
  which is an edge of the board to it. Read by the verdict on drawn shapes only (#1207).

Not modelled: custom ``.kicad_dru`` rules (isolation / crosstalk spacing), and a
pad's or footprint's local clearance override — the emitter writes neither on a
catalog pad.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from pathlib import Path

from silkrein.core.kicad_files import read_project
from silkrein.core.netclass_patterns import NetClasses, exact_patterns

# KiCad's built-in ``Default`` net class clearance — what DRC uses when the
# project declares no net classes (or there is no project file).
KICAD_DEFAULT_CLEARANCE_MM = 0.2
# What it keeps from a hole, and from the edge of the board, when the project says nothing.
KICAD_DEFAULT_HOLE_MM = 0.25
KICAD_DEFAULT_EDGE_MM = 0.5


@dataclass(frozen=True)
class ClearanceRules:
    """``classes`` maps a net-class name to its clearance (mm); ``patterns`` is
    ``((net pattern, class name), ...)`` in file order, ``net_classes`` says which class a
    net is in; ``min_clearance`` the board-wide floor. ``source`` says where the numbers came from:
    ``"project"`` (a ``.kicad_pro`` on disk), ``"build"`` (the net settings the
    build is about to write) or ``"kicad_default"``. ``hole``: what copper of
    others keeps from a hole; ``edge``: from a slot without a plating (#1207)."""
    classes: dict = field(default_factory=lambda: {"Default": KICAD_DEFAULT_CLEARANCE_MM})
    patterns: tuple = ()
    net_classes: NetClasses = field(default_factory=lambda: NetClasses(None), compare=False)
    min_clearance: float = 0.0
    source: str = "kicad_default"
    hole: float = KICAD_DEFAULT_HOLE_MM
    edge: float = KICAD_DEFAULT_EDGE_MM

    def for_net(self, net: str | None) -> float:
        """The clearance of ``net``'s class (``None`` — a pad in no net — is
        ``Default``)."""
        return next((self.classes[name] for name in self.net_classes.names(net)
                     if name in self.classes), KICAD_DEFAULT_CLEARANCE_MM)

    def between(self, net_a: str | None, net_b: str | None) -> float:
        """What two copper items of ``net_a`` / ``net_b`` (different nets, or
        either in none) must be apart."""
        return max(self.for_net(net_a), self.for_net(net_b), self.min_clearance)

    def to_dict(self) -> dict:
        return {"source": self.source, "min_clearance_mm": self.min_clearance,
                "classes": dict(self.classes),
                "patterns": [list(p) for p in self.patterns]}


def from_net_settings(net_settings: dict | None, design_rules: dict | None = None,
                      *, source: str) -> ClearanceRules:
    """Rules from a ``.kicad_pro``'s ``net_settings`` block and its
    ``board.design_settings.rules`` (either may be ``None``)."""
    classes = {"Default": KICAD_DEFAULT_CLEARANCE_MM}
    ns = net_settings or {}
    for cls in ns.get("classes") or []:
        name = cls.get("name")
        if name and cls.get("clearance") is not None:
            classes[name] = float(cls["clearance"])
    patterns = [(str(p["pattern"]), str(p["netclass"]))
                for p in ns.get("netclass_patterns") or []
                if p.get("pattern") and p.get("netclass")]
    said = design_rules or {}
    min_clr = float(said.get("min_clearance") or 0.0)
    return ClearanceRules(classes=classes, patterns=tuple(patterns),
                          net_classes=NetClasses(ns),
                          min_clearance=min_clr,
                          source=source if net_settings or design_rules else "kicad_default",
                          hole=_mm(said, "min_hole_clearance", KICAD_DEFAULT_HOLE_MM),
                          edge=_mm(said, "min_copper_edge_clearance", KICAD_DEFAULT_EDGE_MM))


def _mm(rules: dict, key: str, default: float) -> float:
    got = rules.get(key)
    return default if got is None else float(got)


def hole_mm(board) -> float:
    """What copper keeps from a hole on a board that is not written yet. ``build_project`` writes
    the rule of the spec or its fab; ``build_pcb`` alone writes none, and KiCad then takes its
    own, so a board has to hold both (#1207). The larger one also stands in for a project file
    that does not say it."""
    if board is None:
        return KICAD_DEFAULT_HOLE_MM
    from silkrein.core.authoring.board_spec import resolve_design_rules
    return max(KICAD_DEFAULT_HOLE_MM, resolve_design_rules(board).min_hole_clearance_mm or 0.0)


def from_circuit(circuit) -> ClearanceRules:
    """The rules of the board a build of ``circuit`` is about to write."""
    from ..net_settings import _board_net_settings
    settings = exact_patterns(_board_net_settings(circuit), (n.name for n in circuit.nets))
    rules = from_net_settings(settings, source="build")
    return replace(rules, hole=hole_mm(getattr(circuit, "board", None)))


def from_project(pro_path: Path | str, hole: float = KICAD_DEFAULT_HOLE_MM
                 ) -> ClearanceRules | None:
    """Rules from the ``.kicad_pro`` at ``pro_path``; ``None`` when it is
    missing or not JSON. ``hole``: the clearance of a hole when the file has none,
    as the one ``build_pcb`` writes has not."""
    try:
        data = read_project(Path(pro_path))
    except (OSError, ValueError):
        return None
    rules = ((data.get("board") or {}).get("design_settings") or {}).get("rules") or {}
    if rules.get("min_hole_clearance") is None:
        rules = {**rules, "min_hole_clearance": hole}
    return from_net_settings(data.get("net_settings"), rules, source="project")


def for_board(pcb_path: Path | str, circuit=None, *, will_emit_project: bool = True
              ) -> ClearanceRules:
    """The rules ``kicad-cli pcb drc`` will hold the board at ``pcb_path`` to:
    its same-stem ``.kicad_pro`` when there is one; otherwise — the board is
    being built and its project is not written yet — the net settings
    ``build_pcb`` writes for ``circuit`` (when ``will_emit_project``); else
    KiCad's defaults."""
    got = from_project(Path(pcb_path).with_suffix(".kicad_pro"),
                       hole_mm(getattr(circuit, "board", None)))
    if got is not None:
        return got
    if will_emit_project and circuit is not None:
        return from_circuit(circuit)
    return ClearanceRules()

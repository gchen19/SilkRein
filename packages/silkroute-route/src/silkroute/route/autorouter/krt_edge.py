"""The copper-to-board-edge clearance every KRT run is told (issue #504).

KRT reads ``min_copper_edge_clearance`` off the routed board's sibling
``.kicad_pro`` when ``--board-edge-clearance`` is not given. A project that
states no value (what ``build_project`` emits) reads there as 0.0, which KRT
pins up to its fab floor, 0.2 mm, while KiCad's DRC grades the same board at
its board-setup default, 0.5 mm. Measured on a 15-part STM32G030 board: KRT
laid +3V3 and I2C2_SCL 0.3-0.45 mm from the edge, 8 ``copper_edge_clearance``
errors; told 0.5 mm, the same board routed with none.

So the engine switch resolves the rule once and passes it on every KRT arm:
the caller's ``board_edge_clearance_mm`` when given, else the rule KiCad will
grade the board against (:func:`.edge_keepout.board_edge_rule_mm`).
"""

from __future__ import annotations

from pathlib import Path

from .edge_keepout import board_edge_rule_mm

#: The ``krt_options`` key :meth:`KiCadRoutingToolsBackend.route_pcb` turns
#: into ``--board-edge-clearance``.
KRT_KEY = "board_edge_clearance"


def krt_edge_options(pcb: Path | str, krt_options: dict | None,
                     board_edge_clearance_mm: float | None) -> tuple[dict | None, dict]:
    """``(krt_options, info)`` with the board-edge clearance KRT must route to.

    * ``krt_options`` already naming one wins (a caller that set it by hand);
    * ``board_edge_clearance_mm > 0`` is passed as given;
    * ``board_edge_clearance_mm == 0`` passes nothing: KRT then routes to the
      project's own value, or its fab floor;
    * ``None`` passes the rule KiCad's DRC will grade (the project's value,
      else KiCad's 0.5 mm default); nothing when the project ignores the check.

    ``info`` says what was passed and where it came from, for the result.
    """
    opts = dict(krt_options or {})
    if opts.get(KRT_KEY) is not None:
        return opts, {"clearance_mm": float(opts[KRT_KEY]), "source": "krt_options",
                      "passed_to_krt": True}
    if board_edge_clearance_mm is not None:
        mm = float(board_edge_clearance_mm)
        if mm < 0:
            msg = f"board_edge_clearance_mm must be >= 0, got {mm}"
            raise ValueError(msg)
        if mm == 0:
            return krt_options, {"clearance_mm": None, "passed_to_krt": False,
                                 "source": "caller passed 0: KRT reads the project, "
                                           "else its fab floor"}
        opts[KRT_KEY] = mm
        return opts, {"clearance_mm": mm, "source": "caller", "passed_to_krt": True}
    rule_mm, source = board_edge_rule_mm(pcb)
    if not rule_mm:
        return krt_options, {"clearance_mm": None, "source": source, "passed_to_krt": False}
    opts[KRT_KEY] = rule_mm
    return opts, {"clearance_mm": rule_mm, "source": source, "passed_to_krt": True}

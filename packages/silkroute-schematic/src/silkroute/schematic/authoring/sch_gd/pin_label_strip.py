"""#427 — the pin-label-strip check on a BUILD's shipped sheet.

The geometry lives in :mod:`..sch.pin_label_strip` since #443 (the scorer prices it as
``pin_label_strip_intrusion``, and the scorer sits below ``sch_gd``); this module keeps
the names the declared-motif re-lay (:mod:`.declared_motif_steer`) and its tests import,
plus the two helpers that serialize a sheet first.
"""
from __future__ import annotations

from ..sch.pin_label_strip import (  # noqa: F401 — re-exported
    CLEARANCE_MM,
    MIN_OVERLAP_MM2,
    STUB_REACH_MM,
    detect_strip_intrusions,
    strip_intrusions,
)


def text_intrusions(text: str) -> list[dict]:
    """:func:`strip_intrusions` of a serialized ``.kicad_sch`` text."""
    from silkroute.core import sexpr

    from ..sch.obstacle_pool_parser_build import build_pool_from_sch
    return strip_intrusions(build_pool_from_sch(tree=sexpr.loads(text)))


def sheet_intrusions(res) -> list[dict]:
    """:func:`strip_intrusions` of ``res``'s SHIPPED sheet (the golden's serialization,
    on a private copy: the serializer mutates the geometry) — without #443's part
    repair (``strip_body_repair``): the declared-motif re-lay judges where ITS posers
    stood the parts, and a ship-frame move of them would hide what it is judging."""
    import copy

    from .verification.golden import SHIP_RUNGS, serialize_shipped
    rungs = {**SHIP_RUNGS, "strip_body_repair": False}
    return text_intrusions(serialize_shipped(copy.deepcopy(res), omit_invented_titles=True,
                                             **rungs))

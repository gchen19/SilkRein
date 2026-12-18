"""Lift the counterpoise-edge limit for stand-in IFA solvers (#116).

``tune_ifa`` computes ``arm_max_fit_mm`` — the longest arm the declared
``gnd_width_mm`` edge holds — before its first solve, and clamps or refuses
steps past it. The real ``simulate_ifa`` lays the copper out and refuses the
same arms, so the two agree. A stand-in ``simulate_ifa`` lays nothing out:
its arms are points on a fitted law, and many of the search tests walk 868 MHz
arms no 40 mm edge could hold. Those tests are about the search, not the
edge; this says so in one place. ``tests/test_openems_116_arm_max_fit.py``
is where the limit itself is tested.
"""
from __future__ import annotations

import importlib


def no_edge_limit(monkeypatch) -> None:
    """Make every arm fit, for a stand-in solver that lays no copper out.
    ``arm_max_fit_mm`` is only ever called from inside ``ifa_fit``, so that
    module's binding is the one to patch."""
    ifa_fit = importlib.import_module("silkroute.em.openems.ifa_fit")
    monkeypatch.setattr(ifa_fit, "arm_max_fit_mm", lambda kw: 1e9)

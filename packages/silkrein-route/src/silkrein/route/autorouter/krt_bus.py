"""Whether this KRT routes buses together, and its bus flags (SR-411 lane 3, #908)."""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .routability_backend import KiCadRoutingToolsBackend


def bus_flags(options: dict) -> list[str]:
    """SR-411 lane 3 — KRT's bus-group auto-detection + attraction knobs.

    Emits nothing unless ``bus`` is truthy, so a baseline invocation stays
    byte-identical when the feature is off (same contract as lane 1's
    ``--add-teardrops``). The four knobs ride along only with ``--bus``:
    KRT gives them argparse defaults, so emitting them bare would drift the
    command string for no behavioural gain.
    """
    if not options.get("bus"):
        return []
    cmd = ["--bus"]
    for key, flag in (("bus_detection_radius", "--bus-detection-radius"),
                      ("bus_attraction_radius", "--bus-attraction-radius"),
                      ("bus_attraction_bonus", "--bus-attraction-bonus"),
                      ("bus_min_nets", "--bus-min-nets")):
        if options.get(key) is not None:
            cmd += [flag, str(options[key])]
    return cmd


def serves_bus(krt: KiCadRoutingToolsBackend, script: str) -> bool:
    """Whether ``--bus`` still routes buses together in ``script`` (#908).

    KRT 0.25 takes ``--bus`` so that old commands run, and does nothing with it.
    It dropped ``--bus-attraction-radius``, so that flag tells the two apart."""
    return krt._script_speaks(script, "--bus-attraction-radius")


def bus_refusal(krt: KiCadRoutingToolsBackend, options: dict, script: str) -> str | None:
    """Why ``options["bus"]`` cannot be served by ``script``, or ``None``."""
    if not options.get("bus") or serves_bus(krt, script):
        return None
    why = ("takes --bus and does nothing with it (KRT 0.25 dropped its bus mode)"
           if krt._script_speaks(script, "--bus")
           else "has no --bus flag (it predates bus routing)")
    return (f"{krt.dir}/{script} {why} — this KRT checkout "
            f"({krt.version}) cannot route buses together; drop options['bus'].")

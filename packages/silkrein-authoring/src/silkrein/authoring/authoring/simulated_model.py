"""Which device model a synthesized design was simulated with (#700).

``synthesize_design`` checks the built sheet with ngspice, and every op-amp on
it runs as KiCad's generic ``kicad_builtin_opamp``, also when part selection
has written a real MPN on the part. :func:`identity` says so in the result, and
:func:`passed_status` keeps the status from claiming more than was simulated.
"""
from __future__ import annotations

#: The mask passed and the simulated circuit holds nothing but R / L / C.
VERIFIED = "verified"
#: The mask passed with a generic model standing in for the op-amps.
VERIFIED_GENERIC = "verified_generic_model"
OPAMP_MODEL = "kicad_builtin_opamp"


def identity(spec: dict, spice_ac: dict | None = None) -> dict:
    """``{fidelity, model, stands_in_for, assumes}`` of one simulated spec.

    ``fidelity`` is ``"generic"`` when an op-amp ran on a stand-in and
    ``"passives_only"`` when the circuit has none. ``stands_in_for`` maps each
    op-amp's ref to the value on the sheet; ``assumes`` holds the parameters
    the stand-in ran with, as the simulator reported them."""
    opamps = {p["ref"]: str(p.get("value", "")) for p in spec["parts"] if p.get("spice")}
    if not opamps:
        return {"fidelity": "passives_only", "model": None, "stands_in_for": {}}
    out = {"fidelity": "generic", "model": OPAMP_MODEL, "stands_in_for": opamps}
    ran = (spice_ac or {}).get("stand_ins") or []
    if ran:
        out["model"] = ran[0]["subckt"]
        out["assumes"] = ran[0]["assumes"]
    return out


def passed_status(model: dict) -> str:
    """The status of a design whose simulated response met the mask."""
    return VERIFIED if model["fidelity"] == "passives_only" else VERIFIED_GENERIC


__all__ = ["OPAMP_MODEL", "VERIFIED", "VERIFIED_GENERIC", "identity", "passed_status"]

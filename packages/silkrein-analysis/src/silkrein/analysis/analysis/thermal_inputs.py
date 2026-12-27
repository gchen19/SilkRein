"""What the thermal tools take from a caller, checked before the solve (#845).

``{"U1": {"power_mw": 9000}}`` was 0 W: the part sat at ambient and passed.
"""
from __future__ import annotations

from silkrein.core.inputs import (
    InputError,
    a_dict,
    as_number,
    copper_um,
    number,
    plating_um,
    refuse_unknown,
)

_KEYS = ("power_w", "theta_jc_k_w", "pad", "datasheet_pdf", "package", "part")
_ENTRY = "{'power_w': 1.2, 'theta_jc_k_w': 10}"


def _entry(given: dict, what: str, *, listed: bool = False) -> dict:
    a_dict(given, what, _ENTRY)
    refuse_unknown(given, ("ref", *_KEYS) if listed else _KEYS, what)
    if given.get("power_w") is None:
        msg = f"{what} needs 'power_w', the watts the part turns into heat, e.g. {_ENTRY}"
        raise InputError(msg)
    theta = given.get("theta_jc_k_w")
    return {**dict.fromkeys(_KEYS), **given,
            "power_w": number(as_number(given["power_w"]), f"{what}.power_w", above=0, unit="W",
                              why="watts, not mW"),
            "theta_jc_k_w": 0.0 if theta is None else number(
                as_number(theta), f"{what}.theta_jc_k_w", 0, unit="K/W",
                why="junction to case, from the datasheet")}


def resolve_dissipation(dissipation) -> list[dict]:
    """``{ref: watts}``, ``{ref: {power_w, …}}`` or ``[{ref, power_w, …}]`` as a list of
    complete entries, or a refusal that names the part and the key."""
    if isinstance(dissipation, dict):
        return [{"ref": ref, **_entry(val if isinstance(val, dict) else {"power_w": val},
                                      f"dissipation[{ref!r}]")}
                for ref, val in dissipation.items()]
    if not isinstance(dissipation, (list, tuple)):
        a_dict(dissipation, "dissipation", f"{{'U1': {_ENTRY}}}")
    out = [_entry(e, f"dissipation[{i}]", listed=True) for i, e in enumerate(dissipation)]
    for i, e in enumerate(out):
        if not e.get("ref"):
            msg = f"dissipation[{i}] needs a 'ref', the part that gets hot"
            raise InputError(msg)
    return out


def check_surroundings(*, ambient_c, h_conv, emissivity, top_face_blocked_frac, board_area_mm2,
                       via_plating_um, outer_cu_um, inner_cu_um, max_junction_c=None) -> None:
    """The figures around the part: air, surfaces and copper."""
    number(ambient_c, "ambient_c", -273.15, 500, unit="C")
    number(emissivity, "emissivity", 0, 1, "a fraction, bare copper 0.05, solder mask 0.9")
    number(top_face_blocked_frac, "top_face_blocked_frac", 0, 1, "a fraction, not percent")
    plating_um(via_plating_um)
    if h_conv is not None:
        number(h_conv, "h_conv", hi=10000, above=0, unit="W/m2K",
               why="still air is about 10, a fan 25 to 250")
    if board_area_mm2 is not None:
        number(board_area_mm2, "board_area_mm2", above=0, unit="mm2")
    for key, value in (("outer_cu_um", outer_cu_um), ("inner_cu_um", inner_cu_um)):
        if value is not None:
            copper_um(value, key)
    if max_junction_c is not None:
        number(max_junction_c, "max_junction_c", -273.15, unit="C")

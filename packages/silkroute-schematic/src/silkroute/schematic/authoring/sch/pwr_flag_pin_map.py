"""SR-3262 — a PWR_FLAG is not a driver a strap pin can fight.

KiCad's default ERC pin matrix warns ``pin_to_pin`` when a ``bidirectional``
pin meets a ``power_out`` pin. A ``power:PWR_FLAG`` pin is ``power_out``, and a
net with a ``power_in`` pin and no source on the sheet must carry one or ERC
errors ``power_pin_not_driven``. So an address strap tied to such a net (a
sensor's SDO / AD0 on GND) warns against the emitter's own flag, on a legal
tie, and nothing the author can change in the spec clears it.

The flag cannot go (that trades the warning for the error) and KiCad has no
other pin type that drives a ``power_in``. What the project file can say is
that the pair is fine: ``erc.pin_map`` is the matrix itself.

The matrix is per pin TYPE, not per pin, so the override is shipped only where
every ``bidirectional`` × ``power_out`` pair in the design is a pin against a
PWR_FLAG. One ``bidirectional`` pin on a net a PART drives (a regulator's
output) keeps KiCad's default matrix for the whole project: that pair is a pin
that can drive against a real source, and its warning is the design's own.

Pure decision logic over the spec's nets and KiCad's pin types.
"""
from __future__ import annotations

from collections.abc import Callable

from .power_symbols import power_symbol_for
from .pwr_flag_completeness import classify_pwr_flag_nets

#: KiCad's pin-matrix row/column order (``ELECTRICAL_PINTYPE``).
PIN_TYPE_ORDER = (
    "input", "output", "bidirectional", "tri_state", "passive", "free",
    "unspecified", "power_in", "power_out", "open_collector", "open_emitter",
    "no_connect",
)

#: KiCad 10's default matrix (0 = ok, 1 = warning, 2 = error), as it writes it
#: to ``erc.pin_map`` of a new project.
KICAD_DEFAULT_PIN_MAP = (
    (0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 2),
    (0, 2, 0, 1, 0, 0, 1, 0, 2, 2, 2, 2),
    (0, 0, 0, 0, 0, 0, 1, 0, 1, 0, 1, 2),
    (0, 1, 0, 0, 0, 0, 1, 1, 2, 1, 1, 2),
    (0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 2),
    (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 2),
    (1, 1, 1, 1, 1, 0, 1, 1, 1, 1, 1, 2),
    (0, 0, 0, 1, 0, 0, 1, 0, 0, 0, 0, 2),
    (0, 2, 1, 2, 0, 0, 1, 0, 2, 2, 2, 2),
    (0, 2, 0, 1, 0, 0, 1, 0, 2, 0, 0, 2),
    (0, 2, 1, 1, 0, 0, 1, 0, 2, 0, 0, 2),
    (2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2),
)

_BIDI = PIN_TYPE_ORDER.index("bidirectional")
_POWER_OUT = PIN_TYPE_ORDER.index("power_out")


def flag_strap_pin_map() -> list[list[int]]:
    """The default matrix with ``bidirectional`` × ``power_out`` set to ok."""
    rows = [list(r) for r in KICAD_DEFAULT_PIN_MAP]
    rows[_BIDI][_POWER_OUT] = rows[_POWER_OUT][_BIDI] = 0
    return rows


def classify_flag_straps(
    nets, pin_type_of: Callable[[str, str], str | None],
) -> dict:
    """Sort every ``bidirectional`` pin that shares a net with a ``power_out``.

    ``flag_straps`` — pins on a net no part drives and the emitter flags (the
    SR-319 completeness decision, or a rail drawn with a power symbol): the only
    ``power_out`` they can meet is the PWR_FLAG. ``part_driven`` — pins on a
    net a part's ``power_out`` drives. Each entry is ``{"net", "ref", "pad"}``.
    ``downgrade`` is true when there is a flag strap and no part-driven pin.
    """
    nets = list(nets)
    need = classify_pwr_flag_nets(nets, pin_type_of).need
    flag_straps: list[dict] = []
    part_driven: list[dict] = []
    for net in nets:
        name = getattr(net, "name", None)
        if not name:
            continue
        types = [(str(n[0]), str(n[1]), pin_type_of(n[0], str(n[1])))
                 for n in (getattr(net, "nodes", ()) or ())]
        bidi = [{"net": name, "ref": r, "pad": p}
                for r, p, t in types if t == "bidirectional"]
        if not bidi:
            continue
        if any(t == "power_out" for _r, _p, t in types):
            part_driven += bidi
        elif getattr(net, "pwr_flag", None) is not False and (
                name in need or power_symbol_for(name)):
            flag_straps += bidi
    return {"flag_straps": flag_straps, "part_driven": part_driven,
            "downgrade": bool(flag_straps) and not part_driven}


def flag_strap_report(circuit, *, stock_library_root=None,
                      extra_lib_symbols=None) -> dict | None:
    """The SR-3262 verdict for ``circuit``, or ``None`` when it has no flag strap.

    ``pin_map`` is the matrix to hand ``build_pro`` (``None`` when a
    part-driven pair keeps the default). A symbol that cannot be resolved has
    no pin type here, so its pins are in neither list.
    """
    from silkroute.parts.authoring.sch.symbol_catalog import SymbolCatalog

    from ..sch_gd._util import _lib_id
    part_of: dict = {}
    for part in circuit.parts:
        part_of.setdefault(part.ref, part)
    try:
        catalog = SymbolCatalog(stock_library_root=stock_library_root,
                                preloaded=extra_lib_symbols or {})
    except Exception:
        return None

    def _pin_type_of(ref: str, pad: str) -> str | None:
        part = part_of.get(ref)
        if part is None:
            return None
        try:
            return catalog.pin_type(_lib_id(part), pad)
        except Exception:
            return None

    verdict = classify_flag_straps(circuit.nets, _pin_type_of)
    if not verdict["flag_straps"]:
        return None
    return {
        "pins": verdict["flag_straps"],
        "part_driven": verdict["part_driven"],
        "downgraded": verdict["downgrade"],
        "pin_map": flag_strap_pin_map() if verdict["downgrade"] else None,
    }


def build_pro_with_flag_straps(circuit, pro_path, *, stock_library_root=None,
                               extra_lib_symbols=None, **project) -> dict:
    """``build_pro``, with the SR-3262 matrix when ``circuit`` has a flag strap.

    ``project`` is passed to ``build_pro`` as given. ``erc_flag_straps`` on
    the result is :func:`flag_strap_report` without its ``pin_map`` (``None``
    when the design has no flag strap).
    """
    from silkroute.core.authoring.project_writer import build_pro

    straps = flag_strap_report(circuit, stock_library_root=stock_library_root,
                               extra_lib_symbols=extra_lib_symbols)
    pro_result = build_pro(pro_path, **project,
                           erc_pin_map=straps and straps.pop("pin_map"))
    pro_result["erc_flag_straps"] = straps
    return pro_result

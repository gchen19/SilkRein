"""What a spec leaves open on purpose, and how ``check_spec`` reads with it (#1301).

A part with ``"unwired": "<why>"`` and a pin in ``no_connect`` are waivers: the spec says so
itself, the finding each would be is not made, and the check lists them. Such a spec reads
``pass_with_waivers``, never ``pass``.
"""
from __future__ import annotations

from silkrein.core.ignored_checks import PASS_WITH_WAIVERS
from silkrein.parts.authoring.pcb.part_declarations import (
    contradiction,
    unwired_but_wired,
    unwired_reasons,
)


def waivers_of(circuit) -> list[dict]:
    """``[{field, ref, pin, reason}]``: ``pin`` is null for a whole part, ``reason`` empty for a
    pin that ``no_connect`` lists without one. By ref, a part listed once per unit once."""
    wrong = unwired_but_wired(circuit.parts, circuit.nets)
    rows = {(ref, ""): {"field": "unwired", "ref": ref, "pin": None, "reason": why}
            for ref, why in unwired_reasons(circuit.parts).items() if ref not in wrong}
    for part in circuit.parts:
        for pin, why in part.no_connect.items():
            rows.setdefault((part.ref, pin), {"field": "no_connect", "ref": part.ref,
                                              "pin": pin, "reason": why.strip()})
    return [rows[key] for key in sorted(rows)]


def verdict_of(ok: bool, waivers: list[dict]) -> str:
    """``fail`` with an error; else ``pass``, or ``pass_with_waivers`` with anything waived."""
    return "fail" if not ok else PASS_WITH_WAIVERS if waivers else "pass"


def unwired_rows(circuit) -> list[dict]:
    """A finding for each part that says ``unwired`` and is in a net."""
    return [{"rule": "structure.unwired_part_in_net", "refs": [ref], "nets": nets,
             "message": contradiction(ref, nets)}
            for ref, nets in sorted(unwired_but_wired(circuit.parts, circuit.nets).items())]


def in_no_net(circuit) -> list[dict]:
    """The finding about the parts in no net that did not say why."""
    used = {ref for net in circuit.nets for ref, _pad in net.nodes}
    lonely = sorted({p.ref for p in circuit.parts} - used - unwired_reasons(circuit.parts).keys())
    if not lonely:
        return []
    bare = sorted({p.ref for p in circuit.parts if p.unwired == ""} & {*lonely})
    blank = (f" The \"unwired\" of {', '.join(bare)} gives no reason, so it waives nothing."
             if bare else "")
    return [{"rule": "structure.part_in_no_net", "refs": lonely, "nets": [],
             "message": f"{len(lonely)} part(s) appear in no net: {', '.join(lonely)}. Wire them, "
                        "delete them if they are not part of the circuit, or say why with "
                        f"\"unwired\": \"<why>\" on the part.{blank}"}]

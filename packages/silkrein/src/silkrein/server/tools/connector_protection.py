"""MCP tool — connector ESD/EMC coverage (SR-2590).

Importing this module REGISTERS its tool on the shared ``mcp`` instance.
"""
from __future__ import annotations

from silkrein.server.mcp_app import NetGraph, describe_project, mcp


@mcp.tool()
def check_connector_protection(
    project_path: str | None = None,
    spec: dict | None = None,
    external: list[str] | None = None,
    internal: list[str] | None = None,
    waivers: dict | None = None,
    max_series_hops: int = 2,
) -> dict:
    """Is every pin of each EXTERNAL connector ESD-protected or waived, and does
    each clamp's working voltage fit its line? Read-only. Pass ONE of
    ``project_path`` (``.kicad_pro`` / ``.kicad_sch``) or ``spec``.

    **External is declared or inferred (``basis``).** Declared:
    ``external=["J3"]`` / ``internal=[...]``, or an ``Interface`` property on the
    part. Inferred only for USB, RJ45, HDMI, barrel / audio jack, D-sub, card
    slot, terminal block. **Everything else (generic header, debug, FPC, coax)
    is listed in ``internal``, unchecked — read it.** Zero external connectors
    is not a pass.

    Per pin (``connectors[].pins[]``): ``signal`` wants a TVS / ESD array /
    clamp; missing is an **error** when the net reaches a semiconductor
    (``victims``), else ``no_victim``. ``power`` wants a TVS or series fuse;
    missing is a **warning**. Ground / shield: ``not_required``. Protection
    counts up to ``max_series_hops`` (0-4) series parts away: resistor <= 1 kΩ,
    inductor, ferrite, fuse, common-mode choke (``hops``, ``via``).

    ``protection_parts``: what was recognised and by what (role ``protection``,
    library, symbol, part number, description).

    **A clamp counts only when it returns to ground**: its GND / VSS pin (or, where
    the symbol names none, one of its pins) on a ground net; a pin on VBUS is not a
    return. A GND pin that is open, on a test point only or on a rail is an
    **error** in ``clamp_returns``; ``protection_parts[].return`` says which.

    **Clamp rating** (``clamp_ratings``, a row per clamp and net): working
    voltage (``ratings.voltage_v`` in the spec, a ``VRWM`` property, or a part
    number that states it) against the line's. ``below_line`` is an **error**
    (warning if the line is only known from the IC's supply);
    ``far_above_line`` (> 2 x line + 1 V) a **warning**; ``unchecked`` = a
    voltage is unknown, counted in ``ratings_unchecked``, not a pass.

    **Waivers** need a reason: ``waivers={"J1.A5": "why", "J1.*": "why",
    "net:USB_CC1": "why"}``, or an ``ESD_Waiver`` property on the connector,
    ``"A5,B5=why; SBU1=why"``. One that silenced nothing is in
    ``unused_waivers``.

    Returns ``{ok, error_count, warning_count, ratings_unchecked, unprotected,
    clamp_returns, clamp_ratings, waived, no_victim, connectors, internal, ...}``.
    """
    from silkrein.analysis.analysis.connector_protection import (
        check_connector_protection as _check,
    )
    from silkrein.authoring.authoring.connector_graph import graph_from_spec
    if (project_path is None) == (spec is None):
        return {"ok": False,
                "error": "pass exactly one of project_path or spec"}
    if spec is not None:
        g, source = graph_from_spec(spec), "spec"
    else:
        g, source = NetGraph.from_describe(describe_project(project_path)), "project"
    out = _check(g, external=external, internal=internal, waivers=waivers,
                 max_series_hops=max_series_hops)
    return {"source": source, **out}

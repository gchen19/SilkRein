"""MCP tool — connector ESD/EMC coverage (SR-2590).

Importing this module REGISTERS its tool on the shared ``mcp`` instance.
"""
from __future__ import annotations

from silkroute.server.mcp_app import NetGraph, describe_project, mcp


@mcp.tool()
def check_connector_protection(
    project_path: str | None = None,
    spec: dict | None = None,
    external: list[str] | None = None,
    internal: list[str] | None = None,
    waivers: dict | None = None,
    max_series_hops: int = 2,
) -> dict:
    """Is every pin of each EXTERNAL connector ESD-protected or waived?

    Read-only. Pass ONE of ``project_path`` (``.kicad_pro`` / ``.kicad_sch``)
    or ``spec`` (a circuit spec, before any build).

    **External is declared or inferred; ``basis`` says which.** Declared:
    ``external=["J3"]`` / ``internal=[...]``, or an ``Interface`` property
    (``external`` | ``internal``) on the part. Inferred only from an
    unambiguous name: USB, RJ45, HDMI, barrel jack, audio jack, D-sub, card
    slot, terminal block. **Everything else (generic header, debug port, FPC,
    coax) is treated as internal and listed in ``internal`` with the reason —
    read it**: a field connector drawn as ``Conn_01x04`` is unchecked until
    declared. Zero external connectors is not a pass.

    Per pin (``connectors[].pins[]``: ``class``, ``status``):

    * ``ground`` / ``shield`` / ``unconnected`` — ``not_required``.
    * ``signal`` — wants a TVS / ESD array / clamp. Missing is an **error**
      when the net reaches a semiconductor (``victims``), else ``no_victim``
      (listed, not counted), e.g. USB-C CC into its 5.1 k pulldown.
    * ``power`` — wants a TVS or a series fuse; missing is a **warning**.

    **Walk depth**: protection on the pin's own net is hop 0; behind a series
    part it still counts, up to ``max_series_hops`` (0-4, default 2): a
    resistor <= 1 kΩ, inductor, ferrite bead, fuse or common-mode choke.
    Hits report ``hops`` and ``via``.

    ``protection_parts`` lists what was recognised and by what (role
    ``protection``, library, symbol, part number, description). One that
    shunts to nothing, or is DNP, is not counted.

    **Waivers** need a reason: ``waivers={"J1.A5": "why", "J1.*": "why",
    "net:USB_CC1": "why"}`` (pin number or name), or an ``ESD_Waiver``
    property on the connector, ``"A5,B5=why; SBU1=why"``. Each silences
    exactly the pins it names (``waived``); one that silenced nothing lands
    in ``unused_waivers``.

    Returns ``{ok, error_count, warning_count, unprotected, waived,
    no_victim, connectors, internal, protection_parts, walk, ...}``.
    """
    from silkroute.analysis.analysis.connector_protection import (
        check_connector_protection as _check,
    )
    from silkroute.authoring.authoring.connector_graph import graph_from_spec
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

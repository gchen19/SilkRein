"""MCP tools — quoting.

Split out of ``server.py`` in SR-604; the bodies moved verbatim. Importing this
module REGISTERS its tools on the shared ``mcp`` instance.
"""
from __future__ import annotations

from typing import Optional

from silkrein.server.mcp_app import (
    mcp,
)


@mcp.tool()
def list_fab_quote_backends() -> dict:
    """List bare-board fab quote backends and whether each is usable now.

    Backends: ``analytical`` (offline parametric estimate — always
    available), ``oshpark`` (published flat-rate calculator — always
    available), ``pcbway`` (live vendor quote — needs ``PCBWAY_API_KEY``).
    Check this before ``quote_board``/``compare_fab_quotes`` so you know
    which prices are real vendor quotes vs estimates.
    """
    from silkrein.fab.quoting import list_backends as _list_quote_backends

    return {"ok": True, "backends": _list_quote_backends()}


@mcp.tool()
def quote_board(
    quantity: int,
    spec: Optional[dict] = None,
    pcb: Optional[str] = None,
    backend: str = "auto",
    gerber_dir: Optional[str] = None,
    overrides: Optional[dict] = None,
) -> dict:
    """Price the bare PCB at a build quantity — from a spec or a routed board.

    Pass exactly one of ``spec`` (a circuit spec dict with a ``board`` block,
    or the board block itself — priced from fab-profile floors pre-route) or
    ``pcb_path`` (a routed ``.kicad_pcb`` path — priced from measured geometry:
    outline, layers, vias, smallest drill; pass ``gerber_dir`` from
    ``export_fab_package`` for exact Excellon drill stats).

    ``backend="auto"`` tries real vendors first (PCBWay if keyed, then
    OSHPark) and falls back to the offline analytical estimate; or name one
    of ``list_fab_quote_backends``. ``overrides`` force QuoteSpec fields the
    extraction can't know (e.g. ``{"surface_finish": "ENIG"}``).

    Returns ``{ok, backend, spec, quote, attempts}`` — ``quote`` carries
    ``unit_price``/``total_price``/``price_breaks``/``lead_time_days``, a
    ``line_items`` cost breakdown, ``warnings`` (estimate/assumption flags),
    and ``display_only`` (True = ToS forbids persisting the price into
    specs/BOMs/fab packages).
    """
    from silkrein.fab.quoting import quote_with_backend, resolve_quote_spec

    try:
        qspec = resolve_quote_spec(spec, pcb, quantity=quantity,
                                   gerber_dir=gerber_dir, overrides=overrides)
    except (ValueError, TypeError, OSError) as exc:
        return {"ok": False, "error": str(exc)}
    result = quote_with_backend(qspec, backend)
    result["spec"] = qspec.to_dict()
    return result


@mcp.tool()
def compare_fab_quotes(
    quantity: int,
    spec: Optional[dict] = None,
    pcb: Optional[str] = None,
    backends: Optional[list[str]] = None,
    gerber_dir: Optional[str] = None,
    overrides: Optional[dict] = None,
) -> dict:
    """Price the same board across every fab backend, cheapest first.

    Same board input as ``quote_board`` (one of ``spec``/``pcb_path``).
    ``backends=None`` runs all of ``list_fab_quote_backends``; unavailable
    or refusing backends land in ``failures`` with the reason (e.g. OSHPark
    refuses microvia/HDI boards) instead of being dropped silently.

    Returns ``{ok, quantity, spec, quotes[], failures[], cheapest}`` with
    ``quotes`` sorted by unit price — compare ``lead_time_days`` and the
    per-quote ``warnings`` before choosing, and respect each quote's
    ``display_only`` flag.
    """
    from silkrein.fab.quoting import compare_quotes as _compare_quotes
    from silkrein.fab.quoting import resolve_quote_spec

    try:
        qspec = resolve_quote_spec(spec, pcb, quantity=quantity,
                                   gerber_dir=gerber_dir, overrides=overrides)
    except (ValueError, TypeError, OSError) as exc:
        return {"ok": False, "error": str(exc)}
    result = _compare_quotes(qspec, backends)
    result["spec"] = qspec.to_dict()
    return result


@mcp.tool()
def estimate_process_cost_delta(
    changes: list[dict],
    quantity: int = 10,
    spec: Optional[dict] = None,
    pcb: Optional[str] = None,
    quantities: Optional[list[int]] = None,
    backend: Optional[str] = None,
    fab_profile: Optional[str] = None,
    rank_at: Optional[int] = None,
    gerber_dir: Optional[str] = None,
    overrides: Optional[dict] = None,
) -> dict:
    """Estimate what a process upgrade costs per board, at each build volume.

    The pricing sibling of ``validate_against_fab``: that says whether a fab
    *can* do it, this says what it *costs*. Board input as in ``quote_board``
    (one of ``spec``/``pcb_path``). Each change is
    ``{"name": str, "overrides": {QuoteSpec field: value}}``, e.g.::

        {"name": "4 layers",     "overrides": {"layers": 4}}
        {"name": "HDI microvia", "overrides": {"has_microvia": true}}
        {"name": "ENIG",         "overrides": {"surface_finish": "ENIG"}}
        {"name": "2 oz copper",  "overrides": {"outer_copper_oz": 2.0}}

    Sweeps ``quantities`` (default 1→1000) and reports, per change, the
    per-unit delta curve, delta %, and a per-line-item attribution of where
    the money goes (tooling fees amortize away with volume; per-area adders
    don't). ``fab_profile`` (see ``list_fab_profiles``) vetoes infeasible
    changes — those return ``feasible: false`` with violations instead of a
    bogus price. ``backend=None`` uses the offline analytical model and
    flags ``estimated: true``. Pass ``rank_at=<qty>`` to also get
    ``ranking`` — the changes sorted by marginal $/unit at that volume.
    """
    from silkrein.fab.quoting import get_backend, resolve_quote_spec
    from silkrein.fab.quoting.delta import (
        ProcessChange,
    )
    from silkrein.fab.quoting.delta import (
        estimate_cost_delta as _estimate_cost_delta,
    )
    from silkrein.fab.quoting.delta import (
        rank_process_options as _rank_process_options,
    )

    try:
        qspec = resolve_quote_spec(spec, pcb, quantity=quantity,
                                   gerber_dir=gerber_dir, overrides=overrides)
        change_objs = [
            ProcessChange(name=str(c.get("name", f"change {i + 1}")),
                          overrides=dict(c.get("overrides", {})))
            for i, c in enumerate(changes)
        ]
        backend_obj = get_backend(backend) if backend else None
        result = _estimate_cost_delta(
            qspec, change_objs, quantities=quantities,
            backend=backend_obj, fab_profile=fab_profile)
        if rank_at is not None:
            result["ranking"] = _rank_process_options(
                qspec, change_objs, target_qty=rank_at,
                backend=backend_obj, fab_profile=fab_profile)["ranking"]
    except (ValueError, TypeError, OSError) as exc:
        return {"ok": False, "error": str(exc)}
    return result


@mcp.tool()
def estimate_pcba_cost(
    quantity: int,
    spec: Optional[dict] = None,
    pcb: Optional[str] = None,
    bom: Optional[list[dict]] = None,
    board_backend: str = "auto",
    assembly: bool = True,
    quantities: Optional[list[int]] = None,
    use_jlc_catalog: bool = False,
    use_supply: bool = False,
    gerber_dir: Optional[str] = None,
    overrides: Optional[dict] = None,
    currency: dict | None = None,
) -> dict:
    """Estimate the full assembled-unit (PCBA) cost at a build volume: board + assembly + BOM.

    Board input as in ``quote_board`` (one of ``spec``/``pcb_path``). Components
    come from the ``spec``'s ``parts`` (DNP excluded and reported) or an
    explicit ``bom`` (lines: ``{mpn|lcsc|value, qty_per_board, unit_price?,
    price_breaks?, currency?, moq?, stock?}``). When quoting a routed ``pcb_path``, pass ``bom``
    (or a ``spec`` that carries the parts) — the board file alone has no BOM.

    Opt-in live pricing (both default off — extra network):
    ``use_jlc_catalog=True`` prices LCSC-annotated lines from JLC assembly
    ``price_tiers`` and counts the per-unique-extended-part feeder fee;
    ``use_supply=True`` prices the rest via ``resolve_supply``
    (DigiKey/Mouser/LCSC — a Mouser price marks the whole rollup
    ``display_only``, do not persist it). Unpriced lines land in
    ``components.missing`` rather than being guessed.

    Lines for one part are one order, charged its minimum; each reports
    ``needed``, ``buy_qty``, ``stock``, ``leftover_qty`` (on the last of them),
    ``leftover_cost`` and ``priced_mpn``. Lines short of stock are in
    ``components.short_stock``. A non-USD price counts only with a rate:
    ``currency={"base": "USD", "rates": {"EUR": 1.08}}``.

    Returns per-unit ``board_fab`` / ``assembly`` / ``components`` sections
    (each flagged ``estimated`` or live), ``total_unit_cost`` at
    ``quantity``, and a ``curve`` of total unit cost across ``quantities``
    (default 1→1000) showing where volume pricing crosses over.
    """
    from silkrein.fab.quoting import resolve_quote_spec
    from silkrein.fab.quoting.pcba import estimate_pcba_cost as _estimate_pcba_cost

    try:
        qspec = resolve_quote_spec(spec, pcb, quantity=quantity,
                                   gerber_dir=gerber_dir, overrides=overrides)
    except (ValueError, TypeError, OSError) as exc:
        return {"ok": False, "error": str(exc)}

    circuit = spec if (spec is not None and bom is None) else None

    jlc_lookup = None
    if use_jlc_catalog:
        from silkrein.parts.footprints.jlc_catalog import JlcCatalog

        jlc_lookup = JlcCatalog().lookup

    supply_resolver = None
    if use_supply:
        from silkrein.parts.footprints.supply import resolve_supply as _resolve_supply

        def supply_resolver(query: str) -> dict:  # noqa: F811
            return _resolve_supply(query)

    try:
        return _estimate_pcba_cost(
            qspec, circuit=circuit, bom=bom,
            board_backend=board_backend, assembly=assembly,
            quantities=quantities, jlc_lookup=jlc_lookup,
            supply_resolver=supply_resolver, currency=currency)
    except (ValueError, TypeError) as exc:
        return {"ok": False, "error": str(exc)}



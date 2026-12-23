"""MCP tools — parts.

Split out of ``server.py`` in SR-604; the bodies moved verbatim. Importing this
module REGISTERS its tools on the shared ``mcp`` instance.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from silkrein.server.mcp_app import (
    _annotate_lcsc_part_numbers,
    _find_parts_all,
    _resolve_supply,
    datasheets,
    mcp,
)


@mcp.tool()
def fetch_datasheet(
    part_number: str,
    manufacturer: str,
    out_path: str,
    url: Optional[str] = None,
    overwrite: bool = False,
) -> dict:
    """Download a datasheet PDF for ``(part_number, manufacturer)``.

    Resolves the PDF URL via manufacturer-specific pattern matching (TI,
    STMicro, ON Semi, NXP, Diodes, Analog Devices) and writes it
    atomically to ``out_path`` with PDF-signature validation. Rejects
    HTML-served-as-200 and too-small responses as failed downloads (no
    half-written ``.pdf`` is left behind).

    Pass ``url`` to bypass the resolver and fetch a specific URL (useful
    when the vendor embeds a document ID that a pattern can't guess).
    Pass ``overwrite=True`` to force a re-download when the target file
    already exists.

    Returns ``{ok, url, path, bytes_written, status_code, error}`` — the
    caller can drop the PDF path straight into Phase 10b's corpus tree
    or any other extractor input.
    """
    result = datasheets.fetch_datasheet(
        part_number, manufacturer, out_path,
        url_hint=url, overwrite=overwrite,
    )
    return result.to_dict()


@mcp.tool()
def generate_part(
    part_number: str,
    manufacturer: Optional[str] = None,
    out_dir: Optional[str] = None,
    allow_fetch: bool = True,
    allow_extract: bool = True,
    allow_lcsc_fallback: bool = True,
    allow_digikey_fallback: bool = False,
    allow_pinout_pass: bool = True,
    attach_3d: bool = True,
    ul_bundle: Optional[str] = None,
    ul_dir: Optional[str] = None,
    allow_kicad_lib: bool = True,
    banking: str = "auto",
    multi_unit: str = "auto",
) -> dict:
    """Generate a complete KiCad part (``.kicad_mod`` + ``.kicad_sym``) for
    ``part_number`` — agent says "make me an LM7805" and gets both files.

    Five-tier resolution (cheapest first):
      1. **Checkpoint hit** — a prior extraction is cached in
         ``tests/datasets/phase_10b/extraction_checkpoints/`` — zero API
         cost; the .kicad_mod + .kicad_sym are emitted in milliseconds.
      2. **Local PDF** — the corpus has a matching ``datasheet.pdf`` (e.g.
         hand-dropped via ``populate_corpus`` or a prior fetch). Calls the
         extractor once (~$0.50, ~30s), saves a fresh checkpoint, builds.
      3. **Fetch + extract** — no local PDF: resolve the manufacturer's URL
         and download. If ``manufacturer`` is omitted, the part-number
         prefix is used to guess (TI ``LM``/``SN``/``TPS``, ST ``STM``, ON
         Semi ``MMBT``/``NCP``, Diodes ``BAT``, etc.).
      4. **LCSC / EasyEDA fallback** — when tier 3 fails (no manufacturer
         resolver, fetch error, extraction failure), search LCSC's catalog
         and convert the EasyEDA model via easyeda2kicad. Free, fast, no
         API key. Covers the long tail (Microchip / Infineon / AMD / Maxim
         parts that the URL resolver can't reach).
      5. **DigiKey + Ultra Librarian fallback — OFF by default.** Demoted:
         a live cross-backend eval found DigiKey returns 0 usable CAD (its
         /media "EDA Models" link is a gated Ultra Librarian portal page, not
         a bundle — and linking a UL account doesn't change the API result).
         DigiKey is a *selection-metadata* source (use the ``find_parts``
         tool), not a CAD source. Pass ``allow_digikey_fallback=True`` to
         opt back in for a specific part.

    Set ``allow_extract=False`` to refuse the API-token-spending tiers
    entirely (read-only / cache-only use). Set ``allow_fetch=False`` to
    refuse PDF downloads but still allow the LCSC fallback. Set
    ``allow_lcsc_fallback=False`` to disable tier 4; set
    ``allow_digikey_fallback=True`` to re-enable the (CAD-useless) tier 5.

    **Ultra Librarian local bundles** (``ul_bundle`` / ``ul_dir``) — tier
    3.5, ahead of LCSC/DigiKey. UL has no scriptable download API, so log
    into your UL account, export a part as a KiCad bundle, and point this
    here: ``ul_bundle="/path/to/ul_BQ25622RYKR.zip"`` (a dir or .zip for
    *this* part), or ``ul_dir="/path/to/ul_exports"`` (a standing folder
    scanned for a sub-dir/.zip whose name contains the MPN). A hand-exported,
    account-verified UL bundle beats a generic auto-convert; no key, no
    network. ``ul_bundle`` wins if both are given.

    **BGA pinout second-pass** (``allow_pinout_pass=True`` default):
    when the footprint extractor returns a ``ball_grid`` (BGA / WLCSP)
    but fewer pin entries than the grid implies, a second LLM pass via
    ``extract_pinout_table`` reads the pin-assignment table and merges
    the resulting pins. Only fires for BGAs and only on tiers 2 / 3
    (where extraction runs); LCSC / DigiKey already ship symbols with
    pin names. Adds ~$0.20-0.50 to the call cost when triggered.

    **KiCad built-in libraries** (``allow_kicad_lib=True`` default) are a free,
    local tier 1.5 — when KiCad's installed stock libraries already have the
    part as a complete symbol+footprint (AMS1117, NE555P, ATmega328P, …), it's
    adopted with zero network/API cost before any extraction. Generic
    symbol-only hits (e.g. LM358) fall through. Set ``allow_kicad_lib=False``
    to skip.

    **Role-banked symbol layout** (``banking="auto"`` default): mid-size
    parts (≥12 pins) get a KLC-style banked pinout — power rails top, ground
    bottom, control/debug/clock + analog on the left, IO ports in contiguous
    numeric runs, unmatched pins in a visible "other" bank — instead of the
    single dense alternating-L/R column. Small parts keep the legacy layout.
    Pass ``banking="on"`` / ``"off"`` to force it regardless of pin count. The
    classification report is returned in the ``banks`` field (per-bank side
    assignments, port groups, and any ``other_pins`` no rule matched).

    **Banked multi-unit symbols** (``multi_unit="auto"`` default, SR-87 session
    2): large parts (≥64 pins) split their banks across separately-placeable
    KiCad units — control/analog unit, IO port units (whole ports packed to a
    48-pin ceiling; oversized flat groups paginate), and a dedicated power
    unit last with supply pins kept ``power_in``. Pass ``multi_unit="on"`` /
    ``"off"`` to force either behavior; the unit plan is returned in
    ``banks["units"]``.

    Returns a dict with: ``ok``, ``source`` (``"checkpoint" | "kicad_builtin"
    | "local_pdf" | "fetched_pdf" | "ultralibrarian" | "lcsc" | "digikey"``), ``kicad_mod_path``,
    ``kicad_sym_path``, ``family_canonical``, ``ref_prefix``, ``tokens``,
    ``estimated_cost_usd``, ``banks``, ``warnings``, ``error``. Both files are
    immediately usable in KiCad — drop the .pretty into a project's
    footprint search path and add the .kicad_sym to the symbol library
    table.
    """
    from silkrein.parts.extraction import generate_part as _generate_part
    result = _generate_part(
        part_number,
        manufacturer=manufacturer,
        out_dir=out_dir,
        allow_fetch=allow_fetch,
        allow_extract=allow_extract,
        allow_lcsc_fallback=allow_lcsc_fallback,
        allow_digikey_fallback=allow_digikey_fallback,
        allow_pinout_pass=allow_pinout_pass,
        attach_3d=attach_3d,
        ul_bundle=ul_bundle,
        ul_dir=ul_dir,
        allow_kicad_lib=allow_kicad_lib,
        banking=banking,
        multi_unit=multi_unit,
    )
    return result.to_dict()


@mcp.tool()
def find_parts(
    keywords: str,
    limit: int = 10,
    manufacturer: Optional[str] = None,
    in_stock_only: bool = False,
) -> dict:
    """Search DigiKey for parts by keyword/MPN — selection & identification,
    no CAD download. Returns price, stock, datasheet, lifecycle status, and
    parametric specs for each match so an agent can *choose* a part before
    committing to ``generate_part``.

    This is the metadata half of the DigiKey backend. (CAD-bundle download is
    gated behind Ultra Librarian's interactive portal, so this tool
    deliberately does NOT fetch footprints — use ``generate_part`` for that,
    which falls back through LCSC's free EasyEDA CAD before DigiKey.)

    Requires ``DIGIKEY_CLIENT_ID`` + ``DIGIKEY_CLIENT_SECRET`` env vars (see
    ``design/_archive/phase_10b_digikey_kickoff.md``). Costs 1 search call against the
    1k/day free quota (OAuth token is cached/amortized).

    Args:
      keywords: MPN or free-text (e.g. ``"LM358"``, ``"3.5A buck charger"``).
      limit: max listings to return (1-50; DigiKey caps keyword search at 50).
      manufacturer: optional — floats matching-manufacturer hits to the top
        (alias-aware, so ``"TI"`` matches ``"Texas Instruments"``). Non-matches
        are kept so alternatives stay visible.
      in_stock_only: when True, drop listings with zero/unknown stock.

    Returns a dict with ``ok``, ``count``, ``total`` (DigiKey's full match
    count), ``listings`` (each: mpn, digikey_pn, manufacturer, description,
    unit_price, price_breaks, quantity_available, minimum_order_quantity,
    product_status, datasheet_url, product_url, category, rohs_status,
    parameters, and, when sold in several, ``packagings``: cut tape, reel, ...
    each with its own part number, breaks and MOQ; the listing quotes the
    smallest MOQ), and on failure ``error`` + ``reason``.
    """
    from silkrein.parts.footprints.digikey import DigiKeyBackend

    backend = DigiKeyBackend()
    avail, reason = backend.available()
    if not avail:
        return {"ok": False, "count": 0, "listings": [], "error": reason,
                "reason": reason}

    listings, meta = backend.search_parts(
        keywords, limit=limit, manufacturer=manufacturer,
    )
    if meta.get("error"):
        return {"ok": False, "count": 0, "listings": [],
                "error": meta["error"],
                "reason": f"DigiKey search for {keywords!r} failed: {meta['error']}"}

    if in_stock_only:
        listings = [l for l in listings if (l.quantity_available or 0) > 0]

    return {
        "ok": True,
        "count": len(listings),
        "total": meta.get("total"),
        "exact_matches": meta.get("exact_matches"),
        "listings": [l.to_dict() for l in listings],
    }


@mcp.tool()
def resolve_supply(
    query: str,
    sources: Optional[list] = None,
    limit: int = 5,
    manufacturer: Optional[str] = None,
    in_stock_only: bool = False,
    for_persistence: bool = False,
    jlc_catalog: bool = False,
) -> dict:
    """Resolve part supply (stock/price/lifecycle/MOQ) across DigiKey,
    Mouser, and LCSC behind one normalized surface.

    ``query`` is an MPN or keyword string. Offers are normalized to a
    common shape and ranked best-first (in-stock → Active lifecycle → has
    supply data → price → source preference); ``best`` carries the winner
    plus a "why this one over the next" ``rationale``. Sources with missing
    credentials or errors are skipped with a per-source diagnostic in
    ``sources`` — one backend failing never hides the others.

    ``for_persistence=True`` excludes display-only sources (Mouser ToS) so
    the result may be written into specs/BOMs. LCSC offers carry only the
    resolved LCSC part number (``source_pn``) — no retail stock/price —
    which is what the JLCPCB BOM flow needs.

    ``jlc_catalog=True`` (opt-in: extra network hit) enriches the LCSC
    offer with a ``jlc_assembly`` block from the JLCPCB parts catalog —
    basic/extended library flag, JLC assembly stock, assembly MOQ, price
    tiers. Persistable. Lookup failure degrades to a
    ``sources["lcsc"]["jlc_catalog"]`` diagnostic, never blocks resolution.
    """
    return _resolve_supply(
        query,
        sources=sources,
        limit=limit,
        manufacturer=manufacturer,
        in_stock_only=in_stock_only,
        for_persistence=for_persistence,
        jlc_catalog=jlc_catalog,
    )


@mcp.tool()
def find_parts_all(
    query: str,
    sources: Optional[list] = None,
    limit: int = 10,
    manufacturer: Optional[str] = None,
    in_stock_only: bool = False,
    filters: Optional[list] = None,
    part_class: Optional[str] = None,
) -> dict:
    """Unified cross-vendor keyword/parametric part SEARCH — fans one query
    across DigiKey + Mouser (+ LCSC) and returns a merged, ranked candidate
    list. The search-side complement to ``resolve_supply`` (which resolves a
    *known* MPN's supply); this one *discovers* candidates from free text.

    Each distributor is queried through the same backend the single-vendor
    tools use (``find_parts`` → DigiKey, ``find_parts_mouser`` → Mouser,
    LCSC's ID resolver). A source with missing credentials or an error becomes
    a per-source diagnostic in ``sources`` and never sinks the others.

    **LCSC limitation:** our LCSC backend exposes no parametric keyword-search
    endpoint — only a best-match *resolve* to a single LCSC part number. So
    LCSC contributes at most one ID-only candidate (no stock/price/specs), and
    ``sources["lcsc"]`` says ``"keyword_search": false``.

    Dedup/ranking: candidates are deduped by MPN — the same part from two
    distributors collapses into one candidate carrying every distributor's
    offer (its own price breaks, MOQ, packaging, lead time) under
    ``vendor_offers`` and every contributing vendor under ``sources``;
    ``parameters`` are merged, values that differ are in
    ``parameter_conflicts`` — and ranked best-first: in-stock → cross-vendor
    match quality (more distributors carrying the MPN) → Active lifecycle →
    has supply data → lowest unit price → preferred source.

    Each candidate uses ``triage_parts``' candidate shape (``mpn``,
    ``quantity_available``, ``product_status``, ``unit_price``,
    ``price_breaks``, ``minimum_order_quantity``, ``parameters`` …) plus the
    ``sources`` / ``vendor_offers`` merge fields, so the intended pipeline is
    ``find_parts_all(query) → triage_parts(spec, candidates=<candidates>)``.

    **ToS NOTICE:** when any Mouser data is merged in, the result carries
    ``display_only: True`` + ``attribution`` and each affected candidate is
    flagged ``display_only`` — do NOT persist those (Mouser Search API §4).

    Args:
      query: MPN or free-text (e.g. ``"LM358"``, ``"3.5A buck charger"``).
      sources: subset of ``["digikey", "mouser", "lcsc"]`` (default: all).
      limit: max listings per distributor (1-50).
      manufacturer: floats matching-manufacturer hits to the top (alias-aware).
      in_stock_only: drop merged candidates with zero/unknown stock.
      filters: optional parametric constraints (triage ``Constraint`` dicts,
        e.g. ``[{"field": "voltage_rating", "op": ">=", "value": 25, "unit":
        "V"}]``; a number needs its unit) — requires ``part_class``. Backends
        that can push them down do (``sources[x]["filtered"] == "server"``);
        others are filtered client-side (``"client"``) after the merge.
        Survivors carry ``filter_status`` + ``filter_checks``; failures are
        dropped and counted in ``result["filters"]["dropped"]``.
      part_class: the triage class the ``filters`` target (``ldo``, ``buck``,
        ``mcu``, ``wireless_soc``, ``wifi_module``, ``cellular_module`` …).
        Required when ``filters`` is given.

    Returns ``ok``, ``query``, ``count``, ``candidates`` (merged + ranked,
    each with ``sources`` + ``vendor_offers``), ``sources`` (per-vendor
    searched/returned/error summary), ``filters`` (when applied), and — when
    Mouser contributed — ``display_only`` + ``attribution``.
    """
    return _find_parts_all(
        query,
        sources=sources,
        limit=limit,
        manufacturer=manufacturer,
        in_stock_only=in_stock_only,
        filters=filters,
        part_class=part_class,
    )


@mcp.tool()
def find_wireless_module(
    protocol: Optional[str] = None,
    ecosystem: Optional[str] = None,
    vendor: Optional[str] = None,
    band: Optional[str] = None,
    silicon: Optional[str] = None,
    limit: int = 10,
) -> dict:
    """Resolve a wireless requirement → silicon/modules + dev kit + firmware.

    The *systems* layer over the MPN-level search tools: given a protocol and
    (optionally) a firmware ecosystem, it returns the silicon or pre-certified
    module that fits, the **dev kit** to order, and the firmware stack (Zephyr
    board target / vendor SDK) that supports it — from a curated, offline index
    (BLE / Thread / Zigbee / Matter / Wi-Fi / LTE-M / NB-IoT / LoRa / GNSS
    across Nordic, Silicon Labs, Espressif, u-blox, ST, Semtech).

    AND semantics across the given criteria; matches rank Zephyr-supported
    first. Protocol/ecosystem tokens normalize (``"Wi-Fi"``==``"wifi"``,
    ``"LTE-M"``==``"ltem"``). Each match carries ``orderable_mpns`` (dev-kit
    codes + modules) you can hand to ``find_parts_all`` for live price/stock,
    the underlying ``silicon`` (feed to ``generate_part``), and its
    ``ecosystems.zephyr_board``.

    Args:
      protocol: e.g. ``"BLE"``, ``"Thread"``, ``"Wi-Fi"``, ``"LTE-M"``, ``"LoRa"``.
      ecosystem: firmware stack, e.g. ``"zephyr"`` (requires a board target),
        ``"ESP-IDF"``, ``"nRF Connect SDK"``, ``"STM32Cube"``.
      vendor / band / silicon: optional narrowing.
      limit: max matches (default 10).

    Returns ``{"ok", "count", "query", "matches", "provenance"}``. **Provenance
    matters:** board targets + kit codes drift across SDK releases — verify a
    match against the current SDK before committing.
    """
    from silkrein.parts.footprints.wireless_index import find_wireless_module as _fwm
    return _fwm(protocol=protocol, ecosystem=ecosystem, vendor=vendor,
                band=band, silicon=silicon, limit=limit)


@mcp.tool()
def suggest_dev_kit(part: str) -> dict:
    """Given a silicon name, pre-certified module, or MPN, return the dev
    kit(s) to order + the firmware ecosystem for the matching parts.

    ``suggest_dev_kit("nRF52840")`` → the Nordic DK (+ any module built on the
    same silicon); ``suggest_dev_kit("ESP32-C6-WROOM-1")`` → the C6 DevKit.
    Each match carries ``dev_kits``, ``ecosystems``, and ``orderable_mpns``
    (ready for ``find_parts_all``). Same offline index + provenance caveat as
    ``find_wireless_module``.
    """
    from silkrein.parts.footprints.wireless_index import suggest_dev_kit as _sdk
    return _sdk(part)


@mcp.tool()
def find_antennas(
    band: str | None = None,
    frequency_mhz: float | None = None,
    antenna_type: str | None = None,
    manufacturer: str | None = None,
    mpn: str | None = None,
    max_length_mm: float | None = None,
    max_clearance_area_mm2: float | None = None,
    verified_only: bool = False,
    limit: int = 10,
) -> dict:
    """Find chip / ceramic / flex antennas in the curated, datasheet-sourced
    catalog (lane A1 of SR-584) — identification only, not on-board RF.

    A chip antenna is the one part whose datasheet layout section IS the
    specification: the vendor's copper-free rectangle and the ground plane it
    was characterised on decide whether the part works at all. Each match
    therefore carries ``ground_clearance_mm`` (``length_mm`` parallel to the
    antenna body, ``width_mm`` perpendicular, ``all_layers`` when the vendor
    states it), ``evb.board_mm`` (the plane every gain/efficiency number was
    measured on — they do NOT transfer to another board), ``matching`` (EVB
    starting values; every vendor says re-tune), ``package_mm``, ``bands[]``
    with per-band gain / efficiency / return loss, ``datasheet.url``, known
    ``supplier_ids`` (LCSC etc., never invented), and per-entry ``source`` /
    ``verified`` / ``verified_on`` provenance. Unknown values are ``null``.

    AND semantics across the given criteria; ranking is verified first, then
    smallest known keepout area, then id.

    Args:
      band: frequency token (``"2.4GHz"``, ``"915"``, ``"1575MHz"``), service
        name (``"ble"``, ``"wifi"``, ``"gnss"``, ``"lora"``), ``"sub-ghz"``, or
        a band-name substring. Frequency tokens test containment in the
        entry's band range.
      frequency_mhz: exact containment test, combinable with ``band``.
      antenna_type: ``"chip"`` (aliases ``ceramic`` / ``ltcc``) or ``"fpc"``
        (``flex``: cable-fed dipoles with no host keepout).
      manufacturer / mpn: case-insensitive substring; ``mpn`` also matches
        legacy and superseded part numbers (``"AH316M245001-T"`` finds its
        Taiyo Yuden successor).
      max_length_mm: package length ceiling.
      max_clearance_area_mm2: ceiling on the vendor keepout area. Entries whose
        clearance is unknown are excluded — the catalog cannot say they fit.
      verified_only: drop entries whose values were not transcribed from a
        fetched vendor document.
      limit: max matches (default 10).

    Returns ``{"ok", "count", "query", "matches", "catalog_size",
    "provenance"}``; each match adds ``matched_bands`` and
    ``clearance_area_mm2``. **Provenance matters:** part numbers and
    recommended layouts drift between datasheet revisions — re-verify against
    ``datasheet.url`` before committing a layout.
    """
    from silkrein.parts.footprints.antenna_catalog import find_antennas as _fa
    return _fa(band=band, frequency_mhz=frequency_mhz, antenna_type=antenna_type,
               manufacturer=manufacturer, mpn=mpn, max_length_mm=max_length_mm,
               max_clearance_area_mm2=max_clearance_area_mm2,
               verified_only=verified_only, limit=limit)


@mcp.tool()
def triage_parts(
    spec: dict,
    candidates: Optional[list] = None,
    limit: int = 20,
    source: str = "digikey",
    ranking: str = "lexicographic",
    weights: dict | None = None,
    alternates_for: dict | None = None,
    electrical_characteristics_dir: str | None = None,
    part_thermal: dict | None = None,
    curves_dir: str | None = None,
) -> dict:
    """Triage parts against a spec → meets/marginal/fails + ranking.

    ``spec``::

        {"part_class": "ldo",
         "constraints": [{"field": "dropout_voltage", "op": "<=",
          "value": 300, "unit": "mV"}],
         "package_ceiling": "SOT-23-5",
         "priorities": ["price", "dropout_voltage"],
         "build": {"boards": 500, "qty_per_board": 2},
         "operating_point": {"load_current": {"value": 300, "unit": "mA"}}}

    Ops: ==, <=, >=, range ([lo, hi]), enum (list), with ``unit``;
    ``supply_voltage_v`` is a span: only == (runs at) / range (covers).
    *Marginal*: in the band (10%; 0 for voltage, size) or missing.
    Unknown fields: ``vocabulary``, ``unrecognised_parameters``.

    ``operating_point``: a value given elsewhere is *marginal*. Also supply |
    input_voltage, output_voltage, frequency, ambient, input_common_mode,
    gate_voltage: ``value`` (+ ``tolerance_pct``) or ``min``, ``max``.

    ``build`` (+ attrition_pct): price and stock at that count, else ONE.
    Mixed currencies: ``currency`` {base, rates}.

    ``candidates``: listings, else a search at ``source`` digikey | mouser.

    ``part_class``: ldo, buck, boost, buck_boost, power_module, load_switch,
    voltage_reference, opamp, comparator, adc, mosfet, mlcc, resistor,
    inductor, mcu, wireless_soc, wifi_module, cellular_module.
    ``availability``: min_stock, lifecycle (active | active_or_nrnd),
    max_unit_price, max_moq.

    ``ranking``: lexicographic, weighted (``weights`` {field: w}), pareto.
    ``selection_ok``: ``best`` meets all. ``alternates_for``: find_alternates.
    ``electrical_characteristics_dir``: datasheet tables; ``curves_dir``: plots.

    Size: height_mm, area_mm2.
    Heat: power_loss, junction_temperature, junction_margin (±25%).
    Spec ``board``: area, layers, outer_copper, inner_copper, vias {count,
    drill}. ``part_thermal`` {mpn: {footprint | exposed_pad, datasheet_pdf,
    package | theta_jc_bottom, junction_max, efficiency}}.
    """
    from silkrein.authoring.authoring.part_thermal import BOARD_SOLVER, resolve_part_thermal
    from silkrein.parts.footprints.triage import triage_parts as _triage_parts

    try:
        part_thermal = resolve_part_thermal(part_thermal)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    return _triage_parts(spec, candidates, limit=limit, source=source,
                         ranking=ranking, weights=weights,
                         alternates_for=alternates_for,
                         electrical_characteristics=electrical_characteristics_dir,
                         part_thermal=part_thermal, board_solver=BOARD_SOLVER,
                         curves=curves_dir)


@mcp.tool()
def find_alternates(
    original: dict,
    candidates: list,
    part_class: str | None = None,
    requirement: dict | None = None,
    key_parameters: list | None = None,
) -> dict:
    """Second-source search: classify candidates as replacements for a chosen
    part without a board change (#461). Offline — fetch candidates with
    ``find_parts_all`` / ``triage_parts`` (``alternates_for=`` runs this on
    its own search).

    ``original`` and each candidate are part records: PartListing-shaped
    dicts (``mpn``, ``parameters``, ``source``, ``quantity_available``) plus,
    where known, ``footprint`` (KiCad footprint id), ``package``, ``pins``
    (``[{number, name, function}]`` — an extracted pinout — or
    ``{number: name}``) and ``pins_source``.

    Each candidate gets a ``class``:

    * ``drop_in`` — same footprint, every pin's function matches, every key
      parameter meets the original's;
    * ``footprint_compatible`` — same land pattern, pin(s) differ (named in
      ``pins.differences``);
    * ``functional`` — same class and parameters, another package;
    * ``no`` — a parameter fails or the class differs (``reason``);
    * ``unknown`` — a deciding fact is missing; ``possible`` lists what the
      known facts still allow. A missing pin map is ``unknown``, never a
      match.

    Pins are compared by function: another spelling of a pin
    (``VSS``/``V-``) matches and is listed in ``pins.names_differ``; a
    name the pin-function table cannot place is ``unknown``
    (``pins.unknown``).

    Parameters: with ``requirement`` (a ``triage_parts`` spec) its
    constraints decide, but on the same footprint a regulator that needs
    another feedback network fails; otherwise each class field the original
    publishes is required in its own direction (ratings >=, losses <=,
    nominal ==), or only ``key_parameters``. ``part_class`` is a
    ``triage_parts`` class (else ``original["part_class"]``).

    Returns ``ok``, ``counts`` per class, ``alternates`` (best class first,
    in-stock first) each with ``footprint``/``pins``/``parameters`` axes and
    ``provenance`` (record, distributor or extracted pinout per fact).
    """
    from silkrein.parts.footprints.alternates import (
        find_alternates as _find_alternates,
    )

    return _find_alternates(original, candidates, part_class=part_class,
                            requirement=requirement,
                            key_parameters=key_parameters)


@mcp.tool()
def annotate_lcsc_part_numbers(circuit: dict, jlc_catalog: bool = False) -> dict:
    """Stamp resolved LCSC part numbers onto a circuit spec's parts.

    For each part with an ``mpn``/``MPN`` property/``value``, resolves the
    LCSC ID and writes it to ``properties["LCSC"]`` — the symbol field the
    ``jlcpcb`` BOM variant of ``export_fab_package`` exports. Returns
    ``{"circuit": <annotated copy>, "report": {resolved/unresolved/skipped}}``;
    rebuild with ``build_project`` afterwards so the field lands in the
    schematic.

    ``jlc_catalog=True`` (opt-in: extra network hit) additionally looks up
    every stamped C-code in the JLCPCB assembly catalog and adds
    ``report["jlc_catalog"]`` — per-part basic/extended flag + assembly
    stock and a summary with extended-feeder-fee exposure.
    """
    annotated, report = _annotate_lcsc_part_numbers(
        circuit, jlc_catalog=jlc_catalog,
    )
    return {"ok": "error" not in report, "circuit": annotated, "report": report}


@mcp.tool()
def download_jlc_parts_snapshot(dest: Optional[str] = None) -> dict:
    """Download the offline JLCPCB parts-catalog snapshot (EXPLICIT opt-in;
    hundreds of MB).

    Fetches Bouni/kicad-jlcpcb-tools' daily-rebuilt ``parts-fts5.db``
    (chunked zip volumes on GitHub Pages), reassembles it, and lands the
    SQLite DB at ``dest`` (default: the kicad_mcp cache dir). Once on disk
    it serves as the automatic fallback for ``jlc_catalog=True`` lookups
    whenever the live JLCPCB endpoint is unreachable. Re-run to refresh
    (the snapshot is rebuilt daily upstream).
    """
    from silkrein.parts.footprints.jlc_catalog import download_jlc_snapshot

    return download_jlc_snapshot(Path(dest) if dest else None)


def _rate_wait(backend) -> dict:
    """``{"rate_limit_waited_s": s}`` when the key's per-minute ceiling held a
    call back, else nothing (#255)."""
    waited = getattr(backend, "rate_limit_waited_s", 0.0)
    return {"rate_limit_waited_s": round(waited, 1)} if waited else {}


@mcp.tool()
def find_parts_mouser(
    keywords: str,
    limit: int = 10,
    manufacturer: Optional[str] = None,
    in_stock_only: bool = False,
) -> dict:
    """Search Mouser for parts by keyword/MPN — selection & identification,
    DISPLAY-ONLY. Returns price, stock, lifecycle status, datasheet, and
    parametric specs for each match so an agent can *choose* a part before
    committing to ``generate_part``.

    Mouser's Search API serves no CAD/footprint data, so this tool never fetches
    footprints — use ``generate_part`` for CAD (LCSC EasyEDA / Ultra Librarian /
    deterministic generators).

    **ToS NOTICE** (https://www.mouser.com/apiterms/, archived at
    ``design/mouser_search_api_tos_2013-03-11.txt``): Mouser Data is licensed for
    *display only*. §4 forbids caching/recording/storing any of it — do NOT
    persist these results (don't write the price/stock into a saved spec, a file,
    or a provenance sidecar; this is also why ``resolve_circuit_mpns`` refuses
    the Mouser backend). Re-query live when you need fresh data. Each listing is
    attributed to Mouser; its links must not be obscured (§5). Calls are limited
    per key (default 30/min, 1000/day, §6).

    Requires ``MOUSER_API_KEY`` (free Search API key from
    https://www.mouser.com/api-hub/; loaded via the ``mouser-key`` shell helper).

    Args:
      keywords: MPN or free-text (e.g. ``"GRM188R71C104KA01D"``, ``"0.1uF 0603 X7R"``).
      limit: max listings to return (1-50; Mouser caps keyword search at 50).
      manufacturer: optional — floats matching-manufacturer hits to the top
        (alias-aware). Non-matches are kept so alternatives stay visible.
      in_stock_only: when True, applies Mouser's server-side ``InStock`` filter
        (so the 50-record cap isn't spent on out-of-stock parts) and drops any
        zero/unknown-stock stragglers client-side.

    Returns a dict with ``ok``, ``count``, ``total`` (Mouser's full match
    count), ``display_only`` (always True), ``attribution``, ``listings`` (each:
    source, attribution, mpn, mouser_pn, manufacturer, description, unit_price,
    currency, price_breaks, quantity_available, availability, product_status,
    datasheet_url, product_url, category, rohs_status, alternate_mpns,
    parameters), and on failure ``error`` + ``reason`` (plus
    ``rate_limited: True`` at the daily ceiling). Past 30 calls a minute
    it waits for a slot (``rate_limit_waited_s``).
    """
    from silkrein.parts.footprints.mouser import ATTRIBUTION, MouserBackend

    backend = MouserBackend()
    avail, reason = backend.available()
    if not avail:
        return {"ok": False, "count": 0, "listings": [], "error": reason,
                "reason": reason}

    listings, meta = backend.search_parts(
        keywords, limit=limit, manufacturer=manufacturer,
        search_options="InStock" if in_stock_only else None,
    )
    if meta.get("error"):
        return {"ok": False, "count": 0, "listings": [],
                "error": meta["error"],
                "rate_limited": bool(meta.get("rate_limited")),
                "reason": f"Mouser search for {keywords!r} failed: {meta['error']}"}

    if in_stock_only:
        listings = [l for l in listings if (l.quantity_available or 0) > 0]

    return {
        "ok": True,
        "count": len(listings),
        "total": meta.get("total"),
        "display_only": True,        # ToS §4: do not persist these results
        "attribution": ATTRIBUTION,  # ToS §5: conspicuous source attribution
        "listings": [l.to_dict() for l in listings],
        **_rate_wait(backend),
    }


@mcp.tool()
def lookup_parts_mouser(
    mpns: list[str],
    exact: bool = True,
    customs_paid: bool = False,
) -> dict:
    """Exact part-number lookup on Mouser — DISPLAY-ONLY. The precise complement
    to ``find_parts_mouser``: resolve *known* MPNs to live price/stock/lifecycle.

    Batches up to 10 part numbers per API call (``ceil(N/10)`` calls for N MPNs),
    so it's the cheap way to price a known set against the rate ceiling. Each PN
    must be 3–40 chars; out-of-range ones are skipped (reported in ``skipped``).

    **ToS NOTICE** (§4): display-only — do NOT persist the returned price/stock
    (no saved spec / file / sidecar). Re-query live. Attributed to Mouser (§5);
    rate-limited (§6).

    Requires ``MOUSER_API_KEY``.

    Args:
      mpns: list of manufacturer/Mouser part numbers (e.g. ``["LM358", "GRM188R71C104KA01D"]``).
      exact: when True (default) use Mouser's ``Exact`` match option.
      customs_paid: when True, request duty/customs-inclusive pricing.

    Returns ``ok``, ``count``, ``requested``, ``calls``, ``skipped``,
    ``display_only`` (True), ``attribution``, ``listings`` (same per-listing
    shape as ``find_parts_mouser``), and on failure ``error``/``errors``.
    """
    from silkrein.parts.footprints.mouser import ATTRIBUTION, MouserBackend

    backend = MouserBackend()
    avail, reason = backend.available()
    if not avail:
        return {"ok": False, "count": 0, "listings": [], "error": reason,
                "reason": reason}

    listings, meta = backend.search_part_numbers(
        mpns, exact=exact, customs_paid=customs_paid,
    )
    if meta.get("error"):
        return {"ok": False, "count": 0, "listings": [],
                "error": meta["error"],
                "rate_limited": bool(meta.get("rate_limited")),
                "reason": f"Mouser part-number lookup failed: {meta['error']}"}

    return {
        "ok": True,
        "count": len(listings),
        "requested": meta.get("requested"),
        "calls": meta.get("calls"),
        "skipped": meta.get("skipped", []),
        "errors": meta.get("errors", []),
        "display_only": True,
        "attribution": ATTRIBUTION,
        "listings": [l.to_dict() for l in listings],
        **_rate_wait(backend),
    }


@mcp.tool()
def price_bom_mouser(
    lines: list[dict],
    build_qty: int = 1,
    customs_paid: bool = False,
    currency: dict | None = None,
) -> dict:
    """Live BOM sourcing rollup against Mouser — DISPLAY-ONLY.

    Given BOM lines (each ``{"mpn": str, "qty": int, "ref"/"refs": ...}``;
    ``qty`` is per-board, default 1), batch-look-up every part and price one
    order per MPN: the cheapest listing whose stock covers the build, minimum
    order included. Lookups are batched ≤10/call.

    **ToS NOTICE** (§4): the report carries live Mouser price/stock and is
    DISPLAY-ONLY — do NOT write it into a saved spec, a file, or the fab
    package; re-query when you need fresh numbers. (This is the compliant way to
    cost a BOM; ``resolve_circuit_mpns`` deliberately refuses the Mouser backend
    because it persists.) Attributed to Mouser (§5); rate-limited (§6).

    Requires ``MOUSER_API_KEY``.

    Args:
      lines: BOM lines with ``mpn`` and optional per-board ``qty`` + ``ref``/``refs``.
      build_qty: number of boards to build (multiplies each line's qty). Default 1.
      customs_paid: when True, request duty/customs-inclusive pricing.
      currency: ``{"base": "USD", "rates": {"JPY": <USD per JPY>}}``. Without
        it, prices in several currencies are not added up: ``total_cost`` is
        None and ``totals_by_currency`` has the sums.

    Returns ``ok`` (all found, priced, in stock, no errors), ``display_only``
    (True), ``attribution``, ``build_qty``, ``total_cost`` (money spent,
    leftover included), ``currency``, ``totals_by_currency``, ``lines`` (each:
    ``total_qty`` needed, ``buy_qty``, ``moq``, ``stock``, ``leftover_qty``,
    ``leftover_cost``, ``unit_price`` at the order, ``extended_price``,
    lifecycle, lead time, alternates), ``not_found``, ``out_of_stock``,
    ``unpriced``, ``calls``, ``errors``.
    """
    from silkrein.parts.authoring.mouser_sourcing import price_bom_mouser as _price_bom
    from silkrein.parts.footprints.mouser import MouserBackend
    backend = MouserBackend()
    avail, reason = backend.available()
    if not avail:
        return {"ok": False, "display_only": True, "lines": [],
                "error": reason, "reason": reason}

    try:
        report = _price_bom(
            lines, search_fn=backend.search_part_numbers,
            build_qty=build_qty, customs_paid=customs_paid, currency=currency,
        )
    except ValueError as exc:          # an ill-formed currency block
        return {"ok": False, "display_only": True, "lines": [],
                "error": str(exc), "reason": str(exc)}
    return {**report.to_dict(), **_rate_wait(backend)}


# --- bare-board fab quoting (epic SR-266) -------------------------------------


@mcp.tool()
def generate_part_from_mouser(
    mpn: str,
    out_dir: Optional[str] = None,
    library_dir: Optional[str] = None,
) -> dict:
    """Validate an MPN on Mouser, then generate its KiCad part (datasheet bridge).

    One call that (1) confirms the MPN is a real, orderable Mouser part and reads
    its verified manufacturer + datasheet URL + package + live stock, then (2)
    runs ``generate_part`` with that verified manufacturer to produce the
    ``.kicad_mod`` / ``.kicad_sym`` (CAD comes from LCSC/UL/generators, NOT from
    Mouser — Mouser serves no CAD). Saves a round of guessing the manufacturer
    and avoids generating a part that isn't actually buyable.

    **ToS NOTICE** (§4): the Mouser-sourced fields (price/stock/datasheet URL)
    are returned for display only — do NOT persist them. The generated CAD is
    yours; the Mouser metadata is not.

    Requires ``MOUSER_API_KEY`` (for the lookup) plus the usual generate_part
    sources.

    Args:
      mpn: the manufacturer part number to validate + generate.
      out_dir: where to write the generated part (passed to generate_part).
      library_dir: optional shared library dir (passed to generate_part).

    Returns ``ok``, ``mouser`` (display-only: manufacturer, datasheet_url,
    package, unit_price, stock, lifecycle, product_url, attribution), and
    ``generate_part`` (the GeneratePartResult dict). On a Mouser miss, returns
    ``ok=False`` with ``reason`` and does NOT run generation.
    """
    from silkrein.parts.footprints.mouser import ATTRIBUTION, MouserBackend

    backend = MouserBackend()
    avail, reason = backend.available()
    if not avail:
        return {"ok": False, "error": reason, "reason": reason}

    listings, meta = backend.search_part_numbers([mpn], exact=True)
    if meta.get("error"):
        return {"ok": False, "error": meta["error"],
                "rate_limited": bool(meta.get("rate_limited")),
                "reason": f"Mouser lookup for {mpn!r} failed: {meta['error']}"}
    # Prefer an exact MPN match; fall back to the first returned listing.
    match = next(
        (l for l in listings if (l.mpn or "").strip().lower() == mpn.strip().lower()),
        listings[0] if listings else None,
    )
    if match is None:
        return {"ok": False,
                "reason": f"no Mouser part found for {mpn!r}; not generating"}

    def _pkg(listing) -> Optional[str]:
        for k in ("Package / Case", "Supplier Device Package", "Package", "Case"):
            v = listing.parameters.get(k)
            if v:
                return v
        return None

    mouser_view = {
        "source": "mouser",
        "attribution": ATTRIBUTION,
        "mpn": match.mpn,
        "manufacturer": match.manufacturer,
        "datasheet_url": match.datasheet_url,
        "package": _pkg(match),
        "unit_price": match.unit_price,
        "currency": match.currency,
        "stock": match.quantity_available,
        "lifecycle": match.product_status,
        "product_url": match.product_url,
    }

    from silkrein.parts.extraction.generate_part import generate_part
    gp = generate_part(
        match.mpn,
        manufacturer=match.manufacturer or None,
        out_dir=out_dir,
        library_dir=library_dir,
    )
    gp_dict = gp.to_dict() if hasattr(gp, "to_dict") else {"result": str(gp)}
    return {"ok": bool(getattr(gp, "ok", False)),
            "mouser": mouser_view,        # display-only (ToS §4)
            "generate_part": gp_dict, **_rate_wait(backend)}


@mcp.tool()
def resolve_circuit_mpns(
    circuit: dict,
    resolve_passives: bool = True,
    search_limit: int = 10,
    keep_digikey_numbers: bool = False,
) -> dict:
    """Resolve a generic extracted circuit's parts to real buyable MPNs (Phase 11c).

    Bridges Phase 11a/11b (which emit GENERIC parts — passives are class+value,
    e.g. ``"capacitor" / "10uF"``) to concrete manufacturer part numbers with
    stock, price, and the real package, so the agent can actually order a board.

    ``circuit`` is the Phase 11 ``to_spec_dict()`` / ground-truth shape:
    ``{"parts": [{"ref", "type", "value", ...}],
    "design_dependent_values": [refs]}``. The primary IC is searched by its
    part number; passives by value + class (+ package when present). The best
    candidate is deterministic: in-stock > Active lifecycle > preferred
    manufacturer > lowest unit price, MPN as the stable tie-break.

    DESIGN-DEPENDENT parts (feedback dividers, current-program resistors named
    in ``design_dependent_values``) are NOT resolved — their value isn't fixed
    until the user picks a target rail — they're reported for the user to fill
    in. Search misses leave the part generic and are reported; nothing breaks.
    This SELECTS a part (MPN + specs); fetching its footprint/symbol is a
    separate step (``generate_part`` / ``fetch_footprint``).

    Requires ``DIGIKEY_CLIENT_ID`` + ``DIGIKEY_CLIENT_SECRET``. Costs one
    search call per resolvable part against the 1k/day quota.

    Returns ``{ok, annotated_circuit, report}``: ``annotated_circuit`` is the
    input with ``mpn``/``manufacturer``/``unit_price``/``stock``/``package``/
    ``datasheet_url`` added per resolved part; ``report`` has the picks with
    DigiKey's own part numbers, the unresolved list, the skipped
    design-dependent refs, and the total unit BOM cost.

    ``keep_digikey_numbers=True`` also puts DigiKey's numbers in the circuit
    (``distributor_pns``), from where ``build_project`` writes them to the
    symbols and the DigiKey BOM. Ask the user first: DigiKey's API agreement
    forbids passing its data to third parties, so such a project must not be
    shared or published with the numbers in it.
    """
    from silkrein.parts.authoring.mpn_resolver import resolve_circuit_mpns as _resolve
    from silkrein.parts.footprints.digikey import DigiKeyBackend

    backend = DigiKeyBackend()
    avail, reason = backend.available()
    if not avail:
        return {"ok": False, "error": reason, "reason": reason}

    annotated, report = _resolve(
        circuit, search_fn=backend.search_parts,
        resolve_passives=resolve_passives, search_limit=search_limit,
        keep_digikey_numbers=keep_digikey_numbers)
    return {
        "ok": report.ok,
        "annotated_circuit": annotated,
        "report": report.to_dict(),
    }


@mcp.tool()
def resolve_circuit_footprints(
    circuit: dict,
    pretty_dir: str,
    backend: str = "lcsc",
    validate: bool = True,
) -> dict:
    """Resolve a 11c-annotated circuit's parts to REAL footprints (Phase 11d).

    Phase 11c selects concrete MPNs but the emitted board still carries GENERIC
    catalog land patterns. This fetches each MPN-carrying part's real
    ``.kicad_mod`` (LCSC by default — the free, no-key CAD source), adapts it
    into the PCB emitter's footprint catalog, and rewrites that part's
    ``footprint`` to the owned-library key. A downstream
    ``build_project(annotated_circuit-derived spec, strict_footprints=True)``
    then emits the real lands (the entries are registered for this process).

    ``circuit`` is the 11c ``annotated_circuit`` shape (parts carrying ``mpn``/
    ``manufacturer``/``package``). ``pretty_dir`` is the user-owned ``.pretty``
    library the fetched footprints + provenance land in. Parts with no MPN
    (design-dependent / unresolved), a fetch miss, a thru-hole footprint (the
    emitter is SMD-only in V1), or a validation failure FALL BACK to the
    generic catalog and are reported per part — never a silent substitution.

    LCSC needs no API key. Costs one CAD fetch per resolvable part. Returns
    ``{ok, annotated_circuit, report}``: ``annotated_circuit`` has resolved
    parts' ``footprint`` rewritten to owned keys; ``report`` lists the resolved
    land patterns (key, real name, pad count, .pretty path) and every fallback
    with its reason.
    """
    from silkrein.parts.authoring.footprint_resolver import resolve_circuit_footprints as _resolve

    annotated, report = _resolve(
        circuit, pretty_dir, backend=backend, validate=validate)
    return {
        "ok": report.ok,
        "annotated_circuit": annotated,
        "report": report.to_dict(),
    }


@mcp.tool()
def describe_part(
    part_number: str,
    library_dir: Optional[str] = None,
    out_dir: Optional[str] = None,
    manufacturer: Optional[str] = None,
) -> dict:
    """Return everything we know about ``part_number`` — no API calls, no
    network, no file writes. Read-only introspection across the
    generate_part artifact graph.

    Useful before invoking ``generate_part`` to avoid paying for an
    extraction that's already cached, or to audit which source tier last
    produced a part and what state its files are in.

    Sections in the returned dict:

      * ``checkpoint`` — tier-1 cache hit? Surfaces the extraction
        summary (package family, pin count, ball_grid present, whether a
        pinout-pass result is stored).
      * ``local_pdf`` — tier-2 datasheet on disk?
      * ``generated_output`` — has ``generate_part`` previously written
        .kicad_mod + .kicad_sym for this slug? Includes a structural
        ``validator_summary`` (pad count, error / warning counts) so the
        agent can spot broken outputs from earlier sessions.
      * ``library_entry`` — is the part registered in the shared HTTP
        library at ``library_dir``? Reports unavailable when
        ``library_dir`` isn't passed.
      * ``next_tier`` — given what's cached, which tier would
        ``generate_part`` hit and what would it cost (USD estimate)?

    Each section carries ``available: bool`` plus tier-specific fields.
    When False, ``reason`` explains why so the agent doesn't have to
    infer from a bare null.
    """
    from silkrein.parts.extraction import describe_part as _describe_part
    return _describe_part(
        part_number,
        library_dir=library_dir,
        out_dir=out_dir,
        manufacturer=manufacturer,
    )


@mcp.tool()
def list_corpus_parts(
    tier: Optional[str] = None,
    with_pdf_only: bool = False,
    with_checkpoint_only: bool = False,
) -> dict:
    """List every part in the Phase 10b corpus with metadata + cache status.

    Pairs with ``describe_part``: that tool drills into one named part;
    this surveys the catalog. Returns slug + part_number + tier +
    package_family + pin_count + edge_case_tags + boolean flags
    (``has_datasheet_pdf``, ``has_checkpoint``, ``has_ultralibrarian``).

    Filters: ``tier`` (string match on Part.tier),
    ``with_pdf_only`` / ``with_checkpoint_only`` (boolean gates). All
    return zero or more parts; never raises on a missing corpus —
    returns ``ok=False`` with a reason instead.
    """
    from silkrein.parts.extraction import list_corpus_parts as _list
    return _list(
        tier=tier, with_pdf_only=with_pdf_only,
        with_checkpoint_only=with_checkpoint_only,
    )


@mcp.tool()
def render_part(
    part_number: str,
    out_dir: Optional[str] = None,
    library_dir: Optional[str] = None,
    review_dir: Optional[str] = None,
) -> dict:
    """Render a previously-generated part as symbol + footprint SVGs +
    side-by-side HTML for visual review.

    Locates the ``.kicad_mod`` + ``.kicad_sym`` files via the same logic
    as ``describe_part`` (per-slug ``out_dir``, then ``library_dir``
    catalog by MPN), then exports both via ``kicad-cli`` and writes a
    review HTML page bundling them.

    Useful after ``generate_part`` to spot extraction errors visually
    (wrong pin layout, missing pads, weird body sizes) without opening
    KiCad. Degrades gracefully — when only one side is available the
    HTML viewer renders that side and notes the other as missing.

    Returns ``{ok, review_html, symbol_svg, footprint_svg, warnings}``.
    Returns ``ok=False`` when neither side renders (missing files OR
    ``kicad-cli`` not installed).
    """
    from silkrein.parts.extraction import render_part as _render
    return _render(
        part_number,
        out_dir=out_dir, library_dir=library_dir, review_dir=review_dir,
    )


@mcp.tool()
def generate_connector(
    family: str,
    pincount: int,
    out_dir: Optional[str] = None,
    pitch_mm: Optional[float] = None,
    rows: Optional[int] = None,
    include_mount_tabs: Optional[bool] = None,
    polarized: bool | None = None,
) -> dict:
    """Generate a complete connector part (``.kicad_mod`` + ``.kicad_sym``)
    parametrically — agent says "I need a 4-pin JST PH" and gets both files.

    Parametric, no datasheet or LLM. Supported families:
      - ``PIN_HEADER`` (THT) / ``PIN_HEADER_SMT`` — 2.54 mm, 1×N or 2×N
      - ``JST_PH`` / ``JST_SH`` / ``JST_GH`` / ``JST_ZH`` — top-entry SMT, the
        land of BnB-PH-SM4-TB / BMnnB-SRSS-TB / BMnnB-GHS-TBT / BnB-ZR-SM4-TF;
        symbol pin MP = solder tabs. ``JST_XH`` — fits no part (warns)
      - ``SCREW_TERMINAL`` — THT, 5.08 mm
      - ``FFC`` / ``FPC`` — SMT; ``pitch_mm`` is required: 0.5, 0.8, 1.0
        or 1.25
      - ``USB_C_16P`` (USB 2.0; ``pincount`` must be 16) / ``USB_C_24P``
        (USB 3.x; 24) — symbol pins A1..B12 + SH

    Optional kwargs (one its family does not take is refused):
      - ``pitch_mm`` — override the pitch; all but USB-C
      - ``rows`` — 1 or 2, pin headers only (default 1); with 2,
        ``pincount`` is the pins PER ROW
      - ``include_mount_tabs`` — JST / FFC / FPC; default True
      - ``polarized`` — pin-1 Fab chamfer + silk mark even at 2 pins
        (default True: a connector's pins are not interchangeable); False
        for a symmetric jumper / shorting header

    Out of scope: USB-Micro / RJ45 / barrel jacks — vendor-specific, use a
    UL/SnapEDA bundle. Use ``generate_part`` for chips.

    Returns ``{ok, family, pincount, kicad_mod_path, kicad_sym_path,
    symbol_name, warnings, error}``. Add the .pretty and .kicad_sym to the
    library tables to use them; ref prefix is ``J``.
    """
    from silkrein.parts.connectors import generate_connector as _generate_connector
    kwargs: dict = {}
    if pitch_mm is not None:
        kwargs["pitch_mm"] = pitch_mm
    if rows is not None:
        kwargs["rows"] = rows
    if include_mount_tabs is not None:
        kwargs["include_mount_tabs"] = include_mount_tabs
    if polarized is not None:
        kwargs["polarized"] = polarized
    result = _generate_connector(family, pincount, out_dir=out_dir, **kwargs)
    return result.to_dict()




@mcp.tool()
def extract_isolation_ratings(
    pdf_path: str,
    part: str | None = None,
    first_page: int | None = None,
    last_page: int | None = None,
) -> dict:
    """SR-753 — read a barrier part's safety / insulation table out of its
    datasheet PDF: certified creepage + clearance, DTI (distance through
    insulation), rated working voltage (VIORM), transient / impulse / surge
    / withstand voltages, CTI, material group, pollution degree, and the
    barrier family (opto / digital isolator / transformer / Y-cap / relay).

    Deterministic: ``pdftotext -layout`` plus a table parser, never a model
    pass. A fabricated creepage distance is indistinguishable downstream
    from a certified one and would be used to justify a mains-adjacent
    layout, so nothing here is inferred — anything the datasheet does not
    state comes back in ``unknown`` as **declared-unknown**, and consumers
    treat that as *unverified*, not *satisfied*.

    Multi-package datasheets (TI prints one value column per package
    variant) come back with per-package ``ratings``; where a part has
    device variants with different ratings, the **lowest** is reported and
    the spread is listed in ``warnings``.

    Returns ``{part, source, barrier_type, packages, entries, ratings,
    unknown, warnings}``; every entry carries the source line it was read
    from. Feed ``ratings`` into ``select_isolation_barrier`` to choose a
    part, or use ``to_barrier_rating`` shape to draft the spec's
    ``isolation_rating`` block (``insulation`` is deliberately left for you
    — no datasheet states a MOOP/MOPP count).
    """
    from silkrein.parts.datasheets.isolation_table import extract_isolation_ratings as _x

    try:
        data = _x(pdf_path, part=part, first_page=first_page,
                  last_page=last_page)
    except (FileNotFoundError, RuntimeError) as exc:
        return {"ok": False, "error": str(exc), "pdf_path": pdf_path}
    out = data.to_dict()
    out["ok"] = bool(data.entries)
    out["candidates"] = [data.to_candidate(package=p)
                         for p in (data.packages or [None])]
    out["barrier_rating_draft"] = {
        (p or "_part"): data.to_barrier_rating(package=p)
        for p in (data.packages or [None])
    }
    return out


@mcp.tool()
def select_isolation_barrier(
    requirement: dict,
    candidates: list,
    limit: int = 20,
    assume_sinusoidal: bool = False,
    priorities: list | None = None,
) -> dict:
    """SR-753 — filter and rank barrier parts by their isolation ratings.

    ``requirement`` is the isolation floor, e.g.::

        {"insulation": "2xMOPP", "working_voltage_v": 250,
         "working_voltage_basis": "vrms", "min_creepage_mm": 8,
         "allowed_types": ["optocoupler", "digital_isolator"]}

    ``candidates`` are the dicts ``extract_isolation_ratings`` returns
    under ``candidates`` (or any dict with the same keys).

    **No silent fallback.** ``ranked``/``best`` are built from the
    ``qualified`` bucket alone. A candidate missing a stated value for a
    constrained field lands in ``unverified`` — that is not a pass, and it
    is never promoted. When nothing qualifies, ``ok`` is False and
    ``reason`` names what stopped each near-miss.

    Vrms and Vpk are not interchangeable: datasheets rate working voltage
    as VIORM (repetitive **peak**) while equipment standards state Vrms.
    A cross-basis comparison is ``unverified`` unless you pass
    ``assume_sinusoidal=True``, which applies sqrt(2) and says so in the
    check text.

    Returns ``{ok, requirement, constrained_fields, counts, ranked, best,
    qualified, unverified, failed, unrated, reason}``.
    """
    from silkrein.parts.footprints.isolation_parts import select_barrier_parts

    try:
        return select_barrier_parts(
            requirement, list(candidates or []), limit=limit,
            assume_sinusoidal=assume_sinusoidal,
            priorities=[str(p) for p in priorities] if priorities else None,
        )
    except (TypeError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}

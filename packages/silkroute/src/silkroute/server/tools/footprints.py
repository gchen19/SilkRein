"""MCP tools — footprints.

Split out of ``server.py`` in SR-604; the bodies moved verbatim. Importing this
module REGISTERS its tools on the shared ``mcp`` instance.
"""
from __future__ import annotations

from typing import Optional

from silkroute.parts.footprints import save_current_format
from silkroute.server.mcp_app import (
    _bga,
    _check_mount_agreement,
    _dip,
    _fetch_footprint,
    _qfn,
    _registered_backends,
    _soic,
    _twopad,
    mcp,
)


@mcp.tool()
def generate_footprint_twopad(
    name: str,
    body_length_mm: float,
    body_width_mm: float,
    pad_length_mm: float,
    pad_width_mm: float,
    pad_pitch_mm: float,
    out_dir: str,
    description: str = "",
    tags: str = "",
) -> dict:
    """Two-terminal SMT passive (0402/0603/0805/1206/etc.) from dimensions."""
    fp = _twopad(
        name=name, body_length_mm=body_length_mm, body_width_mm=body_width_mm,
        pad_length_mm=pad_length_mm, pad_width_mm=pad_width_mm,
        pad_pitch_mm=pad_pitch_mm, description=description, tags=tags,
    )
    out, warnings = save_current_format(fp, out_dir)
    return {"ok": True, "path": str(out), "pad_count": 2, "warnings": warnings}


@mcp.tool()
def generate_footprint_soic(
    name: str,
    pincount: int,
    pitch_mm: float,
    pad_length_mm: float,
    pad_width_mm: float,
    pad_span_mm: float,
    body_length_mm: float,
    body_width_mm: float,
    out_dir: str,
    description: str = "",
    tags: str = "",
) -> dict:
    """Dual-row SMT package (SOIC/SOP/MSOP/SSOP/TSSOP) from dimensions."""
    fp = _soic(
        name=name, pincount=pincount, pitch_mm=pitch_mm,
        pad_length_mm=pad_length_mm, pad_width_mm=pad_width_mm,
        pad_span_mm=pad_span_mm, body_length_mm=body_length_mm,
        body_width_mm=body_width_mm, description=description, tags=tags,
    )
    out, warnings = save_current_format(fp, out_dir)
    return {"ok": True, "path": str(out), "pad_count": pincount, "warnings": warnings}


@mcp.tool()
def generate_footprint_qfn(
    name: str,
    pincount: int,
    pitch_mm: float,
    pad_length_mm: float,
    pad_width_mm: float,
    pad_span_mm: float,
    body_size_mm: float,
    out_dir: str,
    ep_size_mm: float | None = None,
    description: str = "",
    tags: str = "",
) -> dict:
    """Quad flat no-lead (QFN/DFN) from dimensions. Optional exposed thermal pad."""
    fp = _qfn(
        name=name, pincount=pincount, pitch_mm=pitch_mm,
        pad_length_mm=pad_length_mm, pad_width_mm=pad_width_mm,
        pad_span_mm=pad_span_mm, body_size_mm=body_size_mm,
        ep_size_mm=ep_size_mm, description=description, tags=tags,
    )
    out, warnings = save_current_format(fp, out_dir)
    return {
        "ok": True, "path": str(out),
        "pad_count": pincount + (1 if ep_size_mm else 0),
        "warnings": warnings,
    }


@mcp.tool()
def generate_footprint_bga(
    name: str,
    rows: int,
    cols: int,
    pitch_mm: float,
    ball_diameter_mm: float,
    out_dir: str,
    pad_diameter_mm: float | None = None,
    body_length_mm: float | None = None,
    body_width_mm: float | None = None,
    depopulated_balls: list[str] | None = None,
    description: str = "",
    tags: str = "",
) -> dict:
    """Ball grid array (BGA/FBGA/WLCSP) from dimensions, on one regular grid.

    Pads are named by ball, A1 upper-left (top view): rows run down and skip
    I, O, Q, S, X, Z, then AA, AB, ... after Y; columns run right. A stock
    ``Package_BGA:`` id needs no generation; use this for a grid it lacks.

      - ``pad_diameter_mm`` — the land on the board; default
        0.75 * ``ball_diameter_mm``. Pass the datasheet's recommended land.
      - ``depopulated_balls`` — grid positions without a ball (``["A1"]``);
        a label outside the grid is refused.
      - ``body_length_mm`` (X) / ``body_width_mm`` (Y) — default is the ball
        grid + 1 mm, a guess: pass the datasheet's body.

    Not covered: staggered grids, different X / Y pitch, mixed land sizes.
    Returns ``ok: false`` with ``error`` on bad input; else ``resolved`` and
    ``warnings``.
    """
    try:
        fp = _bga(
            name=name, rows=rows, cols=cols, pitch_mm=pitch_mm,
            ball_diameter_mm=ball_diameter_mm, pad_diameter_mm=pad_diameter_mm,
            body_length_mm=body_length_mm, body_width_mm=body_width_mm,
            depopulated_balls=depopulated_balls,
            description=description, tags=tags,
        )
    except ValueError as exc:
        return {"ok": False, "error": str(exc), "path": None, "pad_count": 0}
    out, warnings = save_current_format(fp, out_dir)
    depopulated = {d.strip().upper() for d in depopulated_balls or []}
    pad = pad_diameter_mm if pad_diameter_mm is not None else 0.75 * ball_diameter_mm
    length = body_length_mm if body_length_mm is not None else (cols - 1) * pitch_mm + 1.0
    width = body_width_mm if body_width_mm is not None else (rows - 1) * pitch_mm + 1.0
    if ball_diameter_mm >= pitch_mm:
        warnings.append(f"ball diameter {ball_diameter_mm} mm >= pitch {pitch_mm} mm: "
                        f"adjacent balls would touch")
    if pad > ball_diameter_mm:
        warnings.append(f"pad diameter {pad:g} mm > ball diameter {ball_diameter_mm} mm")
    if length < (cols - 1) * pitch_mm + pad or width < (rows - 1) * pitch_mm + pad:
        warnings.append(f"body {length:g} x {width:g} mm does not cover the pads; "
                        f"check the length (X) / width (Y) order")
    return {
        "ok": True, "path": str(out), "pad_count": rows * cols - len(depopulated),
        "resolved": {
            "pad_diameter_mm": round(pad, 4), "pad_gap_mm": round(pitch_mm - pad, 4),
            "body_length_mm": length, "body_width_mm": width,
            "body_defaulted": body_length_mm is None or body_width_mm is None,
        },
        "warnings": warnings,
    }


@mcp.tool()
def generate_footprint_dip(
    name: str,
    pincount: int,
    out_dir: str,
    pitch_mm: float = 2.54,
    row_spacing_mm: float = 7.62,
    pad_diameter_mm: float = 1.6,
    drill_diameter_mm: float = 0.8,
    body_length_mm: float | None = None,
    body_width_mm: float | None = None,
    description: str = "",
    tags: str = "",
) -> dict:
    """Through-hole dual in-line package (DIP/PDIP/CDIP/SDIP) from dimensions.

    The only **through-hole** parametric generator on the MCP surface — the
    others (``generate_footprint_twopad`` / ``_soic`` / ``_qfn`` / ``_bga``)
    are all SMT. Emits two rows of round ``thru_hole`` pads (pin 1 rectangular, KiCad
    library convention), a F.Fab body outline and an IPC-7351 courtyard.

    Reach for this only when the KiCad catalog lacks the land you need. The
    stock ``Package_DIP`` library already covers industry-standard 0.1" DIPs
    (DIP-6/8/14/16/18/20/24/28/40, narrow ``W7.62mm`` and wide ``W15.24mm``)
    and ``build_project`` resolves those by library-qualified name with no
    generation step; this tool is for non-catalog pitches, row spacings, drill
    sizes, or odd body geometry.

    Parameters (mm unless noted):
      - ``pincount`` — total pins; must be a positive **even** number.
      - ``pitch_mm`` — center-to-center between adjacent pins in one row
        (2.54 = industry standard 0.1").
      - ``row_spacing_mm`` — center-to-center between the two rows (7.62 =
        narrow / "300 mil", 15.24 = wide / "600 mil").
      - ``pad_diameter_mm`` / ``drill_diameter_mm`` — annular land and hole.
        Drill must be strictly smaller than the pad or the call is rejected.
      - ``body_length_mm`` (along the rows) / ``body_width_mm`` (across the
        rows) — F.Fab outline only. When omitted they default to the KiCad
        ``Package_DIP`` convention: length ``= (pincount / 2) * pitch_mm``,
        width ``= row_spacing_mm - 1.27``. Those reproduce the stock DIP-8
        body exactly (10.16 x 6.35); pass datasheet values for anything else.

    Does NOT do: 3D model attachment (see ``attach_3d_model``), symbol
    generation (see ``generate_part``), socket/wave-solder clearance tuning, or
    SIP/ZIP single-row parts (use ``generate_connector`` for pin headers).

    Returns the resolved geometry alongside the path so the caller can verify
    what was actually built without re-parsing the ``.kicad_mod``.
    """
    resolved_length = (
        body_length_mm if body_length_mm is not None
        else (pincount / 2) * pitch_mm
    )
    resolved_width = (
        body_width_mm if body_width_mm is not None
        else row_spacing_mm - 1.27
    )
    try:
        fp = _dip(
            name=name, pincount=pincount, pitch_mm=pitch_mm,
            row_spacing_mm=row_spacing_mm,
            pad_diameter_mm=pad_diameter_mm,
            drill_diameter_mm=drill_diameter_mm,
            body_length_mm=resolved_length, body_width_mm=resolved_width,
            description=description, tags=tags,
        )
    except ValueError as exc:
        return {"ok": False, "error": str(exc), "path": None, "pad_count": 0}
    out, warnings = save_current_format(fp, out_dir)
    return {
        "ok": True,
        "path": str(out),
        "pad_count": pincount,
        "pad_type": "thru_hole",
        "mount": "tht",
        "warnings": warnings,
        "resolved": {
            "pincount": pincount,
            "pitch_mm": pitch_mm,
            "row_spacing_mm": row_spacing_mm,
            "pad_diameter_mm": pad_diameter_mm,
            "drill_diameter_mm": drill_diameter_mm,
            "body_length_mm": resolved_length,
            "body_width_mm": resolved_width,
            "body_defaulted": body_length_mm is None or body_width_mm is None,
        },
    }


@mcp.tool()
def check_mount_agreement(
    spec_or_project: dict | str,
    strict_package: bool = False,
    resolve_missing_packages: bool = True,
) -> dict:
    """Does each part's sourced MPN package agree with its assigned footprint?

    Catches a defect class that has shipped: a through-hole part sourced
    correctly but landed on an SMD footprint (or the reverse). ERC and DRC are
    both blind to it — an SMD land under a DIP-8 is legal geometry, it just
    cannot be assembled. Run it after ``resolve_circuit_mpns`` /
    ``resolve_circuit_footprints``, and any time a prompt specifies a mount
    type ("through-hole build", "all SMD").

    **Catches:** mount-class disagreement (``tht`` vs ``smd``) between the
    MPN's package and the footprint actually assigned — always checked,
    reported as ``severity: "error"``, as is a pin-count mismatch. Under
    ``strict_package=True`` it also reports package-family/size drift
    (``SOIC-8`` vs ``DIP-8``, ``0402`` vs ``0805``) as ``severity: "warning"``;
    that is off by default because KiCad library naming is not normalized.

    **Does NOT catch:** pinout mismatch, pad-size adequacy,
    thermal-pad presence, height/keep-out violations, or a wrong-but-same-mount
    part. It also cannot judge a part with no MPN and no package — those land
    in ``unknown``, never in ``mismatches``. A clean result means "nothing
    contradicts", not "verified correct".

    ``spec_or_project`` is either a circuit-spec dict (raw ``parts`` entries,
    as produced by ``resolve_circuit_mpns`` — ``mpn`` / ``package`` /
    ``footprint``) or a path to a built ``.kicad_pro`` / ``.kicad_sch``, read
    through the netlist so the ``MPN`` property comes along.

    ``resolve_missing_packages=True`` (default) looks up the package for parts
    that carry an MPN but no package, through ``resolve_supply`` — one lookup
    per distinct MPN, cached. That call sits under the
    ``KICAD_MCP_SUPPLY_CASSETTE`` record/replay layer, so it is hermetic under
    a cassette and degrades to ``unknown`` (never an error) with no
    credentials. Set it to ``False`` to keep the check strictly offline.

    Returns counts plus the full ``mismatches`` / ``agreements`` / ``unknown``
    lists; every entry carries the evidence its verdict came from
    (``kicad_mod`` / ``catalog`` / ``mounting_type`` / ``package`` /
    ``name_heuristic``) so a wrong call is diagnosable in place.
    """
    return _check_mount_agreement(
        spec_or_project,
        strict_package=strict_package,
        resolve_missing_packages=resolve_missing_packages,
    )


@mcp.tool()
def fetch_footprint(
    part_number: str,
    pretty_dir: str,
    backend: str | None = None,
    manufacturer: str | None = None,
    timestamp: str | None = None,
    ul_bundle: str | None = None,
) -> dict:
    """Fetch a footprint by part number from a part database into a .pretty library.

    When ``backend`` is omitted, tries the default order (kicad_builtin → lcsc →
    digikey → ultralibrarian) and adopts the first footprint. Results land as
    owned outputs in ``pretty_dir``
    (a ``.pretty`` library) alongside a ``<part>.provenance.json`` sidecar
    recording source + part + timestamp.

    Backends: ``kicad_builtin`` (KiCad's installed libraries, offline; only
    when the part number proves the package), ``lcsc`` (no key — EasyEDA
    community CAD, exact part number only), ``digikey`` / ``ultralibrarian``
    (need DIGIKEY_CLIENT_ID/SECRET; UL bundles via DigiKey's distributor
    integration). ``ul_bundle`` is the path of an Ultra Librarian export (dir or
    .zip) for this part: it is asked first and needs no key or network. (``snapeda`` is
    retired — an unverified stub, no longer registered; see SR-251.)

    ``timestamp`` is recorded verbatim in provenance; omit for a reproducible
    (null-timestamp) sidecar. Returns a structured dict with ``warnings`` and
    every backend attempt's failure reason.
    """
    result = _fetch_footprint(
        part_number, pretty_dir,
        backend=backend, manufacturer=manufacturer, timestamp=timestamp,
        extra={"ul_bundle": ul_bundle} if ul_bundle else None,
    )
    return result.to_dict()


@mcp.tool()
def list_footprint_backends() -> dict:
    """List registered external footprint backends and their availability."""
    from silkroute.core.unrun_check import TOOL_FAILURES, unrun
    from silkroute.parts.footprints.registry import get_backend
    out = []
    for name in _registered_backends():
        try:
            avail, why = get_backend(name).available()
        except Exception as exc:  # noqa: BLE001
            # SR-3354: a missing dependency is "not installed"; anything else is a
            # defect, and the row says so (``reason`` repeats ``detail``).
            why = f"backend construction failed: {exc}"
            out.append(unrun(exc, expected=(ImportError, *TOOL_FAILURES), key="available",
                             limit=None, what=f"footprint backend {name!r}",
                             reason=why, name=name, detail=why))
            continue
        out.append({"name": name, "available": avail, "detail": why})
    return {"backends": out}


@mcp.tool()
def list_passive_packages(fab_profile: Optional[str] = None) -> dict:
    """List the two-pad passive footprint families the emitter can build.

    Returns the machine-readable menu an agent consults before choosing a
    passive package density (e.g. 0402 vs 0201 vs 01005). Each entry carries
    the catalog ``key`` (drop straight into ``PartSpec.footprint``), imperial
    + metric size codes, pad geometry, and nominal occupied ``area_mm2``,
    sorted smallest-first. Smaller packages save board area but demand tighter
    fab/assembly capability — cross-check against your fab profile. See
    issue SR-352.

    Pass ``fab_profile`` (a ``list_fab_profiles`` key) to get the menu and
    the fab floor in one answer: each entry gains ``assembly_ok`` (the
    profile's SMT line can place it; ``null`` = profile makes no claim),
    ``clearance_ok`` (inter-pad gap clears the profile's copper clearance
    floor), and ``manufacturable`` (both). 01005 is not manufacturable under
    any standard profile — the advanced/HDI profiles are issue SR-371.
    """
    from silkroute.core.authoring.board_spec import can_assemble_package, get_fab_profile
    from silkroute.layout.authoring.pcb_writer import supported_passive_packages
    packages = supported_passive_packages()
    result: dict = {"packages": packages, "count": len(packages)}
    if fab_profile is not None:
        profile = get_fab_profile(fab_profile)
        for entry in packages:
            gap = entry.get("min_pad_gap_mm")
            assembly_ok = can_assemble_package(profile, entry["key"])
            clearance_ok = (gap is not None
                            and gap >= profile.min_clearance_mm - 1e-9)
            entry["assembly_ok"] = assembly_ok
            entry["clearance_ok"] = clearance_ok
            entry["manufacturable"] = (
                False if (assembly_ok is False or not clearance_ok)
                else (True if assembly_ok else None))
        result["fab_profile"] = profile.key
    return result


@mcp.tool()
def list_supply_backends() -> dict:
    """List registered part-search (supply) backends: availability + capabilities.

    The search-side analogue of ``list_footprint_backends``. Each entry carries
    ``capabilities`` — ``keyword_search`` vs ``parametric``, ``resolve_only``
    (LCSC), ``display_only`` (ToS: don't persist), ``provides_cad`` — so an
    agent can pick the right source and know how a result may be used.
    """
    from silkroute.parts.footprints.supply import list_supply_backends as _list_supply_backends
    return _list_supply_backends()



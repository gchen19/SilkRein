"""MCP tools — footprints.

Split out of ``server.py`` in SR-604; the bodies moved verbatim. Importing this
module REGISTERS its tools on the shared ``mcp`` instance.
"""
from __future__ import annotations

from typing import Optional

from silkrein.parts.footprints.checked_land import (
    CHIP,
    GULL_WING,
    THROUGH_HOLE,
    NoLead,
    Rows,
    body_pose_warnings,
    no_lead,
    no_lead_sides,
    refuse_bad_dimensions,
    refused,
    save_checked,
)
from silkrein.server.mcp_app import (
    _bga,
    _check_mount_agreement,
    _dip,
    _fetch_footprint,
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
    """Generate a two-terminal SMT passive footprint (0402/0603/0805/1206/etc.) from dimensions.

    Pads 1 (left) and 2 (right) lie on the X axis, ``pad_pitch_mm`` apart centre
    to centre. ``body_length_mm`` and ``pad_length_mm`` run along X, from pad to
    pad; ``body_width_mm`` and ``pad_width_mm`` run along Y.

    Returns ``ok: false`` with ``error`` and writes nothing when a dimension is
    not positive or the pads overlap or touch; else ``warnings``, one of them for
    a body that does not reach the pads or sticks out past them.

    Use the ``path`` returned: a file of that name that SilkRein did not write, or that was
    edited since, is kept, and the footprint is ``<name>_silkrein`` beside it, with a warning.
    """
    try:
        refuse_bad_dimensions(
            body_length_mm=body_length_mm, body_width_mm=body_width_mm,
            pad_length_mm=pad_length_mm, pad_width_mm=pad_width_mm, pad_pitch_mm=pad_pitch_mm)
        fp = _twopad(
            name=name, body_length_mm=body_length_mm, body_width_mm=body_width_mm,
            pad_length_mm=pad_length_mm, pad_width_mm=pad_width_mm,
            pad_pitch_mm=pad_pitch_mm, description=description, tags=tags,
        )
        saved = save_checked(fp, out_dir, body=(body_length_mm, body_width_mm))
    except (ValueError, OSError) as exc:
        return refused(exc)
    if saved.errors:
        return saved.refusal()
    pose = body_pose_warnings(Rows(
        span=pad_pitch_mm, pad_across=pad_length_mm, row_extent=pad_width_mm,
        body_across=body_length_mm, body_along=body_width_mm,
        across="body_length_mm, X", along="body_width_mm, Y"), CHIP)
    return {"ok": True, "path": str(saved.path), "pad_count": 2,
            "warnings": saved.warnings + pose}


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
    """Generate a dual-row SMT footprint (SOIC/SOP/MSOP/SSOP/TSSOP) from dimensions.

    Pin 1 is upper left; pins run down the left row and up the right one. For a
    no-lead DFN / SON use ``generate_footprint_qfn`` with ``sides=2``.

      - ``pad_span_mm`` (X): centre to centre between the two rows.
      - ``pad_length_mm`` (X) / ``pad_width_mm`` (Y): one pad.
      - ``body_length_mm`` (X) is ACROSS the rows and ``body_width_mm`` (Y) ALONG
        them. This is NOT the datasheet's length and width, and is the opposite
        of ``generate_footprint_dip``: for an SOIC-8 of 4.9 x 3.9 mm pass
        ``body_length_mm=3.9, body_width_mm=4.9``.

    Returns ``ok: false`` with ``error`` and writes nothing when a dimension is
    not positive, ``pincount`` is odd, or pads overlap or touch; else
    ``warnings``, one of them for a body that does not sit between the rows.

    Use the ``path`` returned: a file of that name that SilkRein did not write, or that was
    edited since, is kept, and the footprint is ``<name>_silkrein`` beside it, with a warning.
    """
    try:
        refuse_bad_dimensions(
            pitch_mm=pitch_mm, pad_length_mm=pad_length_mm, pad_width_mm=pad_width_mm,
            pad_span_mm=pad_span_mm, body_length_mm=body_length_mm, body_width_mm=body_width_mm)
        fp = _soic(
            name=name, pincount=pincount, pitch_mm=pitch_mm,
            pad_length_mm=pad_length_mm, pad_width_mm=pad_width_mm,
            pad_span_mm=pad_span_mm, body_length_mm=body_length_mm,
            body_width_mm=body_width_mm, description=description, tags=tags,
        )
        saved = save_checked(fp, out_dir, body=(body_length_mm, body_width_mm))
    except (ValueError, OSError) as exc:
        return refused(exc)
    if saved.errors:
        return saved.refusal()
    pose = body_pose_warnings(Rows(
        span=pad_span_mm, pad_across=pad_length_mm,
        row_extent=(pincount // 2 - 1) * pitch_mm + pad_width_mm,
        body_across=body_length_mm, body_along=body_width_mm,
        across="body_length_mm, X", along="body_width_mm, Y"), GULL_WING)
    return {"ok": True, "path": str(saved.path), "pad_count": pincount,
            "warnings": saved.warnings + pose}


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
    sides: int | None = None,
    body_size_y_mm: float | None = None,
    ep_size_y_mm: float | None = None,
    thermal_vias: bool = False,
) -> dict:
    """Generate a no-lead package footprint from dimensions: QFN (four sides) or DFN / SON (two).

    ``sides`` decides, never the pin count: 4 puts pads on all four sides, 2 on
    the left and right only. PASS ``sides=2`` FOR A DFN OR SON. When omitted, the
    package named in ``name``, then ``description``, decides (``DFN-8``,
    ``WSON-6``: 2; ``QFN-16``: 4); with no such name it is 4, with a warning (and
    so has a QFN of 8 pads or fewer, as some have two rows). The result says which
    in ``sides``.

    Pin 1 is upper left, numbering counter-clockwise; the exposed pad is
    ``pincount + 1``. X runs from the left row to the right one, Y down a row.

      - ``pad_span_mm``: centre to centre between opposite rows.
      - ``pad_length_mm`` is across the body edge, ``pad_width_mm`` along it.
      - ``body_size_mm`` / ``ep_size_mm``: X size of body and exposed pad, and Y
        too unless ``body_size_y_mm`` (two-sided only) / ``ep_size_y_mm`` is given.
      - ``thermal_vias``: plated holes in the exposed pad; a warning says when
        they do not fit and were left out.

    Not covered: a quad with unequal sides or a rectangular body. Returns
    ``ok: false`` with ``error`` and writes nothing when a dimension is not
    positive, the pads do not divide over the sides, or pads overlap or touch,
    the exposed pad included; else ``warnings``, one of them for a body that does
    not sit between the rows.

    Use the ``path`` returned: a file of that name that SilkRein did not write, or that was
    edited since, is kept, and the footprint is ``<name>_silkrein`` beside it, with a warning.
    """
    try:
        refuse_bad_dimensions(
            pitch_mm=pitch_mm, pad_length_mm=pad_length_mm, pad_width_mm=pad_width_mm,
            pad_span_mm=pad_span_mm, body_size_mm=body_size_mm, body_size_y_mm=body_size_y_mm,
            ep_size_mm=ep_size_mm, ep_size_y_mm=ep_size_y_mm)
        sides, notes = no_lead_sides(sides, pincount, name, description)
        body = (body_size_mm, body_size_mm if body_size_y_mm is None else body_size_y_mm)
        fp, pose = no_lead(NoLead(
            pincount=pincount, pitch=pitch_mm, pad_length=pad_length_mm,
            pad_width=pad_width_mm, pad_span=pad_span_mm, body_x=body[0], body_y=body[1],
            ep_x=ep_size_mm, ep_y=ep_size_y_mm, thermal_vias=thermal_vias,
        ), sides, name=name, description=description, tags=tags)
        saved = save_checked(fp, out_dir, body=body)
    except (ValueError, OSError) as exc:
        return refused(exc)
    if saved.errors:
        return saved.refusal()
    return {
        "ok": True, "path": str(saved.path),
        "pad_count": pincount + (1 if ep_size_mm else 0), "sides": sides,
        "warnings": notes + saved.warnings + pose,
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
    """Generate a ball grid array footprint (BGA/FBGA/WLCSP) from dimensions, on one regular grid.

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
    Returns ``ok: false`` with ``error`` and writes nothing on bad input or on
    pads that touch; else ``resolved`` and ``warnings``.

    Use the ``path`` returned: a file of that name that SilkRein did not write, or that was
    edited since, is kept, and the footprint is ``<name>_silkrein`` beside it, with a warning.
    """
    length = body_length_mm if body_length_mm is not None else (cols - 1) * pitch_mm + 1.0
    width = body_width_mm if body_width_mm is not None else (rows - 1) * pitch_mm + 1.0
    try:
        fp = _bga(
            name=name, rows=rows, cols=cols, pitch_mm=pitch_mm,
            ball_diameter_mm=ball_diameter_mm, pad_diameter_mm=pad_diameter_mm,
            body_length_mm=body_length_mm, body_width_mm=body_width_mm,
            depopulated_balls=depopulated_balls,
            description=description, tags=tags,
        )
        saved = save_checked(fp, out_dir, body=(length, width))
    except (ValueError, OSError) as exc:
        return refused(exc)
    if saved.errors:
        return saved.refusal()
    warnings = saved.warnings
    depopulated = {d.strip().upper() for d in depopulated_balls or []}
    pad = pad_diameter_mm if pad_diameter_mm is not None else 0.75 * ball_diameter_mm
    if ball_diameter_mm >= pitch_mm:
        warnings.append(f"ball diameter {ball_diameter_mm} mm >= pitch {pitch_mm} mm: "
                        f"adjacent balls would touch")
    if pad > ball_diameter_mm:
        warnings.append(f"pad diameter {pad:g} mm > ball diameter {ball_diameter_mm} mm")
    if length < (cols - 1) * pitch_mm + pad or width < (rows - 1) * pitch_mm + pad:
        warnings.append(f"body {length:g} x {width:g} mm does not cover the pads; "
                        f"check the length (X) / width (Y) order")
    return {
        "ok": True, "path": str(saved.path),
        "pad_count": rows * cols - len(depopulated),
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
    """Generate a through-hole dual in-line footprint (DIP/PDIP/CDIP/SDIP) from dimensions.

    The only **through-hole** parametric generator. Emits two rows of round
    ``thru_hole`` pads (pin 1 rectangular, KiCad library convention), a F.Fab body
    outline and an IPC-7351 courtyard.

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
    generation (see ``generate_part``), or SIP/ZIP single-row parts (use
    ``generate_connector`` for pin headers).

    Returns the ``resolved`` geometry and ``warnings`` (one for a body that does
    not sit between the rows), or ``ok: false`` with ``error`` and no file when a
    dimension is not positive or pads overlap or touch.

    Use the ``path`` returned: a file of that name that SilkRein did not write, or that was
    edited since, is kept, and the footprint is ``<name>_silkrein`` beside it, with a warning.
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
        refuse_bad_dimensions(
            pitch_mm=pitch_mm, row_spacing_mm=row_spacing_mm, pad_diameter_mm=pad_diameter_mm,
            drill_diameter_mm=drill_diameter_mm)
        fp = _dip(
            name=name, pincount=pincount, pitch_mm=pitch_mm,
            row_spacing_mm=row_spacing_mm,
            pad_diameter_mm=pad_diameter_mm,
            drill_diameter_mm=drill_diameter_mm,
            body_length_mm=resolved_length, body_width_mm=resolved_width,
            description=description, tags=tags,
        )
        refuse_bad_dimensions(body_length_mm=resolved_length, body_width_mm=resolved_width)
        saved = save_checked(fp, out_dir, body=(resolved_width, resolved_length))
    except (ValueError, OSError) as exc:
        return refused(exc)
    if saved.errors:
        return saved.refusal()
    pose = body_pose_warnings(Rows(
        span=row_spacing_mm, pad_across=pad_diameter_mm,
        row_extent=(pincount // 2 - 1) * pitch_mm + pad_diameter_mm,
        body_across=resolved_width, body_along=resolved_length,
        across="body_width_mm, X", along="body_length_mm, Y"), THROUGH_HOLE)
    return {
        "ok": True,
        "path": str(saved.path),
        "pad_count": pincount,
        "pad_type": "thru_hole",
        "mount": "tht",
        "warnings": saved.warnings + pose,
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
    """Check that each part's sourced package agrees with the footprint assigned to it.

    Catches a through-hole part on an SMD footprint, or the reverse, which ERC and DRC cannot see.
    Run it after ``resolve_circuit_mpns`` / ``resolve_circuit_footprints``, and whenever the brief
    names a mount type ("through-hole build", "all SMD").

    **Catches:** ``tht`` against ``smd``, and a pin-count mismatch (``severity: "error"``).
    ``strict_package=True`` adds family / size drift (``SOIC-8`` against ``DIP-8``, ``0402`` against
    ``0805``) as warnings; off by default because KiCad's names are not uniform.

    **Does NOT catch:** pinout, pad size, a missing thermal pad, height or keep-outs, or a wrong
    part of the same mount. A part with no MPN and no package is in ``unknown``. A clean result
    means "nothing contradicts", not "verified correct".

    ``spec_or_project``: a circuit spec (its ``mpn`` / ``package`` / ``footprint``), or the path of
    a built ``.kicad_pro`` / ``.kicad_sch``.

    ``resolve_missing_packages=True`` (default) looks up a package for each MPN without one, through
    ``resolve_supply``; with no credentials those are ``unknown``, never an error. ``False`` stays
    offline.

    Returns counts and ``mismatches`` / ``agreements`` / ``unknown``, each with the evidence behind
    it (``kicad_mod``, ``catalog``, ``mounting_type``, ``package``, ``name_heuristic``).
    """
    return _check_mount_agreement(
        spec_or_project,
        strict_package=strict_package,
        resolve_missing_packages=resolve_missing_packages,
    )


# Decisions behind it: SR-251
@mcp.tool()
def fetch_footprint(
    part_number: str,
    pretty_dir: str,
    backend: str | None = None,
    manufacturer: str | None = None,
    timestamp: str | None = None,
    ul_bundle: str | None = None,
    cern_part: str | None = None,
) -> dict:
    """Fetch a footprint by part number from a part database into a .pretty library.

    When ``backend`` is omitted, tries the default order (kicad_builtin → cern →
    lcsc → digikey → ultralibrarian) and adopts the first footprint. Results land as
    owned outputs in ``pretty_dir``
    (a ``.pretty`` library) alongside a ``<part>.provenance.json`` sidecar
    recording source + part + timestamp.

    Backends: ``kicad_builtin`` (KiCad's installed libraries, offline; only when the part number
    proves the package), ``cern`` (CERN's KiCad libraries, no key, by order code; when it refuses a
    part drawn in several ways, pass one of the entries it names as ``cern_part``), ``lcsc`` (no key
    — EasyEDA community CAD, exact part number only), ``digikey`` / ``ultralibrarian`` (need
    DIGIKEY_CLIENT_ID/SECRET; UL bundles via DigiKey's distributor integration). ``ul_bundle`` is
    the path of an Ultra Librarian export (dir or .zip) for this part: it is asked first and needs
    no key or network.

    A file already there that SilkRein did not write, or that was edited since, is kept; the
    result is then ``<part>_silkrein`` beside it, with a warning.

    ``timestamp`` is recorded verbatim in provenance; omit for a reproducible
    (null-timestamp) sidecar. Returns a structured dict with ``warnings`` and
    every backend attempt's failure reason.
    """
    result = _fetch_footprint(
        part_number, pretty_dir,
        backend=backend, manufacturer=manufacturer, timestamp=timestamp,
        extra={k: v for k, v in (("ul_bundle", ul_bundle), ("cern_part", cern_part)) if v},
    )
    return result.to_dict()


@mcp.tool()
def list_footprint_backends() -> dict:
    """List registered external footprint backends and their availability."""
    from silkrein.core.unrun_check import TOOL_FAILURES, unrun
    from silkrein.parts.footprints.registry import get_backend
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


# Decisions behind it: SR-352, SR-371
@mcp.tool()
def list_passive_packages(fab_profile: Optional[str] = None) -> dict:
    """List the two-pad passive footprint families the emitter can build.

    Returns the machine-readable menu an agent consults before choosing a passive package density
    (e.g. 0402 vs 0201 vs 01005). Each entry carries the catalog ``key`` (drop straight into
    ``PartSpec.footprint``), imperial + metric size codes, pad geometry, and nominal occupied
    ``area_mm2``, sorted smallest-first. Smaller packages save board area but demand tighter
    fab/assembly capability — cross-check against your fab profile.

    Pass ``fab_profile`` (a ``list_fab_profiles`` key) to get the menu and the fab floor in one
    answer: each entry gains ``assembly_ok`` (the profile's SMT line can place it; ``null`` =
    profile makes no claim), ``clearance_ok`` (inter-pad gap clears the profile's copper clearance
    floor), and ``manufacturable`` (both). 01005 is not manufacturable under any standard profile.
    """
    from silkrein.core.authoring.board_spec import can_assemble_package, get_fab_profile
    from silkrein.layout.authoring.pcb_writer import supported_passive_packages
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
    from silkrein.parts.footprints.supply import list_supply_backends as _list_supply_backends
    return _list_supply_backends()



"""3D model refs, footprint registration, and default symbol/rotation lookup.

Moved verbatim out of :mod:`kicad_mcp.authoring.pcb_writer` (SR-604); the
original module re-exports every name defined here.
"""
from __future__ import annotations

from typing import Optional

from silkrein.parts.authoring.pcb.back_side import back_entry, is_back
from silkrein.parts.authoring.pcb.footprint_catalog import (
    _PASSIVE_FAMILIES,
    FOOTPRINT_CATALOG,
)

# --- 3D model references (SR-318) ---------------------------------------------
#
# Synthetic ``kicad_mcp:*`` footprints carry no ``(model …)`` block, so
# ``kicad-cli pcb export step`` and the 3D viewer show a bare board. Map each
# catalog key to the matching KiCad-bundled 3D shape (relative to the
# ``${KICAD10_3DMODEL_DIR}`` path variable, which KiCad resolves at
# render/export time — see ``cli._subprocess_env`` for the export-side env).
#
# Every stem below was verified to exist under KiCad 10's installed
# ``3dmodels/`` tree. Where our simplified land has no dimension-exact bundled
# model, the nearest same-body-size package is used (noted per entry) — the
# goal is a mechanically-plausible board model, not a fab-exact body.
# ``LQFN-40_RVF`` (5x7 mm) has no bundled counterpart and emits no model.
FOOTPRINT_3D_MODEL: dict[str, str] = {
    # SOIC / TSSOP / HTSSOP (Package_SO). Our SOIC-8 land is nominally
    # 3.9x5.08 body, SOIC-14 3.9x8.89, SOIC-16 3.9x10.16, TSSOP-28 4.4x9.10 —
    # the bundled stems below are the nearest standard bodies.
    "SOIC-8": "Package_SO.3dshapes/SOIC-8_3.9x4.9mm_P1.27mm.step",
    "SOIC-14": "Package_SO.3dshapes/SOIC-14_3.9x8.7mm_P1.27mm.step",
    "SOIC-16": "Package_SO.3dshapes/SOIC-16_3.9x9.9mm_P1.27mm.step",
    "TSSOP-20": "Package_SO.3dshapes/TSSOP-20_4.4x6.5mm_P0.65mm.step",
    "TSSOP-28": "Package_SO.3dshapes/TSSOP-28_4.4x9.7mm_P0.65mm.step",
    "SOIC-8-EP": "Package_SO.3dshapes/SOIC-8-1EP_3.9x4.9mm_P1.27mm_EP2.29x3mm.step",
    # HTSSOP-44 6.1x14 P0.635 (SR-2657): KiCad 10 bundles no -44 model; the -56
    # shares the exact body (its 0.5 mm leads do not match the 0.635 mm land).
    "HTSSOP-44": "Package_SO.3dshapes/HTSSOP-56-1EP_6.1x14mm_P0.5mm_EP3.61x6.35mm.step",
    # QFN / DFN / SON (Package_DFN_QFN). EP sizes differ by ≤0.2 mm from our
    # land; body/pitch match.
    "QFN-16": "Package_DFN_QFN.3dshapes/QFN-16-1EP_3x3mm_P0.5mm_EP1.7x1.7mm.step",
    "QFN-20": "Package_DFN_QFN.3dshapes/QFN-20-1EP_4x4mm_P0.5mm_EP2.5x2.5mm.step",
    "QFN-24": "Package_DFN_QFN.3dshapes/QFN-24-1EP_4x4mm_P0.5mm_EP2.6x2.6mm.step",
    "QFN-32": "Package_DFN_QFN.3dshapes/QFN-32-1EP_5x5mm_P0.5mm_EP3.3x3.3mm.step",
    "QFN-48": "Package_DFN_QFN.3dshapes/QFN-48-1EP_7x7mm_P0.5mm_EP5.15x5.15mm.step",
    # LFCSP-19 (LT7826) is a 3x3 QFN-class body — nearest bundled shape.
    "LFCSP-19_LT7826": "Package_DFN_QFN.3dshapes/QFN-16-1EP_3x3mm_P0.5mm_EP1.7x1.7mm.step",
    "SON-8": "Package_SON.3dshapes/WSON-8-1EP_2x2mm_P0.5mm_EP0.9x1.6mm.step",
    "DFN-14": "Package_DFN_QFN.3dshapes/DFN-14-1EP_3x4mm_P0.5mm_EP1.7x3.3mm.step",
    # SOT / TO (Package_TO_SOT_SMD / _THT).
    "SOT-23-5": "Package_TO_SOT_SMD.3dshapes/SOT-23-5.step",
    "SOT-23-6": "Package_TO_SOT_SMD.3dshapes/SOT-23-6.step",
    "SOT-353_SC-70-5": "Package_TO_SOT_SMD.3dshapes/SOT-353_SC-70-5.step",
    "SOT-363_SC-70-6": "Package_TO_SOT_SMD.3dshapes/SOT-363_SC-70-6.step",
    "SOT-223": "Package_TO_SOT_SMD.3dshapes/SOT-223.step",
    # Our TO-220 land is a simplified centered 3-pad SMD strip; the bundled
    # vertical THT model is anchored at pin 1, so shift it one 2.54 mm pitch
    # (see FOOTPRINT_3D_OFFSET) to center the body over the land.
    "TO-220": "Package_TO_SOT_THT.3dshapes/TO-220-3_Vertical.step",
}

# Per-key ``(offset (xyz …))`` in mm, for models whose source footprint uses a
# different anchor than our centered synthetic land. Default (0, 0, 0).
FOOTPRINT_3D_OFFSET: dict[str, tuple[float, float, float]] = {
    "TO-220": (-2.54, 0.0, 0.0),   # bundled model anchored at pin 1
}

# Chip passives: pick the body by ref prefix (R/C/L/D) so a ``C3`` on an 0603
# land gets a capacitor body, not a resistor. KiCad does not bundle every
# class at every size; the holes are recorded in ``_PASSIVE_3D_MISSING`` and
# substituted with a same-size body from a sibling class (see below).
#
# SR-1301: enumerated against a real KiCad 10 library (7,236 models extracted
# from the 10.0.0 AppImage). The four >1206 sizes SR-1227 added are mapped here;
# the 2026-08-29 census, ``yes`` = ``<Class>_SMD.3dshapes/<C>_<stem>.step``
# is present:
#
#     stem                 R    C    L    D
#     01005_0402Metric     yes  yes  yes  -
#     0201_0603Metric      yes  yes  yes  -
#     0402_1005Metric      yes  yes  yes  -
#     0603_1608Metric      yes  yes  yes  yes
#     0805_2012Metric      yes  yes  yes  yes
#     1206_3216Metric      yes  yes  yes  yes
#     1210_3225Metric      yes  yes  yes  -
#     1812_4532Metric      yes  yes  yes  -
#     2220_5750Metric      -    yes  -    -
#     2512_6332Metric      yes  yes  yes  -
#
# The pre-existing D_01005 / D_0201 / D_0402 holes reproduce exactly, which is
# the known-answer control on the census.
_PASSIVE_3D_STEM: dict[str, str] = {
    "01005": "01005_0402Metric",
    "0201": "0201_0603Metric",
    "0402": "0402_1005Metric",
    "0603": "0603_1608Metric",
    "0805": "0805_2012Metric",
    "1206": "1206_3216Metric",
    "1210": "1210_3225Metric",
    "1812": "1812_4532Metric",
    "2220": "2220_5750Metric",
    "2512": "2512_6332Metric",
}
_PASSIVE_3D_LIB: dict[str, str] = {
    "R": "Resistor_SMD",
    "C": "Capacitor_SMD",
    "L": "Inductor_SMD",
    "D": "Diode_SMD",
}

#: Class the body falls back to when ``(prefix, size)`` is in
#: :data:`_PASSIVE_3D_MISSING`. ``R`` everywhere except 2220, where the
#: resistor body is the one KiCad does NOT ship: 2220 (5.7 x 5.0 mm) is a bulk
#: ceramic size, so only ``C_2220_5750Metric`` is bundled. Falling back to a
#: non-existent ``R_2220`` would emit a path that breaks STEP export — the
#: exact failure ``model_3d_for``'s "verified counterpart" contract exists to
#: prevent, and the reason this is a per-size table rather than the constant
#: ``"R"`` it used to be.
_PASSIVE_3D_FALLBACK: dict[str, str] = {"2220": "C"}

#: ``(ref prefix, size)`` pairs KiCad ships no body for. Each is substituted
#: with the same-size body named by :data:`_PASSIVE_3D_FALLBACK` — a chip
#: passive of a given size is the same rectangular block whatever its class,
#: so a sibling body is a better answer than none for STEP export and
#: enclosure fit. The substitution is about ASSET AVAILABILITY, not identity:
#: ``footprint_namespace_for`` still names the part by its own class.
_PASSIVE_3D_MISSING: set[tuple[str, str]] = {
    ("D", "01005"), ("D", "0201"), ("D", "0402"),
    ("D", "1210"), ("D", "1812"), ("D", "2512"),
    ("R", "2220"), ("L", "2220"), ("D", "2220"),
}


def _passive_class_letter(ref: str) -> str:
    """Chip-passive class letter (R/C/L/D) from the ref prefix (SR-417).

    The same vocabulary the 3D-model picker uses (:data:`_PASSIVE_3D_LIB`);
    anything outside it falls back to ``R``.
    """
    prefix = ref[0].upper() if ref else "R"
    return prefix if prefix in _PASSIVE_3D_LIB else "R"


def footprint_namespace_for(ref: str, footprint: str) -> str:
    """The library-qualified footprint NAME emitted for a part (SR-417).

    Chip-passive families share one land geometry per size, so the catalog
    holds a single entry per size — but the emitted name must carry the
    component class: ``C3`` on an 0402 land is ``kicad_mcp:C_0402``, not
    ``kicad_mcp:R_0402``. The class letter comes from the ref prefix via
    the same vocabulary :func:`model_3d_for` already uses
    (:data:`_PASSIVE_3D_LIB`); unknown prefixes fall back to ``R``.
    Non-passive catalog keys return their entry's static ``namespace``;
    unknown keys pass through verbatim (real KiCad lib ids from hand-drawn
    schematics). Both the PCB ``(footprint …)`` block and the schematic's
    stamped ``Footprint`` property route through here so board, BOM and
    pick-and-place agree.
    """
    entry = FOOTPRINT_CATALOG.get(footprint)
    if entry is None:
        return footprint
    if footprint in _PASSIVE_FAMILIES:
        return f"kicad_mcp:{_passive_class_letter(ref)}_{footprint}"
    return str(entry.get("namespace") or footprint)


def model_3d_for(ref: str, footprint: str) -> Optional[tuple[str, tuple[float, float, float]]]:
    """Resolve the ``(model …)`` reference for a catalog footprint.

    Returns ``(path, (ox, oy, oz))`` where ``path`` starts with the
    ``${KICAD10_3DMODEL_DIR}`` variable KiCad substitutes at export/render
    time, or ``None`` when the key has no verified bundled counterpart
    (the footprint then simply renders without a body — never fatal).
    """
    if footprint in _PASSIVE_3D_STEM:
        prefix = _passive_class_letter(ref)
        if (prefix, footprint) in _PASSIVE_3D_MISSING:
            prefix = _PASSIVE_3D_FALLBACK.get(footprint, "R")
        rel = f"{_PASSIVE_3D_LIB[prefix]}.3dshapes/{prefix}_{_PASSIVE_3D_STEM[footprint]}.step"
    else:
        rel = FOOTPRINT_3D_MODEL.get(footprint)
        if rel is None:
            return None
    offset = FOOTPRINT_3D_OFFSET.get(footprint, (0.0, 0.0, 0.0))
    return f"${{KICAD10_3DMODEL_DIR}}/{rel}", offset


def pad_overlaps(pads) -> list[tuple[str, str, float, float]]:
    """Pairs of DIFFERENTLY-NUMBERED pads whose copper physically intersects.

    Returns ``[(num_a, num_b, dx_mm, dy_mm), …]`` — the overlap extent on each
    axis — or ``[]`` when the land is clean. Rectangular extents only, which is
    what every catalog entry uses.

    Two pads with different numbers that share copper are, by construction, a
    short between whatever nets land on them. SR-1275 is what that costs: the
    ``LQFN-40_RVF`` template overlapped at **all four corners** by 0.075 mm, so
    every board resolving it shipped SW tied to GND on a 35 A synchronous buck —
    and the only thing saying so was a comment in the catalog. A comment is not
    a gate.

    Pads sharing a number are skipped: KiCad models one electrical pad split
    across several apertures (a paste-subdivided thermal pad) that way, and
    those are *meant* to touch.
    """
    out: list[tuple[str, str, float, float]] = []
    boxes = []
    for num, (cx, cy), (w, h) in pads:
        boxes.append((str(num), cx - w / 2.0, cy - h / 2.0,
                      cx + w / 2.0, cy + h / 2.0))
    for i in range(len(boxes)):
        na, ax0, ay0, ax1, ay1 = boxes[i]
        for j in range(i + 1, len(boxes)):
            nb, bx0, by0, bx1, by1 = boxes[j]
            if na == nb:
                continue
            dx = min(ax1, bx1) - max(ax0, bx0)
            dy = min(ay1, by1) - max(ay0, by0)
            if dx > 1e-9 and dy > 1e-9:
                out.append((na, nb, round(dx, 6), round(dy, 6)))
    return out


def register_footprint(key: str, entry: dict) -> None:
    """Register a dynamic catalog entry so the catalog-only PCB emitter can
    emit it (Phase 11d real-footprint resolution).

    ``entry`` must carry ``pads`` (a list of ``(num, (x, y), (w, h))``
    tuples), ``attr``, and ``namespace`` — the same shape every static
    catalog family uses, so ``_emit_footprint`` / ``_compute_pad_bbox`` consume
    it unchanged. It may optionally carry ``model`` (a ``(model …)`` path,
    typically ``${KICAD10_3DMODEL_DIR}/…``) plus ``model_offset`` (an
    ``(x, y, z)`` mm tuple); without them the emitted footprint has no 3D
    body (SR-318 static keys resolve through ``FOOTPRINT_3D_MODEL`` instead). Registration is idempotent: re-registering the same key with
    the same content is a no-op, which keeps content-keyed 11d entries
    reproducible across runs in the same process. Raises ``ValueError`` on a
    malformed entry (caught early beats a cryptic KeyError at emit time).
    """
    missing = {"pads", "attr", "namespace"} - set(entry)
    if missing:
        raise ValueError(
            f"footprint catalog entry for {key!r} missing keys {sorted(missing)}")
    if not entry["pads"]:
        raise ValueError(f"footprint catalog entry for {key!r} has no pads")
    # SR-1275 deliberately does NOT check pad overlap here. Overlapping pads with
    # different NUMBERS are only a short when those numbers carry different
    # NETS, and that is a board fact this function cannot see. Measured: KiCad's
    # own `Connector_USB:USB_C_Receptacle_GCT_USB4105-…` overlaps A1/B12, A4/B9,
    # A9/B4 and A12/B1 by 0.6 x 1.15 mm on purpose — the receptacle's A and B
    # rows carry the SAME net there (GND, VBUS), so one physical pad serves
    # both. A registration-time warning fired on every solar_charger build for
    # a footprint that is perfectly correct.
    #
    # The gate therefore lives where the numbering IS ours and the corner nets
    # ARE distinct: tests/test_footprint_pad_overlap_1275.py, over
    # STATIC_FOOTPRINT_FAMILIES. :func:`pad_overlaps` is the shared geometry.
    FOOTPRINT_CATALOG[key] = entry


# --- SR-791: an unregistered footprint is a typed, actionable failure --------
#
# PCB emission is catalog-only (design/phase_11d_real_footprints.md): every
# pad-geometry consumer reads ``FOOTPRINT_CATALOG[part.footprint]``. A spec
# naming a footprint nobody registered used to surface as a bare
# ``KeyError('RVC0020A')`` from whichever subscript happened to run first
# (historically ``_compute_pad_bbox``, mid-emit, *after* the schematic had
# already been written), and ``strict_footprints=False`` did not protect it —
# that flag only relaxes ``parse_spec``'s schematic-side check.
#
# :func:`catalog_entry` is the single choke point those subscripts now go
# through, and :func:`unregistered_footprint_parts` lets ``build_pcb`` decide
# the policy up front, before any file is touched.

#: How an agent actually registers a land pattern, quoted in every message.
FOOTPRINT_REGISTRATION_HINT = (
    "pass the fully-qualified KiCad library id instead ('Lib:Footprint', e.g. "
    "'Package_SO:MSOP-8_3x3mm_P0.65mm'), call fetch_footprint() to pull the "
    "real land pattern from a vendor library, synthesize one with "
    "generate_footprint_qfn / generate_footprint_soic / "
    "generate_footprint_bga / generate_footprint_twopad, or register it directly with "
    "pcb_writer.register_footprint(key, entry)"
)


class UnregisteredFootprintError(KeyError, ValueError):
    """One or more parts name a footprint absent from :data:`FOOTPRINT_CATALOG`.

    Deliberately inherits BOTH legacy behaviours so no existing handler is
    orphaned by the new type: ``ValueError`` because that is what
    ``parse_spec``'s strict-mode footprint refusal has always raised (and what
    its callers/tests catch), and ``KeyError`` because that is what the bare
    catalog subscripts raised — ``board_score`` and friends already catch it to
    skip an unmeasurable part, and those must keep working. ``__str__`` is
    overridden so the message reads plainly instead of picking up ``KeyError``'s
    repr-quoting.

    ``parts`` holds every offending ``(ref, footprint)`` pair so one raise
    reports the whole spec instead of one-part-at-a-time whack-a-mole;
    ``footprints`` is the sorted distinct set.
    """

    def __init__(self, parts, *, context: str = "", remedy: str = "",
                 message: str | None = None) -> None:
        self.parts: list[tuple[str, str]] = [(str(r), str(f)) for r, f in parts]
        self.footprints: list[str] = sorted({f for _r, f in self.parts})
        where = f" during {context}" if context else ""
        listed = ", ".join(f"{r} (footprint {f!r})" for r, f in self.parts)
        tail = f" {remedy}" if remedy else ""
        super().__init__(message if message is not None else (
            f"unregistered footprint{'s' if len(self.footprints) > 1 else ''}"
            f"{where}: {listed}. PCB emission is catalog-only, so a footprint "
            f"with no registered land pattern has no pads to emit. "
            f"To fix: {FOOTPRINT_REGISTRATION_HINT}.{tail}"
        ))

    def __str__(self) -> str:  # KeyError would repr-quote the whole message
        return str(self.args[0]) if self.args else ""


def catalog_entry(part) -> dict:
    """The :data:`FOOTPRINT_CATALOG` entry for ``part``'s footprint.

    The one choke point every pad-geometry consumer goes through, replacing a
    bare ``FOOTPRINT_CATALOG[part.footprint]`` subscript. For a registered
    footprint this returns the very same dict object the subscript did —
    behavior is unchanged. For an unregistered one it raises
    :class:`UnregisteredFootprintError` naming the part ref, the footprint, and
    how to register it, instead of a bare ``KeyError``.

    SR-3506: for a part on the BACK (``layer`` is ``B.*``) the entry comes back
    in the frame the board file stores it in — pad centres and drawn boxes
    with ``y`` negated (:func:`.back_side.back_entry`). The catalog holds each
    footprint as seen from the front; KiCad's flip is what the emitter writes,
    and a consumer that read the front-side pads for a back-side part would
    disagree with the file about where every off-axis pad is. A subscript of
    ``FOOTPRINT_CATALOG`` is the front-side footprint, whatever the part.
    """
    try:
        entry = FOOTPRINT_CATALOG[part.footprint]
    except KeyError:
        raise UnregisteredFootprintError(
            [(getattr(part, "ref", "?"), part.footprint)]) from None
    return back_entry(entry) if is_back(part) else entry


def unregistered_footprint_parts(parts) -> list[tuple[str, str]]:
    """``(ref, footprint)`` for every part whose footprint is not registered.

    Spec order, so the resulting diagnostic is deterministic.
    """
    return [(p.ref, p.footprint) for p in parts
            if p.footprint not in FOOTPRINT_CATALOG]


# Explicit footprint → lib_id mapping. Only multi-pin ICs go here: passives
# route through :func:`default_symbol_for` so a ``C1`` ref on an 0603 lands
# on ``Device:C`` (cap), not the Device:R the footprint alone would pick.
#
# Multi-pin ICs fall back to ``Connector_Generic:Conn_01xN`` — a pin-count-
# matched black box with all-passive pins that accepts any electrical role
# without ERC complaints about pin-type direction. Agents should override with
# a specific symbol (e.g. ``Amplifier_Operational:LM358``) when the function
# is known; the generic connector is the "I have a footprint, what wire goes
# where" fallback. QFNs pick the (pincount+1) connector to host the exposed
# thermal pad (pad N+1 in our catalog).
DEFAULT_SYMBOL_FOR_FOOTPRINT: dict[str, str] = {
    "SOIC-8": "Connector_Generic:Conn_01x08",
    "SOIC-14": "Connector_Generic:Conn_01x14",
    "SOIC-16": "Connector_Generic:Conn_01x16",
    "TSSOP-20": "Connector_Generic:Conn_01x20",
    "TSSOP-28": "Connector_Generic:Conn_01x28",
    "QFN-16": "Connector_Generic:Conn_01x17",
    "QFN-20": "Connector_Generic:Conn_01x21",
    "QFN-24": "Connector_Generic:Conn_01x25",
    "QFN-32": "Connector_Generic:Conn_01x33",
    "QFN-48": "Connector_Generic:Conn_01x49",
    "HTSSOP-44": "Connector_Generic:Conn_01x45",
    "LFCSP-19_LT7826": "Connector_Generic:Conn_01x19",  # LT7826 — 16 perimeter + 3 center EP lands
    "LQFN-40_RVF": "Connector_Generic:Conn_01x41",       # TPS546C23 RVF — 40 perimeter + thermal pad 41
    "WQFN-FCRLF-33": "Connector_Generic:Conn_01x33",  # TPS546C25 — 30 perimeter + 3 underneath lands
    "RHL0020A": "Connector_Generic:Conn_01x21",  # TPS61088 — 3.5x4.5 VQFN, 2/8/2/8 pin edges + EP 21
    # Phase 11 small / power packages. EP-bearing entries use Conn_01x(N+1)
    # to host the exposed pad as pad N+1 (matching the QFN convention).
    "SOT-23-5": "Connector_Generic:Conn_01x05",
    "SOT-23-6": "Connector_Generic:Conn_01x06",
    "SOT-353_SC-70-5": "Connector_Generic:Conn_01x05",  # SC-70-5 (TLV700 DCK)
    "SOT-363_SC-70-6": "Connector_Generic:Conn_01x06",  # SC-70-6
    "SOT-223": "Connector_Generic:Conn_01x03",
    "TO-220": "Connector_Generic:Conn_01x03",
    "SON-8": "Connector_Generic:Conn_01x08",
    "DFN-14": "Connector_Generic:Conn_01x15",
    "SOIC-8-EP": "Connector_Generic:Conn_01x09",
}


# Reference-prefix → stock Device symbol for two-pin passives. Matches
# standard EDA convention: R = resistor, C = capacitor, L = inductor,
# D = diode. Anything unrecognized falls back to Device:R (the most
# common case on generic boards).
_PASSIVE_SYMBOL_BY_REF_PREFIX: dict[str, str] = {
    "R": "Device:R",
    "C": "Device:C",
    "L": "Device:L",
    "D": "Device:D",
}


def _mechanical_symbol(footprint: str) -> str | None:
    """KiCad's symbol for a footprint of its libraries of holes and fiducials (#1302). Those with
    a pad for a net have ``_Pad`` in their name, and it is pad ``1``."""
    lib, _, name = footprint.partition(":")
    if lib == "MountingHole":
        return "Mechanical:MountingHole_Pad" if "_Pad" in name else "Mechanical:MountingHole"
    return "Mechanical:Fiducial" if lib == "Fiducial" else None


def default_symbol_for(ref: str, footprint: str) -> str:
    """Pick a stock KiCad symbol lib_id for a part from its ref + footprint.

    Resolution order:

    1. Multi-pin ICs — ``DEFAULT_SYMBOL_FOR_FOOTPRINT`` maps the footprint
       family (SOIC-8, QFN-32, etc.) to a pin-count-matched generic
       connector symbol. The ref prefix is ignored; ``U3`` on an SOIC-8
       still gets ``Connector_Generic:Conn_01x08``.
    2. A mounting hole or a fiducial of KiCad's libraries — the ``Mechanical``
       symbol of its kind, whatever the ref.
    3. Two-pin passives — key off the ref's leading letter:
       ``C → Device:C``, ``L → Device:L``, ``D → Device:D``.
       Anything else (R by convention) falls back to ``Device:R``.

    Used when a ``PartSpec`` doesn't explicitly set ``symbol``. Agents
    can always override by passing ``symbol="Amplifier_Operational:LM358"``
    (or any other stock lib_id) on the part.
    """
    explicit = DEFAULT_SYMBOL_FOR_FOOTPRINT.get(footprint) or _mechanical_symbol(footprint)
    if explicit:
        return explicit
    prefix = ref[0].upper() if ref else ""
    return _PASSIVE_SYMBOL_BY_REF_PREFIX.get(prefix, "Device:R")


def default_rotation_for_footprint(ref: str, footprint: str) -> float:
    """Initial schematic rotation for a given ref + footprint.

    All symbols default to 0°. KiCad stock library symbols are drawn with
    pin 1 at the top (library Y-up), which the sch renderer's Y-flip maps
    to screen-top. So rot=0 gives "pad 1 on top, pad 2 on bottom" — the
    textbook voltage-divider / LPF orientation where VIN enters at the
    top pad and GND exits at the bottom pad.

    Previously this returned 180° for R/L/C on the theory that passives
    render inverted; that was true before the Y-flip fix in
    ``_pin_world_position`` landed (see commit 7af6fca) but became wrong
    after. The 180° default caused pad 2 (typically GND) to land at the
    TOP of the body, forcing power symbols to L-detour around the body —
    ugly wiring. With the 2-node wire detour router in ``sch_writer``
    (commit … this session), same-column wires that would cross bodies
    are automatically routed around, so rot=0 produces clean textbook
    schematics without re-introducing the SPICE-connectivity bugs that
    blocked this switch earlier.
    """
    return 0.0



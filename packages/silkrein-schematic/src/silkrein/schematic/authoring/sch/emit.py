"""S-expression emission helpers for ``.kicad_sch`` artifacts.

Every ``emit_*`` returns a fragment of the S-expression text the
top-level ``build_sch`` orchestrator concatenates. Catalog-stateful
helpers (``emit_part_symbol``, ``effective_part_bbox``,
``compute_subsystem_bboxes``) take a :class:`SymbolCatalog` so they
can resolve pin positions.
"""
from __future__ import annotations

from typing import Optional

from silkrein.core import sexpr
from silkrein.core.authoring.pcb.spec_model import PartSpec, layout_group_of
from silkrein.parts.authoring.pcb.footprint_registry import (
    default_symbol_for,
    footprint_namespace_for,
)
from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog

from .bom_flag import in_bom
from .geometry import body_world_bbox, pin_outward_unit, unit_world_offsets
from .label_geometry import emitted_field_justify
from .text_layout import property_offsets
from .uuids import deterministic_uuid

SUBSYSTEM_BOX_MARGIN = 2.54         # 2 grid units — visual breathing room past content
SUBSYSTEM_TITLE_HEIGHT = 5.0        # mm reserved at top of box for inside-top title
SUBSYSTEM_PIN_ALLOWANCE = 7.5       # mm beyond body bbox per pin side (stub + label)


# The shared KiCad string writer (SR-3518). This module's own escaped a line feed
# but left a carriage return raw — a later text pass read it back as a line
# feed, which KiCad cannot load — and wrote a tab as ``\t`` where KiCad writes
# it raw.
escape = sexpr.escape


def emit_hierarchical_label(
    text: str, pos: tuple[float, float], uuid: str,
    *, shape: str = "input", rotation_deg: float = 0,
    justify: str = "left",
) -> str:
    """Emit a ``(hierarchical_label …)`` — the sub-sheet half of a cross-sheet net.

    Matching root-sheet ``(pin "NET" …)`` entries live inside each ``(sheet …)``
    block. Sub-sheet hier_labels and root sheet pins connect by name; KiCad's
    ERC ``hier_label_mismatch`` rule catches typos / shape disagreements.
    """
    return (
        f'\t(hierarchical_label "{escape(text)}"\n'
        f"\t\t(shape {shape})\n"
        f"\t\t(at {pos[0]:.4f} {pos[1]:.4f} {int(rotation_deg)})\n"
        f"\t\t(effects (font (size 1.27 1.27)) (justify {justify}))\n"
        f'\t\t(uuid "{uuid}")\n'
        f"\t)"
    )


def emit_global_label(
    text: str, pos: tuple[float, float], uuid: str,
    *, shape: str = "bidirectional", rotation_deg: float = 0,
    justify: str = "left",
) -> str:
    """Emit a ``(global_label …)`` — Phase 4c-3a R9.

    Project-wide net visible across every sheet. Same ``text`` on any sheet
    binds to the same electrical net; no root-sheet pin plumbing required.
    KiCad auto-populates the ``Intersheetrefs`` property from the
    ``${INTERSHEET_REFS}`` variable when the project loads, so we emit the
    placeholder verbatim — it stays hidden until the user enables
    ``intersheets_ref_show`` in the project's schematic settings.
    """
    return (
        f'\t(global_label "{escape(text)}"\n'
        f"\t\t(shape {shape})\n"
        f"\t\t(at {pos[0]:.4f} {pos[1]:.4f} {int(rotation_deg)})\n"
        f"\t\t(fields_autoplaced yes)\n"
        f"\t\t(effects (font (size 1.27 1.27)) (justify {justify}))\n"
        f'\t\t(uuid "{uuid}")\n'
        f'\t\t(property "Intersheetrefs" "${{INTERSHEET_REFS}}"\n'
        f"\t\t\t(at {pos[0]:.4f} {pos[1]:.4f} 0)\n"
        f"\t\t\t(effects (font (size 1.27 1.27)) (justify {justify}) (hide yes))\n"
        f"\t\t)\n"
        f"\t)"
    )


def emit_wire_segment(
    start: tuple[float, float], end: tuple[float, float], uuid: str,
) -> str:
    return (
        f"\t(wire\n"
        f"\t\t(pts (xy {start[0]:.4f} {start[1]:.4f}) (xy {end[0]:.4f} {end[1]:.4f}))\n"
        f"\t\t(stroke (width 0) (type default))\n"
        f'\t\t(uuid "{uuid}")\n'
        f"\t)"
    )


def emit_bus_segment(
    start: tuple[float, float], end: tuple[float, float], uuid: str,
) -> str:
    """A ``(bus …)`` line (SR-3146). Same shape as a wire; KiCad draws it thick."""
    return (
        f"\t(bus\n"
        f"\t\t(pts (xy {start[0]:.4f} {start[1]:.4f}) (xy {end[0]:.4f} {end[1]:.4f}))\n"
        f"\t\t(stroke (width 0) (type default))\n"
        f'\t\t(uuid "{uuid}")\n'
        f"\t)"
    )


def emit_bus_entry(
    at: tuple[float, float], size: tuple[float, float], uuid: str,
) -> str:
    """A ``(bus_entry …)`` (SR-3146): the diagonal from ``at`` to ``at + size``. One
    end sits on a member wire's end, the other on the bus line."""
    return (
        f"\t(bus_entry\n"
        f"\t\t(at {at[0]:.4f} {at[1]:.4f})\n"
        f"\t\t(size {size[0]:.4f} {size[1]:.4f})\n"
        f"\t\t(stroke (width 0) (type default))\n"
        f'\t\t(uuid "{uuid}")\n'
        f"\t)"
    )


def emit_bus_alias(name: str, members) -> str:
    """A ``(bus_alias …)`` (SR-3146): ``{name}`` on a bus label stands for ``members``."""
    names = " ".join(f'"{escape(m)}"' for m in members)
    return f'\t(bus_alias "{escape(name)}"\n\t\t(members {names})\n\t)'


def emit_label(
    text: str, pos: tuple[float, float], uuid: str, justify: str = "left",
    rotation_deg: int = 0,
) -> str:
    return (
        f'\t(label "{escape(text)}"\n'
        f"\t\t(at {pos[0]:.4f} {pos[1]:.4f} {int(rotation_deg)})\n"
        f"\t\t(effects (font (size 1.27 1.27)) (justify {justify}))\n"
        f'\t\t(uuid "{uuid}")\n'
        f"\t)"
    )


def effective_part_bbox(
    part: PartSpec, lib_id: str, catalog: SymbolCatalog,
) -> tuple[float, float, float, float]:
    """Body bbox extended by ``SUBSYSTEM_PIN_ALLOWANCE`` on each side that
    has a pin pointing in that direction.

    ``body_world_bbox`` covers the symbol body alone; pins extend
    outward, plus our emitter adds a ``PIN_STUB_LENGTH`` wire stub plus
    a label past the stub. The author's rectangles wrap *all* of that.
    We approximate by checking each pin's outward direction (left /
    right / up / down) and extending the body bbox on whichever sides
    actually have pins. Diagonals (rare in practice) extend both axes.

    Allowance is a fixed per-side budget rather than a per-pin
    measurement — text width depends on font and label name length we
    can't measure cheaply, so we err generous (7.5 mm covers a typical
    short net label like "+3V3" or "SDA0" plus the 5 mm stub).
    """
    bx0, by0, bx1, by1 = body_world_bbox(part, lib_id, catalog)
    extend_left = extend_right = extend_up = extend_down = False
    for pad_num in catalog.pin_numbers(lib_id):
        try:
            ux, uy = pin_outward_unit(part, pad_num, catalog)
        except Exception:
            continue
        if ux < -0.5:
            extend_left = True
        elif ux > 0.5:
            extend_right = True
        if uy < -0.5:
            extend_up = True
        elif uy > 0.5:
            extend_down = True
    if extend_left:
        bx0 -= SUBSYSTEM_PIN_ALLOWANCE
    if extend_right:
        bx1 += SUBSYSTEM_PIN_ALLOWANCE
    if extend_up:
        by0 -= SUBSYSTEM_PIN_ALLOWANCE
    if extend_down:
        by1 += SUBSYSTEM_PIN_ALLOWANCE
    return (bx0, by0, bx1, by1)


def emit_subsystem_box(
    name: str, bbox: tuple[float, float, float, float], seed: str,
    *, margin: float = SUBSYSTEM_BOX_MARGIN,
    title_height: float = SUBSYSTEM_TITLE_HEIGHT, text: str | None = None,
) -> tuple[str, str]:
    """R1 + R2: emit (rectangle …) framing ``bbox`` + (text_box "<name>" …) header.

    ``text`` (#406): the caption to draw instead of ``name`` — a declared cluster's
    ``title``. The text_box's position, size and UUID do not depend on it, so the
    scored title strip is the same either way.

    ``bbox`` is the union of every part's *effective* bbox (body + pin
    allowance) inside the subsystem, in world mm. Expanded by ``margin``
    for visual breathing room, plus ``title_height`` extra at the top so
    the title sits inside the rectangle without overlapping content.

    Title style follows the MLX90640 / KiCad-team convention: anchored
    inside the box's top-left corner, bold 2 mm. Inside-top is the
    common author choice; outside-top would risk crashing into adjacent
    subsystem boxes' bottom edges in tight layouts.
    """
    x0, y0, x1, y1 = bbox
    rx0 = round(x0 - margin, 4)
    ry0 = round(y0 - margin - title_height, 4)
    rx1 = round(x1 + margin, 4)
    ry1 = round(y1 + margin, 4)
    rect_uuid = deterministic_uuid(f"subsys-rect/{seed}")
    text_uuid = deterministic_uuid(f"subsys-title/{seed}")
    rect = (
        f"\t(rectangle\n"
        f"\t\t(start {rx0} {ry0}) (end {rx1} {ry1})\n"
        f"\t\t(stroke (width 0.15) (type solid) (color 120 120 120 180))\n"
        f"\t\t(fill (type none))\n"
        f'\t\t(uuid "{rect_uuid}")\n'
        f"\t)"
    )
    # Title anchors inside the box at its top-left, sized 2 mm bold,
    # left-aligned, top-aligned vertically. Y position is title_height/2
    # below the rectangle's top edge so the text sits visually centered
    # inside the title strip.
    title_y = round(ry0 + title_height / 2.0, 4)
    title_x = round(rx0 + 1.27, 4)
    title_w = max(round(rx1 - rx0 - 2.54, 4), 20.0)
    text = (
        f'\t(text_box "{escape(name if text is None else text)}"\n'
        f"\t\t(at {title_x} {title_y} 0)\n"
        f"\t\t(size {title_w} {title_height})\n"
        f"\t\t(stroke (width 0) (type solid))\n"
        f"\t\t(fill (type none))\n"
        f"\t\t(effects (font (size 2 2) (bold yes)) (justify left))\n"
        f'\t\t(uuid "{text_uuid}")\n'
        f"\t)"
    )
    return rect, text


def compute_subsystem_bboxes(
    placed: dict[str, PartSpec], catalog: SymbolCatalog,
) -> dict[str, tuple[float, float, float, float]]:
    """Group ``placed`` parts by ``subsystem``, compute world-bbox per group.

    Returns ``{subsystem_name: (min_x, min_y, max_x, max_y)}`` for every
    subsystem with ≥2 parts. Single-part subsystems are skipped (a box
    around one part is visual noise).
    """
    groups: dict[str, list[PartSpec]] = {}
    for part in placed.values():
        group = layout_group_of(part)      # SR-1992: the LAID-OUT cluster
        if not group:
            continue
        groups.setdefault(group, []).append(part)

    out: dict[str, tuple[float, float, float, float]] = {}
    for name, parts in groups.items():
        if len(parts) < 2:
            continue
        xs_min: list[float] = []
        ys_min: list[float] = []
        xs_max: list[float] = []
        ys_max: list[float] = []
        for part in parts:
            lib_id = part.symbol or default_symbol_for(part.ref, part.footprint)
            try:
                bx0, by0, bx1, by1 = effective_part_bbox(part, lib_id, catalog)
            except Exception:
                # Symbol bbox unresolvable — fall back to anchor + small margin.
                bx0 = part.at_mm[0] - 2.5
                by0 = part.at_mm[1] - 2.5
                bx1 = part.at_mm[0] + 2.5
                by1 = part.at_mm[1] + 2.5
            xs_min.append(bx0)
            ys_min.append(by0)
            xs_max.append(bx1)
            ys_max.append(by1)
        out[name] = (min(xs_min), min(ys_min), max(xs_max), max(ys_max))
    return out


def emit_annotation(
    ann, seed_idx: int,
    *, anchor_override: Optional[tuple[float, float]] = None,
) -> str:
    """R3 / R15 / R18: emit a free-floating ``(text …)`` or ``(text_box …)``.

    Style mapping:
      - ``"note"`` → plain ``(text …)``, default font, no border.
      - ``"warning"`` → ``(text_box …)`` with red stroke + bold italic.
      - ``"callout"`` → ``(text_box …)`` with black stroke + bold.

    Multi-line text strings (``\\n`` separators) are preserved.

    ``anchor_override`` (Phase 4c-keepout-4): when set, the (at x y rot)
    clause uses these (x, y) instead of ``ann.at_mm``. Lets the
    keepout collision walk shift the anchor without mutating the
    spec's Annotation.
    """
    safe = escape(ann.text)
    rot = int(ann.rotation_deg)
    uuid = deterministic_uuid(f"ann/{seed_idx}/{ann.text[:20]}")
    if anchor_override is not None:
        ax, ay = anchor_override
    else:
        ax, ay = ann.at_mm[0], ann.at_mm[1]
    if ann.style == "note":
        return (
            f'\t(text "{safe}"\n'
            f"\t\t(at {ax:.4f} {ay:.4f} {rot})\n"
            f"\t\t(effects (font (size {ann.font_size_mm} {ann.font_size_mm})))\n"
            f'\t\t(uuid "{uuid}")\n'
            f"\t)"
        )
    # warning / callout → bordered text_box
    is_warning = ann.style == "warning"
    stroke_color = "200 0 0 255" if is_warning else "0 0 0 255"
    italic = " (italic yes)" if is_warning else ""
    return (
        f'\t(text_box "{safe}"\n'
        f"\t\t(at {ax:.4f} {ay:.4f} {rot})\n"
        f"\t\t(size {ann.size_mm[0]:.4f} {ann.size_mm[1]:.4f})\n"
        f"\t\t(stroke (width 0.2) (type solid) (color {stroke_color}))\n"
        f"\t\t(fill (type none))\n"
        f"\t\t(effects (font (size {ann.font_size_mm} {ann.font_size_mm}) (bold yes){italic}) (justify left))\n"
        f'\t\t(uuid "{uuid}")\n'
        f"\t)"
    )


def emit_dnp_callout(
    part: PartSpec,
    *, anchor_override: Optional[tuple[float, float]] = None,
) -> str:
    """R11 (Phase 4c-3a): red ``DNP`` text-box callout adjacent to a part.

    Anchored 4 mm to the right of the part's body so it doesn't overlap the
    Reference / Value text stack to the left or above. Sized to wrap the
    word ``DNP`` at 1.5 mm bold red — large enough to read on a printed
    sheet, small enough to stay out of dense neighbor traffic.

    Pairs with the ``(dnp yes)`` symbol-level flag (``emit_part_symbol``)
    so KiCad's CAD treatment (crosshatch on the symbol body) and the printed
    schematic carry the same intent.

    ``anchor_override`` (Phase 4c-keepout-4): when set, used in place of
    the default ``part.at_mm + (4, -1.5)`` anchor.
    """
    if anchor_override is not None:
        cx, cy = anchor_override
    else:
        cx = part.at_mm[0] + 4.0
        cy = part.at_mm[1] - 1.5
    uuid = deterministic_uuid(f"dnp/{part.ref}")
    return (
        f'\t(text_box "DNP"\n'
        f"\t\t(at {cx:.4f} {cy:.4f} 0)\n"
        f"\t\t(size 6.5 3.0)\n"
        f"\t\t(stroke (width 0.2) (type solid) (color 200 0 0 255))\n"
        f"\t\t(fill (type none))\n"
        f"\t\t(effects (font (size 1.5 1.5) (bold yes) (color 200 0 0 255)) (justify left top))\n"
        f'\t\t(uuid "{uuid}")\n'
        f"\t)"
    )


def emit_title_block(metadata) -> Optional[str]:
    """R10: emit (title_block …) from ProjectMetadata. Returns None if all
    fields are empty (don't bother polluting the file with an empty block).
    """
    if metadata is None:
        return None
    has_any = any([
        metadata.title, metadata.date, metadata.rev, metadata.company,
        any(c for c in metadata.comments),
    ])
    if not has_any:
        return None
    lines = ["\t(title_block"]
    if metadata.title:
        lines.append(f'\t\t(title "{escape(metadata.title)}")')
    if metadata.date:
        lines.append(f'\t\t(date "{escape(metadata.date)}")')
    if metadata.rev:
        lines.append(f'\t\t(rev "{escape(metadata.rev)}")')
    if metadata.company:
        lines.append(f'\t\t(company "{escape(metadata.company)}")')
    for i, comment in enumerate(metadata.comments[:4], start=1):
        if comment:
            lines.append(f'\t\t(comment {i} "{escape(comment)}")')
    lines.append("\t)")
    return "\n".join(lines)


# Phase 7a-models: map a PartSpec.spice passthrough dict to KiCad's Sim.*
# instance-property names. Only keys present in the spice dict are emitted.
_SIM_PROP_NAMES: dict[str, str] = {
    "device": "Sim.Device",
    "type": "Sim.Type",
    "name": "Sim.Name",
    "library": "Sim.Library",
    "pins": "Sim.Pins",
    "params": "Sim.Params",
}


def _sim_properties(spice: dict) -> dict[str, str]:
    """Translate a ``PartSpec.spice`` dict to ``{Sim.*: value}`` properties.

    A ``library`` value of ``"kicad_builtin"`` resolves to KiCad's bundled
    ``Simulation_SPICE.sp`` so specs stay machine-independent; any other
    value passes through verbatim (use an absolute path for vendor models).
    """
    out: dict[str, str] = {}
    for key, val in spice.items():
        prop = _SIM_PROP_NAMES.get(key.lower())
        if prop is None:
            raise ValueError(
                f"unknown spice key {key!r}; accepted: {sorted(_SIM_PROP_NAMES)}"
            )
        if key.lower() == "library" and val == "kicad_builtin":
            from silkrein.parts.authoring.symbol_lib import find_kicad_spice_library
            sp = find_kicad_spice_library()
            if sp is None:
                raise RuntimeError(
                    "spice library 'kicad_builtin' requested but KiCad's "
                    "Simulation_SPICE.sp not found — set $KICAD_SYMBOL_DIR "
                    "or give an absolute path"
                )
            val = str(sp)
        out[prop] = str(val)
    return out


def resolved_footprint(part: PartSpec) -> str:
    """The footprint id the BOM should carry for ``part`` (issue SR-316).

    When ``part.footprint`` is a catalog key (``"0805"``, ``"SOIC-8"``, or a
    Phase-11d registered key), return the catalog entry's ``namespace`` — the
    exact library-qualified name the PCB emitter stamps on the matching
    ``(footprint …)`` block (e.g. ``kicad_mcp:SOIC-8_3.9x4.90mm_P1.27mm``), so
    schematic and board agree. Chip passives carry the class-correct name
    (SR-417): a ``C3`` on an 0402 land stamps ``kicad_mcp:C_0402``, matching
    the PCB emitter. Anything else (a real KiCad lib id extracted from a
    hand-drawn schematic, e.g. ``Package_TO_SOT_SMD:SOT-23``) passes
    through verbatim.
    """
    return footprint_namespace_for(part.ref, part.footprint or "")


# --- SR-1102 / SR-1411: R25 net intent rides as HIDDEN symbol properties --------
#
# ``NetSpec.driver`` / ``.consumers`` / ``.purpose`` used to be emitted (legacy
# engine only) as free ``(text "Driver: <net>: …" … (hide yes))`` items, and the
# writer believed them hidden. They were not: KiCad honours ``(hide yes)`` on a
# symbol PROPERTY and ignores it on a standalone ``(text …)`` — measured with
# ``kicad-cli sch export svg`` on the same file, where a hidden ``Description``
# property was suppressed while the hidden free text was drawn (SR-1411). Every
# legacy schematic carrying R25 intent therefore shipped visible clutter that
# cost 15 real violations (7 HARD) across 9 corpus fixtures, and sch_gd could
# not simply port the emission without importing them (SR-1102 defect 1).
#
# Decision (2026-09-06, on both issues): the carrier is a hidden custom
# property on a SYMBOL INSTANCE, one property per net per kind:
#
#     (property "MCP_NetDriver:<NET>"    "<ref>/<pad>"          … (hide yes))
#     (property "MCP_NetConsumers:<NET>" "<ref>/<pad>,<ref>/<pad>" … (hide yes))
#     (property "MCP_NetPurpose:<NET>"   "<free text>"          … (hide yes))
#
# The value is exactly the payload the legacy text carried after its
# ``"<Tag>: <net>: "`` prefix, so the extractor's grammar is unchanged in
# substance. The ``MCP_`` prefix is Decision #5's agent-only namespace: the BOM
# post-processor (``cli._strip_mcp_columns``) already drops every ``MCP_*``
# column, so net metadata never reaches a vendor CSV. The net name sits in the
# property NAME (not the value) because a symbol can drive several nets and
# KiCad property names are unique per symbol.
#
# Carrier rule — which symbol carries a net's properties:
#   * the net's declared DRIVER part, when that part is on this sheet;
#   * otherwise the first participating part on this sheet, in the net's node
#     order (sch_gd canonicalises node order at ``_run_once`` entry, so this is
#     stable across spec re-orderings; legacy uses declaration order);
#   * a net with no on-sheet participant carries nothing on this sheet. On a
#     multi-sheet project the driver/consumers were already narrowed per sheet
#     (``hierarchy._narrow_net_endpoints``) and the extractor re-unions them.
#
# ``LengthClass`` is NOT carried here: KiCad has a native carrier for it, the
# ``(netclass_flag …)`` directive label (SR-1799, :func:`emit_netclass_flag`,
# placed by ``sch.netclass_flags``). A net with ``show_purpose=True`` got a
# visible ``(text "Purpose: …")`` legend in ADDITION to the property on the
# legacy writer; sch_gd draws only the property so far (SR-1799 records why) —
# the property is the round-trip carrier, the text was the opt-in ink.

NET_INTENT_PROPERTY_NAMES: dict[str, str] = {
    "driver": "MCP_NetDriver",
    "consumers": "MCP_NetConsumers",
    "purpose": "MCP_NetPurpose",
}
_NET_INTENT_KIND_OF_PREFIX = {v: k for k, v in NET_INTENT_PROPERTY_NAMES.items()}


def net_intent_property_name(kind: str, net_name: str) -> str:
    """``"MCP_NetDriver:<net>"`` etc. ``kind`` is driver|consumers|purpose."""
    return f"{NET_INTENT_PROPERTY_NAMES[kind]}:{net_name}"


def parse_net_intent_property_name(name: str) -> tuple[str, str] | None:
    """Inverse of :func:`net_intent_property_name`: ``(kind, net_name)`` or
    ``None`` for any other property. The tag is fixed-width, so a net name
    containing ``:`` splits unambiguously (everything after the first ``:``)."""
    tag, sep, net = name.partition(":")
    if not sep or not net:
        return None
    kind = _NET_INTENT_KIND_OF_PREFIX.get(tag)
    if kind is None:
        return None
    return kind, net


def _node_ref(node) -> str:
    if isinstance(node, dict):
        return str(node.get("ref", ""))
    try:
        return str(node[0])
    except (TypeError, IndexError, KeyError):
        return str(node)


def _net_field(net, key: str):
    if isinstance(net, dict):
        return net.get(key)
    return getattr(net, key, None)


def net_intent_properties(nets, on_sheet_refs) -> dict[str, dict[str, str]]:
    """``{carrier_ref: {property_name: value}}`` for every net carrying R25
    intent — the carrier rule documented above. Accepts ``NetSpec`` objects or
    dict-spec nets (nodes as tuples, lists or ``{"ref","pin"}`` dicts).

    ``on_sheet_refs`` is the set of refs this sheet actually emits (the placed
    parts); a ref may be a SR-229 multi-unit placement alias (``U1#u2``) — the
    alias's symbol block serialises under the real Reference, so a property on
    it is still read back against ``U1``.
    """
    on_sheet = set(on_sheet_refs)
    out: dict[str, dict[str, str]] = {}
    for net in nets or ():
        name = _net_field(net, "name")
        if not name:
            continue
        driver = _net_field(net, "driver")
        consumers = _net_field(net, "consumers") or []
        purpose = _net_field(net, "purpose")
        if not (driver or consumers or purpose):
            continue
        carrier: str | None = None
        if driver:
            dref = str(driver).split("/", 1)[0]
            if dref in on_sheet:
                carrier = dref
        if carrier is None:
            for node in _net_field(net, "nodes") or ():
                r = _node_ref(node)
                if r in on_sheet:
                    carrier = r
                    break
        if carrier is None:
            continue
        props = out.setdefault(carrier, {})
        if driver:
            props[net_intent_property_name("driver", str(name))] = str(driver)
        if consumers:
            props[net_intent_property_name("consumers", str(name))] = ",".join(
                str(c) for c in consumers)
        if purpose:
            props[net_intent_property_name("purpose", str(name))] = str(purpose)
    return out


def emit_custom_properties(part: PartSpec, indent: str = "\t\t",
                           extra: dict[str, str] | None = None) -> str:
    """R7 + R16 + R21 + R22: emit (property "Subsystem" …) / "Role" /
    "Purpose" / "MCP_PlacementHint" entries plus any free-form
    ``part.properties[k]``.

    Custom properties carry into BOM via ``kicad-cli sch export bom``.
    Hidden by default — they're metadata, not visual annotations. The
    coordinate is co-located with the symbol anchor; KiCad re-flows on
    open if shown.

    Reserved keys we auto-populate:
    - ``Subsystem`` from ``PartSpec.subsystem`` (R7).
    - ``Role`` from ``PartSpec.role`` (R7).
    - ``Purpose`` from ``PartSpec.purpose`` (R21, Phase 4c-annotate) —
      free-form agent-readable rationale.
    - ``MCP_PlacementHint`` from ``PartSpec.placement_hint`` (R22, Phase
      4c-text-1) — structured natural-language placement constraint.
      The ``MCP_`` prefix marks it as agent-only per Decision #5; the
      BOM post-processor (``cli.py::export_bom``, 4c-text-2) strips
      ``MCP_*`` columns from CSV output.
    - ``MCP_Criticality`` from ``PartSpec.criticality`` (R23, Phase
      4c-text-2) — placement-priority enum (high/medium/low) consumed
      by ``_place_parts``. Same ``MCP_`` prefix → agent-only.

    ``extra`` (SR-1102/SR-1411): additional ``{name: value}`` properties the
    caller hangs on THIS symbol — the R25 net-intent carrier computed by
    :func:`net_intent_properties`. Emitted hidden like every other custom
    property; an explicit ``part.properties`` key of the same name wins.
    """
    out: list[str] = []
    extras: dict[str, str] = dict(extra or {})
    extras.update(part.properties)
    if part.subsystem and "Subsystem" not in extras:
        extras["Subsystem"] = part.subsystem
    if part.role and "Role" not in extras:
        extras["Role"] = part.role
    if part.purpose and "Purpose" not in extras:
        extras["Purpose"] = part.purpose
    if part.placement_hint and "MCP_PlacementHint" not in extras:
        extras["MCP_PlacementHint"] = part.placement_hint
    if part.criticality and "MCP_Criticality" not in extras:
        extras["MCP_Criticality"] = part.criticality
    if part.decouples and "MCP_Decouples" not in extras:
        extras["MCP_Decouples"] = part.decouples
    # Phase 7a-models: expand the SPICE model passthrough into KiCad's
    # Sim.* instance properties. kicad-cli's spice netlist exporter reads
    # these (hidden) props and emits the matching device line + .include.
    if part.spice:
        extras.update(_sim_properties(part.spice))
    if not extras:
        return ""
    for key in sorted(extras):
        val = extras[key]
        out.append(
            f'{indent}(property "{escape(key)}" "{escape(val)}"\n'
            f"{indent}\t(at {part.at_mm[0]:.4f} {part.at_mm[1]:.4f} 0)\n"
            f"{indent}\t(effects (font (size 1.27 1.27)) (hide yes))\n"
            f"{indent})\n"
        )
    return "".join(out)


def emit_part_symbol(
    part: PartSpec, sheet_uuid: str, catalog: SymbolCatalog,
    *, instance_path: Optional[str] = None,
    instance_project: str = "",
    prop_overrides: Optional[tuple] = None,
    horizontal_fields: bool = False,
    hide_fields: bool = False,
    extra_properties: dict[str, str] | None = None,
) -> str:
    """One ``(symbol …)`` instance block for ``part``.

    ``extra_properties`` (SR-1102/SR-1411): hidden ``{name: value}`` properties to
    add to this instance — the R25 net-intent carrier (see
    :func:`net_intent_properties`). Only the primary unit carries them; the
    coincident ``extra_units`` blocks share the Reference and would duplicate
    every property on re-extract.
    """
    lib_id = part.symbol or default_symbol_for(part.ref, part.footprint)
    # Multi-unit parts place one (symbol …) per used unit, all sharing ``ref``.
    # The unit-1 instance keeps the historical ``sym/<ref>`` seed (byte-identical
    # for every single-unit part); extra units get a unit-suffixed seed so their
    # symbol UUIDs don't collide with unit 1's.
    unit = int(getattr(part, "unit", 1) or 1)
    # ``extra_units`` (op-amp gate + shared V± supply) emit as ADDITIONAL coincident
    # (symbol …) blocks at the same ``at_mm``. Each recurses with its own ``unit`` and
    # an empty ``extra_units`` so it renders only that unit's pins. Joined AFTER the
    # primary block. Empty default ⇒ byte-identical with every single-unit part.
    extra_units = tuple(getattr(part, "extra_units", ()) or ())
    sym_uuid = deterministic_uuid(
        f"sym/{part.ref}" if unit == 1 else f"sym/{part.ref}/u{unit}")
    # Rotation-aware property offsets. For vertical body orientations Reference
    # sits on the right and Value on the left (mirrored across the body, with
    # justify flipping to match) — eliminates the stacked-caption cramping
    # same-side placement produces at screen-fit DPI. Horizontal bodies keep
    # the stacked top/bottom layout.
    #
    # ``prop_overrides`` (optional): ``((ref_x, ref_y, ref_justify),
    # (val_x, val_y, val_justify))`` in WORLD coords. When supplied, it replaces
    # the body-relative default — used by occupancy-aware callers (sch_gd
    # serializer) that place annotations clear of power symbols / labels / wires.
    # Default ``None`` preserves the exact legacy output (build_sch unaffected).
    if prop_overrides is not None:
        (ref_x, ref_y, ref_justify), (val_x, val_y, val_justify) = prop_overrides
    else:
        (ref_prop_off, ref_justify), (val_prop_off, val_justify) = property_offsets(
            part.rotation_deg, catalog.body_bbox(lib_id),
        )
        ref_x = part.at_mm[0] + ref_prop_off[0]
        ref_y = part.at_mm[1] + ref_prop_off[1]
        val_x = part.at_mm[0] + val_prop_off[0]
        val_y = part.at_mm[1] + val_prop_off[1]
    at_str = f"{part.at_mm[0]:.4f} {part.at_mm[1]:.4f} {int(part.rotation_deg)}"
    # KiCad renders a property's text at the symbol's orientation COMBINED with the
    # property's own ``(at … rot)`` (parser models this as ``rot + symbol_rot``). A
    # field stored at angle 0 on a 90°/270°-rotated symbol therefore renders VERTICAL,
    # piling the Reference/Value text across the body and adjacent wires (the corpus-
    # wide value-over-body defect, 2026-06-15). ``horizontal_fields`` counter-rotates
    # the field so the text renders horizontal regardless of body orientation —
    # matching the hand refs and KiCad's own autoplacer.
    #
    # This is a FINAL-EMIT-ONLY cosmetic, defaulting OFF: it changes only the field
    # angle DIGIT, never a position or a wire, so the annotation/wire BBOXES the
    # placement gates score are byte-identical to legacy. The sch_gd serializer turns
    # it on only for the public artifact (mirroring ``center_on_page`` / ``snap_wires``);
    # every internal score-gated serialization leaves it OFF so the refine passes make
    # the same placement decisions they always have (turning it on mid-pipeline reflows
    # placement and was measured to introduce wire lethals — crystal_rotated, 2026-06-15).
    prop_angle = (90 if horizontal_fields and int(part.rotation_deg) % 180 == 90
                  else 0)
    # Scope E: schematic mirror (reflects the symbol to face its consumer). Emitted
    # right after (at …), matching KiCad's own ordering. None ⇒ no line ⇒ output is
    # byte-identical with the pre-mirror pipeline.
    _mir = getattr(part, "mirror", None)
    mirror_str = f"\t\t(mirror {_mir})\n" if _mir in ("x", "y") else ""
    # SR-1742: ``ref_justify``/``val_justify`` are WORLD intent ("justify right" =
    # the text ends at its anchor), but KiCad applies the symbol's rotation and
    # mirror to a field's justification before drawing it. At a combined angle
    # of 180/270 (or under a mirror on the reading axis) the token KiCad draws
    # is the opposite one — a 180° cap's Value written "left of the body,
    # justify right" was drawn running right, across the body ("100nC4").
    # Write the token that KiCad will draw AS the intent — for horizontally
    # drawn fields; a vertical one keeps its token (see emitted_field_justify).
    _sym_mir = _mir if _mir in ("x", "y") else None
    ref_justify = emitted_field_justify(
        ref_justify, field_angle=prop_angle, symbol_rot=part.rotation_deg,
        symbol_mirror=_sym_mir)
    val_justify = emitted_field_justify(
        val_justify, field_angle=prop_angle, symbol_rot=part.rotation_deg,
        symbol_mirror=_sym_mir)

    # Emit one (pin "N" (uuid …)) entry per pin declared on the lib_symbol.
    # KiCad uses these UUIDs to map connectivity back to the symbol definition
    # — missing entries cause `pin_not_connected` errors even when wires touch
    # the pin position. The two-pin-passive shortcut we had was fine for
    # Device:R/C/L but breaks silently on multi-pin ICs.
    # Only the pins KiCad renders for THIS unit — unit N's pins ∪ the unit-0
    # common pins (single-unit parts are unaffected: every pad sits in unit 1/0).
    # Listing a pin that doesn't belong to the emitted unit yields a phantom
    # connection point KiCad can't map back to the symbol body.
    pin_entries = "".join(
        f'\t\t(pin "{escape(num)}" (uuid "{deterministic_uuid(f"pininst/{part.ref}/{num}")}"))\n'
        for num in catalog.pin_numbers(lib_id, unit)
    )

    # Issue SR-316: stamp the PCB-resolved footprint into the symbol's standard
    # ``Footprint`` property so ``kicad-cli sch export bom`` fills the
    # Footprint column (it was blank for every part — the PCB got the land,
    # the symbol never did). Hidden, like KiCad's own default, and anchored at
    # the symbol origin so it never affects placement/annotation scoring (the
    # obstacle-pool parser only registers visible Reference/Value text). An
    # explicit ``part.properties["Footprint"]`` wins — it flows through
    # ``emit_custom_properties`` instead, and stamping here too would emit a
    # duplicate property.
    fp_value = ("" if "Footprint" in part.properties
                else resolved_footprint(part))
    footprint_prop = (
        f'\t\t(property "Footprint" "{escape(fp_value)}"\n'
        f"\t\t\t(at {part.at_mm[0]:.4f} {part.at_mm[1]:.4f} 0)\n"
        f"\t\t\t(effects (font (size 1.27 1.27)) (hide yes))\n"
        f"\t\t)\n"
    ) if fp_value else ""

    path_str = instance_path if instance_path is not None else f"/{sheet_uuid}"
    # Phase 4c-3a R11: ``dnp yes`` flag inside the symbol block crosshatches
    # the part in CAD and downstream BOM tooling. The visible "DNP" text-box
    # callout adjacent to the symbol body is emitted separately (alongside
    # the subsystem boxes) so it travels with the part on every sheet.
    dnp_str = "yes" if part.dnp else "no"
    bom_str = "yes" if in_bom(part, lib_id, catalog) else "no"
    # Coincident extra units (the shared V± supply) hide their duplicate
    # Reference/Value text — the gate unit already shows U1 / LM358, and a second
    # visible copy at the same anchor stacks identical text (label_over_annotation).
    _hide = " (hide yes)" if hide_fields else ""
    primary = (
        f"\t(symbol\n"
        f'\t\t(lib_id "{lib_id}")\n'
        f"\t\t(at {at_str})\n"
        f"{mirror_str}"
        f"\t\t(unit {unit})\n"
        f"\t\t(exclude_from_sim no)\n"
        f"\t\t(in_bom {bom_str})\n"
        f"\t\t(on_board yes)\n"
        f"\t\t(dnp {dnp_str})\n"
        f"\t\t(fields_autoplaced yes)\n"
        f'\t\t(uuid "{sym_uuid}")\n'
        f'\t\t(property "Reference" "{escape(part.ref)}"\n'
        f"\t\t\t(at {ref_x:.4f} {ref_y:.4f} {prop_angle})\n"
        f"\t\t\t(effects (font (size 1.27 1.27)) (justify {ref_justify}){_hide})\n"
        f"\t\t)\n"
        f'\t\t(property "Value" "{escape(part.value)}"\n'
        f"\t\t\t(at {val_x:.4f} {val_y:.4f} {prop_angle})\n"
        f"\t\t\t(effects (font (size 1.27 1.27)) (justify {val_justify}){_hide})\n"
        f"\t\t)\n"
        f"{footprint_prop}"
        f"{emit_custom_properties(part, extra=extra_properties)}"
        f"{pin_entries}"
        f"\t\t(instances\n"
        f'\t\t\t(project "{escape(instance_project)}"\n'
        f'\t\t\t\t(path "{path_str}"\n'
        f'\t\t\t\t\t(reference "{escape(part.ref)}")\n'
        f"\t\t\t\t\t(unit {unit})\n"
        f"\t\t\t\t)\n"
        f"\t\t\t)\n"
        f"\t\t)\n"
        f"\t)"
    )
    if not extra_units:
        return primary
    import dataclasses as _dc
    blocks = [primary]
    # Units whose library-local pins COLLIDE must not be stacked, or KiCad bonds
    # the coincident pins and fuses their nets (SR-658 — the LTM4644's nine rails).
    # Zero offsets (⇒ byte-identical) for the coincident supply-unit pattern.
    offsets = unit_world_offsets(part, catalog)
    for u in extra_units:
        if int(u) == unit:
            continue
        sub = _dc.replace(part, unit=int(u), extra_units=())
        dx, dy = offsets.get(int(u), (0.0, 0.0))
        if dx or dy:
            sub = _dc.replace(sub, at_mm=(part.at_mm[0] + dx, part.at_mm[1] + dy))
        # No prop_overrides for the supply stub — its Reference/Value share the
        # gate's annotation; let the body-relative default place them (they sit on
        # the coincident anchor, harmless). Pass through the cosmetic flags.
        blocks.append(emit_part_symbol(
            sub, sheet_uuid, catalog,
            instance_path=instance_path, instance_project=instance_project,
            prop_overrides=None, horizontal_fields=horizontal_fields,
            hide_fields=True))
    return "\n".join(blocks)


def emit_no_connect(pos: tuple[float, float], uuid: str) -> str:
    """Emit a ``(no_connect …)`` marker at ``pos``.

    KiCad treats unused IC pins as ERC errors by default (``pin_not_connected``).
    The accepted convention to silence that is a no-connect marker on the pin —
    it asserts intent ("this pin is intentionally left floating"). We place one
    on every part pin the spec doesn't assign to a net.
    """
    return (
        f"\t(no_connect\n"
        f"\t\t(at {pos[0]:.4f} {pos[1]:.4f})\n"
        f'\t\t(uuid "{uuid}")\n'
        f"\t)"
    )


# SR-1799: a KiCad directive label's direction is NOT its ``(at … angle)`` alone.
# Measured off ``kicad-cli sch export svg`` (KiCad 10.0.0): angle 0 and 180 both
# draw the flag UP and 90/270 both draw it LEFT; ``(justify right …)`` is what
# mirrors it (DOWN / RIGHT). So the four directions are (angle, h-justify):
NETCLASS_FLAG_ORIENT: dict[str, tuple[int, str]] = {
    "up": (0, "left"),
    "down": (0, "right"),
    "left": (90, "left"),
    "right": (90, "right"),
}
# Drawn ink, measured off the same SVG: a 2.54 mm stem from the anchor, then a
# circle of radius 0.508 mm centred on the stem's end.
NETCLASS_FLAG_LENGTH_MM = 2.54
NETCLASS_FLAG_RADIUS_MM = 0.508


def emit_netclass_flag(netclass: str, pos: tuple[float, float], uuid: str,
                       direction: str = "up") -> str:
    """A KiCad ``(netclass_flag …)`` directive label assigning ``netclass``.

    KiCad 10 reads the class from the label's ``Netclass`` FIELD — the label's
    own text is ignored (KiCad saves it as ``""``). The pre-SR-1799 legacy writer
    put the class in the text and emitted no field, which KiCad loaded as a
    class-less flag: the netlist said ``(class "Default")`` and the text drew
    on the sheet. The field is hidden: the flag's lollipop is the visible cue,
    and the class name would be one more text box to keep clear of the ink.
    """
    rot, just = NETCLASS_FLAG_ORIENT[direction]
    x, y = pos
    return (
        f'\t(netclass_flag ""\n'
        f"\t\t(length {NETCLASS_FLAG_LENGTH_MM})\n"
        f"\t\t(shape round)\n"
        f"\t\t(at {x:.4f} {y:.4f} {rot})\n"
        f"\t\t(effects (font (size 1.27 1.27)) (justify {just} bottom))\n"
        f'\t\t(uuid "{uuid}")\n'
        f'\t\t(property "Netclass" "{escape(netclass)}"\n'
        f"\t\t\t(at {x:.4f} {y:.4f} 0)\n"
        f"\t\t\t(hide yes)\n"
        f"\t\t\t(effects (font (size 1.27 1.27) (italic yes)) (justify left))\n"
        f"\t\t)\n"
        f"\t)"
    )


def emit_junction(pos: tuple[float, float], uuid: str) -> str:
    return (
        f"\t(junction\n"
        f"\t\t(at {pos[0]:.4f} {pos[1]:.4f})\n"
        f"\t\t(diameter 0)\n"
        f"\t\t(color 0 0 0 0)\n"
        f'\t\t(uuid "{uuid}")\n'
        f"\t)"
    )

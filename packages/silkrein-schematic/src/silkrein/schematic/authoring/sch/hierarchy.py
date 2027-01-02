"""Phase 4b-3 — hierarchical sheet synthesis.

Partitions parts by ``PartSpec.sheet`` and emits one
``<sheet>.kicad_sch`` per distinct sheet name plus a root sheet
referencing each sub-sheet. Cross-sheet nets become global or
hierarchical labels per ``NetSpec.net_style`` (4c-3a R0/R9).

Out of scope (see design/_archive/phase_4b_3_scope.md): nested hierarchies, bus
labels, per-sheet layout tuning, extractor support.
"""
from __future__ import annotations

import warnings as _warnings
from collections.abc import Callable
from pathlib import Path
from typing import Optional

from silkrein.core import build_status
from silkrein.core.authoring.pcb.spec_model import (
    CircuitSpec,
    NetSpec,
    PartSpec,
)
from silkrein.core.sch_build_error import SchematicBuildError
from silkrein.parts.authoring.pcb.cluster_parse import clusters_on_sheet

from ..trace_solver.label_placement import (
    LabelDecision,
    LabelPolicy,
    _try_directions,
)
from ..trace_solver.mst_pair_solver import _is_power_net
from .board_blocks import board_blocks_on_sheet
from .constants import KICAD_SCH_FORMAT_VERSION
from .emit import emit_global_label, emit_junction, emit_label, emit_wire_segment, escape
from .partition import categorize_sheet
from .power_symbols import power_symbol_for
from .root_layout import (
    CAPTION_FONT_MM,
    ROW_GAP,
    order_sub_sheets,
    plan_root_layout,
)
from .root_wires import plan_root_wires, root_label_anchor
from .sheet_files import refuse_sheet_named_as_project
from .sheets_block import block_page_order, narrow_sheets_block, sheet_title
from .uuids import (
    deterministic_uuid,
    sheet_file_uuid,
    sheet_instance_uuid,
    sheet_uuid_for,
)

# Phase 4d-trace-tighten-4: justify direction map. ``_try_directions``
# returns one of ``"x+" / "x-" / "y+" / "y-"`` — KiCad ``(label …)``
# only takes ``left|right|top|bottom`` for justify. Map cardinals onto
# the KiCad justify so the chosen direction shows in the right gutter
# of the rail anchor. ``"x+"`` (text extends rightward) → ``"left"``
# justify (anchor on the left edge of the text glyph string).
_DIR_TO_JUSTIFY: dict[str, str] = {
    "x+": "left",
    "x-": "right",
    "y+": "left",
    "y-": "right",
}


def _partition_by_sheet(circuit: CircuitSpec) -> dict[Optional[str], list[PartSpec]]:
    """Group parts by their ``sheet`` field. ``None`` keys the root bucket."""
    out: dict[Optional[str], list[PartSpec]] = {}
    for p in circuit.parts:
        out.setdefault(p.sheet, []).append(p)
    return out


def _cross_sheet_nets(
    circuit: CircuitSpec, part_sheet: dict[str, Optional[str]],
) -> dict[str, set[str]]:
    """Return ``{net_name: {sheet_names}}`` for nets whose nodes span >1 sheet.

    Power-symbol nets (GND / +3V3 / …) are excluded — KiCad treats ``power:*``
    symbols as globally connected across the hierarchy, so they don't need
    hierarchical labels. A cross-sheet signal net gets a matching
    ``(hierarchical_label …)`` on each participating sheet plus a
    ``(pin …)`` on the root's ``(sheet …)`` block.
    """
    result: dict[str, set[str]] = {}
    for net in circuit.nets:
        if power_symbol_for(net.name):
            continue
        sheets = {part_sheet.get(ref) for (ref, _pad) in net.nodes}
        # Drop the ``None`` bucket from the spanning check — single-node
        # external interface nets (VIN with one node on one sheet) aren't
        # cross-sheet, just external-interface, and the scaffold leaves
        # those as plain labels (isolated_pin_label warning expected).
        named = {s for s in sheets if s is not None}
        if len(named) > 1:
            result[net.name] = named
    return result


def _cross_cluster_nets(
    circuit: CircuitSpec, part_cluster: dict[str, Optional[str]],
) -> set[str]:
    """Return the set of net names whose nodes span >1 cluster.

    Analog of :func:`_cross_sheet_nets` at the cluster level. Used by
    the cluster-local routing pass (default-off via
    ``use_cluster_local_routing``) to force inter-cluster nets to the
    label strategy — keeps drawn wires within cluster boundaries and
    lets the trace solver scope its obstacle search to one cluster
    at a time. See ``design/phase_4_cluster_local_routing_scope.md``.

    Power-symbol nets (GND / +3V3 / …) are excluded — they emit
    power_symbols at every consumer, no drawn cross-cluster wire is
    ever attempted regardless of clustering.
    """
    result: set[str] = set()
    for net in circuit.nets:
        if power_symbol_for(net.name):
            continue
        clusters = {part_cluster.get(ref) for (ref, _pad) in net.nodes}
        named = {c for c in clusters if c is not None}
        if len(named) > 1:
            result.add(net.name)
    return result


def _subset_circuit_for_sheet(
    circuit: CircuitSpec, sheet_name: str, part_sheet: dict[str, Optional[str]],
) -> CircuitSpec:
    """Return a CircuitSpec containing only parts on ``sheet_name`` plus the
    slice of each net that lands on those parts.

    A net whose nodes touch this sheet gets a ``NetSpec`` with only the
    local nodes. Nets whose nodes don't touch this sheet are dropped.
    """
    parts = [p for p in circuit.parts if p.sheet == sheet_name]
    local_refs = {p.ref for p in parts}
    nets: list[NetSpec] = []
    for net in circuit.nets:
        local_nodes = [(r, pad) for (r, pad) in net.nodes if r in local_refs]
        if local_nodes:
            nets.append(NetSpec(name=net.name, nodes=local_nodes))
    return CircuitSpec(parts=parts, nets=nets)


def _endpoint_key(node) -> str | None:
    """``[ref, pad]`` → the ``"<ref>/<pad>"`` spelling R25 validates against."""
    if isinstance(node, (list, tuple)) and len(node) == 2:
        return f"{node[0]}/{node[1]}"
    return None


def _narrow_net_endpoints(net: dict, local_nodes: list) -> dict:
    """Project one net dict onto ``local_nodes`` — nodes AND the R25 endpoint
    fields ``driver`` / ``consumers`` (SR-1085).

    ``driver`` and ``consumers`` name endpoints *of this net*, so they are
    subsets of ``nodes`` and must be partitioned by the same map that
    partitions ``nodes``. Splatting the parent net over a narrowed node list
    (``{**net, "nodes": local_nodes}``) left a driver that lives on another
    sheet attached to this fragment, which ``parse_spec``'s R25 rejects on the
    sch_gd re-parse — ``build_project`` raised on any auto-split dict spec
    carrying a driver.

    Dropping the fields wholesale (what the legacy ``_subset_circuit_for_sheet``
    does, since it rebuilds a bare ``NetSpec``) would lose the driver from the
    design entirely. Narrowing keeps it on exactly the fragment whose partition
    contains the driving pin, so each sheet says only what is true there — no
    local driver on the sheets that do not drive.

    ⚠ This docstring used to justify that choice by asserting that
    :func:`~..sch_extractor.extract_multi_sheet_spec` "re-merges same-name nets
    across sheets by *union*, so a per-fragment projection round-trips to the
    original driver/consumers". **That round-trip did not exist** (SR-1102): the
    extractor's ``per_sheet_nets`` tuples never carried ``driver`` /
    ``consumers`` at all, so a multi-sheet re-extract returned neither, and even
    the single-sheet path merged consumers last-writer-wins rather than by
    union. SR-1102 made the extractor carry both and union the consumers, so the
    claim is now true — but the design never depended on it. ``driver`` is
    consumed **in-process** by ``sch_gd/layer3_judgment/grouping.py`` (upstream/
    downstream block ordering) and ``detectors.py``; per-fragment narrowing
    yields the correct per-sheet flow whether or not anything re-merges later.
    The sheet-pin ``input``/``output`` shape is unaffected either way: it is
    derived at the parent level from the FULL circuit (see the R25 block in
    :func:`build_multi_sheet_project`), not from the sub-spec.
    """
    local_eps = {k for k in (_endpoint_key(n) for n in local_nodes) if k}
    out = {**net, "nodes": local_nodes}
    if isinstance(out.get("direction"), dict):
        # #155: a per-sheet direction is a statement about the ports, which the
        # parent draws from the FULL circuit; one sheet's slice has no use for it.
        del out["direction"]
    driver = net.get("driver")
    if driver is not None and str(driver) not in local_eps:
        out.pop("driver", None)
    consumers = net.get("consumers")
    if consumers:
        kept = [c for c in consumers if str(c) in local_eps]
        if kept:
            out["consumers"] = kept
        else:
            out.pop("consumers", None)
    return out


def _subset_spec_dict_for_sheet(
    spec: dict, sheet_name: str, part_sheet: dict[str, str | None],
) -> dict:
    """Dict-spec twin of :func:`_subset_circuit_for_sheet` (SR-706).

    ``engine="sch_gd"`` needs the JSON spec, not a ``CircuitSpec`` — ``run_on_spec``
    reads ``_lib_symbols`` (and the placement/motif hints) off the dict, none of
    which survive the ``CircuitSpec`` round-trip. So the hierarchy path subsets the
    ORIGINAL dict per sheet rather than reconstructing one.

    Top-level keys other than ``parts``/``nets`` are carried through verbatim, so
    ``_lib_symbols`` and ``board`` reach every sub-sheet. Per-net keys are carried
    through too, except the endpoint-valued ``driver``/``consumers``, which are
    projected onto this sheet's partition — see :func:`_narrow_net_endpoints` — and the
    keys that name something on another sheet (:func:`_without_names_elsewhere`,
    :func:`~.board_blocks.board_blocks_on_sheet`).
    """
    parts = [p for p in spec.get("parts", [])
             if part_sheet.get(str(p.get("ref"))) == sheet_name]
    local_refs = {str(p.get("ref")) for p in parts}
    nets = []
    for net in spec.get("nets", []):
        local_nodes = [n for n in net.get("nodes", []) if str(n[0]) in local_refs]
        if local_nodes:
            nets.append(_narrow_net_endpoints(net, local_nodes))
    parts, nets = _without_names_elsewhere(spec, parts, nets)
    sub = {**{k: v for k, v in spec.items() if k not in ("parts", "nets")},
           "parts": parts, "nets": nets, **board_blocks_on_sheet(spec, parts, nets)}
    if "clusters" in spec:       # #365: this sheet's clusters, narrowed to its parts
        sub["clusters"] = clusters_on_sheet(spec["clusters"], local_refs)
    if spec.get("annotations"):
        at = block_page_order(spec, part_sheet) or {}
        pages = dict.fromkeys(part_sheet.get(str(p.get("ref"))) for p in spec.get("parts", []))
        first = min(pages, key=lambda page: at.get(page, len(at)), default=None)
        sub["annotations"] = _notes_on_sheet(
            spec["annotations"], local_refs, first=sheet_name == first)
    return narrow_sheets_block(sub, spec, sheet_name, part_sheet)       # #364


def _without_names_elsewhere(
    spec: dict, parts: list[dict], nets: list[dict],
) -> tuple[list[dict], list[dict]]:
    """``parts`` and ``nets`` of one sheet without the ``decouples`` and ``diff_pair_with``
    whose target is on another sheet (#1156): the parse of the slice would refuse the name as
    unknown. The whole spec keeps both, and the board is laid out from that. A name the whole
    spec does not have either stays, for the parse to refuse."""
    def cut(entries: list[dict], field: str, gone: set[str]) -> list[dict]:
        return [{k: v for k, v in e.items() if k != field} if named(e, field) in gone else e
                for e in entries]

    def named(entry: dict, field: str) -> str:
        said = str(entry.get(field))
        return said.split(".", 1)[0] if field == "decouples" else said      # "U1.5": part U1

    def away(everywhere: list[dict], here: list[dict], key: str) -> set[str]:
        return {str(e.get(key)) for e in everywhere} - {str(e.get(key)) for e in here}

    return (cut(parts, "decouples", away(spec.get("parts", []), parts, "ref")),
            cut(nets, "diff_pair_with", away(spec.get("nets", []), nets, "name")))


def _notes_on_sheet(raw, local_refs: set[str], *, first: bool) -> list:
    """The ``annotations`` of one page (#1006). A note ``about`` parts goes where they are, and
    names the ones on that page. A note on the whole circuit, with neither parts nor a position,
    stands once, on the ``first`` page. A note with only a position is on every page, as before."""
    out = []
    for note in raw if isinstance(raw, list) else ():
        about = note.get("about") if isinstance(note, dict) else None
        if about and isinstance(about, list):
            here = [r for r in about if r in local_refs]
            out += [{**note, "about": here}] if here else []
        elif first or not isinstance(note, dict) or note.get("at_mm") is not None:
            out.append(note)          # a malformed one is left for the parse to refuse
    return out


def _partition_draw_by_sheet(
    draw, part_sheet: dict[str, str | None],
) -> tuple[dict[str, list[int]], list[dict]]:
    """SR-2432: which sheet each spec ``draw`` entry runs on.

    ``_subset_spec_dict_for_sheet`` carries ``draw`` verbatim to every sub-sheet,
    so each sheet's run received every other sheet's entries and declined them
    one by one (``'R2' is not a part in the spec``). An entry belongs to the
    sheet of the parts it names (:func:`draw_entry_refs`): the placed part and
    its reference, a chain's anchor and every part it poses or wires ``to``.

    Returns ``({sheet: [spec indices, in list order]}, declined)`` where
    ``declined`` holds a report row (the shape of ``draw.entries[i]``, plus
    ``sheet``) for every entry no sheet can run: one whose parts span two
    sheets — a pose is resolved on one sheet, and the reason names each part's
    sheet — or one that names no part of the spec at all. Refs the spec does
    not have are left to the sheet's own run, which declines them by name.
    """
    from ..sch_gd.draw_report import _entry_shape, draw_entry_refs
    by_sheet: dict[str, list[int]] = {}
    declined: list[dict] = []
    for i, entry in enumerate(draw if isinstance(draw, list) else []):
        refs = draw_entry_refs(entry)
        on_sheet = [(r, part_sheet[r]) for r in refs
                    if r in part_sheet and part_sheet[r] is not None]
        sheets = sorted({s for _r, s in on_sheet})
        verb, ref = _entry_shape(entry)
        if len(sheets) == 1:
            by_sheet.setdefault(sheets[0], []).append(i)
            continue
        if sheets:
            where = ", ".join(f"{r} on {s!r}" for r, s in on_sheet)
            why = (f"parts span sheets {sheets} — {where}; a draw entry is resolved "
                   "on one sheet, so name parts of one sheet only")
        else:
            why = (f"names no part of the spec (refs: {refs})"
                   if refs else "names no part (not a 'place' or 'anchor'/'chain' entry; "
                   "a 'rail' entry names a net, so it runs on a one-sheet spec only)")
        declined.append({"index": i, "verb": verb, "ref": ref,
                         "sheet": on_sheet[0][1] if on_sheet else None,
                         "decision": "declined", "rationale": why})
    return by_sheet, declined


def _with_sheet_draw(sub_spec: dict, draw, indices: list[int]) -> dict:
    """SR-2432: ``sub_spec`` with this sheet's slice of the spec's ``draw`` list —
    the key is dropped when the sheet has no entry, so that sheet's run is the
    no-``draw`` run. A spec without ``draw`` is returned untouched."""
    if not isinstance(draw, list) or "draw" not in sub_spec:
        return sub_spec
    out = {k: v for k, v in sub_spec.items() if k != "draw"}
    if indices:
        out["draw"] = [draw[i] for i in indices]
    return out


def _cross_sheet_pwr_flag_overrides(
    circuit: CircuitSpec, part_sheet: dict[str, str | None], lib_symbols: dict,
) -> dict[str, dict[str, bool]]:
    """``{sheet: {net: pwr_flag}}`` — the PWR_FLAG decision for nets that span
    sheets, made ONCE on the whole circuit (SR-1863).

    Each sub-sheet is its own sch_gd run on its own slice of the netlist, and
    ``classify_pwr_flag_nets`` asked that slice "is this net driven?". A net
    whose driver sits on another sheet looked undriven on every sheet that only
    consumes it: ``QSPI_SCLK`` on the flash sheet, ``RUN`` on the MCU sheet,
    ``+3V3`` on a sheet without its regulator. Each of those got a PWR_FLAG,
    and a PWR_FLAG is a power output — against the real driver that is an ERC
    ``pin_to_pin`` error, and two sheets flagging one net is the same error
    between the two flags.

    So the question is asked of the WHOLE net, and the answer is written into
    each sheet's slice as an explicit ``NetSpec.pwr_flag``:

    * driven somewhere, or needing no flag at all ⇒ ``False`` on every sheet;
    * needing one ⇒ ``True`` on ONE elected sheet, ``False`` on the others.
      The owner is the first sheet (sorted) holding one of the net's sink pins
      (``power_in`` / ``input``), else the first sheet the net touches.

    Left to the existing machinery, so their emit is unchanged: a net confined
    to one sheet (its slice IS the whole net); an author's ``pwr_flag: false``;
    and an undriven net drawn with power symbols (GND, VCC), whose flag the
    serializer places and ``power_flag_owner`` already elects one sheet for.

    Returns ``{}`` when the symbols cannot be resolved here — the sub-sheet
    builds then raise their own targeted error.
    """
    from ..sch_gd._util import _catalog_for, _lib_id
    from .pwr_flag_completeness import classify_pwr_flag_nets
    try:
        catalog = _catalog_for(circuit, lib_symbols)
    except Exception:
        return {}
    part_of = {}
    for part in circuit.parts:
        part_of.setdefault(part.ref, part)

    def _pin_type_of(ref: str, pad: str):
        part = part_of.get(ref)
        if part is None:
            return None
        try:
            return catalog.pin_type(_lib_id(part), pad)
        except Exception:
            return None

    decision = classify_pwr_flag_nets(circuit.nets, _pin_type_of)
    out: dict[str, dict[str, bool]] = {}
    for net in circuit.nets:
        # Not ``_cross_sheet_nets``: that map leaves the rails out, and a rail
        # whose regulator is on another sheet is half of what this is for.
        touching = sorted({part_sheet.get(r) for (r, _p) in net.nodes
                           if part_sheet.get(r) is not None})
        explicit = getattr(net, "pwr_flag", None)
        if len(touching) < 2 or explicit is False:
            continue
        power_drawn = power_symbol_for(net.name) is not None
        needs = net.name in decision.need
        if power_drawn and (explicit is True or net.name not in decision.driven):
            continue
        owner = None
        if needs:
            sinks = sorted({part_sheet.get(r) for (r, pad) in net.nodes
                            if part_sheet.get(r) is not None
                            and _pin_type_of(r, str(pad)) in ("power_in", "input")})
            owner = (sinks or touching)[0]
        for sheet in touching:
            out.setdefault(sheet, {})[net.name] = (sheet == owner)
    return out


def _emit_root_sheet_block(
    sheet_name: str, sheet_filename: str,
    *, at: tuple[float, float], size: tuple[float, float],
    instance_uuid: str, pins: list[tuple[str, str, str, tuple[float, float]]],
    project_name: str, root_uuid: str, page: int,
) -> str:
    """One ``(sheet …)`` block on the root ``.kicad_sch``.

    ``pins`` = ``[(net_name, shape, side, (x, y))]`` — one per hierarchical
    net on this sub-sheet, on the box's ``"left"`` or ``"right"`` edge at the
    point :mod:`.root_wires` planned (#153; every pin used to sit on the right
    edge). The pin's name is printed inside the box either way.
    """
    x, y = at
    w, h = size
    sheet_name_anchor_y = y - 0.7116
    sheet_file_anchor_y = y + h + 0.2166
    pin_lines: list[str] = []
    for name, shape, side, (pin_x, pin_y) in pins:
        pin_uuid = deterministic_uuid(
            f"sheetpin/{project_name}/{sheet_name}/{name}"
        )
        angle, justify = (0, "right") if side == "right" else (180, "left")
        pin_lines.append(
            f'\t\t(pin "{escape(name)}" {shape}\n'
            f"\t\t\t(at {pin_x:.4f} {pin_y:.4f} {angle})\n"
            f'\t\t\t(uuid "{pin_uuid}")\n'
            f"\t\t\t(effects (font (size 1.27 1.27)) (justify {justify}))\n"
            f"\t\t)"
        )
    pins_str = "\n".join(pin_lines)
    trailing_pins = ("\n" + pins_str) if pins_str else ""
    return (
        f"\t(sheet\n"
        f"\t\t(at {x:.4f} {y:.4f})\n"
        f"\t\t(size {w:.4f} {h:.4f})\n"
        f"\t\t(exclude_from_sim no)\n"
        f"\t\t(in_bom yes)\n"
        f"\t\t(on_board yes)\n"
        f"\t\t(dnp no)\n"
        f"\t\t(fields_autoplaced yes)\n"
        f"\t\t(stroke (width 0.1524) (type solid))\n"
        f"\t\t(fill (color 0 0 0 0.0000))\n"
        f'\t\t(uuid "{instance_uuid}")\n'
        f'\t\t(property "Sheetname" "{escape(sheet_name)}"\n'
        f"\t\t\t(at {x:.4f} {sheet_name_anchor_y:.4f} 0)\n"
        f"\t\t\t(effects (font (size 1.27 1.27)) (justify left bottom))\n"
        f"\t\t)\n"
        f'\t\t(property "Sheetfile" "{escape(sheet_filename)}"\n'
        f"\t\t\t(at {x:.4f} {sheet_file_anchor_y:.4f} 0)\n"
        f"\t\t\t(effects (font (size 1.27 1.27)) (justify left top))\n"
        f"\t\t)"
        f"{trailing_pins}\n"
        f"\t\t(instances\n"
        f'\t\t\t(project ""\n'
        f'\t\t\t\t(path "/{root_uuid}"\n'
        f'\t\t\t\t\t(page "{page}")\n'
        f"\t\t\t\t)\n"
        f"\t\t\t)\n"
        f"\t\t)\n"
        f"\t)"
    )


def _emit_root_caption(
    text: str, at: tuple[float, float], *, project_name: str, sheet_name: str, line: int,
) -> str:
    """One caption line under a sheet box on the root (SR-2435): plain
    ``(text …)``, top-left anchored, 1.27 mm font, deterministic UUID."""
    uuid = deterministic_uuid(f"rootcaption/{project_name}/{sheet_name}/{line}")
    return (
        f'\t(text "{escape(text)}"\n'
        f"\t\t(at {at[0]:.4f} {at[1]:.4f} 0)\n"
        f"\t\t(effects (font (size {CAPTION_FONT_MM} {CAPTION_FONT_MM})) (justify left top))\n"
        f'\t\t(uuid "{uuid}")\n'
        f"\t)"
    )


def _build_root_sch(
    out_path: Path,
    *,
    root_uuid: str,
    project_name: str,
    sub_sheets: list[dict],
    use_trace_solver: bool = False,
    bare_net_names: bool = True,
    dress: Callable[[dict], list[str]] | None = None,
    row_gap: float = ROW_GAP,
) -> dict:
    """Emit the project-level root ``.kicad_sch``.

    ``sub_sheets`` items: ``{name, filename, instance_uuid, pins,
    part_count, part_roles, category, spec_order, parts, global_nets,
    cross_sheet_nets, power_nets}`` — ``pins = [(net_name, shape)]`` carries
    hierarchical-label entries only; globals are not on this list. The last
    five keys are SR-2435's and optional: a caller that omits them gets the
    category/name order and a caption that says ``N parts`` / ``nets: none``.

    SR-2435: the page order, the grid, the paper and the captions come from
    :mod:`.root_layout` — spec order of first appearance (then category,
    then name; an authored sheet's ``_pN`` pages adjacent), a row-major grid
    of 2 or 3 columns on the smallest paper that fits, two ``(text …)`` lines
    under each box naming its lead parts and the nets it shares. Page numbers
    follow that order (root = 1). The old 3×2 category-slot grammar on A3 is
    gone: it categorised every auto-split page on its own and stacked them.

    #153: a root with hierarchical pins is planned by :mod:`.root_wires`
    instead — up to four sheets in one row, each pin on the box edge that
    faces the net's other sheets, the boxes reordered when that draws fewer
    wire segments, and the SR-1997 name flag hung on a stub beside its wire
    rather than on a sheet pin. A root with no hierarchical pin is unchanged.

    Phase 4d-trace-tighten-4: when ``use_trace_solver=True``, the
    per-rail root-sheet label emission consults
    :class:`LabelPolicy` per cross-sheet rail. Power rails resolve to
    ``POWER_SYMBOLS_ONLY`` (no root-sheet label — per-pin power symbols
    on each sub-sheet provide the by-name binding). Signal rails
    resolve to ``SINGLE_LABEL`` (one label at the first sub-sheet pin
    anchor, with direction picked from :func:`_try_directions` against
    sheet-box bboxes). Sub-sheet hier_label / global_label emission is
    untouched; only the root-sheet rail labels respond.

    ``bare_net_names`` (SR-1997, default on — ``build_multi_sheet_project``
    passes its ``bare_sheet_local_net_names``) draws a ``(global_label …)``
    on each root-sheet rail. The rail is a ``net_style="hierarchical"`` net:
    sheet pins + hierarchical labels on the sub-sheets, one wire between the
    pins on the root. KiCad names such a net by the highest-priority label
    on it; with a LOCAL label or none at all on the root, the net came out
    ``/NAME`` while the board — netclasses, DRU rules, pours, every by-name
    consumer — says ``NAME`` (``--schematic-parity``: ``net_conflict`` on
    every pad). A
    global label outranks sheet pins, hierarchical and local labels in
    KiCad's driver order, so with one on the root wire KiCad calls the net
    ``NAME`` — the one name the board already carries — and the sub-sheets
    keep the ports the author asked for. ``False`` draws no root label on
    the solver-off path (SR-2435: a local label there is ``label_dangling``)
    and a local one on the solver path — KiCad's sheet-path name either way
    — for a caller who asked for sheet-path names.

    ``dress`` (#719) may change the captions and the paper of the planned layout and
    returns further items for the page; ``row_gap`` makes room for its captions.

    Returns ``{ok, path, bytes, sheet_uuid, sub_sheet_count, rail_decisions,
    paper, order, reordered, wire_crossings, flags_on_wire,
    pages: {sheet_name: page_number}}``.
    """
    out = Path(out_path)

    # Hierarchical pins: with the R9 default (globals) there are none and the
    # root carries neither pins nor wires. With some, :mod:`.root_wires` (#153)
    # decides the grid, the edge each pin sits on and the wires between them.
    all_net_names = sorted({
        name for sub in sub_sheets for (name, _shape) in sub.get("pins", [])
    })
    ordered = order_sub_sheets(sub_sheets)
    wire_plan = (plan_root_wires(ordered, flags=bare_net_names and not use_trace_solver,
                                 row_gap=row_gap)
                 if all_net_names else None)
    layout = wire_plan["layout"] if wire_plan else plan_root_layout(
        ordered, row_gap=row_gap)
    more = dress(layout) if dress else []
    boxes: list[dict] = layout["boxes"]

    sheet_blocks: list[str] = []
    caption_lines: list[str] = []
    pages: dict[str, int] = {}
    for i, b in enumerate(boxes):
        page = i + 2
        pages[b["name"]] = page
        pin_entries = [
            (name, shape, *wire_plan["pins"][b["name"]][name])
            for (name, shape) in b.get("pins", [])
        ]
        sheet_blocks.append(_emit_root_sheet_block(
            b["name"], b["filename"],
            at=b["at"], size=(b["box_w"], b["box_h"]),
            instance_uuid=b["instance_uuid"],
            pins=pin_entries,
            project_name=project_name,
            root_uuid=root_uuid,
            page=page,
        ))
        for k, (text, at) in enumerate(zip(b["caption"], b["caption_at"], strict=True)):
            caption_lines.append(_emit_root_caption(
                text, at, project_name=project_name, sheet_name=b["name"], line=k,
            ))

    # Cross-sheet wires + labels on the root, for hierarchical_label nets:
    # the segments and junctions :mod:`.root_wires` planned (#153; SR-2435 drew
    # a pin-to-pin chain through the gutter right of each box). With the R9
    # default (globals) this loop is a no-op.
    #
    # Phase 4d-trace-tighten-4: with ``use_trace_solver=True``, per-rail
    # label emission is gated by :class:`LabelPolicy`. Power rails
    # short-circuit to ``POWER_SYMBOLS_ONLY`` (no label, but cross-
    # sheet wires still drawn so visualisation stays connected). Signal
    # rails resolve to ``SINGLE_LABEL`` with a cleared cardinal picked
    # against the sheet-box bboxes — same algorithm the sub-sheet path
    # uses. Sheet-box bboxes act as obstacle_bboxes for ``_try_directions``
    # so a rail label reads as "net at the seam between sheets" instead
    # of "label glued to a sheet's body".
    sheet_box_bboxes: list[tuple[float, float, float, float]] = [
        (b["at"][0], b["at"][1], b["at"][0] + b["box_w"], b["at"][1] + b["box_h"])
        for b in boxes
    ]
    wire_lines: list[str] = []
    label_lines: list[str] = []
    rail_decisions: list[LabelDecision] = []

    def _root_label(text: str, pos: tuple[float, float], uid: str, *,
                    justify: str) -> str:
        # SR-1997: the global label is what makes KiCad name the rail bare (see
        # the docstring). Its shape is an ERC pin type against the sheet pins
        # on the same wire, and the label is a name, not a port: bidirectional
        # pairs with an input and an output sheet pin alike (output/output
        # would be an ERC error).
        if not bare_net_names:
            return emit_label(text, pos, uid, justify=justify)
        return emit_global_label(text, pos, uid, shape="bidirectional",
                                 justify=justify)

    for net_name in all_net_names:
        segments = wire_plan["wires"][net_name]
        # Cross-sheet rail wires are connectivity, independent of the
        # label-emission decision: drawn under both solver-on and solver-off.
        wire_lines.extend(
            emit_wire_segment(p1, p2, deterministic_uuid(
                f"rootwire/{project_name}/{net_name}/"
                f"{p1[0]:.4f},{p1[1]:.4f}/{p2[0]:.4f},{p2[1]:.4f}"))
            for (p1, p2) in segments)
        wire_lines.extend(
            emit_junction(p, deterministic_uuid(
                f"rootjunction/{project_name}/{net_name}/{p[0]:.4f},{p[1]:.4f}"))
            for p in wire_plan["junctions"][net_name])
        if not segments:
            continue
        flag = wire_plan["flags"].get(net_name)
        positions = [flag["at"] if flag else root_label_anchor(segments)]

        if use_trace_solver:
            # Per-rail policy: power → no label, signal → SINGLE_LABEL.
            if _is_power_net(net_name):
                rail_decisions.append(LabelDecision(
                    net_name=net_name,
                    policy=LabelPolicy.POWER_SYMBOLS_ONLY,
                ))
                continue
            anchor = positions[0]
            chosen = _try_directions(
                anchor, len(net_name), sheet_box_bboxes,
                preferred_first="x+",
            )
            if chosen is None:
                # Defensive: every cardinal collided with a sheet box.
                # Fall back to "x+" — same default the legacy path used.
                _warnings.warn(
                    f"root rail label {net_name!r} couldn't find clear "
                    "direction against sheet-box bboxes; falling back to x+",
                    UserWarning, stacklevel=2,
                )
                chosen = "x+"
            rail_decisions.append(LabelDecision(
                net_name=net_name,
                policy=LabelPolicy.SINGLE_LABEL,
                anchor=anchor,
                direction=chosen,
            ))
            label_lines.append(_root_label(
                net_name, anchor,
                deterministic_uuid(f"rootlabel/{project_name}/{net_name}"),
                justify=_DIR_TO_JUSTIFY.get(chosen, "left"),
            ))
        elif bare_net_names:
            # Solver-off path. SR-2435 dropped the local ``(label …)`` this
            # path put at the first pin: KiCad's ``ercCheckLabels`` flags a
            # local label whose subgraph holds only sheet pins (no symbol
            # pin) as ``label_dangling`` — an ERC ERROR on every
            # hierarchical root — and the sheet pins already print the name.
            # SR-1997 needs a label on this wire all the same, a GLOBAL one:
            # without it KiCad names the net by sheet path (``/NAME``) while
            # the board says ``NAME``. A global label is not checked as
            # dangling against sheet pins (measured: 0 ERC errors), so the
            # page stays ERC-clean and the net comes out bare.
            label_lines.append(_root_label(
                net_name, positions[0],
                deterministic_uuid(f"rootlabel/{project_name}/{net_name}"),
                justify="left",
            ))
        # else: no root label (SR-2435) — the sheet-path-name opt-out.

    lines: list[str] = []
    lines.append("(kicad_sch")
    lines.append(f"\t(version {KICAD_SCH_FORMAT_VERSION})")
    lines.append('\t(generator "kicad_mcp")')
    lines.append('\t(generator_version "0.2")')
    lines.append(f'\t(uuid "{root_uuid}")')
    # SR-2435: smallest landscape paper the grid fits (was a fixed A3).
    lines.append(f'\t(paper "{layout["paper"]}")')
    lines.append("\t(lib_symbols)")
    lines.extend(wire_lines)
    lines.extend(label_lines)
    lines.extend(caption_lines)
    lines.extend(sheet_blocks)
    lines.extend(more)
    lines.append("\t(sheet_instances")
    lines.append('\t\t(path "/"')
    lines.append('\t\t\t(page "1")')
    lines.append("\t\t)")
    lines.append("\t)")
    lines.append("\t(embedded_fonts no)")
    lines.append(")")

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n")
    return {
        "ok": True,
        "path": str(out),
        "bytes": out.stat().st_size,
        "sheet_uuid": root_uuid,
        "sub_sheet_count": len(sub_sheets),
        "rail_decisions": rail_decisions,
        "paper": layout["paper"],
        # #153: what the root's wires look like — the order the boxes were
        # drawn in (``reordered`` when it left spec order to shorten wires),
        # every crossing of two nets' wires, and the nets whose name flag
        # found no free place and sits on its wire.
        "order": [b["name"] for b in boxes],
        "reordered": bool(wire_plan and wire_plan["reordered"]),
        "wire_crossings": wire_plan["crossings"] if wire_plan else [],
        "flags_on_wire": sorted(n for n, f in (wire_plan["flags"] if wire_plan else {}).items()
                                if not f["hung"]),
        "pages": pages,
    }


def sheet_local_nets_to_promote(circuit, *, use_trace_solver: bool,
                                already_styled=(), cross_nets=()) -> list[str]:
    """SR-545's promotion rule: which nets should be drawn as ``global_label``.

    A net drawn as a plain ``(label …)`` is named by KiCad with its sheet
    path — ``/VIN`` on the root sheet, ``/buzzer/BUZZ_DRV`` on a sub-sheet —
    while the PCB emitter writes the BARE spec name on the pad. Same net, two
    names, and ``kicad-cli pcb drc --schematic-parity`` reports every one as a
    ``net_conflict``. A ``global_label`` stays bare, so promoting makes the two
    files agree.

    Extracted from :func:`build_multi_sheet_project` for SR-1277: the rule was
    written for the multi-sheet path and gated on ``len(sheet_names) > 1``, so
    a SINGLE-sheet ``build_project`` — the common case — never got it and
    emitted a board that disagreed with its own schematic (measured: ams1117
    live, 4/4 parity items all ``/NAME`` vs ``NAME``). One rule, both callers.

    Exclusions, each load-bearing:

    * ``already_styled`` / ``cross_nets`` — a net the caller has already
      classified (explicit ``net_style``, or a cross-sheet net) keeps that
      choice; an author's ``net_style="local"`` is an opt-out, not an oversight.
    * power nets — they emit power symbols, and KiCad already treats a power
      symbol's net as global. Promoting would double-name them.
    * **SR-588**: a 1-pin auto-named ``Net-(…)`` net under ``use_trace_solver``.
      Those are no-connects, and ``build_sch`` demotes them to a
      ``(no_connect …)`` marker — but only in the plain-``label`` branch.
      Promoting routes them to the ``global`` branch instead, which emits a
      ``global_label`` on a single pin and earns an ``isolated_pin_label`` ERC
      error for every one. Promotion also cannot BUY anything there: a
      no-connect pin has no net on the board to disagree with.
    """
    already = set(already_styled)
    cross = set(cross_nets)
    out: list[str] = []
    for net in circuit.nets:
        if net.name in already:
            continue
        if power_symbol_for(net.name) is not None:
            continue
        if getattr(net, "net_style", None) == "local":
            continue
        if (use_trace_solver
                and len(net.nodes) == 1
                and net.name.startswith("Net-(")
                and net.name not in cross):
            continue
        out.append(net.name)
    return out


#: SR-2434: the values ``single_sheet_global_labels`` takes, on any build. #159:
#: ``"follow"`` draws the sheet as ``False`` does; the board then takes its names.
_PROMOTION_MODES = (False, True, "one", "all", "follow")


def sheet_local_promotion_mode(single_sheet_global_labels) -> str | bool:
    """``"one"`` / ``"all"`` / ``False`` for a ``single_sheet_global_labels`` value
    (``True`` is ``"all"``, ``"follow"`` is ``False``: no flag is drawn); anything
    else is refused, as the single sheet refuses it."""
    if single_sheet_global_labels not in _PROMOTION_MODES:
        msg = ("single_sheet_global_labels must be 'one', 'all' (or True), 'follow' or "
               f"False; got {single_sheet_global_labels!r}")
        raise ValueError(msg)
    if single_sheet_global_labels is True:
        return "all"
    return False if single_sheet_global_labels == "follow" else single_sheet_global_labels


def one_global_nets_for_sheet(circuit: CircuitSpec, one_label_nets: set[str],
                              sheet_part_refs: set[str]) -> dict[str, str] | None:
    """SR-2434: the ``one_global_nets`` argument for one sub-sheet — the promoted
    sheet-local nets (``"one"`` mode) with a pin on this sheet, each with the
    ``bidirectional`` shape the single sheet uses. ``None`` when there are none,
    so ``build_sch`` takes the call it always took."""
    out = {
        net.name: "bidirectional" for net in circuit.nets
        if net.name in one_label_nets
        and any(r in sheet_part_refs for (r, _p) in net.nodes)
    }
    return out or None


def _when_present(sub_result: dict, *keys: str) -> dict:
    """The ``keys`` of one sub-sheet's result that it carries, for its info dict."""
    return {k: sub_result[k] for k in keys if k in sub_result}


def build_multi_sheet_project(
    circuit: CircuitSpec,
    out_dir: Path | str,
    *,
    project_name: str,
    stock_library_root: Optional[Path | str] = None,
    preserve_edits: bool = True,
    extra_lib_symbols: Optional[dict[str, str]] = None,
    bare_sheet_local_net_names: bool = True,
    engine: str = "auto",
    spec_dict: dict | None = None,
    lever_budget_seconds: float | None = None,
    sch_gd_levers: dict | None = None,
    single_sheet_global_labels: bool | str = "one",
) -> dict:
    """Emit ``project_name.kicad_sch`` (root) plus one ``.kicad_sch`` per
    distinct sheet name, cross-linked via hierarchical labels.

    ``bare_sheet_local_net_names`` (SR-545, default on) emits a net that
    lives on a single sheet as a ``global_label`` rather than a plain
    ``label``, so KiCad does NOT qualify it with the sheet path. Without
    it the schematic netlist names that net ``/buzzer/BUZZ_DRV`` while
    the PCB pad carries the bare ``BUZZ_DRV``, and every such pad shows
    up as a ``net_conflict`` under ``--schematic-parity``. Since SR-1997 the
    same flag draws the root-sheet rail label of a ``net_style=
    "hierarchical"`` net as a ``global_label`` too, for the same reason:
    with a plain label there (or, since SR-2435, none) KiCad names the net
    ``/NAME`` against the board's ``NAME``. Set it False to restore the
    pre-SR-545 local-label emission on the sub-sheets and leave the root
    rail unlabelled (KiCad's sheet-path names throughout).

    ``engine`` (SR-706) picks the SUB-SHEET emitter; the root sheet, the sheet
    boxes/pins, the net-style classification and the PWR_FLAG election are shared
    machinery and stay identical either way. ``"sch_gd"`` additionally requires
    ``spec_dict`` (the original JSON spec) because ``run_on_spec`` reads
    ``_lib_symbols`` off the dict — each sub-sheet gets its own subset of it.

    ``lever_budget_seconds`` (SR-708, sch_gd only, default ``None``) opens the
    sch_gd lever auto-selector's 30-part size gate on EACH sub-sheet — the
    allowance is stated per sheet, since each sub-sheet is its own sch_gd run
    with its own gate. ``None`` keeps every sub-sheet on the bare, byte-identical
    call. See ``build_sch``.

    ``single_sheet_global_labels`` (SR-2434; the name predates this and is kept —
    it is the one knob ``build_project`` exposes for the rule, and it is
    PER-SHEET on every build) says HOW the SR-545 promotion is drawn on each
    sub-sheet: ``"one"`` (the default, as on a single sheet since SR-1797) hands
    the sheet's promoted sheet-local nets to ``build_sch(one_global_nets=…)`` —
    one ``global_label`` per net, chosen on the emitted sheet by the scorer;
    ``"all"`` / ``True`` is the pre-SR-2434 emission, every label of the net a hex
    glyph sized by the solver; ``False`` leaves those nets as plain labels (the
    sheet-qualified names ``bare_sheet_local_net_names=False`` gives). Cross-sheet
    nets are untouched by the knob: they need a flag on every sheet they reach.

    Returns ``{root_path, root_uuid, sub_sheets: [{name, filename,
    instance_uuid, file_uuid, path, lock_path, preserved_refs, placed_refs,
    lever_selection}], cross_sheet_nets}``.
    """
    from .entry import check_engine
    check_engine(engine, "build_multi_sheet_project")      # SR-1732: "legacy" is gone
    if not isinstance(spec_dict, dict):
        # SR-1729: this used to fall back to the legacy writer silently; that writer is
        # gone (SR-1732), and the sub-sheets are emitted from the dict spec.
        msg = ("build_multi_sheet_project needs spec_dict — the sch_gd pipeline reads "
               "_lib_symbols and its placement hints off the JSON spec, which a "
               "CircuitSpec does not carry")
        raise ValueError(msg)
    engine = "sch_gd"
    # Lazy import — sch_writer imports nothing from this module, so a
    # top-level import here would still resolve cleanly, but keeping it
    # local keeps the dependency direction self-evident.
    from ..sch_gd.draw_report import merge_sheet_draw_reports
    from ..sch_writer import build_sch

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    partitioned = _partition_by_sheet(circuit)
    sheet_names = sorted(s for s in partitioned if s is not None)
    # SR-2435: ``_partition_by_sheet`` keys in order of first appearance, which
    # is the author's page order; the sub-sheets are still EMITTED in sorted
    # order (PWR_FLAG election and every sub-sheet file are independent of
    # it), only the root's page numbers follow it.
    spec_order_of = {s: i for i, s in enumerate(k for k in partitioned if k is not None)}
    if None in partitioned and partitioned[None]:
        _root = [p.ref for p in partitioned[None]]
        raise SchematicBuildError(       # #403
            "sheet_plan",
            "build_multi_sheet_project: every part must set 'sheet' when any "
            f"part does; root-level parts: "
            f"{_root}", parts=_root,
            hint="set 'sheet' on every part, or on none")

    # SR-2433: every helper below keys by bare ref (``part_sheet``, the PWR_FLAG
    # election, the dict-spec subsetting), which is right for a multi-unit ref
    # ONLY while all of its units sit on one sheet; build_project unifies and
    # gates that upstream, this is the same refusal for a direct caller.
    from .multi_unit_sheets import format_sheet_conflicts, multi_unit_sheet_conflicts
    _conflicts = multi_unit_sheet_conflicts(circuit.parts)
    if _conflicts:
        _msg = ("build_multi_sheet_project: a multi-unit part's units must all sit on ONE "
                f"sheet: {format_sheet_conflicts(_conflicts)}")
        raise SchematicBuildError(       # #403
            "sheet_plan", _msg, parts=sorted(_conflicts),
            hint="give every unit of each named ref the same 'sheet'")
    part_sheet = {p.ref: p.sheet for p in circuit.parts}
    refuse_sheet_named_as_project(part_sheet, project_name)                    # #1335
    spec_order_of = block_page_order(spec_dict, part_sheet) or spec_order_of   # #364
    cross_nets = _cross_sheet_nets(circuit, part_sheet)

    # Phase 4c-3a R0/R9: classify each cross-sheet net into "global",
    # "hierarchical", or "local" by ``NetSpec.net_style``. ``"auto"`` (or
    # missing) resolves to "global" — the 4c-3a default — because
    # solar_charger uses globals exclusively for cross-sheet wiring and
    # global_label is the lighter-weight choice (no root-sheet pin
    # plumbing required). 4c-3b will refine the heuristic to consider
    # hierarchical for 2-sheet nets when the project signals it.
    net_style_for: dict[str, str] = {}
    for net in circuit.nets:
        if net.name not in cross_nets:
            continue
        explicit = getattr(net, "net_style", None)
        if explicit in ("global", "hierarchical", "local"):
            net_style_for[net.name] = explicit
        else:
            # auto / None — pick global (4c-3a default).
            net_style_for[net.name] = "global"

    # SR-545: schematic↔PCB net parity on multi-sheet designs.
    #
    # A net confined to ONE sheet is not in ``cross_nets``, so it fell
    # through to a plain ``(label …)``. KiCad qualifies a local label
    # with its sheet path, so that net appears in the netlist as
    # ``/buzzer/BUZZ_DRV`` while the PCB emitter writes the bare spec
    # name ``BUZZ_DRV`` on the pad. ``kicad-cli pcb drc
    # --schematic-parity`` then reports one ``net_conflict`` per pad —
    # 35 and 41 on the two asset-tag variants, which buries the parity
    # classes that DO mean something (footprint_symbol_field_mismatch,
    # extra_footprint) under noise and makes the one check that proves
    # the two sides agree unusable on any design with >1 sheet.
    #
    # A global label stays bare, so promoting sheet-local nets to
    # ``global`` makes both emitters agree on the name. Bare names are
    # also what ``describe_net`` / ``list_unrouted_nets`` / the DSN
    # export already assume, so nothing downstream has to change.
    # Power nets are untouched — they emit power symbols, and KiCad
    # treats a power symbol's net as global already.
    #
    # An author can still opt a net out with ``net_style="local"``.
    #
    # SR-2434: the promotion MODE is the single sheet's knob. ``"all"`` styles the
    # nets ``global`` here, so they reach the solver as hex labels and
    # ``build_sch(global_nets=…)``; ``"one"`` keeps them OUT of ``net_style_for``
    # and hands each sheet its share through ``one_global_nets`` below.
    one_label_nets: set[str] = set()
    if bare_sheet_local_net_names and len(sheet_names) > 1:
        mode = sheet_local_promotion_mode(single_sheet_global_labels)
        for name in sheet_local_nets_to_promote(
                circuit, use_trace_solver=False,
                already_styled=set(net_style_for), cross_nets=cross_nets):
            if mode == "all":
                net_style_for[name] = "global"
            elif mode == "one":
                one_label_nets.add(name)

    # Elect one sheet per power net to own the PWR_FLAG. KiCad only needs one
    # flag per net globally.
    power_flag_owner: dict[str, str] = {}
    for net in circuit.nets:
        if power_symbol_for(net.name) is None:
            continue
        touching_sheets = sorted({
            part_sheet.get(ref) for (ref, _p) in net.nodes
            if part_sheet.get(ref) is not None
        })
        if touching_sheets:
            power_flag_owner[net.name] = touching_sheets[0]

    # SR-1863: the same election for every OTHER flag. Whether a net is driven is
    # a fact about the whole net, not about the slice of it one sheet holds.
    pwr_flag_overrides = _cross_sheet_pwr_flag_overrides(
        circuit, part_sheet,
        {**(spec_dict.get("_lib_symbols") or {}), **(extra_lib_symbols or {})})

    root_uuid = sheet_uuid_for(project_name)
    root_path = out / f"{project_name}.kicad_sch"

    from ..sch_gd import build_deadline
    from .port_direction import check_sheet_names, pin_type_lookup, sheet_port_shape
    check_sheet_names(circuit, part_sheet)
    pin_type_of = pin_type_lookup(
        circuit, {**(spec_dict.get("_lib_symbols") or {}), **(extra_lib_symbols or {})})

    # SR-2432: each ``draw`` entry runs on the ONE sheet its parts live on.
    _draw = spec_dict.get("draw")
    draw_by_sheet, draw_declined = _partition_draw_by_sheet(_draw, part_sheet)

    sub_sheet_infos: list[dict] = []
    for sheet_no, sheet_name in build_deadline.sheets(sheet_names):
        build_status.sheet(sheet_name, sheet_no, len(sheet_names))
        file_uuid = sheet_file_uuid(project_name, sheet_name)
        instance_uuid = sheet_instance_uuid(project_name, sheet_name)
        sub_circuit = _subset_circuit_for_sheet(circuit, sheet_name, part_sheet)
        sub_path = out / f"{sheet_name}.kicad_sch"
        # Cross-sheet nets that touch this sub-sheet split into globals vs
        # hierarchicals per net_style_for. "local" overrides land in
        # neither dict and fall through to the regular (label …) path on
        # whichever sheet they happen to be on — but a "local" classification
        # for a net that genuinely spans sheets is a spec error the author
        # owns; the emitter doesn't try to fix it.
        sheet_part_refs = {p.ref for p in sub_circuit.parts}
        hier_here: dict[str, str] = {}
        glob_here: dict[str, str] = {}
        shape_source: dict[str, str] = {}
        for name in net_style_for:
            # Cross-sheet nets carry an explicit sheet set; SR-545's
            # promoted sheet-local nets don't (they live on exactly the
            # sheet their pins are on, which the ref check below
            # establishes anyway).
            sheets = cross_nets.get(name)
            if sheets is not None and sheet_name not in sheets:
                continue
            net_obj = next(n for n in circuit.nets if n.name == name)
            if not any(r in sheet_part_refs for (r, _p) in net_obj.nodes):
                continue
            style = net_style_for.get(name, "global")
            # #155: the port's shape ON THIS SHEET — a per-sheet ``direction``,
            # else the R25 driver, else the one-value R8 ``direction``, else
            # (hierarchical only) the pin types, else ``bidirectional``.
            shape, shape_source[name] = sheet_port_shape(
                net_obj, sheet_name, part_sheet, style=style, pin_type_of=pin_type_of)
            if style == "global":
                glob_here[name] = shape
            elif style == "hierarchical":
                hier_here[name] = shape
            # "local" → fall through, plain label
        skip_flags = {
            net_name for net_name, owner in power_flag_owner.items()
            if owner != sheet_name
        }
        # SR-706: sch_gd consumes the dict spec (subset to this sheet); legacy keeps
        # taking the CircuitSpec it always has. Everything below — the label maps,
        # instance path, flag election — is engine-independent, which is the point
        # of routing sch_gd THROUGH this function rather than beside it.
        sub_spec = _subset_spec_dict_for_sheet(spec_dict, sheet_name, part_sheet)
        _draw_idx = draw_by_sheet.get(sheet_name, [])
        sub_spec = _with_sheet_draw(sub_spec, _draw, _draw_idx)
        _flags_here = pwr_flag_overrides.get(sheet_name)
        if _flags_here:
            sub_spec["nets"] = [
                {**{k: v for k, v in n.items() if k != "driven_external"},
                 "pwr_flag": _flags_here[n["name"]]}
                if n.get("name") in _flags_here else n
                for n in sub_spec["nets"]]
        from ..sch_gd.declared_motif_steer import on_sheet
        with on_sheet(sheet_name):     # #406: a refusal names the sheet it is on
            sub_result = build_sch(
                sub_spec, sub_path,
                engine=engine,
                sheet_uuid=file_uuid,
                stock_library_root=stock_library_root,
                preserve_edits=preserve_edits,
                hierarchical_nets=hier_here,
                global_nets=glob_here,
                # SR-2434: this sheet's promoted sheet-local nets, ONE global label
                # each, chosen on the emitted file (``"one"`` mode; else ``None``).
                one_global_nets=one_global_nets_for_sheet(
                    circuit, one_label_nets, sheet_part_refs),
                instance_path=f"/{root_uuid}/{instance_uuid}",
                emit_sheet_instances_block=False,
                instance_project=project_name,
                skip_pwr_flag_for=skip_flags,
                extra_lib_symbols=extra_lib_symbols,
                # SR-708: the lever budget is PER SHEET — each sub-sheet is its own
                # sch_gd run with its own size gate, so the allowance is stated
                # per sheet rather than split across them. Default None ⇒ every
                # sub-sheet takes the bare, byte-identical call.
                lever_budget_seconds=lever_budget_seconds,
                # SR-1155: pinned levers apply per sheet, same as the budget.
                sch_gd_levers=sch_gd_levers,
            )
        # R17: per-sub-sheet category from majority role. Stored on the
        # info dict so _build_root_sch can order the pages without re-walking
        # the circuit. SR-2435 adds what the root's captions and page order
        # read: the sheet's spec order, its parts, and the nets it shares.
        part_roles = [p.role for p in sub_circuit.parts]
        power_here = sorted(
            n.name for n in circuit.nets
            if power_symbol_for(n.name) is not None
            and any(r in sheet_part_refs for (r, _p) in n.nodes)
        )
        sub_sheet_infos.append({
            "name": sheet_name,
            "filename": f"{sheet_name}.kicad_sch",
            "instance_uuid": instance_uuid,
            "file_uuid": file_uuid,
            "path": sub_result["path"],
            "lock_path": sub_result["lock_path"],
            "preserved_refs": sub_result["preserved_refs"],
            "placed_refs": sub_result["placed_refs"],
            "pins": sorted(hier_here.items()),
            # #155: where each port's shape came from (``port_direction``).
            "pin_sources": {n: shape_source[n] for n in sorted(hier_here)},
            "part_count": len(sub_circuit.parts),
            "part_roles": part_roles,
            "category": categorize_sheet(part_roles),
            # SR-2435: root-page order + captions. ``spec_order`` is the index
            # of the first spec part on this sheet (author intent for page
            # order); ``cross_sheet_nets`` are the signal nets this page
            # shares with another (global or hierarchical), ``global_nets``
            # every global label it carries (SR-545's promoted locals
            # included), ``power_nets`` the rails it draws.
            "spec_order": spec_order_of.get(sheet_name),
            **({"title": sheet_title(sub_spec)} if sheet_title(sub_spec) else {}),   # #364
            "parts": [{"ref": p.ref, "value": p.value, "role": p.role}
                      for p in sub_circuit.parts],
            "global_nets": sorted(glob_here),
            "cross_sheet_nets": sorted(
                n for n in (*glob_here, *hier_here) if n in cross_nets),
            "power_nets": power_here,
            # SR-708: per-sheet lever-selection verdict (sch_gd only; ``{}`` on
            # the legacy engine, which has no selector). A multi-sheet build
            # gates EACH sheet separately, so there is no single sheet-wide
            # answer to hoist — the honest report is per sub-sheet.
            "lever_selection": sub_result.get("lever_selection") or {},
            "work_bound": sub_result.get("work_bound") or {},        # SR-3114
            **({"schematic_reuse": sub_result["schematic_reuse"]}       # SR-3275
               if sub_result.get("schematic_reuse") else {}),
            # SR-2434: the one-global-label report of THIS sheet (``"one"`` mode
            # with a promoted net on the sheet); absent otherwise, as on the
            # single-sheet result.
            **_when_present(sub_result, "one_global_label", "one_hier_port", "lock_yielded_to_spec",
                            "bus_runs", "lock_nudged", "schematic_pins",  # SR-3663, #405
                            "declared_motifs", "flag_body_clear"),          # #365, #26
            # SR-2432: this sheet's ``draw`` report (indices into ITS slice, whose
            # spec indices are ``draw_indices``); ``None`` when no entry names a
            # part of this sheet. Both absent when the spec has no ``draw``.
            **({"draw": sub_result.get("draw"), "draw_indices": _draw_idx}
               if isinstance(_draw, list) else {}),
        })

    root_result = _build_root_sch(
        root_path,
        root_uuid=root_uuid,
        project_name=project_name,
        sub_sheets=sub_sheet_infos,
        use_trace_solver=False,
        bare_net_names=bare_sheet_local_net_names,
    )
    # SR-2435: the root decides page numbers; report them per sub-sheet.
    for sub in sub_sheet_infos:
        sub["page"] = root_result["pages"].get(sub["name"])

    # Phase 4d-trace-tighten-8: emit a ``.kicad_pro`` alongside the root
    # sheet. Without it, ``kicad-cli sch erc`` runs without project
    # context — which (a) skips loading any sym-lib-table and (b)
    # therefore fires ``lib_symbol_issues`` on every custom-library
    # ``lib_id`` nickname. The emitted pro also carries the
    # ``erc.rule_severities`` overrides from ``project_writer`` that
    # silence the lib_symbol_issues warning specifically (the inlined
    # ``(lib_symbols …)`` blocks contain the actual symbol data, so the
    # missing sym-lib-table lookup is cosmetic). Callers that used to
    # invoke ``build_pro`` themselves (e.g. roundtrip script) now get
    # the same project file from this helper for free.
    from silkrein.core.authoring.project_writer import build_pro
    pro_path = out / f"{project_name}.kicad_pro"
    sub_sheets_for_pro = [
        (sub["instance_uuid"], sub["name"]) for sub in sub_sheet_infos
    ]
    pro_result = build_pro(
        pro_path,
        sheet_uuid=root_uuid,
        project_name=project_name,
        sub_sheets=sub_sheets_for_pro,
    )

    return {
        "ok": True,
        "root_path": str(root_path),
        "root_uuid": root_uuid,
        "pro_path": pro_result["path"],
        "sub_sheets": sub_sheet_infos,
        "cross_sheet_nets": {k: sorted(v) for k, v in cross_nets.items()},
        "net_styles": dict(net_style_for),
        # Phase 4d-trace-tighten-4: surface the per-rail label policy
        # decisions taken on the root sheet so tests + the agent can
        # introspect what the solver picked. Empty list when
        # ``use_trace_solver=False`` (legacy path unchanged).
        "root_rail_decisions": root_result.get("rail_decisions", []),
        # #153: the root page as drawn (see ``_build_root_sch``).
        "root_sheet": {k: root_result[k] for k in (
            "paper", "order", "reordered", "wire_crossings", "flags_on_wire")},
        # SR-2432: the per-sheet ``draw`` reports merged into one block in the
        # spec's own index space, each row tagged ``sheet``, plus the entries
        # the partition declined. Absent when the spec has no ``draw``.
        **({"draw": merge_sheet_draw_reports(
                [(sub["name"], sub["draw_indices"], sub["draw"]) for sub in sub_sheet_infos],
                draw_declined)}
           if isinstance(_draw, list) else {}),
    }

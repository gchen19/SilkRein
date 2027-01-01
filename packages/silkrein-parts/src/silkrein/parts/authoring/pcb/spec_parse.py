"""Spec parsing and the agent-readable ``describe_*`` query helpers.

Moved verbatim out of :mod:`kicad_mcp.authoring.pcb_writer` (SR-604); the
original module re-exports every name defined here.
"""
from __future__ import annotations

import warnings
from typing import NamedTuple, Optional

from silkrein.core.authoring.isolation import (
    parse_barrier_rating,
    parse_isolation,
)
from silkrein.core.authoring.net_constraints import (
    board_with_net_targets,
    check_net_constraints,
    parse_net_constraints,
)
from silkrein.core.authoring.pcb.spec_model import (
    CRITICALITY_ENUM,
    DENSITY_ENUM,
    EDGE_ENUM,
    GROUP_BY_ENUM,
    LENGTH_CLASS_ENUM,
    NET_DIRECTION_ENUM,
    NET_STYLE_ENUM,
    REVIEW_STRICTNESS_ENUM,
    ROLE_ENUM,
    Annotation,
    CircuitSpec,
    NetSpec,
    PartSpec,
    PlacementPrefs,
    ProjectMetadata,
)
from silkrein.core.authoring.ratings import parse_part_ratings
from silkrein.core.authoring.sch.pose import parse_sch_pose
from silkrein.core.authoring.spec_keys import check_spec_keys
from silkrein.core.lib_id_policy import LibIdRefused
from silkrein.parts.authoring import distributor_pn
from silkrein.parts.authoring import library_footprint as _library_footprint
from silkrein.parts.authoring.pcb.cluster_parse import parse_clusters
from silkrein.parts.authoring.pcb.decouple_targets import check_decoupled_pins
from silkrein.parts.authoring.pcb.footprint_catalog import FOOTPRINT_CATALOG
from silkrein.parts.authoring.pcb.footprint_registry import (
    UnregisteredFootprintError,
    catalog_entry,
)
from silkrein.parts.authoring.pcb.hole_keepout import check_wired_holes, parse_keepout
from silkrein.parts.authoring.pcb.part_declarations import (
    check_unwired,
    parse_power_role,
    parse_unwired,
)
from silkrein.parts.authoring.pcb.sheets_block_parse import parse_sheets_block

# --- spec parsing / describe_circuit ---


# Phase 4c-text-1, Decision #1: soft-cap text fields that get round-tripped
# into KiCad properties. The KiCad format itself accepts ~unbounded UTF-8,
# but LLM behavior is the real constraint — at 4 chars/token, a 100-part
# design with 500-char purposes burns 12K tokens just on prose during a
# self-review pass. Force compression by warning above the soft limit and
# rejecting above the hard limit. Long-form rationale (datasheet refs,
# design history) goes in ``rationale_history`` (Tier 4, future slice).
PURPOSE_TEXT_SOFT_LIMIT = 200
PURPOSE_TEXT_HARD_LIMIT = 500


def _validate_text_field(
    value: Optional[str], *, ref: str, field_name: str,
) -> None:
    """Apply Decision #1 soft-cap to ``purpose`` / ``placement_hint``.

    Warn (``UserWarning``) above 200 chars; raise ``ValueError`` above
    500. ``None`` and short strings pass silently.
    """
    if value is None:
        return
    n = len(value)
    if n > PURPOSE_TEXT_HARD_LIMIT:
        raise ValueError(
            f"{ref}.{field_name}: {n} chars exceeds hard limit "
            f"{PURPOSE_TEXT_HARD_LIMIT}; agent should compress to "
            f"≤{PURPOSE_TEXT_SOFT_LIMIT} chars or move long-form rationale "
            "into a future ``rationale_history`` field"
        )
    if n > PURPOSE_TEXT_SOFT_LIMIT:
        warnings.warn(
            f"{ref}.{field_name}: {n} chars exceeds soft limit "
            f"{PURPOSE_TEXT_SOFT_LIMIT}; consider compressing for LLM "
            "token budget (purpose strings are read back during "
            "self-review)",
            # attribute it to parse_spec's CALLER: _validate_text_field ->
            # _parse_part_entry -> parse_spec -> caller (SR-1812 added the middle frame)
            UserWarning, stacklevel=4,
        )


# Issue SR-316: sourcing keys that ``resolve_circuit_mpns`` records at the TOP
# LEVEL of each part dict → the KiCad-standard symbol property that carries
# each into the exported BOM. ``kicad-cli sch export bom`` reads these field
# names verbatim (see manufacturing._BOM_VARIANT_SPECS: the ``lcsc`` variant
# exports ``Manufacturer,MPN`` and both vendor variants export ``LCSC``).
_SOURCING_PROP_MAP: dict[str, str] = {
    "mpn": "MPN",
    "manufacturer": "Manufacturer",
    "datasheet_url": "Datasheet",
}


def _promote_sourcing_props(part: dict, props: dict) -> dict:
    """Merge a part's top-level sourcing keys into its symbol-properties dict.

    Issue SR-316 (MPN/LCSC half): ``resolve_circuit_mpns`` writes the picked
    part's ``mpn`` / ``manufacturer`` / ``datasheet_url`` at the TOP LEVEL of
    each part dict, not inside ``properties``. Those never reach the schematic
    symbol on their own, so the ``lcsc`` BOM variant's Manufacturer / MPN
    columns ship blank even after a full resolve. Promote them into the
    KiCad-standard ``MPN`` / ``Manufacturer`` / ``Datasheet`` properties that
    ``kicad-cli sch export bom`` reads (via ``emit_custom_properties``).

    An explicit ``properties[<Target>]`` always wins — a hand-set field (or one
    the design orchestrator already stamped) is never overwritten. ``LCSC``
    needs no promotion: ``annotate_lcsc_part_numbers`` writes it straight into
    ``properties`` already. ``distributor_pns`` (#470) becomes the ``DigiKey``
    property, only while the final ``MPN`` is the one the number was quoted for
    (:func:`silkrein.parts.authoring.distributor_pn.promote`). Returns a NEW
    dict; ``props`` is not mutated.
    """
    merged = dict(props)
    for src, target in _SOURCING_PROP_MAP.items():
        if target in merged:
            continue
        val = part.get(src)
        if val is None:
            continue
        val = str(val).strip()
        if val:
            merged[target] = val
    return distributor_pn.promote(part, merged)


def _parse_pin_labels(raw, idx: int) -> dict[str, str]:
    """Lift a spec-side ``pin_labels`` value into ``{pad_number: label}``.

    Accepts the mapping form ``{"1": "5V"}`` and the issue-SR-336 list form
    ``[{"pad": "1", "label": "5V"}]``. ``None`` ⇒ no overrides. Anything else
    raises ``ValueError`` naming the offending part index.
    """
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return {str(k): str(v) for k, v in raw.items()}
    if isinstance(raw, list):
        out: dict[str, str] = {}
        for j, entry in enumerate(raw):
            if (not isinstance(entry, dict)
                    or "pad" not in entry or "label" not in entry):
                raise ValueError(
                    f"parts[{idx}].pin_labels[{j}] must be a dict with 'pad' "
                    f"and 'label' keys, got {entry!r}"
                )
            pad = str(entry["pad"])
            if pad in out:
                raise ValueError(
                    f"parts[{idx}].pin_labels: duplicate override for pad "
                    f"{pad!r}"
                )
            out[pad] = str(entry["label"])
        return out
    raise ValueError(
        f"parts[{idx}].pin_labels must be a dict or a list of "
        f"{{'pad', 'label'}} dicts, got {type(raw).__name__}"
    )


def _parse_pin_map(raw, idx: int) -> dict[str, str]:
    """SR-1922: ``parts[].pin_map`` — symbol pin number → footprint pad number."""
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return {str(k): str(v) for k, v in raw.items()}
    msg = (f"parts[{idx}].pin_map must be a dict of symbol pin → footprint pad, "
           f"got {type(raw).__name__}")
    raise ValueError(msg)


def _parse_no_connect(raw, idx: int) -> dict[str, str]:
    """#854: ``parts[].no_connect`` — the pins left open on purpose, with the reason."""
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return {str(k): str(v or "") for k, v in raw.items()}
    if isinstance(raw, list) and all(isinstance(p, (str, int)) for p in raw):
        return {str(p): "" for p in raw}
    msg = (f"parts[{idx}].no_connect must be a dict of pin → reason or a list of pins, "
           f"got {raw!r}")
    raise ValueError(msg)


def _check_no_connect(parts: list[PartSpec], pad_owner: dict[tuple[str, str], str]) -> None:
    """A pin cannot be left open on purpose and be on a net."""
    for part in parts:
        for pin in part.no_connect:
            if net := pad_owner.get((part.ref, pin)):
                msg = (f"parts[{part.ref!r}].no_connect lists pin {pin}, which is a node of net "
                       f"{net!r}: remove it from one of the two")
                raise ValueError(msg)


def parse_spec(obj: dict, *, strict: bool = True,
               allow_pad_conflicts: bool = False) -> CircuitSpec:
    """Validate + lift a JSON/dict spec into a ``CircuitSpec``.

    Raises ``ValueError`` on structural errors. Does not verify connectivity
    semantics beyond "every net node references a known part" — plus the SR-582
    pad-uniqueness check: one physical pad cannot be a node of two different
    nets (that is a short with exactly one interpretation, and every
    downstream symptom — bonded nets in the emitted schematic, a
    ``multiple_net_names`` ERC warning, a PCB pad on whichever net won — is
    far more confusing than refusing here). The check runs in BOTH strict
    modes; ``allow_pad_conflicts=True`` is for advisory consumers
    (``describe_circuit``) that want to *report* the conflict instead of
    dying on it.

    ``strict=False`` skips the footprint-in-catalog check, which is what the
    schematic round-trip extractor needs — real solar_charger parts reference
    footprints from external libraries (SnapEDA, UltraLibrarian, custom
    ``.pretty`` dirs) that our minimal catalog doesn't cover. PCB emission
    still requires a known footprint; only sch emission tolerates arbitrary
    footprint strings.

    Both modes refuse a misspelled key and a net with no nodes, and warn about any
    other key nothing reads (:mod:`silkrein.core.authoring.spec_keys`).
    """
    if not isinstance(obj, dict):
        raise ValueError(f"spec must be a dict, got {type(obj).__name__}")

    # A dict with neither a 'parts' nor a 'nets' key is not a circuit spec at
    # all (e.g. an empty {} or a mistaken payload). Reject it loudly instead of
    # silently lifting it into an empty CircuitSpec that emits a 0-part project
    # and reports success. An intentionally-empty spec still passes an explicit
    # "parts": [] / "nets": [] (used as a lightweight fixture).
    if "parts" not in obj and "nets" not in obj:
        raise ValueError(
            "spec has neither a 'parts' nor a 'nets' key — not a circuit spec "
            f"(got keys: {sorted(obj)})"
        )

    parts_raw = obj.get("parts", [])
    nets_raw = obj.get("nets", [])
    if not isinstance(parts_raw, list) or not isinstance(nets_raw, list):
        raise ValueError("'parts' and 'nets' must both be lists")
    check_spec_keys(obj)                                               # #684

    parts: list[PartSpec] = []
    # SR-229 multi-unit instances: a ref MAY appear on several entries when every
    # entry of the group declares an EXPLICIT, distinct ``unit`` — one spec
    # entry per placed unit of one physical part (dual op-amp gates, banked
    # MCU units). ``seen_units[ref]`` maps claimed unit → index into ``parts``;
    # ``explicit_unit[ref]`` records whether the FIRST entry declared "unit",
    # so a plain duplicated ref (no units anywhere) still fails loudly with
    # the historical message.
    seen_units: dict[str, dict[int, int]] = {}
    explicit_unit: dict[str, bool] = {}
    # SR-3056: a library footprint regenerated on disk since it was registered is
    # read again here, once per spec.
    _library_footprint.refresh_library_footprints(
        p.get("footprint") for p in parts_raw if isinstance(p, dict))
    missing: list[_MissingFootprint] = []
    for i, p in enumerate(parts_raw):
        _parse_part_entry(
            p=p, i=i, seen_units=seen_units, explicit_unit=explicit_unit, parts=parts,
            strict=strict, missing=missing
        )
    _refuse_missing_footprints(missing)                                # #1039

    # Validate ``decouples`` targets now that every ref is known — a typo
    # should fail loudly, not silently no-op in the orientation pass.
    _parse_check_decouples(parts=parts)
    check_decoupled_pins(parts, obj.get("_lib_symbols"))               # #1254

    nets: list[NetSpec] = []
    seen_net_names: set[str] = set()
    # SR-582: (ref, pad) → name of the net that first claimed it. One physical
    # pad on two different nets is a short the spec layer must refuse — the
    # emitter would dutifully wire both and silently bond the two nets.
    # A repeated node WITHIN one net is tolerated (redundant, not a short).
    pad_owner: dict[tuple[str, str], str] = {}
    for i, n in enumerate(nets_raw):
        _parse_net_entry(
            n=n, i=i, seen_net_names=seen_net_names, seen_units=seen_units, pad_owner=pad_owner,
            allow_pad_conflicts=allow_pad_conflicts, nets=nets
        )

    _check_no_connect(parts, pad_owner)                                # #854
    if not allow_pad_conflicts:                # ``check_spec`` has a finding for it
        check_unwired(parts, nets)                                     # #1301
    check_wired_holes(parts, nets)                                     # #1302

    metadata, annotations, junctions = _parse_sheet_extras(
        obj=obj
    )
    _check_about(annotations, {p.ref for p in parts})                  # #1006

    review_strictness_val = obj.get("review_strictness")
    if review_strictness_val is not None and review_strictness_val not in REVIEW_STRICTNESS_ENUM:
        raise ValueError(
            f"review_strictness {review_strictness_val!r} not in "
            f"REVIEW_STRICTNESS_ENUM (accepted: {sorted(REVIEW_STRICTNESS_ENUM)})"
        )

    check_net_constraints(nets)                                        # #702

    # Phase 14a: board-level config. Absent ⇒ None: the defaults.
    # ``parse_board_spec`` validates structure AND hard fab violations, so a
    # sub-minimum trace fails here rather than at fab time.
    board_raw = obj.get("board")
    board = None
    if board_raw is not None:
        from silkrein.core.authoring.board_spec import parse_board_spec
        board = parse_board_spec(board_with_net_targets(board_raw, nets))   # #702

    # SR-337: board-level placement intent. Absent ⇒ None (byte-identical). Every
    # ref named in ``edge_connectors`` / ``keep_together`` must be a real part —
    # a typo should fail loudly, not silently no-op in the placer.
    placement_prefs = _parse_placement_prefs(obj.get("placement_prefs"),
                                             {pp.ref for pp in parts})

    # SR-748: the domain-pair insulation table. Validated against the set of
    # domain tags actually used — a pair naming a domain nobody belongs to
    # asserts nothing and is refused at parse time, not discovered at Layer 2.
    known_domains = ({pp.isolation_domain for pp in parts
                      if pp.isolation_domain is not None}
                     | {nn.isolation_domain for nn in nets
                        if nn.isolation_domain is not None})
    isolation = parse_isolation(obj.get("isolation"), known_domains)
    # #365: the declared ``clusters`` block, folded into the members' subsystem/sheet.
    clusters, parts = parse_clusters(obj.get("clusters"), parts)

    return CircuitSpec(
        parts=parts, nets=nets, metadata=metadata, annotations=annotations,
        junctions=junctions,
        sheets=parse_sheets_block(obj, parts),                         # #364
        review_strictness=(
            str(review_strictness_val) if review_strictness_val is not None else None
        ),
        board=board,
        placement_prefs=placement_prefs,
        placement=_parse_placement(obj.get("placement")),              # #162
        by_shape=bool(obj.get("_by_shape")),     # left by ``apply_placement_plan``
        decoupling=dict(obj.get("_decoupling") or {}),     # left by ``with_decoupling`` (#1305)
        isolation=isolation,
        clusters=clusters,
    )


def _parse_sheet_extras(
    *,
    obj,
) -> tuple:
    """The sheet-level extras: optional project metadata, the free annotations and the explicit
    junction points, each validated with its index in the error.

    Extracted verbatim from ``parse_spec`` (SR-1812).
    """
    metadata: Optional[ProjectMetadata] = None
    metadata_raw = obj.get("metadata")
    if metadata_raw is not None:
        if not isinstance(metadata_raw, dict):
            raise ValueError(f"'metadata' must be dict, got {type(metadata_raw).__name__}")
        comments_raw = metadata_raw.get("comments") or []
        if not isinstance(comments_raw, list):
            raise ValueError("'metadata.comments' must be a list")
        metadata = ProjectMetadata(
            title=metadata_raw.get("title"),
            date=metadata_raw.get("date"),
            rev=metadata_raw.get("rev"),
            company=metadata_raw.get("company"),
            comments=[str(c) for c in comments_raw],
        )

    annotations: list[Annotation] = []
    ann_raw = obj.get("annotations") or []
    if not isinstance(ann_raw, list):
        raise ValueError(f"'annotations' must be a list, got {type(ann_raw).__name__}")
    for i, a in enumerate(ann_raw):
        about = (a.get("about") or []) if isinstance(a, dict) else None
        if not isinstance(about, list) or "text" not in a:
            raise ValueError(f"annotations[{i}] must be a dict with a 'text', and 'about' a list")
        at = a.get("at_mm")
        size = a.get("size_mm", (40.0, 5.0))
        annotations.append(Annotation(
            text=str(a["text"]),
            at_mm=None if at is None else (float(at[0]), float(at[1])),
            about=[str(r) for r in about],
            rotation_deg=float(a.get("rotation_deg", 0.0)),
            style=str(a.get("style", "note")),
            size_mm=(float(size[0]), float(size[1])),
            font_size_mm=float(a.get("font_size_mm", 1.27)),
        ))

    junctions: list[tuple[float, float]] = []
    j_raw = obj.get("junctions") or []
    if not isinstance(j_raw, list):
        raise ValueError(f"'junctions' must be a list, got {type(j_raw).__name__}")
    for i, j in enumerate(j_raw):
        if not isinstance(j, (list, tuple)) or len(j) != 2:
            raise ValueError(f"junctions[{i}] must be [x, y]")
        junctions.append((float(j[0]), float(j[1])))
    return metadata, annotations, junctions


def _check_about(annotations: list[Annotation], refs: set[str]) -> None:
    """A remark on a part that is not there would be read as one on the whole circuit."""
    for i, a in enumerate(annotations):
        if unknown := [r for r in a.about if r not in refs]:
            said = f"annotations[{i}] is about {unknown}: no such part in the spec"
            raise ValueError(said)


def _parse_check_decouples(
    *,
    parts,
) -> None:
    """Check every part's ``decouples`` target once the whole part list is parsed: it must name a
    part in the spec. One that names no pin means the supply pin, also of a part listed once per
    unit (#1303): the board and the sheet each find it (:mod:`silkrein.core.supply_pins`).

    Extracted from ``parse_spec`` (SR-1812).
    """
    _part_refs = {pp.ref for pp in parts}
    for pp in parts:
        if pp.decouples is None:
            continue
        _tgt = pp.decouples.partition(".")[0]
        if _tgt not in _part_refs:
            raise ValueError(
                f"parts[{pp.ref!r}] decouples {pp.decouples!r} names "
                f"part {_tgt!r} which is not in the spec"
            )


def _parse_net_direction(value, i: int) -> tuple[str | None, dict[str, str]]:
    """``nets[i].direction`` as ``(one value, per-sheet mapping)`` — exactly one
    of the two is set. A string is the R8 form (``"out"`` on every sheet); a
    mapping (#155) states the direction sheet by sheet: ``{"mcu": "out",
    "sensor": "in"}``. Sheet names are checked where the sheets are known
    (``build_multi_sheet_project``)."""
    if isinstance(value, dict):
        bad = {k: v for k, v in value.items()
               if not isinstance(k, str) or not k or v not in NET_DIRECTION_ENUM}
        if bad or not value:
            msg = (f"nets[{i}] direction {value!r}: a per-sheet direction maps each sheet "
                   f"name to one of {sorted(NET_DIRECTION_ENUM)}")
            raise ValueError(msg)
        return None, {str(k): str(v) for k, v in value.items()}
    if value is not None and value not in NET_DIRECTION_ENUM:
        raise ValueError(
            f"nets[{i}] direction {value!r} not in NET_DIRECTION_ENUM "
            f"(accepted: {sorted(NET_DIRECTION_ENUM)})"
        )
    return value, {}


def _parse_net_entry(
    *,
    n,
    i,
    seen_net_names,
    seen_units,
    pad_owner,
    allow_pad_conflicts,
    nets,
) -> None:
    """Validate ``nets[i]`` and append its NetSpec to ``nets``: a unique name, nodes that name a
    known part and pad, and no pad claimed by two nets (``pad_owner``).

    The body of a loop in ``parse_spec`` (SR-1812), extracted verbatim; called once per item.
    """
    if "name" not in n:
        raise ValueError(f"nets[{i}] missing 'name'")
    if n["name"] in seen_net_names:
        raise ValueError(f"duplicate net name {n['name']!r}")
    seen_net_names.add(n["name"])
    nodes = _parse_net_nodes(
        n=n, i=i, seen_units=seen_units, pad_owner=pad_owner,
        allow_pad_conflicts=allow_pad_conflicts
    )

    net_style_val = n.get("net_style")
    if net_style_val is not None and net_style_val not in NET_STYLE_ENUM:
        raise ValueError(
            f"nets[{i}] net_style {net_style_val!r} not in NET_STYLE_ENUM "
            f"(accepted: {sorted(NET_STYLE_ENUM)})"
        )
    direction_val, direction_by_sheet = _parse_net_direction(n.get("direction"), i)
    net_purpose_val = n.get("purpose")
    # Phase 4c-text-2 R24: length_class enum validation.
    length_class_val = n.get("length_class")
    if length_class_val is not None and length_class_val not in LENGTH_CLASS_ENUM:
        raise ValueError(
            f"nets[{i}] length_class {length_class_val!r} not in "
            f"LENGTH_CLASS_ENUM (accepted: {sorted(LENGTH_CLASS_ENUM)})"
        )
    # R25: driver / consumers — each entry must be "<ref>/<pad>" and
    # appear in this net's nodes (catches typos like a stale ref or a
    # pad number that was renamed downstream).
    driver_str, consumers_list = _parse_net_endpoints(
        nodes=nodes, i=i, n=n
    )

    current_val = n.get("current_a")
    current_a: Optional[float] = None
    if current_val is not None:
        try:
            current_a = float(current_val)
        except (TypeError, ValueError):
            raise ValueError(
                f"nets[{i}].current_a must be a number (amperes), got "
                f"{current_val!r}") from None
        if current_a <= 0:
            raise ValueError(
                f"nets[{i}].current_a must be > 0, got {current_a}")

    # SR-319: per-net PWR_FLAG override. ``pwr_flag`` is canonical;
    # ``driven_external`` is an accepted alias (same polarity — a flag marks
    # a rail as externally driven). Both must be bool when present; if both
    # are given they must agree.
    pwr_flag_val = n.get("pwr_flag")
    driven_ext_val = n.get("driven_external")
    for _k, _v in (("pwr_flag", pwr_flag_val), ("driven_external", driven_ext_val)):
        if _v is not None and not isinstance(_v, bool):
            raise ValueError(
                f"nets[{i}].{_k} must be a boolean (true=force flag, "
                f"false=suppress), got {_v!r}"
            )
    if (pwr_flag_val is not None and driven_ext_val is not None
            and pwr_flag_val != driven_ext_val):
        raise ValueError(
            f"nets[{i}] pwr_flag {pwr_flag_val!r} conflicts with its alias "
            f"driven_external {driven_ext_val!r}; set only one (or set both "
            f"to the same value)"
        )
    pwr_flag_final = (
        pwr_flag_val if pwr_flag_val is not None else driven_ext_val
    )

    # SR-748: explicit per-net isolation-domain tag.
    net_iso_val = n.get("isolation_domain")
    if net_iso_val is not None and not isinstance(net_iso_val, str):
        msg = (f"nets[{i}].isolation_domain must be a domain-name "
               f"string, got {net_iso_val!r}")
        raise TypeError(msg)

    nets.append(NetSpec(
        name=n["name"], nodes=nodes,
        net_style=str(net_style_val) if net_style_val is not None else None,
        direction=str(direction_val) if direction_val is not None else None,
        direction_by_sheet=direction_by_sheet,
        purpose=str(net_purpose_val) if net_purpose_val is not None else None,
        show_purpose=bool(n.get("show_purpose", False)),
        length_class=str(length_class_val) if length_class_val is not None else None,
        driver=driver_str,
        consumers=consumers_list,
        current_a=current_a,
        pwr_flag=pwr_flag_final,
        isolation_domain=net_iso_val,
        **parse_net_constraints(n, i),                                 # #702
    ))


def _parse_net_endpoints(
    *,
    nodes,
    i,
    n,
) -> tuple:
    """The net's driver and consumers: each a ``REF/PAD`` endpoint that must be one of the net's
    own nodes.

    Extracted verbatim from ``parse_spec``'s net loop (SR-1812).
    """
    node_set = {f"{r}/{p_}" for (r, p_) in nodes}

    def _validate_endpoint(value: str, *, field_name: str) -> str:
        if "/" not in value:
            raise ValueError(
                f"nets[{i}] {field_name} {value!r} must be "
                f'"<ref>/<pad>" (e.g. "U1/3")'
            )
        if value not in node_set:
            raise ValueError(
                f"nets[{i}] {field_name} {value!r} not in net's nodes "
                f"(known: {sorted(node_set)})"
            )
        return value

    driver_val = n.get("driver")
    driver_str: Optional[str] = None
    if driver_val is not None:
        driver_str = _validate_endpoint(str(driver_val), field_name="driver")

    consumers_raw = n.get("consumers") or []
    if not isinstance(consumers_raw, list):
        raise ValueError(
            f"nets[{i}].consumers must be a list, got "
            f"{type(consumers_raw).__name__}"
        )
    consumers_list: list[str] = [
        _validate_endpoint(str(c), field_name=f"consumers[{j}]")
        for j, c in enumerate(consumers_raw)
    ]

    # Phase 16 B′.1: explicit per-net current (amperes), drives ampacity
    # trace-width derivation. Must be a positive number when present.
    return driver_str, consumers_list


def _two_nets_reason(ref: str, pad: str) -> str:
    """What is wrong when ``(ref, pad)`` is on two nets, and what to do about it."""
    if pad:
        return ("One physical pad carries exactly one net; wiring both would short them. "
                "Pick one.")
    return (f"These pins of {ref} have no number, so nothing says which one is on which net. "
            "Give the pins of its symbol numbers and name them here.")


def _parse_net_nodes(
    *,
    n,
    i,
    seen_units,
    pad_owner,
    allow_pad_conflicts,
):
    """The net's nodes: each a (ref, pad) pair naming a known part, and no pad claimed by a
    different net unless ``allow_pad_conflicts`` (``pad_owner`` records the claim).

    Extracted verbatim from ``parse_spec``'s net loop (SR-1812).
    """
    nodes: list[tuple[str, str]] = []
    for j, node in enumerate(n.get("nodes", [])):
        if not isinstance(node, (list, tuple)) or len(node) != 2:
            raise ValueError(f"nets[{i}].nodes[{j}] must be [ref, pad]")
        ref, pad = str(node[0]), str(node[1])
        if ref not in seen_units:
            raise ValueError(
                f"nets[{i}].nodes[{j}] references unknown part {ref!r}"
            )
        owner = pad_owner.setdefault((ref, pad), n["name"])
        if owner != n["name"] and not allow_pad_conflicts:
            msg = (
                f"nets[{i}].nodes[{j}]: pad {ref}.{pad} is declared on "
                f"two different nets — {owner!r} and {n['name']!r}. "
                f"{_two_nets_reason(ref, pad)}"
            )
            raise ValueError(msg)
        nodes.append((ref, pad))
    return nodes


def _parse_part_entry(
    *,
    p,
    i,
    seen_units,
    explicit_unit,
    parts,
    strict,
    missing,
) -> None:
    """Validate ``parts[i]`` and append its PartSpec to ``parts``, recording the unit it declares
    (``seen_units`` / ``explicit_unit``) so the multi-unit pass after the loop can check the
    group. A footprint ``strict`` refuses is added to ``missing``, not raised.

    The body of a loop in ``parse_spec`` (SR-1812), extracted verbatim; called once per item.
    """
    for k in ("ref", "value", "footprint"):
        if k not in p:
            raise ValueError(f"parts[{i}] missing required field {k!r}")
    ref, unit_val = _parse_part_unit(
        p=p, seen_units=seen_units, explicit_unit=explicit_unit, parts=parts
    )

    _parse_part_footprint(
        p=p, strict=strict, ref=ref, i=i, missing=missing
    )

    at = p.get("at_mm", (100.0, 50.0))
    sheet_val = p.get("sheet")
    subsystem_val = p.get("subsystem")
    props_val = p.get("properties") or {}
    if not isinstance(props_val, dict):
        raise ValueError(f"parts[{i}].properties must be dict, got {type(props_val).__name__}")
    # Issue SR-316: fold the top-level sourcing keys resolve_circuit_mpns
    # emits (mpn/manufacturer/datasheet_url) into the standard symbol
    # properties the BOM exports, so a resolved+annotated circuit built via
    # build_project fills the Manufacturer/MPN/LCSC columns instead of
    # shipping them blank. Explicit ``properties`` entries always win.
    props_val = _promote_sourcing_props(p, props_val)
    role_val = p.get("role")
    if role_val is not None and role_val not in ROLE_ENUM:
        raise ValueError(
            f"parts[{i}] role {role_val!r} not in ROLE_ENUM "
            f"(accepted: {sorted(ROLE_ENUM)})"
        )
    # SR-337: per-part board-edge hint.
    edge_val = p.get("edge")
    if edge_val is not None and edge_val not in EDGE_ENUM:
        raise ValueError(
            f"parts[{i}] edge {edge_val!r} not in EDGE_ENUM "
            f"(accepted: {sorted(EDGE_ENUM)})"
        )
    purpose_val = p.get("purpose")
    purpose_str = str(purpose_val) if purpose_val is not None else None
    _validate_text_field(purpose_str, ref=p["ref"], field_name="purpose")
    placement_hint_val = p.get("placement_hint")
    placement_hint_str = (
        str(placement_hint_val) if placement_hint_val is not None else None
    )
    _validate_text_field(
        placement_hint_str, ref=p["ref"], field_name="placement_hint",
    )
    criticality_val = p.get("criticality")
    if criticality_val is not None and criticality_val not in CRITICALITY_ENUM:
        raise ValueError(
            f"parts[{i}] criticality {criticality_val!r} not in "
            f"CRITICALITY_ENUM (accepted: {sorted(CRITICALITY_ENUM)})"
        )
    spice_val = p.get("spice")
    if spice_val is not None and not isinstance(spice_val, dict):
        raise ValueError(
            f"parts[{i}].spice must be dict, got {type(spice_val).__name__}"
        )
    pcb_at_val = p.get("pcb_at_mm")
    pcb_rot_val = p.get("pcb_rotation_deg")
    sch_at_val, sch_rot_val = parse_sch_pose(p, str(ref))        # #404
    pin_labels_val = _parse_pin_labels(p.get("pin_labels"), i)
    pin_map_val = _parse_pin_map(p.get("pin_map"), i)
    # SR-748: isolation-domain tag vs barrier rating — mutually exclusive
    # (a barrier straddles domains; giving it a domain of its own would
    # make every crossing look like a bridge or vice versa).
    iso_domain_val = p.get("isolation_domain")
    iso_rating_val = parse_barrier_rating(
        p.get("isolation_rating"), ref=ref, part_index=i)
    ratings_val = parse_part_ratings(p.get("ratings"), ref=ref, part_index=i)
    if iso_domain_val is not None and iso_rating_val is not None:
        msg = (f"parts[{i}] ({ref!r}) declares BOTH isolation_domain and "
               f"isolation_rating — a barrier part straddles domains and "
               f"cannot belong to one; drop one of the two")
        raise ValueError(msg)
    parts.append(PartSpec(
        ref=p["ref"], value=p["value"], footprint=p["footprint"],
        at_mm=(float(at[0]), float(at[1])),
        rotation_deg=float(p.get("rotation_deg", 0.0)),
        layer=p.get("layer", "F.Cu"),
        symbol=p.get("symbol"),
        unit=unit_val,
        sheet=str(sheet_val) if sheet_val is not None else None,
        subsystem=str(subsystem_val) if subsystem_val is not None else None,
        properties={str(k): str(v) for k, v in props_val.items()},
        role=str(role_val) if role_val is not None else None,
        edge=str(edge_val) if edge_val is not None else None,
        dnp=bool(p.get("dnp", False)),
        purpose=purpose_str,
        placement_hint=placement_hint_str,
        criticality=str(criticality_val) if criticality_val is not None else None,
        decouples=(str(p["decouples"])
                   if p.get("decouples") is not None else None),
        spice=dict(spice_val) if spice_val is not None else None,
        pcb_at_mm=((float(pcb_at_val[0]), float(pcb_at_val[1]))
                   if pcb_at_val is not None else None),
        pcb_rotation_deg=(float(pcb_rot_val)
                          if pcb_rot_val is not None else None),
        # SR-548: remember whether the author actually asked for an angle.
        # #404: ``sch_rotation_deg`` is that angle when given, over ``rotation_deg``.
        sch_rotation_deg=(sch_rot_val if sch_rot_val is not None
                          else float(p["rotation_deg"])
                          if p.get("rotation_deg") is not None else None),
        sch_at_mm=sch_at_val,
        sch_rotation_keyed=sch_rot_val is not None,
        label_pins=bool(p.get("label_pins", False)),
        pin_labels=pin_labels_val,
        pin_map=pin_map_val,
        no_connect=_parse_no_connect(p.get("no_connect"), i),
        unwired=parse_unwired(p.get("unwired"), i),                    # #1301
        power_role=parse_power_role(p.get("power_role"), i),           # #1298
        keepout_diameter_mm=parse_keepout(                             # #1302
            p.get("keepout_diameter_mm"), i, p["footprint"]),
        isolation_domain=(str(iso_domain_val)
                          if iso_domain_val is not None else None),
        isolation_rating=iso_rating_val,
        ratings=ratings_val,
    ))


class _MissingFootprint(NamedTuple):
    """``parts[index]``, whose footprint a strict parse refuses. ``unresolved`` is the miss
    of a library id; None for an empty field or a name that is no id."""

    index: int
    ref: str
    footprint: object
    unresolved: _library_footprint.FootprintResolutionError | None

    @property
    def where(self) -> str:
        return f"parts[{self.index}] ({self.ref})"

    @property
    def described(self) -> str:
        return f"{self.where} footprint {self.footprint!r}"

    @property
    def is_empty(self) -> bool:
        return self.footprint is None or not str(self.footprint).strip()


def _parse_part_footprint(
    *,
    p,
    strict,
    ref,
    i,
    missing,
) -> None:
    """The part's footprint: resolve a library footprint the catalog does not carry yet, and under
    ``strict`` note one that stays unregistered in ``missing``, which
    :func:`_refuse_missing_footprints` raises for once every part was read.

    Extracted from ``parse_spec``'s part loop (SR-1812).
    """
    fp_val = p["footprint"]
    if fp_val not in FOOTPRINT_CATALOG:
        # SR-320/SR-315: resolve+register a KiCad library id or a TH catalog
        # alias into the catalog. In STRICT mode (PCB emission) an
        # unresolvable id is a clear FootprintResolutionError after the loop. In
        # NON-strict mode (schematic round-trip / extraction) footprints may
        # legitimately reference external libraries not installed here, so a
        # resolution miss is tolerated and the footprint left unregistered —
        # sch emission does not need the land geometry.
        unresolved = None
        try:
            if _library_footprint.is_library_footprint_id(fp_val):
                _library_footprint.register_library_footprint(fp_val)
            elif _library_footprint.is_th_catalog_alias(fp_val):
                # SR-315 TH catalog family (DIP-N, PinHeader_1xN/2xN,
                # ScrewTerminal_1xN, Potentiometer_3386, axial R / radial C):
                # an alias to the library pass-through, registered under the
                # friendly key.
                _library_footprint.register_th_alias(fp_val)
        except _library_footprint.FootprintResolutionError as e:
            unresolved = e
        except LibIdRefused as e:   # SR-2655: refused in non-strict mode too
            msg = f"parts[{i}] ({ref}) footprint: {e}"
            raise LibIdRefused(msg) from None
        if strict and fp_val not in FOOTPRINT_CATALOG:
            missing.append(_MissingFootprint(i, ref, fp_val, unresolved))


#: What a caller does who wants the schematic now (#909). The refusal stops both files on purpose:
#: a build that succeeds has a whole board unless it was asked for less.
_WITHOUT_THEM = ("The schematic does not need a footprint: pass strict_footprints=False to draw it "
                 "with every part and leave the part(s) named here off the board "
                 "('skipped_parts' in the result).")


def _refuse_missing_footprints(missing: list[_MissingFootprint]) -> None:
    """Raise once for every part a strict parse found no footprint for (#1039).

    ``FootprintResolutionError`` when each miss is a library id, else SR-791's
    ``UnregisteredFootprintError``. Both are ``ValueError``s and carry ``parts``.
    """
    if not missing:
        return
    pairs = list(dict.fromkeys((str(m.ref), str(m.footprint)) for m in missing))
    by_id: dict[str, list[_MissingFootprint]] = {}
    for m in missing:
        if m.unresolved is not None:
            by_id.setdefault(m.unresolved.fp_id, []).append(m)
    reasons = [
        ms[0].unresolved.reason(" for " + ", ".join(
            m.where if m.footprint == fp_id else m.described for m in ms))
        for fp_id, ms in by_id.items()]
    unnamed = [m for m in missing if m.unresolved is None]
    if not unnamed:
        raise _library_footprint.FootprintResolutionError.for_parts(
            missing[0].unresolved, pairs, [*reasons, _WITHOUT_THEM])
    empty = [m.where for m in unnamed if m.is_empty]
    unknown = [m.described for m in unnamed if not m.is_empty]
    summary = (f"{len(pairs)} part(s) have a footprint that is not in catalog and could not be "
               f"resolved as a KiCad library id or a TH catalog family.")
    remedy = (
        f"To use a real KiCad footprint pass its fully-qualified "
        f"'Lib:Footprint' id (e.g. 'Package_SO:MSOP-8_3x3mm_P0.65mm'). "
        f"TH families: DIP-<N>, PinHeader_1x<N>, PinHeader_2x<N>, "
        f"ScrewTerminal_1x<N>, Potentiometer_3386, R_Axial_THT, "
        f"C_Radial_THT, C_Disc_THT. Or register a land pattern: "
        f"fetch_footprint(), generate_footprint_qfn / "
        f"generate_footprint_soic / generate_footprint_bga / "
        f"generate_footprint_twopad, or "
        f"pcb_writer.register_footprint(key, entry). "
        f"Catalog keys: {sorted(FOOTPRINT_CATALOG)}"
    )
    lines = [
        summary,
        *([f"Empty 'footprint' field: {', '.join(empty)}."] if empty else []),
        *([f"Unknown name: {', '.join(unknown)}."] if unknown else []),
        *reasons,
        _WITHOUT_THEM,
        remedy,
    ]
    raise UnregisteredFootprintError(pairs, message="\n".join(lines))


def _parse_part_unit(
    *,
    p,
    seen_units,
    explicit_unit,
    parts,
) -> tuple:
    """The part's ref and SR-229 unit: record it in ``seen_units`` / ``explicit_unit``, refusing a
    repeated ref that does not declare distinct units consistently.

    Extracted verbatim from ``parse_spec``'s part loop (SR-1812).
    """
    ref = p["ref"]
    has_unit = p.get("unit") is not None
    unit_val = int(p["unit"]) if has_unit else 1
    if ref in seen_units:
        if not (explicit_unit[ref] and has_unit):
            raise ValueError(
                f"duplicate reference {ref!r} (multi-unit parts must "
                "declare an explicit distinct 'unit' on EVERY entry "
                "sharing the ref)")
        if unit_val in seen_units[ref]:
            raise ValueError(
                f"duplicate reference {ref!r}: unit {unit_val} declared "
                "twice (each entry of a multi-unit part places ONE "
                "distinct unit)")
        # All units of one part are one component: footprint / value /
        # symbol must agree. Contradictions would silently pick a winner
        # at PCB emission — fail loudly instead.
        first = parts[seen_units[ref][min(seen_units[ref])]]
        for fname, prev_v, new_v in (
            ("footprint", first.footprint, p["footprint"]),
            ("value", first.value, p["value"]),
            ("symbol", first.symbol, p.get("symbol")),
            # SR-748: one physical part is in one domain; units disagreeing
            # would let the checker see whichever entry it looked at.
            ("isolation_domain", first.isolation_domain,
             p.get("isolation_domain")),
        ):
            if prev_v != new_v:
                raise ValueError(
                    f"multi-unit reference {ref!r}: contradictory {fname} "
                    f"({prev_v!r} vs {new_v!r}) — all units of one part "
                    "share one footprint/value/symbol")
        seen_units[ref][unit_val] = len(parts)
    else:
        seen_units[ref] = {unit_val: len(parts)}
        explicit_unit[ref] = has_unit
    # SR-320 library pass-through: a footprint value containing ':' is a
    # fully-qualified KiCad ``Lib:Footprint`` id. Resolve + register it into
    # the catalog (from the shipped .pretty dirs) so every geometry consumer
    # and the emitter can use it. A miss raises a clear FootprintResolutionError
    # (milestone 5 — no silent SOIC substitution). Runs even when
    # ``strict=False`` so the PCB emit path always has a real land pattern.
    return ref, unit_val


def _parse_placement_prefs(raw, part_refs: "set[str]") -> "Optional[PlacementPrefs]":
    """Parse + validate a ``placement_prefs`` block (SR-337). ``None``/absent ⇒
    ``None`` (byte-identical default placement).

    Raises ``ValueError`` on: a non-dict block; a ``density`` outside
    :data:`DENSITY_ENUM`; a non-bool ``silk_room``; a malformed
    ``edge_connectors`` (not a list of ref strings) or ``keep_together`` (not a
    list of ≥2-ref lists); or any ref that isn't a known part.
    """
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError(
            f"'placement_prefs' must be a dict, got {type(raw).__name__}")

    density = raw.get("density")
    if density is not None and density not in DENSITY_ENUM:
        raise ValueError(
            f"placement_prefs.density {density!r} not in DENSITY_ENUM "
            f"(accepted: {sorted(DENSITY_ENUM)})")

    silk_room = raw.get("silk_room", False)
    if not isinstance(silk_room, bool):
        raise ValueError(
            f"placement_prefs.silk_room must be a boolean, got {silk_room!r}")

    ec_raw = raw.get("edge_connectors", []) or []
    if not isinstance(ec_raw, list):
        raise ValueError(
            f"placement_prefs.edge_connectors must be a list, "
            f"got {type(ec_raw).__name__}")
    edge_connectors: list[str] = []
    for j, ref in enumerate(ec_raw):
        if not isinstance(ref, str):
            raise ValueError(
                f"placement_prefs.edge_connectors[{j}] must be a ref string, "
                f"got {ref!r}")
        if ref not in part_refs:
            raise ValueError(
                f"placement_prefs.edge_connectors[{j}] references unknown "
                f"part {ref!r}")
        edge_connectors.append(ref)

    kt_raw = raw.get("keep_together", []) or []
    if not isinstance(kt_raw, list):
        raise ValueError(
            f"placement_prefs.keep_together must be a list of ref-lists, "
            f"got {type(kt_raw).__name__}")
    keep_together: list[list[str]] = []
    for j, group in enumerate(kt_raw):
        if not isinstance(group, (list, tuple)) or len(group) < 2:
            raise ValueError(
                f"placement_prefs.keep_together[{j}] must be a list of "
                f"≥2 refs, got {group!r}")
        grp: list[str] = []
        for ref in group:
            if not isinstance(ref, str):
                raise ValueError(
                    f"placement_prefs.keep_together[{j}] entries must be ref "
                    f"strings, got {ref!r}")
            if ref not in part_refs:
                raise ValueError(
                    f"placement_prefs.keep_together[{j}] references unknown "
                    f"part {ref!r}")
            grp.append(ref)
        keep_together.append(grp)

    return PlacementPrefs(
        density=str(density) if density is not None else None,
        silk_room=silk_room,
        edge_connectors=edge_connectors,
        keep_together=keep_together,
        **_parse_grouping_prefs(raw),
    )


def _parse_placement(raw) -> dict | None:
    """#162: the placement brief, as written; the placer reads and checks its rows."""
    if raw is not None and not isinstance(raw, dict):
        bad = f"placement must be an object, got {type(raw).__name__}"
        raise ValueError(bad)
    return raw


def _parse_grouping_prefs(raw: dict) -> dict:
    """#162: the opt-in ``group_by`` / ``reseat_decouplers`` keys of a
    ``placement_prefs`` block, validated."""
    group_by = raw.get("group_by")
    reseat = raw.get("reseat_decouplers", False)
    bad = None
    if group_by is not None and group_by not in GROUP_BY_ENUM:
        bad = (f"placement_prefs.group_by {group_by!r} not in GROUP_BY_ENUM "
               f"(accepted: {sorted(GROUP_BY_ENUM)})")
    elif type(reseat) is not bool:
        bad = f"placement_prefs.reseat_decouplers must be a boolean, got {reseat!r}"
    if bad:
        raise ValueError(bad)
    return {"group_by": group_by, "reseat_decouplers": reseat}


def multi_unit_refs(parts: "list[PartSpec]") -> set[str]:
    """Refs that place more than one unit instance (SR-229).

    A multi-unit part appears as one ``PartSpec`` per placed unit, all
    sharing one ref; ``parse_spec`` guarantees the units are explicit,
    distinct, and footprint/value/symbol-consistent. Empty set for every
    pre-SR-229 spec.
    """
    counts: dict[str, int] = {}
    for p in parts:
        counts[p.ref] = counts.get(p.ref, 0) + 1
    return {r for r, c in counts.items() if c > 1}


def footprint_parts(parts: "list[PartSpec]") -> "list[PartSpec]":
    """One canonical entry per ref — the board view of the spec (SR-229).

    A multi-unit part has exactly ONE footprint regardless of how many
    schematic units it places; the LOWEST-unit instance is the
    deterministic source of truth for the footprint-level fields
    (footprint / value / layer / pcb pose). ``parse_spec`` already
    rejected contradictory footprint/value/symbol declarations, so the
    choice only decides pose fields. Single-unit specs return an
    order-preserving copy of the input.
    """
    best: dict[str, PartSpec] = {}
    order: list[str] = []
    for p in parts:
        cur = best.get(p.ref)
        if cur is None:
            best[p.ref] = p
            order.append(p.ref)
        elif int(p.unit) < int(cur.unit):
            best[p.ref] = p
    return [best[r] for r in order]


def describe_circuit(spec: dict | CircuitSpec) -> dict:
    """Validate a spec and return a structured summary of parts + nets.

    Useful as an agent-side sanity check before ``build_pcb`` — reports any
    parts unreachable from the net graph and the pad-connection counts per net.
    """
    if isinstance(spec, dict):
        # SR-582: advisory path — REPORT pad-on-two-nets conflicts (in
        # ``conflicting_pads`` below) instead of dying on parse_spec's refusal.
        circuit = parse_spec(spec, allow_pad_conflicts=True)
    else:
        circuit = spec

    # Map (ref, pad) → list of nets touching it
    pad_nets: dict[tuple[str, str], list[str]] = {}
    for n in circuit.nets:
        for (ref, pad) in n.nodes:
            pad_nets.setdefault((ref, pad), []).append(n.name)

    floating_pads: list[dict] = []
    conflicting_pads: list[dict] = []
    for part in circuit.parts:
        cat = catalog_entry(part)
        for (pad_num, _pos, _size) in cat["pads"]:
            if not str(pad_num):
                continue      # a hole or a mark, not a pad to connect
            nets_on = pad_nets.get((part.ref, pad_num), [])
            if not nets_on:
                floating_pads.append({"ref": part.ref, "pad": pad_num})
            elif len(nets_on) > 1:
                conflicting_pads.append({
                    "ref": part.ref, "pad": pad_num, "nets": nets_on,
                })

    return {
        "ok": True,
        "part_count": len(circuit.parts),
        "net_count": len(circuit.nets),
        "parts": [
            {"ref": p.ref, "value": p.value, "footprint": p.footprint,
             "at_mm": list(p.at_mm), "rotation_deg": p.rotation_deg,
             "layer": p.layer}
            for p in circuit.parts
        ],
        "nets": [
            {"name": n.name, "node_count": len(n.nodes),
             "nodes": [list(node) for node in n.nodes]}
            for n in circuit.nets
        ],
        "floating_pads": floating_pads,
        "conflicting_pads": conflicting_pads,
    }


# --- Phase 4c-annotate: agent-readable query helpers (R21) -----------------
#
# describe_part / describe_net surface the full per-part / per-net agent
# context — purpose, role, subsystem, plus the *relational* view (which
# other parts this one shares nets with, which parts a net connects).
# Designed for MCP-style "tell me about U7" / "what does VBUS_EN do"
# queries without making the agent re-walk the circuit graph by hand.


def describe_part(spec: dict | CircuitSpec, ref: str) -> dict:
    """Full agent context for a single part.

    Returns:
    - identity: ref, value, footprint, symbol, sheet
    - role + subsystem + purpose (R7/R21)
    - dnp flag, custom properties
    - on_nets: per-pad net membership, with peer parts on each net
      (peers list excludes the queried ref itself, lets the agent
      reason "what does this connect to?" in one hop)

    Raises ``KeyError`` when ``ref`` isn't in the circuit.
    """
    if isinstance(spec, dict):
        circuit = parse_spec(spec, strict=False)
    else:
        circuit = spec
    part = next((p for p in circuit.parts if p.ref == ref), None)
    if part is None:
        raise KeyError(f"part {ref!r} not in circuit "
                       f"(known: {sorted(p.ref for p in circuit.parts)[:8]}…)")

    on_nets: list[dict] = []
    for n in circuit.nets:
        my_pads = [pad for (r, pad) in n.nodes if r == ref]
        if not my_pads:
            continue
        peers = sorted({(r, pad) for (r, pad) in n.nodes if r != ref})
        on_nets.append({
            "net": n.name,
            "pads": my_pads,
            "net_style": n.net_style,
            "direction": n.direction,
            "purpose": n.purpose,
            "peers": [{"ref": r, "pad": p} for (r, p) in peers],
        })
    on_nets.sort(key=lambda d: d["net"])

    return {
        "ref": part.ref,
        "value": part.value,
        "footprint": part.footprint,
        "symbol": part.symbol,
        "at_mm": list(part.at_mm),
        "rotation_deg": part.rotation_deg,
        "sheet": part.sheet,
        "subsystem": part.subsystem,
        "role": part.role,
        "dnp": part.dnp,
        "purpose": part.purpose,
        "properties": dict(part.properties),
        "on_nets": on_nets,
    }


def describe_net(spec: dict | CircuitSpec, name: str) -> dict:
    """Full agent context for a single net.

    Returns:
    - name + style/direction/purpose
    - nodes: each (ref, pad) with the part's role/subsystem/purpose so
      the agent can read "this net connects role=mcu+subsystem=X to
      role=power_mgmt+subsystem=Y" without joining tables.
    - sheets: distinct sheet names this net touches.

    Raises ``KeyError`` when ``name`` isn't in the circuit.
    """
    if isinstance(spec, dict):
        circuit = parse_spec(spec, strict=False)
    else:
        circuit = spec
    net = next((n for n in circuit.nets if n.name == name), None)
    if net is None:
        raise KeyError(f"net {name!r} not in circuit "
                       f"(known: {sorted(n.name for n in circuit.nets)[:8]}…)")
    parts_by_ref = {p.ref: p for p in circuit.parts}
    nodes_out: list[dict] = []
    for (ref, pad) in net.nodes:
        p = parts_by_ref.get(ref)
        nodes_out.append({
            "ref": ref, "pad": pad,
            "value": p.value if p else None,
            "role": p.role if p else None,
            "subsystem": p.subsystem if p else None,
            "purpose": p.purpose if p else None,
            "sheet": p.sheet if p else None,
        })
    sheets = sorted({n["sheet"] for n in nodes_out if n["sheet"]})
    return {
        "name": net.name,
        "net_style": net.net_style,
        "direction": net.direction,
        **({"direction_by_sheet": dict(net.direction_by_sheet)}        # #155
           if net.direction_by_sheet else {}),
        "purpose": net.purpose,
        "node_count": len(net.nodes),
        "nodes": nodes_out,
        "sheets": sheets,
    }



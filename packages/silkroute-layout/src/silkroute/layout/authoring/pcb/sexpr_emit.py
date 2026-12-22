"""Core ``.kicad_pcb`` S-expression emission (pads, footprints, escaping).

Moved verbatim out of :mod:`kicad_mcp.authoring.pcb_writer` (SR-604); the
original module re-exports every name defined here.
"""
from __future__ import annotations

import uuid as _uuid
from typing import Optional

from silkroute.core import sexpr
from silkroute.core.authoring.pcb.spec_model import PartSpec
from silkroute.parts.authoring import library_footprint as _library_footprint
from silkroute.parts.authoring.pcb import custom_pad as _custom_pad
from silkroute.parts.authoring.pcb import text_angle as _text_angle
from silkroute.parts.authoring.pcb.footprint_registry import (
    catalog_entry,
    footprint_namespace_for,
    model_3d_for,
)

from .emit_geom import _effective_pose

KICAD_FORMAT_VERSION = 20241229
GENERATOR_NAME = "kicad_mcp"
GENERATOR_VERSION = "0.1"
# --- S-expression emission ---


# KiCad's own table for a two-layer board, less ``User.1``-``User.4`` (#105). A
# layer the board does not declare is dropped on load from every footprint rule
# area that names it, its stackup row is resaved as a dielectric, and
# ``kicad-cli pcb export gerbers`` writes no file for it: with no ``F.Paste``
# row an emitted board had no stencil gerber.
_LAYER_BLOCK = """\
	(layers
		(0 "F.Cu" signal)
		(2 "B.Cu" signal)
		(9 "F.Adhes" user "F.Adhesive")
		(11 "B.Adhes" user "B.Adhesive")
		(13 "F.Paste" user)
		(15 "B.Paste" user)
		(5 "F.SilkS" user "F.Silkscreen")
		(7 "B.SilkS" user "B.Silkscreen")
		(1 "F.Mask" user)
		(3 "B.Mask" user)
		(17 "Dwgs.User" user "User.Drawings")
		(19 "Cmts.User" user "User.Comments")
		(21 "Eco1.User" user "User.Eco1")
		(23 "Eco2.User" user "User.Eco2")
		(25 "Edge.Cuts" user)
		(27 "Margin" user)
		(31 "F.CrtYd" user "F.Courtyard")
		(29 "B.CrtYd" user "B.Courtyard")
		(35 "F.Fab" user)
		(33 "B.Fab" user)
	)"""

_SETUP_BLOCK = """\
	(setup
		(pad_to_mask_clearance 0)
		(allow_soldermask_bridges_in_footprints no)
	)"""


def _deterministic_uuid(seed: str) -> str:
    """Stable UUID-5 from a seed so two runs with the same spec diff cleanly."""
    return str(_uuid.uuid5(_uuid.NAMESPACE_URL, f"kicad_mcp://{seed}"))


def _pad_uuid_seeds(prefix: str, pad_nums) -> list[str]:
    """One uuid seed per pad of a footprint, in pad order (SR-3502).

    The first pad of a number keeps ``<prefix>:<num>``, the seed every pad had
    before; a later pad of the same number gets ``<prefix>:<num>:<k>``, ``k``
    counting from 1. A catalog footprint may carry one pin on several pads
    (SOT-223's tab and centre lead are both pad 2; an ingested footprint's split
    exposed pad), and KiCad resolves a DRC item by uuid, so two pads on one seed
    are one item to it. A footprint without a repeated number is unchanged,
    byte for byte. An ordinal that would land on another pad's own seed (a pad
    named ``2:1`` beside two pads ``2``) is skipped."""
    nums = [str(n) for n in pad_nums]
    taken = {f"{prefix}:{n}" for n in nums}
    seen: dict[str, int] = {}
    seeds: list[str] = []
    for n in nums:
        k = seen.get(n, 0)
        seed = f"{prefix}:{n}"
        if k:
            while (seed := f"{prefix}:{n}:{k}") in taken:
                k += 1
            taken.add(seed)
        seen[n] = k + 1
        seeds.append(seed)
    return seeds


def _emit_pad(part: PartSpec, pad_num: str, pad_pos: tuple[float, float],
              pad_size: tuple[float, float], net_id: int, net_name: str,
              rot_deg: float = 0.0, meta: Optional[dict] = None,
              uuid_seed: str | None = None, custom: tuple | None = None) -> str:
    """One pad block, indented two tabs (inside a footprint block).

    ``rot_deg`` is the footprint's rotation. KiCad rotates the pad's *position*
    (the local ``(at px py)`` offset) by the footprint angle, but it orients the
    pad *shape* from the pad's own angle — so a rotated footprint whose pads omit
    that angle keeps axis-aligned pad rectangles and a fine-pitch row (SOIC at
    90°/270°) collides. Real KiCad-saved boards record the rotation in each
    pad's ``(at px py angle)`` (e.g. a -90° footprint stores pad angle 270) while
    leaving the local offset un-rotated; we mirror that. The angle is normalised
    to ``[0, 360)`` and omitted at 0° so every unrotated footprint stays
    byte-identical with pre-16 output. (See the CLAUDE.md pad-rotation note: the
    *offset* must not be pre-rotated — only the angle is added.)

    ``meta`` (optional, SR-320/SR-314) declares a non-default pad kind so a catalog
    entry can carry through-hole pads. Keys: ``pad_type`` (``smd`` |
    ``thru_hole`` | ``np_thru_hole``), ``drill_mm`` (float — required for TH),
    ``shape`` (``circle`` | ``oval`` | ``rect`` | ``roundrect``), and optional
    ``layers`` (explicit layer list). ``meta is None`` or ``pad_type == "smd"``
    keeps the historical SMD ``roundrect`` block byte-identical.

    ``uuid_seed`` (SR-3502) is the pad's seed from :func:`_pad_uuid_seeds`, which
    tells two pads of one number apart; ``None`` is ``<ref>:pad:<num>``.

    ``custom`` (#183) is the pad's ``pad_primitives`` row
    (:mod:`silkroute.parts.authoring.pcb.custom_pad`): the pad is written as a
    ``custom`` pad, ``(size …)`` its anchor, with the row's ``(options …)`` and
    ``(primitives …)``. ``None`` keeps every other pad byte-identical."""
    px, py = pad_pos
    w, h = pad_size
    pad_uuid = _deterministic_uuid(uuid_seed or f"{part.ref}:pad:{pad_num}")
    prot = rot_deg % 360.0
    at_line = (f"(at {px:.4f} {py:.4f} {prot:g})" if prot
               else f"(at {px:.4f} {py:.4f})")

    pad_type = (meta or {}).get("pad_type", "smd")
    if pad_type in ("thru_hole", "np_thru_hole"):
        return _emit_th_pad(part, pad_num, at_line, w, h, net_id, net_name,
                            pad_uuid, meta or {}, custom=custom)

    # A part on the back (``B.Cu``) carries its SMD pads on the back copper/mask/
    # paste, and ``pad_pos`` is already in the frame KiCad's flip stores — the
    # front-side offset with ``y`` negated — because ``catalog_entry(part)``
    # hands a back-side part its pads that way (SR-3506, ``back_side.back_entry``).
    # KiCad reads the file as written on either side, so the un-mirrored offsets
    # this used to write were the land pattern seen through the board: the
    # mirror image of the package. A catalog pad has no angle of its own, so the
    # footprint rotation is its angle on both sides.
    pad_layers = ('"B.Cu" "B.Mask" "B.Paste"' if part.layer.startswith("B.")
                  else '"F.Cu" "F.Paste" "F.Mask"')
    if custom is not None:
        return f"""\
		(pad "{sexpr.escape(pad_num)}" smd custom
			{at_line}
			(size {w:.4f} {h:.4f})
			(layers {pad_layers})
			(net {net_id} "{_escape(net_name)}")
			(pintype "passive"){_custom_lines(custom)}
			(uuid "{pad_uuid}")
		)"""
    return f"""\
		(pad "{sexpr.escape(pad_num)}" smd roundrect
			{at_line}
			(size {w:.4f} {h:.4f})
			(layers {pad_layers})
			(roundrect_rratio 0.25)
			(net {net_id} "{_escape(net_name)}")
			(pintype "passive")
			(uuid "{pad_uuid}")
		)"""


def _custom_lines(custom: tuple) -> str:
    """A custom pad's ``(options …)`` / ``(primitives …)`` lines, each on a new
    line three tabs in (``custom`` is a ``pad_primitives`` row, #183)."""
    _x, _y, options, primitives = custom
    return "".join("\n" + _custom_pad.indent(text, 3)
                   for text in (options, primitives) if text)


def _emit_th_pad(part: PartSpec, pad_num: str, at_line: str, w: float, h: float,
                 net_id: int, net_name: str, pad_uuid: str, meta: dict,
                 custom: tuple | None = None) -> str:
    """One through-hole ``(pad …)`` block (SR-314/SR-320).

    Emits a ``thru_hole`` or ``np_thru_hole`` pad with a ``(drill …)`` and the
    ``*.Cu *.Mask`` layer span a drilled land needs (copper on every layer, mask
    opening both sides). ``np_thru_hole`` (a non-plated mechanical hole) carries
    no net. A ``roundrect`` shape adds the ``(roundrect_rratio 0.25)`` line KiCad
    requires; every other shape (``circle`` | ``oval`` | ``rect``) omits it. The
    drill is a single round hole; oval-slot drills are not modelled (no TH source
    footprint we emit needs one — they parse to a single ``drill_mm``)."""
    pad_type = meta.get("pad_type", "thru_hole")
    shape = meta.get("shape") or "circle"
    if custom is not None:
        shape = "custom"
    elif shape not in ("circle", "oval", "rect", "roundrect"):
        shape = "circle"
    drill = meta.get("drill_mm")
    layers = meta.get("layers") or ["*.Cu", "*.Mask"]
    layers_str = " ".join(f'"{lyr}"' for lyr in layers)
    drill_line = f"\n\t\t\t(drill {drill:g})" if drill else ""
    rratio_line = "\n\t\t\t(roundrect_rratio 0.25)" if shape == "roundrect" else ""
    # np_thru_hole = unplated mechanical hole → no net node.
    net_line = ("" if pad_type == "np_thru_hole"
                else f'\n\t\t\t(net {net_id} "{_escape(net_name)}")')
    return f"""\
		(pad "{sexpr.escape(pad_num)}" {pad_type} {shape}
			{at_line}
			(size {w:.4f} {h:.4f}){drill_line}
			(layers {layers_str}){rratio_line}{net_line}
			(pintype "passive"){_custom_lines(custom) if custom else ""}
			(uuid "{pad_uuid}")
		)"""


def _emit_footprint(part: PartSpec, pad_net_assignments: dict[str, tuple[int, str]],
                    ref_at: Optional[tuple[float, float]] = None) -> str:
    """One footprint block.

    ``pad_net_assignments[pad_num]`` = (net_id, net_name). Pads without an
    assignment are placed on net 0 (unnamed) — the DRC unconnected-items
    check flags them.

    ``ref_at`` overrides the silk Reference designator's footprint-local offset
    (default ``(0, -1.5)``, emitted as the literal ``0 -1.5``). The ref-silk
    de-overlap pass (:func:`_resolve_ref_silk_offsets`) passes a nudged offset
    for designators that would otherwise collide on a tightly-packed board;
    ``None`` keeps the byte-identical default so a clean board is unchanged.
    """
    cat = catalog_entry(part)
    fp_uuid = _deterministic_uuid(f"{part.ref}:footprint")
    # SR-320 library pass-through: an entry carrying the raw .kicad_mod text is
    # rendered verbatim-equivalent (real pad names, TH drills, silk/courtyard/
    # fab graphics, 3D model), with nets bound by pad name and the placement
    # rotation on the outer (at …). Catalog families fall through to the
    # byte-identical hand-emitter below.
    if cat.get("library_source_text"):
        bx, by, brot = _effective_pose(part)
        return _library_footprint.emit_library_footprint(
            part, cat, pad_net_assignments, bx, by, brot, fp_uuid)
    # SR-417: class-correct name for chip passives (C_0402, not R_0402 for a cap);
    # everything else keeps the entry's static namespace.
    fp_name = footprint_namespace_for(part.ref, part.footprint)
    ref_uuid = _deterministic_uuid(f"{part.ref}:property:Reference")
    val_uuid = _deterministic_uuid(f"{part.ref}:property:Value")
    bx, by, brot = _effective_pose(part)
    at_str = f"{bx:.4f} {by:.4f}"
    if brot:
        at_str += f" {brot:g}"
    # Silk/fab reference + value follow the part to the back so a flipped part's
    # designators read from the bottom (cosmetic; keeps the back-side board legible).
    # Their offsets are this emitter's own choice, not footprint geometry, so
    # they are NOT mirrored: ``silk_labels`` models the offset it is given.
    silk_layer = "B.SilkS" if part.layer.startswith("B.") else "F.SilkS"
    fab_layer = "B.Fab" if part.layer.startswith("B.") else "F.Fab"
    # Back-layer text must be mirrored (KiCad reads it through the board) — else
    # DRC flags ``nonmirrored_text_on_back_layer``.
    justify = " (justify mirror)" if part.layer.startswith("B.") else ""
    # #112: a text's angle in a board file is absolute (SR-3556), so the
    # Reference / Value turn with the part, as a library part's do and as the
    # silk text models (``silk_labels._ref_text_box``, ``silk_ladder``) assume.
    text_ang = _catalog_text_angle(brot, back=part.layer.startswith("B."))

    # Optional per-pad metadata for non-SMD pads (SR-314/SR-320). Absent for every
    # historical all-SMD catalog family ⇒ ``_emit_pad`` keeps the byte-identical
    # ``smd roundrect`` path.
    pad_meta = cat.get("pad_meta") or {}
    pad_blocks: list[str] = []
    seeds = _pad_uuid_seeds(f"{part.ref}:pad", [p[0] for p in cat["pads"]])
    for (pad_num, pad_pos, pad_size), seed in zip(cat["pads"], seeds, strict=True):
        net_id, net_name = pad_net_assignments.get(pad_num, (0, ""))
        pad_blocks.append(_emit_pad(part, pad_num, pad_pos, pad_size, net_id,
                                    net_name, rot_deg=brot,
                                    meta=pad_meta.get(pad_num), uuid_seed=seed,
                                    custom=_custom_pad.row_for(cat, pad_num, pad_pos)))

    # 3D model reference (SR-318): dynamic catalog entries may carry an explicit
    # ``model`` (+ optional ``model_offset``); static keys resolve through the
    # verified FOOTPRINT_3D_MODEL map. No match → no block (bare body in 3D,
    # never fatal).
    if cat.get("model"):
        resolved = (cat["model"], tuple(cat.get("model_offset", (0.0, 0.0, 0.0))))
    else:
        resolved = model_3d_for(part.ref, part.footprint)
    model_block = ""
    if resolved is not None:
        model_path, (ox, oy, oz) = resolved
        model_block = f"""
		(model "{sexpr.escape(model_path)}"
			(offset
				(xyz {ox:g} {oy:g} {oz:g})
			)
			(scale
				(xyz 1 1 1)
			)
			(rotate
				(xyz 0 0 0)
			)
		)"""

    return f"""\
	(footprint "{sexpr.escape(fp_name)}"
		(layer "{part.layer}")
		(uuid "{fp_uuid}")
		(at {at_str})
		(attr {cat["attr"]}{" dnp" if getattr(part, "dnp", False) else ""})
		(property "Reference" "{_escape(part.ref)}"
			(at {'0 -1.5' if ref_at is None else f'{ref_at[0]:g} {ref_at[1]:g}'} {text_ang})
			(layer "{silk_layer}")
			(uuid "{ref_uuid}")
			(effects (font (size 1 1) (thickness 0.15)){justify})
		)
		(property "Value" "{_escape(part.value)}"
			(at 0 1.5 {text_ang})
			(layer "{fab_layer}")
			(uuid "{val_uuid}")
			(effects (font (size 1 1) (thickness 0.15)){justify})
		)
{chr(10).join(pad_blocks)}{_courtyard_block(part)}{_fab_block(part, brot)}
		(embedded_fonts no){model_block}
	)"""


def _catalog_text_angle(brot: float, *, back: bool) -> str:
    """The angle a catalog part's Reference / Value is stored at (#112).

    The emitter's text is at angle 0 in the footprint's own frame, so it is
    stored the way SR-3556 measured pcbnew storing a library text at angle 0:
    front ``r``; back ``180 + r`` (the flip's ``180 - 0``), then folded by 180
    because KiCad keeps the text upright. The fold's justification swap is a
    no-op here: the text is centred (``justify mirror`` only). Written as
    pcbnew writes it, ``0`` included, so an unrotated part is unchanged."""
    node = sexpr.loads(f'(property "Reference" "" (at 0 0 {180 if back else 0}))')
    _text_angle.store_text_angle(node, float(brot or 0.0), back=back)
    return f"{_text_angle.text_angle(sexpr.first(node, 'at')):g}"


def _courtyard_block(part: PartSpec) -> str:
    """SR-2085: the ``*.CrtYd`` rectangle of a catalog-emitted footprint — the
    placer's own spacing envelope at 0° (pads ∪ drawn body/courtyard, grown by
    ``COURTYARD_CLEARANCE_MM``; :func:`footprint_geom.emitted_courtyard_local`),
    footprint-local so KiCad applies the outer ``(at … rot)`` itself.

    Without it KiCad's ``courtyards_overlap`` had nothing to compare on any
    catalog or ingested part and missed every real overlap (SR-2080: 4 of 4).
    The courtyard follows the part to the back like its pads: mirrored with
    them (SR-3506 — :func:`footprint_geom.emitted_courtyard_local` is built from
    the back-side entry)."""
    from .footprint_geom import emitted_courtyard_local
    x0, y0, x1, y1 = emitted_courtyard_local(part)
    side = "B" if part.layer.startswith("B.") else "F"
    uid = _deterministic_uuid(f"{part.ref}:courtyard")
    return f"""
		(fp_rect
			(start {x0:.4f} {y0:.4f})
			(end {x1:.4f} {y1:.4f})
			(stroke (width 0.05) (type solid))
			(fill no)
			(layer "{side}.CrtYd")
			(uuid "{uid}")
		)"""


def _fab_block(part: PartSpec, brot: float) -> str:
    """SR-2608: body outline, pin-1 mark and ``${REFERENCE}`` on ``*.Fab``."""
    from .fab_layer import fab_block
    return fab_block(part, brot)


# The shared KiCad string writer: a line break in a value or a net name used to
# go out raw, which KiCad cannot load (SR-3518).
_escape = sexpr.escape



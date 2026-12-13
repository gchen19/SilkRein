"""Productivity tool: seed Phase 10b groundtruth pad geometry from UltraLibrarian.

Labelling a 484-ball BGA by hand is miserable. UL ships authoritative
``.kicad_mod`` files with real pad positions and sizes already extracted
from the manufacturer's land-pattern drawing — we can copy that geometry
into ``groundtruth.json.pads[]`` as a high-confidence starting point and
leave pin classification (the truly human task) for the reviewer.

UL is **not** ground truth:

* UL's footprint can disagree with the datasheet's own recommended land
  pattern. When they differ, the datasheet wins and the reviewer should
  overwrite the seeded pads.
* UL does not ship pin-function classification at all.
* UL's `.kicad_mod` doesn't always include an ``exposed_pad`` entry the way
  the schema expects — heuristic detection ("pad at origin, large size")
  can surface it, but it's opt-in.

Use this to accelerate the first pass, then validate against the PDF.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from silkroute.parts.corpus.phase_10b import Part, load_part
from silkroute.parts.footprints.parse import parse_kicad_mod, to_groundtruth_pads


@dataclass
class SeedResult:
    """Summary of what ``seed_pads_from_ultralibrarian`` did."""
    ok: bool
    part_slug: str
    source_mod: Optional[str]
    pad_count: int
    exposed_pad_inferred: bool
    reason: Optional[str] = None


def seed_pads_from_ultralibrarian(
    part: Part | str,
    *,
    pick_mod: Optional[Path | str] = None,
    infer_exposed_pad: bool = True,
    overwrite_existing: bool = False,
) -> SeedResult:
    """Populate ``groundtruth.json.pads[]`` from the part's UL ``.kicad_mod``.

    ``part`` accepts a :class:`Part` instance (preferred) or a slug string
    that will be loaded via :func:`load_part`.

    ``pick_mod`` selects which UL mod to use when a part dir has multiple
    (e.g. a BGA with a thermal-via variant). Default: the first one
    discovered. Pass the path explicitly when the default picks wrong.

    ``infer_exposed_pad``: if True, any UL pad at the footprint origin with
    min-dim > 1.5mm is surfaced as ``groundtruth.exposed_pad`` (QFN-EP
    convention). Set False to disable — some packages (TO-220 with a heat
    tab on a silkscreen label) would false-positive.

    ``overwrite_existing`` guards against blowing away a hand-edited
    ``pads[]`` by accident. Default False: the function refuses to write if
    the existing pads list has any entry without ``"TODO"`` placeholders.
    Pass True to force.

    Returns a :class:`SeedResult` describing what happened. Raises on
    filesystem errors; refuses-to-write conditions come back as ``ok=False``
    with ``reason``.
    """
    p: Part = part if isinstance(part, Part) else load_part(part)

    if not p.has_ultralibrarian():
        return SeedResult(
            ok=False, part_slug=p.slug, source_mod=None,
            pad_count=0, exposed_pad_inferred=False,
            reason=f"no .kicad_mod under {p.ultralibrarian_dir}",
        )

    if pick_mod:
        mod_path = Path(pick_mod)
        if not mod_path.is_file():
            return SeedResult(
                ok=False, part_slug=p.slug, source_mod=str(mod_path),
                pad_count=0, exposed_pad_inferred=False,
                reason=f"pick_mod not found: {mod_path}",
            )
    else:
        mod_path = p.ultralibrarian_mod_files()[0]

    fp = parse_kicad_mod(mod_path)

    gt = p.load_groundtruth()
    existing = gt.get("pads") or []
    if existing and not overwrite_existing:
        if not _all_pads_still_todo(existing):
            return SeedResult(
                ok=False, part_slug=p.slug, source_mod=str(mod_path),
                pad_count=len(fp.pads), exposed_pad_inferred=False,
                reason="groundtruth.pads[] contains hand-edited entries; "
                       "pass overwrite_existing=True to replace",
            )

    new_pads = to_groundtruth_pads(fp)

    exposed_pad_inferred = False
    if infer_exposed_pad and gt.get("exposed_pad") in (None, {"size_mm": ["TODO", "TODO"],
                                                               "position_mm": [0, 0],
                                                               "thermal_via_recommended": True}):
        ep = _infer_exposed_pad(fp)
        if ep is not None:
            gt["exposed_pad"] = ep
            # The EP pad was already copied into new_pads by the parser; leave
            # it there since KiCad footprints carry EPs as numbered pads (and
            # the extractor output will too). The `exposed_pad` key is an
            # additional semantic annotation, not a structural duplicate.
            exposed_pad_inferred = True

    gt["pads"] = new_pads
    gt["pin_count"] = fp.pin_count or gt.get("pin_count")
    p.save_groundtruth(gt)

    return SeedResult(
        ok=True, part_slug=p.slug, source_mod=str(mod_path),
        pad_count=len(new_pads), exposed_pad_inferred=exposed_pad_inferred,
    )


def _all_pads_still_todo(pads: list[dict]) -> bool:
    """True if every pad still carries ``TODO`` placeholders — scaffolded state."""
    for p in pads:
        pos = p.get("position_mm", [])
        size = p.get("size_mm", [])
        if any(isinstance(v, str) and "TODO" in v for v in list(pos) + list(size)):
            continue
        # A pad with real numeric coords means someone edited by hand.
        return False
    return True


def _infer_exposed_pad(fp) -> Optional[dict]:
    """Return an exposed_pad dict if the footprint has an EP-like pad."""
    for pad in fp.pads:
        if pad.is_exposed_pad_like():
            return {
                "size_mm":     [round(pad.size_mm[0], 4), round(pad.size_mm[1], 4)],
                "position_mm": [round(pad.position_mm[0], 4), round(pad.position_mm[1], 4)],
                "thermal_via_recommended": True,
            }
    return None

"""Phase 11d — generic catalog footprints -> the ordered part's real land pattern.

Phase 11c resolves a generic extracted part (``C1 "10uF"``) to a concrete MPN
+ package (``GRM21BR71A106KA73K``, 0805). But the emitted ``.kicad_pcb`` still
carries a GENERIC catalog land pattern, not the chosen part's real footprint.
This module closes that gap: for every 11c-resolved part it fetches the real
``.kicad_mod`` (KiCad's stock libraries first, then LCSC, see
:data:`footprints.registry.DEFAULT_BACKEND_ORDER`) and rewrites the part's
``footprint`` to that land pattern.

The board emitter reads ``FOOTPRINT_CATALOG[part.footprint]``. A fetched file
is registered there with its text, the way a stock library footprint is
(:func:`.library_footprint.build_catalog_entry`), so it is written verbatim:
mounting holes, slots, silkscreen, keepouts and pad shapes included. Before
#576 only its numbered pads were copied and all of that was lost.

Design choices (mirroring :mod:`mpn_resolver`, which worked cleanly for 11c):
  - ``fetch_fn`` is injectable, so the whole resolver is unit-testable offline
    with a fake fetch — no network, no key. The default lazily binds
    :func:`footprints.registry.fetch_footprint`.
  - Per-part GRACEFUL FALLBACK to the generic catalog, always with a logged
    reason — no silent generic substitution. Triggers: no MPN (design-
    dependent / unresolved), fetch miss, unparseable footprint / no numbered
    pads, validation failure, or a pad-count vs pin-count mismatch. (Through-
    hole footprints now resolve — since SR-314/SR-320 the emitter renders drills
    from ``pad_meta`` — so they are no longer a fallback trigger.)
  - Deterministic: catalog keys derive from the MPN, geometry from the file.
    Never raises on a normal-failure path — the template always builds.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from silkroute.parts.authoring.pcb import custom_pad
from silkroute.parts.authoring.pcb.footprint_registry import register_footprint
from silkroute.parts.footprints.parse import Footprint, parse_kicad_mod

# A fetch backend is any callable shaped like ``registry.fetch_footprint``:
#   (part_number, pretty_dir, *, manufacturer) -> object with
#   ``.ok`` / ``.kicad_mod_path`` / ``.backend`` (a FetchResult, or any stand-in).
FetchFn = Callable[..., Any]

# The owned-library namespace 11d writes resolved entries under. Keeps real
# keys (``11d:GRM21BR71A106KA73K``) from colliding with the static catalog
# families (``0805``, ``QFN-32``).
LIB_PREFIX = "11d"

# Pad types the emitter still cannot represent. Since SR-314/SR-320 the emitter
# handles ``thru_hole`` / ``np_thru_hole`` (``_emit_pad`` emits real drills from
# a catalog entry's ``pad_meta``), so this set is now empty — a fetched TH
# ``.kicad_mod`` (generate_part DIP-8, generate_connector header) flows straight
# into ``build_pcb`` instead of falling back to a generic SMD land.
_UNSUPPORTED_PAD_TYPES: set[str] = set()

_PASSIVE_CLASSES = {
    "capacitor", "resistor", "inductor", "diode", "led",
    "thermistor", "ferrite", "crystal", "fuse",
}


def _safe_stem(part_number: str) -> str:
    """Sanitize an MPN into a catalog-key / filename stem (mirrors registry)."""
    return re.sub(r"[^A-Za-z0-9_-]+", "_", part_number).strip("_") or "part"


def _is_ic(part: dict) -> bool:
    return (part.get("type") or "").strip().lower() not in _PASSIVE_CLASSES


# --- .kicad_mod -> catalog-entry adapter -----------------------------------


def drawn_extents(fp: Footprint) -> dict:
    """What the footprint DRAWS beyond its pads, footprint-local mm (SR-2068).

    ``{"body_bbox": (x0, y0, x1, y1), "courtyard_bbox": (x0, y0, x1, y1)}`` —
    each key present only when the file draws that layer. ``body_bbox`` is the
    bbox of the ``*.Fab`` graphics (the package outline), ``courtyard_bbox``
    that of the ``*.CrtYd`` graphics. Both are stroke CENTRELINES: the line is
    where the body / courtyard edge is, its width is drafting.

    The pad union is not the part. A leadless package's lands can sit well
    inside its body on the side that carries none (TI ``RWL0009A``: pads reach
    y = -0.99 mm, the body -1.30 mm), and a placer that sizes the part by its
    pads seats a neighbour on top of the package.

    SR-2080: a ``*.Fab`` SHAPE lying wholly outside the drawn courtyard is an
    annotation, not the package. Vendor exports (TE ``2328702-6``, Amphenol
    ``F3311A7H121024E200``) put the pin-1 marker there — a 0.76 mm circle
    1.25 mm beyond the courtyard — and counting it made the part 1.88 mm
    deeper than it is: at a board edge the 6-way FFC came out long axis
    ACROSS the edge and the 24-way sat 2.36 mm inboard. A shape is the
    graphics that touch one another (an outline drawn as four lines is one
    shape), judged by its bbox: a body that crosses its courtyard, or encloses
    it (the generated pin header draws its courtyard 0.17 mm INSIDE its body),
    still counts in full — that one is plastic. With no drawn courtyard there
    is nothing to judge by, and every ``*.Fab`` graphic counts.
    """
    from silkroute.core import sexpr
    from silkroute.parts.authoring.pcb.footprint_graphics import (
        _graphic_layer,
        _graphic_local_points,
    )

    drawn: dict[str, list[tuple[float, float, float, float]]] = {}
    for node in fp.raw_body:
        if not isinstance(node, list) or not (sexpr.tag_of(node) or "").startswith("fp_"):
            continue
        layer = _graphic_layer(node)
        key = ("body_bbox" if layer.endswith(".Fab")
               else "courtyard_bbox" if layer.endswith(".CrtYd") else None)
        if key is None:
            continue
        pts, _width = _graphic_local_points(node)
        if not pts:
            continue          # fp_text and friends: not an outline
        drawn.setdefault(key, []).append((
            min(x for x, _y in pts), min(y for _x, y in pts),
            max(x for x, _y in pts), max(y for _x, y in pts)))

    def union(rects):
        return (min(r[0] for r in rects), min(r[1] for r in rects),
                max(r[2] for r in rects), max(r[3] for r in rects))

    out: dict = {}
    if "courtyard_bbox" in drawn:
        out["courtyard_bbox"] = c = union(drawn["courtyard_bbox"])
        # SR-2080: keep only the *.Fab shapes that reach the courtyard.
        drawn["body_bbox"] = [
            box for box in map(union, _touching_groups(drawn.get("body_bbox", [])))
            if not (box[2] < c[0] or box[0] > c[2] or box[3] < c[1] or box[1] > c[3])]
    if drawn.get("body_bbox"):
        out["body_bbox"] = union(drawn["body_bbox"])
    return out


# SR-2080: graphics whose bboxes come this close are one drawn shape (shared
# line endpoints, to drafting precision).
_SHAPE_TOUCH_MM = 0.01


def _touching_groups(rects: list[tuple[float, float, float, float]]) -> list[list]:
    """Partition ``rects`` into groups connected by bbox contact."""
    parent = list(range(len(rects)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    t = _SHAPE_TOUCH_MM
    for i, a in enumerate(rects):
        for j in range(i):
            b = rects[j]
            if a[0] <= b[2] + t and b[0] <= a[2] + t and a[1] <= b[3] + t and b[1] <= a[3] + t:
                parent[find(i)] = find(j)
    groups: dict[int, list] = {}
    for i, r in enumerate(rects):
        groups.setdefault(find(i), []).append(r)
    return list(groups.values())


def footprint_to_catalog_entry(fp: Footprint) -> tuple[dict, list[str]]:
    """Convert a parsed :class:`Footprint` to a ``FOOTPRINT_CATALOG`` entry.

    Returns ``(entry, warnings)``. ``entry`` is ``{"pads", "attr",
    "namespace"}`` — the shape ``_emit_footprint`` consumes — plus (SR-2068)
    ``body_bbox`` / ``courtyard_bbox`` when the file draws them
    (:func:`drawn_extents`); the placer's envelope unions them with the pads. Each pad becomes
    a ``(number, (x, y), (w, h))`` tuple. Per-pad rotation is **baked into the
    size**: a 90°/270° pad swaps ``(w, h)`` so the emitted axis-aligned
    roundrect keeps the correct land bbox (matching how ``_qfn_pads`` pre-swaps
    its top/bottom rows). Non-orthogonal rotations are kept axis-aligned and
    flagged. Blank-number pads (fiducials / mechanical) are dropped.

    A ``custom`` pad keeps its anchor as its ``pads`` row and carries its
    primitives under ``pad_primitives`` (#183, :mod:`.pcb.custom_pad`), so the
    board gets the land the file draws, not the anchor. A custom pad with no
    primitives, or with a primitive kind the emitter does not know, warns.
    """
    pads: list[tuple[str, tuple[float, float], tuple[float, float]]] = []
    pad_meta: dict[str, dict] = {}
    primitives: dict[str, list] = {}
    warnings: list[str] = []
    for p in fp.pads:
        if not p.number:
            continue  # mechanical / fiducial pad — not netlisted
        w, h = p.size_mm
        rot = p.rotation_deg % 360.0
        if rot in (90.0, 270.0):
            w, h = h, w
        elif rot not in (0.0, 180.0) and p.shape != "custom":
            warnings.append(
                f"pad {p.number}: non-orthogonal rotation {rot:g}° "
                f"approximated as axis-aligned")
        pads.append((p.number, (p.position_mm[0], p.position_mm[1]), (w, h)))
        if p.shape == "custom":
            row, row_warnings = custom_pad.custom_pad_row(p)
            warnings.extend(row_warnings)
            if row is not None:
                primitives.setdefault(p.number, []).append(row)
        # SR-314/SR-320: carry through-hole pad geometry so ``_emit_pad`` emits a
        # real drilled land (drill + *.Cu *.Mask) rather than an SMD roundrect.
        if p.pad_type in ("thru_hole", "np_thru_hole"):
            pad_meta[p.number] = {
                "pad_type": p.pad_type,
                "shape": p.shape,
                "drill_mm": p.drill_mm,
                "layers": list(p.layers) if p.layers else ["*.Cu", "*.Mask"],
            }
    entry = {"pads": pads, "attr": fp.attr or "smd", "namespace": fp.name or "footprint"}
    if pad_meta:
        entry["pad_meta"] = pad_meta
    if primitives:
        entry[custom_pad.KEY] = primitives
    entry.update(drawn_extents(fp))
    fab = fab_source_text(fp)
    if fab:
        entry["fab_source_text"] = fab
    return entry, warnings


#: SR-2608 — the ``*.Fab`` children an ingested footprint keeps on the board:
#: its drawn graphics and its ``user`` texts (``${REFERENCE}``). Reference /
#: value fields are the board's own (``sexpr_emit``), so those are not copied.
_FAB_GRAPHIC_TAGS = {"fp_line", "fp_rect", "fp_poly", "fp_arc", "fp_circle", "fp_curve"}


def fab_source_text(fp: Footprint) -> list[str]:
    """The source's ``*.Fab`` graphics and ``fp_text user`` nodes, as S-expr
    text with ``uuid`` / ``tstamp`` dropped (each emitted copy is a new item),
    for :mod:`.pcb.fab_layer` to write verbatim (SR-2608)."""
    from silkroute.core import sexpr
    from silkroute.parts.authoring.library_footprint import _dump_node
    from silkroute.parts.authoring.pcb.footprint_graphics import _graphic_layer

    out: list[str] = []
    for node in fp.raw_body:
        if not isinstance(node, list):
            continue
        tag = sexpr.tag_of(node) or ""
        if not (tag in _FAB_GRAPHIC_TAGS
                or (tag == "fp_text" and len(node) > 1 and str(node[1]) == "user")):
            continue
        if not _graphic_layer(node).endswith(".Fab"):
            continue
        kept = [c for c in node
                if not (isinstance(c, list) and sexpr.tag_of(c) in ("uuid", "tstamp"))]
        out.append(_dump_node(kept, 0))
    return out


def fetched_catalog_entry(kmod: Path, fp: Footprint) -> tuple[dict, list[str]]:
    """The catalog entry of a fetched ``.kicad_mod``: the file's own text, to be
    emitted verbatim (#576), plus its drawn extents for the placer.

    A file still in the legacy ``(module …)`` form cannot be emitted verbatim;
    its numbered pads alone are used and a warning says what is missing.
    """
    from silkroute.parts.authoring.library_footprint import build_catalog_entry

    if not kmod.read_text(encoding="utf-8").lstrip().startswith("(footprint"):
        entry, warnings = footprint_to_catalog_entry(fp)
        return entry, [*warnings, (
            f"{kmod.name} is in the legacy '(module …)' format: only its numbered pads "
            f"reach the board, not its holes, slots, silkscreen or keepouts; run "
            f"'kicad-cli fp upgrade {kmod.parent}'")]
    # The name the file gives itself, as before: BOM and height lookups read it.
    entry = build_catalog_entry(fp.name or kmod.stem, kmod)
    return {**entry, **drawn_extents(fp)}, []


def _emittable_reason(fp: Footprint) -> Optional[str]:
    """Reason ``fp`` can't be emitted by the SMD-only catalog writer, else None."""
    numbered = [p for p in fp.pads if p.number]
    if not numbered:
        return "footprint has no numbered pads"
    bad = sorted({p.pad_type for p in numbered if p.pad_type in _UNSUPPORTED_PAD_TYPES})
    if bad:
        return f"thru-hole pads unsupported by SMD-only emitter ({', '.join(bad)})"
    return None


# --- reporting -------------------------------------------------------------


@dataclass
class FootprintChoice:
    """One part resolved to a real land pattern, for the review gate."""
    ref: str
    mpn: str
    footprint_key: str       # the registered FOOTPRINT_CATALOG key
    footprint_name: str      # the real land-pattern name (emitted namespace)
    backend: Optional[str]
    pad_count: int
    pretty_dir: Optional[str]
    kicad_mod_path: Optional[str]
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "ref": self.ref, "mpn": self.mpn,
            "footprint_key": self.footprint_key,
            "footprint_name": self.footprint_name,
            "backend": self.backend, "pad_count": self.pad_count,
            "pretty_dir": self.pretty_dir,
            "kicad_mod_path": self.kicad_mod_path,
            "warnings": self.warnings,
        }


@dataclass
class FootprintReport:
    """What the footprint resolver did, per part."""
    resolved: list[FootprintChoice] = field(default_factory=list)
    fallback: list[dict] = field(default_factory=list)  # {ref, mpn, reason}

    @property
    def ok(self) -> bool:
        # ``ok`` means nothing fell back; resolved-some-fell-back is still a
        # usable board, the caller decides. Mirrors MpnReport.ok semantics.
        return not self.fallback

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "resolved": [c.to_dict() for c in self.resolved],
            "fallback": self.fallback,
            "resolved_count": len(self.resolved),
            "fallback_count": len(self.fallback),
        }


# --- top-level resolver ----------------------------------------------------


def resolve_circuit_footprints(
    circuit: dict,
    pretty_dir: Path | str,
    *,
    fetch_fn: Optional[FetchFn] = None,
    backend: str | None = None,
    validate: bool = True,
    pin_counts: Optional[dict[str, int]] = None,
) -> tuple[dict, FootprintReport]:
    """Resolve each MPN-carrying part to a real footprint; register + rewrite.

    ``circuit`` is the 11c-annotated ``to_spec_dict()`` shape — parts carrying
    ``mpn`` (+ optionally ``manufacturer``/``package``). For every part with an
    ``mpn`` we fetch its ``.kicad_mod`` (via ``fetch_fn``), register it in
    ``FOOTPRINT_CATALOG`` to be emitted verbatim, and set the part's
    ``footprint`` to the owned key. Parts that can't be resolved fall back to
    generic (their ``footprint`` is left unset for ``circuit_to_spec`` to fill)
    and are recorded with a reason.

    ``fetch_fn(part_number, pretty_dir, *, manufacturer)`` returns an object
    with ``.ok`` / ``.kicad_mod_path`` / ``.backend`` (a
    :class:`footprints.registry.FetchResult`). When None, a default bound to
    :func:`footprints.registry.fetch_footprint` with ``backend`` is used
    (``None`` = KiCad stock, then the other databases in their default order).

    ``pin_counts`` maps a ref -> expected pad count; when given, a fetched
    footprint whose pad count differs falls back (LCSC's free conversion
    occasionally drops pads). Passives default to an expected count of 2; any
    other part is compared with the symbol fetched beside its footprint.

    Returns ``(annotated_circuit, report)``. Never raises on a fetch/parse
    miss. Registration is a deterministic, content-keyed side effect into the
    module-level catalog so a later ``build_project`` emits the real lands.
    """
    pretty_dir = Path(pretty_dir)
    pin_counts = pin_counts or {}

    if fetch_fn is None:
        from silkroute.parts.footprints.registry import fetch_footprint

        def fetch_fn(part_number, pd, *, manufacturer=None):  # noqa: ANN001
            return fetch_footprint(part_number, pd, backend=backend,
                                   manufacturer=manufacturer)

    report = FootprintReport()
    parts_out: list[dict] = []

    for part in circuit.get("parts", []):
        ref = part.get("ref", "")
        new_part = dict(part)
        mpn = (part.get("mpn") or "").strip()

        if not mpn:
            report.fallback.append({
                "ref": ref, "mpn": None,
                "reason": "no MPN (design-dependent or unresolved); kept generic",
            })
            parts_out.append(new_part)
            continue

        # Expected pad count for the consistency check: explicit pin_counts
        # wins, else 2 for a passive (an IC with no count skips the check).
        expected = pin_counts.get(ref)
        if expected is None and not _is_ic(part):
            expected = 2

        try:
            result = fetch_fn(mpn, pretty_dir, manufacturer=part.get("manufacturer"))
        except Exception as e:  # never let a backend error break the template
            report.fallback.append(
                {"ref": ref, "mpn": mpn, "reason": f"fetch error: {e}"})
            parts_out.append(new_part)
            continue

        if not getattr(result, "ok", False) or not getattr(result, "kicad_mod_path", None):
            reason = getattr(result, "reason", None) or "fetch returned no footprint"
            report.fallback.append(
                {"ref": ref, "mpn": mpn, "reason": f"fetch failed: {reason}"})
            parts_out.append(new_part)
            continue

        kmod = Path(result.kicad_mod_path)
        try:
            fp = parse_kicad_mod(kmod)
        except Exception as e:
            report.fallback.append(
                {"ref": ref, "mpn": mpn, "reason": f"parse error: {e}"})
            parts_out.append(new_part)
            continue

        bad = _emittable_reason(fp)
        if bad:
            report.fallback.append({"ref": ref, "mpn": mpn, "reason": bad})
            parts_out.append(new_part)
            continue

        if validate:
            vbad = _validate_reason(kmod, expected) or (
                _uncovered_pins(fp, result) if expected is None else None)
            if vbad:
                report.fallback.append({"ref": ref, "mpn": mpn, "reason": vbad})
                parts_out.append(new_part)
                continue

        entry, warns = fetched_catalog_entry(kmod, fp)
        warns = [*(getattr(result, "warnings", None) or []), *warns]
        key = f"{LIB_PREFIX}:{_safe_stem(mpn)}"
        try:
            register_footprint(key, entry)
        except ValueError as e:
            report.fallback.append(
                {"ref": ref, "mpn": mpn, "reason": f"adapter rejected: {e}"})
            parts_out.append(new_part)
            continue

        new_part["footprint"] = key
        report.resolved.append(FootprintChoice(
            ref=ref, mpn=mpn,
            footprint_key=key, footprint_name=entry["namespace"],
            backend=getattr(result, "backend", None) or backend,
            pad_count=len(entry["pads"]),
            pretty_dir=str(getattr(result, "pretty_dir", pretty_dir) or pretty_dir),
            kicad_mod_path=str(kmod),
            warnings=warns,
        ))
        parts_out.append(new_part)

    annotated = {**circuit, "parts": parts_out}
    return annotated, report


def _uncovered_pins(fp: Footprint, result: Any) -> str | None:
    """Pins of the fetched symbol that the fetched footprint has no pad for."""
    from silkroute.parts.symbols.symbol_pins import read_symbol_pins

    sym = getattr(result, "symbol_path", None)
    if not sym or not Path(sym).is_file():
        return None
    try:
        pins = {p.number for p in read_symbol_pins(sym)}
    except (OSError, ValueError):
        return None
    missing = sorted(pins - {p.number for p in fp.pads if p.number})
    if not missing:
        return None
    return (f"pad/pin mismatch: the footprint has no pad for pins "
            f"{', '.join(missing[:8])} of the symbol fetched with it")


def _validate_reason(kmod: Path, expected: Optional[int]) -> Optional[str]:
    """Run the structural footprint validator; return a fallback reason or None."""
    from silkroute.parts.footprints.validate import validate_footprint
    rep = validate_footprint(kmod, expected_pad_count=expected)
    errors = rep.errors()
    if errors:
        return "validation failed: " + "; ".join(e.kind for e in errors)
    # The real LCSC-conversion danger is *dropped* pads (fewer than the
    # symbol's pins). MORE pads than expected is normal — a QFN-EP carries a
    # thermal pad numbered N+1 — so only fall back when pads are missing.
    if expected is not None and rep.pad_count < expected:
        return (f"pad/pin mismatch: footprint has {rep.pad_count} pads, "
                f"expected at least {expected}")
    return None


__all__ = [
    "FootprintChoice",
    "FootprintReport",
    "drawn_extents", "fetched_catalog_entry", "footprint_to_catalog_entry",
    "resolve_circuit_footprints",
    "LIB_PREFIX",
]

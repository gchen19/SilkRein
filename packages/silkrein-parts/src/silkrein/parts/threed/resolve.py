"""Map a footprint spec to a 3D model entry.

Each parametric generator in :mod:`kicad_mcp.footprints` already knows the
dimensions it would need to look up — body size, pitch, pincount, EP
extents — but emits a ``.kicad_mod`` under the ``kicad_mcp:*`` namespace
with stems that don't directly match KiCad's bundled ``Package_*`` stems.
This module computes the candidate stem(s) per family and picks the first
indexed hit, with a source-priority tiebreaker so an MPN-exact UL model
always beats a generic family-fallback.

Two entry points:

- :func:`spec_from_extraction` — build a :class:`FootprintSpec` from the
  Phase 10b extractor's :class:`FootprintExtraction`. Lossy by design
  (we drop fields we don't need for stem computation).
- :func:`resolve` — given a spec and a stem index from :mod:`.index`,
  return the chosen :class:`ModelEntry` or ``None``.

The candidate generators are deliberately conservative: each rule emits
2-4 candidates ordered from most-specific to most-permissive. We don't
fuzzy-match — KiCad's naming is structured enough that a literal match
on one of the candidates is the right contract. Mismatches surface as
"no 3D model found" warnings, not silently-wrong models.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional, Sequence

from .index import ModelEntry

# --- spec model -------------------------------------------------------------


@dataclass(frozen=True)
class FootprintSpec:
    """Just enough geometry to compute candidate stems for the lookup index.

    Each field is optional because different families need different inputs:
    a 0603 cap only needs ``family_canonical="0603"``, a QFN needs body
    dims + pitch + EP, a BGA needs pitch + rows/cols + ball diameter.

    ``part_number`` is the original MPN — used as a UL-on-disk lookup key
    (the UL bundles are named after the MPN, not the package family).
    """

    family_canonical: str          # e.g. "SOIC-8", "QFN-20-1EP", "0603", "BGA-256"
    part_number: Optional[str] = None
    pincount: Optional[int] = None
    pitch_mm: Optional[float] = None
    body_w_mm: Optional[float] = None      # shorter horizontal extent
    body_l_mm: Optional[float] = None      # longer horizontal extent
    body_h_mm: Optional[float] = None
    ep_w_mm: Optional[float] = None        # exposed-pad width (QFN-EP, etc.)
    ep_l_mm: Optional[float] = None
    # BGA-only
    bga_rows: Optional[int] = None
    bga_cols: Optional[int] = None
    ball_diameter_mm: Optional[float] = None
    extras: dict = field(default_factory=dict)   # rule-specific overrides


def spec_from_extraction(extraction) -> FootprintSpec:   # type: ignore[no-untyped-def]
    """Build a :class:`FootprintSpec` from a :class:`FootprintExtraction`.

    Untyped here on purpose so this module doesn't pull in the extraction
    package at import time — extraction depends on pydantic, threed shouldn't.
    """
    body = getattr(extraction, "body_mm", None)
    ep = getattr(extraction, "exposed_pad", None)
    bg = getattr(extraction, "ball_grid", None)

    body_w = getattr(body, "width", None) if body else None
    body_l = getattr(body, "length", None) if body else None
    body_h = getattr(body, "height", None) if body else None

    ep_w = ep_l = None
    if ep is not None and ep.size_mm:
        # ExposedPad.size_mm is [w, h] per the pydantic model.
        ep_w, ep_l = ep.size_mm[0], ep.size_mm[1]

    bga_rows = bga_cols = ball_d = None
    if bg is not None:
        bga_rows = _count_row_range(bg.rows)
        bga_cols = _count_col_range(bg.cols)
        ball_d = bg.ball_diameter_mm

    return FootprintSpec(
        family_canonical=_canonicalize_family(extraction.package_family),
        part_number=extraction.part_number,
        pincount=getattr(extraction, "pin_count", None),
        pitch_mm=getattr(extraction, "pitch_mm", None) or (bg.pitch_mm if bg else None),
        body_w_mm=body_w,
        body_l_mm=body_l,
        body_h_mm=body_h,
        ep_w_mm=ep_w,
        ep_l_mm=ep_l,
        bga_rows=bga_rows,
        bga_cols=bga_cols,
        ball_diameter_mm=ball_d,
    )


# --- canonicalization helpers ----------------------------------------------


_FAM_TOKEN_RE = re.compile(r"^([A-Z]+)[-\s]*(\d+)(?:[-\s]*(\d*EP))?$")
_TWOPAD = {"0201", "0402", "0603", "0805", "1206", "1210", "01005"}


def _canonicalize_family(raw: Optional[str]) -> str:
    """Mirror of ``kicad_mcp.extraction.generate._normalize_family``.

    Duplicated here (not imported) because the extraction module pulls in
    pydantic + anthropic — threed should be importable without those.
    Keep the two implementations behavior-compatible; the input space is
    small enough that a regression test in :mod:`tests.test_threed_resolve`
    catches drift.
    """
    if not raw:
        return ""
    s = re.sub(r"\(.*?\)", "", raw.strip().upper()).strip()
    s = re.sub(r"\s+", " ", s)
    for tok in re.split(r"[\s_]+", s):
        if tok in _TWOPAD:
            return tok
    m = _FAM_TOKEN_RE.match(s.replace(" ", "-"))
    if m:
        prefix, n, ep = m.group(1), m.group(2), m.group(3)
        return f"{prefix}-{n}" + (f"-{ep}" if ep else "")
    return s


def _family_prefix(canon: str) -> str:
    m = re.match(r"^([A-Z]+)", canon)
    return m.group(1) if m else canon


def _count_row_range(rng: str) -> Optional[int]:
    """Parse a JEDEC row range like ``"A-P"`` to its count, skipping
    I/O/Q/S/X/Z per convention. Returns ``None`` on unparseable input."""
    m = re.match(r"^([A-Z]+)\s*[-]\s*([A-Z]+)$", rng.strip())
    if not m:
        return None
    skip = set("IOQSXZ")
    letters = [
        chr(c) for c in range(ord("A"), ord("Z") + 1) if chr(c) not in skip
    ]
    try:
        i0 = letters.index(m.group(1))
        i1 = letters.index(m.group(2))
    except ValueError:
        return None
    return max(0, i1 - i0 + 1)


def _count_col_range(rng: str) -> Optional[int]:
    m = re.match(r"^(\d+)\s*[-]\s*(\d+)$", rng.strip())
    if not m:
        return None
    return int(m.group(2)) - int(m.group(1)) + 1


# --- candidate generators (one per family) ---------------------------------


# 4-digit imperial code → metric pad-size code (e.g. 0603 → 1608Metric)
_TWOPAD_METRIC = {
    "01005": "0402",
    "0201":  "0603",
    "0402":  "1005",
    "0603":  "1608",
    "0805":  "2012",
    "1206":  "3216",
    "1210":  "3225",
}


def _candidates_twopad(spec: FootprintSpec) -> list[str]:
    """``R_0603_1608Metric`` / ``C_0603_1608Metric`` / ``L_0603_1608Metric``.

    Without knowing whether it's R/C/L we just return all three; the index
    lookup picks whichever exists. The bundled libs follow the same stem
    pattern across families so this works cleanly.
    """
    code = spec.family_canonical
    metric = _TWOPAD_METRIC.get(code)
    if metric is None:
        return []
    return [
        f"R_{code}_{metric}Metric",
        f"C_{code}_{metric}Metric",
        f"L_{code}_{metric}Metric",
        f"D_{code}_{metric}Metric",
        f"LED_{code}_{metric}Metric",
    ]


def _candidates_soic(spec: FootprintSpec) -> list[str]:
    """``SOIC-8_3.9x4.9mm_P1.27mm`` and JEITA / wide variants."""
    if spec.pincount is None or spec.pitch_mm is None:
        return []
    n, pitch = spec.pincount, _fmt(spec.pitch_mm)
    cands: list[str] = []
    if spec.body_w_mm and spec.body_l_mm:
        w, l = _fmt(spec.body_w_mm), _fmt(spec.body_l_mm)
        cands.append(f"SOIC-{n}_{w}x{l}mm_P{pitch}mm")
        cands.append(f"JEITA_SOIC-{n}_{w}x{l}mm_P{pitch}mm")
        cands.append(f"SOIC-{n}W_{w}x{l}mm_P{pitch}mm")
    # Generic family-fallback when body dims are missing.
    cands.append(f"SOIC-{n}_P{pitch}mm")
    return cands


def _candidates_tssop(spec: FootprintSpec) -> list[str]:
    if spec.pincount is None or spec.pitch_mm is None:
        return []
    n, pitch = spec.pincount, _fmt(spec.pitch_mm)
    cands: list[str] = []
    if spec.body_w_mm and spec.body_l_mm:
        w, l = _fmt(spec.body_w_mm), _fmt(spec.body_l_mm)
        cands.append(f"TSSOP-{n}_{w}x{l}mm_P{pitch}mm")
        if spec.ep_w_mm:    # has exposed pad
            cands.append(f"TSSOP-{n}-1EP_{w}x{l}mm_P{pitch}mm")
    return cands


def _candidates_qfn(spec: FootprintSpec) -> list[str]:
    """``QFN-20-1EP_4x4mm_P0.5mm_EP2.5x2.5mm`` (with EP) or
    ``QFN-20_4x4mm_P0.5mm`` (without)."""
    if spec.pincount is None or spec.pitch_mm is None:
        return []
    n, pitch = spec.pincount, _fmt(spec.pitch_mm)
    prefix = _family_prefix(spec.family_canonical) or "QFN"
    cands: list[str] = []
    if spec.body_w_mm and spec.body_l_mm:
        w, l = _fmt(spec.body_w_mm), _fmt(spec.body_l_mm)
        if spec.ep_w_mm and spec.ep_l_mm:
            ew, el = _fmt(spec.ep_w_mm), _fmt(spec.ep_l_mm)
            # Most-specific first.
            cands.append(f"{prefix}-{n}-1EP_{w}x{l}mm_P{pitch}mm_EP{ew}x{el}mm")
            cands.append(f"QFN-{n}-1EP_{w}x{l}mm_P{pitch}mm_EP{ew}x{el}mm")
        cands.append(f"{prefix}-{n}_{w}x{l}mm_P{pitch}mm")
        cands.append(f"QFN-{n}_{w}x{l}mm_P{pitch}mm")
    return cands


def _candidates_lqfp(spec: FootprintSpec) -> list[str]:
    if spec.pincount is None or spec.pitch_mm is None:
        return []
    prefix = _family_prefix(spec.family_canonical) or "LQFP"
    n, pitch = spec.pincount, _fmt(spec.pitch_mm)
    cands: list[str] = []
    if spec.body_w_mm and spec.body_l_mm:
        w, l = _fmt(spec.body_w_mm), _fmt(spec.body_l_mm)
        cands.append(f"{prefix}-{n}_{w}x{l}mm_P{pitch}mm")
    return cands


def _candidates_dip(spec: FootprintSpec) -> list[str]:
    """``DIP-8_W7.62mm`` (width = row pitch, not body width)."""
    if spec.pincount is None:
        return []
    n = spec.pincount
    cands: list[str] = []
    # DIP "W" is the row-to-row spacing (e.g. 7.62mm for narrow, 15.24 for wide).
    # When the spec carries body width that's a reasonable proxy.
    if spec.body_w_mm:
        w = _fmt(spec.body_w_mm)
        cands.append(f"DIP-{n}_W{w}mm")
    # Family fallback to narrow 7.62 mm — the canonical PDIP-N geometry.
    cands.append(f"DIP-{n}_W7.62mm")
    return cands


def _candidates_to92(spec: FootprintSpec) -> list[str]:
    return ["TO-92_Inline", "TO-92_Inline_Wide", "TO-92"]


def _candidates_sot23(spec: FootprintSpec) -> list[str]:
    n = spec.pincount or _family_pincount(spec.family_canonical) or 3
    return [f"SOT-23-{n}", "SOT-23"]


def _candidates_to220(spec: FootprintSpec) -> list[str]:
    n = spec.pincount or _family_pincount(spec.family_canonical) or 3
    return [
        f"TO-220-{n}_Vertical",
        f"TO-220-{n}_Horizontal_TabDown",
        f"TO-220-{n}_Horizontal_TabUp",
    ]


def _candidates_to252(spec: FootprintSpec) -> list[str]:
    """DPAK / D2PAK / D3PAK / SOT-223 share this dispatch path."""
    n = spec.pincount or _family_pincount(spec.family_canonical) or 3
    fam = spec.family_canonical
    cands: list[str] = []
    if fam.startswith("SOT-223"):
        cands.append(f"SOT-223-{n}")
        cands.append("SOT-223")
    elif fam.startswith("TO-263") or fam.startswith("D2PAK"):
        cands.append(f"TO-263-{n}_TabPin{n // 2 + 1}")
        cands.append(f"TO-263-{n}")
    elif fam.startswith("TO-268") or fam.startswith("D3PAK"):
        cands.append(f"TO-268-{n}")
    else:    # TO-252 / DPAK
        cands.append(f"TO-252-{n}_TabPin{n // 2 + 1}")
        cands.append(f"TO-252-{n}")
    return cands


def _candidates_sod(spec: FootprintSpec) -> list[str]:
    """``D_SOD-123_..._P5.08mm`` — bundled libs name SOD-family stems with
    the ``D_`` prefix."""
    fam = spec.family_canonical
    cands = [f"D_{fam}"]
    if spec.body_w_mm and spec.body_l_mm:
        w, l = _fmt(spec.body_w_mm), _fmt(spec.body_l_mm)
        cands.insert(0, f"D_{fam}_{w}x{l}mm")
        if spec.pitch_mm:
            cands.insert(0, f"D_{fam}_{w}x{l}mm_P{_fmt(spec.pitch_mm)}mm")
    return cands


def _candidates_bga(spec: FootprintSpec) -> list[str]:
    """``BGA-256_17.0x17.0mm_Layout16x16_P1.0mm`` and variants.

    BGAs are unique among bundled libraries in keeping explicit ``.0`` on
    integer-valued mm dimensions (everything else strips trailing zeros).
    Emit BOTH formattings so we hit whichever the upstream library used.
    """
    if spec.pincount is None or spec.pitch_mm is None:
        return []
    n = spec.pincount
    cands: list[str] = []
    if spec.body_w_mm and spec.body_l_mm and spec.bga_rows and spec.bga_cols:
        # Two formatters: BGA convention (always .1f) and the more common
        # strip-trailing-zeros style. Try BGA-style first; many real BGAs
        # have non-integer body dims where both formatters agree anyway.
        for w_fmt, l_fmt, p_fmt in (
            (f"{spec.body_w_mm:.1f}", f"{spec.body_l_mm:.1f}", f"{spec.pitch_mm:.1f}"),
            (_fmt(spec.body_w_mm), _fmt(spec.body_l_mm), _fmt(spec.pitch_mm)),
        ):
            layout = f"Layout{spec.bga_rows}x{spec.bga_cols}"
            if spec.ball_diameter_mm:
                b = f"{spec.ball_diameter_mm:.1f}"
                cands.append(f"BGA-{n}_{w_fmt}x{l_fmt}mm_{layout}_P{p_fmt}mm_Ball{b}mm")
            cands.append(f"BGA-{n}_{w_fmt}x{l_fmt}mm_{layout}_P{p_fmt}mm")
            # Trailing underscore = prefix match — catches the bundled
            # "..._Ball0.5mm_Pad0.4mm_NSMD" suffix variants when our spec
            # doesn't know the pad / mask details.
            cands.append(f"BGA-{n}_{w_fmt}x{l_fmt}mm_{layout}_P{p_fmt}mm_")
            cands.append(f"BGA-{n}_{w_fmt}x{l_fmt}mm_P{p_fmt}mm")
    return cands


# Family-prefix → candidate function. Order matches generate.py dispatch.
_DISPATCH: list[tuple[str, callable]] = [
    # (rule_name, candidate_fn) — selection logic in resolve()
    # is a chained if/elif rather than a dict because some families key
    # off canonical family AND others off prefix.
]


def _candidate_generator(spec: FootprintSpec):
    """Pick the right candidate-generator function for this spec.

    Family routing mirrors :func:`kicad_mcp.extraction.generate.build_footprint_from_extraction`
    — keeping the two in lockstep means if a stem misses, the cause is
    the bundled-libs not carrying it, not a dispatch divergence.
    """
    fam = spec.family_canonical
    prefix = _family_prefix(fam)

    if fam in _TWOPAD:
        return _candidates_twopad
    if fam.startswith("SOD-"):
        return _candidates_sod
    if fam.startswith("TO-92"):
        return _candidates_to92
    if fam.startswith("SOT-23") or fam == "TO-236":
        return _candidates_sot23
    if fam.startswith("TO-220") or fam.startswith("TO-247"):
        return _candidates_to220
    if (
        fam.startswith("TO-252") or fam.startswith("TO-263")
        or fam.startswith("TO-268") or fam.startswith("DPAK")
        or fam.startswith("D2PAK") or fam.startswith("D3PAK")
        or fam.startswith("SOT-223")
    ):
        return _candidates_to252
    if prefix in {"SOIC", "SOP", "SSOP", "MSOP"}:
        return _candidates_soic
    if prefix in {"TSSOP"}:
        return _candidates_tssop
    if prefix in {"DIP", "PDIP", "CDIP", "SDIP"}:
        return _candidates_dip
    if prefix in {"QFN", "DFN", "VQFN", "TQFN", "WQFN", "HVQFN", "UQFN", "MLF", "MLP", "LGA"}:
        return _candidates_qfn
    if prefix in {"LQFP", "TQFP", "PQFP"}:
        return _candidates_lqfp
    if prefix in {"BGA", "FBGA", "LFBGA", "TFBGA", "VFBGA", "WLCSP", "CSP"}:
        return _candidates_bga
    return None


# --- public resolver --------------------------------------------------------


# Source priority for tiebreaking when one stem exists in multiple roots.
# Lower number = higher priority.
_SOURCE_PRIORITY = {
    "ul_on_disk":    0,
    "user":          1,
    "kicad_bundled": 2,
}


@dataclass(frozen=True)
class ResolveResult:
    entry: Optional[ModelEntry]
    candidates_tried: tuple[str, ...]
    reason: str = ""


def resolve(
    spec: FootprintSpec,
    index: dict[str, list[ModelEntry]],
    *,
    extra_candidates: Sequence[str] = (),
) -> ResolveResult:
    """Pick a :class:`ModelEntry` for this spec, or report why none fit.

    Lookup order: MPN-exact UL stem (when ``spec.part_number`` is set)
    → caller-supplied ``extra_candidates`` → family-dispatched candidates.
    Inside each candidate, multi-entry tiebreaks by source priority.
    """
    candidates: list[str] = []

    if spec.part_number:
        # UL bundles name files after a MFR-internal code, not the MPN.
        # We try the MPN itself first (occasionally matches), then trust
        # the index walker to have caught UL files under ul_on_disk.
        candidates.append(_safe_stem(spec.part_number))

    candidates.extend(extra_candidates)

    gen = _candidate_generator(spec)
    if gen is not None:
        candidates.extend(gen(spec))
    elif not candidates:
        return ResolveResult(
            entry=None,
            candidates_tried=(),
            reason=f"no candidate-generator for family {spec.family_canonical!r}",
        )

    # Deduplicate while preserving order.
    seen: set[str] = set()
    ordered: list[str] = []
    for c in candidates:
        if c and c not in seen:
            seen.add(c)
            ordered.append(c)

    for stem in ordered:
        # Convention: a trailing underscore marks a prefix candidate.
        # Lets BGA variants ("BGA-256_17.0x17.0mm_Layout16x16_P1.0mm_") match
        # bundled stems carrying extra suffixes ("..._Ball0.5mm_Pad0.4mm_NSMD")
        # without exploding into a combinatorial candidate list.
        if stem.endswith("_"):
            matches: list[ModelEntry] = []
            for s, entries in index.items():
                if s.startswith(stem):
                    matches.extend(entries)
            if not matches:
                continue
            chosen = min(matches, key=lambda e: _SOURCE_PRIORITY.get(e.source, 99))
            return ResolveResult(entry=chosen, candidates_tried=tuple(ordered))

        entries = index.get(stem)
        if not entries:
            continue
        chosen = min(entries, key=lambda e: _SOURCE_PRIORITY.get(e.source, 99))
        return ResolveResult(entry=chosen, candidates_tried=tuple(ordered))

    return ResolveResult(
        entry=None,
        candidates_tried=tuple(ordered),
        reason=f"no index hit on {len(ordered)} candidate(s)",
    )


# --- internal helpers -------------------------------------------------------


def _fmt(n: float) -> str:
    """Format a mm dimension the way KiCad's bundled stems do: trailing
    zeros stripped, decimal point kept only when meaningful.

    Examples: 1.27 → "1.27", 4.0 → "4", 3.90 → "3.9", 0.50 → "0.5"
    """
    s = f"{n:.3f}".rstrip("0").rstrip(".")
    return s or "0"


def _safe_stem(part_number: str) -> str:
    """Sanitize a part number for use as a filename stem."""
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", part_number)
    return s.strip("_")


def _family_pincount(fam: str) -> Optional[int]:
    """Try to read the pincount out of ``family_canonical`` itself (e.g.
    "TO-220-5" → 5). Returns None when there's no trailing integer."""
    m = re.search(r"-(\d+)$", fam)
    return int(m.group(1)) if m else None


__all__ = [
    "FootprintSpec",
    "ResolveResult",
    "resolve",
    "spec_from_extraction",
]

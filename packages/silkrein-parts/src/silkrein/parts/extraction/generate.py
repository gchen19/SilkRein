"""Phase 10b glue — FootprintExtraction → .kicad_mod dispatcher + review sheet.

Maps a structured :class:`FootprintExtraction` onto one of the Phase 10a
parametric generators (:func:`kicad_mcp.footprints.twopad`, :func:`soic`,
:func:`qfn`) and writes a ``.kicad_mod`` to disk. Unsupported families
(through-hole, BGA) return a structured ``BuildResult(ok=False, ...)``
instead of raising.

The review-sheet helpers render the emitted footprint to SVG via
``kicad-cli fp export svg`` and rasterize the source-page of the datasheet
to PNG via ``pdftoppm``, then lay them side-by-side in a tiny static HTML
so a human reviewer can eyeball the extraction against the land-pattern
figure without a KiCad install.

Field-mapping convention (inferred from :mod:`kicad_mcp.footprints.generators`):
  - Pin 1 is upper-left (negative X, negative Y).
  - For SOIC/SOP/TSSOP/SSOP/MSOP the pin rows run along Y (long body edge).
    ``body_length_mm`` is the X (narrow) extent, ``body_width_mm`` is the Y
    (long) extent — so ``extraction.body_mm.width`` maps to the generator's
    ``body_length_mm`` and ``extraction.body_mm.length`` maps to its
    ``body_width_mm``.
  - For twopad passives pads sit on ±X so the long edge IS the X extent;
    mapping is the direct one (``body_mm.length`` → ``body_length_mm``).
  - QFN bodies are square — only ``body_mm.length`` is used.

Refusal policy: if any pad is missing ``size_mm``, the dispatcher refuses
rather than falling back to IPC-7351 defaults — emitting made-up pad
dimensions defeats the purpose of the extractor.
"""
from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from silkrein.core.unrun_check import TOOL_FAILURES, mark
from silkrein.parts.extraction.models import FootprintExtraction
from silkrein.parts.extraction.pad_frame import ROW_TOL_MM
from silkrein.parts.footprints import (
    bga,
    dip,
    do214,
    lqfp,
    parse_jedec_row_range,
    qfn,
    save_to_pretty,
    sod,
    soic,
    sot23,
    to92,
    to220,
    to252,
    twopad,
)

# --- family canonicalization ------------------------------------------------


# Imperial two-pad codes. SM0402 / 0201 metric etc. are NOT here on purpose;
# the extractor emits the imperial rollup ("0402", "0603") per the prompt.
_TWOPAD_FAMILIES = {"0201", "0402", "0603", "0805", "1206", "1210"}

# Dual-row gull-wing / j-lead packages that share the SOIC pattern. The
# H-prefixed variants (HSOP / HSOIC / HTSSOP / HVSSOP) are the same package
# with an exposed thermal pad on the underside — same dispatcher; the EP
# is forwarded to soic() when extraction.exposed_pad is populated.
# "PowerSO" is ST's marketing name for the same thing.
_SOIC_PREFIXES = {
    "SOIC", "SOP", "TSSOP", "SSOP", "MSOP", "VSSOP",
    "HSOIC", "HSOP", "HTSSOP", "HVSSOP", "EPSOP", "POWERSO",
}

# Quad flat + dual flat no-lead, plus the half-dozen JEDEC marketing names
# for the same geometry. VQFN / TQFN / WQFN / HVQFN / UQFN differ only in
# thickness (V=very-thin, T=thin, W=wider, HV=heatsink, U=ultra-thin) —
# the land pattern is identical. MLF / MLP are Microchip / Atmel's older
# trade names for the same package. LGA is leadless, electrically same as
# QFN sans the corner cropping. A DFN has two rows: its pads go
# to the dual-row generator (``_is_dual_row_no_lead``) unless they sit on four sides.
_QFN_PREFIXES = {"QFN", "DFN", "VQFN", "TQFN", "WQFN", "HVQFN", "UQFN", "MLF", "MLP", "LGA"}

# Through-hole dual in-line: plastic / ceramic / shrink. All same JEDEC
# pin-layout convention (2.54 mm pitch, two rows on ±X).
_DIP_PREFIXES = {"DIP", "PDIP", "CDIP", "SDIP"}

# 3-lead transistor packages — different geometries dispatched separately.
# TO-92 is through-hole, SOT-23 is SMD. The _family_prefix() helper strips
# the trailing number, so a canonicalized "TO-92" has prefix "TO" — but
# "TO-220", "TO-252" etc. share that prefix without sharing the geometry.
# We dispatch on the FULL canonicalized family for these.
_TO92_FAMILIES = {"TO-92", "TO-92-3"}
_SOT23_FAMILIES = {"SOT-23", "SOT-23-3", "TO-236"}

# Through-hole power packages: TO-220 family (3 / 5 / 7 leads) and the
# physically larger TO-247. Dispatched by the canonicalized full family
# string since the prefix "TO" collides with TO-92 / TO-236 (those route
# via the _TO92_FAMILIES / _SOT23_FAMILIES sets above).
_TO220_FAMILIES = {
    "TO-220", "TO-220-3", "TO-220-5", "TO-220-7",
    "TO-247", "TO-247-3", "TO-247-5",
}

# Surface-mount power packages (D-PAK / D2-PAK / D3-PAK / SOT-223). The
# DPAK lineage spans TO-252 (3-lead / 5-lead), TO-263 (3/5/7-lead, wider),
# and TO-268 (D3-PAK, even wider). SOT-223 is the small cousin (AMS1117
# 3.3V LDOs, BSS84-style P-FETs) — same "N small lead pads + 1 large tab
# pad" topology as DPAK, just shrunk; same generator handles it. Dispatcher
# routes via full canonical family since prefix "TO" / "SOT" collides
# with through-hole TO-92 / TO-220 / TO-247 / SOT-23.
_TO252_FAMILIES = {
    "TO-252", "TO-252-3", "TO-252-5",
    "TO-263", "TO-263-3", "TO-263-5", "TO-263-7",
    "TO-268", "TO-268-3", "TO-268-5",
    "DPAK", "DPAK-3", "DPAK-5",
    "D2PAK", "D2PAK-3", "D2PAK-5", "D2PAK-7",
    "D3PAK",
    "SOT-223", "SOT-223-3", "SOT-223-4", "SOT-223-5", "SOT-223-6",
}

# Surface-mount small-signal diodes (SOD family). Two SMD pads, polarized
# (pin 1 = cathode by JEDEC convention). Routed by canonical family rather
# than by prefix because "SOD" / "SOT" collides with through-hole SOT-23.
_SOD_FAMILIES = {
    "SOD-80", "SOD-123", "SOD-123F", "SOD-123FL",
    "SOD-323", "SOD-323F", "SOD-523", "SOD-723", "SOD-882", "SOD-923",
}

# Medium / high-current SMT diodes (DO-214 family: SMA / SMB / SMC). Same
# polarized-2-pad geometry as SOD; sized for 1–15 A continuous current.
# Routed by canonical family — prefix "DO" / "SMA" / "SMB" / "SMC" collides
# with other things we don't want to dispatch here (DOIP / SMA connectors).
_DO214_FAMILIES = {
    "DO-214", "DO-214AA", "DO-214AB", "DO-214AC", "DO-214AD",
    "SMA", "SMB", "SMC",
}

# Gull-wing quad flat packages: LQFP, TQFP, PQFP share the lqfp() generator
# (which is qfn() with no exposed pad). Prefix-routed since pincount varies.
_LQFP_PREFIXES = {"LQFP", "TQFP", "PQFP"}

# Ball grid arrays. Pad positions + designators follow JEDEC convention (A1
# upper-left, rows A-Y skip I/O/Q/S/X/Z, doubling to AA/AB/... past 20 rows).
# Signal-name mapping (e.g. "A1 = VCCIO_3") comes from the extraction's
# pins[] — populated by the BGA pinout second pass (see generate_part's
# _run_pinout_pass) — and is threaded into the generator as a signal_map so
# emitted pads carry real signal names. Package geometry alone can't derive
# those; the pinout table does (issue SR-255).
_BGA_PREFIXES = {"BGA", "FBGA", "LFBGA", "TFBGA", "VFBGA", "WLCSP", "CSP", "BGN", "SCSP"}

# Prefixes we recognize specifically so the error message can be informative
# ("LQFP-100 not supported" beats "unknown family"). Updated as families land.
# Currently empty — all the parametric families above are covered, and
# everything else falls into the generic "unsupported family" bucket.
_UNSUPPORTED_PREFIXES: set[str] = set()


_FAM_TOKEN_RE = re.compile(
    # <prefix letters>[opt-sep]<digits>[opt-EP-tag]
    # e.g. "SOIC8", "SOIC-8", "QFN-20-1EP", "TSSOP 20"
    r"^([A-Z]+)[-\s]*(\d+)(?:[-\s]*(\d*EP))?$",
)


def _normalize_family(raw: Optional[str]) -> str:
    """Canonicalize a free-form ``package_family`` string for dispatch.

    Upper-cases, strips whitespace, folds internal whitespace to single
    dashes, and rewrites ``"SOIC8"`` → ``"SOIC-8"``. Twopad imperial codes
    (``"0603"``, ``"0603 Metric"``) are returned as the bare 4-digit code.
    """
    if not raw:
        return ""
    s = raw.strip().upper()
    # Drop noise suffixes like "(METRIC)", "1608METRIC", etc.
    s = re.sub(r"\(.*?\)", "", s).strip()
    s = re.sub(r"\s+", " ", s)

    # Two-pad: if any 4-digit imperial code appears as a token, use it.
    for tok in re.split(r"[\s_]+", s):
        if tok in _TWOPAD_FAMILIES:
            return tok

    m = _FAM_TOKEN_RE.match(s.replace(" ", "-"))
    if m:
        prefix, n, ep = m.group(1), m.group(2), m.group(3)
        canon = f"{prefix}-{n}"
        if ep:
            canon += f"-{ep}"
        return canon

    return s


def _family_prefix(canon: str) -> str:
    """Return the alphabetic prefix of a canonicalized family (e.g. SOIC-8 → SOIC)."""
    m = re.match(r"^([A-Z]+)", canon)
    return m.group(1) if m else canon


# --- BuildResult ------------------------------------------------------------


@dataclass
class BuildResult:
    """Outcome of :func:`build_footprint_from_extraction`.

    ``ok`` is True iff the extraction dispatched onto a supported generator
    AND a ``.kicad_mod`` was written. On unsupported / invalid inputs,
    ``error`` carries a short diagnostic and ``path`` stays ``None``.

    ``warnings`` collects non-fatal issues discovered after the .kicad_mod
    was emitted — currently just pad-overlap reports from the geometric
    validator. A warning doesn't flip ``ok`` to False (the file is still
    on disk and may be the best the data supports), but downstream callers
    should surface warnings prominently.
    """
    ok: bool
    path: Optional[Path] = None
    family_matched: Optional[str] = None
    family_canonical: Optional[str] = None
    kicad_mod_bytes: Optional[bytes] = None
    error: Optional[str] = None
    warnings: list[str] = field(default_factory=list)
    # Set when the lands were calculated from a package drawing (issue #463):
    # :func:`.land_pattern_calc.apply_package_drawing`'s report.
    land_pattern: dict | None = None

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "land_pattern": self.land_pattern,
            "warnings": list(self.warnings),
            "path": str(self.path) if self.path else None,
            "family_matched": self.family_matched,
            "family_canonical": self.family_canonical,
            "error": self.error,
        }


class _DispatchError(Exception):
    """Raised inside a dispatch helper when the extraction is structurally
    unusable — surfaced as a ``BuildResult(ok=False, ...)`` to the caller."""


# --- dispatch entry point ---------------------------------------------------


def build_footprint_from_extraction(
    extraction: FootprintExtraction,
    out_path: Path | str,
    *,
    namespace: str = "kicad_mcp_extracted",  # noqa: ARG001  (reserved for future library tagging)
    run_kicad_drc: bool = True,
) -> BuildResult:
    """Emit a ``.kicad_mod`` from ``extraction`` at ``out_path``.

    ``out_path`` is the destination ``.kicad_mod`` file (its parent is
    created if missing; passing a ``.pretty`` directory as parent is
    recommended so ``kicad-cli`` can load the library directly).

    Dispatches on the canonicalized ``package_family``:
      - ``0201/0402/0603/0805/1206/1210`` → :func:`~kicad_mcp.footprints.twopad`
      - ``SOIC-N/SOP-N/TSSOP-N/SSOP-N/MSOP-N`` (even N) → :func:`soic`
      - ``DIP-N/PDIP-N`` (even N) → :func:`dip`
      - ``QFN-N``, ``QFN-N-1EP``, ``DFN-N``, ``VQFN/TQFN/WQFN/HVQFN/MLF/LGA`` → :func:`qfn`;
        one whose pads sit in two rows (every ordinary DFN) → :func:`soic`
      - ``LQFP-N``, ``TQFP-N``, ``PQFP-N`` (N % 4 == 0) → :func:`lqfp`
      - ``TO-92``, ``TO-92-3`` → :func:`to92`
      - ``SOT-23``, ``SOT-23-3``, ``TO-236`` → :func:`sot23`
      - ``TO-220``, ``TO-220-N``, ``TO-247``, ``TO-247-N`` → :func:`to220`
      - ``TO-252/DPAK``, ``TO-263/D2PAK``, ``TO-268/D3PAK`` (N-lead) → :func:`to252`
      - ``BGA``, ``FBGA``, ``LFBGA``, ``TFBGA``, ``WLCSP``, ``CSP`` (with populated
        ``ball_grid``) → :func:`bga` — geometry only; signal-name mapping is
        the caller's responsibility (see ``bga()`` docstring).
      - anything else → ``BuildResult(ok=False, error="unsupported family: ...")``
    """
    fam_canon = _normalize_family(extraction.package_family)
    prefix = _family_prefix(fam_canon)
    from silkrein.parts.extraction import land_pattern_calc as lpc
    try:
        extraction, land = lpc.apply_package_drawing(extraction, fam_canon)
    except lpc.LandPatternError as exc:
        return BuildResult(ok=False, family_canonical=fam_canon,
                           error=f"land-pattern calculation failed: {exc}")

    # ``family_matched`` is the human label for *what dispatcher fired*. Most
    # dispatchers route by prefix (SOIC, DIP, QFN, LQFP) so the prefix IS the
    # label. The TO-family packages all share prefix "TO" but route via the
    # full canonical family — use that as the label instead.
    if fam_canon in (_TO92_FAMILIES | _SOT23_FAMILIES | _TO220_FAMILIES
                     | _TO252_FAMILIES | _SOD_FAMILIES | _DO214_FAMILIES):
        matched_label = fam_canon
    elif prefix in _SOIC_PREFIXES | _DIP_PREFIXES | _QFN_PREFIXES | _LQFP_PREFIXES | _BGA_PREFIXES:
        matched_label = prefix
    else:
        matched_label = None

    try:
        if fam_canon in _TWOPAD_FAMILIES:
            fp = _dispatch_twopad(extraction, fam_canon)
        elif fam_canon in _SOD_FAMILIES:
            fp = _dispatch_sod(extraction, fam_canon)
        elif fam_canon in _DO214_FAMILIES:
            fp = _dispatch_do214(extraction, fam_canon)
        elif fam_canon in _TO92_FAMILIES:
            fp = _dispatch_to92(extraction, fam_canon)
        elif fam_canon in _SOT23_FAMILIES:
            fp = _dispatch_sot23(extraction, fam_canon)
        elif fam_canon in _TO220_FAMILIES:
            fp = _dispatch_to220(extraction, fam_canon)
        elif fam_canon in _TO252_FAMILIES:
            fp = _dispatch_to252(extraction, fam_canon)
        elif prefix in _SOIC_PREFIXES:
            fp = _dispatch_soic(extraction, fam_canon)
        elif prefix in _DIP_PREFIXES:
            fp = _dispatch_dip(extraction, fam_canon)
        elif _is_dual_row_no_lead(extraction, fam_canon):
            fp = _dispatch_dual_row_no_lead(extraction, fam_canon)
        elif prefix in _QFN_PREFIXES:
            fp = _dispatch_qfn(extraction, fam_canon)
        elif prefix in _LQFP_PREFIXES:
            fp = _dispatch_lqfp(extraction, fam_canon)
        elif prefix in _BGA_PREFIXES:
            fp = _dispatch_bga(extraction, fam_canon)
        else:
            reason = "unsupported family"
            if prefix in _UNSUPPORTED_PREFIXES:
                reason = f"{prefix} packages are out of scope for Phase 10b glue"
            return BuildResult(
                ok=False,
                family_canonical=fam_canon,
                error=f"{reason}: {extraction.package_family}",
            )
    except _DispatchError as exc:
        return BuildResult(
            ok=False, family_canonical=fam_canon,
            family_matched=matched_label,
            error=str(exc),
        )

    out_path = Path(out_path)
    parent = out_path.parent
    stem = out_path.stem or _footprint_name(extraction, fam_canon)
    parent.mkdir(parents=True, exist_ok=True)
    written = save_to_pretty(fp, parent, filename=stem)

    # Post-build validation: two complementary checkers.
    #
    # 1. Bbox overlap check (fast, ~5ms): catches the canonical generator
    #    bugs that input-side checking misses — e.g. round THT pads larger
    #    than pin pitch (TO-92 trap), or orientation-canonicalize fallout
    #    (SOIC pads rotated 90 degrees). Inline-runnable in every emit.
    # 2. kicad-cli pcb drc (authoritative, ~1s): wraps the footprint in a
    #    synthetic 1-net-per-pad PCB and runs KiCad's actual DRC engine.
    #    Catches insufficient clearance (pads non-overlapping but closer
    #    than the project's pad-to-pad rule), layer-aware shorts, and
    #    geometry-aware edge cases the bbox check approximates over.
    #
    # Both are non-fatal: file stays on disk, warnings flow up to the CLI /
    # review sheet for human review. DRC can be disabled via run_kicad_drc=
    # False — useful for tests that don't have kicad-cli available, or for
    # bulk operations where the ~1s/footprint cost is prohibitive.
    from silkrein.parts.footprints import check_kicad_mod
    warnings: list[str] = []
    try:
        for ov in check_kicad_mod(written):
            warnings.append(
                f"pad overlap (bbox): {ov.short_str()} (would short "
                f"different nets if pads belong to different signals)"
            )
    except Exception as e:
        warnings.append(f"pad-overlap validator failed to parse output: {e}")
        warnings += mark({}, e, expected=(OSError, ValueError), what="pad-overlap validator")

    if run_kicad_drc:
        from silkrein.parts.footprints import run_drc
        try:
            drc_res = run_drc(written)
            if drc_res.error and "kicad-cli" in drc_res.error.lower():
                # kicad-cli unavailable / mis-invoked — degrade silently
                # rather than spam warnings on a CI box without KiCad.
                pass
            else:
                for v in drc_res.hard_violations():
                    warnings.append(
                        f"kicad-cli pcb drc [{v.kind}]: {v.description}"
                    )
        except FileNotFoundError:
            # kicad-cli isn't on PATH at all. Skip silently.
            pass
        except Exception as e:
            warnings.append(
                f"kicad-cli DRC wrapper failed: {type(e).__name__}: {e}"
            )
            warnings += mark({}, e, expected=(*TOOL_FAILURES, ValueError),
                             what="generated-footprint DRC")

    return BuildResult(
        ok=True, path=written,
        family_matched=matched_label,
        family_canonical=fam_canon,
        kicad_mod_bytes=written.read_bytes(),
        warnings=warnings,
        land_pattern=land,
    )


# --- per-family dispatch helpers --------------------------------------------


def _dispatch_twopad(e: FootprintExtraction, fam: str) -> Any:
    pad_x, pad_y = _require_pad_size(e)
    if e.body_mm is None or e.body_mm.length is None or e.body_mm.width is None:
        raise _DispatchError(
            "twopad dispatch needs body_mm.length and body_mm.width"
        )
    if len(e.pads) < 2:
        raise _DispatchError(f"twopad expects ≥2 pads, extraction has {len(e.pads)}")
    pad_pitch = 2.0 * max(abs(p.position_mm[0]) for p in e.pads[:2])
    return twopad(
        name=_footprint_name(e, fam),
        body_length_mm=float(e.body_mm.length),
        body_width_mm=float(e.body_mm.width),
        pad_length_mm=pad_x, pad_width_mm=pad_y, pad_pitch_mm=pad_pitch,
        description=f"Extracted {e.part_number} ({fam})",
        tags=f"{fam} SMT passive extracted",
    )


def _dispatch_sod(e: FootprintExtraction, fam: str) -> Any:
    """Dispatch to :func:`sod` for SOD-* small-signal diodes.

    Mirrors `_dispatch_twopad`'s shape since SOD is geometrically a polarized
    two-pad SMT package. The differentiator vs. twopad is the cathode pin
    number — we read it from the extraction's pins[] when present (the
    classifier may have labeled pin 1 as ``function="nc"`` for the
    cathode-marked side, or named it "K" / "C"). When pins[] is missing
    or ambiguous, defaults to the JEDEC convention (pin 1 = cathode).
    """
    pad_x, pad_y = _require_pad_size(e)
    if e.body_mm is None or e.body_mm.length is None or e.body_mm.width is None:
        raise _DispatchError(
            "SOD dispatch needs body_mm.length and body_mm.width"
        )
    if len(e.pads) < 2:
        raise _DispatchError(f"SOD expects 2 pads, extraction has {len(e.pads)}")
    pad_pitch = 2.0 * max(abs(p.position_mm[0]) for p in e.pads[:2])

    # Look for an explicit cathode marker in the pins[] classification —
    # cathode-named pins are often labeled "K" / "C" / "CATHODE" or have
    # the function classified as part of the diode's name string.
    cathode_pin_number = "1"  # JEDEC default
    for pin in e.pins:
        name_upper = (pin.name or "").upper()
        if name_upper in {"K", "C", "CATHODE", "CATH"}:
            cathode_pin_number = pin.number
            break

    return sod(
        name=_footprint_name(e, fam),
        body_length_mm=float(e.body_mm.length),
        body_width_mm=float(e.body_mm.width),
        pad_length_mm=pad_x, pad_width_mm=pad_y, pad_pitch_mm=pad_pitch,
        cathode_pin_number=cathode_pin_number,
        description=f"Extracted {e.part_number} ({fam})",
        tags=f"{fam} SOD diode SMT extracted",
    )


def _dispatch_do214(e: FootprintExtraction, fam: str) -> Any:
    """Dispatch to :func:`do214` for DO-214 family rectifiers
    (SMA / SMB / SMC and the JEDEC DO-214AA/AB/AC/AD codes).

    Same dispatch shape as :func:`_dispatch_sod` — DO-214 is geometrically
    the larger sibling of SOD. The cathode-pin lookup logic and pitch
    inference are identical.
    """
    pad_x, pad_y = _require_pad_size(e)
    if e.body_mm is None or e.body_mm.length is None or e.body_mm.width is None:
        raise _DispatchError(
            "DO-214 dispatch needs body_mm.length and body_mm.width"
        )
    if len(e.pads) < 2:
        raise _DispatchError(f"DO-214 expects 2 pads, extraction has {len(e.pads)}")
    pad_pitch = 2.0 * max(abs(p.position_mm[0]) for p in e.pads[:2])

    cathode_pin_number = "1"
    for pin in e.pins:
        name_upper = (pin.name or "").upper()
        if name_upper in {"K", "C", "CATHODE", "CATH"}:
            cathode_pin_number = pin.number
            break

    return do214(
        name=_footprint_name(e, fam),
        body_length_mm=float(e.body_mm.length),
        body_width_mm=float(e.body_mm.width),
        pad_length_mm=pad_x, pad_width_mm=pad_y, pad_pitch_mm=pad_pitch,
        cathode_pin_number=cathode_pin_number,
        description=f"Extracted {e.part_number} ({fam})",
        tags=f"{fam} DO-214 diode SMT extracted",
    )


def _detect_soic_row_axis(e: FootprintExtraction) -> str:
    """Return "x" if pads sit on ±X (canonical SOIC convention), "y" if on ±Y.

    The "row axis" is the one with exactly 2 distinct signed values (one pad
    row at each extreme of the body's narrow dimension). The pin-pitch axis
    has N/2 distinct values, where N is pincount.

    Heuristic: whichever axis has FEWER distinct coordinate values is the
    row axis. Ties (e.g. a 2x2 grid would have 2 unique X and 2 unique Y)
    fall back to "x" — matching the canonical convention used by the SOIC
    generator. Bench data shows the extractor flips conventions per-part:
    SN74LVC245 pads sit on ±X (canonical), LM358 pads sit on ±Y (flipped).
    """
    if not e.pads:
        return "x"
    # Round to 3 decimals so floating-point dust doesn't fracture clusters.
    x_uniq = {round(p.position_mm[0], 3) for p in e.pads}
    y_uniq = {round(p.position_mm[1], 3) for p in e.pads}
    if len(y_uniq) < len(x_uniq):
        return "y"
    return "x"


def _swap_xy_pads(e: FootprintExtraction) -> FootprintExtraction:
    """Return a new extraction with every pad's X and Y coordinates swapped.

    Also swaps each pad's size_mm (width ↔ height) so a 1.55×0.6 pad
    originally oriented with its long axis along the row stays correctly
    oriented after the swap (now long axis along the new row axis = X).
    Body width / length stay as named — they're labeled by shape, not by
    coordinate axis, so width is still the shorter dim after the swap.
    """
    from silkrein.parts.extraction.models import Pad
    swapped_pads = [
        Pad(
            number=p.number,
            position_mm=[p.position_mm[1], p.position_mm[0]],
            size_mm=[p.size_mm[1], p.size_mm[0]],
            shape=p.shape,
            drill_mm=p.drill_mm,
        )
        for p in e.pads
    ]
    return e.model_copy(update={"pads": swapped_pads})


def _dispatch_soic(e: FootprintExtraction, fam: str) -> Any:
    if e.pitch_mm is None:
        raise _DispatchError("SOIC dispatch requires pitch_mm")
    if e.body_mm is None or e.body_mm.length is None or e.body_mm.width is None:
        raise _DispatchError("SOIC dispatch requires body_mm.length and body_mm.width")
    pincount = _parse_pincount(fam, fallback=e.pin_count)
    if pincount % 2 != 0 or pincount < 2:
        raise _DispatchError(
            f"SOIC pincount must be a positive even number, got {pincount}"
        )
    # Normalize to canonical orientation: pads on ±X. The extractor's
    # output is inconsistent (some parts use ±X, others use ±Y) — see the
    # 2026-05-19 bench findings memo. We mirror over y=x so the SOIC
    # generator always sees its expected convention.
    if _detect_soic_row_axis(e) == "y":
        e = _swap_xy_pads(e)
    pad_x, pad_y = _require_pad_size(e)
    # Force pad long axis along X (= lead direction in canonical SOIC).
    # The mirror over y=x preserves geometric shape but a pad that was
    # short-X, long-Y in the extractor's frame ends up short-Y, long-X
    # after swap — or, when no swap, the extractor itself may have put
    # the pad rotated 90 degrees from canonical. Either way, the cure is
    # the same: ensure pad_length_mm (X) is the longer dimension. For
    # gull-wing SOIC / TSSOP pads this is invariant; the lead ALWAYS
    # extends outward perpendicular to the body's long edge.
    if pad_x < pad_y:
        pad_x, pad_y = pad_y, pad_x
    pad_span = 2.0 * max(abs(p.position_mm[0]) for p in e.pads)

    # H-SOIC variants ship with an exposed thermal pad. Forward whatever
    # the extractor put in exposed_pad. Rectangular EPs use both axes.
    ep_size_x: float | None = None
    ep_size_y: float | None = None
    if e.exposed_pad is not None and e.exposed_pad.size_mm:
        ep_size_x = float(e.exposed_pad.size_mm[0])
        if len(e.exposed_pad.size_mm) >= 2:
            ep_size_y = float(e.exposed_pad.size_mm[1])
            if ep_size_y == ep_size_x:
                ep_size_y = None  # square EP — generator handles None as "same"

    # See module docstring: for SOIC the pad rows sit on ±X (narrow axis).
    # extraction.body_mm.width → generator body_length_mm (narrow X),
    # extraction.body_mm.length → generator body_width_mm (long Y).
    return soic(
        name=_footprint_name(e, fam),
        pincount=pincount, pitch_mm=float(e.pitch_mm),
        pad_length_mm=pad_x, pad_width_mm=pad_y, pad_span_mm=pad_span,
        body_length_mm=float(e.body_mm.width),
        body_width_mm=float(e.body_mm.length),
        ep_size_mm=ep_size_x,
        ep_size_y_mm=ep_size_y,
        description=f"Extracted {e.part_number} ({fam})",
        tags=f"{fam} extracted",
    )


def _require_drill_size(e: FootprintExtraction) -> float:
    """Extract a drill diameter from the first through-hole pad. Refuses
    rather than guessing a default — Phase 10b's contract is "what the
    datasheet said, or fail loudly"."""
    if not e.pads:
        raise _DispatchError("extraction has empty pads[] — refusing to fabricate")
    first = e.pads[0]
    if first.drill_mm is None:
        raise _DispatchError(
            "DIP dispatch requires pad.drill_mm — the extractor reported a "
            "null drill diameter, refusing to fall back to an IPC default"
        )
    return float(first.drill_mm)


def _dispatch_dip(e: FootprintExtraction, fam: str) -> Any:
    if e.pitch_mm is None:
        raise _DispatchError("DIP dispatch requires pitch_mm")
    if e.body_mm is None or e.body_mm.length is None or e.body_mm.width is None:
        raise _DispatchError("DIP dispatch requires body_mm.length and body_mm.width")
    pincount = _parse_pincount(fam, fallback=e.pin_count)
    if pincount % 2 != 0 or pincount < 2:
        raise _DispatchError(
            f"DIP pincount must be a positive even number, got {pincount}"
        )
    # Same orientation drift as SOIC — the extractor doesn't reliably put
    # pad rows on ±X. Normalize before measuring.
    if _detect_soic_row_axis(e) == "y":
        e = _swap_xy_pads(e)
    drill = _require_drill_size(e)
    pad_w, pad_h = _require_pad_size(e)
    # DIP pads are round-ish; use the larger dim as the pad diameter for
    # the round-pad generator. (The extractor may report a square pad
    # 1.6×1.6 or a slightly oval 2.0×1.5; either works.)
    pad_diameter = max(pad_w, pad_h)
    row_spacing = 2.0 * max(abs(p.position_mm[0]) for p in e.pads)

    # DIP body is oriented with its LONG axis along the pin row (Y after
    # normalization). extraction.body_mm.length is the long dim, .width is
    # the narrow dim between the pin rows.
    return dip(
        name=_footprint_name(e, fam),
        pincount=pincount, pitch_mm=float(e.pitch_mm),
        row_spacing_mm=row_spacing,
        pad_diameter_mm=pad_diameter,
        drill_diameter_mm=drill,
        body_length_mm=float(e.body_mm.length),
        body_width_mm=float(e.body_mm.width),
        description=f"Extracted {e.part_number} ({fam})",
        tags=f"{fam} through-hole extracted",
    )


def _dispatch_to92(e: FootprintExtraction, fam: str) -> Any:
    if e.body_mm is None or e.body_mm.length is None or e.body_mm.width is None:
        raise _DispatchError("TO-92 dispatch requires body_mm.length and body_mm.width")
    if len(e.pads) != 3:
        raise _DispatchError(f"TO-92 has 3 pads; extraction has {len(e.pads)}")
    drill = _require_drill_size(e)
    pad_w, pad_h = _require_pad_size(e)
    pad_diameter = max(pad_w, pad_h)
    # Pin pitch: distance from pin 2 (center) to pin 1 or pin 3. The
    # extractor lays the 3 pins in a line — find the row axis (X has 3
    # distinct values; Y has 1) and use the max coord on that axis.
    x_uniq = {round(p.position_mm[0], 3) for p in e.pads}
    y_uniq = {round(p.position_mm[1], 3) for p in e.pads}
    if len(x_uniq) >= len(y_uniq):
        # Pins are in a row along X (canonical TO-92).
        pitch = max(abs(p.position_mm[0]) for p in e.pads)
    else:
        # Pins along Y; treat the Y span as the pitch axis.
        pitch = max(abs(p.position_mm[1]) for p in e.pads)
    if pitch <= 0:
        raise _DispatchError(
            "TO-92 dispatch could not determine pitch — all 3 pads collapsed "
            "to the origin"
        )
    return to92(
        name=_footprint_name(e, fam),
        pitch_mm=float(pitch),
        pad_diameter_mm=pad_diameter,
        drill_diameter_mm=drill,
        body_length_mm=float(e.body_mm.length),
        body_width_mm=float(e.body_mm.width),
        description=f"Extracted {e.part_number} ({fam})",
        tags=f"{fam} through-hole transistor extracted",
    )


def _dispatch_sot23(e: FootprintExtraction, fam: str) -> Any:
    if e.body_mm is None or e.body_mm.length is None or e.body_mm.width is None:
        raise _DispatchError("SOT-23 dispatch requires body_mm.length and body_mm.width")
    if len(e.pads) != 3:
        raise _DispatchError(f"SOT-23 has 3 pads; extraction has {len(e.pads)}")
    pad_w, pad_h = _require_pad_size(e)
    # Detect which axis the single-pin row sits on. The SOT-23 layout has
    # 2 pads at one Y value and 1 pad at the opposite Y (canonical), OR 2
    # at one X and 1 at the opposite X (flipped). Whichever axis has only
    # 2 distinct values is the row-spacing axis.
    x_uniq_signed = sorted({round(p.position_mm[0], 3) for p in e.pads})
    y_uniq_signed = sorted({round(p.position_mm[1], 3) for p in e.pads})
    if len(y_uniq_signed) == 2 and len(x_uniq_signed) == 3:
        # Canonical: pins 1+2 on one Y row, pin 3 on the other.
        row_span = abs(y_uniq_signed[1] - y_uniq_signed[0])
        pin12_span = max(x_uniq_signed) - min(x_uniq_signed)
        pad_len, pad_wid = pad_h, pad_w  # canonical: pad long axis = Y
    elif len(x_uniq_signed) == 2 and len(y_uniq_signed) == 3:
        # Flipped: pins 1+2 on one X column, pin 3 on the other; pin pitch
        # along Y. Swap pad dims so long axis still points outward.
        row_span = abs(x_uniq_signed[1] - x_uniq_signed[0])
        pin12_span = max(y_uniq_signed) - min(y_uniq_signed)
        pad_len, pad_wid = pad_w, pad_h
    else:
        raise _DispatchError(
            f"SOT-23 dispatch couldn't identify the row axis: "
            f"unique X={x_uniq_signed}, unique Y={y_uniq_signed}"
        )
    return sot23(
        name=_footprint_name(e, fam),
        pin12_span_mm=float(pin12_span),
        row_span_mm=float(row_span),
        pad_length_mm=pad_len,
        pad_width_mm=pad_wid,
        body_length_mm=float(e.body_mm.length),
        body_width_mm=float(e.body_mm.width),
        description=f"Extracted {e.part_number} ({fam})",
        tags=f"{fam} SMT transistor extracted",
    )


def _is_dual_row_no_lead(e: FootprintExtraction, fam: str) -> bool:
    """True when a no-lead package's pads sit in two facing rows (#463).

    The pads decide, not the name: two rows means every pad is the same distance
    from the centre on one axis. A pad at the origin (a thermal pad listed with
    the pins) is left out. A DFN with only one row listed still counts, because a
    DFN has no top and bottom row; any other name needs both rows and every pin.
    """
    prefix = _family_prefix(fam)
    if prefix not in _QFN_PREFIXES:
        return False
    at = [p.position_mm for p in e.pads
          if max(abs(p.position_mm[0]), abs(p.position_mm[1])) > ROW_TOL_MM]
    pins = _parse_pincount(fam, fallback=e.pin_count)
    for axis in (0, 1):
        vals = [p[axis] for p in at]
        reach = max(map(abs, vals), default=0.0)
        if reach <= ROW_TOL_MM or any(reach - abs(v) > ROW_TOL_MM for v in vals):
            continue
        if prefix == "DFN" or (min(vals) < 0 < max(vals) and len(vals) == pins):
            return True
    return False


def _dispatch_dual_row_no_lead(e: FootprintExtraction, fam: str) -> Any:
    """Build a two-row no-lead package on the dual-row generator.

    :func:`_dispatch_soic` puts the body's short side across the rows, which is
    right for an SOIC. A DFN's rows may sit on its short edges (a 3 x 2 mm body
    with lands 2.9 mm apart). Its lands straddle the body edge, so the body side
    nearest the row spacing is the one across the rows.
    """
    body = e.body_mm
    if body is not None and (body.length is None or body.width is None):
        side = body.length or body.width
        body = body.model_copy(update={"length": side, "width": side})
    if body is not None and body.length and body.width and e.pads:
        axis = 1 if _detect_soic_row_axis(e) == "y" else 0
        span = 2.0 * max(abs(p.position_mm[axis]) for p in e.pads)
        across, along = sorted((body.length, body.width), key=lambda d: abs(d - span))
        body = body.model_copy(update={"width": across, "length": along})
    return _dispatch_soic(e.model_copy(update={"body_mm": body}), fam)


def _dispatch_qfn(e: FootprintExtraction, fam: str) -> Any:
    if e.pitch_mm is None:
        raise _DispatchError("QFN dispatch requires pitch_mm")
    pincount = _parse_pincount(fam, fallback=e.pin_count)
    if pincount < 4:
        raise _DispatchError(f"QFN pincount must be ≥4, got {pincount}")
    pad_x, pad_y = _require_pad_size(e)

    # Pad span: center-to-center between opposite-side pads on each axis. For
    # square QFNs both axes match; rectangular QFNs (e.g. 8×7 mm QFN-56) have
    # different X / Y spans because the body is asymmetric. Pass both to the
    # generator — when they're equal it produces the square layout it always
    # did; when they differ it lays out a rectangular grid with the same
    # symmetric pincount split.
    max_abs_x = max((abs(p.position_mm[0]) for p in e.pads), default=0.0)
    max_abs_y = max((abs(p.position_mm[1]) for p in e.pads), default=0.0)
    pad_span_x = 2.0 * max_abs_x
    pad_span_y = 2.0 * max_abs_y
    if pad_span_x == 0 or pad_span_y == 0:
        # Some extractions return pads on only ONE side (the "representative"
        # row) — fall back to whichever axis is non-zero for both spans.
        nonzero = max(pad_span_x, pad_span_y)
        pad_span_x = pad_span_y = nonzero

    if e.body_mm is None:
        raise _DispatchError("QFN dispatch requires body_mm")
    body_length = e.body_mm.length or e.body_mm.width
    body_width = e.body_mm.width or e.body_mm.length
    if body_length is None or body_width is None:
        raise _DispatchError("QFN dispatch requires body_mm.length or body_mm.width")

    ep_size = None
    if e.exposed_pad is not None and e.exposed_pad.size_mm:
        # Generator takes a single square dimension; use max of width/height
        # so EPs that are drawn as wide rectangles still fit the pad area.
        ep_size = float(max(e.exposed_pad.size_mm))

    return qfn(
        name=_footprint_name(e, fam),
        pincount=pincount, pitch_mm=float(e.pitch_mm),
        pad_length_mm=pad_x, pad_width_mm=pad_y,
        pad_span_mm=pad_span_x,
        pad_span_y_mm=pad_span_y if pad_span_y != pad_span_x else None,
        body_size_mm=float(body_length),
        body_width_mm=float(body_width) if body_width != body_length else None,
        ep_size_mm=ep_size,
        description=f"Extracted {e.part_number} ({fam})",
        tags=f"{fam} extracted",
    )


def _dispatch_to252(e: FootprintExtraction, fam: str) -> Any:
    if e.body_mm is None or e.body_mm.length is None or e.body_mm.width is None:
        raise _DispatchError("TO-252 dispatch requires body_mm.length and body_mm.width")
    if len(e.pads) < 2:
        raise _DispatchError(f"TO-252 needs ≥2 pads; extraction has {len(e.pads)}")

    # DPAK / D2PAK geometry: N small lead pads in a row on one side + 1 large
    # drain tab on the opposite side. The "tab" pad is identified by area:
    # it's roughly 5-20× the area of an individual lead pad. Group pads by
    # whether their area is above or below 2× the median.
    pads = list(e.pads)
    areas = [p.size_mm[0] * p.size_mm[1] for p in pads]
    median_area = sorted(areas)[len(areas) // 2]
    tab_candidates = [(p, a) for p, a in zip(pads, areas) if a > 2.0 * median_area]
    if len(tab_candidates) != 1:
        # Either no obviously-bigger pad (extractor may have given equal
        # placeholder dims), or multiple. Pick the strictly largest as tab
        # if it's at least 1.5× the second-largest; otherwise refuse.
        ranked = sorted(zip(pads, areas), key=lambda t: -t[1])
        if len(ranked) >= 2 and ranked[0][1] >= 1.5 * ranked[1][1]:
            tab = ranked[0][0]
        else:
            raise _DispatchError(
                f"TO-252 dispatch could not identify the drain-tab pad "
                f"(areas={[round(a, 3) for a in areas]}); needs one pad "
                f"significantly larger than the lead-row pads"
            )
    else:
        tab = tab_candidates[0][0]
    leads = [p for p in pads if p is not tab]
    if not leads:
        raise _DispatchError("TO-252 dispatch: every pad classified as tab — no leads left")

    # The lead row sits along whichever axis the leads have multiple distinct
    # values. The tab sits on the opposite side along the perpendicular axis.
    lead_x_uniq = {round(p.position_mm[0], 3) for p in leads}
    lead_y_uniq = {round(p.position_mm[1], 3) for p in leads}
    if len(lead_x_uniq) >= len(lead_y_uniq):
        # Leads vary along X (row along X); tab is offset on Y.
        lead_positions = sorted(p.position_mm[0] for p in leads)
        lead_axis_y = sum(p.position_mm[1] for p in leads) / len(leads)
        tab_axis_y = tab.position_mm[1]
        tab_to_lead_span = abs(tab_axis_y - lead_axis_y)
        lead_pad_length = leads[0].size_mm[0]
        lead_pad_width = leads[0].size_mm[1]
        tab_pad_length = tab.size_mm[0]
        tab_pad_width = tab.size_mm[1]
    else:
        # Leads vary along Y; tab is offset on X. Swap pad dims so "length"
        # consistently means "along the row" for the generator.
        lead_positions = sorted(p.position_mm[1] for p in leads)
        lead_axis_x = sum(p.position_mm[0] for p in leads) / len(leads)
        tab_axis_x = tab.position_mm[0]
        tab_to_lead_span = abs(tab_axis_x - lead_axis_x)
        lead_pad_length = leads[0].size_mm[1]
        lead_pad_width = leads[0].size_mm[0]
        tab_pad_length = tab.size_mm[1]
        tab_pad_width = tab.size_mm[0]

    if len(lead_positions) < 2:
        # Single-lead DPAK is rare but possible; pitch is meaningless then.
        lead_pitch = 0.0
    else:
        gaps = [round(b - a, 3) for a, b in zip(lead_positions, lead_positions[1:])]
        lead_pitch = min(gaps)
        if lead_pitch <= 0:
            raise _DispatchError(
                f"TO-252 dispatch derived non-positive lead pitch={lead_pitch}"
            )

    # Tab is electrically pin 2 in the canonical 3-lead DPAK datasheet
    # numbering. Honor whatever number the extractor assigned to the tab
    # pad — if it's a string like "TAB" or "4", pass through unchanged.
    tab_pin = str(tab.number) if tab.number else "2"

    return to252(
        name=_footprint_name(e, fam),
        lead_pincount=len(leads),
        lead_pitch_mm=float(lead_pitch) if lead_pitch > 0 else 1.0,
        lead_pad_length_mm=float(lead_pad_length),
        lead_pad_width_mm=float(lead_pad_width),
        tab_pad_length_mm=float(tab_pad_length),
        tab_pad_width_mm=float(tab_pad_width),
        tab_to_lead_span_mm=float(tab_to_lead_span),
        body_length_mm=float(e.body_mm.length),
        body_width_mm=float(e.body_mm.width),
        tab_pin_number=tab_pin,
        description=f"Extracted {e.part_number} ({fam})",
        tags=f"{fam} SMT power extracted",
    )


def _dispatch_to220(e: FootprintExtraction, fam: str) -> Any:
    if e.body_mm is None or e.body_mm.length is None or e.body_mm.width is None:
        raise _DispatchError("TO-220 dispatch requires body_mm.length and body_mm.width")
    if len(e.pads) < 2:
        raise _DispatchError(f"TO-220 needs ≥2 lead pads; extraction has {len(e.pads)}")
    drill = _require_drill_size(e)
    pad_w, pad_h = _require_pad_size(e)
    pad_diameter = max(pad_w, pad_h)
    # Pincount comes from the pad list, NOT _parse_pincount(fam) — for the TO
    # family the trailing "220" / "247" is the JEDEC package code, not a pin
    # count. The optional "-3" / "-5" suffix carries the lead count when
    # present ("TO-220-5"), so honor that when explicit, else trust pads[].
    if m := re.search(r"^TO-\d{3}-(\d+)$", fam):
        pincount = int(m.group(1))
    else:
        pincount = len(e.pads)

    # Pin pitch: pads are in a row along whichever axis has the most distinct
    # values. The extractor places origin at the row's midpoint, so the pitch
    # is the spacing between adjacent pad coordinates on that axis. Sort the
    # signed values, take the median gap to be robust to a stray duplicate.
    x_vals = sorted({round(p.position_mm[0], 3) for p in e.pads})
    y_vals = sorted({round(p.position_mm[1], 3) for p in e.pads})
    if len(x_vals) >= len(y_vals):
        coords = x_vals
    else:
        coords = y_vals
    if len(coords) < 2:
        raise _DispatchError(
            "TO-220 dispatch could not determine pitch — all leads collapsed "
            "to a single coordinate on both axes"
        )
    gaps = [round(b - a, 3) for a, b in zip(coords, coords[1:])]
    pitch = min(gaps)
    if pitch <= 0:
        raise _DispatchError(f"TO-220 dispatch derived non-positive pitch={pitch}")

    # body_mm.length is the long axis (lead row), .width is the short axis.
    # On a vertical TO-220 the lead row runs along the chip's long dim, so
    # body_length_mm maps to the X extent.
    # Mounting hole: extractor's exposed_pad slot is repurposed here as
    # "NPTH hint" when present (size_mm = drill diameter, position_mm = hole
    # location). When absent, we omit the hole — the footprint will lack the
    # heatsink mount but the lead pattern is still correct.
    mounting_drill = None
    mounting_offset_y = None
    if e.exposed_pad is not None and e.exposed_pad.size_mm:
        # Treat size_mm[0] as the drill diameter; ignore size_mm[1] (square
        # by convention for round holes). position_mm[1] is the offset.
        mounting_drill = float(e.exposed_pad.size_mm[0])
        mounting_offset_y = float(abs(e.exposed_pad.position_mm[1]))

    return to220(
        name=_footprint_name(e, fam),
        pitch_mm=float(pitch),
        pad_diameter_mm=pad_diameter,
        drill_diameter_mm=drill,
        body_length_mm=float(e.body_mm.length),
        body_width_mm=float(e.body_mm.width),
        pincount=pincount,
        mounting_hole_drill_mm=mounting_drill,
        mounting_hole_offset_y_mm=mounting_offset_y,
        description=f"Extracted {e.part_number} ({fam})",
        tags=f"{fam} through-hole power extracted",
    )


def _dispatch_lqfp(e: FootprintExtraction, fam: str) -> Any:
    if e.pitch_mm is None:
        raise _DispatchError("LQFP dispatch requires pitch_mm")
    pincount = _parse_pincount(fam, fallback=e.pin_count)
    if pincount % 4 != 0 or pincount < 4:
        raise _DispatchError(
            f"LQFP pincount must be a positive multiple of 4, got {pincount}"
        )
    pad_x, pad_y = _require_pad_size(e)
    if pad_x < pad_y:
        # Canonical LQFP pad orientation: long axis along the lead direction
        # (outward from body). The dispatcher receives pad-as-seen on the
        # left/right rows (long X) — force this if the extractor emitted a
        # rotated pad.
        pad_x, pad_y = pad_y, pad_x

    # Pad span (center-to-center between opposite-side pad rows). For a 4-
    # sided package use the max absolute coord across both axes — pads sit
    # at ±span/2 on the perimeter.
    max_abs_x = max((abs(p.position_mm[0]) for p in e.pads), default=0.0)
    max_abs_y = max((abs(p.position_mm[1]) for p in e.pads), default=0.0)
    pad_span = 2.0 * max(max_abs_x, max_abs_y)
    if pad_span <= 0:
        raise _DispatchError("LQFP dispatch derived non-positive pad_span")

    if e.body_mm is None:
        raise _DispatchError("LQFP dispatch requires body_mm")
    body_size = e.body_mm.length or e.body_mm.width
    if body_size is None:
        raise _DispatchError(
            "LQFP dispatch requires body_mm.length or body_mm.width"
        )

    return lqfp(
        name=_footprint_name(e, fam),
        pincount=pincount, pitch_mm=float(e.pitch_mm),
        pad_length_mm=pad_x, pad_width_mm=pad_y, pad_span_mm=pad_span,
        body_size_mm=float(body_size),
        description=f"Extracted {e.part_number} ({fam})",
        tags=f"{fam} extracted",
    )


_COL_RANGE_RE = re.compile(r"^\s*(\d+)\s*-\s*(\d+)\s*$")


def _parse_col_range(rng: str) -> int:
    """Count column positions in a range like ``"1-16"`` → 16."""
    m = _COL_RANGE_RE.match(rng)
    if not m:
        # Allow a bare integer string like "16".
        if rng.strip().isdigit():
            return int(rng.strip())
        raise _DispatchError(
            f"BGA col range {rng!r} not in expected form '1-N'"
        )
    start, end = int(m.group(1)), int(m.group(2))
    if start != 1:
        raise _DispatchError(
            f"BGA col range {rng!r} must start at 1 (JEDEC convention)"
        )
    return end


def _dispatch_bga(e: FootprintExtraction, fam: str) -> Any:
    if e.ball_grid is None:
        raise _DispatchError(
            "BGA dispatch requires extraction.ball_grid (rows/cols/pitch/"
            "ball_diameter_mm). The pads[] list alone isn't enough — BGA "
            "geometry needs the grid extent and depopulation pattern."
        )
    bg = e.ball_grid
    try:
        rows = parse_jedec_row_range(bg.rows)
    except ValueError as exc:
        raise _DispatchError(f"BGA dispatch: bad row range {bg.rows!r}: {exc}") from exc
    cols = _parse_col_range(bg.cols)
    if bg.pitch_mm is None or bg.pitch_mm <= 0:
        raise _DispatchError("BGA dispatch requires positive ball_grid.pitch_mm")
    if bg.ball_diameter_mm is None or bg.ball_diameter_mm <= 0:
        raise _DispatchError("BGA dispatch requires positive ball_grid.ball_diameter_mm")

    # Body outline: prefer extractor's body_mm, fall back to grid-extent + 1mm.
    body_length = None
    body_width = None
    if e.body_mm is not None:
        body_length = e.body_mm.length
        body_width = e.body_mm.width

    # Ball → signal map from the pinout pass (extraction.pins[]). The pinout
    # extractor keys each pin by its ball designator (pin.number == "A1") and
    # carries the datasheet signal name in pin.name. Feed that into the
    # generator so emitted pads carry real signal names — no longer the
    # caller's job to map them by hand (issue SR-255).
    signal_map = {
        str(p.number): p.name
        for p in e.pins
        if p.number and p.name
    }

    try:
        return bga(
            name=_footprint_name(e, fam),
            rows=rows, cols=cols,
            pitch_mm=float(bg.pitch_mm),
            ball_diameter_mm=float(bg.ball_diameter_mm),
            body_length_mm=float(body_length) if body_length is not None else None,
            body_width_mm=float(body_width) if body_width is not None else None,
            depopulated_balls=list(bg.depopulated_balls or []),
            signal_map=signal_map or None,
            description=f"Extracted {e.part_number} ({fam})",
            tags=f"{fam} BGA extracted",
        )
    except ValueError as exc:
        raise _DispatchError(str(exc)) from exc


def _require_pad_size(e: FootprintExtraction) -> tuple[float, float]:
    if not e.pads:
        raise _DispatchError("extraction has empty pads[] — refusing to fabricate")
    first = e.pads[0]
    if not first.size_mm or len(first.size_mm) != 2:
        raise _DispatchError("pad.size_mm missing — refusing to fabricate")
    w, h = first.size_mm
    if w is None or h is None:
        raise _DispatchError(
            "pad.size_mm contains null — refusing to fall back to IPC-7351 defaults"
        )
    return float(w), float(h)


def _parse_pincount(fam_canon: str, *, fallback: int) -> int:
    """Pull the pincount out of ``"SOIC-8"`` / ``"QFN-20-1EP"``. Falls back
    to ``extraction.pin_count`` if the family string has no number."""
    m = re.search(r"-(\d+)", fam_canon)
    if m:
        return int(m.group(1))
    return int(fallback)


def _footprint_name(e: FootprintExtraction, fam_canon: str) -> str:
    safe_pn = re.sub(r"[^A-Za-z0-9]+", "_", e.part_number).strip("_") or "PART"
    safe_fam = re.sub(r"[^A-Za-z0-9\-]+", "_", fam_canon)
    return f"{safe_pn}_{safe_fam}"


# --- SVG render -------------------------------------------------------------


def _kicad_cli() -> str:
    """Resolve a kicad-cli path. Delegates to the shared
    :func:`kicad_mcp.cli.find_kicad_cli` helper — PATH-first, with a
    macOS-default-location fallback."""
    from silkrein.core.cli import find_kicad_cli
    return find_kicad_cli()


def render_footprint_to_svg(kicad_mod_path: Path | str, out_svg: Path | str) -> Path:
    """Render a ``.kicad_mod`` to SVG via ``kicad-cli fp export svg``.

    ``kicad-cli`` operates on a ``.pretty`` library directory, not a single
    file, and writes SVG output into a directory (one file per rendered
    footprint). We stage the ``.kicad_mod`` into a temporary ``.pretty``
    dir when the source isn't already one, export, and move the resulting
    SVG to ``out_svg``.
    """
    src = Path(kicad_mod_path)
    if not src.is_file():
        raise FileNotFoundError(f".kicad_mod not found: {src}")
    out_svg = Path(out_svg)
    out_svg.parent.mkdir(parents=True, exist_ok=True)

    fp_name = src.stem
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        pretty_dir = src.parent
        if pretty_dir.suffix != ".pretty":
            # Stage into a tmp .pretty so kicad-cli is happy.
            staged = tmp_dir / "staged.pretty"
            staged.mkdir()
            staged_mod = staged / src.name
            shutil.copyfile(src, staged_mod)
            pretty_dir = staged
        svg_out_dir = tmp_dir / "svgs"
        svg_out_dir.mkdir()
        res = subprocess.run(
            [_kicad_cli(), "fp", "export", "svg",
             "--output", str(svg_out_dir),
             "--footprint", fp_name,
             str(pretty_dir)],
            capture_output=True, text=True, timeout=60,
            stdin=subprocess.DEVNULL,    # SR-2258: WinError 6, see cli.KiCadCli._run
        )
        if res.returncode != 0:
            raise RuntimeError(
                f"kicad-cli fp export svg failed (rc={res.returncode}):\n"
                f"{res.stderr or res.stdout}"
            )
        svgs = list(svg_out_dir.glob("*.svg"))
        if not svgs:
            raise RuntimeError(
                "kicad-cli exited 0 but produced no SVG — "
                f"footprint name '{fp_name}' may not have matched anything"
            )
        shutil.copyfile(svgs[0], out_svg)
    return out_svg


# --- PDF-page rasterization -------------------------------------------------


def _render_pdf_page_to_png(
    pdf_path: Path, page: int, out_png: Path, *, dpi: int = 150,
) -> Path:
    """Rasterize page ``page`` (1-indexed) of ``pdf_path`` to ``out_png``.

    Uses ``pdftoppm`` from poppler (commonly preinstalled via homebrew). If
    the tool isn't available, raises ``FileNotFoundError`` — review-sheet
    callers handle this by omitting the datasheet image.
    """
    if not shutil.which("pdftoppm"):
        raise FileNotFoundError(
            "pdftoppm not found — install poppler (brew install poppler) "
            "for datasheet page rendering"
        )
    out_png = Path(out_png)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        # pdftoppm writes `<prefix>-<page>.png`. We pin the prefix and
        # single-page range (-f / -l both = page) so exactly one PNG lands.
        prefix = str(Path(tmp) / "page")
        res = subprocess.run(
            ["pdftoppm", "-png", "-r", str(dpi),
             "-f", str(page), "-l", str(page),
             str(pdf_path), prefix],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60,
        )
        if res.returncode != 0:
            raise RuntimeError(
                f"pdftoppm failed (rc={res.returncode}):\n{res.stderr or res.stdout}"
            )
        pngs = sorted(Path(tmp).glob("page-*.png"))
        if not pngs:
            raise RuntimeError(f"pdftoppm produced no PNG for page {page}")
        shutil.copyfile(pngs[0], out_png)
    return out_png


# --- Review sheet -----------------------------------------------------------


_HTML_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Phase 10b extraction review — {part}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, sans-serif;
         margin: 20px; color: #222; }}
  h1 {{ font-size: 20px; margin: 0 0 12px; }}
  .meta {{ font-size: 13px; color: #555; margin-bottom: 16px; }}
  .split {{ display: grid; grid-template-columns: 1fr 1fr; gap: 16px;
           align-items: start; }}
  .panel {{ border: 1px solid #ddd; border-radius: 6px; padding: 12px;
           background: #fafafa; }}
  .panel h2 {{ font-size: 14px; margin: 0 0 8px; color: #333; }}
  .panel img, .panel object {{ max-width: 100%; height: auto; display: block; }}
  table.dims {{ border-collapse: collapse; font-size: 13px; margin-top: 16px; }}
  table.dims td, table.dims th {{
    border: 1px solid #ccc; padding: 4px 10px; text-align: left;
  }}
  table.dims th {{ background: #eee; }}
  .notes {{ margin-top: 12px; font-size: 12px; color:#666;
           border-left: 3px solid #ddd; padding: 4px 10px; }}
</style>
</head>
<body>
<h1>{part} — {family}</h1>
<div class="meta">
  Extractor: source page {page} · overall confidence {confidence}
</div>
<div class="split">
  <div class="panel">
    <h2>Generated footprint (kicad-cli fp export svg)</h2>
    <object type="image/svg+xml" data="{svg_rel}">{svg_rel}</object>
  </div>
  <div class="panel">
    <h2>Datasheet land pattern (page {page})</h2>
    <img src="{png_rel}" alt="datasheet page {page}">
  </div>
</div>
<table class="dims">
  <tr><th>Field</th><th>Extracted value</th></tr>
  {rows}
</table>
{notes_html}
</body>
</html>
"""


def _dims_rows(extraction: FootprintExtraction) -> str:
    def cell(v: Any) -> str:
        if v is None:
            return "<em>null</em>"
        return html.escape(str(v))

    body = extraction.body_mm
    ep = extraction.exposed_pad
    first_pad = extraction.pads[0] if extraction.pads else None
    rows = [
        ("part_number", extraction.part_number),
        ("package_family", extraction.package_family),
        ("pin_count", extraction.pin_count),
        ("pitch_mm", extraction.pitch_mm),
        ("body_length_mm", body.length if body else None),
        ("body_width_mm", body.width if body else None),
        ("body_height_mm", body.height if body else None),
        ("pad_size_mm", (f"{first_pad.size_mm[0]}×{first_pad.size_mm[1]}"
                         if first_pad else None)),
        ("pad_shape", first_pad.shape if first_pad else None),
        ("exposed_pad", (f"{ep.size_mm[0]}×{ep.size_mm[1]} @ "
                         f"({ep.position_mm[0]}, {ep.position_mm[1]})"
                         if ep else None)),
    ]
    return "\n  ".join(
        f"<tr><td>{html.escape(k)}</td><td>{cell(v)}</td></tr>" for k, v in rows
    )


def render_review_sheet(
    extraction: FootprintExtraction,
    pdf_path: Path | str,
    out_dir: Path | str,
) -> dict:
    """Build the side-by-side review artifact for one extraction.

    Produces three files in ``out_dir``:
      - ``extraction.svg`` — generated footprint (from ``.kicad_mod`` +
        ``kicad-cli fp export svg``).
      - ``datasheet_page.png`` — raster of the datasheet's
        ``extraction.source_page`` via ``pdftoppm``.
      - ``review.html`` — static page laying the two images side by side
        plus a small table of the key extracted dims.

    Returns a dict with the written paths or ``{"ok": False, "error": ...}``
    if the footprint couldn't be emitted. PDF / SVG rendering failures are
    surfaced via the corresponding path being ``None`` and an ``errors``
    list — the HTML still renders with the bits that worked.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    fam_canon = _normalize_family(extraction.package_family)
    slug = _footprint_name(extraction, fam_canon)

    pretty = out_dir / f"{slug}.pretty"
    mod_path = pretty / f"{slug}.kicad_mod"
    # Skip DRC here: the CLI's main build (or whatever upstream caller) has
    # already validated this extraction. Running DRC twice per generate
    # call would double the ~1 s wall cost for no new signal.
    build_res = build_footprint_from_extraction(
        extraction, mod_path, run_kicad_drc=False,
    )
    if not build_res.ok:
        return {
            "ok": False, "error": build_res.error,
            "family_canonical": build_res.family_canonical,
            "out_dir": str(out_dir),
        }

    errors: list[str] = []
    svg_path: Optional[Path] = out_dir / "extraction.svg"
    png_path: Optional[Path] = out_dir / "datasheet_page.png"

    try:
        render_footprint_to_svg(build_res.path, svg_path)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"svg: {exc}")
        svg_path = None

    try:
        page = extraction.source_page or 1
        _render_pdf_page_to_png(Path(pdf_path), page, png_path)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"png: {exc}")
        png_path = None

    html_path = out_dir / "review.html"
    notes_html = ""
    if extraction.notes:
        notes_html = (
            f'<div class="notes"><strong>Notes:</strong> '
            f"{html.escape(extraction.notes)}</div>"
        )
    if errors:
        notes_html += (
            '<div class="notes"><strong>Render warnings:</strong> '
            + html.escape("; ".join(errors))
            + "</div>"
        )

    html_path.write_text(_HTML_TEMPLATE.format(
        part=html.escape(extraction.part_number),
        family=html.escape(extraction.package_family),
        page=extraction.source_page or 1,
        confidence=html.escape(extraction.overall_confidence),
        svg_rel=svg_path.name if svg_path else "",
        png_rel=png_path.name if png_path else "",
        rows=_dims_rows(extraction),
        notes_html=notes_html,
    ))

    return {
        "ok": True,
        "html": str(html_path),
        "svg": str(svg_path) if svg_path else None,
        "png": str(png_path) if png_path else None,
        "kicad_mod": str(build_res.path),
        "family_canonical": build_res.family_canonical,
        "errors": errors,
    }


__all__ = [
    "BuildResult", "build_footprint_from_extraction",
    "render_footprint_to_svg", "render_review_sheet",
]

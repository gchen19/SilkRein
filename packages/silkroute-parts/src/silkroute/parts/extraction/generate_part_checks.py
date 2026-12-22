"""Compliance verdict and datasheet-fidelity diff (SR-86), the verdict on a finished part
(:func:`verify_part`, #575).

Split out of :mod:`generate_part` (SR-1788); re-exported there.
"""
from __future__ import annotations

import collections
from pathlib import Path
from typing import Optional

from silkroute.core.unrun_check import TOOL_FAILURES, unrun
from silkroute.parts.extraction import part_verification
from silkroute.parts.extraction.generate_part_result import (
    GeneratePartResult,
)
from silkroute.parts.extraction.models import FootprintExtraction
from silkroute.parts.footprints.mpn_match import EXACT, PROVEN

# --- compliance verdict (issue SR-86) -----------------------------------------

# Validator issue kinds that count as a compliance failure. Errors (pad
# overlaps, missing copper, a land under the mask) always count; these warning
# kinds — the graphics-fidelity pair plus the mask/paste expansion pair
# (issue SR-86 stretch) — are exactly what the compliance verdict exists to
# surface.
_COMPLIANCE_VALIDATOR_KINDS = {
    "courtyard_missing", "silk_over_pad", "silk_over_hole",
    "mask_expansion_excessive", "paste_expansion_positive",
}


def build_footprint_compliance(
    mod_path: Path | str, *, include_drc: bool = True,
) -> dict:
    """Aggregate the graphics-aware structural validator and (optionally)
    kicad-cli DRC hard violations into one typed compliance verdict.

    Returns ``{"ok": bool, "checks": [...], "drc": {...}}``. A check is
    ``{"check", "severity", "ok": False, "source", "detail", [pad_a, pad_b]}``.
    ``ok`` is True iff no failing check was found. Never raises — a parse
    failure degrades to a single ``compliance_error`` check rather than
    propagating.

    ``drc`` says whether KiCad's DRC graded the footprint: ``{"checked": True}``
    or ``{"checked": False, "reason": …}``. No kicad-cli leaves ``ok`` to the
    validator; a footprint KiCad could not grade fails with ``drc_error`` (#575).

    ``include_drc`` runs ``kicad-cli pcb drc`` (~1 s, KiCad's authoritative
    engine); disable for a fast, hermetic validator-only verdict.
    """
    from silkroute.parts.footprints import validate_footprint

    checks: list[dict] = []

    try:
        report = validate_footprint(
            mod_path, include_graphics_checks=True,
            include_mask_paste_checks=True,
        )
    except Exception as exc:  # noqa: BLE001 — compliance is best-effort
        return {
            "ok": False,
            "checks": [{
                "check": "compliance_error", "severity": "error", "ok": False,
                "source": "validator", "detail": f"validator raised: {exc}",
            }],
        }

    if report.parse_error:
        checks.append({
            "check": "unparseable", "severity": "error", "ok": False,
            "source": "validator", "detail": report.parse_error,
        })

    for issue in report.issues:
        if issue.severity == "error" or issue.kind in _COMPLIANCE_VALIDATOR_KINDS:
            entry = {
                "check": issue.kind, "severity": issue.severity, "ok": False,
                "source": "validator", "detail": issue.description,
            }
            if issue.pad_a is not None:
                entry["pad_a"] = issue.pad_a
            if issue.pad_b is not None:
                entry["pad_b"] = issue.pad_b
            checks.append(entry)

    drc = {"checked": False, "reason": "not asked for"}
    if include_drc:
        drc, found = _drc_checks(mod_path)
        checks += found
    return {"ok": not checks, "checks": checks, "drc": drc}


def _drc_checks(mod_path: Path | str) -> tuple[dict, list[dict]]:
    """``(record, failing checks)`` of KiCad's DRC; one check per rule broken."""
    from silkroute.parts.footprints import run_drc

    try:
        drc = run_drc(mod_path)
    except FileNotFoundError as exc:            # no kicad-cli on this machine
        return {"checked": False, "reason": f"kicad-cli is not available: {exc}"}, []
    except Exception as exc:  # noqa: BLE001 — a broken check is reported, not raised
        rec = unrun(exc, expected=TOOL_FAILURES, what="footprint DRC")
        return rec, [_drc_error(rec["reason"])]
    if not drc.checked:
        rec = {"checked": False, "reason": drc.error or "no reason given"}
        if drc.check_error:
            rec["check_error"] = drc.check_error
        return rec, [_drc_error(rec["reason"])]
    rules: dict[str, list[str]] = collections.defaultdict(list)
    for v in drc.hard_violations():
        rules[v.kind].append(v.description)
    return {"checked": True}, [{
        "check": kind, "severity": "error", "ok": False, "source": "drc",
        "detail": said[0] + (f" (and {len(said) - 1} more)" if len(said) > 1 else ""),
        "count": len(said),
    } for kind, said in rules.items()]


def _drc_error(reason: str) -> dict:
    return {"check": "drc_error", "severity": "error", "ok": False,
            "source": "drc", "detail": f"KiCad's DRC did not grade it: {reason}"}


def _attach_compliance(
    result: GeneratePartResult, *, include_drc: bool = True,
) -> None:
    """Populate ``result.compliance`` for the emitted footprint. Best-effort;
    never flips ``ok`` or raises. Failing checks are also flattened into
    ``result.warnings`` so warning-only consumers still see them."""
    if result.kicad_mod_path is None or not Path(result.kicad_mod_path).is_file():
        return
    try:
        block = build_footprint_compliance(
            result.kicad_mod_path, include_drc=include_drc,
        )
    except Exception as exc:  # noqa: BLE001 — defensive; builder shouldn't raise
        result.compliance = {"status": "error", "detail": str(exc)}
        return
    result.compliance = block
    if include_drc and not block["drc"]["checked"] and block["ok"]:
        result.warnings.append(
            f"compliance: KiCad's DRC did not run: {block['drc']['reason']}")
    if not block["ok"]:
        for c in block["checks"]:
            result.warnings.append(
                f"compliance-{c['source'].upper()} ({c['check']}): {c['detail']}"
            )


# --- datasheet-fidelity diff (issue SR-86) ------------------------------------


def _fetch_reference(
    source: str, part_number: str, ref_dir: Path, manufacturer: str | None,
) -> tuple[Path | None, str]:
    """``(path, how the number matched)``, or ``(None, why not)``."""
    from silkroute.parts.footprints import FootprintQuery, LCSCBackend
    from silkroute.parts.footprints.kicad_builtin import KicadBuiltinBackend

    backend = KicadBuiltinBackend() if source == "kicad_builtin" else LCSCBackend(use_cache=True)
    avail, why = backend.available()
    if not avail:
        return None, str(why)
    art = backend.fetch(FootprintQuery(part_number=part_number, manufacturer=manufacturer),
                        ref_dir)
    if not (art.ok and art.kicad_mod_path and Path(art.kicad_mod_path).is_file()):
        return None, art.reason or "no footprint"
    meta = art.raw_metadata or {}
    # A backend that does not say how it matched is taken at its word.
    match = meta.get("match_quality", EXACT)
    if match not in PROVEN or meta.get("keyword"):
        return None, "only a part with a similar number"
    return Path(art.kicad_mod_path), match


def _resolve_reference_footprint(
    part_number: str,
    ref_dir: Path,
    *,
    manufacturer: Optional[str],
    fidelity_reference: dict,
) -> tuple[Optional[Path], Optional[str], list[str], Optional[str]]:
    """Find a trusted vendor ``.kicad_mod`` to diff a generated footprint
    against. Tries the free/local KiCad stock libraries first, then LCSC
    (network). Returns ``(path, source, tried, match)`` — ``path`` is None when
    no tier produced a footprint; ``tried`` collects per-tier miss reasons;
    ``match`` is how the part number matched (:mod:`..footprints.mpn_match`).

    A tier's hit counts only when it names this order code (#576): the footprint
    of a sibling part would contradict a good one.
    """
    tried: list[str] = []
    for source in ("kicad_builtin", "lcsc"):
        if not fidelity_reference.get(source):
            continue
        try:
            path, said = _fetch_reference(source, part_number, ref_dir, manufacturer)
        except Exception as exc:  # noqa: BLE001 — reference lookup is best-effort
            path, said = None, str(exc)
        if path is not None:
            return path, source, tried, said
        tried.append(f"{source}: {said}")
    return None, None, tried, None


def _attach_fidelity(
    result: GeneratePartResult,
    out_root: Path,
    *,
    manufacturer: Optional[str],
    fidelity_reference: dict,
) -> None:
    """Populate ``result.fidelity`` for an extraction-built footprint.

    Resolves a vendor reference (kicad_builtin / LCSC per
    ``fidelity_reference`` gates), runs
    :func:`kicad_mcp.footprints.diff.diff_footprint`, and attaches the
    structured verdict. ``{"status": "no_reference"}`` when nothing to diff
    against — the hook the confidence/abstain session (SR-86 session 4) builds
    on. A mismatch also lands a loud line in ``result.warnings`` so agents
    that only read warnings still see it. Never raises.
    """
    if result.kicad_mod_path is None or not Path(result.kicad_mod_path).is_file():
        return
    try:
        ref_path, source, tried, *match = _resolve_reference_footprint(
            result.part_number,
            out_root / "_fidelity_reference",
            manufacturer=manufacturer,
            fidelity_reference=fidelity_reference,
        )
        if ref_path is None:
            result.fidelity = {
                "status": "no_reference",
                "detail": "; ".join(tried) or "no reference tiers enabled",
            }
            return

        from silkroute.parts.footprints.diff import diff_footprint

        diff = diff_footprint(result.kicad_mod_path, ref_path)
        block = diff.to_dict()
        block["status"] = "diffed"
        block["reference_source"] = source
        block["reference_path"] = str(ref_path)
        block["reference_match"] = match[0] if match else None
        result.fidelity = block
        if diff.fidelity == "mismatch":
            result.warnings.append(
                f"fidelity-MISMATCH vs {source} reference {ref_path.name}: "
                + "; ".join(diff.summary_lines()[:3])
            )
    except Exception as exc:  # noqa: BLE001 — fidelity is best-effort
        result.fidelity = {"status": "error", "detail": str(exc)}


# --- the verdict on the finished part (#575) -----------------------------------


def verify_part(
    result: GeneratePartResult,
    extraction: FootprintExtraction | None,
    out_root: Path,
    *,
    manufacturer: str | None,
    fidelity_reference: dict,
    trusted_source: bool = False,
) -> None:
    """Fill ``result.fidelity``, ``.compliance`` and ``.verification``.

    ``verification`` is ``{"status": "confirmed" | "unconfirmed" | "contradicted",
    "reasons": [...], "reference": {...} | None}``: see
    :mod:`.part_verification`. ``contradicted`` sets ``ok`` False and ``error``;
    the files stay on disk to be looked at.

    ``extraction`` is None for a part taken from a database. ``fidelity`` and
    ``compliance`` are kept when a caller has already set them.
    ``fidelity_reference`` gates the sources (``kicad_builtin``, ``lcsc``), the
    package lookup included. ``trusted_source``: the files are KiCad's own.
    Never raises.
    """
    if result.fidelity is None:
        _attach_fidelity(result, out_root, manufacturer=manufacturer,
                         fidelity_reference=fidelity_reference)
    if result.compliance is None:
        _attach_compliance(result)
    part_verification.verify(
        result, extraction, package_lookup=bool(fidelity_reference.get("kicad_builtin")),
        trusted_source=trusted_source)

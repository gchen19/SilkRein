"""The database sources of :func:`generate_part`: KiCad stock, Ultra Librarian,
CERN, LCSC and DigiKey.

Each ``_try_*`` fetches, repairs, validates and verifies; none registers the
part or attaches a 3D model, because the cascade may still turn it down (#576).
:func:`finish_part` does that for the one it takes.

Split out of :mod:`generate_part` (SR-1788); re-exported there.
"""
from __future__ import annotations

import dataclasses
import re
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from silkrein.core.unrun_check import mark
from silkrein.parts.extraction import generate_part_checks
from silkrein.parts.extraction.generate_part_register import register_result
from silkrein.parts.extraction.generate_part_result import GeneratePartResult
from silkrein.parts.extraction.generate_part_threed import (
    _attach_3d_to_result,
)
from silkrein.parts.extraction.turned_part import verify_in_any_turn
from silkrein.parts.footprints.mpn_match import norm as _ul_norm_token
from silkrein.parts.footprints.mpn_match import same_order_code
from silkrein.parts.footprints.owned import editing, place_copy


@dataclass(frozen=True)
class PartRequest:
    """What :func:`generate_part` was asked for, as every source reads it."""
    part_number: str
    out_root: Path
    manufacturer: str | None = None
    library_dir: Path | None = None
    namespace: str = "kicad_mcp_generated"
    attach_3d: bool = True
    fidelity_reference: dict = field(default_factory=dict)
    t0: float = field(default_factory=time.monotonic)

    def result(self, source: str) -> GeneratePartResult:
        return GeneratePartResult(ok=False, part_number=self.part_number, source=source)

    def fail(self, res: GeneratePartResult, why: str) -> GeneratePartResult:
        res.ok = False
        res.error = why
        res.wall_seconds = time.monotonic() - self.t0
        return res


@dataclass
class Adopted:
    """A part from a database, and what :func:`finish_part` needs to keep it."""
    result: GeneratePartResult
    artifact: Any = None                 # the backend's FootprintArtifact
    flaw: str | None = None              # why something better is worth looking for
    library_roots: list[Path] | None = None
    description: str | None = None


# --- internals -------------------------------------------------------------


def _validate_fetched_footprint(
    res: GeneratePartResult, art: FootprintArtifact,  # noqa: F821
) -> str | None:
    """Run :func:`validate_footprint` on a fetched .kicad_mod and surface any
    issues in ``res.warnings``. Returns the first error, or why the file does not
    parse: the cascade then looks for a sound part first.

    No-op when ``art.kicad_mod_path`` is unset (e.g. symbol-only artifacts).
    """
    if art.kicad_mod_path is None:
        return None
    mod_path = Path(art.kicad_mod_path)
    if not mod_path.is_file():
        res.warnings.append(
            f"validator: .kicad_mod path {mod_path} doesn't exist on disk; "
            f"skipping structural validation"
        )
        return None

    from silkrein.parts.footprints import validate_footprint
    try:
        report = validate_footprint(mod_path)
    except Exception as exc:  # noqa: BLE001 — best-effort
        res.warnings.append(f"validator failed unexpectedly: {exc}")
        # SR-3371: validate_footprint never raises on a malformed file (that is
        # its ``parse_error``), so anything that gets here is a defect in it.
        res.warnings += mark({}, exc, what="fetched-footprint validator")
        return None

    if report.parse_error:
        res.warnings.append(
            f"validator: .kicad_mod failed to parse — {report.parse_error}"
        )
        return f"its footprint does not parse: {report.parse_error}"

    # Surface every issue as a separate warning line so the agent can see
    # what's wrong without having to print the whole report. Errors get a
    # louder prefix.
    for issue in report.issues:
        prefix = (
            "validator-ERROR" if issue.severity == "error"
            else f"validator-{issue.severity}"
        )
        res.warnings.append(f"{prefix} ({issue.kind}): {issue.description}")
    return next((f"its footprint has structural errors: {issue.description}"
                 for issue in report.issues if issue.severity == "error"), None)


def _take(
    req: PartRequest, res: GeneratePartResult, art: Any, *,
    vendor: str, trusted: bool = False, headline: str,
) -> str | None:
    """Turn a successful fetch into ``res``: files checked, repaired and verified.
    Returns what is wrong with a part that is usable only for want of a better.

    ``trusted`` is KiCad's own library: its symbol keeps its types and its link,
    and it is itself the reference.
    """
    for what, path in (("footprint", art.kicad_mod_path), ("symbol", art.symbol_path)):
        if path is not None and not Path(path).is_file():
            req.fail(res, f"{vendor} named a {what} file that is not on disk: {path}")
            return None
    res.ok = True
    res.kicad_mod_path = art.kicad_mod_path
    res.kicad_sym_path = art.symbol_path
    # Vendor CAD *is* the fidelity reference — nothing generated to diff.
    res.fidelity = {"status": "reference_is_source", "reference_source": res.source}
    res.warnings.append(headline)

    from silkrein.parts.footprints.adopted import (
        is_bundle_original,
        settle_adopted,
        settle_adopted_symbol,
    )
    sym = art.symbol_path
    with editing(art.kicad_mod_path, sym):
        res.warnings.extend(settle_adopted(art, attach_3d=trusted or req.attach_3d))
        if sym is not None and not trusted and not is_bundle_original(
                Path(sym), art.raw_metadata):
            link = (f"{req.namespace}:{Path(art.kicad_mod_path).stem}"
                    if art.kicad_mod_path else None)
            res.warnings.extend(settle_adopted_symbol(Path(sym), link))
    flaw = _validate_fetched_footprint(res, art)
    verify_in_any_turn(res, lambda r: generate_part_checks.verify_part(
        r, None, req.out_root, manufacturer=req.manufacturer,
        # LCSC is no witness for a part that came from LCSC, and a part from a
        # database does not justify a network call to check it.
        fidelity_reference={**req.fidelity_reference, "lcsc": False},
        trusted_source=trusted))
    res.wall_seconds = time.monotonic() - req.t0
    missing = [what for what, path in (
        ("footprint", art.kicad_mod_path), ("symbol", art.symbol_path)) if path is None]
    return f"it has no {' and no '.join(missing)}" if missing else flaw


def finish_part(req: PartRequest, part: Adopted) -> GeneratePartResult:
    """Register the part and attach its 3D model: the cascade takes this one."""
    res, art = part.result, part.artifact
    meta = art.raw_metadata or {}
    if req.library_dir is not None:
        try:
            register_result(
                res, req.library_dir, namespace=req.namespace,
                manufacturer=req.manufacturer or meta.get("matched_brand")
                or meta.get("matched_manufacturer"),
                description=part.description, meta=meta,
                library_roots=part.library_roots)
        except Exception as exc:  # noqa: BLE001 — registration is best-effort
            res.warnings.append(f"library registration failed: {exc}")
    # KiCad's stock footprints already carry their own (model ...) reference.
    if req.attach_3d and part.library_roots is None:
        try:
            _attach_3d_to_result(
                res,
                out_root=req.out_root,
                library_dir=req.library_dir,
                footprint_lib_namespace=req.namespace,
                extraction=None,
                artifact_step_path=getattr(art, "step_path", None),
                bundle_meta=meta if res.source == "ultralibrarian" else None,
            )
        except Exception as exc:  # noqa: BLE001
            res.warnings.append(f"3d: orchestrator failed: {exc}")
    res.wall_seconds = time.monotonic() - req.t0
    return res


def _fetch(
    req: PartRequest, res: GeneratePartResult, vendor: str,
    make_backend: Callable[[], Any], extra: dict | None = None, *, places: bool = False,
) -> tuple[Any, Any]:
    """``(backend, artifact)``; the artifact is None when ``res`` holds the reason.

    A backend that ``places`` its files itself keeps what is not ours. Any other works in
    a directory of its own, and its files are then put in ``req.out_root`` (#59)."""
    from silkrein.parts.footprints import FootprintQuery

    try:
        backend = make_backend()
    except ImportError as exc:
        req.fail(res, f"{vendor} backend unavailable: {exc}")
        return None, None
    # A local bundle needs neither network nor key, which available() asks about.
    available, why = (True, "") if extra else backend.available()
    if not available:
        req.fail(res, f"{vendor} backend not usable: {why}")
        return backend, None
    query = FootprintQuery(
        part_number=req.part_number, manufacturer=req.manufacturer, extra=extra or {})
    if places:
        art = backend.fetch(query, req.out_root)
    else:
        with tempfile.TemporaryDirectory(prefix="silkrein_part_") as tmp:
            art = _bring_out(req, backend.fetch(query, Path(tmp)), Path(tmp))
    if not art.ok:
        req.fail(res, f"{vendor} fetch failed: {art.reason}")
        return backend, None
    return backend, art


def _bring_out(req: PartRequest, art: Any, work: Path) -> Any:
    """``art`` with every file the backend left in ``work`` copied to ``req.out_root``, or
    beside a file there that is not ours. The models come first: a footprint names
    its model by path, and that path has to be the new one."""
    last = (".kicad_mod", ".kicad_sym")
    files = sorted((p for p in work.rglob("*") if p.is_file()),
                   key=lambda p: (p.suffix in last, str(p)))
    notes: list[str] = []
    went: dict[str, str] = {}
    for src in files:
        dst = req.out_root / src.relative_to(work)
        if src.suffix in last:
            data = src.read_bytes()
            for old, new in {**went, str(work): str(req.out_root)}.items():
                data = data.replace(old.encode(), new.encode())
            src.write_bytes(data)
        went[str(src)] = str(place_copy(
            src, dst, part=req.part_number, manufacturer=req.manufacturer, notes=notes,
            reuse=src.suffix not in last))

    def now(path: Any) -> Path | None:
        return Path(went.get(str(path), str(path))) if path is not None else None

    reason = art.reason
    for old, new in went.items():
        reason = reason.replace(old, new) if reason else reason
    meta = dict(art.raw_metadata or {})
    if notes:
        meta["warnings"] = [*(meta.get("warnings") or []), *notes]
    return dataclasses.replace(
        art, kicad_mod_path=now(art.kicad_mod_path), symbol_path=now(art.symbol_path),
        step_path=now(art.step_path), raw_metadata=meta, reason=reason)


def _try_lcsc(req: PartRequest) -> Adopted:
    """LCSC / EasyEDA by exact part number. ``ok`` says whether it may be used;
    the backend is imported only here, so ``easyeda2kicad`` stays optional."""
    from silkrein.parts import footprints

    res = req.result("lcsc")
    _, art = _fetch(req, res, "LCSC", lambda: footprints.LCSCBackend(use_cache=True))
    if art is None:
        return Adopted(res)
    meta = art.raw_metadata or {}
    res.family_canonical = meta.get("matched_package") or None
    known = (f"matched={meta.get('matched_model') or meta['matched_name']!r}"
             if meta.get("matched_name") else "(direct lookup)")
    flaw = _take(
        req, res, art, vendor="LCSC",
        headline=(
            f"LCSC ID={meta.get('lcsc_id')!r} {known}: symbol and footprint are "
            f"EasyEDA community drawings, not the manufacturer's; compare them with "
            f"the datasheet, or pass allow_lcsc_fallback=False to build the part "
            f"from its datasheet instead"))
    return Adopted(res, art, flaw,
                   description=meta.get("matched_name") or meta.get("title"))


def _try_cern(req: PartRequest, *, cern_part: str | None = None, offline: bool = False) -> Adopted:
    """CERN's KiCad libraries (#827), by order code, or the entry ``cern_part``.
    ``offline`` uses what an earlier call downloaded and nothing else."""
    from silkrein.parts.footprints.cern import CernBackend

    res = req.result("cern")
    _, art = _fetch(req, res, "CERN", lambda: CernBackend(offline=offline),
                    extra={"cern_part": cern_part} if cern_part else None)
    if art is None:
        return Adopted(res)
    meta = art.raw_metadata or {}
    flaw = _take(
        req, res, art, vendor="CERN",
        headline=(f"CERN KiCad library entry {meta['cern_part']!r} (footprint "
                  f"{meta['footprint_id']!r}), licence {meta['license']}: compare its "
                  f"exposed pad and pin types with the datasheet"))
    if flaw is not None and res.ok:
        req.fail(res, f"CERN's part cannot be used: {flaw}")
    return Adopted(res, art, flaw, description=meta.get("matched_description") or None)


def _try_digikey(req: PartRequest) -> Adopted:
    """DigiKey's Ultra Librarian link (opt-in, see :func:`generate_part`)."""
    from silkrein.parts import footprints

    res = req.result("digikey")
    _, art = _fetch(req, res, "DigiKey", footprints.DigiKeyBackend)
    if art is None:
        return Adopted(res)
    meta = art.raw_metadata or {}
    flaw = _take(
        req, res, art, vendor="DigiKey",
        headline=(f"DigiKey PN={meta.get('digikey_pn')!r} "
                  f"matched={meta.get('matched_mpn')!r} via {meta.get('source')!r}"))
    return Adopted(res, art, flaw,
                   description=meta.get("matched_description") or meta.get("cad_title"))


# Words an export folder carries besides the part number.
_UL_WORDS = re.compile(
    r"^(?:ul|ultra[-_ ]?librarian|kicad(?:v?\d+)?)[-_ ]+"
    r"|[-_ ]+(?:ul|ultra[-_ ]?librarian|kicad(?:v?\d+)?|export|bundle)$"
    r"|\s*\(\d+\)$", re.IGNORECASE)


def _ul_entries(ul_dir: Path) -> list[tuple[str, Path]]:
    """``(part number in the name, path)`` of every bundle in ``ul_dir``."""
    out = []
    for entry in sorted(ul_dir.iterdir()) if ul_dir.is_dir() else []:
        is_zip = entry.is_file() and entry.suffix.lower() == ".zip"
        if not (entry.is_dir() or is_zip):
            continue
        name, before = entry.name[:-4] if is_zip else entry.name, None
        while name != before:
            before, name = name, _UL_WORDS.sub("", name)
        out.append((name, entry))
    return out


def _find_ul_bundle_in_dir(ul_dir: Path, part_number: str) -> Path | None:
    """The UL bundle (sub-dir or ``.zip``) in ``ul_dir`` for ``part_number``.

    The name, without wrappers such as ``ul_`` or ``-ultralibrarian``, has to be
    the part number, packing codes aside (#576): ``LM358`` used to take
    ``LM3580`` or ``LM358PWR``. The equal name wins over one with a reel code.
    """
    hits = [(m.quality != "exact", len(name), str(path), path)
            for name, path in _ul_entries(ul_dir)
            if (m := same_order_code(name, part_number)) is not None]
    return min(hits)[-1] if hits else None


def _near_ul_bundles(ul_dir: Path, part_number: str) -> list[str]:
    """Bundles whose name merely contains the number, for the reason."""
    want = _ul_norm_token(part_number)
    return [path.name for name, path in _ul_entries(ul_dir)
            if want and want in _ul_norm_token(name)][:5]


def _try_ultralibrarian(req: PartRequest, bundle: Path) -> Adopted:
    """Adopt a hand-exported Ultra Librarian bundle (dir or ``.zip``). No
    network, no key."""
    from silkrein.parts.footprints.ultralibrarian import UltraLibrarianBackend

    res = req.result("ultralibrarian")
    _, art = _fetch(req, res, "Ultra Librarian bundle", UltraLibrarianBackend,
                    extra={"ul_bundle": str(bundle)}, places=True)
    if art is None:
        return Adopted(res)
    meta = art.raw_metadata or {}
    flaw = _take(
        req, res, art, vendor="Ultra Librarian",
        headline=(f"Ultra Librarian bundle adopted from {meta.get('ul_bundle')!r} "
                  f"(footprint member {meta.get('member_kicad_mod')!r})"))
    if art.symbol_path is None:
        res.warnings.append(
            "UL bundle had no .kicad_sym — footprint-only part (export the "
            "symbol from Ultra Librarian too if you need the schematic symbol)"
        )
    return Adopted(res, art, flaw,
                   description="Ultra Librarian bundle (local adoption)")


def _try_kicad_builtin(req: PartRequest) -> Adopted:
    """KiCad's stock libraries. Free, local, no API cost.

    ``ok`` **only** for a complete part whose package the number proves. A
    generic or family match is not ok; its reason names the stock candidates.
    """
    from silkrein.parts.footprints.kicad_builtin import KicadBuiltinBackend

    res = req.result("kicad_builtin")
    backend, art = _fetch(req, res, "KiCad built-in", KicadBuiltinBackend, places=True)
    if art is None:
        return Adopted(res)
    meta = art.raw_metadata or {}
    if art.kicad_mod_path is None:
        req.fail(res, (
            f"KiCad stock has symbol {meta.get('lib_id')!r} but no "
            f"paired footprint ({art.reason}); falling through for a footprint"))
        return Adopted(res)
    flaw = _take(
        req, res, art, vendor="KiCad", trusted=True,
        headline=(f"KiCad stock library hit: {meta.get('lib_id')!r} "
                  f"(footprint {meta.get('footprint_id')!r}) — free, no API cost"))
    return Adopted(res, art, flaw, library_roots=backend.library_roots(),
                   description=f"KiCad stock library part {meta.get('lib_id')}")

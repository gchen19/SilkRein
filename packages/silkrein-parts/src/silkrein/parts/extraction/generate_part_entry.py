"""``generate_part`` — the entry point: which source is asked when, and what
happens to one that fails.

Split out of :mod:`generate_part` (SR-1788); re-exported there.
"""
from __future__ import annotations

import dataclasses
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from pydantic import ValidationError
from silkrein.parts import datasheets
from silkrein.parts.corpus.phase_10b import corpus_root as default_corpus_root
from silkrein.parts.extraction.generate_part_build import (
    _build_outputs,
    _extract_and_build,
    _find_corpus_pdf,
)
from silkrein.parts.extraction.generate_part_result import (
    GeneratePartResult,
    _slugify_part_number,
    infer_manufacturer,
)
from silkrein.parts.extraction.generate_part_sources import (
    Adopted,
    PartRequest,
    _find_ul_bundle_in_dir,
    _near_ul_bundles,
    _try_cern,
    _try_digikey,
    _try_kicad_builtin,
    _try_lcsc,
    _try_ultralibrarian,
    finish_part,
)
from silkrein.parts.extraction.models import FootprintExtraction
from silkrein.parts.extraction.part_checkpoint import find_checkpoints

# The labels are names, not an order: the numbers are older than the order in
# :func:`generate_part`, and callers search warnings and errors for them.
_KICAD = "tier-1.5 (KiCad stock)"
_CHECKPOINT = "tier-1 (checkpoint)"
_UL = "tier-3.5 (Ultra Librarian)"
_CERN = "tier-3.7 (CERN)"
_LCSC = "tier-4 (LCSC)"
_LOCAL = "tier-2 (local PDF)"
_FETCH = "tier-3 (fetch+extract)"
_DIGIKEY = "tier-5 (DigiKey)"

_TOKENS = ("input_tokens", "output_tokens", "cache_read_tokens",
           "cache_creation_tokens", "estimated_cost_usd")


@dataclass
class _Cascade:
    """What the sources asked so far said, and what they cost."""
    req: PartRequest
    said: list[tuple[str, str, bool]] = field(default_factory=list)
    spent: dict[str, float] = field(default_factory=lambda: dict.fromkeys(_TOKENS, 0))
    refused: GeneratePartResult | None = None   # the last contradicted part
    pdf_path: Path | None = None

    def skip(self, tier: str, why: str) -> None:
        """``tier`` was not asked; only a failure of everything mentions it."""
        self.said.append((tier, why, False))

    def miss(self, tier: str, why: str | None) -> None:
        self.said.append((tier, why or "failed without a reason", True))

    def lost(self, tier: str, res: GeneratePartResult) -> None:
        """``tier`` produced ``res`` and it cannot be used."""
        self.miss(tier, res.error)
        for key in _TOKENS:
            self.spent[key] += getattr(res, key)
        if (res.verification or {}).get("status") == "contradicted":
            self.refused = res

    def take(self, res: GeneratePartResult) -> GeneratePartResult:
        """``res`` is the answer: add what was tried and spent before it."""
        for key in _TOKENS:
            setattr(res, key, getattr(res, key) + self.spent[key])
        res.warnings.extend(
            f"{tier} gave no part: {why}" for tier, why, tried in self.said if tried)
        res.wall_seconds = time.monotonic() - self.req.t0
        return res

    def fail(self) -> GeneratePartResult:
        """Nothing worked. A contradicted part's files and verdict are kept in
        the result, for a person to look at."""
        base = self.refused or GeneratePartResult(ok=False, part_number=self.req.part_number)
        reasons = "\n".join(f"  {tier}: {why}" for tier, why, _tried in self.said)
        return dataclasses.replace(
            base, ok=False, pdf_path=base.pdf_path or self.pdf_path,
            error=f"all enabled resolution tiers failed for "
                  f"{self.req.part_number!r}:\n{reasons}",
            wall_seconds=time.monotonic() - self.req.t0, **self.spent)

    def adopt(self, tier: str, part: Adopted) -> GeneratePartResult | None:
        """Finish a database part, or record why it is not one."""
        if part.result.ok:
            return self.take(finish_part(self.req, part))
        self.lost(tier, part.result)
        return None


# --- main entry point ------------------------------------------------------


def generate_part(
    part_number: str,
    *,
    manufacturer: Optional[str] = None,
    out_dir: Optional[Path | str] = None,
    corpus_root: Optional[Path | str] = None,
    allow_fetch: bool = True,
    allow_extract: bool = True,
    allow_lcsc_fallback: bool = True,
    allow_digikey_fallback: bool = False,
    allow_pinout_pass: bool = True,
    save_checkpoint: bool = True,
    footprint_lib_namespace: str = "kicad_mcp_generated",
    library_dir: Optional[Path | str] = None,
    attach_3d: bool = True,
    ul_bundle: Optional[Path | str] = None,
    ul_dir: Optional[Path | str] = None,
    allow_kicad_lib: bool = True,
    banking: str = "auto",
    multi_unit: str = "auto",
    allow_cern: bool = True,
    cern_part: str | None = None,
) -> GeneratePartResult:
    """Generate a complete KiCad part (``.kicad_mod`` + ``.kicad_sym``) from
    just a part number.

    A part somebody else drew and checked comes first; a part built here from a
    datasheet comes after (#576). The sources, in the order they are asked:

      1. **An explicit Ultra Librarian bundle** (``ul_bundle``), or an entry of
         CERN's index (``cern_part``) — the caller chose it for this part, so
         ``allow_cern=False`` does not hold it back.
      2. **KiCad's stock libraries** (``allow_kicad_lib``) — local, free. Taken
         only when the number proves the package: ``NE555DR`` is KiCad's
         ``NE555D`` on a reel. ``NE555PWR`` is a TSSOP-8 and KiCad's ``NE555P``
         a DIP-8, so there the cascade goes on, and the reason names the stock
         candidates with their packages. A generic symbol without a footprint
         (``LM358``) does not end it either.
      3. **A folder of Ultra Librarian exports** (``ul_dir``) — scanned for a
         directory or ``.zip`` named for the part (``ul_BQ25622RYKR/``,
         ``BQ25622RYKR.zip``).
      4. **Checkpoint** — an extraction saved earlier for this number. One whose
         part was contradicted is not used again. One made for another order code,
         whose extraction names this number (``LM358`` inside the one for
         ``LM358DGKR``), has a package nobody asked for: it is never
         ``confirmed``, and the reason names the package.
      5. **CERN's KiCad libraries** (``allow_cern``, #827) — by order code, free,
         no key. A part CERN draws in several ways is not taken: the reason names
         the entries for ``cern_part``. ``allow_fetch=False`` uses only what was
         downloaded before; ``$SILKREIN_CERN_LIB`` names a clone, or is ``off``.
      6. **LCSC / EasyEDA** (``allow_lcsc_fallback``) — only the hit with exactly
         this part number. Community CAD: marked so in ``warnings``. Needs the
         optional ``[lcsc]`` dependency.
      7. **Local PDF** — a ``datasheet.pdf`` in the corpus, extracted and saved
         as a checkpoint (unless ``save_checkpoint=False``).
      8. **Fetch + extract** (``allow_fetch``) — the manufacturer's PDF, resolved
         via :func:`infer_manufacturer` when ``manufacturer`` is omitted and
         saved as ``<out_dir>/<slug>.datasheet.pdf``.
      9. **DigiKey** (``allow_digikey_fallback``, OFF by default) — its "EDA
         Models" link is an interactive Ultra Librarian portal page, not a
         bundle; a live test got 0 usable CAD of 15 parts
         (``design/phase_10b_retrieval_coverage_findings.md``).

    A source that fails, or whose part does not build, is recorded and the next
    one is asked; the reasons end up in ``warnings``, or in ``error`` when none
    works. The tier numbers in those texts are names and older than this order.

    **Every part is verified before it is returned** and before it is registered
    (``GeneratePartResult.verification``): ``confirmed`` against an independent
    reference, ``unconfirmed`` (compare it with the datasheet), or
    ``contradicted``, which is never served: the cascade goes on. An LCSC part
    with structural errors, or without a symbol or footprint, is used only when
    nothing else works.

    Set ``allow_extract=False`` to refuse the extraction step entirely —
    useful for "use only what's cached" workflows where token-spending
    requires explicit opt-in. Set ``allow_fetch=False`` to refuse network
    PDF downloads (LCSC still allowed unless explicitly disabled). To insist on
    a part built from the datasheet, set ``allow_kicad_lib=False``,
    ``allow_cern=False`` and ``allow_lcsc_fallback=False``.

    **Ultra Librarian** has no scriptable download API, so the workflow is: log
    into your UL account, export the part as a KiCad bundle, and point kicad_mcp
    at it. Of a bundle's density variants the nominal one is used.

    **Pinout second pass** (``allow_pinout_pass=True`` default): when the
    extraction has fewer pins than the package, or pins without names, a second
    LLM pass via :func:`extract_pinout_table` reads the pin table. Adds
    ~$0.20-0.50 when it fires; never fires for a checkpoint or database part.

    ``banking`` ("auto" | "on" | "off", SR-87) selects the single-unit symbol
    pin layout: "auto" draws a converter by role at any size (input and control
    left, switch node, output and feedback right, ground bottom) and an op-amp or
    comparator as KiCad's triangles, role-banks other parts from 12 pins (power
    top, ground bottom, control/analog left, ports in contiguous runs), and keeps
    the alternate-L/R layout for the rest; "on" forces banks, "off" the latter.
    The classification report is surfaced on ``GeneratePartResult.banks``
    (None when the legacy layout ran or no symbol was built).

    ``multi_unit`` ("auto" | "on" | "off", SR-87 session 2) selects the banked
    MULTI-UNIT emission for large parts: "auto" splits banks across
    separately-placeable KiCad units (control/analog unit, IO port units,
    dedicated power unit last) at ≥64 pins; "on"/"off" force it either way.
    The unit plan rides in ``GeneratePartResult.banks["units"]``.

    ``out_dir`` defaults to ``./kicad_mcp_generated/<slug>/``. Returns a
    :class:`GeneratePartResult` — ``source`` tells which source it was
    (``"ultralibrarian" | "kicad_builtin" | "checkpoint" | "cern" |
    "lcsc" | "local_pdf" | "fetched_pdf" | "digikey"``). ``estimated_cost_usd`` counts
    every extraction of the call, a failed one too: ~$0.50 for each, 0 without.

    When ``library_dir`` is set, the generated part is ALSO registered with
    the HTTP-library workflow: the symbol is merged into
    ``<library_dir>/<namespace>.kicad_sym`` (one growing library), the
    footprint is copied to ``<library_dir>/<namespace>.pretty/``, and the
    part is added to the catalog at ``<library_dir>/catalog.json``, under its
    part number and with its verification, for
    :class:`~kicad_mcp.library_server.PartsHttpServer` to serve. Defaults
    off.
    """
    slug = _slugify_part_number(part_number)
    corpus = Path(corpus_root) if corpus_root else default_corpus_root()
    out_root = Path(out_dir) if out_dir else Path.cwd() / footprint_lib_namespace / slug
    out_root.mkdir(parents=True, exist_ok=True)
    req = PartRequest(
        part_number=part_number, out_root=out_root, manufacturer=manufacturer,
        library_dir=Path(library_dir) if library_dir else None,
        namespace=footprint_lib_namespace, attach_3d=attach_3d,
        # Which vendor tiers may be consulted for a fidelity *reference*
        # (issue SR-86). kicad_builtin is local + free; LCSC needs the network,
        # so it also gates on allow_fetch.
        fidelity_reference={
            "kicad_builtin": allow_kicad_lib,
            "lcsc": allow_lcsc_fallback and allow_fetch,
        })
    tiers = _Cascade(req)
    build = {
        "footprint_lib_namespace": footprint_lib_namespace,
        "library_dir": req.library_dir, "manufacturer": manufacturer,
        "t0": req.t0, "attach_3d": attach_3d,
        "fidelity_reference": req.fidelity_reference,
        "banking": banking, "multi_unit": multi_unit,
    }

    if ul_bundle:
        done = tiers.adopt(_UL, _try_ultralibrarian(req, Path(ul_bundle)))
        if done:
            return done

    if cern_part and (done := tiers.adopt(
            _CERN, _try_cern(req, cern_part=cern_part, offline=not allow_fetch))):
        return done

    if not allow_kicad_lib:
        tiers.skip(_KICAD, "allow_kicad_lib=False so it was skipped")
    elif done := tiers.adopt(_KICAD, _try_kicad_builtin(req)):
        return done

    if not ul_bundle:
        done = _from_ul_dir(tiers, Path(ul_dir) if ul_dir else None)
        if done:
            return done

    if done := _from_checkpoint(tiers, corpus, slug, build):
        return done

    if cern_part:
        pass        # asked first, above, whatever allow_cern says
    elif not allow_cern:
        tiers.skip(_CERN, "allow_cern=False so it was skipped")
    elif done := tiers.adopt(_CERN, _try_cern(req, offline=not allow_fetch)):
        return done

    spare: Adopted | None = None
    if not allow_lcsc_fallback:
        tiers.skip(_LCSC, "allow_lcsc_fallback=False so tier-4 LCSC was skipped")
    else:
        lcsc = _try_lcsc(req)
        if lcsc.artifact is not None:
            # From here on it is refused or broken: no witness against the datasheet.
            build["fidelity_reference"] = {**req.fidelity_reference, "lcsc": False}
        if not (lcsc.result.ok and lcsc.flaw):
            if done := tiers.adopt(_LCSC, lcsc):
                return done
        else:
            # Structural errors, or half a part: the datasheet comes first, and
            # this only when there is nothing better.
            spare = lcsc
            tiers.miss(_LCSC, f"{lcsc.flaw}; it was kept for when "
                              f"nothing else gives a part")

    if done := _from_datasheet(
            tiers, corpus, slug, allow_fetch=allow_fetch, allow_extract=allow_extract,
            build=lambda res, pdf, label: _extract_and_build(
                res, pdf, out_root, slug, source_label=label, corpus_root=corpus,
                save_checkpoint=save_checkpoint, allow_pinout_pass=allow_pinout_pass,
                **build)):
        return done

    if not allow_digikey_fallback:
        tiers.skip(_DIGIKEY, "allow_digikey_fallback=False so refusing retry")
    elif done := tiers.adopt(_DIGIKEY, _try_digikey(req)):
        return done

    if spare is not None:
        spare.result.warnings.append(
            f"no other source gave a part. This one is from LCSC, and {spare.flaw}: "
            f"do not order boards with it as it is")
        return tiers.take(finish_part(req, spare))
    return tiers.fail()


def _from_ul_dir(tiers: _Cascade, ul_dir: Path | None) -> GeneratePartResult | None:
    """The standing folder of Ultra Librarian exports."""
    if ul_dir is None:
        tiers.skip(_UL, "no ul_bundle/ul_dir provided")
        return None
    mpn = tiers.req.part_number
    bundle = _find_ul_bundle_in_dir(ul_dir, mpn)
    if bundle is None:
        near = _near_ul_bundles(ul_dir, mpn)
        tiers.miss(_UL, f"no UL bundle whose name contains {mpn!r} found in ul_dir={ul_dir}"
                   if not near else
                   f"no UL bundle in ul_dir={ul_dir} is for {mpn!r}; {', '.join(near)} "
                   f"only contains the number — pass it as ul_bundle if it is the part")
        return None
    return tiers.adopt(_UL, _try_ultralibrarian(tiers.req, bundle))


def _from_checkpoint(
    tiers: _Cascade, corpus: Path, slug: str, build: dict,
) -> GeneratePartResult | None:
    """A saved extraction whose part was not refused before. No API cost."""
    mpn = tiers.req.part_number
    for ckpt in find_checkpoints(corpus, mpn):
        name = ckpt.path.name
        if ckpt.contradicted:
            tiers.miss(_CHECKPOINT, f"{name} is not used: the part built from it was "
                                    f"contradicted ({ckpt.contradicted})")
            continue
        if not (ckpt.data.get("ok") and ckpt.data.get("extraction")):
            tiers.miss(_CHECKPOINT, f"{name} holds a failed extraction")
            continue
        try:
            extraction = FootprintExtraction.model_validate(ckpt.data["extraction"])
        except ValidationError as exc:
            tiers.miss(_CHECKPOINT, f"{name} failed schema validation: {exc}")
            continue
        res = tiers.req.result("checkpoint")
        res.checkpoint_path = ckpt.path
        # One made for another order code: its package is that code's, so nothing
        # here can confirm it for this number, and its order table row is no evidence.
        other = ckpt.name_warning(mpn)
        res = _build_outputs(
            res, extraction, tiers.req.out_root, slug,
            review_reasons=[*([other] if other else []),
                            *(ckpt.data.get("review_reasons") or ())],
            variant=None if other else ckpt.data.get("variant"), **build)
        if res.ok:
            return tiers.take(res)
        tiers.lost(_CHECKPOINT, res)
    return None


def _from_datasheet(
    tiers: _Cascade, corpus: Path, slug: str, *, allow_fetch: bool, allow_extract: bool,
    build: Callable[[GeneratePartResult, Path, str], GeneratePartResult],
) -> GeneratePartResult | None:
    """Build the part from its datasheet: the corpus' own PDF, then a fetched one."""
    req, mpn = tiers.req, tiers.req.part_number
    local = _find_corpus_pdf(corpus, mpn)
    if local is not None:
        tiers.pdf_path = local
        if not allow_extract:
            tiers.miss(_LOCAL, f"local PDF found at {local} but allow_extract=False — "
                               f"set it to True to spend API tokens on extraction")
        else:
            res = build(req.result("local_pdf"), local, "local_pdf")
            if res.ok:
                return tiers.take(res)
            tiers.lost(_LOCAL, res)

    pdf = _download(tiers, slug, local, allow_fetch=allow_fetch, allow_extract=allow_extract)
    if pdf is None:
        return None
    res = build(req.result("fetched_pdf"), pdf, "fetched_pdf")
    if res.ok:
        return tiers.take(res)
    tiers.lost(_FETCH, res)
    return None


def _download(
    tiers: _Cascade, slug: str, local: Path | None, *, allow_fetch: bool, allow_extract: bool,
) -> Path | None:
    """The manufacturer's datasheet on disk, or None with the reason recorded."""
    req, mpn = tiers.req, tiers.req.part_number
    have = "no checkpoint or local PDF" if local is None else "no usable checkpoint or local PDF"
    if not (allow_fetch and allow_extract):
        tiers.miss(_FETCH, f"{have} for {mpn!r}; " + (
            "allow_extract=False so refusing to extract a freshly-fetched PDF" if allow_fetch
            else "allow_fetch=False so refusing to download a fresh datasheet"))
        return None
    mfg = req.manufacturer or infer_manufacturer(mpn)
    if not mfg:
        tiers.miss(_FETCH, f"cannot guess manufacturer from part number {mpn!r} for "
                           f"datasheet URL resolution (pass manufacturer= for tier-3 retry)")
        return None
    # Named for the part, so that two parts can share an out_dir (#576).
    dest = req.out_root / f"{slug}.datasheet.pdf"
    fetched = datasheets.fetch_datasheet(mpn, mfg, dest)
    if not fetched.ok:
        tiers.miss(_FETCH, f"datasheet fetch failed for {mpn!r} (mfg={mfg!r}): {fetched.error}")
        return None
    pdf = Path(fetched.path) if fetched.path else dest
    if local is not None and pdf.is_file() and pdf.read_bytes() == local.read_bytes():
        tiers.miss(_FETCH, "the fetched datasheet is the local PDF that failed above; "
                           "not extracted twice")
        return None
    return pdf

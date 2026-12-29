"""Read-only introspection across the generate_part artifact graph.

`describe_part(mpn)` answers "what do we already know about this part?"
without doing any expensive work — no LLM calls, no network. The agent
can use it to decide whether to invoke `generate_part` (and pay the API
tax), to look up which source tier last produced the part, or to audit
what's cached.

Sections returned:

  * ``checkpoint`` — tier-1 extraction cache hit?
  * ``local_pdf`` — tier-2 datasheet on disk?
  * ``generated_output`` — has ``generate_part`` written .kicad_mod /
    .kicad_sym for this slug? Runs :func:`validate_footprint` on the
    .kicad_mod so the agent sees structural issues alongside the
    presence-check.
  * ``library_entry`` — is the part registered in a shared HTTP-library
    catalog?
  * ``next_tier`` — given what's cached, which tier would
    ``generate_part`` hit next, and what would it cost?

Each section is a dict with ``available: bool`` plus tier-specific
fields. When ``available`` is False, the dict carries a ``reason``
string explaining why (file missing, library_dir unset, etc.) so the
agent doesn't have to infer from a bare null.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from silkrein.core.kicad_install import MODEL_DIR_VAR_RE, expand_model_path
from silkrein.parts.corpus.phase_10b import corpus_root as default_corpus_root
from silkrein.parts.extraction.datasheet_pages import checkpoint_source_page
from silkrein.parts.extraction.generate_part import (
    _find_checkpoint,
    _find_corpus_pdf,
    _slugify_part_number,
    infer_manufacturer,
)
from silkrein.parts.extraction.part_checkpoint import find_checkpoints

# --- per-section helpers --------------------------------------------------


def _section_unavailable(reason: str, **extra) -> dict:
    """Boilerplate-free unavailable-section dict."""
    return {"available": False, "reason": reason, **extra}


def _describe_checkpoint(corpus: Path, part_number: str) -> dict:
    """Tier-1 status: is there a cached extraction we can replay for free?"""
    found = next((c for c in find_checkpoints(corpus, part_number) if not c.contradicted), None)
    if found is None:
        return _section_unavailable(
            "no checkpoint file matching this part_number in "
            f"{corpus / 'extraction_checkpoints'}",
        )

    # Surface a few extraction-summary fields so the agent can see whether
    # the cached extraction is useful without re-reading the whole JSON.
    ckpt, data = found.path, found.data
    summary: dict = {}
    try:
        ext = data.get("extraction") or {}
        summary = {
            "package_family": ext.get("package_family"),
            "pin_count": ext.get("pin_count"),
            "has_ball_grid": ext.get("ball_grid") is not None,
            "pins_filled": len(ext.get("pins") or []),
            "overall_confidence": ext.get("overall_confidence"),
            "has_pinout_pass": "pinout_pass" in data,
            "source_page": checkpoint_source_page(data, _find_corpus_pdf(corpus, part_number)),
            "variant": data.get("variant"),
            "review_reasons": data.get("review_reasons") or [],
        }
    except (OSError, AttributeError) as exc:
        summary = {"parse_error": str(exc)}

    return {
        "available": True,
        "made_for_this_number": found.by_request,
        "path": str(ckpt),
        "modified_iso": datetime.fromtimestamp(
            ckpt.stat().st_mtime, tz=timezone.utc,
        ).isoformat(),
        "bytes": ckpt.stat().st_size,
        "extraction_summary": summary,
    }


def _describe_local_pdf(corpus: Path, part_number: str) -> dict:
    """Tier-2 status: has a datasheet been dropped into the corpus?"""
    pdf = _find_corpus_pdf(corpus, part_number)
    if pdf is None:
        return _section_unavailable(
            f"no datasheet.pdf for this part in {corpus} "
            f"(check meta.json files under tier*/)",
        )
    return {
        "available": True,
        "path": str(pdf),
        "bytes": pdf.stat().st_size,
        "modified_iso": datetime.fromtimestamp(
            pdf.stat().st_mtime, tz=timezone.utc,
        ).isoformat(),
    }


def _describe_generated_output(
    out_root: Path, slug: str, footprint_lib_namespace: str,
) -> dict:
    """Did a previous ``generate_part`` write artifacts for this slug?

    Scans the expected output directory layout — both the legacy
    per-part-dir layout AND the shared-library layout — for .kicad_mod /
    .kicad_sym files. Runs the structural validator on any found
    .kicad_mod so callers see issues alongside the presence check.
    """
    part_dir = out_root / slug
    if not part_dir.is_dir():
        return _section_unavailable(
            f"no output directory at {part_dir} — generate_part hasn't run "
            f"for this slug (or used a different out_dir)",
        )

    # The footprint dispatcher emits ``<fp_name>.pretty/<fp_name>.kicad_mod``;
    # the LCSC backend emits ``<lcsc_id>.pretty/<lcsc_id>.kicad_mod``. Either
    # way there's exactly one .pretty/ under the part_dir.
    mod_files = list(part_dir.glob("*.pretty/*.kicad_mod"))
    sym_files = list(part_dir.glob("*.kicad_sym"))

    detail: dict = {
        "available": bool(mod_files or sym_files),
        "out_dir": str(part_dir),
        "kicad_mod_paths": [str(p) for p in mod_files],
        "kicad_sym_paths": [str(p) for p in sym_files],
    }
    if not detail["available"]:
        detail["reason"] = (
            f"output dir exists at {part_dir} but contains no .kicad_mod / "
            f".kicad_sym — earlier generate_part call likely failed mid-way"
        )
        return detail

    # Run the structural validator on the first .kicad_mod we find — agents
    # can grep for `validator_summary.ok: false` to surface broken
    # footprints from earlier sessions.
    if mod_files:
        from silkrein.parts.footprints import validate_footprint
        rep = validate_footprint(mod_files[0])
        detail["validator_summary"] = {
            "ok": rep.ok,
            "pad_count": rep.pad_count,
            "issue_count": len(rep.issues),
            "errors": [
                {"kind": i.kind, "description": i.description}
                for i in rep.errors()
            ],
            "warnings": [
                {"kind": i.kind, "description": i.description}
                for i in rep.warnings()
            ],
        }
        detail["has_3d_model"] = _describe_3d_attachment(mod_files[0], part_dir)
    return detail


def _describe_3d_attachment(kicad_mod_path: Path, part_dir: Path) -> dict:
    """Detect whether ``kicad_mod_path`` has an attached (model …) block
    and where the referenced STEP lives.

    Returns ``{attached, model_ref, step_on_disk, step_path}``:
      - ``attached``: True iff the .kicad_mod contains at least one
        ``(model …)`` block.
      - ``model_ref``: the path string inside the first block (with
        ``${KIPRJMOD}`` etc. unresolved — agent can inspect verbatim).
      - ``step_on_disk``: True iff the referenced STEP resolves to an
        existing file under ``part_dir``. False for env-var paths we
        can't resolve here.
      - ``step_path``: resolved on-disk path when ``step_on_disk`` is True.
    """
    import re

    try:
        text = kicad_mod_path.read_text()
    except OSError:
        return {"attached": False, "reason": "could not read .kicad_mod"}

    m = re.search(r'\(model\s+"([^"]+)"', text)
    if not m:
        return {"attached": False}

    model_ref = m.group(1)
    detail = {"attached": True, "model_ref": model_ref}

    # Resolve ${KIPRJMOD}/... against part_dir; that's the convention
    # generate_part uses for per-slug output. The library form names KiCad's
    # model tree, which is known only when it is installed or a variable is set.
    if model_ref.startswith("${KIPRJMOD}/"):
        rel = model_ref[len("${KIPRJMOD}/"):]
        candidate = part_dir / rel
        if candidate.is_file():
            detail["step_on_disk"] = True
            detail["step_path"] = str(candidate)
            detail["step_size_bytes"] = candidate.stat().st_size
        else:
            detail["step_on_disk"] = False
            detail["reason"] = f"referenced STEP not found at {candidate}"
    elif tree_ref := MODEL_DIR_VAR_RE.match(model_ref):
        candidate = expand_model_path(model_ref, pcb_dir=part_dir)
        if candidate is not None and candidate.is_file():
            detail["step_on_disk"] = True
            detail["step_path"] = str(candidate)
            detail["step_size_bytes"] = candidate.stat().st_size
        else:
            detail["step_on_disk"] = None       # KiCad's tree may be elsewhere
            detail["reason"] = (f"path uses ${{{tree_ref.group(1)}}} — not found in the "
                                "model tree known here; resolution requires env var")
    else:
        # Absolute path
        candidate = Path(model_ref)
        if candidate.is_file():
            detail["step_on_disk"] = True
            detail["step_path"] = str(candidate)
            detail["step_size_bytes"] = candidate.stat().st_size
        else:
            detail["step_on_disk"] = False
            detail["reason"] = f"absolute path {model_ref} not found"

    return detail


def _describe_library_entry(
    library_dir: Optional[Path], part_number: str,
) -> dict:
    """Catalog lookup: is this MPN registered in the shared HTTP library?

    Scans every entry's ``mpn`` field (case-insensitive). The catalog is
    keyed by ``id`` (LCSC PN / DigiKey PN / footprint stem) not by MPN,
    so a linear scan is the right answer for now — catalogs are small
    (10s-100s of entries in practice).
    """
    if library_dir is None:
        return _section_unavailable("library_dir not provided")
    if not library_dir.is_dir():
        return _section_unavailable(
            f"library_dir {library_dir} doesn't exist on disk",
        )

    from silkrein.parts.library_server.catalog import Catalog
    try:
        catalog = Catalog.load(library_dir)
    except Exception as exc:  # noqa: BLE001
        return _section_unavailable(
            f"could not load catalog at {library_dir}: {exc}",
        )

    target = part_number.upper().strip()
    matches = [
        entry for entry in catalog.parts.values()
        if (entry.mpn or "").upper().strip() == target
    ]
    if not matches:
        return _section_unavailable(
            f"no catalog entry with mpn == {part_number!r} "
            f"({len(catalog.parts)} parts in catalog)",
        )

    # Multiple entries possible if the same MPN was registered through
    # different tiers (LCSC then DigiKey, say) — surface all of them.
    return {
        "available": True,
        "library_dir": str(library_dir),
        "entries": [
            {
                "id": e.id,
                "name": e.name,
                "symbol_lib_ref": e.symbol_id_str(),
                "footprint_lib_ref": e.footprint_id_str(),
                "manufacturer": e.manufacturer,
                "source": e.source,
                "added_iso": e.added_iso,
            }
            for e in matches
        ],
    }


def _predict_next_tier(
    checkpoint: dict, local_pdf: dict,
    inferred_manufacturer: Optional[str],
) -> dict:
    """The step ``generate_part`` would take from what is cached, and its cost.

    It asks its sources in this order (#576): KiCad's own libraries, a
    checkpoint, CERN, LCSC with the exact number, a local PDF, a fetched PDF, DigiKey.
    KiCad, CERN and LCSC cost nothing, but whether they have the part is not known
    without asking, so ``asked_first`` names the ones that may answer before
    this step is reached.
    """
    free = ["kicad_builtin", "cern", "lcsc"]
    if checkpoint["available"]:
        return {"tier": "checkpoint", "estimated_cost_usd": 0.0, "asked_first": free[:1]}
    if local_pdf["available"]:
        return {"tier": "local_pdf_extract", "estimated_cost_usd": 0.50, "asked_first": free}
    if inferred_manufacturer:
        return {
            "tier": "fetch_and_extract",
            "estimated_cost_usd": 0.50,
            "would_use_manufacturer": inferred_manufacturer,
            "asked_first": free,
        }
    return {
        "tier": "lcsc_fetch",
        "estimated_cost_usd": 0.0,
        "asked_first": free[:1],
        "note": (
            "no manufacturer prefix recognized, so no datasheet can be fetched: "
            "LCSC (free) is asked, then DigiKey ($0 within OAuth quota)"
        ),
    }


# --- public API ----------------------------------------------------------


def describe_part(
    part_number: str,
    *,
    corpus_root: Optional[Path | str] = None,
    library_dir: Optional[Path | str] = None,
    out_dir: Optional[Path | str] = None,
    footprint_lib_namespace: str = "kicad_mcp_generated",
    manufacturer: Optional[str] = None,
) -> dict:
    """Return everything we already know about ``part_number`` — read-only.

    Useful before calling :func:`generate_part`: the agent can check
    whether the part is already cached, partially cached, or a
    fresh-spend candidate. No LLM calls, no network, no file writes.

    Parameters
    ----------
    part_number
        Manufacturer part number to look up. Matches against checkpoint
        ``extraction.part_number``, corpus ``meta.json`` entries, and
        catalog ``mpn`` fields. Case-insensitive, whitespace-trimmed.
    corpus_root
        Override the Phase 10b corpus root. Default: built-in corpus.
    library_dir
        Path to a shared HTTP-library directory. When omitted, the
        ``library_entry`` section reports unavailable.
    out_dir
        Override the per-slug generated-output search root. Defaults to
        ``./<footprint_lib_namespace>/<slug>/`` (matching the
        :func:`generate_part` default).
    footprint_lib_namespace
        Namespace prefix used for the output directory layout. Only
        matters when ``out_dir`` isn't passed explicitly.
    manufacturer
        Skip the prefix-based manufacturer guess and use this value
        directly in the next-tier prediction. Useful for surfacing
        "would generate_part work for this part if I passed
        manufacturer=X" without actually running it.

    Returns
    -------
    dict
        Structured introspection report. Always carries ``ok=True`` —
        ``describe_part`` never fails for legitimate inputs; individual
        sections degrade to ``available=False`` with a ``reason`` field.
    """
    pn = (part_number or "").strip()
    if not pn:
        return {
            "ok": False,
            "part_number": part_number,
            "error": "empty part_number",
        }

    slug = _slugify_part_number(pn)
    inferred = manufacturer or infer_manufacturer(pn)
    corpus = Path(corpus_root) if corpus_root else default_corpus_root()
    library_dir_p = Path(library_dir) if library_dir else None
    out_root = Path(out_dir) if out_dir else (
        Path.cwd() / footprint_lib_namespace
    )

    checkpoint = _describe_checkpoint(corpus, pn)
    local_pdf = _describe_local_pdf(corpus, pn)
    generated_output = _describe_generated_output(
        out_root, slug, footprint_lib_namespace,
    )
    library_entry = _describe_library_entry(library_dir_p, pn)
    next_tier = _predict_next_tier(checkpoint, local_pdf, inferred)

    return {
        "ok": True,
        "part_number": pn,
        "slug": slug,
        "inferred_manufacturer": inferred,
        "corpus_root": str(corpus),
        "out_dir_searched": str(out_root),
        "checkpoint": checkpoint,
        "local_pdf": local_pdf,
        "generated_output": generated_output,
        "library_entry": library_entry,
        "next_tier": next_tier,
    }


# --- corpus-wide inspection ----------------------------------------------


def list_corpus_parts(
    corpus_root: Optional[Path | str] = None,
    *,
    tier: Optional[str] = None,
    with_pdf_only: bool = False,
    with_checkpoint_only: bool = False,
) -> dict:
    """Return a structured listing of every part in the Phase 10b corpus.

    Walks ``<corpus_root>/corpus.json`` to discover parts, then enriches
    each entry with cache-status flags (PDF present? extraction checkpoint
    present? Ultra Librarian seed files present?). Pairs with
    :func:`describe_part` — that one focuses on a single part, this one
    surveys the catalog.

    Parameters
    ----------
    corpus_root
        Override the default corpus root.
    tier
        Optional filter — return only parts whose ``tier`` matches.
    with_pdf_only
        Filter to parts that have a ``datasheet.pdf`` on disk.
    with_checkpoint_only
        Filter to parts that have an extraction checkpoint cached.

    Returns
    -------
    dict
        ``{ok, corpus_root, total_parts, parts: [{...}]}``. Each part entry
        has ``slug``, ``part_number``, ``tier``, ``package_family``,
        ``pin_count``, ``edge_case_tags``, ``has_datasheet_pdf``,
        ``has_checkpoint``, ``has_ultralibrarian``.
    """
    from silkrein.parts.corpus.phase_10b import load_corpus

    corpus = Path(corpus_root) if corpus_root else default_corpus_root()
    try:
        loaded = load_corpus(corpus)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "corpus_root": str(corpus),
            "error": f"could not load corpus: {exc}",
        }

    # Pre-compute the set of part_numbers that have checkpoints — one
    # filesystem walk beats N lookups. Keys uppercased + stripped to match
    # _find_checkpoint's normalization.
    ckpt_dir = corpus / "extraction_checkpoints"
    checkpointed: set[str] = set()
    if ckpt_dir.is_dir():
        for ckpt in ckpt_dir.glob("*.extraction.json"):
            try:
                data = json.loads(ckpt.read_text())
            except Exception:
                continue
            ext = data.get("extraction") or {}
            pn = str(ext.get("part_number") or "").upper().strip()
            if pn:
                checkpointed.add(pn)

    parts_out: list[dict] = []
    for p in loaded.parts:
        if tier is not None and p.tier != tier:
            continue
        has_pdf = p.has_datasheet()
        if with_pdf_only and not has_pdf:
            continue
        has_ckpt = p.part_number.upper().strip() in checkpointed
        if with_checkpoint_only and not has_ckpt:
            continue
        parts_out.append({
            "slug": p.slug,
            "part_number": p.part_number,
            "tier": p.tier,
            "package_family": p.package_family,
            "pin_count": p.pin_count,
            "edge_case_tags": p.edge_case_tags,
            "has_datasheet_pdf": has_pdf,
            "has_checkpoint": has_ckpt,
            "has_ultralibrarian": p.has_ultralibrarian(),
        })

    return {
        "ok": True,
        "corpus_root": str(corpus),
        "total_parts": len(loaded.parts),
        "filtered_count": len(parts_out),
        "tiers": dict(loaded.tiers),
        "parts": parts_out,
    }


def inspect_checkpoint(
    slug_or_part_number: str,
    *,
    corpus_root: Optional[Path | str] = None,
) -> dict:
    """Return the full extraction checkpoint payload for a part.

    Looks up the checkpoint two ways:
      1. By slug — direct filename match
         (``<corpus>/extraction_checkpoints/<slug>.extraction.json``).
      2. By MPN — falls back to scanning checkpoints for one whose
         ``extraction.part_number`` matches.

    Returns the entire checkpoint JSON (extraction + token metrics + any
    ``pinout_pass`` payload from the BGA second pass) plus a top-level
    ``ok`` flag and the resolved path. When the part has no checkpoint,
    returns ``ok=False`` with a ``reason`` and a list of available slugs
    (limited to the first 20 for readability).
    """
    corpus = Path(corpus_root) if corpus_root else default_corpus_root()
    ckpt_dir = corpus / "extraction_checkpoints"
    if not ckpt_dir.is_dir():
        return {
            "ok": False,
            "corpus_root": str(corpus),
            "reason": f"no extraction_checkpoints dir at {ckpt_dir}",
        }

    target = (slug_or_part_number or "").strip()
    if not target:
        return {"ok": False, "reason": "empty slug_or_part_number"}

    # Tier 1: direct slug filename.
    direct = ckpt_dir / f"{target}.extraction.json"
    if direct.is_file():
        return _wrap_checkpoint(direct)

    # Tier 2: MPN scan.
    found = _find_checkpoint(corpus, target)
    if found is not None:
        return _wrap_checkpoint(found)

    # Miss: list a few available slugs so the agent can correct typos.
    available = sorted(
        p.stem.removesuffix(".extraction") for p in ckpt_dir.glob("*.extraction.json")
    )
    return {
        "ok": False,
        "corpus_root": str(corpus),
        "reason": (
            f"no checkpoint matching slug or part_number {slug_or_part_number!r}"
        ),
        "available_slugs_sample": available[:20],
        "total_available": len(available),
    }


def _wrap_checkpoint(path: Path) -> dict:
    """Read a checkpoint JSON + attach a top-level header. Surfaces parse
    errors as ``ok=False`` rather than raising."""
    try:
        data = json.loads(path.read_text())
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "path": str(path),
            "reason": f"checkpoint failed to parse: {exc}",
        }
    return {
        "ok": True,
        "path": str(path),
        "modified_iso": datetime.fromtimestamp(
            path.stat().st_mtime, tz=timezone.utc,
        ).isoformat(),
        "bytes": path.stat().st_size,
        # False for a checkpoint older than #576: its source_page counts the pages
        # of the excerpt the model was sent, not the datasheet's.
        "source_page_is_original": isinstance(data, dict) and bool(data.get("pages_sent")),
        "data": data,
    }


# --- render_part ---------------------------------------------------------
#
# Symbol + footprint SVG/PNG rendering, side-by-side HTML viewer. Reuses
# the existing render_footprint_to_svg helper for the footprint side; adds
# a parallel render_symbol_to_svg that wraps ``kicad-cli sym export svg``.


def render_symbol_to_svg(
    kicad_sym_path: Path | str,
    out_svg: Path | str,
    *,
    symbol_name: Optional[str] = None,
) -> Path:
    """Render a ``.kicad_sym`` library to SVG via ``kicad-cli sym export svg``.

    When ``symbol_name`` is given, exports only that single symbol from
    the library (useful when a library carries multiple symbols and we
    just want one). When omitted, the CLI exports every symbol — the
    caller gets the first one. The library version is upgraded in-place
    if needed (silent — no warning emitted).

    Raises ``RuntimeError`` if ``kicad-cli`` returns nonzero or if the
    export produces no SVG file. ``FileNotFoundError`` if the
    ``.kicad_sym`` doesn't exist OR if ``kicad-cli`` isn't on PATH.
    """
    import shutil
    import subprocess
    import tempfile

    from silkrein.parts.extraction.generate import _kicad_cli

    src = Path(kicad_sym_path)
    if not src.is_file():
        raise FileNotFoundError(f".kicad_sym not found: {src}")
    out_svg = Path(out_svg)
    out_svg.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as tmp:
        svg_dir = Path(tmp) / "svgs"
        svg_dir.mkdir()
        cmd = [_kicad_cli(), "sym", "export", "svg",
               "--output", str(svg_dir), str(src)]
        if symbol_name:
            cmd.extend(["--symbol", symbol_name])
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=60,
                             stdin=subprocess.DEVNULL)    # SR-2258: WinError 6
        if res.returncode != 0:
            raise RuntimeError(
                f"kicad-cli sym export svg failed (rc={res.returncode}):\n"
                f"{res.stderr or res.stdout}"
            )
        svgs = list(svg_dir.glob("*.svg"))
        if not svgs:
            raise RuntimeError(
                "kicad-cli sym export svg exited 0 but produced no SVG"
            )
        shutil.copyfile(svgs[0], out_svg)
    return out_svg


_REVIEW_HTML_TEMPLATE = """<!doctype html>
<html><head><meta charset="utf-8"><title>{title}</title>
<style>
body {{ font-family: sans-serif; margin: 1.5rem; max-width: 1400px; }}
h1 {{ margin-top: 0; }}
.row {{ display: flex; gap: 1.5rem; margin-top: 1rem; }}
.col {{ flex: 1; min-width: 0; }}
.col h2 {{ font-size: 1rem; color: #444; }}
.col img, .col object {{
  max-width: 100%; max-height: 70vh;
  border: 1px solid #ccc; background: #fff;
}}
.missing {{
  color:#888; font-style: italic; padding: 1rem;
  border: 1px dashed #ccc; text-align: center;
}}
.meta {{
  font-family: monospace; background: #f4f4f4; padding: 0.5rem;
  border-radius: 4px; font-size: 0.85rem;
  white-space: pre-wrap; word-break: break-all;
}}
.errors {{ color: #b00; }}
.warnings {{ color: #b65; }}
</style></head><body>
<h1>{title}</h1>
<div class="meta">{meta}</div>
<div class="row">
  <div class="col"><h2>Symbol (.kicad_sym)</h2>{symbol_block}</div>
  <div class="col"><h2>Footprint (.kicad_mod)</h2>{footprint_block}</div>
</div>
</body></html>"""


def render_part(
    part_number: str,
    *,
    out_dir: Optional[Path | str] = None,
    library_dir: Optional[Path | str] = None,
    review_dir: Optional[Path | str] = None,
    footprint_lib_namespace: str = "kicad_mcp_generated",
) -> dict:
    """Render a previously-generated part as symbol + footprint SVGs + HTML.

    Locates the `.kicad_mod` / `.kicad_sym` files via the same logic
    :func:`describe_part` uses (per-slug out dir + optional shared library
    dir), then exports both to SVG via ``kicad-cli`` and writes a
    side-by-side HTML viewer. Read-only with respect to the source files —
    only writes into ``review_dir``.

    Returns a dict with:
      * ``ok`` — True iff at least one of the two SVGs was rendered
      * ``review_html`` — path to the rendered HTML page (always written
        when ``ok=True``, even if only one side rendered)
      * ``symbol_svg`` / ``footprint_svg`` — paths or None
      * ``warnings`` — issues encountered (missing files, kicad-cli not
        installed, etc.)

    Gracefully degrades when ``kicad-cli`` isn't available — returns
    ``ok=False`` with a structured ``error``.
    """
    from silkrein.parts.extraction.generate_part import _slugify_part_number

    pn = (part_number or "").strip()
    if not pn:
        return {"ok": False, "error": "empty part_number"}

    slug = _slugify_part_number(pn)
    out_root = Path(out_dir) if out_dir else (
        Path.cwd() / footprint_lib_namespace
    )
    library_dir_p = Path(library_dir) if library_dir else None
    review_root = Path(review_dir) if review_dir else (out_root / slug / "review")

    warnings: list[str] = []

    # --- locate source files ----------------------------------------------
    mod_path: Optional[Path] = None
    sym_path: Optional[Path] = None
    sym_symbol_name: Optional[str] = None  # for shared-library extraction

    # Search order:
    #  1. <out_root>/<slug>/ — the generate_part default layout.
    #  2. <out_root>/ itself — when out_dir was overridden to a flat path
    #     (e.g. `generate-part LM358 --out .` writes <out>/<fp>.pretty/
    #     and <out>/LM358.kicad_sym directly).
    search_dirs = [out_root / slug, out_root]
    for d in search_dirs:
        if not d.is_dir():
            continue
        if mod_path is None:
            mods = list(d.glob("*.pretty/*.kicad_mod"))
            if mods:
                mod_path = mods[0]
        if sym_path is None:
            syms = list(d.glob("*.kicad_sym"))
            if syms:
                sym_path = syms[0]
        if mod_path is not None and sym_path is not None:
            break

    # Try the shared HTTP library next — catalog tells us symbol_name + lib name.
    if library_dir_p is not None and library_dir_p.is_dir():
        from silkrein.parts.library_server.catalog import Catalog
        try:
            catalog = Catalog.load(library_dir_p)
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"library catalog load failed: {exc}")
        else:
            target = pn.upper().strip()
            for entry in catalog.parts.values():
                if (entry.mpn or "").upper().strip() == target:
                    refused = _catalog_entry_refusal(entry)          # SR-2655
                    if refused:
                        warnings.append(refused)
                        break
                    if sym_path is None:
                        candidate_sym = library_dir_p / f"{entry.symbol_lib}.kicad_sym"
                        if candidate_sym.is_file():
                            sym_path = candidate_sym
                            sym_symbol_name = entry.symbol_name or None
                    if mod_path is None:
                        candidate_pretty = library_dir_p / f"{entry.footprint_lib}.pretty"
                        candidate_mod = candidate_pretty / f"{entry.footprint_name}.kicad_mod"
                        if candidate_mod.is_file():
                            mod_path = candidate_mod
                    break

    if mod_path is None and sym_path is None:
        return {
            "ok": False,
            "part_number": pn, "slug": slug,
            "error": (
                f"no .kicad_mod or .kicad_sym found for {pn!r} — searched "
                f"out_root {out_root} (per-slug and flat layouts) and "
                f"library_dir {library_dir_p or '(unset)'}"
            ),
        }

    review_root.mkdir(parents=True, exist_ok=True)

    # --- render footprint -------------------------------------------------
    footprint_svg: Optional[Path] = None
    if mod_path is not None:
        from silkrein.parts.extraction.generate import render_footprint_to_svg
        try:
            footprint_svg = render_footprint_to_svg(
                mod_path, review_root / f"{slug}_footprint.svg",
            )
        except FileNotFoundError as exc:
            warnings.append(f"footprint render: {exc}")
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"footprint render failed: {exc}")

    # --- render symbol ----------------------------------------------------
    symbol_svg: Optional[Path] = None
    if sym_path is not None:
        try:
            symbol_svg = render_symbol_to_svg(
                sym_path, review_root / f"{slug}_symbol.svg",
                symbol_name=sym_symbol_name,
            )
        except FileNotFoundError as exc:
            warnings.append(f"symbol render: {exc}")
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"symbol render failed: {exc}")

    # If neither side rendered (e.g. kicad-cli missing), report a clean failure.
    if footprint_svg is None and symbol_svg is None:
        return {
            "ok": False,
            "part_number": pn, "slug": slug,
            "error": (
                "both renders failed — check kicad-cli is installed and on PATH"
            ),
            "warnings": warnings,
        }

    # --- write side-by-side HTML viewer ----------------------------------
    review_html = review_root / f"{slug}_review.html"
    meta_lines = [
        f"part_number: {pn}",
        f"slug:        {slug}",
        f"footprint:   {mod_path or '(missing)'}",
        f"symbol:      {sym_path or '(missing)'}",
    ]
    if warnings:
        meta_lines.append("warnings:")
        meta_lines.extend(f"  - {w}" for w in warnings)
    review_html.write_text(_REVIEW_HTML_TEMPLATE.format(
        title=f"{pn} — symbol + footprint review",
        meta="\n".join(meta_lines),
        symbol_block=(
            f'<object data="{symbol_svg.name}" type="image/svg+xml"></object>'
            if symbol_svg else
            '<div class="missing">no symbol rendered</div>'
        ),
        footprint_block=(
            f'<object data="{footprint_svg.name}" type="image/svg+xml"></object>'
            if footprint_svg else
            '<div class="missing">no footprint rendered</div>'
        ),
    ))

    return {
        "ok": True,
        "part_number": pn, "slug": slug,
        "review_html": str(review_html),
        "symbol_svg": str(symbol_svg) if symbol_svg else None,
        "footprint_svg": str(footprint_svg) if footprint_svg else None,
        "warnings": warnings,
    }


def _catalog_entry_refusal(entry) -> str | None:
    """Why a library catalog entry's names may not be joined to its library
    dir under a workspace root (SR-2655), or ``None``."""
    from silkrein.core.lib_id_policy import LibIdRefused, check_lib_id
    try:
        check_lib_id(f"{entry.symbol_lib}:{entry.symbol_name}",
                     what="catalog symbol", lib=entry.symbol_lib, name=None)
        check_lib_id(f"{entry.footprint_lib}:{entry.footprint_name}",
                     what="catalog footprint")
    except LibIdRefused as e:
        return str(e)
    return None


__all__ = [
    "describe_part", "inspect_checkpoint", "list_corpus_parts",
    "render_part", "render_symbol_to_svg",
]


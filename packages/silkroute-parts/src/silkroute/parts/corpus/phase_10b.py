"""Phase 10b datasheet corpus loader.

Reads the scaffold at ``tests/datasets/phase_10b/`` and exposes a structured
:class:`Corpus` → :class:`Part` view. Consumers:

* Schema-validation tests that iterate every scaffolded skeleton.
* The UL-seeding helper (``kicad_mcp.corpus.seed_from_ultralibrarian``).
* Future extractor test harnesses that run their extractor against every
  part's ``datasheet.pdf`` and score against ``groundtruth.json``.

Nothing here launches KiCad or an LLM — it's pure file-level access + light
validation. Keep it import-cheap so tests don't pay for unrelated modules.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

# --- corpus root resolution -------------------------------------------------


def corpus_root() -> Path:
    """Return the checked-in corpus root (``tests/datasets/phase_10b``).

    Located relative to this file so it works regardless of the CWD. If the
    tree moves, update here once: this file is in ``packages/silkroute-parts``
    since SR-3092, the datasets stayed under ``kicad_mcp/tests``.
    """
    repo = Path(__file__).resolve().parents[6]
    return repo / "kicad_mcp" / "tests" / "datasets" / "phase_10b"


# --- dataclasses ------------------------------------------------------------


@dataclass
class Part:
    """One corpus entry — a single part's files + metadata."""
    slug: str                       # e.g. "DRV8833_WQFN16"
    path: Path                      # part directory
    meta: dict                      # parsed meta.json
    groundtruth_path: Path          # where groundtruth.json lives
    ultralibrarian_dir: Path        # where UL drops go
    datasheet_path: Path            # where datasheet.pdf goes (may not exist yet)

    # --- convenience properties ---

    @property
    def tier(self) -> str:
        return self.meta.get("tier", "unknown")

    @property
    def part_number(self) -> str:
        return self.meta.get("part_number", self.slug)

    @property
    def package_family(self) -> str:
        return self.meta.get("package_family", "")

    @property
    def pin_count(self) -> Optional[int]:
        return self.meta.get("pin_count")

    @property
    def edge_case_tags(self) -> list[str]:
        return list(self.meta.get("edge_case_tags", []))

    # --- file-presence checks ---

    def has_datasheet(self) -> bool:
        return self.datasheet_path.is_file()

    def has_ultralibrarian(self) -> bool:
        """True iff any .kicad_mod file lives under ultralibrarian/."""
        return bool(list(self.ultralibrarian_dir.rglob("*.kicad_mod")))

    def ultralibrarian_mod_files(self) -> list[Path]:
        return sorted(self.ultralibrarian_dir.rglob("*.kicad_mod"))

    # --- groundtruth I/O ---

    def load_groundtruth(self) -> dict:
        return json.loads(self.groundtruth_path.read_text())

    def save_groundtruth(self, data: dict) -> None:
        """Write groundtruth.json with stable key order + final newline."""
        self.groundtruth_path.write_text(json.dumps(data, indent=2) + "\n")


@dataclass
class Corpus:
    """The whole phase_10b corpus."""
    root: Path
    parts: list[Part]
    tiers: dict[str, str]   # tier_key → description (from corpus.json)

    def __len__(self) -> int:
        return len(self.parts)

    def __iter__(self):
        return iter(self.parts)

    def by_slug(self, slug: str) -> Part:
        for p in self.parts:
            if p.slug == slug:
                return p
        raise KeyError(f"no part with slug {slug!r}; "
                       f"known slugs: {sorted(p.slug for p in self.parts)}")

    def by_tier(self, tier: str) -> list[Part]:
        return [p for p in self.parts if p.tier == tier]

    def with_datasheets(self) -> list[Part]:
        return [p for p in self.parts if p.has_datasheet()]

    def with_ultralibrarian(self) -> list[Part]:
        return [p for p in self.parts if p.has_ultralibrarian()]


# --- loaders ----------------------------------------------------------------


def _build_part(part_dir: Path) -> Part:
    meta = json.loads((part_dir / "meta.json").read_text())
    return Part(
        slug=part_dir.name,
        path=part_dir,
        meta=meta,
        groundtruth_path=part_dir / "groundtruth.json",
        ultralibrarian_dir=part_dir / "ultralibrarian",
        datasheet_path=part_dir / "datasheet.pdf",
    )


def load_corpus(root: Optional[Path | str] = None) -> Corpus:
    """Discover every part under ``root`` via the committed ``corpus.json``.

    We trust the manifest so the iteration order is stable and diffable.
    If corpus.json disagrees with the filesystem (missing / extra part
    dirs), :func:`validate_against_filesystem` surfaces the diff — this
    loader doesn't — so we don't silently drop or inject parts.
    """
    r = Path(root) if root else corpus_root()
    manifest = json.loads((r / "corpus.json").read_text())
    parts = [_build_part(r / entry["path"]) for entry in manifest["parts"]]
    return Corpus(root=r, parts=parts, tiers=manifest.get("tiers", {}))


def load_part(slug: str, root: Optional[Path | str] = None) -> Part:
    return load_corpus(root).by_slug(slug)


def parts_by_tier(tier: str, root: Optional[Path | str] = None) -> list[Part]:
    return load_corpus(root).by_tier(tier)


# --- manifest consistency ---------------------------------------------------


def validate_against_filesystem(root: Optional[Path | str] = None) -> dict:
    """Check ``corpus.json`` is in sync with the on-disk part directories.

    Returns ``{ok, in_manifest_not_on_disk: [...], on_disk_not_in_manifest: [...]}``.
    Used by the scaffolding-integrity test so adding/removing a part forces a
    matching update to ``corpus.json``.
    """
    r = Path(root) if root else corpus_root()
    manifest = json.loads((r / "corpus.json").read_text())
    manifest_paths = {entry["path"] for entry in manifest["parts"]}

    on_disk_paths: set[str] = set()
    for meta_path in r.rglob("meta.json"):
        rel = meta_path.parent.relative_to(r).as_posix()
        on_disk_paths.add(rel)

    missing_on_disk = sorted(manifest_paths - on_disk_paths)
    missing_in_manifest = sorted(on_disk_paths - manifest_paths)
    return {
        "ok": not (missing_on_disk or missing_in_manifest),
        "in_manifest_not_on_disk": missing_on_disk,
        "on_disk_not_in_manifest": missing_in_manifest,
    }

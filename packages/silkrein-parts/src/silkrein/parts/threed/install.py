"""One-shot extract of the KiCad AppImage's bundled 3D-model tree.

The AppImage's ``share/kicad/3dmodels/`` is mounted ephemerally under
``/tmp/.mount_kicad*/`` while KiCad is running; the mount vanishes on
exit, which breaks any cache pinned to the mount path. This module
extracts the tree once into a stable location (default
``~/.local/share/kicad_mcp/3dmodels/``) and prints the
``KICAD10_3DMODEL_DIR`` env-var hint.

Uses the AppImage's own ``--appimage-extract`` because it's the official
mechanism and doesn't need ``squashfs-tools`` to be installed separately.
Extracts into a tmpdir, copies the 3dmodels subtree, deletes the rest —
much smaller disk footprint than the full extracted AppImage.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from silkrein.core.kicad_install import MODEL_DIR_VAR, UNVERSIONED_MODEL_DIR_VAR

DEFAULT_CACHE_DIR = Path("~/.local/share/kicad_mcp/3dmodels").expanduser()
# Documentation-only — the actual scan via _find_3dshapes_parents walks
# anywhere under the extract tmpdir, so the install works regardless of
# whether the AppImage extracts to squashfs-root/ or AppDir/ or whether
# the internal layout uses usr/share/ vs flattened share/.
INTERNAL_3DMODELS_PATH = "share/kicad/3dmodels"


@dataclass(frozen=True)
class ExtractResult:
    ok: bool
    cache_dir: Path
    model_count: int = 0
    bytes_written: int = 0
    warnings: tuple[str, ...] = ()
    error: Optional[str] = None
    env_hint: str = ""


def extract_appimage_models(
    appimage_path: Path | str,
    *,
    cache_dir: Path | str = DEFAULT_CACHE_DIR,
    force: bool = False,
) -> ExtractResult:
    """Extract the AppImage's 3dmodels subtree to ``cache_dir``.

    Idempotent: re-running with the same cache_dir returns the existing
    cache unchanged unless ``force=True``. ``force=True`` wipes the cache
    dir first; useful after a KiCad version upgrade.

    Wall time on the live AppImage: ~30-60 s. Disk usage: ~2 GB. The
    extraction tmpdir is cleaned up unconditionally — only the final
    3dmodels tree survives.
    """
    appimage = Path(appimage_path).expanduser().resolve()
    cache = Path(cache_dir).expanduser()
    warnings: list[str] = []

    if not appimage.is_file():
        return ExtractResult(
            ok=False, cache_dir=cache,
            error=f"AppImage not found: {appimage}",
        )

    # Idempotent skip — already-populated cache returns success without
    # re-running the (expensive) extraction.
    if cache.is_dir() and any(cache.glob("*.3dshapes")) and not force:
        count = sum(1 for _ in cache.glob("*.3dshapes"))
        return ExtractResult(
            ok=True,
            cache_dir=cache,
            model_count=_count_steps(cache),
            warnings=(f"cache already populated ({count} libraries) — pass force=True to rebuild",),
            env_hint=_env_hint(cache),
        )

    if force and cache.exists():
        shutil.rmtree(cache)

    cache.mkdir(parents=True, exist_ok=True)

    # `--appimage-extract` writes to ./squashfs-root in the CWD. Run it
    # in a tmpdir so we don't pollute the user's working directory; clean
    # the tmpdir unconditionally afterwards.
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_extract_") as tmp:
        tmp_path = Path(tmp)
        try:
            # Make the AppImage executable if it isn't already. CI / fresh
            # downloads sometimes drop the +x bit.
            os.chmod(appimage, os.stat(appimage).st_mode | 0o755)
            # Full extract. AppImage's `--appimage-extract <pattern>`
            # support is inconsistent across runtimes (newer kicad
            # AppImages silently extract nothing when given a pattern);
            # the only reliable invocation is the no-arg form which
            # extracts the entire image. We discard everything but
            # the 3dshapes dirs after scanning, so the on-disk cost
            # is bounded to the same ~2 GB the user would pay anyway.
            proc = subprocess.run(
                [str(appimage), "--appimage-extract"],
                stdin=subprocess.DEVNULL, cwd=tmp_path,
                capture_output=True,
                timeout=600,
            )
            if proc.returncode != 0:
                return ExtractResult(
                    ok=False, cache_dir=cache,
                    error=f"AppImage extraction failed (rc={proc.returncode}): "
                          f"{proc.stderr.decode(errors='replace') if proc.stderr else '<no stderr>'}",
                )
        except subprocess.CalledProcessError as exc:
            return ExtractResult(
                ok=False, cache_dir=cache,
                error=f"AppImage extraction failed (rc={exc.returncode}): "
                      f"{exc.stderr.decode(errors='replace') if exc.stderr else '<no stderr>'}",
            )
        except subprocess.TimeoutExpired:
            return ExtractResult(
                ok=False, cache_dir=cache,
                error="AppImage extraction timed out after 600s",
            )

        # Scan for any directory containing *.3dshapes/. AppImage runtimes
        # extract to either ``squashfs-root/`` or ``AppDir/`` depending on
        # version — both are sibling subdirs of cwd. Pick the parent with
        # the MOST *.3dshapes children so a tiny demo-project dir
        # (``prj.3dshapes``) doesn't shadow the real ``share/kicad/3dmodels``.
        candidates = list(_find_3dshapes_parents(tmp_path))
        if not candidates:
            return ExtractResult(
                ok=False, cache_dir=cache,
                error="AppImage extracted but no *.3dshapes/ found anywhere inside",
            )
        extracted_3d = max(candidates, key=lambda c: c[1])[0]

        # Copy each .3dshapes dir into the cache. Use copytree(dirs_exist_ok=True)
        # so a partial prior cache gets topped up rather than failing.
        total_bytes = 0
        copied = 0
        for shape_dir in extracted_3d.glob("*.3dshapes"):
            dest = cache / shape_dir.name
            shutil.copytree(shape_dir, dest, dirs_exist_ok=True)
            copied += 1
            for f in dest.rglob("*"):
                if f.is_file():
                    total_bytes += f.stat().st_size

        if copied == 0:
            warnings.append(
                f"extracted tree contained no *.3dshapes dirs at {extracted_3d}"
            )

    return ExtractResult(
        ok=True,
        cache_dir=cache,
        model_count=_count_steps(cache),
        bytes_written=total_bytes,
        warnings=tuple(warnings),
        env_hint=_env_hint(cache),
    )


def _find_3dshapes_parents(root: Path):
    """Yield ``(parent_dir, n_3dshapes_children)`` for every directory
    under ``root`` that contains at least one ``*.3dshapes`` subdir.

    Bounded-depth BFS that follows symlinks (the AppImage runtime has
    ``share/`` → ``usr/share/`` symlinks). Demo subdirs may have just
    one ``.3dshapes`` entry; the real bundled tree has ~100 — caller
    picks the highest-count parent.
    """
    if not root.exists():
        return
    seen: set[Path] = set()
    stack: list[tuple[Path, int]] = [(root, 0)]
    while stack:
        d, depth = stack.pop()
        if depth > 8 or d in seen:
            continue
        seen.add(d)
        try:
            children = list(d.iterdir())
        except (OSError, PermissionError):
            continue
        n_shapes = sum(
            1 for c in children if c.is_dir() and c.name.endswith(".3dshapes")
        )
        if n_shapes > 0:
            yield (d, n_shapes)
        for c in children:
            try:
                if c.is_dir() and not c.name.endswith(".3dshapes"):
                    stack.append((c.resolve(), depth + 1))
            except (OSError, RuntimeError):
                continue


def _count_steps(root: Path) -> int:
    total = 0
    for suffix in (".step", ".stp", ".STEP", ".STP"):
        total += sum(1 for _ in root.rglob(f"*{suffix}"))
    return total


def _env_hint(cache: Path) -> str:
    """One-liner the user should paste into their shell rc."""
    # KiCad 10 reads the first by itself; the second is for footprints that were
    # attached under the unversioned name.
    return (f"export {MODEL_DIR_VAR}={cache} "
            f"{UNVERSIONED_MODEL_DIR_VAR}={cache}")


# --- AppImage discovery ---------------------------------------------------


def find_kicad_appimage(search_dirs: tuple[Path, ...] = ()) -> Optional[Path]:
    """Best-effort AppImage discovery.

    Searches: explicit ``search_dirs`` → ``~/Applications/`` →
    ``~/Downloads/``. Returns the candidate with the highest *numeric*
    version (so ``kicad-10.0.0`` beats ``kicad-9.0.0`` — plain lex
    sort gets this wrong because ``'1'`` < ``'9'``).
    """
    candidates: list[Path] = []
    seen: set[Path] = set()

    def scan(d: Path) -> None:
        if not d.is_dir():
            return
        for p in d.glob("kicad-*.AppImage"):
            r = p.resolve()
            if r not in seen:
                candidates.append(r)
                seen.add(r)

    for d in search_dirs:
        scan(Path(d).expanduser())
    scan(Path("~/Applications").expanduser())
    scan(Path("~/Downloads").expanduser())

    if not candidates:
        return None
    return max(candidates, key=_version_key)


_VERSION_RE = re.compile(r"kicad-(\d+)\.(\d+)\.(\d+)", re.IGNORECASE)


def _version_key(path: Path) -> tuple:
    """Parse ``kicad-A.B.C-…`` into a sortable ``(A, B, C)`` tuple. Files
    that don't match the convention sort last under ``(-1, -1, -1)``."""
    m = _VERSION_RE.match(path.name)
    if not m:
        return (-1, -1, -1, path.name)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), path.name)


__all__ = [
    "DEFAULT_CACHE_DIR",
    "ExtractResult",
    "extract_appimage_models",
    "find_kicad_appimage",
]

"""#690 — which files in a fab bundle's folder THIS export wrote.

``export_fab_package`` may be pointed at a folder that already holds files: an
earlier export of the same board, the board under its old name, four layers
where there are two now, a BOM variant no longer asked for. Reading a folder
back after kicad-cli ran cannot tell those from new ones, so each export that
fills a folder (or a report that is read back) goes to an empty staging folder
first: what is in it afterwards is what the run wrote.

Nothing found in the folder is deleted. :func:`note_unlisted` names it, and
:func:`write_zip` leaves it out of the zip.
"""
from __future__ import annotations

import os
import tempfile
import zipfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import Any, TypeVar

T = TypeVar("T")

#: Sub-folders of the bundle that an export fills: searched file by file. Any
#: other folder found beside them is named once, not listed.
BUNDLE_DIRS = ("gerbers", "drill", "panel")

#: File names one warning spells out; ``unlisted_files`` always has them all.
MAX_NAMED = 20


@contextmanager
def _staging(home: Path) -> Iterator[Path]:
    """An empty folder inside ``home``, so moving a file out of it is a rename."""
    home.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".fab_export_", dir=home) as tmp:
        yield Path(tmp)


def export_dir(final: Path, export: Callable[[Path], Any],
               inspect: Callable[[Path], None] | None = None) -> tuple[Any, list[Path]]:
    """Run ``export(folder)`` on an empty folder and move its files to ``final``.

    Returns ``(result, files)``, ``files`` being what this run wrote, at their
    final paths. ``inspect(folder)`` sees them before the move, with nothing else
    around. When ``result.ok`` is false nothing is moved and ``files`` is empty.
    """
    with _staging(final) as tmp:
        res = export(tmp)
        if not res.ok:
            return res, []
        if inspect is not None:
            inspect(tmp)
        files = []
        for src in sorted(p for p in tmp.iterdir() if p.is_file()):
            os.replace(src, final / src.name)
            files.append(final / src.name)
    res.artifacts = list(files)
    return res, files


def export_file(final: Path, export: Callable[[Path], T]) -> tuple[T, bool]:
    """Run ``export(path)`` on a path where no file exists and move the file to
    ``final``. Returns ``(result, written)``; an earlier ``final`` is neither read
    nor replaced when this run wrote none."""
    with _staging(final.parent) as tmp:
        staged = tmp / final.name
        res = export(staged)
        written = staged.is_file()
        if written:
            os.replace(staged, final)
    return res, written


def unlisted_files(out: Path, listed: set[str]) -> list[str]:
    """Paths under ``out`` that are not in ``listed`` (relative, POSIX), sorted;
    a folder the export does not fill is one entry, ``name/``."""
    found: list[str] = []
    for child in out.iterdir():
        if not child.is_dir():
            found.append(child.name)
        elif child.name in BUNDLE_DIRS:
            found += [p.relative_to(out).as_posix() for p in child.rglob("*")
                      if not p.is_dir()]
        else:
            found.append(f"{child.name}/")
    return sorted(set(found) - listed)


def note_unlisted(pkg: Any, zip_path: Path | None) -> None:
    """Set ``pkg.unlisted_files`` and warn by name. Call it when every file but
    the manifest, the README and the zip (``zip_path``, if one is asked for) has
    been recorded: those three are about to be written over."""
    recorded = {f.path for f in pkg.files}
    listed = recorded | {pkg.manifest_path.name, "README.md"}
    # kicad-cli drops a default project and its UI state beside a board that has
    # none (the panel): this run's, and nothing a fab needs.
    listed |= {str(PurePosixPath(rel).with_suffix(ext)) for rel in recorded
               if rel.endswith(".kicad_pcb") for ext in (".kicad_pro", ".kicad_prl")}
    if zip_path is not None:
        listed.add(zip_path.name)
    found = unlisted_files(pkg.out_dir, listed)
    if not found:
        return
    pkg.unlisted_files = found
    # gerbers/ and drill/ first: a fab reads every file in those two folders.
    ranked = sorted(found, key=lambda p: not p.startswith(("gerbers/", "drill/")))
    more = f", … (+{len(found) - MAX_NAMED} in unlisted_files)" if len(found) > MAX_NAMED else ""
    pkg.warnings.append(
        f"{len(found)} item(s) in the output folder are not from this export: "
        f"{', '.join(ranked[:MAX_NAMED])}{more}. They are not in the manifest or the zip, "
        "and were not deleted. Remove them, or export to an empty folder, before "
        "sending the folder itself to a fab.")


def write_zip(pkg: Any, zip_path: Path) -> Path:
    """Zip exactly the files recorded in ``pkg.files``, over any earlier zip."""
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel in sorted({f.path for f in pkg.files}):
            zf.write(pkg.out_dir / rel, rel)
    return zip_path


__all__ = ["BUNDLE_DIRS", "MAX_NAMED", "export_dir", "export_file", "note_unlisted",
           "unlisted_files", "write_zip"]

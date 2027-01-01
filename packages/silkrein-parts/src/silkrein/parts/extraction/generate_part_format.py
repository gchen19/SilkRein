"""Put an adopted part's files into the shared library: the footprint out of the
legacy ``(module …)`` form that ``build_pcb`` / ``build_project`` refuse (SR-3066),
and never over a file of the caller's own bundle (SR-3071).
"""
from __future__ import annotations

import shutil
import tempfile
from collections.abc import Iterable
from pathlib import Path

from silkrein.parts.extraction.generate_part_result import GeneratePartResult


def _is_callers(res: GeneratePartResult, dest: Path, meta: dict | None) -> bool:
    """Warn when ``dest`` is the caller's bundle file, which is not written."""
    from silkrein.parts.footprints.adopted import is_bundle_original
    if not is_bundle_original(dest, meta):
        return False
    res.warnings.append(
        f"library: {dest} is the bundle's own file and was not written; choose "
        f"a library_dir outside the bundle")
    return True


def is_users_library(
    res: GeneratePartResult, shared_sym: Path, shared_mod: Path | None,
    roots: Iterable[Path],
) -> bool:
    """Warn when a shared path is a file of the libraries under ``roots``, which
    is not written (SR-3077). A namespace whose symbol library we wrote is ours
    but for a link to a library's file; it may well be in a configured root."""
    from silkrein.parts.footprints.adopted import is_original, library_inodes
    ours = _we_wrote(shared_sym)
    paths = [p for p in (shared_sym, shared_mod) if p and p.is_file() and (
        not ours or p.is_symlink() or p.stat().st_nlink > 1)]
    inodes = library_inodes(roots) if paths else set()
    users = [p for p in paths if is_original(p, inodes)]
    res.warnings.extend(
        f"library: {p} is a file of a KiCad library and was not written, so the "
        f"part was not registered; choose another library_dir or namespace"
        for p in users)
    return bool(users)


def _we_wrote(sym: Path) -> bool:
    """Is ``sym`` a library of ours? KiCad's editor puts its own name there."""
    from silkrein.parts.symbols.generators import GENERATOR_NAME
    try:
        head = sym.read_text(encoding="utf-8")[:200]
    except (OSError, UnicodeDecodeError):
        return False
    return f'(generator "{GENERATOR_NAME}")' in head


def footprint_place(
    res: GeneratePartResult, mod_path: Path, shared_pretty: Path, meta: dict | None,
    manufacturer: str | None,
) -> Path:
    """Where in the shared ``.pretty`` the part's footprint goes (:mod:`..footprints.owned`)."""
    from silkrein.parts.footprints.adopted import is_bundle_original
    from silkrein.parts.footprints.owned import choose
    dest = shared_pretty / mod_path.name
    if is_bundle_original(dest, meta):
        return dest
    return choose(dest, part=_whose(res, mod_path), notes=res.warnings,
                  manufacturer=manufacturer)


def _whose(res: GeneratePartResult, mod_path: Path) -> str:
    """The part the footprint is of: two order codes of one package share the file."""
    from silkrein.parts.footprints.owned import part_of
    return part_of(mod_path) or res.part_number


def copy_footprint_to_library(
    res: GeneratePartResult, mod_path: Path, dest: Path, meta: dict | None,
    manufacturer: str | None,
) -> None:
    """Copy a part's footprint to ``dest`` in the shared ``.pretty``, upgraded if it can
    be; when it stays legacy, say so about this copy too (the note on the
    part's own file names only that file's directory)."""
    from silkrein.parts.footprints.adopted import modernize
    from silkrein.parts.footprints.owned import record
    if _is_callers(res, dest, meta):
        return
    shutil.copyfile(mod_path, dest)
    res.warnings.extend(f"library copy {dest}: {note}" for note in modernize(dest))
    record(dest, part=_whose(res, mod_path), manufacturer=manufacturer)
    res.library_mod_path = dest


def merge_symbol_into_library(
    res: GeneratePartResult, symbol_path: Path, shared_sym: Path, meta: dict | None,
    *, footprint_id: str | None = None,
) -> None:
    """:func:`~..symbols.merge_library_files`, except into the caller's file. The symbol
    names ``footprint_id``, when the footprint's copy has another name than the part's."""
    from silkrein.parts.footprints.adopted import with_footprint_id
    from silkrein.parts.symbols import merge_library_files
    if _is_callers(res, shared_sym, meta):
        return
    if footprint_id is None:
        merge_library_files(shared_sym, symbol_path, notes=res.warnings)
        return
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / symbol_path.name
        copy.write_text(
            with_footprint_id(symbol_path.read_text(encoding="utf-8"), footprint_id),
            encoding="utf-8")
        merge_library_files(shared_sym, copy, notes=res.warnings)

"""What happens to a vendor footprint once a backend has handed it over.

``generate_part`` and ``fetch_footprint`` both call :func:`settle_adopted`, so
the two cannot differ in what they repair or report (SR-3066, SR-3070, SR-3072). Only
our own copy is ever written; a file of the caller's bundle (SR-3071) or of a KiCad
library (SR-3077) is left alone.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from silkroute.core import sexpr
from silkroute.parts.footprints.backends import FootprintArtifact
from silkroute.parts.footprints.library import attr_from_pads, upgrade_saved_footprint

# --- the caller's bundle -----------------------------------------------------

def bundle_files(bundle: Path) -> list[Path]:
    """Every file of a bundle directory, sorted; ``fetch_footprint``'s own
    scratch copies, when they were put inside it, are not the bundle's."""
    return [p for p in sorted(bundle.rglob("*")) if p.is_file() and not any(
        part.endswith(".fetch_scratch") for part in p.relative_to(bundle).parts)]


def _inode(path: Path) -> tuple[int, int]:
    st = path.stat()
    return st.st_dev, st.st_ino


def bundle_inodes(bundle: Any) -> set[tuple[int, int]]:
    """The identity of each file in a bundle directory, links resolved (empty
    for a ``.zip``, whose members no path can reach)."""
    root = Path(bundle) if bundle else None
    return {_inode(p) for p in bundle_files(root)} if root and root.is_dir() else set()


def is_original(path: Path, inodes: set[tuple[int, int]]) -> bool:
    """Is ``path`` one of those files: itself, or a symlink / hard link to it?"""
    return path.is_file() and _inode(path) in inodes


def is_bundle_original(path: Path, meta: dict | None) -> bool:
    """Is ``path`` one of the bundle files this artifact was taken from?"""
    used = [Path(p) for p in (meta or {}).get("bundle_files_used") or []]
    return is_original(path, {_inode(p) for p in used if p.is_file()})


# --- the KiCad libraries a part is read from ---------------------------------

def library_inodes(roots: Iterable[Path]) -> set[tuple[int, int]]:
    """The identity of every symbol and footprint file of the libraries under
    these roots, links resolved. Symbol and footprint roots alike are searched
    for both, so a root that holds both kinds is covered whole."""
    return {_inode(p) for root in roots for pattern in (
        "*.kicad_sym", "*.kicad_symdir/*.kicad_sym", "*.pretty/*.kicad_mod")
        for p in Path(root).glob(pattern) if p.is_file()}


def symbol_names(path: Path) -> list[str] | None:
    """The top-level symbols of a ``.kicad_sym``; ``None`` when it does not parse.
    Parsed, not scanned by line: a library indented with spaces is not empty."""
    try:
        root = sexpr.loads(path.read_text(encoding="utf-8"))
    except Exception:  # unreadable: no opinion
        return None
    if sexpr.tag_of(root) != "kicad_symbol_lib":
        return None
    return [str(s[1]) for s in root if sexpr.tag_of(s) == "symbol" and len(s) > 1]


# --- the symbol ---------------------------------------------------------------

_FOOTPRINT_PROPERTY = re.compile(r'(\(property\s+"Footprint"\s+)"(?:[^"\\]|\\.)*"')


def settle_adopted_symbol(sym_path: Path, footprint_id: str | None) -> list[str]:
    """Make a vendor symbol of OURS usable in a project (#576): the pin types its
    names settle, and a ``Footprint`` property that names the footprint beside it
    instead of the vendor's library. The notes to report.
    """
    from silkroute.parts.symbols.adopted_types import settle_adopted_symbol_types

    sym_path = Path(sym_path)
    notes = []
    try:
        types = settle_adopted_symbol_types(sym_path)
        if types["inferred"] or types["unspecified"]:
            notes.append(
                f"symbol: {types['inferred']} pin types were set from the pin names; "
                f"{types['unspecified']} pins stay unspecified, so ERC checks nothing "
                f"on them — take their types from the datasheet")
        if footprint_id:
            text = sym_path.read_text(encoding="utf-8")
            new = _FOOTPRINT_PROPERTY.sub(lambda m: f'{m[1]}"{footprint_id}"', text)
            if new != text:
                sym_path.write_text(new, encoding="utf-8")
            elif f'"{footprint_id}"' not in text:
                notes.append(f"symbol: {sym_path.name} has no Footprint property; set "
                             f"it to {footprint_id!r}")
    except (OSError, ValueError) as exc:
        notes.append(f"symbol: {sym_path.name} was left as downloaded: {exc}")
    return notes


# --- format and mount type ---------------------------------------------------

def _is_legacy(data: bytes) -> bool:
    """First token is ``(module``, whatever the encoding
    (``upgrade_saved_footprint`` reads UTF-8 only and ignores a BOM'd file)."""
    return data.removeprefix(b"\xef\xbb\xbf").lstrip().startswith(b"(module")


def _read(mod_path: Path) -> bytes:
    try:
        return mod_path.read_bytes()
    except OSError:
        return b""


def _pads_of_unmarked(data: bytes) -> list[tuple[str, str]]:
    """``(number, type)`` of each pad when the footprint states no ``(attr …)``
    at all, else ``[]``. Latin-1: only the ASCII structure is read."""
    try:
        root = sexpr.loads(data.decode("latin-1").removeprefix("\xef\xbb\xbf"))
    except Exception:  # unparseable: no opinion
        return []
    if sexpr.tag_of(root) not in ("module", "footprint") or sexpr.first(root, "attr"):
        return []
    return [(sexpr.tag_of(p[1:2]) or str(p[1]), sexpr.tag_of(p[2:3]) or "")
            for p in root if sexpr.tag_of(p) == "pad" and len(p) > 2]


def _with_smd_attr(data: bytes) -> bytes:
    """``data`` with ``(attr smd)`` before its first own ``(pad``."""
    text, depth = data.decode("latin-1"), 0
    for m in re.finditer(r'"(?:[^"\\]|\\.)*"|[()]', text):
        if m[0] == "(":
            if depth == 1 and re.match(r"\(pad\s", text[m.start():m.start() + 5]):
                text = f"{text[:m.start()]}(attr smd)\n\t{text[m.start():]}"
                break
            depth += 1
        elif m[0] == ")":
            depth -= 1
    return text.encode("latin-1")


def _derived_mount(data: bytes) -> tuple[bool, str | None]:
    """``(is there anything to say, mount)`` for a footprint whose file states no
    ``(attr …)`` although it has SMD pads (without any, ``fp upgrade``'s
    ``through_hole`` is right)."""
    pads = _pads_of_unmarked(data)
    if not any(kind == "smd" for _n, kind in pads):
        return False, None
    return True, attr_from_pads(pads)


def _mark_mount(mod_path: Path, data: bytes) -> str | None:
    """Give a footprint that states no mount type the one its pads justify,
    before any upgrade makes one up (SR-3072). A note when the pads are mixed."""
    unmarked, mount = _derived_mount(data)
    if not unmarked:
        return None
    legacy = _is_legacy(data)
    if mount is None:
        stays = ("'kicad-cli fp upgrade' marks it through_hole" if legacy
                 else "it stays unspecified")
        return (
            f"footprint: {mod_path.name} states no (attr …) and its pads do not "
            f"settle it (SMD pads, every one with a plated hole too), so {stays}; "
            f"an SMD part so marked has no row in an SMD-only pick-and-place "
            f"file — set (attr smd) if it is one"
        )
    if mount == "smd":
        mod_path.write_bytes(_with_smd_attr(data))
    elif not legacy:
        return None  # unspecified, and not SMD: nothing to repair
    if any(kind == "thru_hole" for _n, kind in _pads_of_unmarked(data)):
        return (f"footprint: {mod_path.name} states no (attr …) and has both SMD "
                f"and plated-hole pads; marked {mount} from its pads")
    return None


def modernize(mod_path: Path | str) -> list[str]:
    """Bring one adopted ``.kicad_mod`` of OURS up to what ``build_pcb`` takes:
    out of the legacy ``(module …)`` form, with a mount type. The notes to
    report; a file that needs neither is not written."""
    mod_path = Path(mod_path)
    data = _read(mod_path)
    notes = [_mark_mount(mod_path, data)]
    if _is_legacy(data):
        notes.append(upgrade_saved_footprint(mod_path))
        if notes[-1] is None and _is_legacy(_read(mod_path)):
            notes.append(
                f"footprint: {mod_path.name} is in the legacy '(module …)' format "
                f"and was not upgraded: it is not plain UTF-8 text; re-save it as "
                f"UTF-8 without a byte-order mark and run 'kicad-cli fp upgrade "
                f"{mod_path.parent}' — build_project needs '(footprint …)'"
            )
    return [n for n in notes if n]


def _left_alone(mod_path: Path, owner: str) -> list[str]:
    """What :func:`modernize` would have done to a file that is the ``owner``'s."""
    data = _read(mod_path)
    if _is_legacy(data):
        skipped, why = "upgraded", "is in the legacy '(module …)' format"
        tail = " — build_project needs '(footprint …)'"
    elif _derived_mount(data) == (True, "smd"):
        skipped, why, tail = "marked smd", "states no (attr …)", ""
    else:
        return []
    note = (
        f"footprint: {mod_path.name} {why} and was not {skipped}: {mod_path} is "
        f"the {owner}'s own file, not a copy; choose an output directory outside "
        f"the {owner}{tail}"
    )
    return [note]


def settle_adopted(
    art: FootprintArtifact, *, mod_path: Path | None = None,
    in_place: bool | None = None, attach_3d: bool = True, owner: str | None = None,
) -> list[str]:
    """Repair the footprint a backend handed over; every warning to report.

    ``mod_path`` is the copy the caller keeps when that is not the artifact's
    own file. ``in_place`` (default: the artifact's ``adopted_in_place``) means
    the file is an original, not ours: the ``owner``'s (default: the artifact's
    ``original_of``, else the bundle's). ``attach_3d=False`` drops what the
    backend says about a 3D model nobody asked for.
    """
    meta = art.raw_metadata or {}
    notes = list(meta.get("warnings") or [])
    path = mod_path or art.kicad_mod_path
    said = meta.get("footprint_format_note")  # a backend that normalises its own
    if path is None:
        pass
    elif meta.get("adopted_in_place") if in_place is None else in_place:
        notes += _left_alone(
            Path(path), owner or meta.get("original_of") or "bundle")
    elif said and mod_path is None:
        notes.append(said)
    else:
        legacy = _is_legacy(_read(Path(path)))
        notes += modernize(path)
        if said and not legacy:
            notes.append(said)
    if attach_3d and meta.get("model_3d_note"):
        notes.append(f"3d: {meta['model_3d_note']}")
    return notes

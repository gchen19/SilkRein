"""Is this file a KiCad board (schematic, project) that can be read at all? (#844)

Every reader here walks the parsed tree for the items it knows, so a file with none of
them read as an empty board: a schematic given as a board passed its fab check, and an
empty or cut-off file came back as the parser's own exception, with no file name.

:func:`check_file` is the one look at a file before anything reads it: it is there, it is
not empty, it starts with the root of its kind and its brackets close. It raises
:class:`KiCadFileError`, a ``ValueError`` that names the file, says what is wrong and what
to pass instead. :func:`load_board` / :func:`load_schematic` return the parsed tree;
:func:`silkrein.core.sexpr.load` raises the same error for a file it cannot parse.
The MCP boundary calls :func:`check_file` on every argument that names a KiCad file
(``silkrein.server.kicad_inputs``).

The look is cheap (no parse, about 20 ms for a 3 MB board) and asks for less than KiCad
does: no format version, old or new, is refused here. Whether KiCad itself loads the
file is ``board_load_check``.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

BOARD, SCHEMATIC, PROJECT, FOOTPRINT = "board", "schematic", "project", "footprint"

#: kind -> (what a message calls it, its file suffix, the root tokens it may start with)
_KINDS: dict[str, tuple[str, str, frozenset[str]]] = {
    BOARD: ("board", ".kicad_pcb", frozenset({"kicad_pcb"})),
    SCHEMATIC: ("schematic", ".kicad_sch", frozenset({"kicad_sch"})),
    PROJECT: ("project file", ".kicad_pro", frozenset()),
    # ``module`` is what KiCad 5 called a footprint
    FOOTPRINT: ("footprint", ".kicad_mod", frozenset({"footprint", "module"})),
}
KIND_OF_SUFFIX = {suffix: kind for kind, (_n, suffix, _r) in _KINDS.items()}
#: What else a KiCad file can start with, for the message.
_OTHER_ROOTS = {"kicad_symbol_lib": "symbol library", "kicad_wks": "drawing sheet",
                "export": "netlist", "kicad_dru": "design-rule file"}

WRONG_KIND, EMPTY, TRUNCATED, NOT_KICAD, UNREADABLE = (
    "wrong_file_kind", "empty_file", "truncated_file", "not_a_kicad_file", "unreadable_file")

_ROOT = re.compile(rb"\s*\(\s*([A-Za-z_][\w]*)")
_STRING = re.compile(rb'"[^"\\]*(?:\\.[^"\\]*)*"', re.DOTALL)
_BOM = b"\xef\xbb\xbf"
#: A KiCad 5 schematic (``.sch``): no S-expression. Its readers say what they can do with it.
_LEGACY_SCHEMATIC = b"EESchema Schematic File"
_RESTORE = "restore it from git, the newest .bak or the last build"
#: What a board can have on it that a check could judge.
_PLACED = re.compile(rb"\((footprint|module|segment|arc|via|zone)[\s)]")


class KiCadFileError(ValueError):
    """``path`` cannot be read as the KiCad file it should be; ``code`` says how."""

    def __init__(self, path: Path | str, code: str, reason: str):
        super().__init__(reason)
        self.path, self.code = Path(path), code

    def fields(self) -> dict:
        """The refusal's own fields in a tool's result."""
        return {"error": self.code, "path": str(self.path)}


def _a(name: str) -> str:
    return f"a KiCad {name}"


def _beside(path: Path, suffix: str) -> str:
    """``" Pass the .kicad_pcb: x.kicad_pcb is beside it."`` or without the second half."""
    other = path.with_suffix(suffix)
    hint = f": {other.name} is beside it" if other != path and other.is_file() else ""
    return f" Pass the {suffix}{hint}."


def _wrong_kind(path: Path, kind: str, is_a: str) -> KiCadFileError:
    name, suffix, _roots = _KINDS[kind]
    return KiCadFileError(path, WRONG_KIND,
                          f"{path.name} is {is_a}, not a {name}." + _beside(path, suffix))


def _not_kicad(path: Path, kind: str, why: str) -> KiCadFileError:
    return KiCadFileError(path, NOT_KICAD,
                          f"{path.name} is not {_a(_KINDS[kind][0])}: {why}.")


def _empty(path: Path, size: int, kind: str | None) -> KiCadFileError:
    what = _a(_KINDS[kind][0]) if kind else "a KiCad file"
    holds = "0 bytes" if not size else f"{size:,} bytes, all blank"
    return KiCadFileError(path, EMPTY,
                          f"{path.name} is empty ({holds}): it is not {what}; {_RESTORE}.")


def _brackets(data: bytes) -> tuple[int, bool]:
    """``(brackets still open, does the text end inside a string)``."""
    bare = _STRING.sub(b"", data)
    cut = bare.find(b'"')           # every closed string is gone: this one never closes
    if cut >= 0:
        bare = bare[:cut]
    return bare.count(b"(") - bare.count(b")"), cut >= 0


def _check_whole(path: Path, data: bytes) -> None:
    depth, in_string = _brackets(data)
    if depth > 0 or in_string:
        still = f"{depth} bracket{' is' if depth == 1 else 's are'} still open"
        raise KiCadFileError(
            path, TRUNCATED,
            f"{path.name} is cut off after {len(data):,} bytes: "
            f"{'a string and ' if in_string else ''}{still}. "
            f"It looks like an interrupted copy; {_RESTORE}.")
    if depth < 0:
        raise KiCadFileError(
            path, NOT_KICAD, f"{path.name} is damaged: it closes {-depth} bracket(s) "
            f"more than it opens, so it cannot be parsed; {_RESTORE}.")


def _no_constant(name: str) -> None:
    """``NaN`` / ``Infinity``: Python reads them, KiCad drops the whole file."""
    msg = f"{name} is not JSON"
    raise ValueError(msg)


def _check_project(path: Path, data: bytes) -> None:
    root = _ROOT.match(data)
    if root and (is_a := _named(root.group(1).decode())):
        raise _wrong_kind(path, PROJECT, is_a)
    try:
        got = json.loads(data, parse_constant=_no_constant)
    except ValueError as exc:       # bad JSON and bad UTF-8 alike
        if data.lstrip()[:1] == b"{":
            raise KiCadFileError(
                path, TRUNCATED, f"{path.name} is damaged after {len(data):,} bytes: its JSON "
                f"cannot be read ({exc}); {_RESTORE}.") from None
        raise _not_kicad(path, PROJECT, "it holds no JSON") from None
    if not isinstance(got, dict):
        raise _not_kicad(path, PROJECT, "its JSON is no object")


def _named(root: str) -> str | None:
    """What a file that starts with ``(root`` is, when it is a kind known here."""
    for name, _suffix, roots in _KINDS.values():
        if root in roots:
            return _a(name)
    other = _OTHER_ROOTS.get(root)
    return _a(other) if other else None


def check_file(path: Path | str, kind: str | None = None) -> None:
    """Raise :class:`KiCadFileError` when ``path`` cannot be a whole file of ``kind``
    (:data:`BOARD`, :data:`SCHEMATIC`, :data:`PROJECT`, :data:`FOOTPRINT`; ``None``: any
    S-expression). A file that is not there is a ``FileNotFoundError``."""
    p = Path(path)
    if p.is_dir():
        if kind is None:
            raise IsADirectoryError(str(p))
        raise _folder(p, kind)
    data = p.read_bytes().removeprefix(_BOM)
    if not data.strip():
        raise _empty(p, len(data), kind)
    if kind == PROJECT:
        _check_project(p, data)
        return
    if kind == SCHEMATIC and data.startswith(_LEGACY_SCHEMATIC):
        return
    root = _ROOT.match(data)
    token = root.group(1).decode() if root else None
    if token is None:
        if kind and p.suffix == ".kicad_pro":
            raise _wrong_kind(p, kind, _a(_KINDS[PROJECT][0]))
        starts = data.lstrip()[:20].decode("utf-8", "replace").splitlines()[0]
        raise _not_kicad(p, kind or KIND_OF_SUFFIX.get(p.suffix, BOARD),
                         f"it starts with {starts!r}")
    if kind and token not in _KINDS[kind][2]:
        if is_a := _named(token):
            raise _wrong_kind(p, kind, is_a)
        raise _not_kicad(p, kind, f"it starts with ({token}")
    _check_whole(p, data)


def _folder(p: Path, kind: str) -> KiCadFileError:
    name, suffix, _roots = _KINDS[kind]
    found = sorted(f.name for f in p.glob(f"*{suffix}"))
    held = f"It holds {', '.join(found[:12])}." if found else f"It holds no {suffix}."
    return KiCadFileError(p, WRONG_KIND, f"{p.name or p} is a folder, not a {name}. {held}")


def _load(path: Path | str, kind: str) -> list:
    from silkrein.core import sexpr
    check_file(path, kind)
    return sexpr.load(path)


def load_board(path: Path | str) -> list:
    """The parsed ``.kicad_pcb``, or :class:`KiCadFileError`."""
    return _load(path, BOARD)


def load_schematic(path: Path | str) -> list:
    """The parsed ``.kicad_sch``, or :class:`KiCadFileError`."""
    return _load(path, SCHEMATIC)


def unparsed(path: Path | str, exc: Exception) -> KiCadFileError:
    """The error for a file whose S-expression did not parse: what :func:`check_file` finds
    wrong with it, else the parser's own words."""
    try:
        check_file(path)
    except KiCadFileError as found:
        return found
    said = str(exc) or type(exc).__name__
    return KiCadFileError(path, NOT_KICAD, f"{Path(path).name} cannot be parsed: {said}")


def nothing_placed(pcb: Path | str) -> bool:
    """Has this board no footprint, track, via or zone? A check that found nothing on such
    a board looked at nothing."""
    return not _on_board(pcb)


def has_footprint(pcb: Path | str) -> bool:
    """Is there a part (or any other footprint) on this board?"""
    return bool(_on_board(pcb) & {b"footprint", b"module"})


def _on_board(pcb: Path | str) -> set[bytes]:
    return set(_PLACED.findall(_STRING.sub(b'""', Path(pcb).read_bytes())))


def project_error(pro: Path | str) -> KiCadFileError | None:
    """Why the ``.kicad_pro`` at ``pro`` is there and cannot be read (#1046); ``None`` for a
    good one and for one that is not there. KiCad says nothing: it takes such a file for an
    empty one, so its net classes, its rules and what the build recorded in it are gone."""
    p = Path(pro)
    try:
        check_file(p, PROJECT)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except KiCadFileError as exc:
        return exc
    except OSError as exc:
        return KiCadFileError(p, UNREADABLE, f"{p.name} cannot be opened ({exc.strerror}).")
    return None


def parse_project(text: str) -> Any:
    """The JSON of a ``.kicad_pro``. KiCad reads past a byte-order mark; ``json`` refuses one
    (#1065). ``ValueError`` when it is no JSON."""
    return json.loads(text.removeprefix("\ufeff"))


def read_project(pro: Path | str) -> Any:
    """:func:`parse_project` of the file at ``pro``: the one reader of a project's settings
    outside ``silkrein.route`` (#1292). ``OSError`` when it is not there, ``ValueError`` when
    it holds no JSON; :func:`project_error` says which, in words for the user."""
    return parse_project(Path(pro).read_text(encoding="utf-8"))


# --- the project a path names -------------------------------------------------------

_PROJECT_TYPES = (".kicad_pro", ".kicad_sch", ".kicad_pcb")


def project_file(path: str) -> str:
    """``path``, or the one KiCad project in it when it is a folder. A folder with none
    or several is refused by name: the wrong board reviewed looks like a good review."""
    folder = Path(path)
    if not folder.is_dir():
        return path
    for suffix in _PROJECT_TYPES:
        found = sorted(folder.glob(f"*{suffix}"))
        if len(found) == 1:
            return str(found[0])
        if found:
            msg = (f"{len(found)} {suffix} files in this folder; pass one of: "
                   + ", ".join(p.name for p in found[:12]))
            raise ValueError(msg)
    msg = "no .kicad_pro, .kicad_sch or .kicad_pcb in this folder"
    raise ValueError(msg)


def check_project(path: Path | str) -> None:
    """:func:`check_file` for a file that names a project, by its suffix; and, when it is
    good but every design file of the project is not, the error of the first. One damaged
    file of two is left to the tool: a schematic check does not need the board."""
    from silkrein.core.schematic import origin_schematic
    p = Path(path)
    kind = KIND_OF_SUFFIX.get(p.suffix)
    if kind is None:
        return
    check_file(p, kind)
    if kind != PROJECT:
        return
    wrong = []
    files = [(origin_schematic(p), SCHEMATIC), (p.with_suffix(".kicad_pcb"), BOARD)]
    for file, what in files:
        if file is None or not Path(file).is_file():
            continue
        try:
            check_file(file, what)
        except KiCadFileError as exc:
            wrong.append(exc)
        else:
            return
    if wrong:
        raise wrong[0]

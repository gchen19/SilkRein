"""Where the CERN KiCad libraries are read from (#827).

CERN publishes the symbols and footprints of its design office, converted from
Altium every night, at https://gitlab.com/ohwr/cern-kicad-libs under CERN-OHL-P-2.0.
``CERN.sqlite`` there says which symbol and footprint each part number has. The
whole library is over 500 MB, so it is neither cloned nor shipped: a bare git
repository in the cache holds one pinned commit and fetches a file's blob when it
is first read. git names a blob by its hash, so what is read is what the commit
says, wherever it came from.

``$SILKREIN_CERN_LIB`` names a clone to read instead, or is ``off``.
"""
from __future__ import annotations

import functools
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

ENV_VAR = "SILKREIN_CERN_LIB"
URL = "https://gitlab.com/ohwr/cern-kicad-libs.git"
#: Upstream of 2026-12-25. Everything measured in #827 was measured on it.
COMMIT = "0bcf489667d72265334feedf9aa901860fdad101"
LICENSE = "CERN-OHL-P-2.0"

_INDEX = "CERN.sqlite"
_TIMEOUT_S = 120
#: After a failed download, how long the next calls do not try again: a run over
#: many parts must not wait for a dead network at every one.
_RETRY_AFTER_S = 300
_failed: dict[str, tuple[float, str]] = {}      # url -> when, why


class CernLibraryError(RuntimeError):
    """The library, or a file of it, cannot be read. The text says why."""


class _CacheError(CernLibraryError):
    """The cache cannot be written. Not the network, so the next call tries again."""


class _NotInLibraryError(CernLibraryError):
    """The library is there and this file is not in it."""


@dataclass(frozen=True)
class CernRow:
    """One line of CERN's index: a part number with its symbol and footprint."""
    table: str
    key: str                       # CERN's own name for the entry
    mpn: str
    manufacturer: str
    symbol: str                    # ``Library:Name``, as is the footprint
    footprint: str
    status: str
    description: str
    fields: tuple[tuple[str, str], ...]   # every column with text in it

    @property
    def id(self) -> str:
        """The key with its table: four keys stand for two different parts."""
        return f"{self.table}/{self.key}"


def _cache_root() -> Path:
    xdg = os.environ.get("XDG_CACHE_HOME")
    return (Path(xdg) if xdg else Path.home() / ".cache") / "silkrein" / "cern"


@contextmanager
def _writing(root: Path) -> Iterator[None]:
    """A cache that is read-only or full is a reason, like any other."""
    try:
        yield
    except OSError as exc:
        msg = f"the cache {root} cannot be written: {exc.strerror or exc}"
        raise _CacheError(msg) from exc


def _no_symlink_out(root: Path, rel: str) -> Path:
    path = (root / rel).resolve()
    if root.resolve() not in path.parents:
        msg = f"{rel!r} is not a file of the CERN library"
        raise CernLibraryError(msg)
    return path


class LocalClone:
    """A checkout the user made. Never written to."""

    def __init__(self, root: Path):
        self.root = root

    def available(self) -> tuple[bool, str]:
        if os.path.isfile(self.root / _INDEX):      # False, not an error, when not allowed
            return True, f"CERN KiCad libraries in {self.root}"
        return False, f"${ENV_VAR} is {str(self.root)!r}, which holds no {_INDEX}"

    @property
    def commit(self) -> str | None:
        """Unknown: a clone may have moved, and nothing here depends on it."""
        return None

    def read(self, rel: str) -> bytes:
        try:
            return _no_symlink_out(self.root, rel).read_bytes()
        except OSError as exc:
            msg = f"{rel} cannot be read from {self.root}: {exc.strerror}"
            raise CernLibraryError(msg) from exc

    def index(self) -> Path:
        return self.root / _INDEX


class PinnedCommit:
    """The pinned commit, in a bare repository in the cache that holds only the
    files asked for so far. ``offline`` reads what is there and downloads nothing."""

    commit = COMMIT

    def __init__(self, cache: Path | None = None, *, url: str = URL,
                 commit: str = COMMIT, offline: bool = False):
        self.root = (cache or _cache_root()) / commit
        self.url, self.commit, self.offline = url, commit, offline

    @property
    def _repo(self) -> Path:
        return self.root / "library.git"

    def available(self) -> tuple[bool, str]:
        if shutil.which("git") is None:
            return False, "git is not installed; it downloads and reads the CERN KiCad libraries"
        if os.path.isdir(self._repo):
            return True, f"CERN KiCad libraries at {self.commit[:8]} (cached in {self.root})"
        if self.offline:
            return False, "not downloaded yet, and downloads are off for this call"
        return True, (f"CERN KiCad libraries at {self.commit[:8]} "
                      f"(about 15 MB are downloaded on first use)")

    def _git(self, repo: Path, *args: str) -> bytes:
        # A caller inside a git hook has GIT_DIR and the like set to its own.
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")
               or k.startswith(("GIT_SSL", "GIT_PROXY", "GIT_CONFIG"))}
        env["GIT_TERMINAL_PROMPT"] = "0"
        if self.offline:
            env["GIT_ALLOW_PROTOCOL"] = "none"     # a missing blob is an error, not a fetch
        # Give up on a stalled connection long before the overall limit.
        slow = ("-c", "http.lowSpeedLimit=1000", "-c", "http.lowSpeedTime=20")
        try:
            done = subprocess.run(
                ("git", *slow, "--git-dir", str(repo), *args), stdin=subprocess.DEVNULL,
                capture_output=True, timeout=_TIMEOUT_S, env=env, check=False)
        except (OSError, subprocess.SubprocessError) as exc:
            msg = f"git {args[0]} did not finish: {exc}"
            raise CernLibraryError(msg) from exc
        if done.returncode:
            said = done.stderr.decode("utf-8", "replace").strip().splitlines()
            msg = f"git {args[0]} failed: {said[-1] if said else done.returncode}"
            raise CernLibraryError(msg)
        return done.stdout

    def _download(self) -> None:
        """Get the commit and its directory listings, no file contents. Built
        beside its place and moved there whole, so that a second process, or a
        cut connection, never leaves half a repository."""
        ok, why = self.available()
        if not ok:
            raise CernLibraryError(why)
        with _writing(self.root):
            self.root.mkdir(parents=True, exist_ok=True)
            self._download_beside()

    def _download_beside(self) -> None:
        with tempfile.TemporaryDirectory(dir=self.root, ignore_cleanup_errors=True) as tmp:
            new = Path(tmp) / "library.git"
            self._git(new, "init", "--quiet", "--bare")
            self._git(new, "remote", "add", "origin", self.url)
            self._git(new, "fetch", "--quiet", "--depth", "1", "--filter=blob:none",
                      "origin", self.commit)
            try:
                new.rename(self._repo)
            except OSError:
                if not os.path.isdir(self._repo):  # not somebody else's equal copy
                    raise

    def read(self, rel: str) -> bytes:
        when, why = _failed.get(self.url, (float("-inf"), ""))
        if not self.offline and time.monotonic() - when < _RETRY_AFTER_S:
            cached = PinnedCommit(self.root.parent, url=self.url, commit=self.commit,
                                  offline=True)
            try:
                return cached.read(rel)
            except _NotInLibraryError:
                raise
            except CernLibraryError as exc:
                msg = f"{why} (not tried again within {_RETRY_AFTER_S // 60} minutes)"
                raise CernLibraryError(msg) from exc
        try:
            if not os.path.isdir(self._repo):
                self._download()
            blob = self._blob_of(rel)
            return self._git(self._repo, "cat-file", "blob", blob)
        except CernLibraryError as exc:
            if not self.offline and not isinstance(exc, (_NotInLibraryError, _CacheError)):
                _failed[self.url] = (time.monotonic(), str(exc))
            raise

    def _blob_of(self, rel: str) -> str:
        """The hash of a file, from the listings: no download, so a file that is
        not in the library is told from a network that is not there."""
        # "100644 blob <hash>\t<path>", or nothing; a git that fails is another matter
        entry = self._git(self._repo, "ls-tree", "-z", self.commit, "--", rel).split()
        if len(entry) < 3 or entry[1] != b"blob":
            msg = f"CERN's library at {self.commit[:8]} has no file {rel!r}"
            raise _NotInLibraryError(msg)
        return entry[2].decode()

    def index(self) -> Path:
        """SQLite needs a real file."""
        path = self.root / _INDEX
        if not os.path.isfile(path):
            data = self.read(_INDEX)
            with _writing(self.root), tempfile.TemporaryDirectory(
                    dir=self.root, ignore_cleanup_errors=True) as tmp:
                new = Path(tmp) / _INDEX
                new.write_bytes(data)
                new.replace(path)
        return path


def open_library(*, offline: bool = False) -> LocalClone | PinnedCommit | None:
    """The library to read, or ``None`` when ``$SILKREIN_CERN_LIB`` is ``off``."""
    said = os.environ.get(ENV_VAR, "").strip()
    if said.lower() == "off":
        return None
    return LocalClone(Path(said).expanduser()) if said else PinnedCommit(offline=offline)


@functools.lru_cache(maxsize=2)
def _rows(path: str, _mtime_ns: int) -> tuple[CernRow, ...]:
    out = []
    with closing(sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)) as con:
        con.row_factory = sqlite3.Row
        tables = [n for (n,) in con.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
        for table in tables:
            quoted = table.replace('"', '""')
            for row in con.execute(f'SELECT * FROM "{quoted}"'):
                # CERN's own server paths stay out of what we write.
                got = {k: str(row[k]).strip() for k in row.keys()  # noqa: SIM118 — a sqlite3.Row
                       if row[k] is not None and k not in ("HelpURL", "Datasheet")}
                status = got.get("Status", "")
                out.append(CernRow(
                    table=table, key=got.get("Part Number", ""),
                    mpn=got.get("Manufacturer Part Number", ""),
                    manufacturer=got.get("Manufacturer", ""),
                    symbol=got.get("LibSymbol", ""), footprint=got.get("LibFootprint", ""),
                    status="" if status == "None" else status,
                    description=got.get("Part Description", ""),
                    fields=tuple((k, v) for k, v in got.items() if v)))
    return tuple(out)


def index_rows(library: LocalClone | PinnedCommit) -> tuple[CernRow, ...]:
    """Every entry of the index."""
    path = library.index()
    try:
        return _rows(str(path), path.stat().st_mtime_ns)
    except (sqlite3.Error, OSError) as exc:
        msg = f"CERN's index {path} cannot be read: {exc}"
        raise CernLibraryError(msg) from exc


_BAD_NAME = re.compile(r"[/\\\x00-\x1f]|^\.{1,2}$|^$")


def item_path(lib_id: str, *, symbol: bool) -> str:
    """The library file of ``Library:Name``, relative to the library's root. The
    id is data from the index: one that is not two plain names is refused."""
    lib, _, name = lib_id.partition(":")
    # A symbol's name is looked up inside the file, so only its library is a path.
    if _BAD_NAME.search(lib) or (_BAD_NAME.search(name) and not (symbol and name)):
        msg = f"CERN's index names {lib_id!r}, which is no library and item"
        raise CernLibraryError(msg)
    return f"SchLib/{lib}.kicad_sym" if symbol else f"PcbLib/{lib}.pretty/{name}.kicad_mod"


__all__ = [
    "COMMIT", "ENV_VAR", "LICENSE", "URL", "CernLibraryError", "CernRow", "LocalClone",
    "PinnedCommit", "index_rows", "item_path", "open_library",
]

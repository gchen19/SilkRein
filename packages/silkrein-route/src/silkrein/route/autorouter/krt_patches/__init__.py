"""SilkRein's changes to KiCadRoutingTools, as patch files (#908).

SilkRein pins the official KRT and carries its few engine changes here, one
``<KRT version>/NN-name.patch`` per topic, instead of a fork. A patch goes away when
upstream has the fix. ``README.md`` beside this file says what each is for and how to
move to a new KRT version.

Standard library only, and importable by path: ``.github/provision_krt.py`` and the
``setup-krt`` action run it before anything is installed. By hand::

    python <this file> status  <krt tree>
    python <this file> apply   <krt tree>
    python <this file> unapply <krt tree>
    python <this file> commit  <krt clone>                          # one commit each
    python <this file> export  <krt clone> <base ref> <out dir>     # a new series

``apply`` leaves a stamp in the tree with the SHA-256 of every file it changed, so
"patched", "not patched" and "edited by hand" can be told apart without git history.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path

try:
    import fcntl
except ImportError:                          # Windows: two runs at once are not guarded
    fcntl = None

HERE = Path(__file__).resolve().parent
STAMP = ".silkrein-patches.json"

#: ``status()["state"]``. APPLIED and NOT_NEEDED are the good ones.
APPLIED, NOT_APPLIED, NOT_NEEDED, EDITED, STALE = (
    "applied", "not_applied", "no_patches_for_this_version", "edited_by_hand", "stale")

_DIFF = re.compile(r"^diff --git a/(.+?) b/(.+)$", re.MULTILINE)
_TRAILER = re.compile(r"^[A-Z][a-z]*(?:-[A-Za-z]+)+: .*\n?", re.MULTILINE)


class PatchError(RuntimeError):
    """The patches cannot be applied to, or taken off, this tree."""


class EditedError(PatchError):
    """Because somebody's own changes are in the way."""


def tree_version(tree: Path) -> str | None:
    try:
        return (Path(tree) / "VERSION").read_text().strip() or None
    except OSError:
        return None


def series(version: str | None, root: Path = HERE) -> list[Path]:
    """The patches for one KRT version, in order; empty when there are none."""
    return sorted((root / version).glob("*.patch")) if version else []


def shipped_versions(root: Path = HERE) -> list[str]:
    """The KRT versions this package has patches for."""
    return sorted({p.parent.name for p in root.glob("*/*.patch")})


def pin_is_ready(state: dict, root: Path = HERE) -> bool:
    """Is the PINNED KRT in the state SilkRein was tested with? A pin moved to a version
    nobody wrote a series for is not: it would run unpatched and say nothing."""
    return state["state"] == APPLIED or (state["state"] == NOT_NEEDED
                                         and not shipped_versions(root))


def _digest(patches: list[Path]) -> str:
    h = hashlib.sha256()
    for p in patches:
        h.update(p.name.encode() + b"\0" + p.read_bytes())
    return h.hexdigest()


def _touched(patches: list[Path]) -> list[str]:
    return sorted({name for p in patches for m in _DIFF.finditer(p.read_text())
                   for name in m.groups()})


def _hashes(tree: Path, names: list[str]) -> dict[str, str | None]:
    return {n: hashlib.sha256((tree / n).read_bytes()).hexdigest()
            if (tree / n).is_file() else None for n in names}


def _git_apply(tree: Path, patch: Path, *flags: str) -> str | None:
    """``None`` when it worked, else git's message. The ceiling keeps git from finding
    a repository ABOVE a tree that is not one itself: it would then skip every file
    and still exit 0."""
    env = {**os.environ, "GIT_CEILING_DIRECTORIES": str(tree.resolve().parent)}
    p = subprocess.run(["git", "apply", *flags, str(patch)], cwd=tree, env=env,
                       stdin=subprocess.DEVNULL, capture_output=True, text=True,
                       timeout=120, check=False)
    return None if p.returncode == 0 else (p.stderr or p.stdout).strip()


def _read_stamp(tree: Path) -> dict | None:
    try:
        got = json.loads((tree / STAMP).read_text())
    except (OSError, ValueError):
        return None
    return got if isinstance(got, dict) and isinstance(got.get("files"), dict) else None


@contextlib.contextmanager
def _locked(tree: Path) -> Iterator[None]:
    """One apply or unapply per tree at a time. The lock is on KRT's own VERSION file,
    so it leaves nothing behind."""
    path = tree / "VERSION"
    if fcntl is None or not path.is_file():
        yield
        return
    with path.open() as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        yield


def _committed(tree: Path, names: list[str]) -> set[str]:
    """Those of ``names`` that are in this checkout's own commit just as on disk."""
    dirty = _uncommitted(tree, names) if names else []
    if dirty is None:
        return set()
    p = subprocess.run(["git", "ls-files", "-z", "--", *names], cwd=tree,
                       stdin=subprocess.DEVNULL, capture_output=True, text=True,
                       timeout=60, check=False)
    return set(p.stdout.split("\0")) & set(names) - set(dirty)


def _hand_edited(tree: Path, stamp: dict) -> list[str]:
    """Files that are neither as the patches left them nor back as they were.

    ``git checkout .`` or ``git submodule update --force`` undoes patches without
    knowing about them; that is not somebody's work, and must not read as such."""
    originals = stamp.get("originals") or {}
    out = []
    for name, digest in sorted(stamp["files"].items()):
        path = tree / name
        data = path.read_bytes() if path.is_file() else None
        if data is not None and hashlib.sha256(data).hexdigest() == digest:
            continue
        text = originals.get(name)
        if data != (None if text is None else text.encode("utf-8")):
            out.append(name)
    # After a move to another commit a file is neither, and still nobody's work.
    uncommitted = _uncommitted(tree, out) if out else []
    return out if uncommitted is None else uncommitted


def _uncommitted(tree: Path, names: list[str]) -> list[str] | None:
    """Those of ``names`` that differ from this checkout's own commit, or ``None`` when
    the tree is no checkout of its own (a release archive)."""
    def git(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", *args], cwd=tree,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              timeout=60, check=False)
    top = git("rev-parse", "--show-toplevel")
    if top.returncode != 0 or Path(top.stdout.strip()).resolve() != tree.resolve():
        return None
    st = git("status", "--porcelain", "-z", "--no-renames", "--untracked-files=all", "--",
             *names)
    if st.returncode != 0:
        return None
    return sorted(e[3:] for e in st.stdout.split("\0") if e)


def status(tree: Path, root: Path = HERE) -> dict:
    """``{state, version, patches, detail}`` of a KRT tree. Reads only."""
    tree = Path(tree)
    version = tree_version(tree)
    patches = series(version, root)
    out = {"state": NOT_APPLIED, "version": version,
           "patches": [p.name for p in patches], "detail": ""}
    stamp = _read_stamp(tree)
    if stamp is not None:
        changed = _hand_edited(tree, stamp)
        if changed:
            out.update(state=EDITED, detail="changed since the patches were applied: "
                                            + ", ".join(changed))
        elif _hashes(tree, sorted(stamp["files"])) != stamp["files"]:
            out.update(state=STALE, detail="the patches were partly undone by git")
        elif stamp.get("digest") != _digest(patches):
            out.update(state=STALE, detail="another set of SilkRein patches is applied")
        else:
            out["state"] = APPLIED
    elif not patches:
        out["state"] = NOT_NEEDED
    return out


def _apply_series(where: Path, patches: list[Path], tree: Path) -> None:
    for p in patches:
        why = _git_apply(where, p)
        if why:
            message = f"{p.name} does not fit {tree}: {why}"
            raise PatchError(message)


def _try_series(tree: Path, patches: list[Path]) -> dict[str, bytes | None]:
    """The patched files, made on a copy. A patch that does not fit then stops the run
    before the real tree has been touched."""
    with tempfile.TemporaryDirectory(prefix="krt_patches_") as td:
        copy = Path(td)
        for name in _touched(patches):
            if (tree / name).is_file():
                (copy / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(tree / name, copy / name)
        _apply_series(copy, patches, tree)
        return {n: (copy / n).read_bytes() if (copy / n).is_file() else None
                for n in _touched(patches)}


def apply(tree: Path, root: Path = HERE) -> str:
    """Bring ``tree`` to the patched state; says what it did. All or nothing."""
    tree = Path(tree)
    with _locked(tree):
        return _apply(tree, root)


def _apply(tree: Path, root: Path) -> str:
    st = status(tree, root)
    if st["version"] is None:
        message = f"{tree} is not a KiCadRoutingTools checkout (no VERSION file)"
        raise PatchError(message)
    if st["state"] == APPLIED:
        return f"{len(st['patches'])} patches already applied"
    if st["state"] == NOT_NEEDED:
        return f"no patches for KRT {st['version']}"
    if st["state"] == EDITED:
        message = f"{tree}: {st['detail']}. Move that work elsewhere first"
        raise EditedError(message)
    if st["state"] == STALE:
        _unapply(tree)
    patches = series(st["version"], root)
    if not patches:
        return f"older patches removed; none for KRT {st['version']}"
    names = _touched(patches)
    # An edit the patches still fit over would be stamped as part of them, and every
    # later check would then call somebody's work our own.
    mine = _uncommitted(tree, names)
    if mine:
        message = (f"{tree}: uncommitted changes in files the patches change too: "
                   f"{', '.join(mine)}. Move that work elsewhere first. If none of it is "
                   f"yours: `git -C {tree} checkout . && git -C {tree} clean -fd`")
        raise EditedError(message)
    done = _try_series(tree, patches)
    kept = {n: (tree / n).read_bytes() if (tree / n).is_file() else None for n in names}
    try:
        # The stamp first, with what the files are GOING to be: a run killed half way
        # reads as stale, not as somebody's edits, and the next one finishes it.
        _write_stamp(tree, patches, done, kept)
        _restore(tree, done)
    except BaseException:
        _restore(tree, kept)
        (tree / STAMP).unlink(missing_ok=True)
        raise
    return f"applied {len(patches)} patches to KRT {st['version']}"


def _write_stamp(tree: Path, patches: list[Path], done: dict[str, bytes | None],
                 kept: dict[str, bytes | None]) -> None:
    """The stamp keeps the originals, so the patches can still be taken off after this
    package has moved on to another series."""
    text = {n: None if b is None else b.decode("utf-8") for n, b in kept.items()}
    tmp = tree / (STAMP + ".tmp")
    tmp.write_text(json.dumps({
        "about": "SilkRein's patches are applied to this tree; see silkrein.route."
                 "autorouter.krt_patches",
        "digest": _digest(patches), "patches": [p.name for p in patches],
        "files": {n: None if b is None else hashlib.sha256(b).hexdigest()
                  for n, b in done.items()}, "originals": text}))
    tmp.replace(tree / STAMP)


def _restore(tree: Path, originals: dict[str, bytes | None]) -> None:
    for name, data in originals.items():
        if data is None:
            (tree / name).unlink(missing_ok=True)
            continue
        path = tree / name
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".silkrein-tmp")    # never half a file
        tmp.write_bytes(data)
        if path.exists():
            shutil.copymode(path, tmp)
        tmp.replace(path)


def unapply(tree: Path) -> str:
    """Put back every file the patches changed. Refuses a tree edited since."""
    tree = Path(tree)
    with _locked(tree):
        return _unapply(tree)


def _unapply(tree: Path) -> str:
    stamp = _read_stamp(tree)
    if stamp is None:
        return "no patches applied"
    changed = _hand_edited(tree, stamp)
    if changed:
        message = (f"{tree}: changed since the patches were applied, not touching it: "
                   + ", ".join(changed))
        raise EditedError(message)
    # Only what still is as the patches left it: git has already put back the rest. And
    # not a file of the commit now checked out, such as a KRT that took our patch.
    now = _hashes(tree, sorted(stamp["files"]))
    ours = [n for n in stamp["files"] if now[n] == stamp["files"][n]]
    theirs = _committed(tree, ours)
    _restore(tree, {n: None if stamp["originals"][n] is None
                    else stamp["originals"][n].encode("utf-8")
                    for n in ours if n not in theirs})
    (tree / STAMP).unlink()
    return f"took {len(stamp.get('patches') or [])} patches off"


def _slug(subject: str) -> str:
    words = re.sub(r"[^a-z0-9]+", " ", subject.lower()).split()
    while len("-".join(words)) > 60:
        words.pop()
    return "-".join(words)


def commit_each(clone: Path, root: Path = HERE) -> list[str]:
    """One commit per patch on a clean clone, ready to be rebased onto a new version."""
    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=clone,
                       stdin=subprocess.DEVNULL, capture_output=True, text=True,
                       timeout=120, check=True)
    patches = series(tree_version(clone), root)
    names = _touched(patches)
    if _uncommitted(clone, names) != [] or (clone / STAMP).exists():
        message = f"{clone} is not a clean git checkout"
        raise PatchError(message)
    for p in patches:
        _apply_series(clone, [p], clone)
        git("add", "--", *_touched([p]))
        git("commit", "-q", "-m", p.read_text().split("\n---\n", 1)[0])
    return [p.name for p in patches]


def export(clone: Path, base: str, out: Path) -> list[Path]:
    """Write each commit of ``base..HEAD`` in ``clone`` as one patch file: its message,
    without trailer lines, then its diff. Replaces the ``*.patch`` files in ``out``."""
    def git(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=clone,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              timeout=120, check=True).stdout
    commits = git("rev-list", "--reverse", f"{base}..HEAD").split()
    if STAMP in git("log", "--format=", "--name-only", f"{base}..HEAD").split():
        message = f"a commit after {base} holds {STAMP}; use `commit`, not `apply`"
        raise PatchError(message)
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.patch"):
        old.unlink()
    written = []
    for i, sha in enumerate(commits, 1):
        message = _TRAILER.sub("", git("show", "-s", "--format=%B", sha)).strip()
        # Spelled out: a reader's own git settings must not change the files.
        diff = git("show", "--format=", "--no-color", "--no-ext-diff", "--full-index",
                   "--no-renames", "--src-prefix=a/", "--dst-prefix=b/", "-U3", sha)
        path = out / f"{i:02d}-{_slug(message.splitlines()[0])}.patch"
        path.write_text(f"{message}\n\n---\n{diff.lstrip()}")
        written.append(path)
    return written


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("status", "apply", "unapply", "commit"):
        sub.add_parser(name).add_argument("tree", type=Path)
    ex = sub.add_parser("export")
    ex.add_argument("clone", type=Path)
    ex.add_argument("base")
    ex.add_argument("out", type=Path)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "export":
            print("\n".join(p.name for p in export(a.clone, a.base, a.out)))
        elif a.cmd == "commit":
            print("\n".join(commit_each(a.tree)))
        elif a.cmd == "status":
            st = status(a.tree)
            print(json.dumps(st, indent=1))
            return 0 if st["state"] in (APPLIED, NOT_NEEDED) else 1
        else:
            print({"apply": apply, "unapply": unapply}[a.cmd](a.tree))
    except PatchError as exc:
        print(f"krt_patches: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

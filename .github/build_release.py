#!/usr/bin/env python3
"""Build the distributions of a release and check the files themselves (#892).

    python .github/build_release.py --out dist                # a rehearsal
    python .github/build_release.py --out dist --tag v0.0.2   # what publish.yml runs

Every package has its own version and a release may leave some unchanged, so only
versions that PyPI does not have yet are built (``--all`` builds every one). Each gets
an sdist and a wheel made from that sdist. The script fails when:

* ``--tag`` is not ``v`` plus the version of the ``silkrein`` bundle;
* a package whose version PyPI already has is not what the last release tag with that
  version has (#949). It would be left out, and the bundle would pin the old copy. A
  rehearsal of a release (``--all``, bundle version not on PyPI yet) checks this too;
* a built file has another name or version than its ``pyproject.toml``;
* a built file lacks ``LICENSE``, ``NOTICE`` or ``THIRD_PARTY_NOTICES.md``, or has a
  text that differs from the one at the repo root;
* ``CHANGELOG.md`` has no section for the release;
* ``twine check --strict`` finds metadata PyPI would refuse.

Only ``packages/*`` is ever built. ``kicad_mcp/`` is not: ``kicad-mcp`` on PyPI is
another project. Needs ``uv``, the network and a full clone with its tags. The next step is
``check_standalone_install.py <out>/*.whl``, which starts the server from these files.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tarfile
import urllib.error
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from version_ratchet import BUNDLE, GitReader, Project, WorktreeReader, load_tree, vtuple

REPO = Path(__file__).resolve().parents[1]
LICENCE_FILES = ("LICENSE", "NOTICE", "THIRD_PARTY_NOTICES.md")
TWINE = "twine@7.0.0"


def on_pypi(name: str, version: str) -> bool:
    try:
        with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{version}/json", timeout=30):
            return True
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return False
        raise


def release_notes(version: str, changelog: str) -> str:
    """The body of the ``## [version]`` section, or ``""``."""
    m = re.search(rf"^## \[{re.escape(version)}\][^\n]*\n(.*?)(?=^## \[|\Z)", changelog,
                  re.MULTILINE | re.DOTALL)
    return m.group(1).strip() if m else ""


def members(path: Path) -> dict[str, bytes]:
    """The metadata and licence files of a wheel or an sdist, by base name."""
    wanted = {*LICENCE_FILES, "METADATA", "PKG-INFO"}
    out: dict[str, bytes] = {}
    if path.suffix == ".whl":
        with zipfile.ZipFile(path) as z:
            for n in z.namelist():
                base = n.rsplit("/", 1)[-1]
                if base in wanted and ".dist-info/" in n:
                    out[base] = z.read(n)
        return out
    with tarfile.open(path) as t:
        for m in t.getmembers():
            if m.isfile() and m.name.count("/") == 1 and (base := m.name.split("/")[1]) in wanted:
                out[base] = t.extractfile(m).read()
    return out


def check_file(path: Path, project: Project) -> list[str]:
    got = members(path)
    meta = got.get("METADATA", got.get("PKG-INFO", b"")).decode().split("\n\n", 1)[0]
    out = [f"{path.name}: no `{line}`" for line in
           (f"Name: {project.name}", f"Version: {project.version}")
           if line not in meta.splitlines()]
    out += [f"{path.name}: {n} is missing or differs from the one at the repo root"
            for n in LICENCE_FILES if got.get(n) != (REPO / n).read_bytes()]
    return out


def _git(*args: str) -> list[str]:
    return subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True,
                          check=True).stdout.splitlines()


def earlier_releases(release: str) -> list[str]:
    """The release tags in the history of HEAD, the newest first, without ``release`` itself."""
    tags = [t for t in _git("tag", "--merged", "HEAD") if re.fullmatch(r"v\d+\.\d+\.\d+", t)]
    return sorted((t for t in tags if t != f"v{release}"), key=lambda t: vtuple(t[1:]),
                  reverse=True)


def differing_files(package: Path, tag: str) -> list[str]:
    """The tracked files of ``package`` (relative to the repo root) that differ from ``tag``. A
    link ships what it points to, so for the licence files that is the one at the root."""
    links = [REPO / row.split("\t", 1)[1] for row in _git("ls-files", "-s", "--", str(package))
             if row.startswith("120000 ")]
    behind = {str(p.resolve().relative_to(REPO.resolve())) for p in links}
    return _git("diff", "--name-only", tag, "--", str(package), *sorted(behind))


def changed_without_bump(projects: dict[str, Project], have: dict[str, bool],
                         release: str) -> list[str]:
    """One line for every package that PyPI has under this version and that is not shown to be
    the same as in the last release with that version (#949)."""
    trees = {tag: load_tree(GitReader(REPO, tag))[0] for tag in earlier_releases(release)}
    out = []
    for name in sorted(n for n in projects if have[n]):
        p = projects[name]
        tag = next((t for t, tree in trees.items()
                    if name in tree and tree[name].version == p.version), None)
        if tag is None:
            out.append(f"{name}: PyPI has {p.version}, but no earlier release tag here does, so "
                       "nothing shows that it is this code. Fetch the tags, or raise its version")
            continue
        files = differing_files(Path(p.where).parent, tag)
        if files and set(files) <= set(LICENCE_FILES):
            # Only the root licence files moved: said, not refused, until the owner decides
            # whether a notice edit alone raises every package's version (#949).
            print(f"build_release: warning: {name} {p.version} is on PyPI with older "
                  f"{', '.join(files)}; raise its version to ship them", file=sys.stderr)
        elif files:
            more = f" and {len(files) - 3} more" if len(files) > 3 else ""
            out.append(f"{name}: changed since {tag} but is still {p.version}, which PyPI has, so "
                       f"the release would leave it out. Raise its version. Changed: "
                       f"{', '.join(files[:3])}{more}")
    return out


def build(todo: list[Project], out: Path) -> list[str]:
    """Build ``todo`` into ``out``; what is wrong with the files."""
    problems = []
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda p: subprocess.run(
            ["uv", "build", "-q", "--out-dir", str(out), str((REPO / p.where).parent)],
            cwd=REPO, check=True), todo))
    for p in todo:
        files = sorted(out.glob(f"{p.name.replace('-', '_')}-{p.version}[-.]*"))
        if [f.suffix for f in files] != [".whl", ".gz"]:
            problems.append(f"{p.name}: expected a wheel and an sdist, got "
                            f"{[f.name for f in files]}")
        problems += [x for f in files for x in check_file(f, p)]
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, required=True, help="an empty or new directory")
    ap.add_argument("--tag", help="the release tag; it must match the bundle's version")
    ap.add_argument("--all", action="store_true", help="also build versions PyPI has")
    ap.add_argument("--notes", type=Path, help="write the changelog section here")
    args = ap.parse_args(argv)
    out = args.out.resolve()
    if out.exists() and any(out.iterdir()):
        sys.exit(f"build_release: {out} is not empty")

    projects, _ = load_tree(WorktreeReader(REPO))
    release = projects[BUNDLE].version
    notes = release_notes(release, (REPO / "CHANGELOG.md").read_text(encoding="utf-8"))
    problems = [] if notes else [f"CHANGELOG.md has no text under `## [{release}]`"]
    if args.tag and args.tag != f"v{release}":
        problems.append(f"the tag is {args.tag} but the release is {release}")
    names = sorted(projects)
    with ThreadPoolExecutor(4) as pool:
        have = dict(zip(names, pool.map(
            lambda n: on_pypi(n, projects[n].version), names), strict=True))
    if have[BUNDLE] and not args.all:
        problems.append(f"PyPI already has {BUNDLE} {release}")
    if not have[BUNDLE]:                 # else no release is being prepared: bumps come with it
        problems += changed_without_bump(projects, have, release)
    if not problems:
        problems = build([projects[n] for n in names if args.all or not have[n]], out)
    if not problems:
        built = sorted(str(f) for f in out.iterdir() if f.suffix in {".whl", ".gz"})
        if subprocess.run(["uvx", TWINE, "check", "--strict", *built], check=False).returncode:
            problems.append("twine check failed")
    for p in problems:
        print(f"build_release: {p}", file=sys.stderr)
    if problems:
        return 1
    if args.notes:
        args.notes.write_text(notes + "\n", encoding="utf-8")
    print(f"build_release: release {release}, {len(built)} files; already on PyPI: "
          f"{', '.join(n for n in names if have[n]) or 'none'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

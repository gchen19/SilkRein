#!/usr/bin/env python3
"""Build the distributions of a release and check the files themselves (#892).

    python .github/build_release.py --out dist                # a rehearsal
    python .github/build_release.py --out dist --tag v0.0.2   # what publish.yml runs

Every package has its own version and a release may leave some unchanged, so only
versions that PyPI does not have yet are built (``--all`` builds every one). Each gets
an sdist and a wheel made from that sdist. The script fails when:

* ``--tag`` is not ``v`` plus the version of the ``silkrein`` bundle;
* a built file has another name or version than its ``pyproject.toml``;
* a built file lacks ``LICENSE``, ``NOTICE`` or ``THIRD_PARTY_NOTICES.md``, or has a
  text that differs from the one at the repo root;
* ``CHANGELOG.md`` has no section for the release;
* ``twine check --strict`` finds metadata PyPI would refuse.

Only ``packages/*`` is ever built. ``kicad_mcp/`` is not: ``kicad-mcp`` on PyPI is
another project. Needs ``uv`` and the network. The next step is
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
from version_ratchet import BUNDLE, Project, WorktreeReader, load_tree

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
    with ThreadPoolExecutor(4) as pool:
        names = sorted(projects)
        have = dict(zip(names, pool.map(
            lambda n: not args.all and on_pypi(n, projects[n].version), names), strict=True))
        if have[BUNDLE]:
            problems.append(f"PyPI already has {BUNDLE} {release}")
        if not problems:
            todo = [projects[n] for n in names if not have[n]]
            list(pool.map(lambda p: subprocess.run(
                ["uv", "build", "-q", "--out-dir", str(out), str((REPO / p.where).parent)],
                cwd=REPO, check=True), todo))
            for p in todo:
                files = sorted(out.glob(f"{p.name.replace('-', '_')}-{p.version}[-.]*"))
                if [f.suffix for f in files] != [".whl", ".gz"]:
                    problems.append(f"{p.name}: expected a wheel and an sdist, got "
                                    f"{[f.name for f in files]}")
                problems += [x for f in files for x in check_file(f, p)]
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

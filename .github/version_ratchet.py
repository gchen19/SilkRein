#!/usr/bin/env python3
"""Version ratchet (SR-3086, epic SR-3084): package versions and the release move together.

Every ``silkrein-*`` package under ``packages/`` has its own version; the
``silkrein`` bundle's version is the release version, and it bumps whenever a
package bumps, by at least as much. ``packages/VERSIONING.md`` is the rule; this
script checks the parts of it that the files can show:

  * every package's ``silkrein-*`` dependencies are allowed by its layer
    (``ALLOWED`` in ``layer_ratchet.py``) and each ``~=`` range admits the
    dependency's current version;
  * the bundle pins every package with ``==`` its current version, and nothing
    else of the ``silkrein-*`` kind;
  * ``kicad-mcp`` (``kicad_mcp/pyproject.toml``) carries the release version;
  * against the merge base (packages new on this branch are skipped): no version
    went down (but for :data:`FIRST_RELEASE`), and when any package's version
    changed, the release bumped by at least the same significance (breaking >
    addition > fix).

The files are read with a small regex parser, not ``tomllib``, so the script
runs on every Python the CI venv might have.

    python .github/version_ratchet.py                  # what CI runs (vs origin/main)
    python .github/version_ratchet.py --vs-base <ref>
    python .github/version_ratchet.py --report         # every package and its version

Exit status: 0 clean, 1 a rule broken, 2 the base could not be read.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from layer_ratchet import ALLOWED

REPO_ROOT = Path(__file__).resolve().parents[1]
BUNDLE = "silkrein"
LEGACY_PYPROJECT = "kicad_mcp/pyproject.toml"
PREFIX = "silkrein-"

_PROJECT = re.compile(r"^\[project\]\s*$(.*?)(?=^\[|\Z)", re.MULTILINE | re.DOTALL)
_DEPS = re.compile(r"^dependencies\s*=\s*\[(.*?)\]", re.MULTILINE | re.DOTALL)
_VERSION = re.compile(r"^(\d+)\.(\d+)\.(\d+)")
_REQ = re.compile(r"^\s*(silkrein(?:-[a-z0-9]+)?)\s*(==|~=)\s*([0-9][0-9.]*)\s*$")

#: The one step down that is allowed (#892): the tree said 0.1.0 before anything was
#: published, and the first real release follows the 0.0.1 placeholders on PyPI. It
#: holds only when every package makes it at once.
FIRST_RELEASE = ("0.1.0", "0.0.2")

FIX, ADDITION, BREAKING = 1, 2, 3
_LEVEL_NAME = {FIX: "fix", ADDITION: "addition", BREAKING: "breaking"}


class Project:
    def __init__(self, name: str, version: str, deps: list[str], where: str):
        self.name, self.version, self.deps, self.where = name, version, deps, where


def parse_pyproject(text: str, where: str) -> Project | None:
    table = _PROJECT.search(text)
    if not table:
        return None
    body = table.group(1)
    name = re.search(r'^name\s*=\s*"([^"]+)"', body, re.MULTILINE)
    version = re.search(r'^version\s*=\s*"([^"]+)"', body, re.MULTILINE)
    if not (name and version):
        return None
    deps_m = _DEPS.search(body)
    deps = re.findall(r'"([^"]+)"', deps_m.group(1)) if deps_m else []
    return Project(name.group(1), version.group(1), deps, where)


def vtuple(v: str) -> tuple[int, int, int]:
    m = _VERSION.match(v)
    if not m:
        raise ValueError(f"not a X.Y.Z version: {v!r}")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def significance(old: str, new: str) -> int:
    """How big a bump ``old -> new`` is, by meaning: 0 none, else FIX..BREAKING.

    From 1.0: major breaking, minor addition, patch fix. In 0.x a minor is
    breaking and a patch covers additions and fixes, so it counts as ADDITION
    (the most it can mean). Reaching 1.0 is breaking.
    """
    a, b = vtuple(old), vtuple(new)
    if b <= a:
        return 0
    if a[0] >= 1:
        if b[0] != a[0]:
            return BREAKING
        return ADDITION if b[1] != a[1] else FIX
    if b[0] != a[0] or b[1] != a[1]:
        return BREAKING
    return ADDITION


def admits(spec_op: str, spec_v: str, version: str) -> bool:
    """Whether ``<op> <spec_v>`` admits ``version`` (only ``==`` and ``~=``)."""
    v = vtuple(version)
    parts = [int(x) for x in spec_v.split(".")]
    if spec_op == "==":
        return v[:len(parts)] == tuple(parts) and len(parts) >= 3
    # ~= X.Y.Z  ->  >= X.Y.Z, == X.Y.*
    if len(parts) < 2:
        return False
    return v >= tuple([*parts, 0, 0][:3]) and list(v[:len(parts) - 1]) == parts[:-1]


def _layer(dist: str) -> str:
    return "server" if dist == BUNDLE else dist[len(PREFIX):]


def load_tree(read) -> tuple[dict[str, Project], Project | None]:
    """``({name: Project}, legacy)`` from a reader ``read(relpath) -> text | None``
    and a lister of ``packages/*/pyproject.toml`` (``read.listing``)."""
    projects: dict[str, Project] = {}
    for rel in read.listing():
        text = read(rel)
        p = parse_pyproject(text, rel) if text is not None else None
        if p:
            projects[p.name] = p
    legacy_text = read(LEGACY_PYPROJECT)
    legacy = parse_pyproject(legacy_text, LEGACY_PYPROJECT) if legacy_text else None
    return projects, legacy


class WorktreeReader:
    def __init__(self, root: Path):
        self.root = root

    def __call__(self, rel: str) -> str | None:
        p = self.root / rel
        return p.read_text(encoding="utf-8") if p.is_file() else None

    def listing(self) -> list[str]:
        return sorted(str(p.relative_to(self.root))
                      for p in self.root.glob("packages/*/pyproject.toml"))


class GitReader:
    def __init__(self, root: Path, ref: str):
        self.root, self.ref = root, ref

    def _git(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", *args], cwd=self.root, capture_output=True,
                              text=True, check=False)

    def __call__(self, rel: str) -> str | None:
        proc = self._git("show", f"{self.ref}:{rel}")
        return proc.stdout if proc.returncode == 0 else None

    def listing(self) -> list[str]:
        proc = self._git("ls-tree", "-r", "--name-only", self.ref, "--", "packages")
        if proc.returncode != 0:
            return []
        return sorted(n for n in proc.stdout.splitlines()
                      if re.fullmatch(r"packages/[^/]+/pyproject\.toml", n))


def check_tree(projects: dict[str, Project], legacy: Project | None) -> list[str]:
    """Rules that one tree must satisfy on its own."""
    out: list[str] = []
    if not projects:
        return out
    bundle = projects.get(BUNDLE)
    if bundle is None:
        return [f"packages/: no `{BUNDLE}` bundle package"]
    for p in projects.values():
        try:
            vtuple(p.version)
        except ValueError as e:
            out.append(f"{p.where}: {e}")
    if out:
        return out
    pins: dict[str, tuple[str, str]] = {}
    for p in projects.values():
        layer = _layer(p.name)
        if p.name != BUNDLE and layer not in ALLOWED:
            out.append(f"{p.where}: `{p.name}` is not a package in layer_ratchet's table")
            continue
        for dep in p.deps:
            m = _REQ.match(dep)
            if not m:
                if dep.lstrip().startswith(PREFIX) or dep.strip().startswith(BUNDLE):
                    out.append(f"{p.where}: `{dep}` — pin silkrein packages with "
                               "`==` (the bundle) or `~=` (between packages)")
                continue
            dname, op, spec = m.groups()
            target = projects.get(dname)
            if target is None:
                out.append(f"{p.where}: depends on `{dname}`, which is not in packages/")
                continue
            if p.name == BUNDLE:
                pins[dname] = (op, spec)
                continue
            if _layer(dname) not in ALLOWED.get(layer, frozenset()):
                out.append(f"{p.where}: `{p.name}` may not depend on `{dname}` "
                           f"({layer} may import only: "
                           f"{', '.join(sorted(ALLOWED[layer])) or 'nothing'})")
            if op != "~=":
                out.append(f"{p.where}: `{dep}` — packages depend on each other "
                           "with `~=`, only the bundle pins with `==`")
            elif not admits(op, spec, target.version):
                out.append(f"{p.where}: `{dep}` does not admit {dname} "
                           f"{target.version}")
    for name, p in sorted(projects.items()):
        if name == BUNDLE:
            continue
        pin = pins.get(name)
        if pin is None:
            out.append(f"{bundle.where}: the bundle does not pin `{name}` "
                       f"(add `\"{name} == {p.version}\"`)")
        elif pin[0] != "==" or pin[1] != p.version:
            out.append(f"{bundle.where}: pins `{name} {pin[0]} {pin[1]}` but the "
                       f"package is {p.version} — pin `== {p.version}`")
    if legacy is not None and legacy.version != bundle.version:
        out.append(f"{LEGACY_PYPROJECT}: kicad-mcp is {legacy.version} but the release "
                   f"({BUNDLE}) is {bundle.version} — they carry the same number")
    return out


def is_first_release(base: dict[str, Project], head: dict[str, Project]) -> bool:
    """Whether this branch is the :data:`FIRST_RELEASE` step, for every package."""
    before, after = FIRST_RELEASE
    return (bool(base) and base.keys() == head.keys()
            and {p.version for p in base.values()} == {before}
            and {p.version for p in head.values()} == {after})


def check_bumps(base: dict[str, Project], head: dict[str, Project]) -> list[str]:
    """Rules between the merge base and this branch."""
    if is_first_release(base, head):
        return []
    out: list[str] = []
    need, why = 0, []
    for name, h in sorted(head.items()):
        b = base.get(name)
        if b is None:
            continue
        try:
            if vtuple(h.version) < vtuple(b.version):
                out.append(f"{h.where}: {name} went down, {b.version} -> {h.version}")
                continue
            sig = significance(b.version, h.version)
        except ValueError:
            continue                                   # check_tree reports it
        if name != BUNDLE and sig:
            need = max(need, sig)
            why.append(f"{name} {b.version} -> {h.version} ({_LEVEL_NAME[sig]})")
    hb, bb = head.get(BUNDLE), base.get(BUNDLE)
    if need and hb is not None and bb is not None:
        got = significance(bb.version, hb.version)
        if got < need:
            out.append(f"{hb.where}: the release is {bb.version} -> {hb.version} "
                       f"({_LEVEL_NAME.get(got, 'no bump')}), but {'; '.join(why)} "
                       f"needs at least a {_LEVEL_NAME[need]} bump of the release")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--vs-base", default="origin/main")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--repo-root", type=Path, default=REPO_ROOT, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    root = args.repo_root

    head, legacy = load_tree(WorktreeReader(root))
    if args.report:
        for name, p in sorted(head.items(), key=lambda kv: (kv[0] != BUNDLE, kv[0])):
            print(f"{name:24} {p.version:10} {p.where}")
        if legacy:
            print(f"{legacy.name:24} {legacy.version:10} {legacy.where}")
        return 0

    proc = subprocess.run(["git", "merge-base", "HEAD", args.vs_base], cwd=root,
                          capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        print(f"version_ratchet: no merge base with {args.vs_base}: "
              f"{proc.stderr.strip()[:300]}", file=sys.stderr)
        return 2
    base, _ = load_tree(GitReader(root, proc.stdout.strip()))
    failures = check_tree(head, legacy) + check_bumps(base, head)
    if failures:
        print("version_ratchet: packages/VERSIONING.md is broken:\n", file=sys.stderr)
        print("\n".join(failures), file=sys.stderr)
        return 1
    bundle = head.get(BUNDLE)
    print(f"version_ratchet: ok — release {bundle.version if bundle else '(none)'}, "
          f"{max(len(head) - 1, 0)} packages.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

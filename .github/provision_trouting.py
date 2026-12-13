#!/usr/bin/env python3
"""Provision the PINNED Trouting router on this box — one command (SR-3283).

Trouting (https://github.com/TommyHolt/trouting, MIT) is one of ``autoroute``'s
``best`` arms. It reads and writes ``.kicad_pcb`` through KiCad's own ``pcbnew``
module, so it must run under KiCad's Python with numpy, scipy, shapely and
Pillow added — and KiCad's Linux AppImage Python ships without pip and ignores
``PYTHONPATH``. This script lays down everything the ``trouting`` router spec in
``packages/silkroute-route/src/silkroute/route/autorouter/external.py`` looks for
by default, so no env var is needed afterwards::

    $TROUTING_HOME (default ~/.local/opt/trouting)
      src/                 git checkout at PINNED_TROUTING_COMMIT
      src/trouting.py      the entry point        (spec: exe)
      deps/                cp<ver> wheels, unpacked for KiCad's Python
      bin/kboot.py         puts deps/ on sys.path, then runs the script / -c
      bin/trouting-python  launcher: <KiCad python> kboot.py "$@"  (spec: python)

What it does, in order:

1. Reads the pin (commit, URL) from ``external.py`` by parsing it, so the pin has
   one home and this script needs no kicad_mcp import.
2. Clones / fetches the repo and checks out the pinned commit. A checkout with
   local changes is refused (exit 2); ``--force`` discards them.
3. Finds a Python that imports ``pcbnew``: ``--kicad-python``, then
   ``$KICAD_BUNDLED_PYTHON``, then the paths ``autorouter/dsn.py`` probes.
4. Installs binary wheels matching THAT Python's version and platform into
   ``deps/`` with this interpreter's pip (``--target --only-binary``).
5. Pre-builds Trouting's C core (``trouting/core.c`` → ``_build/core-<hash>.so``)
   with the host compiler in a clean environment. Trouting would build it on
   first use itself, but from inside an AppImage Python the compiler can
   inherit the AppImage's ``LD_LIBRARY_PATH`` and fail to start.
6. Writes the launcher and verifies it: imports pcbnew + the four deps, and
   ``trouting.py --help`` exits 0.

Usage::

    kicad_mcp/.venv/bin/python .github/provision_trouting.py           # install / confirm
    kicad_mcp/.venv/bin/python .github/provision_trouting.py --check   # verify only

Exit codes: 0 = installed and verified; 1 = failed (or ``--check`` found it
missing / wrong); 2 = refused to touch a checkout with local changes.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
EXTERNAL_PY = REPO_ROOT / "packages/silkroute-route/src/silkroute/route/autorouter/external.py"
PIN_NAMES = ("PINNED_TROUTING_COMMIT", "PINNED_TROUTING_URL", "TROUTING_HOME_DEFAULT")
DEPS = ("numpy", "scipy", "shapely", "Pillow")
IMPORTS = "pcbnew, numpy, scipy, shapely, PIL"
#: the same candidates ``autorouter/dsn.py::find_kicad_python`` probes
KICAD_PYTHONS = (
    "/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3",
    "/usr/bin/python3",
    "/usr/local/bin/python3",
    "/opt/kicad/bin/python3",
    "~/.local/opt/kicad-10.0/usr/bin/python3",
    "~/.local/opt/kicad-10.0/usr/bin/python3.11",
    "/snap/kicad/current/usr/bin/python3",
)

KBOOT = '''"""Trouting bootstrap (written by .github/provision_trouting.py): KiCad's
AppImage Python ignores PYTHONPATH, so put deps/ on sys.path here, then run
`-c CODE`, `-m MODULE` or a script exactly as python would."""
import os
import runpy
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "deps"))
args = sys.argv[1:]
if args[:1] == ["-c"]:
    sys.argv = ["-c", *args[2:]]
    exec(compile(args[1], "<string>", "exec"), {"__name__": "__main__"})
elif args[:1] == ["-m"]:
    sys.argv = [args[1], *args[2:]]
    runpy.run_module(args[1], run_name="__main__", alter_sys=True)
elif args:
    sys.argv = args
    sys.path.insert(0, os.path.dirname(os.path.abspath(args[0])))
    runpy.run_path(args[0], run_name="__main__")
else:
    sys.exit("usage: trouting-python (-c CODE | -m MODULE | SCRIPT) [ARGS...]")
'''


class PinError(ValueError):
    """The pin constants in ``external.py`` could not be read."""


def _log(msg: str) -> None:
    print(f"provision_trouting: {msg}", flush=True)


def read_pin(source: Path = EXTERNAL_PY) -> dict[str, str]:
    found: dict[str, str] = {}
    for node in ast.parse(source.read_text()).body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id in PIN_NAMES
                and isinstance(node.value, ast.Constant)):
            found[node.targets[0].id] = node.value.value
    if missing := [n for n in PIN_NAMES if n not in found]:
        msg = f"{source}: missing {missing}"
        raise PinError(msg)
    return found


def _run(argv: list[str], *, cwd: Path | None = None, env: dict | None = None,
         timeout: float = 600) -> subprocess.CompletedProcess:
    return subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True,
                          timeout=timeout, check=False)


def _clean_env() -> dict[str, str]:
    """This environment minus what an AppImage Python injects."""
    drop = {"LD_LIBRARY_PATH", "PYTHONHOME", "PYTHONPATH", "LD_PRELOAD"}
    return {k: v for k, v in os.environ.items() if k not in drop}


def checkout(src: Path, url: str, commit: str, *, force: bool, check_only: bool) -> int:
    if not (src / ".git").exists():
        if check_only:
            _log(f"no checkout at {src}")
            return 1
        src.parent.mkdir(parents=True, exist_ok=True)
        _log(f"cloning {url} → {src}")
        r = _run(["git", "clone", "--quiet", url, str(src)])
        if r.returncode:
            _log(f"git clone failed: {r.stderr.strip()}")
            return 1
    head = _run(["git", "rev-parse", "HEAD"], cwd=src).stdout.strip()
    dirty = _run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=src).stdout.strip()
    if head == commit and not dirty:
        _log(f"checkout at pinned {commit[:10]}")
        return 0
    if check_only:
        _log(f"checkout at {head[:10] or '?'}{' (modified)' if dirty else ''}, "
             f"pin is {commit[:10]}")
        return 1
    if dirty and not force:
        _log(f"{src} has local changes — refusing; --force discards them")
        return 2
    if _run(["git", "cat-file", "-e", f"{commit}^{{commit}}"], cwd=src).returncode:
        r = _run(["git", "fetch", "--quiet", "origin"], cwd=src)
        if r.returncode:
            _log(f"git fetch failed: {r.stderr.strip()}")
            return 1
    r = _run(["git", "checkout", "--quiet", "--force", "--detach", commit], cwd=src)
    if r.returncode:
        _log(f"git checkout {commit} failed: {r.stderr.strip()}")
        return 1
    _log(f"checked out pinned {commit[:10]}")
    return 0


def _has_pcbnew(py: str) -> bool:
    try:
        return _run([py, "-c", "import pcbnew"], timeout=120).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def find_kicad_python(explicit: str | None) -> str | None:
    cands = [explicit, os.environ.get("KICAD_BUNDLED_PYTHON"), *KICAD_PYTHONS]
    for c in filter(None, cands):
        p = Path(c).expanduser()
        if p.exists() and _has_pcbnew(str(p)):
            return str(p)
    return None


def python_tags(py: str) -> dict[str, str]:
    code = ("import sys, sysconfig, platform;"
            "print(f'{sys.version_info[0]}{sys.version_info[1]}');"
            "print(sysconfig.get_platform());print(platform.machine())")
    out = _run([py, "-c", code], timeout=120).stdout.split()
    if len(out) < 3:
        msg = f"could not read {py}'s version / platform"
        raise RuntimeError(msg)
    return {"ver": out[0], "platform": out[1], "machine": out[2]}


def pip_platforms(tags: dict[str, str]) -> list[str]:
    """pip ``--platform`` values for wheels this Python can load."""
    plat, machine = tags["platform"], tags["machine"]
    if plat.startswith("linux"):
        return [f"manylinux_2_{n}_{machine}" for n in (28, 27, 24, 17)] + [
            f"manylinux2014_{machine}"]
    return [plat.replace("-", "_").replace(".", "_")]


def install_deps(py: str, deps_dir: Path) -> int:
    tags = python_tags(py)
    tmp = deps_dir.with_name(deps_dir.name + ".new")
    shutil.rmtree(tmp, ignore_errors=True)
    argv = [sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
            "--target", str(tmp), "--only-binary=:all:", "--implementation", "cp",
            "--python-version", tags["ver"], "--abi", f"cp{tags['ver']}"]
    for plat in pip_platforms(tags):
        argv += ["--platform", plat]
    _log(f"installing {', '.join(DEPS)} for cp{tags['ver']} {tags['platform']} → {deps_dir}")
    r = _run([*argv, *DEPS], env=_clean_env(), timeout=1800)
    if r.returncode:
        _log(f"pip failed:\n{r.stderr.strip()[-2000:]}")
        shutil.rmtree(tmp, ignore_errors=True)
        return 1
    shutil.rmtree(deps_dir, ignore_errors=True)
    tmp.rename(deps_dir)
    return 0


def core_so(src: Path) -> Path:
    """Where Trouting looks for its compiled core (``trouting/core.py::_lib``)."""
    pkg = src / "trouting"
    data = b"".join((pkg / f).read_bytes() for f in ("core.c", "gpu.h"))
    h = hashlib.sha1(data.replace(b"\r\n", b"\n")).hexdigest()[:12]  # Trouting's own name
    ext = ".dylib" if sys.platform == "darwin" else ".so"
    return pkg / "_build" / f"core-{h}{ext}"


def build_core(src: Path) -> int:
    so = core_so(src)
    if so.exists():
        _log(f"core already built: {so.name}")
        return 0
    cc = next(filter(None, (shutil.which(c) for c in ("gcc", "cc", "clang"))), None)
    if cc is None:
        _log("no C compiler (gcc, cc or clang) to build Trouting's core")
        return 1
    so.parent.mkdir(parents=True, exist_ok=True)
    tmp = so.with_suffix(f".{os.getpid()}.tmp")
    base = [cc, "-O3", "-shared", "-fPIC", "-Wall", "-o", str(tmp),
            str(src / "trouting" / "core.c"), "-lm"]
    if sys.platform.startswith("linux"):
        base.append("-ldl")
    # Trouting itself tries -march=native first; keep the build portable to the
    # box's other CPUs only if that fails, as it does.
    r = _run([*base[:2], "-march=native", *base[2:]], env=_clean_env())
    if r.returncode:
        r = _run(base, env=_clean_env())
    if r.returncode:
        _log(f"core build failed:\n{r.stderr.strip()[-2000:]}")
        return 1
    tmp.replace(so)
    _log(f"built core {so.name}")
    return 0


def write_launcher(home: Path, kicad_py: str) -> Path:
    bindir = home / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    (bindir / "kboot.py").write_text(KBOOT)
    launcher = bindir / "trouting-python"
    launcher.write_text(
        "#!/bin/sh\n# written by .github/provision_trouting.py — KiCad's Python + deps/\n"
        f'exec "{kicad_py}" "$(dirname "$0")/kboot.py" "$@"\n')
    launcher.chmod(0o755)
    return launcher


def verify(home: Path) -> int:
    launcher = home / "bin" / "trouting-python"
    if not launcher.exists():
        _log(f"no launcher at {launcher}")
        return 1
    r = _run([str(launcher), "-c", f"import {IMPORTS}"], timeout=300)
    if r.returncode:
        _log(f"launcher cannot import {IMPORTS}:\n{(r.stderr or r.stdout).strip()[-1500:]}")
        return 1
    r = _run([str(launcher), str(home / "src" / "trouting.py"), "--help"], timeout=300)
    if r.returncode:
        _log(f"trouting.py --help failed:\n{(r.stderr or r.stdout).strip()[-1500:]}")
        return 1
    if not core_so(home / "src").exists():
        _log("core not built (Trouting would try to build it on first use)")
        return 1
    _log(f"verified: {launcher} imports {IMPORTS}; trouting.py runs")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true", help="verify only, change nothing")
    ap.add_argument("--force", action="store_true",
                    help="discard local changes in the checkout; reinstall deps")
    ap.add_argument("--kicad-python", help="a Python that imports pcbnew")
    ap.add_argument("--home", help="install root (default $TROUTING_HOME or the pin's default)")
    args = ap.parse_args(argv)
    try:
        pin = read_pin()
    except (OSError, PinError) as exc:
        _log(str(exc))
        return 1
    home = Path(args.home or os.environ.get("TROUTING_HOME")
                or pin["TROUTING_HOME_DEFAULT"]).expanduser()
    rc = checkout(home / "src", pin["PINNED_TROUTING_URL"], pin["PINNED_TROUTING_COMMIT"],
                  force=args.force, check_only=args.check)
    if rc or args.check:
        return rc or verify(home)
    kicad_py = find_kicad_python(args.kicad_python)
    if kicad_py is None:
        _log("no Python that imports pcbnew found — install KiCad, or pass --kicad-python "
             "(or set KICAD_BUNDLED_PYTHON)")
        return 1
    _log(f"KiCad Python: {kicad_py}")
    deps = home / "deps"
    if args.force or not deps.exists():
        rc = install_deps(kicad_py, deps)
        if rc:
            return rc
    else:
        _log(f"deps present in {deps} (--force reinstalls)")
    write_launcher(home, kicad_py)
    rc = build_core(home / "src")
    if rc:
        return rc
    rc = verify(home)
    if rc == 0 and home != Path(pin["TROUTING_HOME_DEFAULT"]).expanduser():
        _log(f"non-default home: export TROUTING={home / 'src' / 'trouting.py'} "
             f"TROUTING_PYTHON={home / 'bin' / 'trouting-python'}")
    return rc


if __name__ == "__main__":
    sys.exit(main())

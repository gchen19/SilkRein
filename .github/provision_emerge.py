#!/usr/bin/env python3
"""Provision the optional EMerge FEM engine for ``antenna_estimate`` (#612).

EMerge is GPL-2.0 and runs only as a separate process in an environment of its own.
Two packages its metadata asks for are AGPL and are never installed here:
``sparta-solver`` (EMerge solves with MKL Pardiso without it) and ``gmsh`` 5
(4.x is GPL-2.0-or-later). So EMerge goes in with ``--no-deps`` and its other
dependencies are named below. x86-64 Linux and Windows only: elsewhere EMerge has no
solver left once sparta is out.

Usage, about two minutes::

    python .github/provision_emerge.py           # install into ~/.local/opt/emerge
    python .github/provision_emerge.py --check   # verify only

``antenna_estimate`` looks there by itself; ``SILKROUTE_EMERGE_PYTHON`` overrides it.
Exit codes: 0 = installed and verified, 1 = not.
"""
from __future__ import annotations

import argparse
import platform
import subprocess
import sys
import venv
from pathlib import Path

HOME = Path.home() / ".local/opt/emerge"
PIN = "emerge==3.0.10"
DEPS = ("gmsh>=4.13,<5", "joblib>=1.5.1", "loguru>=0.7.3", "matplotlib>=3.8",
        "numpy>=2.2,<2.5", "pyvista>=0.45.2", "scipy>=1.14", "mkl!=2024.0",
        "emsutil>=1.1.3,<1.2", "msgpack>=1.1.2", "msgpack-numpy>=0.4.8", "psutil>=7.2.2")
VERIFY = """
import importlib.metadata as m
bad = {d.metadata["Name"] for d in m.distributions()} & {"sparta-solver", "corvid-solver"}
assert not bad, f"AGPL packages present: {bad}"
assert int(m.version("gmsh").split(".")[0]) < 5, "gmsh 5 is AGPL"
import emerge
assert emerge.solvers.Pardiso, "no Pardiso solver"
from emerge._emerge.solvers.pardiso import load_mkl
load_mkl()
print("emerge", m.version("emerge"), "gmsh", m.version("gmsh"), "MKL Pardiso loads")
"""


def python_in(home: Path) -> Path:
    return home / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


def verify(home: Path) -> bool:
    exe = python_in(home)
    if not exe.is_file():
        print(f"no EMerge at {home}")
        return False
    r = subprocess.run([str(exe), "-I", "-c", VERIFY], capture_output=True, text=True, check=False)
    print((r.stdout if r.returncode == 0 else r.stderr).strip()[-600:])
    return r.returncode == 0


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--check", action="store_true", help="verify only")
    ap.add_argument("--home", type=Path, default=HOME, help="where the environment goes")
    args = ap.parse_args()
    if args.check:
        return 0 if verify(args.home) else 1
    if platform.machine().lower() not in ("x86_64", "amd64") or sys.platform == "darwin":
        print("EMerge without its AGPL solver needs MKL, which is x86-64 Linux or Windows only")
        return 1
    venv.create(args.home, with_pip=True)
    pip = [str(python_in(args.home)), "-m", "pip", "install", "-q", "--only-binary", ":all:"]
    subprocess.run([*pip, *DEPS], check=True)
    subprocess.run([*pip, "--no-deps", PIN], check=True)
    if not verify(args.home):
        return 1
    print(f"python: {python_in(args.home)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

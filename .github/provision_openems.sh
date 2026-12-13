#!/usr/bin/env bash
# Build openEMS + CSXCAD (no GUI) at a pinned openEMS-Project commit into
# PREFIX, then install their Python bindings into the given venv.
#
#   .github/provision_openems.sh PREFIX VENV_PYTHON
#
# The bindings are Cython packages built against the compiled libraries, so
# they cannot come from PyPI. The heavy workflow caches PREFIX keyed on
# OPENEMS_PROJECT_SHA; with a warm cache only the bindings step runs (~1 min).
# Ubuntu build dependencies are installed by the caller (heavy.yml).
set -euo pipefail

OPENEMS_PROJECT_SHA=112b5f492c1a3a08ff69338d7ef39a0cf3a5b7bc   # openEMS v0.0.36-206, CSXCAD v0.6.3-126
PREFIX=${1:?PREFIX}
PY=${2:?venv python}
SRC=${OPENEMS_SOURCE:-$RUNNER_TEMP/openEMS-Project}

if [ ! -d "$SRC/.git" ]; then
  git clone -q https://github.com/thliebig/openEMS-Project.git "$SRC"
fi
git -C "$SRC" fetch -q origin "$OPENEMS_PROJECT_SHA" || true
git -C "$SRC" -c advice.detachedHead=false checkout -q "$OPENEMS_PROJECT_SHA"
git -C "$SRC" submodule update -q --init --recursive

if [ ! -x "$PREFIX/bin/openEMS" ]; then
  (cd "$SRC" && ./update_openEMS.sh "$PREFIX" --disable-GUI --njobs "$(nproc)")
fi
"$PREFIX/bin/openEMS" --help >/dev/null 2>&1 || "$PREFIX/bin/openEMS" 2>&1 | head -3

"$PY" -m pip install -q h5py matplotlib cython numpy setuptools
# Two installs, in order: openEMS's Cython sources cimport CSXCAD's .pxd files,
# which only exist once the CSXCAD package is installed.
export CSXCAD_INSTALL_PATH="$PREFIX" OPENEMS_INSTALL_PATH="$PREFIX"
"$PY" -m pip install -q --no-build-isolation "$SRC/CSXCAD/python"
"$PY" -m pip install -q --no-build-isolation "$SRC/openEMS/python"
LD_LIBRARY_PATH="$PREFIX/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" \
  "$PY" -c 'import CSXCAD, openEMS; print("openEMS bindings importable")'

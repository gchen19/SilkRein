"""openEMS backend discovery — locate the Python bindings + solver binary.

Mirrors the ``SpiceBackend`` / ``FreeroutingJarBackend`` pattern: instantiating
is always safe; call :meth:`available` before doing real work. Keeps the main
server importable on machines without openEMS (the bindings are an optional,
heavy, build-from-source dependency).
"""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

_INSTALL_HINT = (
    "openEMS Python bindings (CSXCAD + openEMS) not importable. Build them "
    "with `.github/provision_openems.sh PREFIX VENV_PYTHON` (a pinned source build; "
    "then put PREFIX/lib on LD_LIBRARY_PATH) — the openEMS docs' "
    "`brew install openems` is broken (no formula in the tapped repo). "
    "See design/openems_provisioning.md (box-local install + fresh-venv binding "
    "recipe) and design/phase_7c_openems_scope.md for the full source-build recipe "
    "(`./update_openEMS.sh <prefix> --python --disable-GUI` with the venv active)."
)


@dataclass
class OpenEMSBackend:
    """Discovery for the openEMS FDTD solver + its Python bindings.

    ``solver_hint`` optionally points at the standalone ``openEMS`` binary; the
    Python bindings run the engine in-process, so the binary is informational
    (handy for a CLI fallback / version probe), not strictly required.
    """
    solver_hint: Optional[str] = None

    def bindings_available(self) -> bool:
        try:
            import CSXCAD  # noqa: F401
            import openEMS  # noqa: F401
            return True
        except Exception:
            return False

    def resolve_solver(self) -> Optional[str]:
        candidates = []
        if self.solver_hint:
            candidates.append(self.solver_hint)
        which = shutil.which("openEMS")
        if which:
            candidates.append(which)
        candidates += [
            str(Path.home() / "opt" / "openEMS" / "bin" / "openEMS"),
            "/opt/openEMS/bin/openEMS",
            "/usr/local/bin/openEMS",
        ]
        for c in candidates:
            if c and os.path.isfile(c):
                return c
        return None

    def available(self) -> dict:
        """``{available, reason?, openems_module?, csxcad_module?,
        solver_binary?, warning?}`` — structured, never raises."""
        if not self.bindings_available():
            return {"available": False, "reason": _INSTALL_HINT}
        out: dict = {"available": True}
        try:
            import CSXCAD
            import openEMS
            out["openems_module"] = getattr(openEMS, "__file__", None)
            out["csxcad_module"] = getattr(CSXCAD, "__file__", None)
        except Exception:
            pass
        solver = self.resolve_solver()
        out["solver_binary"] = solver
        if solver is None:
            out["warning"] = (
                "Python bindings present but the standalone openEMS binary "
                "wasn't found on PATH or ~/opt/openEMS/bin. The bindings run the "
                "engine in-process so this is usually fine; set solver_hint if a "
                "CLI run is needed."
            )
        return out

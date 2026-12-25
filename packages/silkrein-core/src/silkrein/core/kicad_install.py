"""Where KiCad is installed: its bundled 3D-model root.

The kicad-cli wrapper (:mod:`kicad_mcp.cli`), the model-path policy
(:mod:`kicad_mcp.lib_id_policy`) and the 3D-model index
(:mod:`kicad_mcp.threed.index`) all need it, so it sits in core (SR-3087);
:mod:`kicad_mcp.threed` re-exports it. :func:`expand_model_path` (how a
``(model …)`` path's variables expand) moved here with it, because the
kicad-cli wrapper's 3D-model escape check needs it too. The stock symbol
roots and the bundled SPICE library (SR-3092) sit here too, so the simulator
can find them without importing the symbol reader.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Optional

MODEL_DIR_VAR = "KICAD10_3DMODEL_DIR"
"""The model-tree variable KiCad 10 defines by itself and its own footprints
use. Measured on kicad-cli 10.0.9: KiCad also reads another version's name
(``KICAD9_3DMODEL_DIR``) and ``KISYS3DMOD`` as this one, but not the bare
:data:`UNVERSIONED_MODEL_DIR_VAR`."""

UNVERSIONED_MODEL_DIR_VAR = "KICAD_3DMODEL_DIR"
"""Resolved by KiCad only when it is set in the environment. Footprints written
before the versioned name was used have it; nothing new may."""

MODEL_DIR_VAR_RE = re.compile(
    r"^\$\{(KISYS3DMOD|KICAD[0-9]*_3DMODEL_DIR)\}[/\\]?(.*)$")
"""Any spelling of KiCad's model tree, and the path under it."""

_CONVENTIONAL_KICAD_3D_DIRS = (
    "/Applications/KiCad/KiCad.app/Contents/SharedSupport/3dmodels",  # macOS
    "/usr/share/kicad/3dmodels",
    "/usr/local/share/kicad/3dmodels",
    "/opt/kicad/share/kicad/3dmodels",
    "~/.local/share/kicad/3dmodels",
    "~/.local/share/kicad_mcp/3dmodels",   # our install.py cache target
)


def detect_kicad_3dmodel_dir() -> Optional[Path]:
    """Find a stable KiCad 3D-model root.

    Resolution order: ``$KICAD_3DMODEL_DIR`` → ``$KICAD10_3DMODEL_DIR`` →
    conventional install paths →
    the live AppImage mount under ``/tmp/.mount_kicad*/``. Returns ``None``
    when nothing is found — :func:`kicad_mcp.threed.index.build_index` falls
    through to whatever other roots the caller supplied.

    The AppImage mount is returned with the lowest priority because it
    vanishes the moment KiCad exits. Callers that want stable indexing
    should run :mod:`kicad_mcp.threed.install` once to extract the
    bundle into a persistent location and then export the env var.
    """
    for var in (UNVERSIONED_MODEL_DIR_VAR, MODEL_DIR_VAR):
        env = os.environ.get(var)
        if env:
            p = Path(env).expanduser()
            if p.is_dir():
                return p

    for raw in _CONVENTIONAL_KICAD_3D_DIRS:
        p = Path(raw).expanduser()
        if p.is_dir():
            return p

    # Last resort: a live AppImage mount. Glob is bounded — there's at most
    # one running KiCad mount at a time, but we accept multiple just in case.
    for mount in Path("/tmp").glob(".mount_kicad*"):
        candidate = mount / "share" / "kicad" / "3dmodels"
        if candidate.is_dir():
            return candidate

    return None


_VAR_RE = re.compile(r"\$\{([A-Za-z0-9_]+)\}")



def expand_model_path(path_raw: str, *, pcb_dir: Path) -> Path | None:
    """:func:`~kicad_mcp.threed.heights.resolve_model_path` without the on-disk check: the path a
    ``(model …)`` names, or ``None`` when a variable stays unresolved. The
    SR-2699 scan needs it for files that do not exist yet."""
    def sub(m: re.Match) -> str:
        var = m.group(1)
        if var == "KIPRJMOD":
            return str(pcb_dir)
        env = os.environ.get(var)
        if env:
            return env
        if var == "KISYS3DMOD" or ("3DMODEL" in var and var.startswith("KICAD")):
            root = detect_kicad_3dmodel_dir()
            if root is not None:
                return str(root)
        return m.group(0)   # unresolved — will fail the exists() check below

    expanded = _VAR_RE.sub(sub, path_raw)
    if "${" in expanded:
        return None
    p = Path(expanded)
    return p if p.is_absolute() else pcb_dir / p

def fixed_stock_symbol_roots() -> list[Path]:
    """:func:`stock_symbol_roots` without the AppImage mounts that end it: the
    part that needs no listing of ``/tmp`` (SR-3056)."""
    roots: list[Path] = []
    env = os.environ.get("KICAD_SYMBOL_DIR")
    if env:
        roots.append(Path(env).expanduser())
    roots.extend([
        Path("/Applications/KiCad/KiCad.app/Contents/SharedSupport/symbols"),
        Path("/usr/share/kicad/symbols"),
        Path("/usr/local/share/kicad/symbols"),
        Path("/opt/kicad/share/kicad/symbols"),
        Path("/snap/kicad/current/usr/share/kicad/symbols"),
        Path.home() / ".local/opt/kicad-10.0/usr/share/kicad/symbols",
    ])
    # Windows: stock symbols ship under the versioned install dir
    # (``Program Files\KiCad\<ver>\share\kicad\symbols`` system-wide, or the
    # per-user ``LocalAppData\Programs\KiCad\...`` install). Globbed so any
    # 10.0.x resolves through the ``10.0`` dir without a pin, newest first.
    if os.name == "nt":
        roots.extend(_windows_symbol_roots())
    # ``kicad_mcp``'s own mirror of vendor symbols (filled by hand;
    # ``kicad-cli sym upgrade`` converts an old export). ``Path.home()``
    # resolves correctly on every platform, so this line is already cross-platform.
    roots.append(Path.home() / ".local/share/kicad_mcp/symbols")
    return roots

def _windows_symbol_roots() -> list[Path]:
    """Stock KiCad symbol dirs under the standard Windows install roots,
    newest KiCad version first. Version-generic: the install dir is
    ``major.minor`` so any 10.0.x patch resolves through the same path."""
    def _ver_key(name: str) -> tuple:
        return tuple(
            (0, int(c)) if c.isdigit() else (1, 0) for c in name.split(".")
        )

    found: list[Path] = []
    seen: set[str] = set()
    for env_var, subdir in (
        ("ProgramFiles", "KiCad"),
        ("ProgramFiles(x86)", "KiCad"),
        ("ProgramW6432", "KiCad"),  # may alias ProgramFiles on 64-bit — deduped below
        ("LocalAppData", "Programs/KiCad"),
    ):
        base = os.environ.get(env_var)
        if not base:
            continue
        kicad_root = Path(base) / subdir
        if not kicad_root.is_dir():
            continue
        cands = [c for c in kicad_root.glob("*/share/kicad/symbols") if c.is_dir()]
        cands.sort(key=lambda p: _ver_key(p.relative_to(kicad_root).parts[0]), reverse=True)
        for c in cands:
            key = str(c).lower()
            if key not in seen:
                seen.add(key)
                found.append(c)
    return found



def stock_symbol_roots(fixed: list[Path] | None = None) -> list[Path]:
    """Conventional KiCad symbol-library locations across platforms.

    Order matters: ``$KICAD_SYMBOL_DIR`` (explicit override) → macOS app
    bundle → standard Linux install paths → user-local AppImage extracts
    → live AppImage mount under ``/tmp/.mount_kicad*/``. The mount
    fallback is last because it's ephemeral. ``fixed`` replaces the part
    before the mounts (:func:`fixed_stock_symbol_roots` by default).
    """
    roots = list(fixed_stock_symbol_roots() if fixed is None else fixed)
    # Last resort: a live AppImage mount.
    for mount in Path("/tmp").glob(".mount_kicad*"):
        cand = mount / "share" / "kicad" / "symbols"
        if cand.is_dir():
            roots.append(cand)
    return roots


def find_kicad_spice_library(roots: list[Path] | None = None) -> Path | None:
    """Locate KiCad's bundled ``Simulation_SPICE.sp`` model library.

    Searches ``roots`` (:func:`stock_symbol_roots` by default; the ``.sp``
    lives in the symbols dir). Returns the first hit or ``None`` so callers can
    degrade with a clean diagnostic instead of raising. In core since SR-3092, so
    the simulator (analysis) and the schematic emitter can both ask.
    """
    for root in stock_symbol_roots() if roots is None else roots:
        cand = root / "Simulation_SPICE.sp"
        if cand.is_file():
            return cand
    return None

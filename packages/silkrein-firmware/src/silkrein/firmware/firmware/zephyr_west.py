"""SR-2639 — where a workspace keeps ``hal_stm32``: ``$ZEPHYR_MODULES``, the west
manifest, ``west list``, then the default layout — and which of them answered.

SR-2597 looked at ``<workspace>/modules/hal/stm32`` only. A workspace whose
manifest puts the module elsewhere (a ``path:`` of its own, a vendor SDK
that imports Zephyr's manifest from another project) got "no hal_stm32
beside …" and fell back to unchecked names. The order here is the one
Zephyr's build itself honours:

1. ``$ZEPHYR_MODULES`` — the CMake list (``;``-separated) that, when set,
   replaces west's answer in the build. An entry is hal_stm32 when its
   ``zephyr/module.yml`` says ``name: hal_stm32``.
2. the west manifest, read off disk: ``<topdir>/.west/config`` names it
   (``[manifest] path``/``file``); a ``projects:`` entry ``name: hal_stm32``
   is at its ``path:`` (default: its name). ``self: import:`` and a project's
   ``import:`` are followed one level — that is Zephyr's own ``submanifests``
   and an SDK manifest importing ``zephyr/west.yml``.
3. ``west list -f '{name} {abspath}' hal_stm32``, when ``west`` is on PATH and
   the manifest reader did not find the project (a manifest shape it does
   not read). Runs locally; west does not fetch for ``list``.
4. ``modules/hal/stm32`` and ``modules/hal/st/stm32`` beside the zephyr
   checkout — the default layout.

A path a source names is accepted only if it holds ``dts/st``; one that does
not (a project the manifest lists but whose group filter left uncloned) is
reported in ``tried`` with why, and the search goes on.

The manifest reader is a line reader for the block style every Zephyr and
NCS manifest is written in; it does not parse YAML flow style. Where it
cannot read the manifest, step 3 or 4 answers and ``tried`` says so.
"""
from __future__ import annotations

import configparser
import os
import re
import shutil
import subprocess
from pathlib import Path

__all__ = ["find_hal_stm32", "west_topdir"]

DEFAULT_HAL_STM32 = ("modules/hal/stm32", "modules/hal/st/stm32")
_PROJECT = "hal_stm32"


def _is_hal(path: Path) -> bool:
    return (path / "dts" / "st").is_dir()


def west_topdir(base: Path) -> Path | None:
    """The west workspace that holds ``base``: the nearest ancestor (or
    ``base`` itself) with a ``.west/config``."""
    for d in (base, *base.parents):
        if (d / ".west" / "config").is_file():
            return d
    return None


def _module_name(path: Path) -> str | None:
    yml = path / "zephyr" / "module.yml"
    if not yml.is_file():
        return None
    m = re.search(r"^name:\s*([\w.-]+)\s*$", yml.read_text(errors="replace"), re.MULTILINE)
    return m.group(1) if m else None


def _from_zephyr_modules(tried: list[str]) -> tuple[Path, str] | None:
    raw = os.environ.get("ZEPHYR_MODULES")
    if not raw:
        tried.append("$ZEPHYR_MODULES: not set")
        return None
    for entry in [e for e in re.split(r"[;]", raw) if e.strip()]:
        p = Path(entry.strip()).expanduser()
        if _module_name(p) == _PROJECT or (p.name == "stm32" and _is_hal(p)):
            if _is_hal(p):
                return p, f"$ZEPHYR_MODULES entry {p}"
            tried.append(f"$ZEPHYR_MODULES entry {p}: no dts/st under it")
            return None
    tried.append("$ZEPHYR_MODULES: no entry is hal_stm32")
    return None


# --------------------------------------------------------------------------
# the west manifest, read off disk
# --------------------------------------------------------------------------

def _blocks(text: str, key: str) -> list[list[str]]:
    """The list items under a top-level-ish ``key:`` (``projects:``), each as
    its lines, for block-style YAML."""
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    items: list[list[str]] = []
    inside, key_indent, item_indent = False, 0, None
    for ln in lines:
        indent = len(ln) - len(ln.lstrip())
        stripped = ln.strip()
        if not inside:
            if stripped == f"{key}:":
                inside, key_indent, item_indent = True, indent, None
            continue
        if indent <= key_indent and not stripped.startswith("- "):
            inside = False
            continue
        if stripped.startswith("- ") and (item_indent is None or indent == item_indent):
            item_indent = indent
            items.append([stripped[2:]])
        elif items:
            items[-1].append(stripped)
    return items


def _field(item: list[str], name: str) -> str | None:
    for ln in item:
        m = re.match(rf"{name}:\s*(.*?)\s*$", ln)
        if m:
            return m.group(1).strip("'\"") or None
    return None


def _self_block(text: str) -> list[str]:
    out, inside, indent0 = [], False, 0
    for ln in text.splitlines():
        if not ln.strip() or ln.lstrip().startswith("#"):
            continue
        indent = len(ln) - len(ln.lstrip())
        if not inside:
            if ln.strip() == "self:":
                inside, indent0 = True, indent
            continue
        if indent <= indent0:
            break
        out.append(ln.strip())
    return out


def _import_files(target: str | None, root: Path) -> list[Path]:
    """What an ``import:`` value names: ``true`` → ``west.yml``, a file, or a
    directory of ``*.yml`` / ``*.yaml`` (west reads them in name order)."""
    if not target or target.lower() in ("false", "no"):
        return []
    if target.lower() in ("true", "yes"):
        return [root / "west.yml"]
    p = root / target
    if p.is_dir():
        return sorted([*p.glob("*.yml"), *p.glob("*.yaml")])
    return [p]


def _manifest_lookup(top: Path, manifest: Path, depth: int = 0) -> tuple[str | None, list[str]]:
    """``(path of hal_stm32 relative to top, files read)`` from one manifest
    and what it imports, one level deep. The importing manifest wins over
    what it imports, as in west."""
    if not manifest.is_file():
        return None, []
    text = manifest.read_text(errors="replace")
    read = [str(manifest)]
    imports: list[tuple[str | None, Path]] = []
    for item in _blocks(text, "projects"):
        name = _field(item, "name")
        if name == _PROJECT:
            return _field(item, "path") or name, read
        imp = _field(item, "import")
        if imp is None and "import:" in item:      # mapping form: import: {file: …}
            imp = _field(item, "file") or "true"
        if imp is not None:
            imports.append((imp, top / (_field(item, "path") or name or "")))
    self_ = _self_block(text)
    if self_:
        imports.insert(0, (_field(self_, "import"), manifest.parent))
    if depth >= 1:
        return None, read
    for target, root in imports:
        for f in _import_files(target, root):
            rel, more = _manifest_lookup(top, f, depth + 1)
            read += more
            if rel:
                return rel, read
    return None, read


def _from_manifest(top: Path, tried: list[str]) -> tuple[Path, str] | None:
    cfg = configparser.ConfigParser()
    try:
        cfg.read(top / ".west" / "config")
    except configparser.Error as e:
        tried.append(f"west config {top / '.west' / 'config'}: unreadable ({e})")
        return None
    mpath = cfg.get("manifest", "path", fallback=None)
    mfile = cfg.get("manifest", "file", fallback="west.yml")
    if not mpath:
        tried.append(f"west config {top / '.west' / 'config'}: no [manifest] path")
        return None
    manifest = top / mpath / mfile
    rel, read = _manifest_lookup(top, manifest)
    if rel is None:
        tried.append(f"west manifest {manifest}: no {_PROJECT} project in "
                     f"{', '.join(read) or 'it (file missing)'}")
        return None
    p = top / rel
    where = "" if read[-1] == str(manifest) else f", defined in {read[-1]}"
    if _is_hal(p):
        return p, f"west manifest {manifest} (project {_PROJECT}, path {rel}{where})"
    tried.append(f"west manifest {manifest} puts {_PROJECT} at {p}, which has no "
                 f"dts/st (not cloned — a group filter?)")
    return None


def _from_west_list(top: Path, tried: list[str]) -> tuple[Path, str] | None:
    west = shutil.which("west")
    if west is None:
        tried.append("west list: west is not on PATH")
        return None
    try:
        done = subprocess.run([west, "list", "-f", "{name} {abspath}", _PROJECT],
                              cwd=top, capture_output=True, text=True, timeout=30,
                              stdin=subprocess.DEVNULL, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        tried.append(f"west list in {top}: {type(e).__name__}")
        return None
    for ln in done.stdout.splitlines():
        name, _, path = ln.partition(" ")
        if name == _PROJECT and path:
            p = Path(path)
            if _is_hal(p):
                return p, f"west list in {top}"
            tried.append(f"west list in {top}: {_PROJECT} at {p} has no dts/st")
            return None
    err = (done.stderr or "").strip().splitlines()
    tried.append(f"west list in {top}: no {_PROJECT}"
                 + (f" ({err[-1][:160]})" if err else ""))
    return None


def find_hal_stm32(base: Path) -> tuple[Path | None, str, list[str]]:
    """``(hal_stm32 path or None, how it was found, what was tried)`` for the
    zephyr checkout at ``base``."""
    tried: list[str] = []
    hit = _from_zephyr_modules(tried)
    if hit:
        return hit[0], hit[1], tried
    top = west_topdir(base)
    if top is None:
        tried.append(f"west manifest: no .west/config in {base} or above it")
    else:
        hit = _from_manifest(top, tried) or _from_west_list(top, tried)
        if hit:
            return hit[0], hit[1], tried
    root = top or base.parent
    for rel in DEFAULT_HAL_STM32:
        p = root / rel
        if _is_hal(p):
            return p, f"default west layout {p}", tried
        tried.append(f"default layout {p}: no dts/st")
    if top is not None and top != base.parent:
        for rel in DEFAULT_HAL_STM32:
            p = base.parent / rel
            if _is_hal(p):
                return p, f"beside the zephyr checkout {p}", tried
            tried.append(f"{p}: no dts/st")
    return None, "not found", tried

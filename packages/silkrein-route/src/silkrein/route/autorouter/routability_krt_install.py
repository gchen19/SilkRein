"""KRT install discovery: the checkout, its python, version, pin status, script resolution.

Split out of :mod:`routability` (SR-1686); re-exported there.
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Optional

from . import krt_patches
from . import krt_tools as _krt_tools

# --- KRT install discovery --------------------------------------------------

_DEFAULT_KRT_DIR = Path.home() / ".local/opt/KiCadRoutingTools"


#: What ``build_router.py`` calls the core it installs on this platform.
_RUST_CORE_NAME = "grid_router.pyd" if os.name == "nt" else "grid_router.so"
_RUST_CORE_GLOBS = (("grid_router*.pyd", "grid_router*.so") if os.name == "nt"
                    else ("grid_router*.so",))


def _has_rust_core(d: Path) -> bool:
    """The KRT rust core (``grid_router*.so``, ``.pyd`` on Windows) is built in
    this checkout."""
    return any(any(d.glob(f"{sub}{pat}"))
               for sub in ("rust_router/", "") for pat in _RUST_CORE_GLOBS)


def _inrepo_krt() -> Optional[Path]:
    """The vendored submodule (CLAUDE.md: ``references/KiCadRoutingTools``), found
    by walking up from this file. It is the official KRT at the commit this tree
    pins, with SilkRein's patches (:mod:`krt_patches`) applied when it was
    provisioned; prefer it over a possibly-stale ``~/.local/opt`` install."""
    for base in Path(__file__).resolve().parents:
        cand = base / "references" / "KiCadRoutingTools"
        if cand.exists():
            return cand
    return None


def _find_krt_dir() -> Optional[Path]:
    env = os.environ.get("KICAD_ROUTING_TOOLS_DIR")
    if env:
        p = Path(env)
        return p if p.exists() else None
    # SR-1567 item 1 (decided 2026-09-13): a tree that PINS a submodule resolves
    # that submodule — built or not. The ~/.local/opt install is reachable only
    # by naming it in KICAD_ROUTING_TOOLS_DIR. The old rule fell back whenever
    # the submodule's rust core was unbuilt, which is every fresh `git worktree`
    # (they do not populate submodules), so ~165 of 172 checkouts on the dev box
    # routed with 0.15.11 while the repo pinned 0.22.0 — a different verdict,
    # not a weaker one (SR-1074/SR-1111). An unbuilt pin now makes `available()`
    # refuse with the remedy instead. A plain install (no `references/` at all)
    # has no pin to violate and still uses the default install.
    sub = _inrepo_krt()
    if sub is not None:
        return sub
    return _DEFAULT_KRT_DIR if _DEFAULT_KRT_DIR.exists() else None


def _krt_pin_shas(sub: Path) -> tuple[str | None, str | None]:
    """``(pinned_sha, checked_out_sha)`` for the submodule at ``sub``.

    The pin is the superproject's **gitlink** — the commit recorded in its tree
    for ``references/KiCadRoutingTools`` — and the checkout is that submodule's
    own ``HEAD``. They are routinely different: ``git pull`` moves the gitlink
    and leaves the submodule where it was until somebody runs ``git submodule
    update``, which is a manual step nothing here enforces.

    Either element is ``None`` when it cannot be read (no git, not a checkout, an
    unpopulated submodule, a source tarball). Never raises — an unreadable sha
    must degrade to "cannot tell", never to "mismatch".
    """
    def _git(*args: str, cwd: Path) -> str | None:
        try:
            out = subprocess.run(("git", *args), stdin=subprocess.DEVNULL,
                                 capture_output=True, text=True,
                                 cwd=str(cwd), timeout=10, check=False)
        except (OSError, subprocess.SubprocessError):
            return None
        return out.stdout.strip() if out.returncode == 0 else None

    # An UNPOPULATED submodule is a plain empty directory, so `git rev-parse
    # HEAD` inside it walks up and answers with the SUPERPROJECT's HEAD — a sha
    # that never equals the gitlink, i.e. a false drift. Only read HEAD when
    # the directory is its own checkout. (Invisible before SR-1567 item 1: an
    # unbuilt submodule was never resolved, so nobody asked its sha.)
    own_top = _git("rev-parse", "--show-toplevel", cwd=sub)
    try:
        populated = own_top is not None and Path(own_top).resolve() == sub.resolve()
    except OSError:
        populated = False
    head = _git("rev-parse", "HEAD", cwd=sub) if populated else None
    root = _git("rev-parse", "--show-toplevel", cwd=sub.parent)
    if root is None:
        return (None, head)
    try:
        rel = sub.resolve().relative_to(Path(root).resolve()).as_posix()
    except (OSError, ValueError):
        return (None, head)
    return (_git("rev-parse", f"HEAD:{rel}", cwd=Path(root)), head)


#: The one command that brings the pin back. Not ``git submodule update``: a clone made
#: before #908 still has our former fork's address, which does not hold the new pin.
_PROVISION = "kicad_mcp/.venv/bin/python .github/provision_krt.py"


def _note_patches(out: dict, sub: Path) -> None:
    """At the pinned commit, the pin still is not what SilkRein was tested with until
    its patches are on (#908): ``git submodule update`` alone gives plain KRT."""
    st = krt_patches.status(sub)
    out["patches"] = st["state"]
    # (no version: the folder is empty, which ``available()`` refuses by name)
    if st["version"] is None or krt_patches.pin_is_ready(st):
        out["matches"] = True
        return
    out["reason"] = (f"{sub} is KRT v{out['resolved_version']} without SilkRein's current "
                     f"patches ({st['detail'] or st['state'].replace('_', ' ')})")
    out["remedy"] = _PROVISION


def krt_pin_status(resolved: Path | None = None) -> dict:
    """Is the KRT we resolved the PINNED submodule, or a silent fallback?

    Returns ``{pinned, pinned_version, resolved, resolved_version, matches,
    reason, remedy}``. ``matches`` is the one a caller should branch on;
    ``reason`` is ``None`` when it is True.

    SR-1315 is why this exists. From a ``git worktree`` checkout the submodule at
    ``references/KiCadRoutingTools`` is present-but-EMPTY (a worktree does not
    populate submodules), so :func:`_find_krt_dir` silently fell back to
    ``~/.local/opt/KiCadRoutingTools`` — v0.15.11, two minors behind the pin.
    ``autoroute`` then reported ``krt_finish_failed`` and 3 unconnected on a
    board the pinned v0.18.2 closes to 0, and the result said
    ``cooperative.backend: 0.15.11`` with nothing flagging the substitution.
    (Since SR-1567 item 1 discovery no longer takes that fallback at all — an
    unprovisioned pin is refused by ``available()`` — so a mismatch here now
    means an explicit ``KICAD_ROUTING_TOOLS_DIR`` or a stale checkout.)

    That is not a cosmetic difference. SR-1074 was a behaviour delta *between the
    two versions*: with the reverted product code it reproduced as 2 FAILED on
    v0.18.2 and 11 passed on v0.15.11 (SR-1111). A routing verdict read off the
    wrong KRT is not a weaker verdict, it is a different one — which is why
    this reports rather than repairs, and why the caller warns loudly.

    Deliberately does NOT compare version STRINGS: the pin is a git gitlink,
    not a number, and an unbuilt submodule has no ``VERSION`` to read.

    It DOES compare the gitlink (SR-1567 item 4). "Did we resolve the in-repo
    submodule?" was one question short: resolving it says nothing about whether
    it is at the **pinned commit**. ``git pull`` moves the gitlink and leaves
    the submodule checkout where it was — ``git submodule update`` is a separate
    manual step — so the two drift apart silently. Measured on this box
    2026-09-13, from the primary checkout with the submodule populated AND
    built:

        resolved : references/KiCadRoutingTools   VERSION 0.18.2
        gitlink  : e5e766a3                       VERSION 0.22.0
        krt_pin_status()["matches"]  ->  True      <- routing two minors stale
        krt_pin_warning()            ->  None

    That is the same silence SR-1315 removed for the fallback case, still in place
    for the staleness case, and it is what made SR-1578's "0.22.0 reports 0" read
    as a version property when no version said 0. An unreadable sha (no git, a
    source tarball, an unpopulated submodule) degrades to "cannot tell" and
    leaves the verdict exactly as it was — never to a false mismatch.
    """
    if resolved is None:
        resolved = _find_krt_dir()
    sub = _inrepo_krt()
    env = os.environ.get("KICAD_ROUTING_TOOLS_DIR")
    out: dict = {
        "pinned": str(sub) if sub else None,
        "pinned_version": _krt_version(sub) if sub is not None else None,
        "resolved": str(resolved) if resolved else None,
        "resolved_version": _krt_version(resolved),
        # SR-1567 — the gitlink the superproject records vs the submodule's own
        # HEAD. ``None`` where either cannot be read; only a readable, DIFFERING
        # pair is ever a mismatch.
        "pinned_sha": None,
        "resolved_sha": None,
        "matches": False,
        "reason": None,
        "remedy": None,
    }
    if resolved is None:
        out["reason"] = "no KiCadRoutingTools checkout resolved at all"
        out["remedy"] = _PROVISION
        return out
    if sub is None:
        # No submodule in this tree (a plain install). Nothing is being
        # substituted, so there is no pin to violate. A version we have patches
        # for should carry them, though.
        st = krt_patches.status(resolved)
        out["patches"] = st["state"]
        out["matches"] = st["state"] in (krt_patches.APPLIED, krt_patches.NOT_NEEDED)
        if not out["matches"]:
            out["reason"] = (f"{resolved} is KRT v{out['resolved_version']} without "
                             "SilkRein's patches")
            out["remedy"] = ("python -m silkrein.route.autorouter.krt_patches apply "
                             f"{resolved}")
        return out
    try:
        same = resolved.resolve() == sub.resolve()
    except OSError:
        same = str(resolved) == str(sub)
    if same:
        pin_sha, head_sha = _krt_pin_shas(sub)
        out["pinned_sha"], out["resolved_sha"] = pin_sha, head_sha
        if pin_sha and head_sha and pin_sha != head_sha:
            out["reason"] = (
                f"{sub} is the pinned submodule but is checked out at "
                f"{head_sha[:8]} (v{out['resolved_version']}), while this commit "
                f"pins {pin_sha[:8]}. `git pull` moves the gitlink and leaves the "
                "submodule behind — routing verdicts differ between KRT versions.")
            out["remedy"] = _PROVISION
            return out
        _note_patches(out, sub)
        return out
    if env:
        out["reason"] = (
            f"KICAD_ROUTING_TOOLS_DIR={env!r} overrides the pinned submodule "
            f"at {sub}")
        out["remedy"] = "unset KICAD_ROUTING_TOOLS_DIR to use the pinned submodule"
    else:
        # Discovery no longer falls back on its own (SR-1567 item 1), so this is
        # a caller handing in some other checkout explicitly.
        out["reason"] = (f"resolved {resolved}, which is not the pinned "
                         f"submodule at {sub}")
        out["remedy"] = "set KICAD_ROUTING_TOOLS_DIR to the pinned submodule"
    return out


def krt_pin_warning(resolved: Path | None = None) -> str | None:
    """One-line operator warning when the resolved KRT is not the pin, else
    ``None``. SR-1315: the substitution used to be silent."""
    st = krt_pin_status(resolved)
    if st["matches"]:
        return None
    # SR-1567 — the gitlink-drift shape. Here the resolved dir IS the pinned
    # submodule, so the generic "using X instead of the pinned submodule X"
    # sentence names the same path twice (and often the same VERSION string, as
    # 0.18.2 vs 0.22.0 both say 0.18.2 until you update). The shas are the only
    # distinguishing fact, so lead with them.
    if st.get("pinned_sha") and st.get("resolved_sha") \
            and st["pinned_sha"] != st["resolved_sha"]:
        return (
            f"KRT PIN DRIFT: {st['resolved']} is checked out at "
            f"{st['resolved_sha'][:8]} (v{st['resolved_version']}) but this "
            f"commit pins {st['pinned_sha'][:8]}. Routing verdicts differ "
            f"between KRT versions, so treat this run as "
            f"unpinned. Remedy: {st['remedy']}")
    if st.get("patches"):        # set only once it is known WHICH KRT this is
        return (f"KRT PATCHES MISSING: {st['reason']}. Routing differs without them, so "
                f"treat this run as unpinned. Remedy: {st['remedy']}")
    pv = st.get("pinned_version")
    pinned = st["pinned"] + (f" (v{pv})" if pv and pv != "unknown" else "")
    return (
        f"KRT VERSION MISMATCH: using {st['resolved']} "
        f"(v{st['resolved_version']}) instead of the pinned submodule {pinned}"
        f" — {st['reason'].rstrip('.')}. Routing verdicts differ between KRT "
        f"versions, so treat this run as unpinned. "
        f"Remedy: {st['remedy']}"
    )


#: Where a checkout's venv keeps its interpreter, in the order tried.
_VENV_PYTHONS = ((".venv/Scripts/python.exe", ".venv/bin/python") if os.name == "nt"
                 else (".venv/bin/python",))


def _find_krt_python(krt_dir: Optional[Path]) -> Optional[str]:
    env = os.environ.get("KICAD_ROUTING_TOOLS_PYTHON")
    if env and Path(env).exists():
        return env
    if krt_dir is not None:
        for rel in _VENV_PYTHONS:
            venv_py = krt_dir / rel
            if venv_py.exists():
                return str(venv_py)
    return None


def _krt_version(krt_dir: Optional[Path]) -> str:
    if krt_dir is None:
        return "unknown"
    vf = krt_dir / "VERSION"
    try:
        return vf.read_text().strip() or "unknown"
    except OSError:
        return "unknown"


# --- KRT checkout layouts (SR-1450) ---------------------------------------------
#
# Upstream #522 moved the engine into ``py_router/`` (routers, checkers),
# ``py_tools/`` (utilities) and ``py_placer/`` (the placement lane); our
# pre-SR-522 fork keeps everything flat. A script is looked up in every layout,
# and a script upstream RENAMED is looked up under its new name too — the
# contract (flags, positionals) was checked per alias, not assumed.
_SCRIPT_DIRS = ("", "py_router", "py_tools", "py_placer")
_SCRIPT_ALIASES = {
    # SR-411 lane 2's repairer; upstream renamed it (same --plane-layers /
    # --max-rip-nets / --rip-blocker-nets / --reroute-ripped-nets /
    # --no-repair-pads / --zone-clearance surface).
    "route_disconnected_planes.py": ("repair_planes.py",),
}


def _resolve_script(krt_dir: Path | None, name: str) -> Path | None:
    """The path of KRT script ``name`` in ``krt_dir``, whichever layout the
    checkout has (flat, or ``py_router``/``py_tools``/``py_placer``), or its
    upstream rename; ``None`` when the checkout has no such script.

    A tool SilkRein has itself (:mod:`.krt_tools`) is always SilkRein's: a fork
    that still carries a copy would otherwise decide which version runs (#908)."""
    if krt_dir is None:
        return None
    if (own := _krt_tools.tool_path(name)) is not None:
        return own
    for cand in (name, *_SCRIPT_ALIASES.get(name, ())):
        for sub in _SCRIPT_DIRS:
            path = (krt_dir / sub / cand) if sub else (krt_dir / cand)
            if path.is_file():
                return path
    return None


def _version_tuple(version: str) -> tuple[int, ...]:
    """``"0.22.0"`` → ``(0, 22, 0)``; anything unparsable → ``()``."""
    m = re.match(r"(\d+)\.(\d+)(?:\.(\d+))?", version or "")
    return tuple(int(x) for x in m.groups() if x is not None) if m else ()

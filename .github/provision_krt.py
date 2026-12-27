#!/usr/bin/env python3
"""Provision the PINNED KiCadRoutingTools submodule in this checkout — cheaply (SR-1619).

Since SR-1567 item 1 a tree that pins ``references/KiCadRoutingTools`` resolves
that submodule and nothing else: an unprovisioned pin is refused, not quietly
swapped for ``~/.local/opt`` (v0.15.11). A fresh ``git worktree`` has an EMPTY
submodule, so every new worktree used to need ~1 min of hand steps (submodule
init, venv, pip, ``build_router.py``, which falls back to a cargo build)
before a single KRT test stopped skipping.

Only the first of those steps is really per-worktree. So this script does it
per tree and shares the rest:

1. **Submodule** — ``git submodule update --init`` at the gitlink, in THIS
   tree. Measured 6.1 s (a 49 MB clone). Keeping the checkout in-tree means
   ``krt_pin_status`` and ``assert_krt_version.py`` work unchanged: the
   resolved KRT *is* the pinned submodule at the pinned sha. The artifacts
   the later steps leave in it go into its ``info/exclude`` (SR-2038), so a
   provisioned submodule stays clean and `git status` does not read it as work.
   **Patches** — then SilkRein's engine changes go on top of the official KRT
   (``krt_patches`` in silkrein-route, #908); a move of the pin takes them off
   first. A file edited by hand on top of them is refused, not overwritten.
2. **Deps venv** — one shared venv per ``(python cache_tag, requirements.txt
   hash)`` under the cache root, checked with the imports KRT's
   ``startup_checks`` actually makes (``import scipy`` is not a deps check,
   SR-1615) and repaired with ``--force-reinstall``. The submodule's ``.venv``
   becomes a symlink to it.
3. **Rust core** — one ``grid_router.so`` per ``(rust_router/ tree sha,
   platform)``. The first tree to need it runs ``build_router.py`` and
   publishes the result atomically; every later tree copies it. Keying on the
   ``rust_router/`` TREE, not the pin sha, means a python-only pin bump reuses
   the core.
4. **Verify** — through kicad_mcp's own discovery path: the resolved dir is
   the submodule, ``available()`` holds, ``krt_pin_status()["matches"]``, and
   (unless ``--no-route-check``) a real route on a small fixture board.

Co-development is untouched: ``KICAD_ROUTING_TOOLS_DIR`` still overrides
everything, and this script refuses to move a submodule that carries
uncommitted work or that a running ``route.py`` is using.

Usage (run with the kicad_mcp venv so step 4 can import kicad_mcp)::

    kicad_mcp/.venv/bin/python .github/provision_krt.py
    kicad_mcp/.venv/bin/python .github/provision_krt.py --repo-root /path/to/tree
    kicad_mcp/.venv/bin/python .github/provision_krt.py --no-route-check

Cache root: ``$SILKREIN_KRT_CACHE`` or ``~/.cache/silkroute/krt``.

Exit codes: 0 = provisioned and verified; 1 = failed (the reason is printed);
2 = refused to touch a submodule that holds work or is in use.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import importlib.util
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import time
from pathlib import Path

SUBMODULE_REL = "references/KiCadRoutingTools"
KRT_PATCHES_REL = ("packages/silkrein-route/src/silkrein/route/autorouter/"
                   "krt_patches/__init__.py")
FIXTURE_PCB_REL = "kicad_mcp/examples/phase15_placement/buck_global.kicad_pcb"

#: The imports KRT's ``py_router/startup_checks.check_python_dependencies``
#: makes. ``import scipy`` passes on a venv whose ``scipy/`` lost its
#: ``__init__.py`` (a namespace package), so it is not a deps check (SR-1615);
#: nor is ``import numpy`` (the -rb husk had lost numpy's .py files too).
#: ``PIL`` is ``check_render_dependencies`` (SR-2935): without it KRT's render
#: tools refuse even ``--help``, and a venv older than requirements.txt's
#: Pillow line passed the three-import probe and was never repaired.
DEPS_PROBE = ("from numpy import asarray; from scipy.optimize import linear_sum_assignment; "
              "from shapely.geometry import Polygon; from PIL import Image")
#: For a pin without a requirements.txt: the floors KRT 0.25.0 lists (#908).
FALLBACK_REQUIREMENTS = "numpy>=1.22.0\nscipy>=1.7.0\nshapely>=2.0\nPillow>=9.2.0\n"
#: Listed by KRT 0.25 for its bus step (``awx/``) alone, which SilkRein never
#: starts; its routing commands do not import it (#908). Left out, because it is
#: a large download that nothing here would use.
NOT_FOR_ROUTING = ("ortools",)

#: What this script leaves inside the submodule's working tree (SR-2038), as
#: ``info/exclude`` patterns anchored at the submodule root: the ``.venv``
#: symlink (KRT's tracked ``.venv/`` ignore is directory-only, so it does NOT
#: match a symlink), a venv set aside as ``.venv.broken-<stamp>``, and the rust
#: core (already covered by KRT's ``*.so``; listed so this does not depend on
#: it). Left visible, these made the submodule read as modified, so every
#: provisioned worktree looked like it held uncommitted work.
PROVISIONED_ARTIFACTS = (
    "/.venv",
    "/.venv.broken-*",
    "/rust_router/grid_router.so",
    "/.silkrein-patches.json",
)

EXIT_OK, EXIT_FAIL, EXIT_REFUSED = 0, 1, 2


class ProvisionError(RuntimeError):
    exit_code = EXIT_FAIL


class Refused(ProvisionError):
    exit_code = EXIT_REFUSED


def _log(msg: str) -> None:
    print(f"[provision_krt] {msg}", flush=True)


def _run(cmd: list[str], *, cwd: Path | None = None, check: bool = True,
         timeout: float = 1800, quiet: bool = False) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True,
                          text=True, timeout=timeout, check=False)
    if check and proc.returncode != 0:
        tail = "\n".join((proc.stdout + proc.stderr).strip().splitlines()[-15:])
        msg = f"`{' '.join(cmd)}` exited {proc.returncode}:\n{tail}"
        raise ProvisionError(msg)
    if not quiet and proc.returncode == 0 and os.environ.get("PROVISION_KRT_VERBOSE"):
        print(proc.stdout, end="")
    return proc


def _git(*args: str, cwd: Path) -> str | None:
    proc = _run(["git", *args], cwd=cwd, check=False, timeout=60, quiet=True)
    return proc.stdout.strip() if proc.returncode == 0 else None


def cache_root() -> Path:
    env = os.environ.get("SILKREIN_KRT_CACHE") or os.environ.get("SILKROUTE_KRT_CACHE")  # legacy-name
    return Path(env).expanduser() if env else Path.home() / ".cache/silkroute/krt"


@contextlib.contextmanager
def cache_lock(root: Path):
    """Box-wide mutual exclusion for cache writes: two agents provisioning at
    once must not both build (or half-publish) the same core or venv."""
    root.mkdir(parents=True, exist_ok=True)
    with open(root / ".lock", "w") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            _log(f"waiting for the cache lock at {root / '.lock'} "
                 "(another provision is running)")
            fcntl.flock(fh, fcntl.LOCK_EX)
        yield


# --- 1. submodule ------------------------------------------------------------

def gitlink_sha(repo_root: Path) -> str:
    """The commit the superproject's INDEX pins — what `git submodule update`
    checks out. (`git rev-parse HEAD` inside an empty submodule directory
    answers with the SUPERPROJECT's HEAD, SR-1610, so never ask the submodule.)"""
    out = _git("ls-files", "-s", "--", SUBMODULE_REL, cwd=repo_root)
    if not out or not out.startswith("160000 "):
        raise ProvisionError(f"{repo_root} has no gitlink at {SUBMODULE_REL} — "
                             "not a SilkRein checkout that pins KRT")
    return out.split()[1]


def submodule_head(sub: Path) -> str | None:
    """The submodule's own HEAD, or None when the directory is not its own
    checkout (unpopulated)."""
    top = _git("rev-parse", "--show-toplevel", cwd=sub) if sub.is_dir() else None
    if top is None or Path(top).resolve() != sub.resolve():
        return None
    return _git("rev-parse", "HEAD", cwd=sub)


def processes_using(path: Path) -> list[str]:
    """``pid: cmdline`` of other processes whose command line or cwd is inside
    ``path`` — a running route must not have its checkout moved underneath it."""
    hits, me, target = [], os.getpid(), str(path.resolve())
    for proc in Path("/proc").glob("[0-9]*"):
        if int(proc.name) in (me, os.getppid()):
            continue
        try:
            cmd = (proc / "cmdline").read_bytes().replace(b"\0", b" ").decode(
                errors="replace").strip()
            cwd = os.readlink(proc / "cwd")
        except OSError:
            continue
        if target in cmd or cwd == target or cwd.startswith(target + "/"):
            hits.append(f"{proc.name}: {cmd[:160]}")
    return hits


def refuse_if_in_use(sub: Path) -> None:
    users = processes_using(sub)
    if users:
        raise Refused(f"{sub} is in use by running processes; not moving "
                      "it from under them:\n  " + "\n  ".join(users))


def ensure_submodule(repo_root: Path, sub: Path, pin: str) -> str:
    head = submodule_head(sub)
    if head == pin:
        return f"already at the pin {pin[:8]}"
    if head is not None:
        refuse_if_in_use(sub)                # first: taking patches off is a change too
        # Our own patches are not somebody's work: take them off before the move.
        # Hand edits on top of them are, and krt_patches refuses those itself.
        krt_patches = load_krt_patches(repo_root)
        try:
            krt_patches.unapply(sub)
        except krt_patches.PatchError as exc:
            raise Refused(str(exc)) from exc
        dirty = _git("status", "--porcelain", "--untracked-files=no", cwd=sub)
        if dirty:
            raise Refused(
                f"{sub} is checked out at {head[:8]} (pin {pin[:8]}) with "
                f"uncommitted changes — co-development in progress? Commit or "
                f"move them, or use KICAD_ROUTING_TOOLS_DIR for a branch:\n{dirty}")
    url = _git("config", "--file", ".gitmodules", "--get",
               f"submodule.{SUBMODULE_REL}.url", cwd=repo_root)
    if head is not None:
        _git("remote", "set-url", "origin", url, cwd=sub)
    # The address for this call only. ``git submodule sync`` would write it to the
    # config that every worktree shares, and one still at an older pin (a commit of
    # our former fork, #908) could then no longer fetch it.
    _run(["git", "-c", f"submodule.{SUBMODULE_REL}.url={url}",
          "submodule", "update", "--init", "--", SUBMODULE_REL],
         cwd=repo_root, timeout=900)
    # Without the address git would record nothing, and a later plain
    # ``git submodule update`` would skip the submodule and say nothing.
    active = f"submodule.{SUBMODULE_REL}.active"
    if _git("config", "--get", active, cwd=repo_root) is None:
        _git("config", active, "true", cwd=repo_root)
    now = submodule_head(sub)
    if now != pin:
        raise ProvisionError(f"after `git submodule update` {sub} is at {now}, "
                             f"not the pin {pin}")
    return (f"checked out {pin[:8]}" if head is None
            else f"moved {head[:8]} -> {pin[:8]}")


def load_krt_patches(repo_root: Path):
    """``krt_patches`` of the tree being provisioned, by path: the interpreter's
    installed silkrein may belong to another checkout."""
    path = repo_root / KRT_PATCHES_REL
    if not path.exists():                    # a tree from before the patches
        path = Path(__file__).resolve().parents[1] / KRT_PATCHES_REL
    spec = importlib.util.spec_from_file_location("silkrein_krt_patches", path)
    if spec is None or spec.loader is None or not path.exists():
        message = f"{path} is missing; this tree cannot patch KRT"
        raise ProvisionError(message)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def ensure_patches(repo_root: Path, sub: Path) -> str:
    """The pin is the official KRT; SilkRein's engine changes go on top (#908)."""
    krt_patches = load_krt_patches(repo_root)
    if krt_patches.status(sub)["state"] not in (krt_patches.APPLIED, krt_patches.NOT_NEEDED):
        refuse_if_in_use(sub)
    try:
        return krt_patches.apply(sub)
    except krt_patches.PatchError as exc:
        kind = Refused if isinstance(exc, krt_patches.EditedError) else ProvisionError
        raise kind(str(exc)) from exc


def exclude_artifacts(sub: Path) -> str:
    """Make git ignore what this script creates in the submodule (SR-2038).

    Appends the missing :data:`PROVISIONED_ARTIFACTS` to the submodule's
    ``info/exclude`` — found with ``git rev-parse --git-path``, which follows the
    ``.git`` FILE a submodule has instead of a directory. Never the tracked
    ``.gitignore``: editing that would dirty the submodule, which is the bug.
    Idempotent: an entry already present is not appended twice.
    """
    rel = _git("rev-parse", "--git-path", "info/exclude", cwd=sub)
    if rel is None:
        raise ProvisionError(f"could not locate info/exclude for {sub}")
    path = Path(rel)
    if not path.is_absolute():
        path = sub / path
    text = path.read_text() if path.exists() else ""
    present = {ln.strip() for ln in text.splitlines()}
    missing = [p for p in PROVISIONED_ARTIFACTS if p not in present]
    if not missing:
        return "already excluded"
    path.parent.mkdir(parents=True, exist_ok=True)
    block = ("" if not text or text.endswith("\n") else "\n")
    block += "# provision_krt.py artifacts (SR-2038)\n" if not present & set(
        PROVISIONED_ARTIFACTS) else ""
    block += "".join(f"{p}\n" for p in missing)
    with open(path, "a") as fh:
        fh.write(block)
    return f"excluded {', '.join(missing)} in {path}"


# --- 2. deps venv ------------------------------------------------------------

def deps_ok(python: Path) -> bool:
    if not python.exists():
        return False
    proc = _run([str(python), "-c", DEPS_PROBE], check=False, timeout=300,
                quiet=True)
    return proc.returncode == 0


def routing_requirements(text: str) -> str:
    """``text`` without the :data:`NOT_FOR_ROUTING` packages. A file that names
    none comes back unchanged, so its shared venv keeps its name."""
    kept = [ln for ln in text.splitlines(keepends=True)
            if re.split(r"[^\w.-]", ln.strip(), maxsplit=1)[0].lower() not in NOT_FOR_ROUTING]
    return "".join(kept)


def venv_key(sub: Path) -> tuple[str, str]:
    req = sub / "requirements.txt"
    text = routing_requirements(req.read_text() if req.exists() else FALLBACK_REQUIREMENTS)
    digest = hashlib.sha256(text.encode()).hexdigest()[:12]
    return f"venv-{sys.implementation.cache_tag}-{digest}", text


def ensure_shared_venv(root: Path, sub: Path) -> Path:
    name, requirements = venv_key(sub)
    venv = root / name
    py = venv / "bin/python"
    if deps_ok(py):
        return venv
    with cache_lock(root):
        if deps_ok(py):                      # somebody else just built it
            return venv
        repair = py.exists()
        if not repair:
            _log(f"creating shared deps venv {venv}")
            _run([sys.executable, "-m", "venv", "--clear", str(venv)])
        req = venv / "requirements.txt"
        # A pin whose requirements.txt predates Pillow would fail the probe
        # after every repair (SR-2935); the venv's name still keys the file.
        if "pillow" not in requirements.lower():
            requirements += "Pillow\n"
        req.write_text(requirements)
        pip = [str(py), "-m", "pip", "install", "-q", "--disable-pip-version-check"]
        _log(("repairing" if repair else "installing") + " numpy/scipy/shapely/Pillow")
        # --force-reinstall on a repair: pip reads an intact dist-info as
        # "already satisfied" even when the package files are gone (SR-1615).
        _run([*pip, *(["--force-reinstall"] if repair else []), "-r", str(req)],
             timeout=1800)
        if not deps_ok(py):
            raise ProvisionError(f"{py} still cannot run: {DEPS_PROBE}")
    return venv


def link_venv(sub: Path, venv: Path) -> str:
    link = sub / ".venv"
    if link.is_symlink():
        if link.resolve() == venv.resolve():
            return "already linked"
        # Only the link goes; say where it pointed so the old venv can be found.
        _log(f"replacing .venv symlink (was -> {os.readlink(link)})")
        link.unlink()
    elif link.exists():
        if deps_ok(link / "bin/python"):
            return f"kept the checkout's own working venv {link}"
        aside = sub / f".venv.broken-{time.strftime('%Y%m%d%H%M%S')}"
        link.rename(aside)
        _log(f"moved a venv that fails the deps probe aside: {aside}")
    link.symlink_to(venv, target_is_directory=True)
    return f"linked -> {venv}"


# --- 3. rust core ------------------------------------------------------------

def platform_tag() -> str:
    return f"{sysconfig.get_platform()}-{platform.machine()}".replace("/", "_")


def core_check(sub: Path, python: Path) -> str | None:
    """None when ``rust_router/grid_router.so`` imports and matches Cargo.toml
    — the same question the router asks at startup (SR-1540) — else the reason."""
    if (sub / "py_router/startup_checks.py").exists():
        code = ("import sys; sys.path.insert(0, 'py_router'); import startup_checks; "
                "startup_checks.check_rust_library()")
    else:  # pre-SR-522 flat layout
        code = "import sys; sys.path.insert(0, 'rust_router'); import grid_router"
    proc = _run([str(python), "-c", code], cwd=sub, check=False, timeout=120,
                quiet=True)
    if proc.returncode == 0:
        return None
    return ((proc.stderr or proc.stdout).strip().splitlines() or ["failed"])[-1]


def core_key(sub: Path) -> str | None:
    """``<rust_router tree sha>-<platform>``, or None when the crate has
    uncommitted edits (then its HEAD tree does not describe the build, and
    nothing may be published for it)."""
    tree = _git("rev-parse", "HEAD:rust_router", cwd=sub)
    if tree is None:
        return None
    if _git("status", "--porcelain", "--untracked-files=no", "--", "rust_router",
            cwd=sub):
        return None
    return f"{tree}-{platform_tag()}"


def ensure_core(root: Path, sub: Path, python: Path) -> str:
    so = sub / "rust_router/grid_router.so"
    key = core_key(sub)
    cached = root / "core" / key / "grid_router.so" if key else None

    def publish() -> None:
        if cached is None or cached.exists():
            return
        cached.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=cached.parent, prefix=".grid_router.")
        os.close(fd)
        shutil.copy2(so, tmp)
        os.replace(tmp, cached)
        (cached.parent / "source.json").write_text(json.dumps(
            {"built_in": str(sub), "head": submodule_head(sub),
             "at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}, indent=2))

    if so.exists() and core_check(sub, python) is None:
        with cache_lock(root):
            publish()
        return "already built" + ("" if key else " (crate dirty: not cached)")
    if cached is not None and cached.exists():
        shutil.copy2(cached, so)
        why = core_check(sub, python)
        if why is None:
            return f"copied from cache {cached.parent.name}"
        _log(f"cached core {cached} fails its check ({why}); rebuilding")
        with cache_lock(root):
            cached.unlink(missing_ok=True)   # so publish() replaces it
    with cache_lock(root):
        if cached is not None and cached.exists() and not so.exists():
            shutil.copy2(cached, so)
            if core_check(sub, python) is None:
                return f"copied from cache {cached.parent.name}"
        _log("building the rust core (build_router.py: prebuilt download, "
             "else cargo) — once per rust_router tree")
        _run([str(python), "build_router.py"], cwd=sub, timeout=1800)
        why = core_check(sub, python)
        if why is not None:
            raise ProvisionError(f"build_router.py finished but the core fails "
                                 f"its startup check: {why}")
        publish()
    return "built" + (f" and cached as {key}" if key else " (crate dirty: not cached)")


# --- 4. verify ---------------------------------------------------------------

_VERIFY = r"""
import json, sys
from pathlib import Path
from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend, krt_pin_status
k = KiCadRoutingToolsBackend()
ok, why = k.available()
out = {"dir": str(k.dir), "version": k.version, "python": k.python,
       "available": ok, "why": why, "pin": krt_pin_status()}
if ok and len(sys.argv) > 1:
    import tempfile, time
    t = time.monotonic()
    with tempfile.TemporaryDirectory() as td:
        res = k.route_pcb(Path(sys.argv[1]), Path(td) / "routed.kicad_pcb",
                          nets=["*", "!GND"], timeout_s=300)
        segs = (Path(td) / "routed.kicad_pcb").read_text().count("(segment") \
            if res.ok else 0
    out["route"] = {"ok": res.ok, "reason": res.reason, "segments": segs,
                    "routed": len(res.stats.get("routed_single") or []),
                    "seconds": round(time.monotonic() - t, 1)}
print("VERIFY_JSON=" + json.dumps(out, default=str))
"""


def verify(repo_root: Path, sub: Path, route_check: bool) -> dict:
    pkg = repo_root / "kicad_mcp"
    env = {k: v for k, v in os.environ.items()
           if k not in ("KICAD_ROUTING_TOOLS_DIR", "KICAD_ROUTING_TOOLS_PYTHON")}
    # Import kicad_mcp from THIS tree, never from whichever checkout the
    # interpreter's site-packages points at (memory: tmp_script_imports_the_
    # wrong_worktree).
    env["PYTHONPATH"] = str(pkg) + os.pathsep + env.get("PYTHONPATH", "")
    cmd = [sys.executable, "-c", _VERIFY]
    if route_check:
        cmd.append(str(repo_root / FIXTURE_PCB_REL))
    proc = subprocess.run(cmd, cwd=str(pkg), env=env, capture_output=True,
                          text=True, timeout=900, check=False)
    line = next((ln for ln in proc.stdout.splitlines()
                 if ln.startswith("VERIFY_JSON=")), None)
    if line is None:
        tail = "\n".join((proc.stdout + proc.stderr).strip().splitlines()[-15:])
        raise ProvisionError(f"verification could not run (is this the kicad_mcp "
                             f"venv's python?):\n{tail}")
    got = json.loads(line.split("=", 1)[1])
    failures = []
    if Path(got["dir"]).resolve() != sub.resolve():
        failures.append(f"kicad_mcp resolved {got['dir']}, not {sub}")
    if not got["available"]:
        failures.append(f"available() is False: {got['why']}")
    if not got["pin"].get("matches"):
        failures.append(f"krt_pin_status mismatch: {got['pin'].get('reason')}")
    if route_check and got["available"]:
        r = got.get("route") or {}
        if not r.get("ok") or not r.get("segments"):
            failures.append(f"the real route did not produce copper: {r}")
    if failures:
        raise ProvisionError("verification failed:\n  " + "\n  ".join(failures))
    return got


# --- main --------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo-root", default=None,
                    help="SilkRein checkout to provision (default: this script's tree)")
    ap.add_argument("--no-route-check", action="store_true",
                    help="skip the real route on the fixture board")
    args = ap.parse_args(argv)

    repo_root = (Path(args.repo_root) if args.repo_root
                 else Path(__file__).resolve().parents[1]).resolve()
    sub = repo_root / SUBMODULE_REL
    root = cache_root()
    if os.environ.get("KICAD_ROUTING_TOOLS_DIR"):
        _log("note: KICAD_ROUTING_TOOLS_DIR is set in this shell; it overrides the "
             "pin at runtime. Verification below runs without it.")
    t0 = time.monotonic()
    steps: list[tuple[str, str, float]] = []

    def step(name, fn, *a):
        t = time.monotonic()
        result = fn(*a)
        if isinstance(result, dict):         # verify: say what ran, briefly
            shown = (f"v{result['version']} python={result['python']} "
                     f"pin_matches={result['pin'].get('matches')} "
                     f"route={result.get('route', 'skipped')}")
        else:
            shown = str(result)
        steps.append((name, shown, time.monotonic() - t))
        _log(f"{name:<10} {steps[-1][1]}  ({steps[-1][2]:.1f} s)")
        return result

    try:
        pin = gitlink_sha(repo_root)
        _log(f"tree {repo_root}  pin {pin[:12]}  cache {root}")
        with cache_lock(root):               # two runs on one tree take turns
            step("submodule", ensure_submodule, repo_root, sub, pin)
            step("exclude", exclude_artifacts, sub)
            step("patches", ensure_patches, repo_root, sub)
        venv = step("deps venv", ensure_shared_venv, root, sub)
        step(".venv", link_venv, sub, venv)
        step("rust core", ensure_core, root, sub, sub / ".venv/bin/python")
        got = step("verify", verify, repo_root, sub, not args.no_route_check)
    except ProvisionError as exc:
        print(f"::error::provision_krt: {exc}")
        return exc.exit_code

    route = got.get("route")
    _log(f"OK in {time.monotonic() - t0:.1f} s: KRT v{got['version']} at {got['dir']} "
         f"(pin {pin[:8]} matches)" + (
             f"; real route: {route['routed']} nets, {route['segments']} segments "
             f"in {route['seconds']} s" if route else ""))
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())

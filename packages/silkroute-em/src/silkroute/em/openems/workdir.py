"""Ownership of openEMS simulation working directories — issue SR-867.

Every solver entry point in this package writes its engine output into a
directory. Two things can be true of that directory, and until SR-867 the code
made them indistinguishable:

* **The caller named it** (``sim_dir="…"``). That is a deliberate *keep the
  artifacts* request — field dumps, ``openems_engine.log``, the port ``.dat``
  files. Several debugging workflows and every study script under
  ``scripts/`` depend on it, so a caller-supplied directory is **never**
  created, moved or removed by this module. It is the caller's. (The engine
  wrapper :func:`~.health.run_engine_logged` does clear a sim dir's *contents*
  before stepping, ``cleanup=True`` — long-standing behaviour, not this
  module's. The directory, and everything the run puts in it, survive.)
* **Nobody named it** and the solve fell back to ``tempfile.mkdtemp()``. That
  directory had no owner at all: ``FDTD.Run(cleanup=True)`` removes openEMS's
  *own* intermediates from inside it and nothing ever removed the directory
  itself. Measured cost: 2,673 leaked dirs / 837 MB swept off the dev box on
  2026-08-04, of which the openEMS prefixes were ~78 % of the count and
  essentially all of the bytes, after ``/`` hit 99 % full.

The fix is **declared, bounded retention** rather than a silent unbounded
keep — the same shape ``footprints.drc_runner`` already uses for its
``keep_artifacts`` flag:

.. code-block:: text

    sim_dir="…"                      → caller owns it, kept, untouched
    sim_dir=None                     → we own it, REMOVED when the call returns
    sim_dir=None, keep_sim_dir=True  → we made it, you asked to keep it, kept

Removal happens on the normal return *and* on an exception, and it happens
after all post-processing (``CalcPort`` / ``CalcNF2FF`` / PEC-dump parsing all
read back out of the directory, so it cannot be released earlier).

Because a removed directory must not be reported as if it still existed, a
dict result whose ``sim_path`` pointed at a directory we removed comes back
with ``sim_path: None``. Every result gains ``sim_dir_kept: bool`` so the
caller can tell the three cases apart without guessing.

⚠ The removal is unconditional on the *result*: a failed solve
(``ok: False``) loses its workdir too. That is deliberate — a conditional
contract is one nobody can state, and a failing solve is exactly the one you
want to re-run anyway. To keep the evidence, re-run with ``keep_sim_dir=True``
or an explicit ``sim_dir``; the error strings say so.
"""
from __future__ import annotations

import contextlib
import functools
import os
import shutil
import tempfile
from collections.abc import Callable, Iterator

#: Appended to the ``error`` of a failed run whose fallback workdir we removed,
#: so a message that names a now-deleted path says how to get it back.
RERUN_HINT = ("(workdir removed — re-run with keep_sim_dir=True or an explicit "
              "sim_dir to keep it)")


class EnergyNeverDecayed(RuntimeError):
    """The engine finished with its field energy still at its peak (SR-3499).

    Raised by :func:`~.health.run_engine_logged` and turned into the solver
    entry point's result by :func:`manages_sim_workdir`, so no entry point
    goes on to read S-parameters off such a run. ``refusal`` is that result:
    ``{ok: False, refused: "energy_never_decayed", error, engine_health}``.
    """

    def __init__(self, refusal: dict):
        super().__init__(refusal.get("error"))
        self.refusal = refusal


def refusal_of(result: dict) -> dict:
    """``{"refused": code}`` when a solver result refused (SR-3499), else ``{}``
    — for a caller that re-shapes a failed solve into its own result, so the
    structured code is not reduced to an error string on the way out."""
    code = result.get("refused") if isinstance(result, dict) else None
    return {"refused": code} if code else {}


def _run_entry_point(fn: Callable, args: tuple, kwargs: dict, sim_dir: str):
    """``fn`` on ``sim_dir``; a run the engine never decayed comes back as its
    structured refusal instead of an exception (SR-3499)."""
    try:
        return fn(*args, sim_dir=sim_dir, **kwargs)
    except EnergyNeverDecayed as exc:
        return {**exc.refusal, "sim_path": str(sim_dir)}


@contextlib.contextmanager
def preserve_cwd() -> Iterator[None]:
    """Restore the caller's CWD around a call that may ``chdir`` and not return.

    ``openEMS/openEMS.pyx`` (the installed bindings, not this package) has
    exactly one ``chdir`` in it: ``FDTD.Run`` chdirs into the sim directory
    on entry and never chdirs back, on *any* exit path — success, an early
    ``setup_only`` return, or an exception. Wrap every call into ``Run``::

        with preserve_cwd():
            fdtd.Run(str(sim_path), ...)

    Issue SR-942: with :func:`manages_sim_workdir` now removing the fallback
    sim directory on the way out (SR-867), a caller left standing in it by an
    unguarded ``Run`` is standing in a directory that is about to be
    unlinked — ``os.getcwd()`` then raises for the rest of the process.
    """
    cwd = os.getcwd()
    try:
        yield
    finally:
        # `cwd` itself may be gone (unusual, but not our problem to solve
        # here) — leave the process wherever `Run` left it rather than
        # raising out of a `finally`.
        with contextlib.suppress(OSError):
            os.chdir(cwd)


def _safe_getcwd() -> str | None:
    """``os.getcwd()``, or ``None`` if the process is standing in a directory
    that no longer exists (raises ``FileNotFoundError``/``OSError``)."""
    try:
        return os.getcwd()
    except OSError:
        return None


def _is_inside(path: str, directory: str) -> bool:
    """True if ``path`` is ``directory`` or lives under it, both resolved."""
    path_r = os.path.realpath(path)
    dir_r = os.path.realpath(directory)
    return path_r == dir_r or path_r.startswith(dir_r + os.sep)


def _flee_before_rmtree(owned_dir: str, orig_cwd: str | None) -> None:
    """Defense-in-depth for issue SR-942: get the CWD out of ``owned_dir``
    before it is ``rmtree``'d.

    Every ``FDTD.Run`` call site is expected to wrap itself in
    :func:`preserve_cwd`, so in the ordinary case the CWD is already back
    where the caller left it and this is a no-op. But this decorator has no
    control over what a wrapped ``fn`` does with its CWD in general (a
    future call site, a library update, a bug) — so before removing a
    directory we own, check whether the process is standing in it (or
    somewhere ``os.getcwd()`` can't even resolve) and step out first.
    """
    current = _safe_getcwd()
    if current is not None and not _is_inside(current, owned_dir):
        return
    # Either unresolvable or inside the directory we're about to remove.
    target = orig_cwd if orig_cwd is not None and os.path.isdir(orig_cwd) \
        else tempfile.gettempdir()
    try:
        os.chdir(target)
    except OSError:
        os.chdir(tempfile.gettempdir())


def manages_sim_workdir(prefix: str) -> Callable:
    """Give a solver function an owner for its fallback ``sim_dir``.

    Wraps a function that takes a keyword-only ``sim_dir`` and returns a dict.
    The wrapper adds a keyword-only ``keep_sim_dir: bool = False`` and
    guarantees the contract documented at the top of this module. ``prefix`` is
    the ``mkdtemp`` prefix, kept per-call-site so a stray directory still says
    which entry point made it.

    The wrapped function itself never has to think about ownership: it always
    receives a real, existing directory in ``sim_dir``.

    It is also where a run that never decayed becomes a result (SR-3499): every
    solver entry point carries this decorator (the guard test holds that), so
    :class:`EnergyNeverDecayed` raised anywhere under one returns that entry
    point's ``{ok: False, refused: "energy_never_decayed", …}``.
    """
    def decorate(fn: Callable) -> Callable:
        @functools.wraps(fn)
        def wrapper(*args, sim_dir=None, keep_sim_dir: bool = False, **kwargs):
            if sim_dir is not None:
                # Caller's directory. Hands off, whatever happens. Made
                # absolute (#290) so a relative ``sim_dir`` names the same
                # directory after ``FDTD.Run`` chdirs into it, and so the
                # result's ``sim_path`` does not depend on the caller's CWD.
                sim_dir = os.path.abspath(os.fspath(sim_dir))
                result = _run_entry_point(fn, args, kwargs, sim_dir)
                if isinstance(result, dict):
                    result.setdefault("sim_dir_kept", True)
                return result

            orig_cwd = _safe_getcwd()
            path = tempfile.mkdtemp(prefix=prefix)
            try:
                result = _run_entry_point(fn, args, kwargs, path)
            except BaseException:
                _flee_before_rmtree(path, orig_cwd)
                shutil.rmtree(path, ignore_errors=True)
                raise
            if keep_sim_dir:
                if isinstance(result, dict):
                    result.setdefault("sim_dir_kept", True)
                return result
            _flee_before_rmtree(path, orig_cwd)
            shutil.rmtree(path, ignore_errors=True)
            if isinstance(result, dict):
                result["sim_dir_kept"] = False
                if result.get("sim_path"):
                    result["sim_path"] = None
                if not result.get("ok", True) and isinstance(
                        result.get("error"), str) and path in result["error"]:
                    result["error"] = f"{result['error']} {RERUN_HINT}"
            return result

        # Marker the guard test asserts on: a new solver entry point that
        # forgets this decorator is what let the leak class exist at all.
        wrapper.manages_sim_workdir = prefix          # type: ignore[attr-defined]
        return wrapper
    return decorate

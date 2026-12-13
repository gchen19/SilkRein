"""SR-1540 — setup-krt's "is the rust core built?" guard must check the VERSION.

The guard used to glob for `grid_router*.so` and take the "already built" fast
path whenever one existed. On the persistent self-hosted workspace that meant
SR-1450's bump to KRT 0.22.0 left a **0.18.2** core in place, and every lane that
actually *invokes* the router died with::

    Rust router version mismatch: installed=0.18.2, Cargo.toml=0.22.0

The import-only KRT gates (SR-1111/SR-1517) cannot catch this — the module imports
perfectly well, it is simply the wrong build. So the provisioning guard has to
ask the same question the router asks at runtime.

This file is the regression gate for that, and it exists because a composite
action's YAML maps to ZERO tests in `.github/ci_affected.py`: without something
importing it by name, a revert to the existence-only form would be invisible to
both CI lanes.
"""
from __future__ import annotations

from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

_ACTION = (Path(__file__).resolve().parents[2]
           / ".github/actions/setup-krt/action.yml")

_ERR_NO_STEP = "setup-krt has no KRT provisioning step"


def _provision_step() -> dict:
    action = yaml.safe_load(_ACTION.read_text())
    for step in action["runs"]["steps"]:
        if "Provision the KRT per-checkout runtime" in step.get("name", ""):
            return step
    raise AssertionError(_ERR_NO_STEP)


def test_action_file_exists_and_parses():
    assert _ACTION.exists(), _ACTION
    assert _provision_step()["run"].strip(), "provisioning step has an empty script"


def test_guard_consults_the_rust_core_version():
    """The condition must run the runtime check, not test for a file."""
    run = _provision_step()["run"]
    assert "check_rust_library" in run, (
        "the provisioning guard no longer consults check_rust_library — an "
        "existence-only check lets a STALE grid_router.so satisfy it (SR-1540)")


def test_guard_is_not_existence_only():
    """No bare `.so` glob may decide whether to rebuild.

    `ls -l rust_router/grid_router*.so` at the end of the step is informational
    and harmless; what must not come back is a `compgen -G` (or `[ -f ]`) that
    *gates* the rebuild on a file merely being present.
    """
    run = _provision_step()["run"]
    assert "compgen -G" not in run, (
        "the existence-only glob guard is back (SR-1540): a 0.18.2 .so satisfies "
        "it on a 0.22.0 checkout")
    gating = [ln for ln in run.splitlines()
              if ln.lstrip().startswith(("if ", "elif ")) and "grid_router" in ln]
    assert not gating, f"a rebuild decision still keys on a .so path: {gating}"


def test_rebuild_is_the_failure_direction():
    """A missing/unimportable/skewed core must take the BUILD branch.

    The guard is `if ! <check>; then build`, so every failure mode — no venv, no
    core, wrong version — rebuilds. Asserting the negation is present stops a
    well-meaning `if <check>; then` inversion, which would rebuild only when the
    core was already correct.
    """
    run = _provision_step()["run"]
    assert 'if ! "${PWD}/.venv/bin/python"' in run, (
        "the guard must be negated (`if ! <check>`) so a failed check rebuilds")

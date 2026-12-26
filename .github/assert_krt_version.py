#!/usr/bin/env python3
"""Assert that kicad_mcp resolves the PINNED KRT submodule — and say so in the log.

Two KiCadRoutingTools checkouts exist on the Linux box:

  * ``references/KiCadRoutingTools`` — the git submodule, pinned by the
    superproject commit: the official KRT, with SilkRein's patches on top (#908).
  * ``~/.local/opt/KiCadRoutingTools`` — the legacy standalone install
    (v0.15.11). ``kicad_mcp.autorouter.routability._find_krt_dir`` used to fall
    back to it whenever the submodule's rust core was unbuilt; since SR-1567
    item 1 it is used only when the tree has no submodule at all or
    ``KICAD_ROUTING_TOOLS_DIR`` names it — an unprovisioned pin is refused.

No workflow used to check out submodules, so every CI lane resolved the legacy
v0.15.11 — two minors behind the pin. That is not cosmetic: SR-1074 was a
behaviour delta *between the two versions*, and with the reverted product code
it reproduced as 2 FAILED on v0.18.2 and 11 passed (green) on v0.15.11. CI
structurally could not see the class of drift it was meant to catch (SR-1111).

This script is the gate that keeps that from happening again. It resolves KRT
through the product's own discovery path — not by re-implementing it — and
fails if the answer is anything other than the pinned submodule.

Usage::

    python .github/assert_krt_version.py                  # repo root inferred
    python .github/assert_krt_version.py --expect 0.25.0  # extra hard pin
    python .github/assert_krt_version.py --repo-root /path/to/SilkRoute

Exit codes: 0 = the resolved KRT is the pinned submodule; 1 = it is not (or
the submodule is missing/unbuilt).
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

SUBMODULE_REL = "references/KiCadRoutingTools"


def _err(msg: str) -> None:
    # ::error:: makes it an annotation on GitHub and is harmless locally.
    print(f"::error::{msg}")


def _gitlink_sha(repo_root: Path) -> str:
    """The commit the superproject pins the submodule to, for the log."""
    try:
        out = subprocess.run(
            ["git", "-C", str(repo_root), "submodule", "status", SUBMODULE_REL],
            capture_output=True, text=True, timeout=30, check=False)
        return (out.stdout or out.stderr).strip() or "unknown"
    except (OSError, subprocess.SubprocessError) as e:
        return f"unknown ({type(e).__name__}: {e})"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo-root", default=None,
                    help="SilkRein checkout root (default: inferred from this file)")
    ap.add_argument("--expect", default=None,
                    help="additionally require this exact version string "
                         "(the submodule's own VERSION is always required)")
    args = ap.parse_args(argv)

    repo_root = Path(args.repo_root).resolve() if args.repo_root \
        else Path(__file__).resolve().parents[1]
    sub = (repo_root / SUBMODULE_REL).resolve()

    print("=" * 72)
    print("KRT resolution gate (SR-1111)")
    print("=" * 72)
    print(f"repo root                 : {repo_root}")
    print(f"pinned submodule          : {sub}")
    print(f"gitlink                   : {_gitlink_sha(repo_root)}")
    print(f"KICAD_ROUTING_TOOLS_DIR   : "
          f"{os.environ.get('KICAD_ROUTING_TOOLS_DIR', '<unset>')}")
    print(f"KICAD_ROUTING_TOOLS_PYTHON: "
          f"{os.environ.get('KICAD_ROUTING_TOOLS_PYTHON', '<unset>')}")

    # The populated-checkout probe is ``VERSION`` — the file this script reads
    # on the very next line — and NOT a file that merely happens to sit at the
    # KRT root today (SR-1517).
    #
    # It was ``route.py`` until 0.22.0. `beff1e7d` (SR-1450, "re-sync KRT to
    # upstream 0.22.0; the backend finds the `py_router/` layout") moved the
    # tree, `route.py` went away, and this gate started reporting
    #
    #     the pinned KRT submodule is not checked out at <path>
    #
    # on a checkout that had just succeeded at the pinned SHA with the pinned
    # VERSION — the step immediately above printed `checked out 'e5e766a3…'`
    # and `pinned VERSION: 0.22.0`. SR-1450 taught the BACKEND the new layout and
    # left the CI gate probing the old one. It took down `orphan-rows` on
    # 2026-09-07 (its first-ever execution) and would have taken `regression`
    # and `freerouting-bbox` with it on their next runs.
    #
    # `VERSION` is the right probe because it is what the gate actually needs:
    # an uninitialised submodule directory is EMPTY, so its absence still means
    # "not checked out", and it does not encode a layout that the next upstream
    # re-sync is free to change. Probing `py_router/` instead would work today
    # and fail on exactly this class of change again.
    vf = sub / "VERSION"
    if not sub.is_dir() or not vf.exists():
        _err(f"the pinned KRT submodule is not checked out at {sub}. "
             "Run `git submodule update --init references/KiCadRoutingTools` "
             "and then `kicad_mcp/.venv/bin/python .github/provision_krt.py`.")
        return 1

    try:
        pinned = vf.read_text().strip()
    except OSError as e:
        _err(f"cannot read {vf}: {e}")
        return 1
    if not pinned:
        _err(f"{vf} is empty — no pinned version to assert against.")
        return 1
    print(f"pinned VERSION            : {pinned}")

    # Resolve through the PRODUCT's discovery path, so this gate measures what
    # the tests will measure rather than a parallel re-implementation of it.
    try:
        from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend, krt_pin_status
    except ImportError:
        pkg = repo_root / "kicad_mcp"
        sys.path.insert(0, str(pkg))
        try:
            from kicad_mcp.autorouter.routability import (
                KiCadRoutingToolsBackend,
                krt_pin_status,
            )
        except ImportError as e:
            _err(f"cannot import kicad_mcp.autorouter.routability ({e}). Run this "
                 "with the project venv, e.g. `kicad_mcp/.venv/bin/python`.")
            return 1

    backend = KiCadRoutingToolsBackend()
    resolved_dir = Path(backend.dir).resolve() if backend.dir else None
    ok, why = backend.available()

    print(f"resolved by product path  : {resolved_dir}")
    print(f"resolved version          : {backend.version}")
    print(f"resolved python           : {backend.python}")
    print(f"backend.available()       : {ok}{('  — ' + why) if why else ''}")
    print("=" * 72)

    failures: list[str] = []
    if resolved_dir != sub:
        failures.append(
            f"kicad_mcp resolved KRT at {resolved_dir}, NOT the pinned submodule "
            f"{sub}. Set KICAD_ROUTING_TOOLS_DIR to the submodule (and build its "
            "rust core) — otherwise this lane exercises a different KRT than the "
            "one this commit pins, which is SR-1111.")
    if backend.version != pinned:
        failures.append(
            f"resolved KRT version {backend.version!r} != pinned submodule "
            f"VERSION {pinned!r}.")
    if args.expect and backend.version != args.expect:
        failures.append(
            f"resolved KRT version {backend.version!r} != --expect {args.expect!r}.")
    if not ok:
        failures.append(
            f"the resolved KRT is not usable: {why} A KRT-backed lane that cannot "
            "run KRT reads green by skipping, which is the failure mode SR-1074/SR-1088 "
            "were about.")

    if resolved_dir == sub:
        pin = krt_pin_status(sub)
        print(f"SilkRein's patches        : {pin.get('patches', 'not checked')}")
        if not pin["matches"]:
            failures.append(f"{pin['reason']}. Remedy: {pin['remedy']}")

    if failures:
        for f in failures:
            _err(f)
        return 1

    print(f"OK: kicad_mcp resolves the pinned KRT submodule, v{backend.version} "
          f"at {resolved_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

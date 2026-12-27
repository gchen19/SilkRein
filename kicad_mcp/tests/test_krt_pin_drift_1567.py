"""SR-1567 item 4 — resolving the pinned submodule is not the same as being AT the pin.

``krt_pin_status`` asked one question: "did discovery land on
``references/KiCadRoutingTools``?" That closed SR-1315's fallback hole and left the
*staleness* hole open. ``git pull`` moves the superproject's **gitlink**; the
submodule checkout stays where it was until somebody runs ``git submodule
update``, which nothing here enforces. So a tree can be on a commit that pins
KRT 0.22.0 while routing with the 0.18.2 it still has on disk, and the old check
answered:

    krt_pin_status()["matches"]  ->  True
    krt_pin_warning()            ->  None

Two minors of behaviour difference, reported as "on the pin". That silence is
how SR-1578 came to read "KRT 0.22.0 reports 0 placement-bound nets" as a version
property when, re-measured, no version said 0 (0.15.11 -> 6, 0.18.2 -> 6,
0.22.0 -> 2).

These build REAL git repositories — a superproject with a gitlink and a
submodule checkout that can be moved off it — because the thing under test is a
``git rev-parse`` of a gitlink. A ``tmp_path`` full of plain directories, which
is what the rest of ``test_krt_pin_status.py`` uses, cannot exercise it at all:
it has no gitlink to be stale against, which is exactly why those tests keep
passing here (an unreadable sha must degrade to "cannot tell", never to a false
mismatch).
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from silkrein.route.autorouter import krt_patches

from kicad_mcp.autorouter import routability as R
from tests.util.rebind import rebind_everywhere

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


def _git(*args: str, cwd: Path) -> str:
    out = subprocess.run(("git", *args), capture_output=True, text=True,
                         cwd=str(cwd), check=True)
    return out.stdout.strip()


def _init(d: Path) -> None:
    d.mkdir(parents=True, exist_ok=True)
    _git("init", "-q", "-b", "main", cwd=d)
    _git("config", "user.email", "t@t", cwd=d)
    _git("config", "user.name", "t", cwd=d)
    _git("config", "commit.gpgsign", "false", cwd=d)
    _git("config", "protocol.file.allow", "always", cwd=d)


def _krt_repo(root: Path) -> tuple[Path, str, str]:
    """A KRT-shaped repo with two commits: ``(path, old_sha, new_sha)``."""
    d = root / "krt"
    _init(d)
    (d / "rust_router").mkdir()
    (d / "rust_router" / "grid_router.so").write_bytes(b"")
    (d / "route.py").write_text("# krt\n")
    (d / "VERSION").write_text("0.18.2\n")
    _git("add", "-A", cwd=d)
    _git("commit", "-qm", "v0.18.2", cwd=d)
    old = _git("rev-parse", "HEAD", cwd=d)
    (d / "VERSION").write_text("0.22.0\n")
    _git("add", "-A", cwd=d)
    _git("commit", "-qm", "v0.22.0", cwd=d)
    return d, old, _git("rev-parse", "HEAD", cwd=d)


@pytest.fixture
def super_repo(tmp_path):
    """A superproject pinning KRT at its NEWER commit, submodule checked out
    there. Returns ``(sub_path, pinned_sha, older_sha)``."""
    krt, old, new = _krt_repo(tmp_path)
    sup = tmp_path / "super"
    _init(sup)
    (sup / "README").write_text("x\n")
    _git("add", "-A", cwd=sup)
    _git("commit", "-qm", "init", cwd=sup)
    (sup / "references").mkdir()
    _git("-c", "protocol.file.allow=always", "submodule", "add", "-q",
         str(krt), "references/KiCadRoutingTools", cwd=sup)
    _git("commit", "-qm", "pin krt", cwd=sup)
    sub = sup / "references" / "KiCadRoutingTools"
    assert _git("rev-parse", "HEAD", cwd=sub) == new
    return sub, new, old


def _point_at(monkeypatch, sub: Path, tmp_path: Path):
    """Discovery resolves ``sub`` as the in-repo submodule, with an install
    present so a fallback would be visible if one happened."""
    inst = tmp_path / "installed"
    (inst / "rust_router").mkdir(parents=True)
    (inst / "VERSION").write_text("0.15.11\n")
    (inst / "rust_router" / "grid_router.so").write_bytes(b"")
    monkeypatch.delenv("KICAD_ROUTING_TOOLS_DIR", raising=False)
    rebind_everywhere(monkeypatch, R, "_inrepo_krt", lambda: sub)
    # A provisioned pin carries our patches (#908); this file is about the commit.
    monkeypatch.setattr(krt_patches, "status",
                        lambda _tree: {"state": krt_patches.APPLIED, "version": "x",
                                       "detail": ""})
    rebind_everywhere(monkeypatch, R, "_DEFAULT_KRT_DIR", inst)


def test_at_the_pin_is_a_match(super_repo, tmp_path, monkeypatch):
    """The control: on the pinned commit nothing warns, and the shas are
    reported so a reader can check rather than trust."""
    sub, pinned, _older = super_repo
    _point_at(monkeypatch, sub, tmp_path)
    st = R.krt_pin_status()
    assert st["matches"] is True, st
    assert st["pinned_sha"] == pinned and st["resolved_sha"] == pinned, st
    assert R.krt_pin_warning() is None


def test_a_submodule_behind_its_gitlink_is_a_MISMATCH(super_repo, tmp_path,
                                                      monkeypatch):
    """The bug. Same path, same discovery, submodule moved back one commit —
    which is what a `git pull` without `git submodule update` leaves behind."""
    sub, pinned, older = super_repo
    _git("checkout", "-q", older, cwd=sub)
    _point_at(monkeypatch, sub, tmp_path)

    st = R.krt_pin_status()
    assert st["matches"] is False, st
    assert st["pinned_sha"] == pinned and st["resolved_sha"] == older, st
    assert older[:8] in st["reason"] and pinned[:8] in st["reason"], st
    assert "provision_krt.py" in st["remedy"], st


def test_the_drift_warning_leads_with_the_shas(super_repo, tmp_path,
                                               monkeypatch):
    """The generic warning says "using X instead of the pinned submodule X" —
    the same path twice, and often the same VERSION string, since the file only
    changes once you update. The shas are the distinguishing fact, so the drift
    shape gets its own sentence."""
    sub, pinned, older = super_repo
    _git("checkout", "-q", older, cwd=sub)
    _point_at(monkeypatch, sub, tmp_path)

    warn = R.krt_pin_warning()
    assert warn and warn.startswith("KRT PIN DRIFT:"), warn
    assert older[:8] in warn and pinned[:8] in warn, warn
    assert "provision_krt.py" in warn, warn
    # and it must not degenerate into the same-path-twice sentence
    assert "instead of the pinned submodule" not in warn, warn


def test_an_unreadable_sha_degrades_to_cannot_tell(tmp_path, monkeypatch):
    """A plain directory — a source tarball, a wheel install, an unpopulated
    submodule — has no gitlink. That must leave the verdict exactly where it
    was, never turn into a false mismatch. This is why the rest of
    ``test_krt_pin_status.py`` still passes unchanged."""
    sub = tmp_path / "submodule"
    (sub / "rust_router").mkdir(parents=True)
    (sub / "VERSION").write_text("0.18.2\n")
    (sub / "rust_router" / "grid_router.so").write_bytes(b"")
    _point_at(monkeypatch, sub, tmp_path)

    st = R.krt_pin_status()
    assert st["matches"] is True, st
    assert st["pinned_sha"] is None, st
    assert R.krt_pin_warning() is None


def test_pin_shas_never_raise_on_a_non_repo(tmp_path):
    """The helper is called on every status read, including from the MCP
    surface. A missing git, a bare directory, a path that is not there at all —
    none of them may raise."""
    assert R._krt_pin_shas(tmp_path / "nope") == (None, None)
    (tmp_path / "plain").mkdir()
    assert R._krt_pin_shas(tmp_path / "plain") == (None, None)

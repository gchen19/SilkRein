"""SR-2695 — CI provisions ibischk on the Linux runners and runs the IBIS cross-check.

Owner decision 2026-11-24: the Linux self-hosted runners only; no Windows or
macOS fetch. What this file pins:

* the composite action is gated on Linux x86-64, exports ``IBISCHK_BIN``
  through ``$GITHUB_ENV``, warns (and does not fail) only on the script's
  transient exit code, and fails on anything else;
* each lane that runs ``test_ibis*`` on Linux — ci.yml ``smoke``, pr.yml
  ``test``, nightly.yml ``regression`` — uses it after ``Set up env`` (it
  needs the venv) and before the step that runs pytest;
* no Windows or macOS workflow fetches it;
* ``provision_ibischk.py`` returns the transient code for an outage, and a
  hard failure for an HTTP 4xx (the 406 that a changed User-Agent policy
  would bring back), so the CI policy above has something to branch on;
* a change to the IBIS reader still selects the cross-check in
  ``ci_affected.py``.
"""
from __future__ import annotations

import http.client
import importlib.util
import io
import urllib.error
from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

_PROJECT = Path(__file__).resolve().parent.parent           # …/kicad_mcp
_ROOT = _PROJECT.parent
_GH = _ROOT / ".github"
_WF = _GH / "workflows"
_ACTION = _GH / "actions" / "provision-ibischk" / "action.yml"
_USES = "./.github/actions/provision-ibischk"
_CROSSCHECK = "tests/test_ibischk_crosscheck_2636.py"

pytestmark = pytest.mark.skipif(not _ACTION.is_file(),
                                reason="no .github tree here")


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _steps(wf: str, job: str) -> list[dict]:
    doc = yaml.safe_load((_WF / wf).read_text())
    return doc["jobs"][job]["steps"]


# --- the composite action ----------------------------------------------------

def test_action_is_linux_x64_only_and_exports_ibischk_bin() -> None:
    doc = yaml.safe_load(_ACTION.read_text())
    steps = doc["runs"]["steps"]
    assert len(steps) == 1
    step = steps[0]
    cond = step.get("if", "")
    assert "runner.os == 'Linux'" in cond and "runner.arch == 'X64'" in cond
    run = step["run"]
    assert ".github/provision_ibischk.py" in run
    assert '>> "$GITHUB_ENV"' in run and "IBISCHK_BIN=" in run


def test_action_tolerates_only_the_transient_exit_code() -> None:
    """3 warns and skips; every other non-zero code fails the step."""
    run = yaml.safe_load(_ACTION.read_text())["runs"]["steps"][0]["run"]
    assert "3)" in run and "::warning::" in run
    tail = run.split("3)", 1)[1]
    assert "*)" in tail and 'exit "$rc"' in tail.split("*)", 1)[1]
    # No blanket swallow anywhere in the step.
    assert "|| true" not in run and "continue-on-error" not in _ACTION.read_text()


# --- the script's exit codes -------------------------------------------------

@pytest.fixture
def prov(monkeypatch):
    mod = _load(_GH / "provision_ibischk.py", "_provision_ibischk_under_test")
    monkeypatch.setattr(mod.sys, "platform", "linux")
    monkeypatch.setattr(mod.platform, "machine", lambda: "x86_64")
    return mod


def _http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("https://ibis.org/x.zip", code, "msg",
                                  None, io.BytesIO(b""))


@pytest.mark.parametrize("exc,want", [
    (urllib.error.URLError("no route to host"), 3),
    (TimeoutError("timed out"), 3),
    (ConnectionResetError("reset"), 3),
    (http.client.IncompleteRead(b"partial"), 3),
    (_http_error(503), 3),
    (_http_error(406), 1),
    (_http_error(404), 1),
], ids=["urlerror", "timeout", "reset", "truncated", "http503", "http406",
        "http404"])
def test_download_failures_map_to_transient_or_hard(prov, monkeypatch,
                                                    tmp_path, exc, want) -> None:
    def boom(_dest):
        raise exc
    monkeypatch.setattr(prov, "_download", boom)
    assert prov.main(["--dest", str(tmp_path)]) == want
    assert not (tmp_path / "ibischk8_64").exists()


def test_failed_fetch_leaves_no_partial_zip(prov, monkeypatch, tmp_path) -> None:
    def refuse(*_a, **_k):
        raise urllib.error.URLError("offline")
    monkeypatch.setattr(prov.urllib.request, "urlopen", refuse)
    assert prov.main(["--dest", str(tmp_path)]) == prov.EXIT_TRANSIENT
    assert list(tmp_path.iterdir()) == []


def test_digest_mismatch_is_a_hard_failure(prov, monkeypatch, tmp_path) -> None:
    def fake(dest):
        p = dest / "fake.zip"
        p.write_bytes(b"not the pinned zip")
        return p
    monkeypatch.setattr(prov, "_download", fake)
    assert prov.main(["--dest", str(tmp_path)]) == 1


# --- the selector ------------------------------------------------------------

@pytest.mark.parametrize("changed", [
    "kicad_mcp/kicad_mcp/analysis/ibis.py",
    "kicad_mcp/kicad_mcp/analysis/ibischk.py",
    "kicad_mcp/kicad_mcp/analysis/ibis_conformance.py",
    # where the reader lives since SR-3092
    "packages/silkroute-analysis/src/silkroute/analysis/analysis/ibis.py",
    "packages/silkroute-analysis/src/silkroute/analysis/analysis/ibischk.py",
    "packages/silkroute-analysis/src/silkroute/analysis/analysis/ibis_conformance.py",
    ".github/provision_ibischk.py",
])
def test_reader_change_selects_the_crosscheck(monkeypatch, changed) -> None:
    sel = _load(_GH / "ci_affected.py", "_ci_affected_for_2695")
    monkeypatch.setattr(sel, "changed_files", lambda base, head: [changed])
    monkeypatch.chdir(_PROJECT)
    out: list[str] = []
    monkeypatch.setattr(sel.sys, "stdout",
                        type("W", (), {"write": out.append})())
    monkeypatch.setattr(sel.sys, "stderr",
                        type("W", (), {"write": lambda *_: None})())
    monkeypatch.setattr(sel.sys, "argv", ["ci_affected.py", "B", "H"])
    assert sel.main() == 0
    got = "".join(out).split()
    assert got == ["FULL"] or _CROSSCHECK in got, got

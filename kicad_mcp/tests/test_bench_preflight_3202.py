"""SR-3202 — the extraction bench refuses to start without Anthropic auth, and a
failed extraction never overwrites a paid-for ``ok: true`` checkpoint.

Hermetic: no model is called. Every write goes to ``tmp_path``; the real
``tests/datasets/phase_10b`` checkpoints are only ever read (copied), and the
CLI tests assert they are byte-identical afterwards.
"""
from __future__ import annotations

import json
import shutil
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp.extraction import bench_cost
from kicad_mcp.extraction.extractor import ExtractionResult
from kicad_mcp.extraction.report import failed_sidecar, write_checkpoint

DATASET = Path(__file__).parent / "datasets" / "phase_10b"
REAL_CKPT_DIR = DATASET / "extraction_checkpoints"
SLUG = "LM358_SOIC8"


def _snapshot_real_checkpoints() -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted(REAL_CKPT_DIR.glob("*"))}


def _clear_anthropic_auth(monkeypatch, tmp_path: Path) -> None:
    """No credential from the env, and no on-disk profile the SDK could find."""
    import os
    for name in list(os.environ):
        if name.startswith("ANTHROPIC_"):
            monkeypatch.delenv(name, raising=False)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))


def _forbid_part_runs(monkeypatch) -> list[str]:
    from kicad_mcp.extraction import land_pattern_check, report
    calls: list[str] = []

    def boom(name):
        def _f(*a, **k):
            calls.append(name)
            msg = f"{name} called by a bench that should have refused"
            raise AssertionError(msg)
        return _f

    monkeypatch.setattr(report, "extract_footprint_dims", boom("extract"))
    monkeypatch.setattr(report, "run_benchmark", boom("run_benchmark"))
    monkeypatch.setattr(land_pattern_check, "check_land_pattern", boom("check"))
    from kicad_mcp.extraction import __main__ as cli
    monkeypatch.setattr(cli, "run_benchmark", boom("run_benchmark"))
    monkeypatch.setattr(cli, "write_reports", boom("write_reports"))
    return calls


# --- preflight ---------------------------------------------------------------


def test_bench_without_auth_refuses_before_running_anything(
        monkeypatch, tmp_path, capsys):
    pytest.importorskip("anthropic")  # the real resolver, not a fake
    from kicad_mcp.extraction.__main__ import main
    _clear_anthropic_auth(monkeypatch, tmp_path)
    calls = _forbid_part_runs(monkeypatch)
    before = _snapshot_real_checkpoints()
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    rc = main(["bench", "--slug", SLUG, "--out", str(out_dir)])

    out = capsys.readouterr().out
    assert rc != 0
    assert calls == []
    assert "Refusing" in out and "ANTHROPIC_API_KEY" in out
    assert list(out_dir.iterdir()) == []  # no checkpoints, no reports
    assert _snapshot_real_checkpoints() == before


def test_bench_without_auth_refuses_with_check_pass_too(
        monkeypatch, tmp_path, capsys):
    pytest.importorskip("anthropic")
    from kicad_mcp.extraction.__main__ import main
    _clear_anthropic_auth(monkeypatch, tmp_path)
    calls = _forbid_part_runs(monkeypatch)
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    rc = main(["bench", "--check-pass", "--max-usd", "1000",
               "--model", "claude-opus-5-5", "--out", str(out_dir)])
    assert rc == 3 and calls == []
    assert list(out_dir.iterdir()) == []


def test_dry_run_without_auth_still_works(monkeypatch, tmp_path, capsys):
    from kicad_mcp.extraction.__main__ import main
    _clear_anthropic_auth(monkeypatch, tmp_path)
    calls = _forbid_part_runs(monkeypatch)
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    rc = main(["bench", "--dry-run", "--check-pass", "--slug", SLUG,
               "--out", str(out_dir)])
    out = capsys.readouterr().out
    assert rc == 0 and calls == []
    assert "Dry run: no model was called." in out
    assert "Refusing" not in out
    assert list(out_dir.iterdir()) == []


def _fake_sdk(monkeypatch, **client_attrs) -> None:
    fake = types.ModuleType("anthropic")
    attrs = {"api_key": None, "auth_token": None, "credentials": None,
             **client_attrs}
    fake.Anthropic = lambda: SimpleNamespace(**attrs)
    monkeypatch.setitem(sys.modules, "anthropic", fake)


@pytest.mark.parametrize("attrs", [
    {"api_key": "sk-test"},
    {"auth_token": "tok"},
    {"credentials": object()},  # a profile / workload-identity provider
])
def test_auth_problem_accepts_every_credential_the_client_resolves(
        monkeypatch, attrs):
    _fake_sdk(monkeypatch, **attrs)
    assert bench_cost.auth_problem() is None


def test_auth_problem_names_the_fix_when_nothing_resolves(monkeypatch):
    _fake_sdk(monkeypatch)
    problem = bench_cost.auth_problem()
    assert problem is not None and "ANTHROPIC_API_KEY" in problem


def test_auth_problem_reports_a_client_that_cannot_be_built(monkeypatch):
    fake = types.ModuleType("anthropic")

    def broken():
        msg = "profile 'dev' not found"
        raise RuntimeError(msg)

    fake.Anthropic = broken
    monkeypatch.setitem(sys.modules, "anthropic", fake)
    assert "profile 'dev' not found" in bench_cost.auth_problem()


def test_real_sdk_with_a_key_in_the_env_passes(monkeypatch, tmp_path):
    pytest.importorskip("anthropic")
    _clear_anthropic_auth(monkeypatch, tmp_path)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-not-a-real-key")
    assert bench_cost.auth_problem() is None


def test_preflight_runs_auth_only_for_a_real_run(monkeypatch, capsys):
    seen: list[str] = []
    monkeypatch.setattr(bench_cost, "auth_problem",
                        lambda: seen.append("auth") or "no credential")
    est = {"usd": 1.0, "model": "claude-opus-5-5"}
    assert bench_cost.preflight(est, dry_run=True, max_usd=None) == 0
    assert seen == []
    assert bench_cost.preflight(est, dry_run=False, max_usd=None) == 3
    assert seen == ["auth"]
    monkeypatch.setattr(bench_cost, "auth_problem", lambda: None)
    assert bench_cost.preflight(est, dry_run=False, max_usd=None) is None


def test_a_cap_that_is_no_number_is_no_cap(monkeypatch):
    monkeypatch.setattr(bench_cost, "auth_problem", lambda: None)
    est = {"usd": 1000.0, "model": "claude-opus-5-5"}
    assert bench_cost.preflight(est, dry_run=False, max_usd=float("nan")) == 3
    assert bench_cost.preflight(est, dry_run=False, max_usd=1000.0) is None


# --- checkpoint policy -------------------------------------------------------


def _ok_copy(tmp_path: Path) -> Path:
    """A copy of a real paid-for checkpoint; the original is never written."""
    src = REAL_CKPT_DIR / f"{SLUG}.extraction.json"
    if not src.is_file():
        pytest.skip(f"{src.name} not in this checkout")
    dst = tmp_path / src.name
    shutil.copyfile(src, dst)
    assert json.loads(dst.read_text())["ok"] is True
    return dst


def _failed() -> dict:
    return ExtractionResult(
        ok=False, pdf_path="x.pdf",
        error='TypeError: "Could not resolve authentication method..."',
    ).to_dict()


def test_failed_result_does_not_replace_an_ok_checkpoint(tmp_path):
    ckpt = _ok_copy(tmp_path)
    good = ckpt.read_bytes()
    written = write_checkpoint(ckpt, _failed())
    assert ckpt.read_bytes() == good
    assert written == failed_sidecar(ckpt)
    assert written.name == f"{SLUG}.extraction.failed.json"
    assert json.loads(written.read_text())["ok"] is False


def test_failed_sidecar_is_invisible_to_checkpoint_readers(tmp_path):
    ckpt = _ok_copy(tmp_path)
    write_checkpoint(ckpt, _failed())
    assert sorted(p.name for p in tmp_path.glob("*.extraction.json")) == [ckpt.name]


def test_successful_result_overwrites_and_clears_the_failure(tmp_path):
    ckpt = _ok_copy(tmp_path)
    write_checkpoint(ckpt, _failed())
    fresh = dict(json.loads(ckpt.read_text()), input_tokens=1, wall_seconds=0.5)
    assert write_checkpoint(ckpt, fresh) == ckpt
    assert json.loads(ckpt.read_text())["input_tokens"] == 1
    assert not failed_sidecar(ckpt).exists()


def test_failed_result_with_nothing_to_protect_is_written_in_place(tmp_path):
    ckpt = tmp_path / "NEW_PART.extraction.json"
    assert write_checkpoint(ckpt, _failed()) == ckpt
    assert json.loads(ckpt.read_text())["ok"] is False
    # ...and a second failure over a failure stays in place too.
    assert write_checkpoint(ckpt, _failed()) == ckpt


def test_failed_check_pass_does_not_replace_an_ok_check(tmp_path):
    ckpt = tmp_path / f"{SLUG}.check.json"
    ckpt.write_text(json.dumps({"ok": True, "changed_fields": []}))
    good = ckpt.read_bytes()
    write_checkpoint(ckpt, {"ok": False, "error": "APIError"})
    assert ckpt.read_bytes() == good
    assert (tmp_path / f"{SLUG}.check.failed.json").is_file()


def test_run_benchmark_keeps_the_ok_checkpoint_on_failure(monkeypatch, tmp_path):
    """The 2026-12-04 run end to end: every extraction fails at once."""
    from kicad_mcp.corpus.phase_10b import load_corpus
    from kicad_mcp.extraction import report

    ckpt = _ok_copy(tmp_path)
    good = ckpt.read_bytes()
    monkeypatch.setattr(report, "extract_footprint_dims",
                        lambda *a, **k: ExtractionResult(**{
                            k2: v for k2, v in _failed().items()
                            if k2 in ("ok", "pdf_path", "error")}))
    part = load_corpus().by_slug(SLUG)
    bench = report.run_benchmark(parts=[part], only_with_datasheet=False,
                                 checkpoint_dir=tmp_path)
    assert bench.count("EXTRACT_FAILED") == 1
    assert ckpt.read_bytes() == good
    assert failed_sidecar(ckpt).is_file()


def test_run_benchmark_overwrites_with_a_success(monkeypatch, tmp_path):
    from kicad_mcp.corpus.phase_10b import load_corpus
    from kicad_mcp.extraction import report
    from kicad_mcp.extraction.models import FootprintExtraction

    ckpt = _ok_copy(tmp_path)
    old = json.loads(ckpt.read_text())
    extraction = FootprintExtraction.model_validate(old["extraction"])
    monkeypatch.setattr(report, "extract_footprint_dims",
                        lambda *a, **k: ExtractionResult(
                            ok=True, pdf_path="x.pdf", extraction=extraction,
                            input_tokens=7))
    part = load_corpus().by_slug(SLUG)
    report.run_benchmark(parts=[part], only_with_datasheet=False,
                         checkpoint_dir=tmp_path)
    new = json.loads(ckpt.read_text())
    assert new["ok"] is True and new["input_tokens"] == 7
    assert not failed_sidecar(ckpt).exists()

"""SR-3182 — ``scripts/gen_typical_app_fixtures.py``: datasheet Typical-Application
circuits become held-out fixtures only when the pipeline's own gates accept them.

Hermetic: the two extractors are fakes, ``build_project`` / ERC / DRC are stubs,
the page finder is stubbed, and no API key, network or kicad-cli is touched.
What is protected:

* **Survivors vs rejects.** Only zero ERC errors + zero DRC errors + a checked,
  ok, merge-free ``netlist_partition`` is kept; every other outcome is a reject
  with its stage and reason in the summary.
* **Provenance.** A survivor carries datasheet + sha256, figure pages, model,
  timestamp, gate results and ``render_checked: false``.
* **Money.** ``--dry-run`` calls nothing; a live run without ``--max-usd``, or
  with a ceiling above it, or on an unpriced model, refuses before any call; a
  run stops before a datasheet that would carry spend past the cap.
* **Human review sticks.** A ``render_checked: true`` fixture is never redone.
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import gen_typical_app_fixtures as G  # noqa: E402

M = G._leaf(f"{G.EXTRACTION}/models.py")
MODEL = "claude-opus-5-5"


# --- fakes -------------------------------------------------------------------


@dataclass
class FakeResult:
    ok: bool
    extraction: object = None
    error: str | None = None
    input_tokens: int = 1000
    output_tokens: int = 500
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0
    model: str = MODEL
    sliced_pages: list = field(default_factory=lambda: [1, 2])


def _circuit(part: str = "TPS61235P") -> object:
    n = M.CircuitNode
    return M.CircuitExtraction(
        part_number=part, topology="boost", primary_part="U1", source_pages=[1, 14],
        parts=[M.ExtractedPart(ref="U1", type=part), M.ExtractedPart(ref="C1", type="capacitor",
                                                                    value="10uF")],
        nets=[M.ExtractedNet(name="VIN", nodes=[n(ref="U1", pin="VIN"), n(ref="C1", pin="1")]),
              M.ExtractedNet(name="GND", nodes=[n(ref="U1", pin="GND"), n(ref="C1", pin="2")])],
        io_ports=["VIN", "GND"])


def _pinout() -> object:
    return M.PinoutExtraction(
        part_number="TPS61235P", package_family="QFN-12", pin_count=12,
        pins=[M.Pin(number="3", name="VIN", function="power_in"),
              M.Pin(number="1", name="GND", function="ground"),
              M.Pin(number="EP", name="GND", function="ground")])


class Calls:
    """Fake hooks; ``behaviour[slug]`` picks how each datasheet fails, if at all."""

    def __init__(self, behaviour: dict[str, str] | None = None, *, out_tokens: int = 500):
        self.behaviour = behaviour or {}
        self.out_tokens = out_tokens
        self.log: list[tuple[str, str]] = []

    def _slug(self, path) -> str:
        return Path(path).stem

    def extract_circuit(self, pdf, part_number, **kw):
        self.log.append(("circuit", self._slug(pdf)))
        if self.behaviour.get(self._slug(pdf)) == "extract_fail":
            return FakeResult(ok=False, error="parsed_output is None",
                              output_tokens=self.out_tokens)
        return FakeResult(ok=True, extraction=_circuit(), output_tokens=self.out_tokens)

    def extract_pinout(self, pdf, **kw):
        self.log.append(("pinout", self._slug(pdf)))
        return FakeResult(ok=True, extraction=_pinout())

    def to_spec(self, circuit, pinout):
        unresolved = ([{"ref": "U1", "pin": "MODE", "reason": "name not in pinmap"}]
                      if self.behaviour.get(circuit_slug(self)) == "unresolved" else [])
        spec = {"parts": [{"ref": "U1", "value": "TPS61235P", "footprint": "QFN-12"}],
                "nets": [{"name": "VIN", "nodes": [["U1", "3"], ["C1", "1"]]}]}
        return spec, {"ok": not unresolved, "unresolved": unresolved}

    def build(self, spec, out_dir, slug):
        self.log.append(("build", slug))
        how = self.behaviour.get(slug)
        if how == "build_fail":
            msg = "footprint 'SOT-23-5' not in catalog"
            raise KeyError(msg)
        part = {"checked": True, "ok": True, "merged": [], "split": [], "unverified_pins": 0}
        if how == "merged":
            part = {**part, "ok": False, "merged": [{"spec_nets": ["VIN", "GND"]}]}
        if how == "unchecked":
            part = {"checked": False, "reason": "kicad-cli not found"}
        return {"files": {"sch": str(out_dir / f"{slug}.kicad_sch"),
                          "pcb": str(out_dir / f"{slug}.kicad_pcb")},
                "netlist_partition": part, "warnings": []}

    def erc(self, sch, out_dir):
        self.log.append(("erc", Path(sch).stem))
        bad = self.behaviour.get(Path(sch).stem) == "erc_error"
        return {"returncode": 0, "errors": int(bad),
                "error_types": ["pin_not_connected"] if bad else [], "warnings": 2,
                "report_ok": True}

    def drc(self, pcb, out_dir):
        self.log.append(("drc", Path(pcb).stem))
        bad = self.behaviour.get(Path(pcb).stem) == "drc_error"
        return {"returncode": 0, "errors": int(bad),
                "error_types": ["clearance"] if bad else [], "warnings": 0,
                "unconnected_items": 4, "report_ok": True}

    def preflight(self):
        self.log.append(("preflight", ""))

    @staticmethod
    def slice_pages(pdf):
        return {"circuit": [1, 14, 15], "pinout": [3]}

    def hooks(self) -> G.Hooks:
        return G.Hooks(extract_circuit=self.extract_circuit, extract_pinout=self.extract_pinout,
                       build=self.build, erc=self.erc, drc=self.drc, preflight=self.preflight,
                       slice_pages=self.slice_pages, to_spec=self.to_spec)

    def paid(self) -> list:
        return [c for c in self.log if c[0] in ("circuit", "pinout")]


def circuit_slug(calls: Calls) -> str:
    """The slug of the datasheet whose circuit pass ran last."""
    return next(s for kind, s in reversed(calls.log) if kind == "circuit")


class Exploding(Calls):
    """Any side effect is a test failure — for the paths that must call nothing."""

    def extract_circuit(self, *a, **k):
        msg = "paid call made"
        raise AssertionError(msg)

    extract_pinout = build = extract_circuit

    def preflight(self):
        msg = "preflight reached"
        raise AssertionError(msg)


def _pdfs(tmp_path: Path, *slugs: str) -> Path:
    d = tmp_path / "pdfs"
    d.mkdir()
    for s in slugs:
        (d / f"{s}.pdf").write_bytes(b"%PDF-1.4 " + s.encode())
    return d


def _run(tmp_path: Path, calls: Calls, *extra: str) -> tuple[int, Path]:
    fixtures = tmp_path / "fixtures"
    argv = [str(tmp_path / "pdfs"), "--model", MODEL, "--fixtures-dir", str(fixtures),
            "--work-dir", str(tmp_path / "work"), "--include-phase11-gt", *extra]
    return G.main(argv, hooks=calls.hooks()), fixtures


# --- survivors vs rejects -----------------------------------------------------


def test_only_the_all_green_datasheet_survives(tmp_path):
    behaviour = {"bad_extract": "extract_fail", "bad_resolve": "unresolved",
                 "bad_build": "build_fail", "bad_merge": "merged", "bad_erc": "erc_error",
                 "bad_drc": "drc_error", "bad_unchecked": "unchecked"}
    _pdfs(tmp_path, "good", *behaviour)
    calls = Calls(behaviour)
    rc, fixtures = _run(tmp_path, calls, "--max-usd", "50")
    assert rc == 0
    assert sorted(p.name for p in fixtures.iterdir() if p.is_dir()) == ["good"]
    summary = json.loads((fixtures / "generation_summary.json").read_text())
    assert summary["survivors_n"] == 1 and summary["rejects_n"] == len(behaviour)
    assert summary["survivor_rate"] == round(1 / 8, 3)
    stages = {r["slug"]: r["stage"] for r in summary["rejects"]}
    assert stages == {"bad_extract": "extract_circuit", "bad_resolve": "resolve",
                      "bad_build": "build", "bad_merge": "gates", "bad_erc": "gates",
                      "bad_drc": "gates", "bad_unchecked": "gates"}
    reasons = {r["slug"]: r["reason"] for r in summary["rejects"]}
    assert "merged" in reasons["bad_merge"]
    assert reasons["bad_erc"].startswith("ERC 1 error")
    assert reasons["bad_drc"].startswith("DRC 1 error")
    assert "not checked" in reasons["bad_unchecked"]
    assert "MODE" in reasons["bad_resolve"]
    assert "catalog" in reasons["bad_build"]
    # A failed circuit pass does not pay for the pinout pass.
    assert ("pinout", "bad_extract") not in calls.log


def test_survivor_carries_provenance_and_render_flag(tmp_path):
    _pdfs(tmp_path, "good")
    rc, fixtures = _run(tmp_path, Calls(), "--max-usd", "5")
    assert rc == 0
    d = fixtures / "good"
    assert sorted(p.name for p in d.iterdir()) == ["extraction.json", "provenance.json",
                                                   "spec.json"]
    prov = json.loads((d / "provenance.json").read_text())
    assert prov["render_checked"] is False
    assert prov["datasheet"]["sha256"] == G.sha256_of(tmp_path / "pdfs" / "good.pdf")
    assert prov["datasheet"]["file"].endswith("good.pdf")
    assert prov["figure_pages"] == [1, 14]
    assert prov["model"] == MODEL
    assert prov["extracted_at"].endswith("+00:00")
    assert prov["gates"]["erc"]["errors"] == 0 and prov["gates"]["drc"]["errors"] == 0
    assert prov["gates"]["netlist_partition"] == {
        "checked": True, "ok": True, "merged": 0, "split": 0, "renamed": 0,
        "unverified_pins": 0}
    assert prov["cost_usd"] > 0
    spec = json.loads((d / "spec.json").read_text())
    assert spec["nets"][0]["nodes"] == [["U1", "3"], ["C1", "1"]]
    extraction = json.loads((d / "extraction.json").read_text())
    assert extraction["circuit"]["part_number"] == "TPS61235P"


def test_render_checked_fixture_is_never_redone(tmp_path):
    _pdfs(tmp_path, "good")
    _run(tmp_path, Calls(), "--max-usd", "5")
    prov_path = tmp_path / "fixtures" / "good" / "provenance.json"
    prov = json.loads(prov_path.read_text())
    prov["render_checked"] = True
    prov_path.write_text(json.dumps(prov))
    calls = Calls()
    rc, _fixtures = _run(tmp_path, calls, "--max-usd", "5", "--overwrite")
    assert rc == 0 and calls.paid() == []
    assert json.loads(prov_path.read_text())["render_checked"] is True


def test_a_different_datasheet_with_the_same_slug_never_replaces_a_checked_fixture(tmp_path):
    """Review of SR-3190: the guard matched the sha only, so a new revision whose
    slug collided was kept and write_fixture overwrote the reviewed fixture."""
    pdfs = _pdfs(tmp_path, "good")
    _run(tmp_path, Calls(), "--max-usd", "5")
    prov_path = tmp_path / "fixtures" / "good" / "provenance.json"
    prov = json.loads(prov_path.read_text())
    prov["render_checked"] = True
    prov_path.write_text(json.dumps(prov))
    (pdfs / "good.pdf").write_bytes(b"%PDF-1.4 good, revision B")
    for extra in ((), ("--overwrite",)):
        calls = Calls()
        rc, _fixtures = _run(tmp_path, calls, "--max-usd", "5", *extra)
        assert rc == 0 and calls.paid() == []
        assert json.loads(prov_path.read_text()) == prov


def test_a_different_datasheet_with_the_same_slug_needs_overwrite(tmp_path):
    pdfs = _pdfs(tmp_path, "good")
    _run(tmp_path, Calls(), "--max-usd", "5")
    prov_path = tmp_path / "fixtures" / "good" / "provenance.json"
    first = json.loads(prov_path.read_text())["datasheet"]["sha256"]
    (pdfs / "good.pdf").write_bytes(b"%PDF-1.4 good, revision B")
    calls = Calls()
    _run(tmp_path, calls, "--max-usd", "5")
    assert calls.paid() == []
    assert json.loads(prov_path.read_text())["datasheet"]["sha256"] == first
    _run(tmp_path, Calls(), "--max-usd", "5", "--overwrite")
    assert json.loads(prov_path.read_text())["datasheet"]["sha256"] != first


# --- money --------------------------------------------------------------------


def test_dry_run_calls_nothing(tmp_path, capsys):
    _pdfs(tmp_path, "a", "b")
    rc, fixtures = _run(tmp_path, Exploding(), "--dry-run")
    assert rc == 0
    assert not fixtures.exists()
    out = capsys.readouterr().out
    assert "2 datasheet(s)" in out and "no model call made" in out


@pytest.mark.parametrize("extra", [[], ["--max-usd", "0.10"]])
def test_live_run_refuses_without_a_covering_cap(tmp_path, capsys, extra):
    _pdfs(tmp_path, "a", "b")
    rc, fixtures = _run(tmp_path, Exploding(), *extra)
    assert rc == 2
    assert not fixtures.exists()
    assert "REFUSED" in capsys.readouterr().err


def test_unpriced_model_refuses_before_anything(tmp_path, capsys):
    _pdfs(tmp_path, "a")
    argv = [str(tmp_path / "pdfs"), "--model", "claude-nonesuch-1", "--dry-run",
            "--fixtures-dir", str(tmp_path / "fx")]
    assert G.main(argv, hooks=Exploding().hooks()) == 2
    assert "no price" in capsys.readouterr().err


def test_run_stops_before_a_datasheet_that_would_pass_the_cap(tmp_path):
    _pdfs(tmp_path, "a", "b")
    one_ceiling = G.usd(G.estimate_tokens(Calls.slice_pages(None))["ceiling"], MODEL)
    # The first datasheet bills far over its estimate (1M output tokens = $20).
    calls = Calls(out_tokens=1_000_000)
    rc, fixtures = _run(tmp_path, calls, "--max-usd", f"{2 * one_ceiling + 0.01:.4f}")
    assert rc == 0
    summary = json.loads((fixtures / "generation_summary.json").read_text())
    assert [r["stage"] for r in summary["rejects"]] == ["budget"]
    assert {s for _k, s in calls.paid()} == {"a"}


def test_estimate_is_page_driven_and_ceiling_bounds_expected():
    small = G.estimate_tokens({"circuit": [1], "pinout": [2]})
    big = G.estimate_tokens({"circuit": list(range(10)), "pinout": list(range(5))})
    assert big["expected"]["input_tokens"] > small["expected"]["input_tokens"]
    for est in (small, big):
        assert G.usd(est["ceiling"], MODEL) > G.usd(est["expected"], MODEL)
        assert est["ceiling"]["output_tokens"] == 2 * G.MAX_TOKENS_PER_CALL


def test_oversized_slice_is_skipped_unbilled(tmp_path):
    _pdfs(tmp_path, "huge")
    calls = Calls()
    calls.slice_pages = lambda pdf: {"circuit": list(range(60)), "pinout": [1]}
    rc, fixtures = _run(tmp_path, calls, "--max-usd", "5")
    assert rc == 0 and calls.paid() == []
    summary = json.loads((fixtures / "generation_summary.json").read_text())
    assert summary["skipped"][0]["reason"].startswith("slice > 40 pages")


# --- inputs + pin map ----------------------------------------------------------


def test_duplicates_and_ground_truth_parts_are_not_paid_twice(tmp_path):
    d = _pdfs(tmp_path, "a", "b")
    (d / "sub").mkdir()
    (d / "sub" / "a_copy.pdf").write_bytes((d / "a.pdf").read_bytes())
    picked, skipped = G.collect_datasheets([d], exclude={G.sha256_of(d / "b.pdf")})
    assert [ds.slug for ds in picked] == ["a"]
    reasons = sorted(s["reason"].split(" of ")[0] for s in skipped)
    assert reasons == ["duplicate", "phase_11 ground-truth part"]


def test_pinmap_from_pinout_handles_multi_pin_and_exposed_pad():
    pins = [M.Pin(number="1", name="PGND", function="ground"),
            M.Pin(number="2", name="SW", function="power_out"),
            M.Pin(number="3", name="SW", function="power_out"),
            M.Pin(number="9", name="VOUT", function="power_out"),
            M.Pin(number="EP", name="PGND", function="ground"),
            M.Pin(number="PowerPAD", name="THERMAL", function="ground"),
            M.Pin(number="4", name=None, function="nc")]
    assert G.pinmap_from_pinout(pins) == {
        "PGND": "1,10", "SW": "2,3", "VOUT": "9", "THERMAL": "pad"}


def test_real_resolver_turns_names_into_numbers():
    pytest.importorskip("sexpdata")      # kicad_mcp.authoring's import tree
    spec, report = G.spec_from_extractions(_circuit(), _pinout())
    assert report["ok"], report
    nodes = {tuple(n) for net in spec["nets"] for n in net["nodes"]}
    assert ("U1", "3") in nodes and ("U1", "1") in nodes
    assert {p["ref"] for p in spec["parts"]} == {"U1", "C1"}

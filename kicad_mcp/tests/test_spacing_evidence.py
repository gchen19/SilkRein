"""SR-752 (the evidence leg of SR-747) — required vs measured creepage/clearance.

Four concerns, kept apart:

* **the parse** — the report reads the emitted ``.kicad_dru`` back off disk,
  so a round-trip test pins it against SR-750's renderer. If the emit format
  drifts, this reds instead of silently producing an empty report.
* **the probe** — report mode is the gate's own rules with the ``(min …)``
  scaled up. The conditions must survive byte-for-byte; that is the whole
  basis of "the evidence and the gate cannot disagree".
* **the classification** — violation / marginal / pass / unmeasured, and the
  refusal cases that must be *listed* rather than dropped.
* **the oracle** — a real ``kicad-cli`` on the Layer-3 toy board. As in
  ``test_isolation_rules.py``, creepage enforcement is a probed capability
  (SR-769), not an assumption: the tests that need it ``xfail`` on a blind CLI.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project, parse_spec
from kicad_mcp.authoring.isolation_rules import (
    derive_isolation_rules,
    render_isolation_dru,
)
from kicad_mcp.authoring.spacing_evidence import (
    MARGINAL_FLOOR_MM,
    PROVENANCE_DISCLAIMER,
    build_spacing_evidence,
    classify,
    creepage_capability,
    parse_isolation_dru,
    probe_dru,
    render_spacing_evidence_markdown,
    write_spacing_evidence,
)
from kicad_mcp.cli import KiCadCli

# SR-750's fixtures ARE the Layer-3 toy board issue SR-752 accepts against —
# reusing them is what makes "the report agrees with the gate" a claim about
# the same board the gate tests use, not a look-alike.
sys.path.insert(0, str(Path(__file__).parent))
from test_isolation_rules import _opto_spec, _plain_spec, _toy_board


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


@pytest.fixture(scope="module")
def creepage_capable(cli: KiCadCli, tmp_path_factory) -> bool:
    """SR-769: measure whether this kicad-cli enforces ``creepage`` at all."""
    return creepage_capability(cli, tmp_path_factory.mktemp("cap"))


def _ruleset():
    return derive_isolation_rules(parse_spec(_opto_spec(), strict=False))


# --- 1. reading the gate's own .kicad_dru back off disk ---------------------


def test_parse_round_trips_the_750_renderer():
    """The evidence's ``required`` column is not re-derived — it is read from
    the document the DRC gate reads. This pins the parse against SR-750's
    renderer so a format drift reds here instead of producing a silently empty
    evidence table."""
    rules = parse_isolation_dru(render_isolation_dru(_ruleset()))
    assert {r.name for r in rules} == {"iso_clearance_MAINS_SELV",
                                       "iso_creepage_MAINS_SELV"}
    by_kind = {r.constraint: r for r in rules}
    assert by_kind["clearance"].min_mm == 5.0
    assert by_kind["creepage"].min_mm == 8.0
    # The condition must survive verbatim: it is what binds a measurement to a
    # domain pair, and a re-worded equivalent would be a second opinion.
    for rule in rules:
        assert "A.NetClass == 'ISO_MAINS'" in rule.condition
        assert "B.NetClass == 'ISO_SELV'" in rule.condition


def test_parse_ignores_non_isolation_rules():
    """A project ``.kicad_dru`` also carries crosstalk / keep-out / impedance
    rules. The probe document is rebuilt from the isolation rules ALONE so
    nothing else in the project can shadow the measurement."""
    text = render_isolation_dru(_ruleset()) + (
        '(rule "xtalk_CLK_DATA"\n'
        "\t(condition \"A.NetName == 'CLK' && B.NetName == 'DATA'\")\n"
        "\t(constraint clearance (min 0.4mm)))\n")
    assert {r.name for r in parse_isolation_dru(text)} == {
        "iso_clearance_MAINS_SELV", "iso_creepage_MAINS_SELV"}


# --- 2. report mode ---------------------------------------------------------


def test_probe_scales_only_the_minimum():
    """Report mode changes ONE token per rule. Same rule names, same
    conditions, bigger threshold — so a probe hit is a hit on exactly the item
    set the gate would have judged."""
    rules = parse_isolation_dru(render_isolation_dru(_ruleset()))
    text, probes = probe_dru(rules, probe_factor=3.0)
    assert probes == {"iso_clearance_MAINS_SELV": 15.0,
                      "iso_creepage_MAINS_SELV": 24.0}
    assert '(rule "iso_creepage_MAINS_SELV"' in text
    assert "(constraint creepage (min 24mm))" in text
    assert "(constraint clearance (min 15mm))" in text
    for rule in rules:
        assert f'(condition "{rule.condition}")' in text


def test_probe_document_carries_no_other_rules():
    rules = parse_isolation_dru(render_isolation_dru(_ruleset()) + (
        '(rule "keepout_ANT"\n\t(condition "A.NetName == \'ANT\'")\n'
        "\t(constraint clearance (min 1mm)))\n"))
    text, _ = probe_dru(rules)
    assert "keepout_ANT" not in text


# --- 3. classification ------------------------------------------------------


@pytest.mark.parametrize("required,measured,expected", [
    (8.0, 1.5, "violation"),
    (8.0, 7.9999, "violation"),
    (8.0, 8.0, "marginal"),        # exactly on the table value: zero budget
    (8.0, 8.5, "marginal"),        # inside the 10 % band
    (8.0, 8.8, "marginal"),        # on the band edge
    (8.0, 9.0, "pass"),
    (1.0, 1.15, "marginal"),       # the 0.2 mm floor beats 10 % of 1 mm
    (8.0, None, "unmeasured"),
])
def test_classify(required, measured, expected):
    assert classify(required, measured) == expected


def test_marginal_floor_applies_to_small_requirements():
    """10 % of a 1 mm requirement is 0.1 mm — smaller than an etch-bias
    tolerance. The floor is what stops a technically-compliant hair's breadth
    from reading as a comfortable pass."""
    assert classify(1.0, 1.0 + MARGINAL_FLOOR_MM) == "marginal"
    assert classify(1.0, 1.0 + MARGINAL_FLOOR_MM + 0.01) == "pass"


# --- 4. no declared domains ⇒ no report -------------------------------------


def test_a_board_without_isolation_domains_produces_no_report(tmp_path: Path):
    """SR-752 acceptance 2. Every ordinary board takes this path; an empty
    "no safety domains here" artifact on each of them would be noise."""
    res = build_project(_plain_spec(), tmp_path, project_name="plain",
                        strict_footprints=False)
    assert build_spacing_evidence(Path(res["files"]["pcb"])) is None


def test_export_fab_package_writes_no_safety_files_without_domains(
        tmp_path: Path, cli: KiCadCli):
    """The same acceptance, at the bundle boundary: no files, no manifest key,
    no README section."""
    from kicad_mcp import manufacturing

    res = build_project(_plain_spec(), tmp_path / "proj", project_name="plain",
                        strict_footprints=False)
    out = tmp_path / "fab"
    pkg = manufacturing.export_fab_package(
        Path(res["files"]["pcb"]), out, include_3d=False, cli=cli)
    assert pkg.safety_spacing is None
    assert not (out / "safety_spacing.json").exists()
    assert not (out / "safety_spacing.md").exists()
    assert not pkg.file_by_category("safety")
    manifest = json.loads((out / "manifest.json").read_text())
    assert "safety_spacing" not in manifest
    assert "Electrical-safety spacing evidence" not in (out / "README.md").read_text()


# --- 5. the oracle: measured minima come from the DRC engine ----------------


def _gate_actuals(cli: KiCadCli, pcb: Path, tag: str) -> dict[str, float]:
    """The ``actual`` distances the ORDINARY (pass/fail) DRC gate reports."""
    res = cli.drc(pcb, report_path=pcb.parent / f"{tag}.json",
                  schematic_parity=False)
    out: dict[str, float] = {}
    for v in (res.report or {}).get("violations", []):
        if v["type"] not in ("clearance", "creepage"):
            continue
        if "iso_" not in str(v.get("description")):
            continue
        actual = re.search(r"actual\s+([0-9.]+)\s*mm", v["description"])
        if actual:
            value = round(float(actual.group(1)), 4)
            out[v["type"]] = min(out.get(v["type"], value), value)
    return out


def _measured(evidence) -> dict[str, float | None]:
    return {m.constraint: m.measured_mm
            for p in evidence.pairs for m in p.measurements}


def test_measured_minima_match_the_drc_gate(cli: KiCadCli, tmp_path: Path,
                                            creepage_capable):
    """SR-752 acceptance 1, the load-bearing one. The evidence's measured column
    and the Layer-3 gate's ``actual`` are the SAME numbers, because they come
    out of the same engine reading the same conditions — the report just
    inflates the threshold so a compliant board also prints one."""
    if not creepage_capable:
        pytest.xfail("kicad-cli does not enforce creepage on this box (SR-769)")
    pcb = _toy_board(tmp_path, "toy", gap_mm=2.0)
    gate = _gate_actuals(cli, pcb, "gate")
    evidence = build_spacing_evidence(pcb, cli=cli, isolation=_opto_spec())
    assert gate == {"clearance": 1.5, "creepage": 1.5}
    assert _measured(evidence) == gate


def test_report_mode_measures_what_the_gate_stays_silent_about(
        cli: KiCadCli, tmp_path: Path, creepage_capable):
    """The point of report mode. At a 12 mm pitch the gate reports NOTHING —
    the board is compliant — and an evidence table built from the gate alone
    would have an empty measured column. Report mode prints 11.5 mm."""
    if not creepage_capable:
        pytest.xfail("kicad-cli does not enforce creepage on this box (SR-769)")
    pcb = _toy_board(tmp_path, "wide", gap_mm=12.0)
    assert _gate_actuals(cli, pcb, "gate") == {}
    evidence = build_spacing_evidence(pcb, cli=cli, isolation=_opto_spec())
    assert _measured(evidence) == {"clearance": 11.5, "creepage": 11.5}
    assert evidence.ok


def test_the_marginal_case_is_flagged(cli: KiCadCli, tmp_path: Path,
                                      creepage_capable):
    """SR-752 acceptance 1's second half. Tracks at an 8.5 mm pitch sit exactly
    on the 2xMOPP creepage requirement (8 mm edge to edge): DRC-clean, zero
    tolerance budget, and the report must say so rather than print a pass."""
    if not creepage_capable:
        pytest.xfail("kicad-cli does not enforce creepage on this box (SR-769)")
    pcb = _toy_board(tmp_path, "marginal", gap_mm=8.5)
    assert _gate_actuals(cli, pcb, "gate") == {}      # the gate is happy
    evidence = build_spacing_evidence(pcb, cli=cli, isolation=_opto_spec())
    status = {m.constraint: m.status
              for p in evidence.pairs for m in p.measurements}
    assert status["creepage"] == "marginal"           # 8.0 vs 8.0 required
    assert status["clearance"] == "pass"              # 8.0 vs 5.0 required
    assert "MARGINAL" in render_spacing_evidence_markdown(evidence)


def test_nothing_beyond_the_probe_window_is_invented(cli: KiCadCli,
                                                     tmp_path: Path):
    """A pair further apart than the probe reports no number — and the report
    says ``unmeasured`` with the probe distance rather than fabricating one.
    At a 20 mm pitch the clearance requirement is 5 mm, so the probe is 15 mm
    and the real 19.5 mm minimum is outside the window."""
    pcb = _toy_board(tmp_path, "far", gap_mm=20.0)
    evidence = build_spacing_evidence(pcb, cli=cli, isolation=_opto_spec())
    clearance = next(m for p in evidence.pairs for m in p.measurements
                     if m.constraint == "clearance")
    assert clearance.measured_mm is None
    assert clearance.status == "unmeasured"
    assert clearance.probe_mm == 15.0
    assert "at least" in (clearance.note or "")


def test_the_minimum_location_is_reported(cli: KiCadCli, tmp_path: Path):
    """Layer + coordinates + the two items — what a technical file needs to
    re-check the number by hand."""
    pcb = _toy_board(tmp_path, "loc", gap_mm=2.0)
    evidence = build_spacing_evidence(pcb, cli=cli, isolation=_opto_spec())
    clearance = next(m for p in evidence.pairs for m in p.measurements
                     if m.constraint == "clearance")
    assert [i.layer for i in clearance.items] == ["F.Cu", "F.Cu"]
    assert [i.net for i in clearance.items] == ["MAINS_L", "SELV_OUT"]
    assert [(i.x_mm, i.y_mm) for i in clearance.items] == [(95.0, 50.0),
                                                           (95.0, 52.0)]


def test_item_uuids_are_not_carried(cli: KiCadCli, tmp_path: Path):
    """KiCad synthesizes a fresh UUID at load time for a board item whose file
    does not stamp one — so the DRC report's UUIDs differ between two runs over
    the SAME unchanged board. Carrying them would break SR-752 acceptance 3, so
    the location is net + layer + coordinates instead."""
    pcb = _toy_board(tmp_path, "ids", gap_mm=2.0)
    evidence = build_spacing_evidence(pcb, cli=cli, isolation=_opto_spec())
    payload = json.dumps(evidence.as_dict())
    assert "uuid" not in payload
    assert not re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-", payload)


# --- 6. provenance and refusals must be visible -----------------------------


def test_provenance_is_carried_in_both_forms(cli: KiCadCli, tmp_path: Path):
    """SR-750's numbers are secondary-sourced from vendor application notes, not
    hand-read from the paywalled IEC document. An evidence table that implied
    otherwise would be worse than no table, so the disclaimer AND the per-row
    ``row_source`` appear in the JSON and in the human table."""
    pcb = _toy_board(tmp_path, "prov", gap_mm=2.0)
    evidence = build_spacing_evidence(pcb, cli=cli, isolation=_opto_spec())
    doc = evidence.as_dict()
    assert doc["provenance_disclaimer"] == PROVENANCE_DISCLAIMER
    assert "NOT hand-read from the IEC document" in PROVENANCE_DISCLAIMER
    row_source = doc["pairs"][0]["row_source"]
    assert "NOT hand-read from the IEC document" in row_source
    assert "Mean Well" in row_source

    markdown = render_spacing_evidence_markdown(evidence)
    assert PROVENANCE_DISCLAIMER in markdown
    assert row_source in markdown


def test_table_engine_inputs_are_reported(cli: KiCadCli, tmp_path: Path):
    """Standard, working voltage AND ITS BASIS, MOOP/MOPP level, pollution
    degree, material group, altitude — the six inputs that decided the row."""
    pcb = _toy_board(tmp_path, "inputs", gap_mm=2.0)
    evidence = build_spacing_evidence(pcb, cli=cli, isolation=_opto_spec())
    inputs = evidence.as_dict()["pairs"][0]["inputs"]
    assert inputs["standard"] == "iec60601-1"
    assert inputs["insulation"] == "2xMOPP"
    assert inputs["working_voltage_v"] == 250.0
    assert inputs["working_voltage_basis"] == "rms"
    assert inputs["pollution_degree"] == 2
    assert inputs["material_group"] == "IIIb"
    assert inputs["altitude_m"] == 2000.0
    assert inputs["inputs_source"] == "spec+kicad_dru"


def test_inputs_the_bundle_cannot_carry_are_null_not_defaulted(
        cli: KiCadCli, tmp_path: Path):
    """Without the spec, pollution degree / material group / altitude / basis
    are simply not in the bundle. They must read as ``null`` with a note, never
    as a plausible-looking default an auditor would take for a declaration."""
    pcb = _toy_board(tmp_path, "nospec", gap_mm=2.0)
    evidence = build_spacing_evidence(pcb, cli=cli)      # no isolation=
    inputs = evidence.as_dict()["pairs"][0]["inputs"]
    assert inputs["pollution_degree"] is None
    assert inputs["material_group"] is None
    assert inputs["altitude_m"] is None
    assert inputs["working_voltage_basis"] is None
    assert inputs["inputs_source"] == "kicad_dru"
    assert any("not carried in the emitted .kicad_dru" in n
               for n in evidence.pairs[0].notes)
    # …but the standard/insulation/voltage the DRU DOES carry are still there.
    assert inputs["standard"] == "iec60601-1"
    assert inputs["working_voltage_v"] == 250.0


def test_an_undeclared_voltage_basis_is_flagged(cli: KiCadCli, tmp_path: Path):
    """VIORM is a peak, the pair table is Vrms — silently 1.41x apart."""
    pcb = _toy_board(tmp_path, "basis", gap_mm=2.0)
    spec = _opto_spec()
    spec["isolation"]["pairs"][0].pop("working_voltage_basis")
    evidence = build_spacing_evidence(pcb, cli=cli, isolation=spec)
    assert any("UNDECLARED" in n for n in evidence.pairs[0].notes)


def test_a_refused_pair_is_listed_not_omitted(cli: KiCadCli, tmp_path: Path):
    """SR-750 REFUSES an input outside its sourced rows rather than
    extrapolating. The evidence must not paper over that: a pair whose
    requirement could not be derived appears with the refusal, because an
    omitted row reads as "nothing to see here"."""
    pcb = _toy_board(tmp_path, "refuse", gap_mm=2.0)
    spec = _opto_spec()
    # A second pair the shipped mains-band table cannot cover (400 V) and
    # which owns no net on the toy board either.
    spec["isolation"]["pairs"].append({
        "domain_a": "MAINS", "domain_b": "PATIENT",
        "working_voltage_v": 400, "working_voltage_basis": "rms",
        "insulation": "2xMOPP"})
    evidence = build_spacing_evidence(pcb, cli=cli, isolation=spec)
    labels = {p.label for p in evidence.pairs}
    assert "MAINS <-> PATIENT" in labels
    refused = next(p for p in evidence.pairs if p.label == "MAINS <-> PATIENT")
    assert refused.enforced is False
    assert refused.status == "not_enforced"
    assert any("REFUSED" in n for n in refused.notes)
    assert "MAINS <-> PATIENT" in render_spacing_evidence_markdown(evidence)


def test_a_functional_pair_says_no_credit_is_claimed(cli: KiCadCli,
                                                     tmp_path: Path):
    pcb = _toy_board(tmp_path, "func", gap_mm=2.0)
    spec = _opto_spec()
    spec["isolation"]["pairs"].append({
        "domain_a": "SELV", "domain_b": "CHASSIS",
        "working_voltage_v": 12, "insulation": "functional"})
    evidence = build_spacing_evidence(pcb, cli=cli, isolation=spec)
    pair = next(p for p in evidence.pairs if p.label == "CHASSIS <-> SELV")
    assert pair.enforced is False
    assert any("functional" in n for n in pair.notes)


def test_declared_inputs_are_cross_checked_against_the_enforced_rule(
        cli: KiCadCli, tmp_path: Path):
    """The SR-544 guard, aimed at the evidence path: if the declared inputs no
    longer derive the distance the board is gated on, the report says so
    loudly instead of quietly preferring one of the two numbers."""
    pcb = _toy_board(tmp_path, "drift", gap_mm=2.0)
    # The board's .kicad_dru enforces the 2xMOPP row (8 mm / 5 mm); the caller
    # hands over a spec claiming 1xMOOP (2.5 mm / 2 mm) for the same pair.
    evidence = build_spacing_evidence(
        pcb, cli=cli, isolation=_opto_spec(insulation="1xMOOP"))
    assert not evidence.ok
    assert any("is not the one these inputs call for" in e
               for e in evidence.errors)


# --- 7. determinism ---------------------------------------------------------


def test_the_report_regenerates_byte_for_byte(cli: KiCadCli, tmp_path: Path):
    """SR-752 acceptance 3. Two independent runs — two DRC invocations, two
    renders — must produce identical bytes, or the manifest's SHA-256 turns
    every rerun into a spurious diff and the artifact stops being evidence."""
    pcb = _toy_board(tmp_path, "det", gap_mm=2.0)
    first = write_spacing_evidence(
        build_spacing_evidence(pcb, cli=cli, isolation=_opto_spec()),
        tmp_path / "run1")
    second = write_spacing_evidence(
        build_spacing_evidence(pcb, cli=cli, isolation=_opto_spec()),
        tmp_path / "run2")
    assert [p.name for p in first] == ["safety_spacing.json",
                                       "safety_spacing.md"]
    for a, b in zip(first, second, strict=True):
        assert a.read_bytes() == b.read_bytes(), f"{a.name} is not stable"


def test_the_hashed_content_carries_no_timestamp(cli: KiCadCli,
                                                 tmp_path: Path):
    """The reason it is stable. A generation time in the hashed body would
    make every rerun differ; the bundle's timestamp lives in ``manifest.json``,
    which is not this file."""
    pcb = _toy_board(tmp_path, "nots", gap_mm=2.0)
    evidence = build_spacing_evidence(pcb, cli=cli, isolation=_opto_spec())
    body = json.dumps(evidence.as_dict()) + render_spacing_evidence_markdown(
        evidence)
    assert "generated_at" not in body
    # An ISO-8601 timestamp anywhere in the payload.
    assert not re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", body)


def test_ordering_is_stable_across_pair_declaration_order(cli: KiCadCli,
                                                          tmp_path: Path):
    """Declaring the same pairs in a different order must not reorder the
    table — an audit diff should show real changes only."""
    pcb = _toy_board(tmp_path, "order", gap_mm=2.0)
    extra = [{"domain_a": "SELV", "domain_b": "CHASSIS",
              "working_voltage_v": 12, "insulation": "functional"},
             {"domain_a": "MAINS", "domain_b": "CHASSIS",
              "working_voltage_v": 250, "working_voltage_basis": "rms",
              "insulation": "1xMOOP"}]
    a, b = _opto_spec(), _opto_spec()
    a["isolation"]["pairs"] += extra
    b["isolation"]["pairs"] += list(reversed(extra))
    first = build_spacing_evidence(pcb, cli=cli, isolation=a)
    second = build_spacing_evidence(pcb, cli=cli, isolation=b)
    assert [p.label for p in first.pairs] == [p.label for p in second.pairs]
    assert json.dumps(first.as_dict()) == json.dumps(second.as_dict())


# --- 8. the bundle ----------------------------------------------------------


def test_the_report_lands_in_the_fab_bundle_and_is_hashed(cli: KiCadCli,
                                                          tmp_path: Path):
    """Both forms in the bundle, both in ``manifest.json`` with their SHA-256,
    and the README explains what the category is."""
    from kicad_mcp import manufacturing

    res = build_project(_opto_spec(), tmp_path / "proj", project_name="iso",
                        strict_footprints=False)
    out = tmp_path / "fab"
    pkg = manufacturing.export_fab_package(
        Path(res["files"]["pcb"]), out, include_3d=False, cli=cli,
        isolation=_opto_spec())

    names = {f.path for f in pkg.file_by_category("safety")}
    assert names == {"safety_spacing.json", "safety_spacing.md"}
    manifest = json.loads((out / "manifest.json").read_text())
    hashed = {f["path"]: f["sha256"] for f in manifest["files"]}
    import hashlib
    for name in names:
        assert hashed[name] == hashlib.sha256(
            (out / name).read_bytes()).hexdigest()
    assert manifest["safety_spacing"]["counts"]["pairs"] == 1
    assert "NOT hand-read from the IEC document" in \
        manifest["safety_spacing"]["provenance_disclaimer"]
    assert "Electrical-safety spacing evidence" in (out / "README.md").read_text()


def test_a_non_compliant_bundle_does_not_read_as_ok(cli: KiCadCli,
                                                    tmp_path: Path):
    """The default cascade places the opto's own pads 0.67 mm apart — wildly
    non-compliant for 2xMOPP. A fab bundle for that board must not come back
    ``ok`` just because every kicad-cli export succeeded."""
    from kicad_mcp import manufacturing

    res = build_project(_opto_spec(), tmp_path / "proj", project_name="iso",
                        strict_footprints=False)
    pkg = manufacturing.export_fab_package(
        Path(res["files"]["pcb"]), tmp_path / "fab", include_3d=False, cli=cli,
        isolation=_opto_spec())
    assert not pkg.ok
    assert any("closer than the standard requires" in e for e in pkg.errors)
    report = json.loads((tmp_path / "fab" / "safety_spacing.json").read_text())
    assert report["ok"] is False
    assert report["pairs"][0]["status"] == "violation"


def test_the_users_project_is_not_touched(cli: KiCadCli, tmp_path: Path):
    """Report mode writes a probe ``.kicad_dru``; it must never be the user's.
    The gate document and the board are byte-identical afterwards."""
    pcb = _toy_board(tmp_path, "untouched", gap_mm=2.0)
    before = {p.name: p.read_bytes()
              for p in sorted(tmp_path.iterdir()) if p.is_file()}
    build_spacing_evidence(pcb, cli=cli, isolation=_opto_spec())
    after = {p.name: p.read_bytes()
             for p in sorted(tmp_path.iterdir()) if p.is_file()}
    assert before == {k: after[k] for k in before}

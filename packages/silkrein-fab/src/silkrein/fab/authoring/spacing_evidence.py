"""SR-752 (the evidence leg of the SR-747 safety-spacing epic) — required vs
**measured** creepage/clearance per isolation domain pair.

Layer 3 (SR-750) derived a required creepage + clearance for each declared
domain pair and wrote them into the project ``.kicad_dru`` as netclass-
conditioned constraints, so stock ``kicad-cli pcb drc`` is the gate. That gate
answers one bit per rule: did anything violate. A 60601-1 technical file wants
the other half — *how close did the board actually get, and where* — which is
the table this module produces and :func:`~kicad_mcp.manufacturing.export_fab_package`
ships in the bundle.

The central constraint
----------------------

**The measured numbers come out of the same KiCad engine the gate uses**, run
in *report* mode instead of pass/fail. We do not implement a second geometry
measurement: two independent measurements of a safety distance that disagree
are worse than one, because the disagreement is discovered by an auditor and
not by us.

Report mode is mechanically simple. Take the ``.kicad_dru`` the gate reads —
the real file, off disk — keep every ``iso_*`` rule's *condition* byte-for-byte
as emitted, and scale only the ``(min …)`` up by :data:`PROBE_FACTOR`. Every
domain-pair item pair closer than the inflated threshold now reports, and
KiCad's violation text carries the measured ``actual`` distance and both
items' positions. The minimum over those reports is the board's minimum.

That the inflated threshold does not perturb the measurement was **measured,
not assumed** (``kicad-cli`` 10.0.0, two tracks on F.Cu):

===================  ================  ==============  ==============
board                rule ``min``      creepage actual clearance actual
===================  ================  ==============  ==============
2 mm gap             8 mm (the gate)   1.5000          1.5000
2 mm gap             24 mm (3x probe)  1.5000          1.5000
2 mm gap             80 mm (10x)       1.5000          1.5000
2 mm gap + slot      24 mm             8.0584          1.5000
2 mm gap + slot      80 mm             8.0584          1.5000
10 mm gap            8 mm (the gate)   *not reported*  *not reported*
10 mm gap            24 mm (3x probe)  9.5000          9.5000
===================  ================  ==============  ==============

— the actual is a property of the geometry, and the probe's only effect is to
make a *compliant* pair report a number the gate had no reason to print.

Known measurement limits, stated rather than hidden
---------------------------------------------------

* **Nothing beyond the probe window is measured.** A pair whose real minimum
  exceeds ``required x PROBE_FACTOR`` produces no violation and therefore no
  number. That is reported as ``status="unmeasured"`` with the probe distance,
  which supports the honest claim "the minimum is at least P mm" — never a
  fabricated value.
* **Creepage is a surface path, so an item outside the ``Edge.Cuts`` outline
  gets no creepage measurement.** Measured: the same two tracks at a 25 mm
  pitch on a 34 mm-tall outline (second track off the board) report clearance
  and no creepage; grow the outline and creepage reports 24.5 mm. Off-board
  copper is a board defect of its own, but it silently removes a creepage
  measurement, so it is called out here.
* **SR-769's lesson applies.** A ``kicad-cli`` that does not enforce ``creepage``
  reports nothing for it, which is indistinguishable from a compliant board.
  :func:`build_spacing_evidence` therefore *probes the capability* and records
  the verdict in the report instead of letting a blind CLI read as a pass.

Provenance
----------

The required numbers are SR-750's, and SR-750's are **secondary-sourced**: the IEC
documents are paywalled and the shipped 60601-1 rows come from two vendor
application notes (creepage doubly corroborated, clearance singly). This
module is an audit artifact, so it repeats that in full — :data:`PROVENANCE_DISCLAIMER`
heads both the JSON and the human table, and every row carries the
``row_source`` string the ``.kicad_dru`` was emitted with. An evidence table
that silently implied IEC-verified numbers would be worse than no table.

A pair whose requirement could not be derived is **listed, not dropped** —
``enforced=false`` with the reason — for the same reason.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from silkrein.core.kicad_files import project_error, read_project
from silkrein.core.run_report import no_report_reason, read_report, require_report

# How far above the requirement the probe rule is set. 3x is enough headroom
# to characterize a comfortably-compliant board while bounding how much of a
# dense board's copper KiCad has to consider.
PROBE_FACTOR = 3.0

# "measured ~= required": compliant, but with less margin than the wider of
# 10 % of the requirement and 0.2 mm. A board sitting exactly on the table
# value is compliant on paper and has zero tolerance budget for etch bias,
# solder-mask registration or panel bow — an auditor wants it flagged.
MARGINAL_FRACTION = 0.10
MARGINAL_FLOOR_MM = 0.2

MM_PER_MIL = 0.0254

# Distances that compare equal within this are equal (kicad-cli prints 4 dp).
_EPS_MM = 1e-6

PROVENANCE_DISCLAIMER = (
    "REQUIRED distances are derived by kicad_mcp from vendor application "
    "notes reproducing the IEC 60601-1 spacing tables, NOT hand-read from the "
    "IEC document (which is paywalled). Creepage is corroborated by two "
    "independent notes; clearance by one. Each row's `row_source` names its "
    "attribution. Before this table is used as compliance evidence, the "
    "required column MUST be re-read against the standard itself. MEASURED "
    "distances are computed by KiCad's own DRC engine on the emitted board "
    "and are independent of this caveat."
)

_ENGINE_NOTE = (
    "Measured by stock `kicad-cli pcb drc` reading the project's own "
    "`.kicad_dru` isolation rules with the constraint minimum scaled up by "
    "the probe factor (report mode). The rule conditions are the gate's, "
    "verbatim off disk — the evidence and the gate cannot disagree about "
    "which items belong to which domain. NOTE: each row's `drc_description` "
    "quotes that run verbatim, so the constraint value IT names is the "
    "inflated probe, not the requirement; the requirement is `required_mm`."
)

# --- parsing the emitted .kicad_dru ----------------------------------------

_RULE_START = re.compile(r'^\(rule\s+"(?P<name>[^"]+)"')
_CONSTRAINT = re.compile(
    r"\(constraint\s+(?P<kind>clearance|creepage)\s+"
    r"\(min\s+(?P<val>[0-9.eE+-]+)mm\)\)")
_CONDITION = re.compile(r'\(condition\s+"(?P<cond>.*)"\)')
_ISO_RULE_NAME = re.compile(r"^iso_(?P<kind>clearance|creepage)_(?P<slug>.+)$")
_NETCLASS_PAIR = re.compile(
    r"A\.NetClass\s*==\s*'(?P<a>[^']*)'\s*&&\s*B\.NetClass\s*==\s*'(?P<b>[^']*)'")
# "# MAINS <-> SELV: 2xMOPP @ 250 V per iec60601-1 (3rd ed. (2005) + A1:2012, …)"
# The edition itself contains parentheses, so the trailing group is greedy.
_HEAD_COMMENT = re.compile(
    r"^#\s*(?P<a>.+?)\s+<->\s+(?P<b>.+?):\s+(?P<insulation>\S+)\s+@\s+"
    r"(?P<volts>[0-9.eE+-]+)\s+V\s+per\s+(?P<standard>\S+)\s+\((?P<edition>.*)\)\s*$")
_NOTE_COMMENT = re.compile(r"^#\s*NOTE:\s*(?P<note>.*)$")
_PLAIN_COMMENT = re.compile(r"^#\s*(?P<text>.*)$")

# kicad-cli violation text: "… (rule 'iso_creepage_MAINS_SELV' creepage
# 8.0000 mm; actual 1.5000 mm)"
_VIOLATION_RULE = re.compile(r"rule '(?P<rule>[^']+)'")
_VIOLATION_ACTUAL = re.compile(r"actual\s+(?P<val>[0-9.]+)\s*mm")
# "Track [SELV_OUT] on F.Cu, length 30.0000 mm" / "Pad 1 [MAINS_L] of U1 on F.Cu"
_ITEM_NET = re.compile(r"\[(?P<net>[^\]]*)\]")
_ITEM_LAYER = re.compile(r"\bon\s+(?P<layer>[^,]+)")


@dataclass
class _DruRule:
    """One ``iso_*`` rule as it stands in the emitted ``.kicad_dru``."""
    name: str
    slug: str
    constraint: str          # "clearance" | "creepage"
    min_mm: float
    condition: str
    block: str               # the rule s-expression, verbatim
    comments: list[str] = field(default_factory=list)


def _read_blocks(text: str):
    """Yield ``(preceding_comments, rule_text)`` for each ``(rule …)`` block.

    A hand-rolled paren-balanced reader rather than a full s-expression parser:
    the ``.kicad_dru`` we read is the one *we* emitted, and the parse round-trip
    is pinned by a test against :func:`~.isolation_rules.render_isolation_dru`,
    so a format drift reds a test instead of silently producing an empty report.
    """
    comments: list[str] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("#"):
            comments.append(stripped)
            i += 1
            continue
        if not _RULE_START.match(stripped):
            if stripped:
                comments = []
            i += 1
            continue
        depth = 0
        chunk: list[str] = []
        while i < len(lines):
            chunk.append(lines[i])
            depth += lines[i].count("(") - lines[i].count(")")
            i += 1
            if depth <= 0:
                break
        yield comments, "\n".join(chunk)
        comments = []


def parse_isolation_dru(text: str) -> list[_DruRule]:
    """Every ``iso_clearance_*`` / ``iso_creepage_*`` rule in a ``.kicad_dru``.

    Non-isolation rules (crosstalk, keep-outs, impedance) are ignored: the
    probe document is rebuilt from *only* these, so nothing else in the project
    can shadow the measurement.
    """
    out: list[_DruRule] = []
    for comments, block in _read_blocks(text):
        m = _RULE_START.match(block.strip())
        if not m:
            continue
        name = m.group("name")
        named = _ISO_RULE_NAME.match(name)
        if not named:
            continue
        con = _CONSTRAINT.search(block)
        if not con or con.group("kind") != named.group("kind"):
            # A rule named iso_clearance_* that does not carry a clearance
            # constraint is not something we can measure against; skip loudly
            # rather than guess.
            continue
        cond = _CONDITION.search(block)
        out.append(_DruRule(
            name=name, slug=named.group("slug"), constraint=con.group("kind"),
            min_mm=float(con.group("val")),
            condition=cond.group("cond") if cond else "",
            block=block, comments=list(comments)))
    return out


def _head_metadata(comments: list[str]) -> dict:
    """Domains / insulation / voltage / standard / provenance from the comment
    block SR-750 writes above each pair's first rule."""
    meta: dict = {"row_source": None, "adjustments": [], "warnings": []}
    body: list[str] = []
    for c in comments:
        head = _HEAD_COMMENT.match(c)
        if head:
            meta.update({
                "domain_a": head.group("a").strip(),
                "domain_b": head.group("b").strip(),
                "insulation": head.group("insulation"),
                "working_voltage_v": float(head.group("volts")),
                "standard": head.group("standard"),
                "edition": head.group("edition"),
            })
            continue
        note = _NOTE_COMMENT.match(c)
        if note:
            meta["warnings"].append(note.group("note").strip())
            continue
        plain = _PLAIN_COMMENT.match(c)
        if plain:
            body.append(plain.group("text").strip())
    if body:
        meta["row_source"] = body[0]
        meta["adjustments"] = body[1:]
    return meta


# --- report-mode probe ------------------------------------------------------


def probe_dru(rules: list[_DruRule], *, probe_factor: float = PROBE_FACTOR,
              ) -> tuple[str, dict[str, float]]:
    """The gate's own isolation rules with every ``(min …)`` scaled up.

    Returns ``(dru_text, {rule_name: probe_mm})``. Only the number changes:
    the rule names and the ``A.NetClass``/``B.NetClass`` conditions are the
    emitted bytes, so a probe hit is a hit on exactly the item set the gate
    would have judged.
    """
    blocks: list[str] = []
    probes: dict[str, float] = {}
    for rule in sorted(rules, key=lambda r: r.name):
        probe_mm = round(rule.min_mm * probe_factor, 4)
        probes[rule.name] = probe_mm
        blocks.append(_CONSTRAINT.sub(
            lambda m, p=probe_mm: (f"(constraint {m.group('kind')} "
                                   f"(min {p:.6g}mm))"),
            rule.block, count=1))
    return "(version 1)\n" + ("\n".join(blocks) + "\n" if blocks else ""), probes


@dataclass(frozen=True)
class EvidenceItem:
    """One of the two board items the measured minimum runs between.

    ⚠ **The DRC report's item UUID is deliberately not carried.** KiCad
    synthesizes a fresh UUID at load time for any board item whose source file
    does not stamp one — measured: two report runs over the same unchanged
    ``.kicad_pcb`` produced different UUIDs for the same two tracks. Including
    them would have broken the byte-for-byte regeneration this report is
    required to have (SR-752 acceptance 3). Net + layer + coordinates + the
    engine's own item description are stable, and are what a reviewer needs to
    find the item on the board anyway.
    """
    description: str
    net: str | None
    layer: str | None
    x_mm: float | None
    y_mm: float | None

    def as_dict(self) -> dict:
        return {"description": self.description, "net": self.net,
                "layer": self.layer, "x_mm": self.x_mm, "y_mm": self.y_mm}


def _item_sort_key(item: EvidenceItem) -> tuple:
    """The one ordering every item list in this module uses.

    Deliberately free of the DRC report's UUIDs (see :class:`EvidenceItem`):
    a tie broken on a value KiCad regenerates per load would make the chosen
    location vary between two runs over the same board.
    """
    return (item.net or "", item.layer or "",
            item.x_mm if item.x_mm is not None else 0.0,
            item.y_mm if item.y_mm is not None else 0.0,
            item.description)


def _item_from_drc(raw: dict) -> EvidenceItem:
    desc = str(raw.get("description") or "")
    pos = raw.get("pos") or {}
    net = _ITEM_NET.search(desc)
    layer = _ITEM_LAYER.search(desc)
    return EvidenceItem(
        description=desc,
        net=net.group("net") if net else None,
        layer=layer.group("layer").strip() if layer else None,
        x_mm=float(pos["x"]) if "x" in pos else None,
        y_mm=float(pos["y"]) if "y" in pos else None)


@dataclass(frozen=True)
class Measurement:
    """Required vs measured for one constraint of one domain pair."""
    constraint: str                       # "clearance" | "creepage"
    required_mm: float | None
    measured_mm: float | None
    probe_mm: float | None
    status: str                           # see :func:`classify`
    margin_mm: float | None
    items: tuple[EvidenceItem, ...] = ()
    drc_rule: str | None = None
    drc_description: str | None = None
    note: str | None = None

    def as_dict(self) -> dict:
        return {
            "constraint": self.constraint,
            "required_mm": self.required_mm,
            "measured_mm": self.measured_mm,
            "probe_mm": self.probe_mm,
            "status": self.status,
            "margin_mm": self.margin_mm,
            "location": {
                "layers": sorted({i.layer for i in self.items if i.layer}),
                "items": [i.as_dict() for i in self.items],
            },
            "drc_rule": self.drc_rule,
            "drc_description": self.drc_description,
            "note": self.note,
        }


def classify(required_mm: float | None, measured_mm: float | None) -> str:
    """``violation`` | ``marginal`` | ``pass`` | ``unmeasured``.

    ``marginal`` is compliant-but-barely: within
    ``max(MARGINAL_FLOOR_MM, MARGINAL_FRACTION x required)`` of the
    requirement, which includes landing exactly on it.
    """
    if required_mm is None:
        return "unmeasured"
    if measured_mm is None:
        return "unmeasured"
    if measured_mm < required_mm - _EPS_MM:
        return "violation"
    band = max(MARGINAL_FLOOR_MM, required_mm * MARGINAL_FRACTION)
    if measured_mm - required_mm <= band + _EPS_MM:
        return "marginal"
    return "pass"


@dataclass
class PairEvidence:
    """One domain pair's row of the evidence table."""
    domain_a: str
    domain_b: str
    netclass_a: str | None = None
    netclass_b: str | None = None
    enforced: bool = True
    inputs: dict = field(default_factory=dict)
    row_source: str | None = None
    adjustments: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    measurements: list[Measurement] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def label(self) -> str:
        return f"{self.domain_a} <-> {self.domain_b}"

    @property
    def status(self) -> str:
        """Worst status across this pair's constraints."""
        if not self.enforced:
            return "not_enforced"
        order = ["violation", "unmeasured", "marginal", "pass"]
        seen = {m.status for m in self.measurements}
        for s in order:
            if s in seen:
                return s
        return "not_enforced"

    def as_dict(self) -> dict:
        return {
            "domains": [self.domain_a, self.domain_b],
            "netclasses": [self.netclass_a, self.netclass_b],
            "enforced": self.enforced,
            "status": self.status,
            "inputs": dict(self.inputs),
            "row_source": self.row_source,
            "adjustments": list(self.adjustments),
            "warnings": list(self.warnings),
            "measurements": [m.as_dict() for m in self.measurements],
            "notes": list(self.notes),
        }


@dataclass
class SpacingEvidence:
    """The whole report: what the standard demands, what the board achieves."""
    pcb: str
    pcb_sha256: str
    kicad_version: str
    probe_factor: float
    creepage_capable: bool
    pairs: list[PairEvidence] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """False on any error, and on any pair that is measurably too close.

        A pair whose minimum simply exceeded the probe window is compliant and
        does not spoil ``ok``; a pair that could not be measured *at all*
        (a creepage-blind CLI) lands in ``errors``, which does.
        """
        if self.errors:
            return False
        return not any(m.status == "violation"
                       for p in self.pairs for m in p.measurements)

    @property
    def counts(self) -> dict:
        by_status: dict[str, int] = {}
        for pair in self.pairs:
            for m in pair.measurements:
                by_status[m.status] = by_status.get(m.status, 0) + 1
        return {
            "pairs": len(self.pairs),
            "enforced_pairs": sum(1 for p in self.pairs if p.enforced),
            "measurements": sum(len(p.measurements) for p in self.pairs),
            **{f"{k}_measurements": v for k, v in sorted(by_status.items())},
        }

    def as_dict(self) -> dict:
        """The hashed JSON payload. **No timestamps** — this file is compared
        byte-for-byte across regenerations (issue SR-752 acceptance 3)."""
        return {
            "schema": "kicad_mcp.safety_spacing_evidence/1",
            "issue": 752,
            "ok": self.ok,
            "provenance_disclaimer": PROVENANCE_DISCLAIMER,
            "engine": {
                "measured_by": "kicad-cli pcb drc",
                "kicad_version": self.kicad_version,
                "mode": "report",
                "probe_factor": self.probe_factor,
                "note": _ENGINE_NOTE,
                "creepage_enforced_by_this_cli": self.creepage_capable,
                "marginal_band": {
                    "fraction": MARGINAL_FRACTION,
                    "floor_mm": MARGINAL_FLOOR_MM,
                },
            },
            "source": {"pcb": self.pcb, "sha256": self.pcb_sha256},
            "counts": self.counts,
            "pairs": [p.as_dict() for p in self.pairs],
            "warnings": list(self.warnings),
            "errors": list(self.errors),
        }

    def summary(self) -> dict:
        """The compact block that rides in ``manifest.json``."""
        return {
            "ok": self.ok,
            "counts": self.counts,
            "pairs": [
                {"domains": [p.domain_a, p.domain_b], "status": p.status,
                 "enforced": p.enforced}
                for p in self.pairs],
            "provenance_disclaimer": PROVENANCE_DISCLAIMER,
            "warnings": list(self.warnings),
            "errors": list(self.errors),
        }


# --- measurement ------------------------------------------------------------


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _measure(cli, pcb: Path, pro: Path | None, dru_text: str,
             work_dir: Path) -> tuple[dict, list[str]]:
    """Run report-mode DRC on a COPY and return ``{rule: [violation, …]}``.

    The user's project is never touched: the board, its ``.kicad_pro`` (which
    carries the ``ISO_*`` net classes the conditions bind to) and the probe
    ``.kicad_dru`` are staged into ``work_dir`` under the board's own stem.
    """
    stem = pcb.stem
    staged = work_dir / f"{stem}.kicad_pcb"
    shutil.copy2(pcb, staged)
    problems: list[str] = []
    if pro is not None and pro.exists():
        shutil.copy2(pro, work_dir / f"{stem}.kicad_pro")
    else:
        problems.append(
            f"no .kicad_pro beside {pcb.name} — the ISO_* net classes the "
            f"isolation rules condition on live in the project file, so no "
            f"domain-pair distance could be measured")
        # SR-2410: no project, no DRC — a measurement under KiCad's built-in
        # rules would be refused (and was never this table's evidence).
        return {}, problems
    (work_dir / f"{stem}.kicad_dru").write_text(dru_text)

    # rules_from=staged (SR-1202): the .kicad_pro and the probe .kicad_dru were
    # both written next to the staged copy just above.
    res = cli.drc(staged, report_path=work_dir / "spacing_probe.drc.json",
                  schematic_parity=False, rules_from=staged)
    report = read_report(res)
    if report is None:
        problems.append(f"report-mode DRC: {no_report_reason(res)}")
        return {}, problems
    by_rule: dict[str, list[dict]] = {}
    for violation in report.get("violations", []):
        if violation.get("type") not in ("clearance", "creepage"):
            continue
        named = _VIOLATION_RULE.search(str(violation.get("description") or ""))
        if named:
            by_rule.setdefault(named.group("rule"), []).append(violation)
    return by_rule, problems


def _minimum(violations: list[dict], constraint: str
             ) -> tuple[float, dict] | None:
    """The smallest reported ``actual`` and the violation it came from.

    Ties break on the items' sort keys so two runs pick the same location.
    """
    candidates: list[tuple[float, tuple, dict]] = []
    for v in violations:
        if v.get("type") != constraint:
            continue
        actual = _VIOLATION_ACTUAL.search(str(v.get("description") or ""))
        if not actual:
            continue
        items = tuple(sorted((_item_from_drc(i) for i in v.get("items") or []),
                             key=_item_sort_key))
        candidates.append((round(float(actual.group("val")), 4),
                           tuple(_item_sort_key(i) for i in items), v))
    if not candidates:
        return None
    best = min(candidates, key=lambda c: (c[0], c[1]))
    return best[0], best[2]


def _creepage_probe_board(work_dir: Path) -> Path:
    """A two-track board whose creepage is unambiguously violated.

    SR-769: this repo shipped generators writing rules into a ``kicad-cli`` that
    silently did not enforce the constraint under test, and every check passed.
    A creepage-blind CLI reports nothing, which in an evidence table is
    indistinguishable from a compliant board — so the capability is measured
    and recorded, never assumed.
    """
    pcb = work_dir / "creepage_capability.kicad_pcb"
    pcb.write_text(
        '(kicad_pcb\n\t(version 20241229)\n\t(generator "kicad_mcp")\n'
        '\t(general (thickness 1.6))\n\t(paper "A4")\n'
        '\t(layers (0 "F.Cu" signal) (2 "B.Cu" signal) '
        '(25 "Edge.Cuts" user))\n'
        '\t(net 0 "")\n\t(net 1 "PROBE_A")\n\t(net 2 "PROBE_B")\n'
        '\t(gr_rect (start 88 38) (end 132 72) (stroke (width 0.1) '
        '(type solid)) (layer "Edge.Cuts"))\n'
        '\t(segment (start 95 50) (end 125 50) (width 0.5) '
        '(layer "F.Cu") (net 1))\n'
        '\t(segment (start 95 52) (end 125 52) (width 0.5) '
        '(layer "F.Cu") (net 2))\n)\n')
    pcb.with_suffix(".kicad_dru").write_text(
        '(version 1)\n(rule "probe_creepage"\n'
        '\t(condition "A.NetName == \'PROBE_A\' && B.NetName == \'PROBE_B\'")\n'
        "\t(constraint creepage (min 8mm)))\n")
    return pcb


def creepage_capability(cli, work_dir: Path) -> bool:
    """Does THIS ``kicad-cli`` actually enforce a ``creepage`` constraint?"""
    try:
        pcb = _creepage_probe_board(work_dir)
        # allow_builtin_rules (SR-1202): the probe board is synthesised right
        # here with its own .kicad_dru and no project — the question is whether
        # THIS kicad-cli enforces `creepage` at all, not what any board declares.
        res = cli.drc(pcb, report_path=work_dir / "capability.drc.json",
                      schematic_parity=False, allow_builtin_rules=True)
        return any(v.get("type") == "creepage"
                   for v in require_report(res).get("violations", []))
    except Exception:
        # A failed probe means "unproven", not a crash: an unmeasurable
        # capability is reported as absent, which is the safe reading.
        return False


def _declared_pairs(isolation) -> dict[frozenset, object]:
    """``{frozenset({a, b}): IsolationPair}`` from whatever the caller passed.

    Accepts an :class:`~.isolation.IsolationSpec`, a parsed ``CircuitSpec``, a
    raw spec dict, or just its ``isolation`` block — the shapes a caller
    plausibly has to hand. Anything unusable yields ``{}`` rather than an
    exception; the report then simply carries the ``.kicad_dru``-recovered
    inputs and says the rest were not supplied.
    """
    if isolation is None:
        return {}
    spec = getattr(isolation, "isolation", isolation)
    if isinstance(spec, dict):
        block = spec.get("isolation", spec)
        pairs_raw = block.get("pairs") if isinstance(block, dict) else None
        if not isinstance(pairs_raw, list):
            return {}
        from silkrein.core.authoring.isolation import parse_isolation
        domains: set[str] = set()
        for row in pairs_raw:
            if isinstance(row, dict):
                domains.update(str(row.get(k)) for k in ("domain_a", "domain_b")
                               if row.get(k) is not None)
        spec = parse_isolation({"pairs": pairs_raw}, domains)
    pairs = getattr(spec, "pairs", None)
    if not pairs:
        return {}
    return {p.key(): p for p in pairs}


def _requirement_inputs(pair, meta: dict) -> tuple[dict, list[str]]:
    """The table-engine inputs behind one requirement, plus anything unknown.

    ``pair`` is the declared :class:`~.isolation.IsolationPair` when the caller
    supplied one. Without it the three condition axes and the working-voltage
    basis are simply **not in the bundle** — they are reported as ``null`` with
    a note pointing at ``row_source`` (which states the conditions the row is
    stated FOR), never defaulted to a plausible-looking value.
    """
    inputs = {
        "standard": meta.get("standard"),
        "edition": meta.get("edition"),
        "insulation": meta.get("insulation"),
        "working_voltage_v": meta.get("working_voltage_v"),
        "working_voltage_basis": None,
        "pollution_degree": None,
        "material_group": None,
        "altitude_m": None,
        "inputs_source": "kicad_dru",
    }
    notes: list[str] = []
    if pair is None:
        notes.append(
            "pollution degree, material group, altitude and working-voltage "
            "basis are not carried in the emitted .kicad_dru; pass the spec's "
            "`isolation` block to record them. The conditions the shipped row "
            "is STATED FOR appear in `row_source`.")
        return inputs, notes
    inputs.update({
        "working_voltage_basis": pair.working_voltage_basis,
        "pollution_degree": pair.pollution_degree,
        "material_group": pair.material_group,
        "altitude_m": pair.altitude_m,
        "insulation": pair.insulation,
        "working_voltage_v": float(pair.working_voltage_v),
        "inputs_source": "spec+kicad_dru",
    })
    if pair.working_voltage_basis is None:
        notes.append(
            "working_voltage_basis is UNDECLARED. A datasheet V_IORM is a PEAK "
            "figure and the 60601-1 tables are r.m.s.-indexed — a factor of "
            "sqrt(2) sits between them. Declare the basis.")
    return inputs, notes


def _cross_check(pair, required: dict[str, float],
                 standard: str | None) -> list[str]:
    """Re-derive the requirement from the declared inputs and compare it to
    what the ``.kicad_dru`` actually enforces.

    Disagreement means the emitted gate is not the one the declared inputs
    call for — the SR-544 defect class, aimed at the evidence path. Reported
    loudly rather than silently preferring one of the two numbers.
    """
    if pair is None or not standard:
        return []
    from silkrein.layout.authoring.isolation_rules import SpacingTableError, required_spacing
    try:
        req = required_spacing(
            insulation=pair.insulation,
            working_voltage_v=pair.working_voltage_v,
            pollution_degree=pair.pollution_degree,
            material_group=pair.material_group,
            altitude_m=pair.altitude_m,
            working_voltage_basis=pair.working_voltage_basis,
            standard=standard)
    except SpacingTableError as exc:
        return [(f"re-deriving this pair's requirement from the declared "
                 f"spec inputs REFUSED ({exc}) while the board carries an "
                 f"enforced rule — the bundle and the spec disagree")]
    if req is None:
        return [("the declared spec inputs claim 'functional' insulation "
                 "(no safety credit) yet the board carries an enforced "
                 "isolation rule for this pair")]
    problems: list[str] = []
    for kind, derived in (("clearance", req.clearance_mm),
                          ("creepage", req.creepage_mm)):
        emitted = required.get(kind)
        if emitted is None:
            continue
        if abs(derived - emitted) > 1e-4:
            problems.append(
                f"{kind}: the .kicad_dru enforces {emitted:g} mm but the "
                f"declared spec inputs derive {derived:g} mm — the emitted "
                f"gate is not the one these inputs call for")
    return problems


def _group_by_pair(rules: list[_DruRule],
                   ) -> tuple[dict[str, dict[str, _DruRule]], dict[str, dict]]:
    """``({slug: {constraint: rule}}, {slug: head metadata})``.

    SR-750 writes the pair's provenance comment above the FIRST of its two
    rules, so the metadata is collected across the slug's whole group.
    """
    by_slug: dict[str, dict[str, _DruRule]] = {}
    meta_by_slug: dict[str, dict] = {}
    for rule in rules:
        by_slug.setdefault(rule.slug, {})[rule.constraint] = rule
        head = _head_metadata(rule.comments)
        if head.get("domain_a") or rule.slug not in meta_by_slug:
            meta_by_slug.setdefault(rule.slug, {}).update(
                {k: v for k, v in head.items() if v not in (None, [], {})})
    return by_slug, meta_by_slug


def _run_report_mode(cli, pcb: Path, pro_path: Path, rules: list[_DruRule],
                     probe_factor: float,
                     ) -> tuple[dict[str, list[dict]], dict[str, float], bool,
                                list[str]]:
    """The measurement half: capability probe + one report-mode DRC run.

    Everything happens inside a scratch directory that is torn down on the way
    out — the user's project is read, never written.
    """
    measured: dict[str, list[dict]] = {}
    probes: dict[str, float] = {}
    problems: list[str] = []
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_spacing_") as tmp:
        work = Path(tmp)
        cap = work / "cap"
        cap.mkdir(parents=True, exist_ok=True)
        creepage_ok = creepage_capability(cli, cap)
        if rules:
            text, probes = probe_dru(rules, probe_factor=probe_factor)
            run = work / "probe"
            run.mkdir(parents=True, exist_ok=True)
            try:
                measured, problems = _measure(cli, pcb, pro_path, text, run)
            except Exception as exc:   # reported in `errors`, never raised
                from silkrein.core.drc import DRC_COULD_NOT_RUN
                from silkrein.core.unrun_check import mark
                measured, problems = {}, [
                    f"report-mode DRC failed: {type(exc).__name__}: {exc}",
                    *mark({}, exc, expected=DRC_COULD_NOT_RUN, what="report-mode DRC")]
                probes = {}         # nothing was looked at within any distance
    return measured, probes, creepage_ok, problems


def build_spacing_evidence(pcb: Path | str, *, cli=None,
                           pro: Path | str | None = None,
                           dru: Path | str | None = None,
                           isolation=None,
                           probe_factor: float = PROBE_FACTOR,
                           ) -> SpacingEvidence | None:
    """Required vs measured creepage/clearance for every isolation domain pair.

    Returns ``None`` — no report at all — for a board that declares no
    isolation domains, which is every ordinary board (issue SR-752 acceptance 2).
    A board that declares domains but claims no safety credit (every pair
    ``functional``) gets a report saying exactly that rather than silence.

    ``isolation`` optionally supplies the spec's ``isolation`` block so the
    report can carry the table-engine inputs the ``.kicad_dru`` does not
    preserve (pollution degree, material group, altitude, working-voltage
    basis) **and** cross-check that those inputs still derive the distances
    the board is actually gated on.

    A project that is there and cannot be read may declare isolation net classes, so it is
    no "none declared" (#1046): ``KiCadFileError`` when nothing else declares a domain, else
    a report with it in ``errors`` and nothing measured.
    """
    from silkrein.core.cli import KiCadCli

    pcb = Path(pcb)
    if not pcb.exists():
        msg = f"no board at {pcb}"
        raise FileNotFoundError(msg)
    dru_path = Path(dru) if dru else pcb.with_suffix(".kicad_dru")
    pro_path = Path(pro) if pro else pcb.with_suffix(".kicad_pro")

    rules: list[_DruRule] = []
    if dru_path.exists():
        rules = parse_isolation_dru(dru_path.read_text())

    declared = _declared_pairs(isolation)
    unread = project_error(pro_path)
    if unread and not rules and not declared:
        raise unread
    iso_classes = set() if unread else _iso_netclasses(pro_path)
    if not rules and not declared and not iso_classes:
        return None

    cli = cli or KiCadCli()
    warnings: list[str] = []
    errors: list[str] = []
    if unread:
        errors.append(f"{unread} The isolation net classes are in it, so no domain-pair "
                      "distance could be measured")

    by_slug, meta_by_slug = _group_by_pair(rules)

    kicad_version = ""
    try:
        kicad_version = str(cli.version())
    except Exception as exc:   # a version probe never sinks the report
        from silkrein.core.unrun_check import TOOL_FAILURES, mark
        warnings.append(f"could not read the kicad-cli version: {exc}")
        warnings.extend(mark({}, exc, expected=TOOL_FAILURES,
                             what="kicad-cli version probe"))   # SR-3371

    measured, probes, creepage_ok, problems = _run_report_mode(
        cli, pcb, pro_path, rules, probe_factor)
    errors += problems

    if not creepage_ok and any(r.constraint == "creepage" for r in rules):
        # An ERROR, not a warning. SR-769: a CLI that silently does not enforce
        # the constraint reports nothing, which in an evidence table is
        # indistinguishable from a compliant board. A bundle whose creepage
        # column could not be produced must not read as clean.
        errors.append(
            "this kicad-cli does NOT enforce a `creepage` constraint — "
            "every creepage row below is UNMEASURED, not compliant. Re-run the "
            "evidence on a KiCad build whose DRC implements creepage before "
            "using this table.")

    pairs: list[PairEvidence] = []
    seen_keys: set[frozenset] = set()
    for slug in sorted(by_slug):
        evidence, key, mismatches = _enforced_pair(
            slug, by_slug[slug], meta_by_slug.get(slug, {}), declared,
            measured=measured, probes=probes, creepage_ok=creepage_ok)
        seen_keys.add(key)
        errors += [f"isolation pair {evidence.label}: {m}" for m in mismatches]
        pairs.append(evidence)

    # Declared pairs the bundle does not gate: listed with the reason, never
    # dropped. An omitted row reads as "nothing to see here".
    for key in sorted(declared, key=sorted):
        if key in seen_keys:
            continue
        pair_spec = declared[key]
        da, db = sorted(key)
        pairs.append(_unenforced_pair(pair_spec, da, db))

    if iso_classes and not rules:
        warnings.append(
            f"the project declares isolation net classes "
            f"({', '.join(sorted(iso_classes))}) but the emitted .kicad_dru "
            f"carries no isolation spacing rule — no domain-pair distance is "
            f"gated on this board")

    return SpacingEvidence(
        pcb=pcb.name, pcb_sha256=_sha256(pcb), kicad_version=kicad_version,
        probe_factor=probe_factor, creepage_capable=creepage_ok,
        pairs=pairs, warnings=warnings, errors=errors)


def _one_measurement(constraint: str, rule: _DruRule | None, *,
                     probe_mm: float | None, violations: list[dict],
                     creepage_ok: bool) -> Measurement:
    """One cell of the table: required, measured, where, and how confident.

    Every path that cannot produce a number produces an explicit
    ``unmeasured`` with the reason instead of a blank or a guess.
    """
    if rule is None:
        return Measurement(
            constraint=constraint, required_mm=None, measured_mm=None,
            probe_mm=None, status="unmeasured", margin_mm=None,
            note=(f"no {constraint} rule for this pair in the emitted "
                  f".kicad_dru — nothing gates this path"))
    if constraint == "creepage" and not creepage_ok:
        return Measurement(
            constraint=constraint, required_mm=rule.min_mm, measured_mm=None,
            probe_mm=probe_mm, status="unmeasured", margin_mm=None,
            drc_rule=rule.name,
            note=("this kicad-cli does not enforce creepage; the "
                  "absence of a reported distance proves nothing"))
    hit = _minimum(violations, constraint)
    if hit is None and probe_mm is None:
        return Measurement(
            constraint=constraint, required_mm=rule.min_mm, measured_mm=None,
            probe_mm=None, status="unmeasured", margin_mm=None, drc_rule=rule.name,
            note="the report-mode DRC gave no report (see the errors), so this pair was not "
                 "looked at")
    if hit is None:
        return Measurement(
            constraint=constraint, required_mm=rule.min_mm, measured_mm=None,
            probe_mm=probe_mm, status="unmeasured", margin_mm=None,
            drc_rule=rule.name,
            note=(f"no item pair came within the probe distance of "
                  f"{probe_mm:g} mm, so the minimum is at least that — "
                  f"compliant, but not measured to a number"))
    value, violation = hit
    items = tuple(sorted(
        (_item_from_drc(i) for i in violation.get("items") or []),
        key=_item_sort_key))
    return Measurement(
        constraint=constraint, required_mm=rule.min_mm, measured_mm=value,
        probe_mm=probe_mm, status=classify(rule.min_mm, value),
        margin_mm=round(value - rule.min_mm, 4), items=items,
        drc_rule=rule.name,
        drc_description=str(violation.get("description") or ""))


def _enforced_pair(slug: str, constraints: dict[str, _DruRule], meta: dict,
                   declared: dict[frozenset, object], *,
                   measured: dict[str, list[dict]], probes: dict[str, float],
                   creepage_ok: bool,
                   ) -> tuple[PairEvidence, frozenset, list[str]]:
    """One domain pair the board actually gates, measured.

    Returns ``(evidence, pair_key, cross_check_mismatches)``.
    """
    any_rule = next(iter(constraints.values()))
    nc = _NETCLASS_PAIR.search(any_rule.condition)
    domain_a = meta.get("domain_a") or slug
    domain_b = meta.get("domain_b") or ""
    key = frozenset((domain_a, domain_b))
    pair_spec = declared.get(key)
    inputs, notes = _requirement_inputs(pair_spec, meta)
    evidence = PairEvidence(
        domain_a=domain_a, domain_b=domain_b,
        netclass_a=nc.group("a") if nc else None,
        netclass_b=nc.group("b") if nc else None,
        enforced=True, inputs=inputs,
        row_source=meta.get("row_source"),
        adjustments=list(meta.get("adjustments") or []),
        warnings=list(meta.get("warnings") or []),
        notes=notes)
    mismatches = _cross_check(
        pair_spec, {k: r.min_mm for k, r in constraints.items()},
        meta.get("standard"))
    evidence.notes += mismatches
    for constraint in ("clearance", "creepage"):
        rule = constraints.get(constraint)
        evidence.measurements.append(_one_measurement(
            constraint, rule,
            probe_mm=probes.get(rule.name) if rule else None,
            violations=measured.get(rule.name, []) if rule else [],
            creepage_ok=creepage_ok))
    return evidence, key, mismatches


def _unenforced_pair(pair_spec, domain_a: str, domain_b: str) -> PairEvidence:
    """A declared pair with no rule on the board — with the reason why."""
    from silkrein.layout.authoring.isolation_rules import SpacingTableError, required_spacing

    reason = ("declared in the spec's isolation table but no matching rule "
              "was found in the emitted .kicad_dru")
    try:
        req = required_spacing(
            insulation=pair_spec.insulation,
            working_voltage_v=pair_spec.working_voltage_v,
            pollution_degree=pair_spec.pollution_degree,
            material_group=pair_spec.material_group,
            altitude_m=pair_spec.altitude_m,
            working_voltage_basis=pair_spec.working_voltage_basis)
    except SpacingTableError as exc:
        req = None
        reason = (f"REFUSED: the standard's sourced rows do not cover these "
                  f"inputs, so no requirement could be derived — {exc}")
    else:
        if req is None:
            reason = ("'functional' insulation: no safety credit is claimed, "
                      "so ordinary net-class clearance governs and no "
                      "isolation rule is written")
        else:
            reason += (f" (the standard would require {req.creepage_mm:g} mm "
                       f"creepage / {req.clearance_mm:g} mm clearance) — the "
                       f"domain may own no net on this board")
    inputs = {
        "standard": req.standard if req else None,
        "edition": req.edition if req else None,
        "insulation": pair_spec.insulation,
        "working_voltage_v": float(pair_spec.working_voltage_v),
        "working_voltage_basis": pair_spec.working_voltage_basis,
        "pollution_degree": pair_spec.pollution_degree,
        "material_group": pair_spec.material_group,
        "altitude_m": pair_spec.altitude_m,
        "inputs_source": "spec",
    }
    return PairEvidence(
        domain_a=domain_a, domain_b=domain_b, enforced=False, inputs=inputs,
        row_source=req.row_source if req else None,
        warnings=list(req.warnings) if req else [],
        adjustments=list(req.adjustments) if req else [],
        notes=[reason])


def _iso_netclasses(pro_path: Path) -> set[str]:
    """The ``ISO_*`` net classes the project defines, if any. The caller has asked
    :func:`project_error` first."""
    from silkrein.layout.authoring.isolation_rules import NETCLASS_PREFIX
    if not pro_path.exists():
        return set()
    try:
        doc = read_project(pro_path)
    except (OSError, ValueError):
        return set()
    ns = doc.get("net_settings") or {}
    return {str(c.get("name")) for c in (ns.get("classes") or [])
            if str(c.get("name") or "").startswith(NETCLASS_PREFIX)}


# --- rendering --------------------------------------------------------------


def _mm(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value:.3f} mm ({value / MM_PER_MIL:.1f} mil)"


_STATUS_MARK = {
    "violation": "**VIOLATION**",
    "marginal": "**MARGINAL**",
    "pass": "pass",
    "unmeasured": "unmeasured",
    "not_enforced": "not enforced",
}


def render_spacing_evidence_markdown(ev: SpacingEvidence) -> str:
    """The human-readable half of the artifact.

    Deterministic by construction: no timestamps, no absolute paths, every
    list ordered. Regenerating the same board twice produces the same bytes
    (issue SR-752 acceptance 3).
    """
    lines: list[str] = [
        "# Safety-spacing evidence — required vs measured",
        "",
        f"Board: `{ev.pcb}` (SHA-256 `{ev.pcb_sha256}`)",
        "",
        "> ⚠ **Provenance.** " + PROVENANCE_DISCLAIMER,
        "",
        "## How the measured column was produced",
        "",
        f"- {_ENGINE_NOTE}",
        (f"- KiCad: `{ev.kicad_version or 'unknown'}`; probe factor "
         f"{ev.probe_factor:g}x the requirement."),
        (f"- This kicad-cli enforces `creepage`: "
         f"**{'yes' if ev.creepage_capable else 'NO'}**."),
        (f"- `MARGINAL` = compliant within max("
         f"{MARGINAL_FLOOR_MM:g} mm, {MARGINAL_FRACTION:.0%} of required)."),
        ("- `unmeasured` = nothing came within the probe distance, so the "
         "minimum is at least that — no number is invented."),
        "",
        "## Summary",
        "",
    ]
    counts = ev.counts
    lines += [f"- {k.replace('_', ' ')}: {v}" for k, v in sorted(counts.items())]
    lines += ["", f"- overall: **{'OK' if ev.ok else 'ATTENTION REQUIRED'}**", ""]

    lines += [
        "## Per domain pair",
        "",
        ("| Domain pair | Constraint | Required | Measured | Margin | "
         "Status | Layer | Location (mm) |"),
        "|---|---|---|---|---|---|---|---|",
    ]
    for pair in ev.pairs:
        if not pair.measurements:
            lines.append(
                f"| {pair.label} | — | — | — | — | "
                f"{_STATUS_MARK.get(pair.status, pair.status)} | — | — |")
        for m in pair.measurements:
            layers = sorted({i.layer for i in m.items if i.layer})
            where = "; ".join(
                f"({i.x_mm:g}, {i.y_mm:g})" for i in m.items
                if i.x_mm is not None and i.y_mm is not None)
            lines.append(
                f"| {pair.label} | {m.constraint} | {_mm(m.required_mm)} | "
                f"{_mm(m.measured_mm)} | {_mm(m.margin_mm)} | "
                f"{_STATUS_MARK.get(m.status, m.status)} | "
                f"{', '.join(layers) or '—'} | {where or '—'} |")
    lines.append("")

    for pair in ev.pairs:
        lines += [f"### {pair.label}", ""]
        lines += ["**Table-engine inputs**", ""]
        for key in ("standard", "edition", "insulation", "working_voltage_v",
                    "working_voltage_basis", "pollution_degree",
                    "material_group", "altitude_m", "inputs_source"):
            value = pair.inputs.get(key)
            shown = "_not recorded in the bundle_" if value is None else f"`{value}`"
            lines.append(f"- {key}: {shown}")
        lines += ["", "**Requirement provenance**", "",
                  f"- {pair.row_source or '_no requirement was derived_'}"]
        for note in pair.adjustments:
            lines.append(f"- adjustment: {note}")
        for note in pair.warnings:
            lines.append(f"- ⚠ {note}")
        for note in pair.notes:
            lines.append(f"- ⚠ {note}")
        lines.append("")
        for m in pair.measurements:
            if not m.items and not m.note:
                continue
            lines.append(f"**{m.constraint} minimum** — "
                         f"{_STATUS_MARK.get(m.status, m.status)}")
            lines.append("")
            if m.note:
                lines.append(f"- {m.note}")
            if m.drc_description:
                lines.append(f"- DRC: `{m.drc_description}`")
            for item in m.items:
                pos = ("" if item.x_mm is None
                       else f" at ({item.x_mm:g}, {item.y_mm:g}) mm")
                lines.append(f"- item: {item.description}{pos}")
            lines.append("")

    if ev.warnings:
        lines += ["## Warnings", ""] + [f"- {w}" for w in ev.warnings] + [""]
    if ev.errors:
        lines += ["## Errors", ""] + [f"- {e}" for e in ev.errors] + [""]
    lines.append(
        "_Machine-readable form: `safety_spacing.json` (hashed in "
        "`manifest.json`)._")
    return "\n".join(lines) + "\n"


def write_spacing_evidence(ev: SpacingEvidence, out_dir: Path | str,
                           ) -> list[Path]:
    """Write ``safety_spacing.json`` + ``safety_spacing.md``. Returns both."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / "safety_spacing.json"
    md_path = out / "safety_spacing.md"
    json_path.write_text(json.dumps(ev.as_dict(), indent=2, sort_keys=False)
                         + "\n")
    md_path.write_text(render_spacing_evidence_markdown(ev))
    return [json_path, md_path]


__all__ = [
    "MARGINAL_FLOOR_MM",
    "MARGINAL_FRACTION",
    "PROBE_FACTOR",
    "PROVENANCE_DISCLAIMER",
    "EvidenceItem",
    "Measurement",
    "PairEvidence",
    "SpacingEvidence",
    "build_spacing_evidence",
    "classify",
    "creepage_capability",
    "parse_isolation_dru",
    "probe_dru",
    "render_spacing_evidence_markdown",
    "write_spacing_evidence",
]

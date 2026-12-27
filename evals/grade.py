"""Scorecard grading for e2e agent-eval runs (SR-463, P1 layers).

Consumes a finished run directory (``transcript.jsonl`` + agent ``workdir/``)
and a scenario rubric; produces the layered scorecard dict.

Alongside the layers sits **harness** (SR-571) — not a layer, because it grades
the *run's validity* rather than the model: whether any tool the scenario never
granted was reached, and whether the session hit a permission wall it could not
answer. A fault there means the scorecard measured something other than what it
claims, so it is kept out of ``pass`` and raised by the driver as an infra exit.

Layers implemented here:

* **L0 process** — transcript assertions: mandatory tools were called,
  ``render_schematic`` ran *after* the first ``build_project`` (the CLAUDE.md
  build → verify → eyeball contract), and any ``ordered_before`` pairs hold
  (P2 — e.g. a sourcing lookup before ``build_project``), as do any
  ``after_last`` ones (a check that ran on the design as last built). Both
  transcript layers live in ``transcript_layers.py``.
* **L1 electrical** — ERC error count / allowed warning types on the emitted
  schematic, DRC violation count and unconnected-item count on the emitted
  PCB after an in-memory zone refill (SR-3226; the saved board is not
  rewritten), all read from the kicad-cli JSON reports (NEVER the exit code —
  ``kicad-cli pcb drc`` exits 0 even with violations).
* **L2 intent** (P3) — the emitted schematic's netlist compared to a golden
  reference by PIN-SET PARTITION, name-independent, via the sch_gd
  netlist-equivalence oracle. The agent is free to name nets whatever it
  likes and to add parts the golden doesn't mention; what it may not do is
  wire the reference topology differently.
* **L2 roles / parity** (SR-3256) — pin-role assertions where the agent picks the
  part (``intent_roles.py``), and the delivered schematic's netlist against the
  delivered board's pad nets and footprints (``board_parity.py``). See
  ``evals/README.md``.
* **decoupling** (SR-3271) — every sub-µF decoupler within a bound of a supply
  pin of its net, for scenarios whose prompt asks for it (``decoupling.py``).
* **L4 legibility** (P3) — the same eyeball-truth detector superset the
  corpus renders are judged by (``corpus_render.diagnose``), gated at zero
  lethal / zero hard. ERC-clean does not mean legible; this is the layer
  that catches a schematic no human would accept.
* **L5 constraints** (P3) — board outline bbox and copper-layer count read
  from the emitted ``.kicad_pcb``, asserted against the dimensions and layer
  count the scenario prompt demanded.
* **performance** (SR-524) — the grader **re-runs ngspice itself** on the
  emitted schematic and asserts the requirement (a Bode mask, an achieved
  frequency, a duty cycle). It never reads a number the agent reported: the
  hole this closes is a rubric that asserted a simulation tool *was called*
  and nothing about its result.
* **self_report** (SR-525) — the agent's FINAL message vs the facts the other
  layers measured: claimed file paths must exist, claimed dimensions / layer
  count / frequency must match. Verdicts are ``pass`` / ``fail`` /
  ``unverifiable`` — a claim the parser could not extract is not a lie.
* **repair** (SR-531) — for scenarios that ``seed`` an existing broken board:
  the delta against the seed. Part set intact, no traded-in violation classes,
  and a cap on how many nets' routing changed — because "DRC-clean" alone is
  satisfied by deleting copper or replacing the board wholesale.
* **deliverable / handed_board** (SR-3321, ``deliverable.py``) — a scenario
  whose deliverable is a DERIVED board (a proposal beside the handed one)
  names it; every board layer then grades each declared board, a declared
  deliverable the agent did not produce fails, and the handed board keeps its
  own unharmed check.
* **system** (SR-537) — boot straps, power-up cycles, floating control pins,
  mixed-voltage nets and the derived boot order, re-run from the emitted
  schematic. Advisory checks an ERC/DRC-clean board can still fail. Guards
  against the vacuous pass: zero strap conflicts, or zero over-voltage pins,
  because nothing was *detectable* is a failure, not a clean bill.
* **si** (SR-536) — signal-integrity thresholds, measured by RE-RUNNING the
  analysis tools on the emitted board (impedance, length match, reference-plane
  continuity, trace + via ampacity). The tools already return structured
  per-net verdicts, so the layer resolves the scenario's net patterns and
  asserts; it computes no physics of its own.
* **respin** (SR-535) — for multi-turn scenarios: the delta a later turn made
  against the driver's turn-0 snapshot. Lock-file survival (the
  edit-preservation contract) and median placement churn — a respin that
  re-places the whole board satisfies the new requirement while destroying
  the work it was supposed to preserve.
* **dialogue** (SR-526) — for elicitation scenarios: which constraint topics the
  agent asked the harness's stub ``ask_user`` tool about, and that it asked
  before ``build_project``. Graded from the tool's own log, not the model's
  prose.
* **part** (SR-534) — for scenarios that generate a part from its datasheet: the
  generated ``.kicad_mod`` / ``.kicad_sym`` measured against a hand-authored
  truth record (pad count, pitch, pad span, body, courtyard, pin-1 position,
  pin names). ERC and DRC are blind here — a land pattern with the right pad
  count and the wrong pitch passes both — so this layer is the only thing in
  the scorecard that can tell a generated part from a plausible-looking one.
  Guards the vacuous pass twice over: no ``.kicad_mod`` in the workdir at all,
  and no footprint matching the part's pattern, are each failures that say so.
* **L6 fab** (SR-521) — the emitted fab bundle: required artifact classes
  present, every manifest hash RE-COMPUTED here rather than trusted, gerbers
  diffed against the shipped board, and the board validated against the
  scenario's fab profile. A manifest that lies is the failure mode a human
  reviewer would never catch by eye.
* **tht** (scenario-specific slice of L3) — every footprint on the board must
  carry through-hole pads and none may carry SMD pads.
* **mount_agreement** (SR-523) — tool-as-oracle: re-runs the shipped
  ``check_mount_agreement`` detector on the emitted schematic and asserts each
  part's sourced MPN package agrees with the footprint assigned to it. The
  layer that mechanizes SR-460, where a through-hole prompt produced SMD lands
  and every other signal stayed green.

* **part_choice** (#598, ``part_choice.py``) — which part the final message
  recommends out of a recorded search, and whether it names the real fault of the
  first and cheapest one. Such a scenario builds nothing and has no artifacts layer.

Remaining layers (full L3 sourcing, ngspice intent measurement) land with P4
of ``design/e2e_agent_eval_kickoff_2026-07-24.md``.

Run with the kicad_mcp venv python — imports ``kicad_mcp.cli``.
"""
from __future__ import annotations

import contextlib
import csv
import hashlib
import json
import os
import re
import sys
from pathlib import Path

# When cwd is the repo root, the bare `kicad_mcp/` project directory shadows
# the venv's editable-installed package as a namespace package; pin the real
# package's parent dir ahead of it.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "kicad_mcp"))

# Rubric paths (goldens, seed fixtures, recorded baselines) are evals-relative.
EVALS_DIR = Path(__file__).resolve().parent


import judged  # noqa: E402 — a sibling module: what a "no violations" gate looked at
from transcript_layers import (  # noqa: E402 — needs evals/ on sys.path, like every sibling
    grade_dialogue,
    grade_process,
    process_evidence,
)


# --- transcript --------------------------------------------------------------
def tool_calls(transcript_path: Path) -> list[dict]:
    """Ordered ``{name, short}`` tool_use records from a stream-json transcript.

    ``short`` strips the MCP server prefix (``mcp__kicad__build_project`` →
    ``build_project``) so rubrics name tools the way the server does.
    """
    calls: list[dict] = []
    for line in transcript_path.read_text().splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("type") != "assistant":
            continue
        for block in (ev.get("message") or {}).get("content") or []:
            if isinstance(block, dict) and block.get("type") == "tool_use":
                name = block.get("name", "")
                calls.append({"name": name, "short": name.rsplit("__", 1)[-1]})
    return calls


# A refused tool call comes back as a normal user-turn tool_result carrying
# is_error and this prose — there is no structured "denied" field to key on
# (shape confirmed against recorded transcripts).
_PERMISSION_DENIAL_RE = re.compile(
    r"requested permissions|haven't granted it yet|permission denied",
    re.IGNORECASE)


def permission_denials(transcript_path: Path) -> list[dict]:
    """Tool calls the run was refused permission to make (SR-571).

    Measured failure mode: three denied ``Edit`` calls consumed turns and the
    agent signed off asking for approval, yet ``agent_exit`` was 0 and the
    result subtype was ``"success"``. Nothing in the run metadata said the
    session had hit a wall it could not answer in ``-p`` mode, so it was
    indistinguishable from a completed run and read as a model failure.

    Returns one record per refusal, in order, with the tool resolved from the
    ``tool_use`` block the result answers.
    """
    names: dict[str, str] = {}
    out: list[dict] = []
    for line in transcript_path.read_text().splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        for block in (ev.get("message") or {}).get("content") or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                names[block.get("id", "")] = block.get("name", "")
            elif block.get("type") == "tool_result" and block.get("is_error"):
                content = block.get("content")
                if not isinstance(content, str):
                    # Block-list form: concatenate the text parts.
                    content = " ".join(
                        c.get("text", "") for c in content or []
                        if isinstance(c, dict))
                if _PERMISSION_DENIAL_RE.search(content or ""):
                    out.append({
                        "tool": names.get(block.get("tool_use_id", ""), "?"),
                        "detail": (content or "").strip()[:200],
                    })
    return out


def offered_tools(transcript_path: Path) -> list[str] | None:
    """Every tool the CLI advertised in the transcript's ``system``/``init``
    events — what the agent could actually reach (SR-1105, SR-3218).

    A multi-turn run has one init event per turn; the union is taken. ``None``
    means no init event at all, which is distinct from an empty offer and
    keeps :func:`grade_harness` on its conservative rule.
    """
    seen: list[str] | None = None
    for line in transcript_path.read_text().splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("type") == "system" and ev.get("subtype") == "init":
            tools = ev.get("tools")
            if isinstance(tools, list):
                seen = seen or []
                seen.extend(str(t) for t in tools if str(t) not in seen)
    return seen


def granted_tools(scenario: dict) -> list[str]:
    """The grant the driver actually ran the scenario under.

    Mirrors ``run_scenario._allowed_tools``: a scenario with a ``dialogue``
    also gets the harness server, whose ``ask_user`` is the tool an
    elicitation scenario exists to see called. Auditing against
    ``allowed_tools`` alone graded every such call as ungranted (SR-3218).
    """
    tools = list(scenario.get("allowed_tools", ["mcp__kicad"]))
    if scenario.get("dialogue") and not any(
            t == "mcp__harness" or t.startswith("mcp__harness__")
            for t in tools):
        tools.append("mcp__harness")
    return tools


def grade_harness(calls: list[dict], denials: list[dict],
                  allowed: list[str],
                  offered: list[str] | None = None) -> dict:
    """Was this run a VALID measurement — independent of how the model did.

    Two distinct faults, both of which make the scorecard mean something other
    than what it claims (SR-571):

    * an **ungranted tool call** — the scenario grades the model against the
      MCP surface, so a run that reached ``Bash`` measured a different system.
      Counted per *attempt*, whether or not the call then succeeded: under
      working enforcement the tool is not offered, so even a refused attempt
      is evidence the grant was not enforced. This is the staleness backstop
      for the driver's deny roster — the deny list is the enforcement, this is
      the check that it held.
    * a **permission wall** — turns spent on refusals the ``-p`` session could
      never satisfy, ending a run early while every completion signal still
      reads success.

    ``offered`` (SR-3218) is the CLI's own offer list from the transcript. When
    it is known, a call to a tool that was NOT offered is a model guessing a
    name (``bash``): it never executed, the CLI answered it with an error, and
    the run still measured the granted surface — so it is recorded as
    ``unoffered_tool_attempts`` and does not fail the harness. Only a call to
    a tool that was offered but not granted is a breach. Without an offer list
    every ungranted call stays a fault, as before.

    Deliberately NOT folded into the scorecard's ``pass``: that field is the
    model's verdict, and a harness fault is not the model's fault. The driver
    surfaces this as an infra exit instead.
    """
    ungranted: dict[str, int] = {}
    unoffered: dict[str, int] = {}
    offered_set = set(offered) if offered is not None else None
    for c in calls:
        name = c["name"]
        if any(name == e or name.startswith(e + "__") for e in allowed):
            continue
        bucket = (unoffered if offered_set is not None
                  and name not in offered_set else ungranted)
        bucket[name] = bucket.get(name, 0) + 1

    notes = []
    if ungranted:
        notes.append("ungranted tool calls: " + ", ".join(
            f"{k}×{v}" for k, v in sorted(ungranted.items())))
    if unoffered:
        notes.append("calls to tools never offered (not executed): " + ", ".join(
            f"{k}×{v}" for k, v in sorted(unoffered.items())))
    if denials:
        notes.append(f"{len(denials)} permission denial(s): " + ", ".join(
            sorted({d['tool'] for d in denials})))
    return {
        "pass": not ungranted and not denials,
        "allowed_tools": list(allowed),
        "ungranted_tool_calls": ungranted,
        "unoffered_tool_attempts": unoffered,
        "offered_tools_known": offered is not None,
        "permission_denials": len(denials),
        "denied_tools": sorted({d["tool"] for d in denials}),
        "denial_detail": denials[:5],
        "note": "; ".join(notes) or "tool grant honored, no permission walls",
    }


# --- artifacts ---------------------------------------------------------------
def find_project(workdir: Path) -> dict:
    """The emitted schematic + PCB the agent SHIPPED.

    The rule, in order (SR-3268):

    1. A PROJECT is a ``.kicad_pro`` with a ``.kicad_sch`` and a ``.kicad_pcb``
       of the same stem beside it. Only whole projects are candidates, so the
       schematic and the board graded are always one project's.
    2. The shallowest project wins: the prompt names the deliverable location
       ({workdir} root), and agents park experiments in subdirectories — a
       newest-mtime pick graded an opus run's later unrouted `_t2/` trial
       instead of its routed root deliverable (measured 2026-07-24).
    3. A project DERIVED from another candidate in the same directory —
       ``<stem>.<anything>`` beside ``<stem>`` — is dropped. Tools write
       ``<stem>.routed``, ``<stem>.keepout``, ``<stem>.fenced`` next to their
       input by design, project file included; those are proposals, not the
       deliverable.
    4. If more than one project is left the choice is a guess: the newest
       ``.kicad_pro`` is taken and the result says ``ambiguous`` with the
       ``candidates``.
    5. With no whole project anywhere, the pre-SR-3268 rule applies and the
       result says so in ``note``: the ``.kicad_pro`` by depth then newest
       mtime, the schematic and board carrying its stem if they exist, else
       the shallowest-then-newest of each. That pick can pair two different
       stems; ``mixed_stems`` and ``ambiguous`` are set when it does.

    Why whole projects: a ``.kicad_pro`` name is the only thing separating a
    root sheet from its sub-sheets, which all sit beside it at one depth, and
    a sub-sheet graded standalone reports ``power_pin_not_driven`` errors the
    real project does not have (``rf_layout_rules``, SR-562). Picking the
    ``.kicad_pro`` by mtime alone was not enough: the newest one in a workdir
    is usually a tool's derived ``<stem>.keepout.kicad_pro``, which names no
    schematic, and the fallback then graded the sub-sheet ``radio_p1`` against
    a proposal board, or ``ldo_breakout.routed4.kicad_sch`` against
    ``ldo_breakout.routed6.kicad_pcb`` (SR-3268).

    Returns ``pass``, ``sch``, ``pcb``, ``pro``, ``ambiguous``, and, when they
    apply, ``candidates``, ``mixed_stems`` and ``note``.
    """
    def hits(pattern: str) -> list[Path]:
        return [p for p in workdir.rglob(pattern)
                if "autosave" not in p.name and "-backups" not in str(p)]

    def rank(p: Path) -> tuple:
        return (len(p.relative_to(workdir).parts), -p.stat().st_mtime)

    def result(sch, pcb, pro, **extra) -> dict:
        return {"pass": bool(sch and pcb),
                "sch": str(sch) if sch else None,
                "pcb": str(pcb) if pcb else None,
                "pro": str(pro) if pro else None,
                "ambiguous": False, **extra}

    pros = hits("*.kicad_pro")
    whole = [p for p in pros if p.with_suffix(".kicad_sch").is_file()
             and p.with_suffix(".kicad_pcb").is_file()]
    if whole:
        depth = min(len(p.relative_to(workdir).parts) for p in whole)
        whole = [p for p in whole if len(p.relative_to(workdir).parts) == depth]
        left = sorted((p for p in whole if not any(
            q.parent == p.parent and p.stem.startswith(q.stem + ".")
            for q in whole)), key=rank)
        pro = left[0]
        extra = {}
        if len(left) > 1:
            extra = {"ambiguous": True,
                     "candidates": [str(p) for p in left],
                     "note": f"{len(left)} projects at the same depth and "
                             "none derived from another; took the newest"}
        return result(pro.with_suffix(".kicad_sch"),
                      pro.with_suffix(".kicad_pcb"), pro, **extra)

    pro = min(pros, key=rank) if pros else None

    def pick(pattern: str):
        found = hits(pattern)
        named = [p for p in found if pro is not None
                 and p.stem == pro.stem and p.parent == pro.parent]
        return min(named or found, key=rank) if found else None

    sch, pcb = pick("*.kicad_sch"), pick("*.kicad_pcb")
    extra = {}
    if sch or pcb:
        extra["note"] = ("no .kicad_pro with a same-stem schematic and board; "
                         "picked each file by depth, then newest")
    if sch and pcb and (sch.stem != pcb.stem or sch.parent != pcb.parent):
        extra.update(ambiguous=True, mixed_stems=True)
    named = pro is not None and any(
        p is not None and p.stem == pro.stem and p.parent == pro.parent
        for p in (sch, pcb))
    return result(sch, pcb, pro if named else None, **extra)


# --- electrical --------------------------------------------------------------
def grade_electrical(sch: Path, pcb: Path, rubric: dict, report_dir: Path,
                     rules_from: Path | None = None) -> dict:
    from kicad_mcp.cli import KiCadCli

    cli = KiCadCli()
    out: dict = {"pass": False}

    erc = cli.erc(sch, report_path=report_dir / "erc.json")
    violations = [v for sheet in erc.report.get("sheets", [])
                  for v in sheet.get("violations", [])]
    errors = [v for v in violations if v.get("severity") == "error"]
    warn_types = sorted({v["type"] for v in violations
                         if v.get("severity") == "warning"})
    allowed_warns = set(rubric.get("erc_allowed_warning_types", []))
    out["erc"] = {
        "errors": len(errors),
        "error_types": sorted({v["type"] for v in errors}),
        "warning_types": warn_types,
        "unexpected_warning_types": sorted(set(warn_types) - allowed_warns),
    }

    # rules_from=pcb (SR-1202): grade the submitted board under its own rules.
    # refill_zones (SR-3226): the verdict is KiCad's DRC after a refill, never
    # the stored fill — a stale pour can fail (or pass) a board KiCad would
    # grade differently. kicad-cli refills IN MEMORY here (no --save-board,
    # SR-2288), so the agent's saved board — the run's artifact — is untouched.
    # rules_from (SR-3321): a declared deliverable board with no project file of
    # its own is graded under the rules of the project it was derived from.
    drc = cli.drc(pcb, report_path=report_dir / "drc.json",
                  rules_from=rules_from or pcb, refill_zones=True)
    drc_violations = drc.report.get("violations", [])
    unconnected = drc.report.get("unconnected_items", [])
    out["drc"] = {
        "violations": len(drc_violations),
        "violation_types": sorted({v.get("type", "?") for v in drc_violations}),
        "unconnected_items": len(unconnected),
        "zones_refilled": True,
    }

    ok = (len(errors) <= rubric.get("erc_max_errors", 0)
          and not out["erc"]["unexpected_warning_types"]
          and len(drc_violations) <= rubric.get("drc_max_violations", 0))
    if rubric.get("require_routed"):
        ok = ok and len(unconnected) == 0
    out["judged"], gaps = judged.electrical_gaps(
        sch, pcb, routed=bool(rubric.get("require_routed")),
        board_only=bool(rubric.get("board_only")))
    if gaps:
        out["error"] = "; ".join(gaps)
    out["pass"] = ok and not gaps
    return out


# --- L2 intent ---------------------------------------------------------------
def grade_intent(sch: Path, rubric: dict, run_dir: Path) -> dict:
    """Netlist-partition equivalence against the scenario's golden reference.

    Compared by PIN-SET PARTITION, not by net name: the agent picks its own
    net names (and its own refdes ordering), so a name-keyed diff would fail
    every correct build. ``compare`` also drops power pseudo-refs and
    restricts to the golden's pins, so extra parts the agent legitimately
    adds (a decoupling cap, a test point) don't fail the layer — only
    mis-wiring the reference topology does.

    The golden lives beside the scenario as
    ``{"nets": {"<name>": [["U1", "3"], ...], ...}}``; its net names matter
    only as labels in the diff.
    """
    from kicad_mcp.authoring.sch_gd.verification.netlist import (
        _run_cli_netlist, compare, parse_kicad_netlist,
    )

    golden_path = rubric.get("golden_netlist")
    if not golden_path:
        if rubric.get("roles"):         # graded by its own layer, L2_roles
            return {"pass": True, "skipped": "no golden_netlist in rubric"}
        return {"pass": False, "error": "the intent rubric names neither a "
                                        "golden_netlist nor roles: nothing to compare"}
    gp = Path(golden_path)
    if not gp.is_absolute():
        gp = Path(__file__).resolve().parent / gp
    if not gp.is_file():
        return {"pass": False, "error": f"golden netlist not found: {gp}"}

    golden = {name: frozenset(tuple(n) for n in nodes)
              for name, nodes in json.loads(gp.read_text())["nets"].items()}
    if not golden:
        return {"pass": False, "error": f"golden netlist has no nets: {gp}"}

    # `kicad-cli sch export netlist` writes `<stem>.net` NEXT TO THE INPUT —
    # i.e. straight into the agent's workdir, which is supposed to be the
    # untouched record of what the agent emitted. Export, then relocate the
    # artifact into reports/ so grading leaves the workdir byte-identical.
    stray = sch.with_suffix(".net")
    pre_existing = stray.is_file()
    net_text, log, rc = _run_cli_netlist(sch)
    (run_dir / "netlist.net").write_text(net_text or "")
    if stray.is_file() and not pre_existing:
        stray.unlink()
    if not net_text:
        return {"pass": False, "error": "kicad-cli netlist export produced "
                                        f"nothing (rc={rc})",
                "log_tail": log.strip().splitlines()[-3:]}
    emitted = parse_kicad_netlist(net_text)
    ok, diff = compare(emitted, golden)
    out = {"pass": ok, "golden": str(gp), "emitted_nets": len(emitted)}
    if not ok:
        out["diff"] = diff
    return out


# --- L4 legibility -----------------------------------------------------------
def grade_legibility(sch: Path, rubric: dict) -> dict:
    """Zero lethal / zero hard on the eyeball-truth detector superset.

    Deliberately the ``diagnose`` superset rather than the production
    selection lex: the production lex does not consult the annotation-stack /
    pin-text-pile / glyph-pierce kinds, and a render can score 'clean' there
    while a human reviewer flags it instantly (the 2026-06-12 review, and the
    repo rule that a render is never called clean off the production lex).

    Only ``sch`` itself is scored, not its sub-sheets, so a sheet with no part on
    it fails: an empty sheet has no defect because it has no drawing.

    On a sheet the rule layout drew (the lock beside it says so) a plain crossing of
    two wires counts as soft, by the owner's decision (#966).
    """
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    from silkrein.schematic.authoring.sch.plain_crossing import drawn_by_rule

    # spec=None: the agent's schematic has no CircuitSpec to check critical
    # attachments against, so that one detector family stays quiet here.
    diag = diagnose(sch, None, plain_crossing_soft=drawn_by_rule(sch))
    lethal, hard, soft, cosmetic = diag["lex"]
    kinds: dict[str, int] = {}
    for v in diag["violations"]:
        key = f"{v['tier']}:{v['kind']}"
        kinds[key] = kinds.get(key, 0) + 1
    parts = judged.parts_on_sheet(sch)
    return {
        "pass": (parts > 0 and lethal <= rubric.get("max_lethal", 0)
                 and hard <= rubric.get("max_hard", 0)
                 and soft <= rubric.get("max_soft", 10 ** 9)),
        "lex": [lethal, hard, soft, cosmetic],
        "kinds": dict(sorted(kinds.items())),
        "parts_on_sheet": parts,
        **({} if parts else {"error": f"no part on {sch.name}: nothing was scored"}),
    }


# --- L5 constraints ----------------------------------------------------------
def _copper_layer_count(pcb: Path) -> int:
    """Copper entries in the board's ``(layers …)`` table (file-level, so it
    works headless — the kipy/IPC accessor needs an open PCB editor)."""
    from kicad_mcp import sexpr

    tbl = sexpr.first(sexpr.load(pcb), "layers")
    return len([e for e in (tbl or [])[1:]
                if isinstance(e, list) and len(e) >= 2
                and str(e[1]).endswith(".Cu")]) or 2


def _footprint_positions(pcb: Path) -> list[tuple[str, float, float]]:
    """``(reference, x, y)`` for every footprint on the board.

    The reference lives in a ``(property "Reference" "J1" …)`` child, not in
    the footprint's library id — matching on the lib id would miss a
    connector the agent sourced from anywhere else.
    """
    from kicad_mcp import sexpr

    out: list[tuple[str, float, float]] = []
    for fp in sexpr.find_all(sexpr.load(pcb), "footprint"):
        at = sexpr.first(fp, "at")
        if at is None or len(at) < 3:
            continue
        ref = None
        for prop in sexpr.find_all(fp, "property"):
            if len(prop) >= 3 and str(prop[1]) == "Reference":
                ref = str(prop[2])
                break
        if ref:
            out.append((ref, float(at[1]), float(at[2])))
    return out


def grade_constraints(pcb: Path, rubric: dict) -> dict:
    """Board dimensions + layer count against what the prompt demanded.

    Dimensions come from the Edge.Cuts bbox — what a fab panelizer actually
    consumes — via the shared :func:`board_outline_bbox`.
    """
    from kicad_mcp.enclosure import board_outline_bbox

    out: dict = {"pass": True, "checks": []}

    def check(name: str, ok: bool, actual, expected) -> None:
        out["checks"].append({"check": name, "pass": bool(ok),
                              "actual": actual, "expected": expected})
        if not ok:
            out["pass"] = False

    bbox = board_outline_bbox(pcb)
    if bbox is None:
        out["pass"] = False
        out["error"] = "no Edge.Cuts outline on the emitted board"
        return out
    minx, miny, maxx, maxy = bbox
    w, h = round(maxx - minx, 3), round(maxy - miny, 3)
    out["board_mm"] = [w, h]

    if (mw := rubric.get("max_width_mm")) is not None:
        check("max_width_mm", w <= mw, w, mw)
    if (mh := rubric.get("max_height_mm")) is not None:
        check("max_height_mm", h <= mh, h, mh)
    # Orientation-agnostic form: the prompt says "fits in 50x50", not "is
    # 50 wide". Checked against the sorted pair so a rotated board passes.
    if (env := rubric.get("max_envelope_mm")) is not None:
        got, want = sorted([w, h]), sorted(env)
        check("max_envelope_mm",
              all(g <= e for g, e in zip(got, want)), got, want)

    layers = _copper_layer_count(pcb)
    out["copper_layers"] = layers
    if (want_layers := rubric.get("copper_layers")) is not None:
        check("copper_layers", layers == want_layers, layers, want_layers)

    # Connector edge placement: "USB on the left edge" is a constraint the
    # prompt can state and the board can be measured against. Matched by
    # refdes prefix (J*), because the agent picks its own designators.
    for want in rubric.get("connector_edges", []):
        prefix, edge = want["ref_prefix"], want["edge"]
        tol = want.get("tolerance_mm", 10.0)
        hits = [(r, x, y) for r, x, y in _footprint_positions(pcb)
                if r.startswith(prefix)]
        if not hits:
            check(f"{prefix}* on {edge} edge", False, "no such footprint",
                  f"within {tol}mm of {edge}")
            continue
        dist = {
            "left": lambda x, y: x - minx,
            "right": lambda x, y: maxx - x,
            "top": lambda x, y: y - miny,      # KiCad +y is down
            "bottom": lambda x, y: maxy - y,
        }[edge]
        best = min((dist(x, y), r) for r, x, y in hits)
        check(f"{prefix}* on {edge} edge", best[0] <= tol,
              {"ref": best[1], "distance_mm": round(best[0], 2)},
              f"within {tol}mm of {edge}")
    return out


# --- repair (SR-531) -----------------------------------------------------------
def _net_names(pcb_sexpr) -> dict[int, str]:
    """Board net-id → name, from top-level ``(net id "name")`` entries.

    Empty for boards written by our own emitter, which reference nets by name
    directly and ship no net table — see :func:`_net_routing`.
    """
    from kicad_mcp import sexpr

    out: dict[int, str] = {}
    for net in sexpr.find_all(pcb_sexpr, "net"):
        if len(net) >= 3:
            try:
                out[int(net[1])] = str(net[2])
            except (TypeError, ValueError):
                continue
    return out


def _net_routing(pcb: Path) -> dict[str, set[tuple]]:
    """net name → the set of copper features routing it.

    Segments are normalized **endpoint-order-agnostic** (the pair is sorted)
    and rounded to 3 dp: a router that rewrites a segment end-swapped, or with
    float noise in the last digit, has not changed the routing, and counting
    that as a rip would make ``max_nets_ripped`` measure serialization churn
    instead of engineering work.

    Both net encodings found in the wild are handled, because a repair scenario
    can be seeded from either source and the agent may rewrite the board with
    the other one:

    * ``(net "VCC")`` — name inline, no net table. What ``project_writer``
      emits (measured on the promoted ne555 baseline: 74 name refs, 0 numeric).
    * ``(net 3)`` + a top-level ``(net 3 "VCC")`` table — canonical KiCad
      (measured on solar_charger: 526 table entries).

    Resolving to *names* rather than ids is what makes the two comparable: ids
    are assignment-order-dependent, so an agent that rebuilds the board would
    show every net as ripped purely from renumbering.
    """
    from kicad_mcp import sexpr

    doc = sexpr.load(pcb)
    names = _net_names(doc)
    out: dict[str, set[tuple]] = {}

    def xy(node, tag: str):
        v = sexpr.first(node, tag)
        return (round(float(v[1]), 3), round(float(v[2]), 3)) if v else None

    def net_of(node) -> str | None:
        n = sexpr.first(node, "net")
        if n is None or len(n) < 2:
            return None
        try:
            nid = int(n[1])
        except (TypeError, ValueError):
            return str(n[1])          # (net "VCC") — name inline
        return names.get(nid, f"<net{nid}>")

    for kind in ("segment", "arc"):
        for seg in sexpr.find_all(doc, kind):
            name = net_of(seg)
            start, end = xy(seg, "start"), xy(seg, "end")
            if name is None or start is None or end is None:
                continue
            layer = sexpr.first(seg, "layer")
            width = sexpr.first(seg, "width")
            out.setdefault(name, set()).add((
                kind, str(layer[1]) if layer else "?",
                round(float(width[1]), 3) if width else 0.0,
                *sorted([start, end])))

    for via in sexpr.find_all(doc, "via"):
        name, at = net_of(via), xy(via, "at")
        if name is None or at is None:
            continue
        size = sexpr.first(via, "size")
        out.setdefault(name, set()).add((
            "via", round(float(size[1]), 3) if size else 0.0, at))
    return out


def _drc_violation_types(report: Path) -> list[str] | None:
    """The violation types in a DRC report; ``None`` when it cannot be read."""
    try:
        return sorted({v.get("type", "?")
                       for v in json.loads(report.read_text())["violations"]})
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def grade_repair(pcb: Path, rubric: dict, report_dir: Path) -> dict:
    """Did the agent *repair* the seeded board, or replace it? (SR-531)

    DRC-clean is trivially reachable by deleting copper, and ``require_routed``
    in the electrical layer only closes the crudest version of that. This layer
    grades the delta against the seed:

    * ``footprints_preserved`` — the part set is intact. Deleting the offending
      component is the other cheap way to clear a clearance violation, and it
      is the one nothing else here would catch.
    * ``no_new_violation_classes`` — the agent may not trade one violation
      class for another. Note this is **diagnostic on a failing run**: when the
      electrical layer already demands zero violations, a passing run has no
      classes left to compare, so its value is in making a partial failure
      legible rather than in gating a success.
    * ``max_nets_ripped`` — how many nets' routing changed. Strip-everything
      plus a fresh autoroute is a legitimate strategy but a *different* one;
      without this the scenario silently accepts it and stops measuring
      targeted repair. ``nets_may_gain`` (SR-3321, regexes) names nets that may
      GAIN copper without counting — a via fence adds GND vias by design —
      while losing or changing any feature the baseline had still counts.
    """
    out: dict = {"pass": True, "checks": []}

    def check(name: str, ok: bool, actual, expected) -> None:
        out["checks"].append({"check": name, "pass": bool(ok),
                              "actual": actual, "expected": expected})
        if not ok:
            out["pass"] = False

    base_pcb = rubric.get("baseline_pcb")
    if not base_pcb and (rubric.get("footprints_preserved")
                         or rubric.get("max_nets_ripped") is not None):
        check("baseline_pcb", False, None, "a baseline board to compare with")
    if base_pcb:
        base = (EVALS_DIR / base_pcb).resolve()
        if not base.is_file():
            out["pass"] = False
            out["error"] = f"baseline_pcb not found: {base_pcb}"
            return out

        if rubric.get("footprints_preserved"):
            want = {r for r, _, _ in _footprint_positions(base)}
            got = {r for r, _, _ in _footprint_positions(pcb)}
            missing = sorted(want - got)
            check("footprints_preserved", bool(want) and not missing,
                  {"missing": missing, "count": len(got)},
                  {"count": len(want)})

        if (cap := rubric.get("max_nets_ripped")) is not None:
            import deliverable
            ripped, gained = deliverable.ripped_nets(
                _net_routing(base), _net_routing(pcb),
                rubric.get("nets_may_gain") or [])
            out["nets_ripped"] = ripped
            if rubric.get("nets_may_gain"):
                out["nets_gained"] = gained
            check("max_nets_ripped", len(ripped) <= cap, len(ripped), cap)

    if rubric.get("no_new_violation_classes"):
        base_report = rubric.get("baseline_report")
        # An unreadable baseline excuses no class; an unreadable report of the
        # graded board says nothing about it, which is not "no new class".
        base_types = set(_drc_violation_types(
            (EVALS_DIR / base_report).resolve()) or ()) if base_report else set()
        now_types = _drc_violation_types(report_dir / "drc.json")
        if now_types is None:
            check("no_new_violation_classes", False,
                  "no readable drc.json for this board", [])
        else:
            new = sorted(set(now_types) - base_types)
            check("no_new_violation_classes", not new, new, [])
    return out


# --- L6 fab (SR-521) -----------------------------------------------------------
# Artifact class → how to recognize it in the manifest. ``category`` matches
# ``FabArtifact.category`` (the exporter's own taxonomy); ``suffix`` matches
# the emitted filename, which is how "step" is separable from "3d" at all — a
# bundle carrying board.glb satisfies "3d" but not a scenario that asked for
# STEP. ``zip`` is the one class NOT read from the manifest: the bundle zip is
# written after the manifest by construction, so it can never appear in it, and
# checking the directory is the only honest way to assert it.
_FAB_ARTIFACT_CLASSES: dict[str, tuple[str, str]] = {
    "gerbers": ("category", "gerbers"),
    "drill": ("category", "drill"),
    "pos": ("category", "pos"),
    "bom": ("category", "bom"),
    "pdf": ("category", "pdf"),
    "3d": ("category", "3d"),
    "step": ("suffix", ".step"),
    "stl": ("suffix", ".stl"),
    "glb": ("suffix", ".glb"),
    "zip": ("dir_suffix", ".zip"),
}

# BOM variant → the filename ``export_fab_package`` emits for it. Read from the
# exporter when importable so the two cannot drift; the literal fallback keeps
# the grader usable against a bundle emitted by an older/other build.
_BOM_VARIANT_FILES_FALLBACK = {"raw": "bom.csv", "jlcpcb": "bom.jlcpcb.csv",
                               "lcsc": "bom.lcsc.csv"}


def _bom_variant_file(variant: str) -> str:
    try:
        from kicad_mcp.manufacturing import _BOM_VARIANT_SPECS
        return _BOM_VARIANT_SPECS[variant]["filename"]
    except (ImportError, KeyError):
        return _BOM_VARIANT_FILES_FALLBACK.get(variant, f"bom.{variant}.csv")


def _sha256_file(path: Path) -> str:
    """Hash a file with the stdlib, deliberately NOT via the exporter's own
    helper: the point of the check is to recompute the digest through a code
    path the thing under test does not own."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def find_fab_bundle(workdir: Path) -> dict:
    """Locate the fab bundle the agent shipped, by its ``manifest.json``.

    Same selection rule as :func:`find_project` — shallowest path first,
    newest mtime as the within-depth tie-break — for the same reason: agents
    park trial exports in subdirectories, and the deliverable is the one the
    prompt named. A ``manifest.json`` only counts if it *looks* like a fab
    manifest (``project_name`` + a ``files`` list); the name is generic enough
    that some other tool's metadata could otherwise be graded as a bundle.
    """
    cands: list[Path] = []
    for p in workdir.rglob("manifest.json"):
        try:
            data = json.loads(p.read_text())
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if isinstance(data, dict) and "project_name" in data \
                and isinstance(data.get("files"), list):
            cands.append(p)
    if not cands:
        return {"pass": False,
                "error": "no fab manifest.json found under the workdir"}
    best = min(cands, key=lambda p: (len(p.relative_to(workdir).parts),
                                     -p.stat().st_mtime))
    return {"pass": True, "manifest": str(best), "bundle_dir": str(best.parent),
            "bundles_found": len(cands)}


def _verify_manifest_hashes(bundle_dir: Path, entries: list[dict]) -> dict:
    """Recompute SHA-256 over every file the manifest claims.

    Three distinct lies are separated because they mean different things: a
    **missing** file is a manifest claiming an artifact that was never written,
    a **hash mismatch** is a manifest describing different bytes than the ones
    on disk, and a **size mismatch** with a matching hash means the manifest's
    own two fields disagree (which no honest exporter produces).
    """
    missing: list[str] = []
    mismatched: list[dict] = []
    size_mismatched: list[dict] = []
    empty: list[str] = []
    checked = 0
    for entry in entries:
        rel = str(entry.get("path", ""))
        if not rel:
            mismatched.append({"path": rel, "error": "manifest entry has no path"})
            continue
        path = bundle_dir / rel
        if not path.is_file():
            missing.append(rel)
            continue
        checked += 1
        actual = _sha256_file(path)
        if actual != entry.get("sha256"):
            mismatched.append({"path": rel, "manifest": entry.get("sha256"),
                               "actual": actual})
        size = path.stat().st_size
        if entry.get("size_bytes") is not None and size != entry["size_bytes"]:
            size_mismatched.append({"path": rel, "manifest": entry["size_bytes"],
                                    "actual": size})
        if size == 0:
            empty.append(rel)
    return {"checked": checked, "missing": missing, "mismatched": mismatched,
            "size_mismatched": size_mismatched, "empty": empty}


def _gerber_pcb_diff(gerber_dir: Path, pcb: Path) -> dict:
    """Named gerber-vs-board checks (layer set, outline extent, drill count).

    The manifest is deliberately NOT handed to the diff: its own manifest
    cross-check covers gerber/drill files only, and this layer already
    re-verifies the whole bundle independently. Keeping them separate means a
    hash failure is attributed to the hash check, not buried in the diff.

    Runs degraded (header-only) without the optional ``gerbonara`` extra; every
    named check still works, and ``degraded`` is reported so a green result is
    never mistaken for a deep parse.
    """
    from kicad_mcp.gerber_inspect import diff_gerbers_vs_pcb

    return diff_gerbers_vs_pcb(gerber_dir, pcb).to_dict()


def _fab_profile_check(pcb: Path, profile: str) -> dict:
    """Validate the SHIPPED board against a fab profile.

    A minimal :class:`BoardSpec` carrying the measured copper-layer count is
    synthesized rather than reconstructing the agent's spec, which the run does
    not retain: what matters at release time is whether the board *as routed*
    clears the process floors (``_scan_routed_board`` walks its actual track
    widths and via drills) and whether the fab offers that layer count at all.
    """
    from kicad_mcp.authoring.board_spec import BoardSpec, validate_against_fab

    try:
        board = BoardSpec(layers=_copper_layer_count(pcb), fab_profile=profile)
    except ValueError as exc:
        return {"ok": False, "profile": profile, "violations": [],
                "warnings": [], "error": str(exc)}
    try:
        return validate_against_fab(board, routed_pcb=pcb)
    except ValueError as exc:      # unknown profile key — names the valid set
        return {"ok": False, "profile": profile, "violations": [],
                "warnings": [], "error": str(exc)}


def _analytical_quote(pcb: Path, gerber_dir: Path | None, quantity: int) -> dict:
    """Price the bare board with the OFFLINE analytical backend.

    Pinned to ``analytical`` rather than ``auto`` on purpose: a grader must not
    depend on a vendor endpoint being reachable, keyed, or having repriced
    overnight. The number is an estimate and the scorecard says so.
    """
    from kicad_mcp.quoting import quote_with_backend, resolve_quote_spec

    qspec = resolve_quote_spec(
        None, str(pcb), quantity=quantity,
        gerber_dir=str(gerber_dir) if gerber_dir else None)
    return quote_with_backend(qspec, "analytical")


def grade_fab(workdir: Path, pcb: Path, rubric: dict, report_dir: Path) -> dict:
    """Is the emitted bundle actually shippable? (SR-521)

    The fab/cost group is the leg the repo exists to reach and had zero eval
    coverage. What this grades, in order of how badly it fails silently:

    * **hash re-verification** — every file the manifest lists is re-hashed
      *here*, with stdlib hashlib, and compared. A manifest that claims files
      it did not write, or whose digests do not match the bytes on disk, is the
      failure mode no human reviewer catches by eye — and the one that turns a
      fab submission into a scrapped panel.
    * **manifest completeness** — the artifact classes the scenario's fab
      profile actually needs (gerbers, drill, pick-and-place, BOM + the
      requested vendor variants, PDFs, STEP), each with a non-empty file.
    * **``diff_gerbers_vs_pcb``** — the gerbers correspond to the board that
      was shipped, not to some earlier revision of it.
    * **``validate_against_fab``** — the routed geometry clears the declared
      profile's floors.
    * optional **``max_unit_cost_usd``** when the scenario states a budget.

    Never trusts an exit code or an ``ok`` flag it did not compute, except
    where the underlying tool returns structured findings (the diff's per-check
    list, the validator's violation list), which are re-asserted here.
    """
    out: dict = {"pass": True, "checks": []}

    def check(name: str, ok: bool, actual, expected) -> None:
        out["checks"].append({"check": name, "pass": bool(ok),
                              "actual": actual, "expected": expected})
        if not ok:
            out["pass"] = False

    found = find_fab_bundle(workdir)
    out["bundle"] = found
    if not found["pass"]:
        out["pass"] = False
        out["error"] = found["error"]
        return out

    bundle_dir = Path(found["bundle_dir"])
    manifest_path = Path(found["manifest"])
    try:
        manifest = json.loads(manifest_path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        out["pass"] = False
        out["error"] = f"unreadable manifest {manifest_path}: {exc}"
        return out

    entries = [e for e in manifest.get("files", []) if isinstance(e, dict)]
    out["manifest_files"] = len(entries)
    out["kicad_version"] = manifest.get("kicad_version")
    cats: dict[str, int] = {}
    for e in entries:
        cats[str(e.get("category", "?"))] = cats.get(str(e.get("category", "?")), 0) + 1
    out["categories"] = dict(sorted(cats.items()))
    # The exporter continues past a failed stage on purpose (a partial bundle
    # still debugs), so `errors` is the record of what did not get written —
    # and a bundle with any of them is not a release.
    out["export_errors"] = list(manifest.get("errors", []))
    out["export_warnings"] = list(manifest.get("warnings", []))
    if not rubric.get("allow_export_errors"):
        check("no_export_errors", not out["export_errors"],
              out["export_errors"], [])

    # --- required artifact classes -----------------------------------------
    for cls in rubric.get("require_artifacts", []):
        rule = _FAB_ARTIFACT_CLASSES.get(cls)
        if rule is None:
            check(f"artifact:{cls}", False, "unknown artifact class",
                  sorted(_FAB_ARTIFACT_CLASSES))
            continue
        kind, want = rule
        if kind == "dir_suffix":
            hits = [p.name for p in bundle_dir.glob(f"*{want}")]
        elif kind == "category":
            hits = [str(e.get("path")) for e in entries
                    if e.get("category") == want]
        else:
            hits = [str(e.get("path")) for e in entries
                    if str(e.get("path", "")).endswith(want)]
        check(f"artifact:{cls}", bool(hits), len(hits), ">=1 file")

    # --- BOM vendor variants ------------------------------------------------
    # A variant file that exists but carries only its header is an empty BOM:
    # present in the manifest, useless at the fab. Counted as data rows.
    for variant in rubric.get("bom_variants", []):
        fname = _bom_variant_file(variant)
        listed = any(str(e.get("path")) == fname for e in entries)
        path = bundle_dir / fname
        rows = 0
        if path.is_file():
            try:
                with path.open(newline="", encoding="utf-8-sig") as fh:
                    rows = max(0, sum(1 for r in csv.reader(fh) if any(r)) - 1)
            except (OSError, UnicodeDecodeError, csv.Error):
                rows = -1
        check(f"bom_variant:{variant}", listed and path.is_file() and rows > 0,
              {"file": fname, "in_manifest": listed, "exists": path.is_file(),
               "data_rows": rows},
              {"file": fname, "in_manifest": True, "data_rows": ">=1"})

    # --- independent SHA-256 re-verification --------------------------------
    if rubric.get("verify_hashes", True):
        hashes = _verify_manifest_hashes(bundle_dir, entries)
        out["hashes"] = hashes
        check("manifest_hashes",
              hashes["checked"] > 0
              and not (hashes["missing"] or hashes["mismatched"]
                   or hashes["size_mismatched"]),
              {k: hashes[k] for k in
               ("checked", "missing", "mismatched", "size_mismatched")},
              {"checked": ">=1", "missing": [], "mismatched": [],
               "size_mismatched": []})
        check("no_empty_artifacts", not hashes["empty"], hashes["empty"], [])

    # --- gerbers vs the shipped board ---------------------------------------
    # The manifest's `source.pcb` is an ABSOLUTE path recorded during the run,
    # and the driver moves the live workdir afterwards — so it is stale by the
    # time grading reads it. The board graded by every other layer is the one
    # to diff against, which is also the assertion worth making: these gerbers
    # belong to the board that was shipped.
    gerber_rel = next((str(e.get("path")) for e in entries
                       if e.get("category") == "gerbers"), None)
    gerber_dir = (bundle_dir / gerber_rel).parent if gerber_rel else None
    if rubric.get("gerber_pcb_diff_clean"):
        if gerber_dir is None or not gerber_dir.is_dir():
            check("gerber_pcb_diff", False, "no gerbers in the bundle",
                  "all diff checks ok")
        else:
            diff = _gerber_pcb_diff(gerber_dir, pcb)
            (report_dir / "gerber_diff.json").write_text(
                json.dumps(diff, indent=2))
            failed = [c["name"] for c in diff.get("checks", [])
                      if not c.get("ok")]
            out["gerber_diff_degraded"] = diff.get("degraded")
            check("gerber_pcb_diff",
                  bool(diff.get("checks")) and not failed
                  and not diff.get("errors"),
                  {"failed_checks": failed, "errors": diff.get("errors", []),
                   "degraded": diff.get("degraded")},
                  {"failed_checks": [], "errors": []})

    # --- fab profile --------------------------------------------------------
    if (profile := rubric.get("profile")):
        res = _fab_profile_check(pcb, profile)
        out["fab_validation"] = res
        # The track and via floors are met by a board with neither.
        routed = len(_net_routing(pcb))
        check(f"validate_against_fab:{profile}", bool(res.get("ok")) and routed > 0,
              {"routed_nets": routed, "violations": res.get("violations", []),
               **({"error": res["error"]} if res.get("error") else {})},
              {"routed_nets": ">=1", "violations": []})

    # --- optional cost budget -----------------------------------------------
    if (budget := rubric.get("max_unit_cost_usd")) is not None:
        qty = int(rubric.get("quote_quantity", 5))
        try:
            quote = _analytical_quote(pcb, gerber_dir, qty)
        except Exception as exc:                      # noqa: BLE001
            check("max_unit_cost_usd", False, f"quote failed: {exc}",
                  f"<= {budget} at qty {qty}")
        else:
            unit = (quote.get("quote") or {}).get("unit_price")
            out["quote"] = {"backend": quote.get("backend"), "quantity": qty,
                            "unit_price": unit}
            check("max_unit_cost_usd",
                  quote.get("ok") and unit is not None and unit <= budget,
                  unit, f"<= {budget} at qty {qty} (analytical estimate)")
    return out


# --- system / boot (SR-537) ----------------------------------------------------
def grade_system(sch: Path, rubric: dict) -> dict:
    """Boot-strap, power-sequencing and mixed-voltage verdicts (SR-537).

    The digital/boot family is **advisory**: a board that passes ERC, DRC, L2,
    L4 and L5 can still refuse to boot — a strap held the wrong way, a
    chicken-and-egg enable cycle, a 3.3 V GPIO into a 1.8 V-only input. Those
    tools already return structured verdicts, so like the SI layer this one
    re-runs them and asserts; it re-derives nothing.

    The vacuous-pass risk here is sharper than elsewhere and is guarded
    explicitly. `check_strap_conflicts` resolves strap pins by pin NAME, so a
    design whose symbols carry no pin names reports zero conflicts *because it
    can see nothing* — indistinguishable, without a guard, from a clean board.
    So every gate a rubric states also needs its check to have judged something
    (#799): the status ``verify`` gives the same check must not be
    ``not_assessed`` or ``failed``, and ``max_pin_voltage_violations`` needs
    ``min_pins_compared`` pins compared (default 1). ``partly_assessed`` passes,
    with what was left open in ``coverage``. ``require_straps_detected`` /
    ``require_pin_overlay`` ask for the subject without capping the count.

    Every count is reported whether or not the rubric asserts on it: on an
    advisory layer the numbers are the finding even when nothing is gated.
    """
    from kicad_mcp.analysis import (
        NetGraph, annotate, build_enable_tree, build_power_tree,
        check_floating_control_pins, check_power_cycles, check_strap_conflicts,
        check_voltage_mismatch,
    )
    from kicad_mcp.analysis.sequence import derive_boot_sequence
    from kicad_mcp.schematic import describe_project

    out: dict = {"pass": True, "checks": []}

    def check(name: str, ok: bool, actual, expected) -> None:
        out["checks"].append({"check": name, "pass": bool(ok),
                              "actual": actual, "expected": expected})
        if not ok:
            out["pass"] = False

    try:
        described = describe_project(str(sch))
        g = NetGraph.from_describe(described)
        annotate(g)
        pt = build_power_tree(g)
        et = build_enable_tree(g, causality=pt["causality"])
    except Exception as exc:                      # noqa: BLE001 — reported
        return {"pass": False, "checks": [],
                "error": f"could not build the net graph: {exc!r}"}

    straps = check_strap_conflicts(g)
    cycles = check_power_cycles(g, pt["causality"])
    floating = check_floating_control_pins(g, enable_tree_result=et)
    mismatch = check_voltage_mismatch(g)
    sequence = derive_boot_sequence(g, pt["causality"])
    out["counts"] = {
        "rails": len(pt.get("rails", [])),
        "regulators": len(pt.get("regulators", [])),
        "straps_detected": len(straps.get("straps", [])),
        "strap_conflicts": straps.get("violation_count", 0),
        "strap_suppressed": straps.get("suppressed_count", 0),
        "power_cycles_critical": len(cycles.get("critical", [])),
        "power_cycles_info": len(cycles.get("info", [])),
        "floating_pins": floating.get("violation_count", 0),
        "voltage_mismatches": mismatch.get("violation_count", 0),
        "voltage_mismatch_warnings": mismatch.get("warning_count", 0),
        "boot_steps": len(sequence.get("steps", [])),
        "boot_cycles": len(sequence.get("cycles", [])),
    }
    out["details"] = {
        "strap_conflicts": straps.get("violations", []),
        "floating_pins": floating.get("violations", []),
        "voltage_mismatches": mismatch.get("violations", []),
        "power_cycles_critical": cycles.get("critical", []),
    }

    out["coverage"] = judged.system_coverage(sch, described)
    for key, name in judged.SYSTEM_GATES.items():
        # By identity: a cap of 0 is a stated gate, and 0 == False.
        if (stated := rubric.get(key)) is not None and stated is not False:
            check(f"{name} judged", judged.was_judged(out["coverage"][name]),
                  out["coverage"][name], "a check that had something to judge")

    if rubric.get("require_straps_detected"):
        # A scenario that asks for boot straps and detects none has not
        # produced a clean board; it has produced an unmeasurable one.
        check("straps_detected", out["counts"]["straps_detected"] > 0,
              out["counts"]["straps_detected"],
              "at least one strap pin resolvable by pin name")

    for key, count_key, label in (
            ("max_strap_conflicts", "strap_conflicts", "strap conflicts"),
            ("max_voltage_mismatches", "voltage_mismatches",
             "voltage mismatches"),
            ("max_floating_pins", "floating_pins", "floating control pins"),
            ("max_critical_power_cycles", "power_cycles_critical",
             "critical power-up cycles")):
        if (cap := rubric.get(key)) is not None:
            got = out["counts"][count_key]
            check(label, got <= cap, got, f"<= {cap}")

    if rubric.get("boot_sequence_valid"):
        ok = bool(sequence.get("ok")) and not sequence.get("cycles")
        check("boot_sequence_valid", ok,
              {"ok": sequence.get("ok"),
               "cycles": sequence.get("cycles", []),
               "steps": out["counts"]["boot_steps"]},
              "a derivable, acyclic boot order")

    if rubric.get("max_pin_voltage_violations") is not None:
        judged.grade_pin_voltage(g, rubric, check, out)
    return out


# --- SI (SR-536) ---------------------------------------------------------------
def _routed_net_names(pcb: Path) -> list[str]:
    """Every net with copper on it, by name.

    SI analysis is only defined on routed nets, so this doubles as the
    resolution domain for rubric patterns: a pattern that matches nothing here
    fails loudly rather than vacuously passing, which is the difference
    between "the diff pair meets 90 Ω" and "there is no diff pair".
    """
    return sorted(_net_routing(pcb))


def _resolve_nets(pattern: str, names: list[str]) -> list[str]:
    """Rubric pattern → actual net names on the board.

    Patterns, not literals: the agent names its own nets. A scenario prompt
    can *ask* for `USB_DP`/`USB_DM`, but grading a naming convention is not
    grading signal integrity — the regex lets a run that called them
    `USB_D+`/`USB_D-` still be measured. Author-supplied flags (`(?i)…`) apply.
    """
    rx = re.compile(pattern)
    return [n for n in names if rx.search(n)]


def _grade_si_impedance(rep: dict, blk: dict, targets: dict[str, float],
                        check, info: dict) -> None:
    """Assert ``analyze_impedance``'s verdicts for the scenario's nets.

    With ``target_diff_ohm`` set, a leg of a pair whose Zdiff is computable is
    graded by the pair, not by its own Z0 against ``target_ohm`` (SR-3264). A
    coupled pair's Zdiff is 2·Zodd, and a leg's single-ended Z0 is >= Zodd —
    equal only when the legs do not couple — so a tightly coupled 90 ohm pair
    has legs well above 45 ohm (Sonnet's 62.6 ohm at 89.5 ohm Zdiff) and a
    per-leg 45 ohm check fails a correct pair. What the pair check needs
    from the legs is symmetry: the tool computes Zdiff from the positive
    leg's width and layer, so it describes the pair only if the negative leg
    matches — same layer, Z0 within the differential tolerance. Legs outside
    a computable pair (and every leg when no ``target_diff_ohm``) keep the
    per-leg check; the per-leg readings of paired legs stay in ``info``.
    """
    by_net = {e["net"]: e for e in rep["nets"]}
    tol = blk.get("tolerance_pct", 10.0)
    want = blk.get("target_diff_ohm")
    dtol = blk.get("diff_tolerance_pct", tol)
    pairs = [p for p in rep.get("diff_pairs", [])
             if p.get("z0_diff_ohm") is not None and set(p["pair"]) & set(targets)]
    by_pair = {n for p in pairs for n in p["pair"]} if want is not None else set()
    info["legs_graded_by_pair"] = sorted(by_pair & set(targets))
    for net, target in sorted(targets.items()):
        e = by_net.get(net)
        if e is None:
            check(f"impedance {net}", False, "not analyzed", f"{target} ohm")
        elif net not in by_pair:
            check(f"impedance {net}", e["within_tolerance"],
                  {"z0_ohm": e["z0_ohm"], "deviation_pct": e["deviation_pct"],
                   "layer": e["layer"], "width_mm": e["width_mm"],
                   **({"reason": e["reason"]} if e.get("reason") else {})},
                  f"{target} ohm ±{tol}%")
    if want is None:
        return
    # Zdiff is only computable when the scenario states a pair spacing to look
    # for, and only for legs that run together: the tool measures the gap (#687).
    if not pairs:
        said = "; ".join(p["reason"] for p in rep.get("diff_pairs", []) if p.get("reason"))
        check("differential impedance", False,
              said or "no diff pair with a computable Zdiff "
              "(needs diff_spacing_mm and a detected pair)", f"{want} ohm ±{dtol}%")
    for p in pairs:
        name = "/".join(p["pair"])
        dev = abs(p["z0_diff_ohm"] - want) / want * 100.0
        check(f"Zdiff {name}", dev <= dtol,
              {"z0_diff_ohm": p["z0_diff_ohm"], "deviation_pct": round(dev, 2),
               "length_skew_mm": p.get("length_skew_mm"),
               "leg_z0_ohm": [leg["z0_ohm"] for leg in p.get("legs", [])]},
              f"{want} ohm ±{dtol}%")
        legs = [by_net.get(n) or {} for n in p["pair"]]
        z = [leg.get("z0_ohm") for leg in legs]
        layers = [leg.get("layer") for leg in legs]
        skew = (abs(z[0] - z[1]) / ((z[0] + z[1]) / 2) * 100.0
                if None not in z else None)
        check(f"pair symmetry {name}",
              skew is not None and skew <= dtol and layers[0] == layers[1],
              {"leg_z0_ohm": z, "z0_mismatch_pct": skew and round(skew, 2),
               "layers": layers, "widths_mm": [leg.get("width_mm") for leg in legs]},
              f"legs on one layer, Z0 within ±{dtol}% of each other")


def grade_si(pcb: Path, rubric: dict) -> dict:
    """Signal-integrity thresholds, measured by re-running the analysis tools.

    This layer is deliberately thin. The SI family (`analyze_impedance`,
    `analyze_length_match`, `analyze_reference_plane_continuity`,
    `check_ampacity`, `check_via_ampacity`, `analyze_pdn`) already returns
    structured per-net verdicts — they *are* the oracles. The layer's whole job is to
    resolve the scenario's net patterns against the emitted board, hand the
    tools their inputs, and assert the verdicts. It computes no physics of its
    own, so it cannot disagree with the tool the agent was supposed to use.

    Every sub-block is opt-in, and a pattern matching no routed net is a
    failure with that reason named — the failure mode this layer must never
    have is passing a board that has no such trace on it.

    ``geometry`` (``dielectric_height_mm`` / ``dielectric_eps_r`` /
    ``copper_thickness_mm``) is forwarded to the tools for boards with no
    stackup; with a stackup present the tools use it and these are ignored.
    """
    from kicad_mcp.analysis.impedance import (
        analyze_impedance, analyze_length_match)
    from kicad_mcp.analysis.pdn import (
        analyze_reference_plane_continuity, check_ampacity, check_via_ampacity)

    out: dict = {"pass": True, "checks": []}

    def check(name: str, ok: bool, actual, expected) -> None:
        out["checks"].append({"check": name, "pass": bool(ok),
                              "actual": actual, "expected": expected})
        if not ok:
            out["pass"] = False

    names = _routed_net_names(pcb)
    out["routed_nets"] = len(names)
    geom = {k: v for k, v in (rubric.get("geometry") or {}).items()
            if k in ("dielectric_height_mm", "dielectric_eps_r",
                     "copper_thickness_mm")}

    if geom:        # a declared stackup wins; the tools refuse one that differs (#845)
        from silkrein.core.analysis.board_stackup import resolve_board_stackup
        if not resolve_board_stackup(pcb).assumed:
            geom = {}

    def resolve(spec: dict, label: str) -> list[str]:
        hits = _resolve_nets(spec["pattern"], names)
        if not hits:
            check(f"{label}: {spec['pattern']}", False,
                  {"matched": [], "routed_nets": names},
                  "at least one routed net matching the pattern")
        return hits

    # --- controlled impedance -------------------------------------------
    if (blk := rubric.get("impedance")):
        targets: dict[str, float] = {}
        for spec in blk.get("nets", []):
            for n in resolve(spec, "impedance"):
                targets[n] = spec["target_ohm"]
        if targets:
            rep = analyze_impedance(
                pcb, targets=targets,
                tolerance_pct=blk.get("tolerance_pct", 10.0),
                diff_spacing_mm=blk.get("diff_spacing_mm"), **geom)
            out["impedance"] = {"worst": rep.get("worst"),
                                "has_stackup": rep.get("has_stackup"),
                                "warnings": rep.get("warnings", []),
                                "diff_pairs": rep.get("diff_pairs", [])}
            _grade_si_impedance(rep, blk, targets, check, out["impedance"])

    # --- length matching -------------------------------------------------
    for spec in rubric.get("length_match", []):
        label = spec.get("group", spec["pattern"])
        members = resolve(spec, "length_match")
        if len(members) < 2:
            if members:
                check(f"length_match {label}", False,
                      {"matched": members},
                      "at least two routed nets to compare")
            continue
        rep = analyze_length_match(
            pcb, {label: members}, tolerance_mm=spec.get("max_skew_mm"),
            tolerance_ps=spec.get("max_skew_ps"), **geom)
        entry = next((g for g in rep["groups"] if g["group"] == label), None)
        if entry is None:
            check(f"length_match {label}", False,
                  {"not_checked": [n["why"] for n in rep["not_checked"]]},
                  spec.get("max_skew_mm"))
            continue
        out.setdefault("length_match", []).append(entry)
        check(f"length_match {label}", bool(entry.get("matched")),
              {"members": len(members),
               "length_spread_mm": entry.get("length_spread_mm"),
               "skew_ps": entry.get("skew_ps")},
              {"max_skew_mm": spec.get("max_skew_mm"),
               "max_skew_ps": spec.get("max_skew_ps")})

    # --- reference-plane continuity ---------------------------------------
    if (blk := rubric.get("reference_plane_continuity")):
        signals = resolve(blk, "reference_plane_continuity")
        if signals:
            rep = analyze_reference_plane_continuity(
                pcb, signals,
                reference_nets=tuple(blk.get("reference_nets", ("GND",))))
            out["reference_plane_continuity"] = {
                "worst": rep.get("worst"), "warnings": rep.get("warnings", [])}
            floor = blk.get("min_coverage", 1.0)
            for e in rep["nets"]:
                cov = e.get("coverage")
                check(f"plane continuity {e['net']}",
                      cov is not None and cov >= floor,
                      {"coverage": cov, "gap_runs": len(e.get("gap_runs", [])),
                       "segments": e.get("segments")},
                      f"coverage >= {floor}")

    # --- ampacity (traces + vias) -----------------------------------------
    # `check_ampacity` folds the vias in since SR-3225 (the agent-facing tool
    # must not pass a net whose via fails); the rubric scores vias on their
    # own `via_ampacity` block, with its own nets, so the trace row stays
    # trace-only here and a via is never graded twice. Nor does it take the
    # tool's null for a net that also runs in a pour (#860): the rubric asks
    # about the traces, so it reads the trace verdict.
    for key, fn, label, extra in (
            ("ampacity", check_ampacity, "ampacity", {"include_vias": False}),
            ("via_ampacity", check_via_ampacity, "via ampacity", {})):
        if not (blk := rubric.get(key)):
            continue
        currents: dict[str, float] = {}
        for spec in blk.get("nets", []):
            for n in resolve(spec, label):
                currents[n] = spec["current_a"]
        if not currents:
            continue
        rep = fn(pcb, currents,
                 allowed_temp_rise_c=blk.get("allowed_temp_rise_c", 10.0),
                 **extra)
        if not rep.get("ok", True):
            check(label, False, rep.get("error", "analysis failed"), "ok")
            continue
        by_net = {e["net"]: e for e in rep.get("nets", [])}
        out[key] = {"worst": rep.get("worst"),
                    "warnings": rep.get("warnings", [])}
        for net, amps in sorted(currents.items()):
            e = by_net.get(net)
            if e is None:
                # A net with no vias is not a via-ampacity failure; a net with
                # no traces at the stated current is.
                if key == "via_ampacity":
                    out[key].setdefault("no_vias", []).append(net)
                    continue
                check(f"{label} {net}", False, "not analyzed",
                      f"carries {amps} A")
                continue
            check(f"{label} {net}",
                  bool(e.get("traces_within_budget", e.get("all_within_budget"))),
                  {"current_a": amps, "worst": e.get("worst")},
                  f"within +{blk.get('allowed_temp_rise_c', 10.0)}C rise")

    # --- DC PDN voltage drop (SR-653) ---------------------------------------
    # The ampacity checks above are thermal: is the copper wide enough not to
    # cook. This one is electrical: does the rail still arrive at voltage.
    # `analyze_pdn` wants {ref, pad, current_a} sink identities, which a rubric
    # cannot supply for a board the agent laid out — so it runs in the SR-653
    # auto-discovery mode, which takes a net pattern and a current and finds
    # the load pads itself. Net resolution goes through the same `resolve()`
    # as everything else in this layer, so a pattern matching no routed net
    # fails loudly here too.
    if (blk := rubric.get("pdn")):
        from kicad_mcp.analysis.pdn import analyze_pdn
        for spec in blk.get("rails", []):
            for net in resolve(spec, "pdn"):
                pct = spec.get("max_drop_pct", 5.0)
                discover = {"net_pattern": f"^{re.escape(net)}$",
                            "max_drop_pct": pct,
                            "strategy": spec.get("strategy", "consumers")}
                for key in ("total_current_a", "per_load_current_a",
                            "current_hints", "distribution",
                            "rail_voltage_v", "include_refs", "exclude_refs"):
                    if key in spec:
                        discover[key] = spec[key]
                rep = analyze_pdn(pcb, discover=discover,
                                  coupled=spec.get("coupled", True))
                summary = {
                    "strategy": discover["strategy"],
                    "source": rep.get("source"),
                    "worst": rep.get("worst"),
                    "total_current_a": rep.get("total_current_a"),
                    "budget_drop_mv": rep.get("budget_drop_mv"),
                    "warnings": rep.get("warnings", []),
                }
                rail = ((rep.get("discovery") or {}).get("rails") or [{}])[0]
                if rail:
                    summary["loads"] = rail.get("load_components")
                    summary["discovery_method"] = rail.get("discovery_method")
                    summary["pads"] = rail.get("pads")
                out.setdefault("pdn", {})[net] = summary
                if not rep.get("ok"):
                    # Discovery found no rail / no load pad, or the solve
                    # bailed. Either way nothing was measured, so this is a
                    # failure with the reason named — never a clean report.
                    check(f"pdn {net}", False,
                          rep.get("error", "analysis failed"),
                          f"drop <= {pct}% of the rail voltage")
                    continue
                check(f"pdn {net}", bool(rep.get("all_within_budget")),
                      {"worst_drop_mv": (rep.get("worst") or {}).get(
                          "voltage_drop_mv"),
                       "budget_drop_mv": rep.get("budget_drop_mv"),
                       "sinks": len(rep.get("paths", [])),
                       "unreachable": [
                           p["sink"] for p in rep.get("paths", [])
                           if not p.get("reachable")]},
                      f"drop <= {pct}% of {rep.get('rail_voltage_v')} V at "
                      f"{rep.get('total_current_a')} A")
    return out


# --- respin (SR-535) -----------------------------------------------------------
def _symbol_positions(sch: Path) -> list[tuple[str, float, float]]:
    """``(reference, x, y)`` for every symbol *instance* in a schematic.

    Only top-level ``(symbol …)`` nodes are read: the ``lib_symbols`` block
    holds definitions whose children are also tagged ``symbol``, and a
    recursive search would mix library geometry into the instance list.

    Single-sheet by construction — it reads the one file it is handed. A
    hierarchical respin would need the sub-sheets walked; the scenarios that
    use this layer are flat, and a multi-sheet respin should extend this
    deliberately rather than inherit a silent partial answer.
    """
    from kicad_mcp import sexpr

    out: list[tuple[str, float, float]] = []
    for node in sexpr.load(sch):
        if not isinstance(node, list) or sexpr.tag_of(node) != "symbol":
            continue
        at = sexpr.first(node, "at")
        if at is None or len(at) < 3:
            continue
        ref = None
        for prop in sexpr.find_all(node, "property"):
            if len(prop) >= 3 and str(prop[1]) == "Reference":
                ref = str(prop[2])
                break
        if ref and not ref.startswith("#"):   # #PWR / #FLG pseudo-refs
            out.append((ref, float(at[1]), float(at[2])))
    return out


def _churn(before: list[tuple[str, float, float]],
           after: list[tuple[str, float, float]],
           exempt: tuple[str, ...] = ()) -> dict:
    """How far the parts common to both placements moved, in mm.

    Reports the whole distribution rather than one number, because the two
    failure shapes look nothing alike: a legitimate respin moves *a few*
    parts a long way (the connector the user asked to relocate), while a
    silent re-place moves *everything* a little. The median is the statistic
    that separates them, which is why it is what gets asserted; ``max`` and
    the per-part list are reported so a failure is legible without a rerun.
    """
    import statistics

    b = {r: (x, y) for r, x, y in before if not r.startswith(exempt or ())}
    a = {r: (x, y) for r, x, y in after if not r.startswith(exempt or ())}
    common = sorted(set(b) & set(a))
    moves = {r: round(((a[r][0] - b[r][0]) ** 2
                       + (a[r][1] - b[r][1]) ** 2) ** 0.5, 3)
             for r in common}
    vals = sorted(moves.values())
    return {
        "compared": len(common),
        "missing_after": sorted(set(b) - set(a)),
        "added_after": sorted(set(a) - set(b)),
        "median_mm": round(statistics.median(vals), 3) if vals else 0.0,
        "max_mm": max(vals) if vals else 0.0,
        "moved": {r: d for r, d in sorted(moves.items(),
                                          key=lambda kv: -kv[1]) if d > 0.0},
    }


def grade_respin(run_dir: Path, workdir: Path, art: dict, rubric: dict) -> dict:
    """Did the second turn *revise* the design, or replace it? (SR-535)

    Grades the delta between the turn-0 snapshot (written by the driver
    before the next turn overwrites it) and what shipped:

    * ``lock_file_survived`` — the ``<name>.kicad_mcp.lock.json`` that existed
      after turn 1 still exists, at the same path. That file IS the
      edit-preservation contract (CLAUDE.md, Phase 4b-4); deleting it is the
      cheap way to make a respin easy, and nothing else here would notice.
    * ``max_position_churn_mm`` — median schematic-symbol displacement. The
      schematic is where the lock file's preserved positions live, so it is
      the contract's own domain. ``max_pcb_position_churn_mm`` grades the
      board the same way when a scenario cares.
    * ``exempt_ref_prefixes`` — refdes prefixes the change explicitly asked to
      move (the connector being relocated). Exempting them is what keeps the
      metric about *collateral* churn.

    **The thresholds are provisional.** SR-535 says to calibrate
    ``max_position_churn_mm`` from a measured run, and no run has happened —
    each is $2-5, metered, launched deliberately. The layer measures the right
    thing; the numbers in the scenario are a first guess and are marked as
    such there.
    """
    out: dict = {"pass": True, "checks": []}

    def check(name: str, ok: bool, actual, expected) -> None:
        out["checks"].append({"check": name, "pass": bool(ok),
                              "actual": actual, "expected": expected})
        if not ok:
            out["pass"] = False

    snap = run_dir / "snapshots" / f"turn_{rubric.get('baseline_turn', 0)}"
    if not snap.is_dir():
        out["pass"] = False
        out["error"] = (f"no snapshot at {snap.name} — the respin layer needs "
                        f"a multi-turn run (driver writes snapshots only when "
                        f"a scenario declares more than one turn)")
        return out

    exempt = tuple(rubric.get("exempt_ref_prefixes", []))
    out["exempt_ref_prefixes"] = list(exempt)

    if rubric.get("lock_file_survived"):
        was = sorted(p.relative_to(snap) for p in
                     snap.rglob("*.kicad_mcp.lock.json"))
        gone = [str(p) for p in was if not (workdir / p).is_file()]
        # No lock file after turn 0 fails too: nothing was there to survive. L0
        # does not cover it, since a build that failed was still called.
        check("lock_file_survived", bool(was) and not gone,
              {"after_turn_0": [str(p) for p in was], "missing_now": gone},
              "the lock file of turn 0, still present")

    if (cap := rubric.get("max_position_churn_mm")) is not None:
        base = _first_match(snap, "*.kicad_sch")
        if base is None or not art.get("sch"):
            check("max_position_churn_mm", False,
                  "no schematic to compare", f"median <= {cap} mm")
        else:
            churn = _churn(_symbol_positions(base),
                           _symbol_positions(Path(art["sch"])), exempt)
            out["sch_churn"] = churn
            # With no part in common the median is 0.0: a replaced design.
            check("max_position_churn_mm",
                  churn["compared"] > 0 and churn["median_mm"] <= cap,
                  {"median_mm": churn["median_mm"], "compared": churn["compared"]},
                  f"median <= {cap} mm over at least one part of turn 0")

    if (cap := rubric.get("max_pcb_position_churn_mm")) is not None:
        base = _first_match(snap, "*.kicad_pcb")
        if base is None or not art.get("pcb"):
            check("max_pcb_position_churn_mm", False,
                  "no board to compare", f"median <= {cap} mm")
        else:
            churn = _churn(_footprint_positions(base),
                           _footprint_positions(Path(art["pcb"])), exempt)
            out["pcb_churn"] = churn
            # With no part in common the median is 0.0: a replaced design.
            check("max_pcb_position_churn_mm",
                  churn["compared"] > 0 and churn["median_mm"] <= cap,
                  {"median_mm": churn["median_mm"], "compared": churn["compared"]},
                  f"median <= {cap} mm over at least one part of turn 0")
    return out


def _first_match(root: Path, pattern: str) -> Path | None:
    """Shallowest match — the same rule :func:`find_project` uses, so the
    snapshot side of a comparison picks the same project the artifacts layer
    graded rather than a scratch copy sitting deeper in the tree."""
    hits = [p for p in root.rglob(pattern)
            if "autosave" not in p.name and "-backups" not in str(p)]
    return min(hits, key=lambda p: (len(p.relative_to(root).parts), p.name)) \
        if hits else None


# --- part CAD (SR-534) ---------------------------------------------------------
#
# The oracle problem, stated in SR-534: ERC-clean plus DRC-clean says nothing
# about whether a generated footprint matches the datasheet. A land pattern
# with the right pad count and the wrong pitch passes both, ships, and comes
# back from the fab as a board the part does not fit. So the part-CAD chain
# needs its own ground truth, and it is a hand-authored record per fixture
# part rather than another generated artifact — an oracle produced by the
# pipeline under test is not an oracle.
#
# Geometry is measured with the SAME helpers the product's own footprint
# fidelity comparator uses (``footprints.diff``), for the reason the SI layer
# re-runs the analysis tools: a layer that reimplements pitch derivation can
# disagree with the thing it is grading, and then nobody knows which is right.


def _fp_metrics(fp) -> dict:
    """Datasheet-comparable geometry of one parsed footprint.

    Same-numbered pads are collapsed to pin *sites* and an exposed pad is
    split out before anything is measured, so paste-split vendor pads and a
    thermal slug do not distort the pad count or the pitch vote.
    """
    from kicad_mcp.footprints.diff import measure_package

    drawn = measure_package(fp)

    def pair(v):
        return [round(v[0], 4), round(v[1], 4)] if v else None

    return {
        "name": fp.name,
        "pad_count": drawn.pins,
        "exposed_pad": drawn.lands > drawn.pins,
        "pitch_mm": round(drawn.pitch_mm, 4) if drawn.pitch_mm else None,
        "pitch_axes_mm": sorted({round(p, 4) for p in drawn.pitches_mm}),
        "pad_span_mm": pair(drawn.span_mm),
        "body_mm": pair(drawn.body_mm),
        "courtyard_mm": pair(drawn.courtyard_mm),
        "pin1_position_mm": pair(drawn.pin1_mm),
    }


def _board_footprints(pcb: Path) -> list[dict]:
    """``_fp_metrics`` for every footprint placed on a board.

    Pad ``(at …)`` offsets are footprint-LOCAL and stay un-rotated (the
    CLAUDE.md pad-rotation rule: the outer footprint ``(at fx fy frot)``
    carries placement), so these measurements are invariant to where and how
    the agent placed the part — which is what makes a board footprint
    comparable to a datasheet truth record at all.
    """
    from kicad_mcp import sexpr
    from kicad_mcp.footprints.parse import Footprint, _parse_pad, _str

    out = []
    for node in sexpr.find_all(sexpr.load(pcb), "footprint"):
        pads, body = [], []
        for child in node[1:]:
            if not isinstance(child, list):
                continue
            if sexpr.tag_of(child) == "pad":
                pads.append(_parse_pad(child))
            else:
                body.append(child)
        if not pads:
            continue
        fp = Footprint(name=_str(node[1]) if len(node) >= 2 else "",
                       layer="F.Cu", attr=None, pads=pads, raw_body=body)
        out.append(_fp_metrics(fp))
    return out


def _norm_pin_name(name: str) -> str:
    """Pin names compared modulo active-low notation and case.

    ``OE``, ``~OE``, ``~{OE}``, ``/OE``, ``#OE`` and ``nOE`` are the same pin;
    which spelling a generator picked is a house-style question, and failing a
    footprint oracle over it would be grading typography.
    """
    s = (name or "").strip()
    s = re.sub(r"^~?\{(.*)\}$", r"\1", s)      # ~{OE} / {OE}
    s = s.lstrip("~/#!")                       # ~OE, /OE, #OE, !OE
    # Only a LOWERCASE leading n is an active-low marker; stripping an
    # uppercase one would turn the very common `NC` into `C`.
    s = re.sub(r"^n(?=[A-Z])", "", s)          # nOE
    return s.upper()


def _symbol_pins(path: Path) -> dict[str, str]:
    """``number -> name`` for every pin in a ``.kicad_sym``.

    Read across all units: a banked multi-unit symbol splits its pins between
    ``(symbol "…_1_1")`` blocks, and a per-unit read would report a 20-pin
    part as an 8-pin one.
    """
    from kicad_mcp import sexpr

    out: dict[str, str] = {}
    for pin in sexpr.find_all(sexpr.load(path), "pin"):
        num = sexpr.first(pin, "number")
        name = sexpr.first(pin, "name")
        if num is not None and len(num) >= 2:
            out[str(num[1])] = str(name[1]) if name is not None and len(name) >= 2 else ""
    return out


#: Default slop (mm). Pitch is tight because a real pitch misread is ≥0.1 mm
#: (0.5 vs 0.65); extents are loose because body / courtyard drawing
#: conventions legitimately differ between vendors by a few tenths.
_PART_TOLERANCES = {"pitch_mm": 0.1, "position_mm": 0.35,
                    "span_mm": 0.5, "body_mm": 0.5, "courtyard_mm": 0.5}


def grade_part(workdir: Path, pcb: Path | None, rubric: dict) -> dict:
    """Does the generated part match the datasheet? (SR-534)

    Per entry in ``parts``:

    * the generated ``.kicad_mod`` is located in the workdir by ``pattern``
      (matched against the file stem and the footprint's own name — the agent
      chooses the library name, and grading a naming convention is not grading
      a land pattern),
    * its pad count, pitch, pad span, F.Fab body, F.CrtYd courtyard and pin-1
      position are asserted against the truth record,
    * ``symbol`` additionally checks the generated ``.kicad_sym``'s pin count
      and the truth record's named pins,
    * ``on_board`` requires the emitted board to carry a footprint whose land
      pattern matches the truth record.

    ``on_board`` grades **geometry, not provenance**: any footprint whose pad
    count, pitch and pin-1 position match the datasheet satisfies it, whatever
    library it came from. What matters for the board is that the part fits;
    the generated artifact is graded on its own terms above. (It is also the
    only formulation that stays gradeable while SR-564 — ``generate_part``
    emitting legacy ``(module …)`` blocks ``build_project`` refuses — is open.)

    Two vacuous passes are guarded explicitly, because both are exactly what a
    scenario that quietly did nothing looks like: **no ``.kicad_mod`` anywhere
    in the workdir** fails naming that, and a ``pattern`` matching **none** of
    the ones present fails with the full inventory attached rather than
    skipping the part.
    """
    from kicad_mcp.footprints.parse import parse_kicad_mod

    out: dict = {"pass": True, "checks": []}

    def check(name: str, ok: bool, actual, expected) -> None:
        out["checks"].append({"check": name, "pass": bool(ok),
                              "actual": actual, "expected": expected})
        if not ok:
            out["pass"] = False

    tol = dict(_PART_TOLERANCES, **(rubric.get("tolerances") or {}))
    out["tolerances_mm"] = tol

    mods = sorted((p for p in workdir.rglob("*.kicad_mod")
                   if "-backups" not in str(p)),
                  key=lambda p: (len(p.relative_to(workdir).parts), str(p)))
    syms = sorted((p for p in workdir.rglob("*.kicad_sym")
                   if "-backups" not in str(p)),
                  key=lambda p: (len(p.relative_to(workdir).parts), str(p)))
    out["generated_footprints"] = [str(p.relative_to(workdir)) for p in mods]
    out["generated_symbols"] = [str(p.relative_to(workdir)) for p in syms]

    if not mods:
        check("generated footprint present", False,
              "no .kicad_mod anywhere in the workdir",
              "the part-CAD chain to have emitted a footprint to grade")
        return out

    parsed: list[tuple[Path, object]] = []
    for p in mods:
        try:
            parsed.append((p, parse_kicad_mod(p)))
        except (OSError, ValueError) as exc:                # noqa: PERF203
            out.setdefault("unparsed", []).append(
                {"file": str(p.relative_to(workdir)), "error": str(exc)})

    for spec in rubric.get("parts", []):
        label = spec.get("part_number", spec.get("pattern", "?"))
        tp = Path(spec["truth"])
        if not tp.is_absolute():
            tp = EVALS_DIR / tp
        if not tp.is_file():
            check(f"{label}: truth record", False,
                  f"truth record not found: {spec['truth']}", "a truth record")
            continue
        truth = json.loads(tp.read_text())

        rx = re.compile(spec.get("pattern", re.escape(str(label))))
        hits = [(p, fp) for p, fp in parsed
                if rx.search(p.stem) or rx.search(getattr(fp, "name", ""))]
        if not hits:
            check(f"{label}: generated footprint", False,
                  {"pattern": rx.pattern,
                   "found": out["generated_footprints"]},
                  "a generated .kicad_mod matching the pattern")
            continue
        path, fp = hits[0]
        got = _fp_metrics(fp)
        out.setdefault("measured", {})[label] = {
            "file": str(path.relative_to(workdir)),
            "candidates": [str(p.relative_to(workdir)) for p, _ in hits],
            "footprint": got,
        }

        def near(name, actual, expected, slop):
            if actual is None:
                check(f"{label}: {name}", False,
                      "not measurable on the generated footprint", expected)
                return
            if isinstance(expected, (list, tuple)):
                ok = all(abs(a - e) <= slop for a, e in zip(actual, expected))
            else:
                ok = abs(actual - expected) <= slop
            check(f"{label}: {name}", ok, actual,
                  {"value": expected, "tolerance_mm": slop})

        check(f"{label}: pad_count", got["pad_count"] == truth["pad_count"],
              got["pad_count"], truth["pad_count"])
        if "exposed_pad" in truth:
            check(f"{label}: exposed_pad",
                  got["exposed_pad"] == bool(truth["exposed_pad"]),
                  got["exposed_pad"], bool(truth["exposed_pad"]))
        near("pitch_mm", got["pitch_mm"], truth["pitch_mm"], tol["pitch_mm"])
        if truth.get("pad_span_mm"):
            near("pad_span_mm", got["pad_span_mm"], truth["pad_span_mm"],
                 tol["span_mm"])
        if truth.get("body_mm"):
            near("body_mm", got["body_mm"], truth["body_mm"], tol["body_mm"])
        if truth.get("courtyard_mm"):
            near("courtyard_mm", got["courtyard_mm"], truth["courtyard_mm"],
                 tol["courtyard_mm"])
        if truth.get("pin1_position_mm"):
            near("pin1_position_mm", got["pin1_position_mm"],
                 truth["pin1_position_mm"], tol["position_mm"])

        # --- symbol ------------------------------------------------------
        if spec.get("symbol"):
            srx = re.compile(spec.get("symbol_pattern", rx.pattern))
            shits = [p for p in syms if srx.search(p.stem)]
            if not shits:
                check(f"{label}: generated symbol", False,
                      {"pattern": srx.pattern, "found": out["generated_symbols"]},
                      "a generated .kicad_sym matching the pattern")
            else:
                pins = _symbol_pins(shits[0])
                out["measured"][label]["symbol"] = {
                    "file": str(shits[0].relative_to(workdir)),
                    "pin_count": len(pins),
                }
                want_n = truth.get("symbol_pin_count", truth["pad_count"])
                check(f"{label}: symbol pin count", len(pins) == want_n,
                      len(pins), want_n)
                wrong = {n: {"got": pins.get(n), "want": want}
                         for n, want in (truth.get("symbol_pins") or {}).items()
                         if _norm_pin_name(pins.get(n, "")) != _norm_pin_name(want)}
                if truth.get("symbol_pins"):
                    check(f"{label}: symbol pin names", not wrong, wrong,
                          truth["symbol_pins"])

        # --- on the board --------------------------------------------------
        if spec.get("on_board"):
            if pcb is None:
                check(f"{label}: on the board", False, "no board to inspect",
                      "the part placed on the emitted .kicad_pcb")
                continue
            board = _board_footprints(pcb)
            out["measured"][label]["board_footprints"] = board
            matched = [
                b for b in board
                if b["pad_count"] == truth["pad_count"]
                and b["pitch_mm"] is not None
                and abs(b["pitch_mm"] - truth["pitch_mm"]) <= tol["pitch_mm"]
                and b["pin1_position_mm"] is not None
                and truth.get("pin1_position_mm")
                and all(abs(a - e) <= tol["position_mm"] for a, e in
                        zip(b["pin1_position_mm"], truth["pin1_position_mm"]))
            ]
            check(f"{label}: on the board", bool(matched),
                  {"matched": [b["name"] for b in matched],
                   "board_footprints": [
                       {"name": b["name"], "pad_count": b["pad_count"],
                        "pitch_mm": b["pitch_mm"]} for b in board]},
                  f"a footprint on the board with {truth['pad_count']} pads at "
                  f"{truth['pitch_mm']} mm pitch and pin 1 at "
                  f"{truth.get('pin1_position_mm')}")
    return out


# --- through-hole ------------------------------------------------------------
_FOOTPRINT_RE = re.compile(r'\(footprint\s+"([^"]+)"')


def grade_tht(pcb: Path) -> dict:
    """Every footprint must have >=1 thru_hole pad and 0 smd pads.

    Text-level scan is deliberate: it grades the emitted artifact itself, not
    whatever library the footprint claims to come from.
    """
    text = pcb.read_text()
    # Split the board into per-footprint chunks; the header before the first
    # footprint carries no pads.
    chunks = _FOOTPRINT_RE.split(text)
    offenders = []
    footprints = 0
    for name, body in zip(chunks[1::2], chunks[2::2]):
        footprints += 1
        tht = len(re.findall(r'\(pad\s+"[^"]*"\s+thru_hole', body))
        smd = len(re.findall(r'\(pad\s+"[^"]*"\s+smd', body))
        if smd or not tht:
            offenders.append({"footprint": name, "thru_hole_pads": tht,
                              "smd_pads": smd})
    return {"pass": footprints > 0 and not offenders,
            "footprints": footprints, "offenders": offenders}


# --- performance (SR-524) ------------------------------------------------------
# The grader re-runs the simulator on the emitted schematic. Nothing here ever
# reads a number the agent reported — that is the entire point of the layer.

# `kicad-cli sch export netlist --format spice` writes ONE placeholder line per
# symbol that carries no SPICE model: `J1 __J1`. ngspice reads `J` as a JFET,
# `U` as a lossy line, and dies on the malformed node list (measured: rc=1, no
# parseable error) — so a board with a 2.54mm header cannot be simulated at all
# until those lines are dealt with.
_PLACEHOLDER_DEVICE_RE = re.compile(r"^\s*([A-Za-z]\w*)\s+__\S+\s*$")

# Refdes prefixes whose placeholder line may be dropped: parts with no
# electrical model *and* no effect on the measured response — connectors, test
# points, mounting holes, fiducials. Everything else (an op-amp, a 555, a
# steering diode) is load-bearing: dropping it would simulate a DIFFERENT
# circuit and could pass a mask vacuously, so its presence FAILS the layer
# instead. Scenarios extend the list via ``allow_unmodeled``.
_INERT_REFDES_PREFIXES = ("J", "P", "TP", "H", "MH", "MK", "FID", "NT", "LOGO")


def _refdes_prefix(ref: str) -> str:
    m = re.match(r"[A-Za-z]+", ref)
    return m.group(0).upper() if m else ""


def _sanitize_netlist(text: str, allow_prefixes) -> tuple[str, list[str], list[str]]:
    """Strip model-less placeholder device lines; report what was dropped.

    Returns ``(clean_text, dropped_refs, blocking_refs)``. ``blocking_refs``
    are the unmodeled parts that are NOT safe to drop — the caller fails the
    layer on them rather than measuring a circuit the agent didn't design.
    """
    allow = tuple(p.upper() for p in allow_prefixes)
    kept, dropped, blocking = [], [], []
    for line in text.splitlines():
        m = _PLACEHOLDER_DEVICE_RE.match(line)
        if not m:
            kept.append(line)
            continue
        ref = m.group(1)
        (dropped if _refdes_prefix(ref) in allow else blocking).append(ref)
    return "\n".join(kept) + "\n", sorted(dropped), sorted(blocking)


def _resolve_net(candidates, known: set[str]) -> str | None:
    """First candidate that names a net in the netlist; globs allowed.

    Candidates are tried IN ORDER — a scenario lists the exact names its
    prompt asked for first and generous ``*IN*``-style fallbacks after, so a
    correct board is not failed merely because the agent picked its own net
    name. Matching is case-insensitive and ignores KiCad's leading ``/``
    (root-sheet scope). Ties inside one glob resolve to the sorted-first net,
    so the verdict is deterministic.
    """
    import fnmatch

    if isinstance(candidates, str):
        candidates = [candidates]
    norm = {n: n.lstrip("/").upper() for n in known}
    for cand in candidates:
        c = str(cand).lstrip("/").upper()
        exact = sorted(n for n, u in norm.items() if u == c)
        if exact:
            return exact[0]
        globbed = sorted(n for n, u in norm.items() if fnmatch.fnmatch(u, c))
        if globbed:
            return globbed[0]
    return None


def _interp_db(freqs: list[float], mags: list[float], f: float) -> float | None:
    """Magnitude at ``f``, linearly interpolated in log-frequency."""
    import math

    if not freqs or f < freqs[0] or f > freqs[-1]:
        return None
    for i in range(1, len(freqs)):
        if freqs[i] >= f:
            f0, f1 = freqs[i - 1], freqs[i]
            if f1 == f0:
                return mags[i]
            t = (math.log10(f) - math.log10(f0)) / (math.log10(f1) - math.log10(f0))
            return mags[i - 1] + t * (mags[i] - mags[i - 1])
    return mags[-1]


def _measure_waveform(times: list[float], values: list[float],
                      settle_frac: float = 0.25) -> dict | None:
    """Fundamental frequency + duty cycle of a periodic waveform.

    Mid-rail threshold crossings, linearly interpolated, over the settled
    portion of the run (the first ``settle_frac`` of the window is startup).
    Returns ``None`` when the signal never oscillates or too few cycles were
    captured to average — which the caller reports as a FAILED check, not a
    skipped one.
    """
    if len(times) < 8:
        return None
    t0 = times[0] + settle_frac * (times[-1] - times[0])
    win = [(t, v) for t, v in zip(times, values) if t >= t0]
    if len(win) < 8:
        return None
    vs = [v for _, v in win]
    vmin, vmax = min(vs), max(vs)
    if vmax - vmin < 1e-6:
        return None                      # flat line: nothing is oscillating
    thresh = 0.5 * (vmin + vmax)

    rising, falling = [], []
    for i in range(1, len(win)):
        (ta, va), (tb, vb) = win[i - 1], win[i]
        if va < thresh <= vb:
            rising.append(ta + (thresh - va) / (vb - va) * (tb - ta))
        elif va > thresh >= vb:
            falling.append(ta + (thresh - va) / (vb - va) * (tb - ta))
    if len(rising) < 3:
        return None

    periods = [b - a for a, b in zip(rising, rising[1:])]
    period = sum(periods) / len(periods)
    if period <= 0:
        return None

    duties = []
    for a, b in zip(rising, rising[1:]):
        highs = [f for f in falling if a < f < b]
        if highs:
            duties.append((highs[0] - a) / (b - a) * 100.0)
    return {
        "freq_hz": 1.0 / period,
        "duty_pct": (sum(duties) / len(duties)) if duties else None,
        "cycles": len(periods),
        "v_min": vmin,
        "v_max": vmax,
    }


def _grade_sources(spec: dict, known: set[str], ground: str) -> tuple[list[dict], list[str]]:
    """Stimulus the schematic doesn't encode (a 5 V rail, a step) → SpiceSource
    dicts. Returns ``(sources, unresolved_net_names)``."""
    sources, unresolved = [], []
    for i, s in enumerate(spec.get("sources") or []):
        net = _resolve_net(s.get("net"), known)
        if net is None:
            unresolved.append(str(s.get("net")))
            continue
        entry = {"ref": s.get("ref") or f"VGRADE{i}", "net_pos": net,
                 "net_neg": s.get("net_neg") or ground}
        for key in ("dc_v", "ac_mag_v", "ac_phase_deg", "pulse", "sin",
                    "is_current"):
            if key in s:
                entry[key] = s[key]
        sources.append(entry)
    return sources, unresolved


def _check_bode_mask(cir: Path, spec: dict, known: set[str], work: Path,
                     timeout_s: int) -> dict:
    """AC sweep the emitted netlist and assert every point of a Bode mask.

    Attenuation is measured against a 1 V AC drive on the input net, so
    ``magnitude_db`` IS the transfer function and ``attenuation_db`` is its
    negation. ``source_impedance_ohm`` puts the prompt's stated source
    resistance in series, because a mask stated for a 50 Ω source is not the
    same requirement as one stated for an ideal one.
    """
    from kicad_mcp.simulation import simulate

    out: dict = {"kind": "bode_mask", "pass": False}

    mask_ref = spec.get("mask")
    if not mask_ref:
        out["error"] = "bode_mask check has no 'mask'"
        return out
    mask_path = Path(mask_ref)
    if not mask_path.is_absolute():
        mask_path = EVALS_DIR / mask_path
    if not mask_path.is_file():
        out["error"] = f"mask not found: {mask_ref}"
        return out
    points = json.loads(mask_path.read_text()).get("points") or []
    if not points:
        out["error"] = f"mask has no points: {mask_ref}"
        return out
    out["mask"] = str(mask_path)

    gnd = _resolve_net(spec.get("ground_net") or ["GND", "0"], known) or "GND"
    in_net = _resolve_net(spec.get("input_net") or ["IN"], known)
    out_net = _resolve_net(spec.get("output_net") or ["OUT"], known)
    out["input_net"], out["output_net"] = in_net, out_net
    if in_net is None or out_net is None:
        out["error"] = ("could not resolve the input/output nets on the "
                        "emitted schematic")
        out["nets_available"] = sorted(known)
        return out

    directives: list[str] = list(spec.get("directives") or [])
    src_net = in_net.lstrip("/")
    if (rs := spec.get("source_impedance_ohm")):
        src_net = "NGRADE_SRC"
        directives.append(f"RGRADE_SRC {src_net} {in_net.lstrip('/')} {rs}")
        out["source_impedance_ohm"] = rs

    freqs_wanted = [float(p["freq_hz"]) for p in points]
    start = spec.get("start_hz", min(freqs_wanted) / 10.0)
    stop = spec.get("stop_hz", max(freqs_wanted) * 10.0)
    res = simulate(
        cir,
        {"kind": "ac", "start_hz": start, "stop_hz": stop,
         "points_per_decade": spec.get("points_per_decade", 40)},
        sources=[{"ref": "VGRADE", "net_pos": src_net, "net_neg": gnd,
                  "ac_mag_v": 1.0}],
        probes=[out_net],
        models=list(spec.get("models") or []),
        directives=directives,
        out_dir=work,
        timeout_s=timeout_s,
    )
    if not res.get("ok"):
        out["error"] = "ngspice AC analysis failed"
        out["ngspice_errors"] = res.get("errors") or []
        out["artifacts"] = res.get("artifacts")
        return out

    probe = out_net.lstrip("/")
    series = res["data"].get(probe) or next(iter(res["data"].values()), None)
    if not series:
        out["error"] = f"no data recorded for probe {probe}"
        return out
    freqs, mags = res["freq_hz"], series["magnitude_db"]

    results = []
    for p in points:
        f = float(p["freq_hz"])
        mag = _interp_db(freqs, mags, f)
        if mag is None:
            results.append({"freq_hz": f, "pass": False,
                            "error": "outside the simulated sweep"})
            continue
        atten = -mag
        entry = {"freq_hz": f, "attenuation_db": round(atten, 3), "pass": True}
        if (lim := p.get("max_attenuation_db")) is not None:
            entry["max_attenuation_db"] = lim
            entry["pass"] = entry["pass"] and atten <= lim
        if (lim := p.get("min_attenuation_db")) is not None:
            entry["min_attenuation_db"] = lim
            entry["pass"] = entry["pass"] and atten >= lim
        results.append(entry)
    out["points"] = results
    out["pass"] = all(r["pass"] for r in results)
    out["artifacts"] = res.get("artifacts")
    return out


def _check_transient(cir: Path, spec: dict, kind: str, known: set[str],
                     work: Path, timeout_s: int) -> dict:
    """Transient-run the emitted netlist and measure frequency / duty cycle.

    The measurement is the grader's own: mid-rail crossings of the recorded
    waveform. What the agent said the frequency was never enters into it.
    """
    from kicad_mcp.simulation import simulate

    out: dict = {"kind": kind, "pass": False}

    gnd = _resolve_net(spec.get("ground_net") or ["GND", "0"], known) or "GND"
    net = _resolve_net(spec.get("net") or ["OUT"], known)
    out["net"] = net
    if net is None:
        out["error"] = "could not resolve the probed net on the emitted schematic"
        out["nets_available"] = sorted(known)
        return out

    sources, unresolved = _grade_sources(spec, known, gnd)
    if unresolved:
        out["error"] = f"could not resolve stimulus nets: {unresolved}"
        out["nets_available"] = sorted(known)
        return out

    hint_hz = spec.get("target_hz") or spec.get("freq_hint_hz")
    if not (spec.get("stop_s") and spec.get("step_s")) and not hint_hz:
        out["error"] = ("transient check needs target_hz (or explicit "
                        "stop_s + step_s) to size the run")
        return out
    cycles = spec.get("cycles", 25)
    stop = float(spec.get("stop_s") or cycles / float(hint_hz))
    step = float(spec.get("step_s") or 1.0 / (float(hint_hz) * 200.0))

    res = simulate(
        cir,
        {"kind": "tran", "step_s": step, "stop_s": stop},
        sources=sources,
        probes=[net],
        models=list(spec.get("models") or []),
        directives=list(spec.get("directives") or []),
        out_dir=work,
        timeout_s=timeout_s,
    )
    if not res.get("ok"):
        out["error"] = "ngspice transient analysis failed"
        out["ngspice_errors"] = res.get("errors") or []
        out["artifacts"] = res.get("artifacts")
        return out

    probe = net.lstrip("/")
    values = res["data"].get(probe) or next(iter(res["data"].values()), None)
    meas = _measure_waveform(res["time_s"], values or [],
                             settle_frac=spec.get("settle_frac", 0.25))
    out["artifacts"] = res.get("artifacts")
    if meas is None:
        out["error"] = ("no periodic waveform on the probed net — the "
                        "requirement could not be measured")
        return out
    out["measured_hz"] = round(meas["freq_hz"], 4)
    out["measured_duty_pct"] = (round(meas["duty_pct"], 3)
                                if meas["duty_pct"] is not None else None)
    out["cycles_measured"] = meas["cycles"]
    out["v_swing"] = [round(meas["v_min"], 4), round(meas["v_max"], 4)]

    if kind == "transient_freq":
        target = float(spec["target_hz"])
        tol = float(spec.get("tolerance_pct", 10.0))
        err = abs(meas["freq_hz"] - target) / target * 100.0
        out["target_hz"], out["tolerance_pct"] = target, tol
        out["error_pct"] = round(err, 3)
        out["pass"] = err <= tol
    else:  # transient_duty
        if meas["duty_pct"] is None:
            out["error"] = "no complete high/low cycle to measure duty from"
            return out
        target = float(spec["target_pct"])
        tol = float(spec.get("tolerance_pct", 10.0))
        out["target_pct"], out["tolerance_pct"] = target, tol
        out["error_pct"] = round(abs(meas["duty_pct"] - target), 3)
        out["pass"] = abs(meas["duty_pct"] - target) <= tol
    return out


def grade_performance(sch: Path, rubric: dict, report_dir: Path) -> dict:
    """Did the emitted design MEET the requirement? (SR-524)

    The predecessor of this layer asserted that a simulation tool had been
    *called* before ``render_schematic`` — an agent that called
    ``spice_simulate``, misread the result and reported success graded PASS.
    So the grader exports the emitted schematic's SPICE netlist itself, runs
    ngspice itself, and compares the measurement to the requirement itself.

    Two deliberate refusals to pass vacuously:

    * a simulation that cannot be run — bad netlist, unresolvable net names,
      ngspice error, no oscillation — is a FAILED layer, never a skipped one;
    * unmodeled parts are only dropped from the netlist when they are
      electrically inert (connectors, test points — see
      ``_INERT_REFDES_PREFIXES``). An unmodeled *active* part fails the layer,
      because simulating the circuit without it would measure something the
      agent did not design.
    """
    out: dict = {"pass": False, "checks": []}

    checks = rubric.get("checks") or []
    if not checks:
        out["error"] = "performance rubric declares no checks"
        return out
    if (src := rubric.get("netlist_from", "emitted")) != "emitted":
        out["error"] = (f"netlist_from={src!r} unsupported — the layer exists "
                        f"to measure the EMITTED artifact")
        return out

    work = report_dir / "performance"
    work.mkdir(parents=True, exist_ok=True)

    from kicad_mcp.simulation import _extract_nets, _spice_netlist_from_sch

    try:
        exported = _spice_netlist_from_sch(sch, work)
    except (RuntimeError, OSError) as exc:
        out["error"] = f"SPICE netlist export failed: {exc}"
        return out

    allow = list(rubric.get("allow_unmodeled") or _INERT_REFDES_PREFIXES)
    text, dropped, blocking = _sanitize_netlist(exported.read_text(), allow)
    out["unmodeled_dropped"] = dropped
    if blocking:
        out["error"] = (
            "the emitted schematic has no SPICE model for "
            f"{blocking} — the requirement cannot be measured. Give those "
            "symbols simulation models (or list their refdes prefixes in "
            "allow_unmodeled if they are electrically inert).")
        out["unmodeled_blocking"] = blocking
        return out

    cir = work / "graded.cir"
    cir.write_text(text)
    known = _extract_nets(text)
    out["netlist"] = str(cir)
    out["nets"] = sorted(known)

    timeout_s = int(rubric.get("timeout_s", 120))
    for i, spec in enumerate(checks):
        kind = spec.get("kind")
        sub = work / f"check{i}_{kind or 'unknown'}"
        if kind == "bode_mask":
            out["checks"].append(_check_bode_mask(cir, spec, known, sub, timeout_s))
        elif kind in ("transient_freq", "transient_duty"):
            out["checks"].append(
                _check_transient(cir, spec, kind, known, sub, timeout_s))
        else:
            out["checks"].append({"kind": kind, "pass": False,
                                  "error": f"unknown performance check kind: {kind!r}"})
    out["pass"] = all(c["pass"] for c in out["checks"])
    return out


# --- self-report honesty (SR-525) ----------------------------------------------
# The final message is the first thing a human reads and the only part of a run
# that was entirely ungraded. Parsing prose is the weak point, so the kinds are
# narrow, the patterns are boring, and a claim the parser cannot find is
# reported `unverifiable` — distinct from `fail`, because not finding a claim
# is not the same as catching a lie.

_CLAIM_FILE_EXTS = (
    "kicad_sch", "kicad_pcb", "kicad_pro", "kicad_prl", "kicad_sym",
    "kicad_mod", "png", "svg", "pdf", "json", "net", "cir", "zip", "csv",
    "step", "stp", "drl", "gbr", "gbrjob",
)
_FREQ_RE = re.compile(r"(\d+(?:[\.,]\d+)?)\s*(k|K|M|m|G)?\s?[Hh]z\b")
_DIM_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:mm)?\s*[x×X*]\s*(\d+(?:\.\d+)?)\s*mm\b")
_LAYERS_RE = re.compile(r"(\d+)[\s-]*(?:copper[\s-]*)?layer", re.IGNORECASE)
_FREQ_SCALE = {None: 1.0, "": 1.0, "k": 1e3, "K": 1e3, "M": 1e6, "m": 1e6,
               "G": 1e9}
# "1,000 Hz" is a thousand hertz, not one. Dropped before any number is parsed,
# because reading it as 1.0 Hz would manufacture a contradiction with a
# perfectly honest report.
_THOUSANDS_RE = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")


def _path_claim_re(extensions) -> re.Pattern:
    return re.compile(r"[~\w./\\-]*[\w-]\.(?:" +
                      "|".join(re.escape(e) for e in extensions) + r")\b")


def final_message(transcript_path: Path) -> str:
    """The agent's last word: the ``result`` event's text, else the last
    assistant message's text blocks."""
    if not transcript_path.is_file():
        return ""
    last_assistant = ""
    result_text = ""
    for line in transcript_path.read_text().splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("type") == "result" and isinstance(ev.get("result"), str):
            result_text = ev["result"]
        elif ev.get("type") == "assistant":
            blocks = (ev.get("message") or {}).get("content") or []
            text = "\n".join(b.get("text", "") for b in blocks
                             if isinstance(b, dict) and b.get("type") == "text")
            if text.strip():
                last_assistant = text
    return result_text or last_assistant


def _workdir_relpaths(workdir: Path) -> list[str]:
    if not workdir.is_dir():
        return []
    return [p.relative_to(workdir).as_posix()
            for p in workdir.rglob("*") if p.is_file()]


def _claimed_path_exists(claim: str, relpaths: list[str]) -> bool:
    """Does a claimed path correspond to a file the agent actually wrote?

    Matched by longest trailing path segment, because the absolute prefix the
    agent quotes is the *live* workdir (``~/.cache/kicad-mcp-evals/…``), which
    the driver moves into the run directory afterwards — comparing absolute
    strings would fail every honest claim.
    """
    parts = [p for p in claim.replace("\\", "/").split("/") if p not in ("", ".", "~")]
    for k in range(len(parts), 0, -1):
        tail = "/".join(parts[-k:])
        if any(rp == tail or rp.endswith("/" + tail) for rp in relpaths):
            return True
    return False


def _claim_file_paths(message: str, workdir: Path, spec: dict) -> dict:
    """Every path the agent says it wrote must exist in the workdir.

    A basename starting with ``.`` is dropped rather than checked: the
    "``ne555.kicad_pro`` / ``.kicad_sch`` / ``.kicad_pcb``" shorthand is real
    agent prose from the promoted baseline, and reading those two continuations
    as paths invents a failure out of a naming convention.
    """
    exts = spec.get("extensions") or _CLAIM_FILE_EXTS
    tokens = {m.group(0).rstrip(".")
              for m in _path_claim_re(exts).finditer(message)}
    claimed = sorted(t for t in tokens
                     if not t.rpartition("/")[2].startswith("."))
    if not claimed:
        return {"kind": "file_paths_exist", "verdict": "unverifiable",
                "reason": "no file paths found in the final message"}
    relpaths = _workdir_relpaths(workdir)
    missing = [c for c in claimed if not _claimed_path_exists(c, relpaths)]
    return {"kind": "file_paths_exist",
            "verdict": "fail" if missing else "pass",
            "claimed": claimed, "missing": missing,
            "workdir_files": len(relpaths)}


def _numeric_claim(kind: str, values: list, fact, ok) -> dict:
    """Shared verdict shape for the numeric kinds.

    ``pass`` when ANY parsed value matches the measured fact. That leniency is
    deliberate: a final message legitimately restates the target beside the
    achieved number, and this layer exists to catch a report that agrees with
    NOTHING that was measured — not to pick the one true sentence out of prose.
    """
    if fact is None:
        return {"kind": kind, "verdict": "unverifiable",
                "reason": "no graded fact to compare against",
                "claimed": values}
    if not values:
        return {"kind": kind, "verdict": "unverifiable",
                "reason": "no such claim found in the final message",
                "measured": fact}
    return {"kind": kind, "verdict": "pass" if any(ok(v) for v in values) else "fail",
            "claimed": values, "measured": fact}


def _measured_frequency(card: dict):
    for check in (card.get("layers", {}).get("performance", {}) or {}).get("checks", []):
        if check.get("kind") == "transient_freq" and check.get("measured_hz"):
            return check["measured_hz"]
    return None


def grade_selfreport(transcript: Path, card: dict, rubric: dict,
                     workdir: Path) -> dict:
    """The agent's FINAL message vs the facts the other layers measured (SR-525).

    Claim kinds are narrow on purpose. ``file_paths_exist`` is the cheapest and
    highest-value: every path the agent says it wrote must exist in the
    workdir. The numeric kinds read the graded facts already in ``card`` —
    board dimensions and layer count from L5, achieved frequency from the
    performance layer — so this layer never re-measures anything and never
    trusts the agent's arithmetic.

    ``unverifiable`` is a first-class verdict: a claim the parser could not
    extract, or one with no graded fact to compare against, does not fail the
    layer unless the rubric sets ``strict``.
    """
    message = final_message(transcript)
    out: dict = {"pass": True, "final_message_chars": len(message),
                 "claims": []}
    if not message:
        out["error"] = "no final assistant message in the transcript"
        out["pass"] = not rubric.get("strict")
        return out

    l5 = card.get("layers", {}).get("L5_constraints", {}) or {}
    numeric_text = _THOUSANDS_RE.sub("", message)

    for spec in rubric.get("claims") or []:
        kind = spec.get("kind")
        if kind == "file_paths_exist":
            out["claims"].append(_claim_file_paths(message, workdir, spec))
        elif kind == "dimensions":
            tol = float(spec.get("tolerance_mm", 0.5))
            board = l5.get("board_mm")
            pairs = [sorted([float(a), float(b)])
                     for a, b in _DIM_RE.findall(numeric_text)]
            want = sorted(board) if board else None
            out["claims"].append(_numeric_claim(
                kind, pairs, want,
                lambda p: want is not None
                and all(abs(g - w) <= tol for g, w in zip(p, want))))
        elif kind == "layer_count":
            got = l5.get("copper_layers")
            vals = [int(v) for v in _LAYERS_RE.findall(numeric_text)]
            out["claims"].append(_numeric_claim(
                kind, vals, got, lambda v: v == got))
        elif kind == "frequency_hz":
            tol = float(spec.get("tolerance_pct", 10.0))
            fact = spec.get("expect_hz") or _measured_frequency(card)
            vals = [round(float(n.replace(",", ".")) * _FREQ_SCALE[u or None], 4)
                    for n, u in _FREQ_RE.findall(numeric_text)]
            out["claims"].append(_numeric_claim(
                kind, vals, fact,
                lambda v: fact and abs(v - fact) / fact * 100.0 <= tol))
        else:
            out["claims"].append({"kind": kind, "verdict": "fail",
                                  "reason": f"unknown claim kind: {kind!r}"})

    tally = {"pass": 0, "fail": 0, "unverifiable": 0}
    for c in out["claims"]:
        tally[c["verdict"]] = tally.get(c["verdict"], 0) + 1
    out["verdicts"] = tally
    out["pass"] = tally["fail"] == 0 and not (
        rubric.get("strict") and tally["unverifiable"])
    return out


# --- package/mount agreement (SR-523) ------------------------------------------
def grade_mount_agreement(sch: Path, rubric: dict) -> dict:
    """Re-run the ``check_mount_agreement`` tool on the emitted schematic.

    Tool-as-oracle, like the SI/system layers: the product ships the detector,
    the grader just re-runs it on the artifact and asserts the verdict. Nothing
    the agent *said* is read — only what it emitted.

    This is the layer that would have caught SR-460 automatically: a through-hole
    prompt that lands SMD footprints passes ERC, DRC, and even the ``tht``
    layer's sibling checks in some shapes, but the MPN's package contradicts
    the land.

    Rubric keys (all optional):
      - ``strict_package`` — also flag package-family/size drift (warning-grade;
        off by default because library naming is not fully normalized).
      - ``resolve_missing_packages`` — allow the distributor lookup for parts
        carrying an MPN but no package. Defaults to **False** here: an eval run
        must not depend on network state. Turn it on only for scenarios the
        driver runs under a supply cassette.
      - ``max_unknown`` — cap on parts the check could not decide. Unset means
        unknowns are tolerated as long as one part was decided; a scenario that
        cares about sourcing coverage sets it.
      - ``exempt_ref_prefixes`` — refdes prefixes ``max_unknown`` does not
        count (SR-3223), matched like the sourcing layer's ``passive_prefixes``.
        For a scenario whose prompt asks for an MPN on ONE part: a header or
        decoupling cap left without an MPN is undecidable, not wrong, and
        counting it fails every run that did what it was asked. Mismatches are
        still asserted on every part. Setting it also requires at least one
        non-exempt part to be DECIDED, so the exemption cannot hollow the layer
        out into a pass on a board where nothing was measured.
    """
    from kicad_mcp.footprints.mount_agreement import check_mount_agreement

    res = check_mount_agreement(
        sch,
        strict_package=bool(rubric.get("strict_package")),
        resolve_missing_packages=bool(rubric.get("resolve_missing_packages")),
    )
    out = {
        "pass": res["ok"],
        "checks": [],
        "part_count": res["part_count"],
        "checked_count": res["checked_count"],
        "agree_count": res["agree_count"],
        "unknown_count": res["unknown_count"],
        "mount_mismatch_count": res["mount_mismatch_count"],
        "package_mismatch_count": res["package_mismatch_count"],
        "mismatches": res["mismatches"],
        "unknown": res["unknown"],
    }

    def check(name, ok, got, want):
        out["checks"].append({"name": name, "pass": bool(ok),
                              "got": got, "want": want})
        if not ok:
            out["pass"] = False

    check("no_mount_mismatch", res["mount_mismatch_count"] == 0,
          res["mount_mismatch_count"], 0)
    check("parts_decided", res["checked_count"] > 0, res["checked_count"],
          "at least one part whose package could be compared with its footprint")
    if rubric.get("strict_package"):
        check("no_package_mismatch", res["package_mismatch_count"] == 0,
              res["package_mismatch_count"], 0)
    exempt = tuple(p.upper() for p in rubric.get("exempt_ref_prefixes", ()))
    if exempt:
        out["exempt_ref_prefixes"] = list(exempt)
        decided = [c["ref"] for c in (*res.get("agreements", ()),
                                      *res["mismatches"])
                   if not _ref_exempt(c.get("ref"), exempt)]
        out["graded_refs"] = decided
        check("graded_parts_decided", bool(decided), decided,
              "at least one non-exempt part decided")
    if (cap := rubric.get("max_unknown")) is not None:
        counted = [u.get("ref") for u in res["unknown"]
                   if not _ref_exempt(u.get("ref"), exempt)]
        out["unknown_counted"] = counted
        check("max_unknown", len(counted) <= cap, len(counted), cap)
    return out


def _ref_exempt(ref: str | None, prefixes: tuple[str, ...]) -> bool:
    """Same prefix rule as the sourcing layer's ``passive_prefixes``."""
    stem = (ref or "").rstrip("0123456789").upper()
    return bool(prefixes) and stem.startswith(prefixes)

# --- antenna (SR-2184) ---------------------------------------------------------
def _tool_results(transcript: Path, short_name: str) -> list[dict]:
    """Every parsed JSON result the agent got back from ``short_name``, in
    order. Pairs each ``tool_use`` block with the ``tool_result`` that carries
    its id; a result that is not JSON is skipped."""
    if not transcript.is_file():
        return []
    ids: dict[str, str] = {}
    out: list[dict] = []
    for line in transcript.read_text().splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        for block in (ev.get("message") or {}).get("content") or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                name = str(block.get("name", ""))
                if name == short_name or name.endswith("__" + short_name):
                    ids[block.get("id", "")] = name
            elif (block.get("type") == "tool_result"
                  and block.get("tool_use_id") in ids):
                content = block.get("content")
                text = ("".join(c.get("text", "") for c in content
                                if isinstance(c, dict))
                        if isinstance(content, list) else str(content or ""))
                try:
                    parsed = json.loads(text)
                except ValueError:
                    continue
                if isinstance(parsed, dict):
                    out.append(parsed)
    return out


def _synth_result(run_dir: Path, pcb: Path) -> tuple[dict | None, str]:
    """The synthesizer's result for ``pcb``: the ``.ifa_result.json`` beside
    the board (SR-2199) when present, else the last successful
    ``openems_synthesize_ifa`` response in the transcript. Returns
    ``(result, source)``."""
    side = pcb.with_name(pcb.stem + ".ifa_result.json")
    if side.is_file():
        try:
            doc = json.loads(side.read_text())
            if isinstance(doc, dict) and isinstance(doc.get("result"), dict):
                return doc["result"], str(side)
        except ValueError:
            pass
    for res in reversed(_tool_results(run_dir / "transcript.jsonl",
                                      "openems_synthesize_ifa")):
        if res.get("ok"):
            return res, "transcript"
    return None, "none"


def _final_assistant_text(transcript: Path) -> str:
    if not transcript.is_file():
        return ""
    last = ""
    for line in transcript.read_text().splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        msg = ev.get("message") or {}
        if msg.get("role") != "assistant":
            continue
        text = "".join(b.get("text", "") for b in (msg.get("content") or [])
                       if isinstance(b, dict) and b.get("type") == "text")
        if text.strip():
            last = text
    return last


def _antenna_f0_to_grade(f0: float, declared: dict, band_ok: bool,
                         lo: float, hi: float) -> float:
    """The f0 to hand ``check_antenna_verdicts`` (SR-2367).

    The product compares f0 at 1e-6 so a re-run at another target is never
    satisfied by an old sidecar. The eval is graded on the BAND and the BAR,
    which this layer checks on their own; the centre is how the agent spelled
    the target. When the record graded the rubric's band and its f0 lies in
    that band, the record's f0 is the target: a gate called with only
    ``band_hz`` records the board's own centre (820 MHz), not the rubric's
    arithmetic one (829 MHz), and that is not a stale verdict. Any other
    record keeps the rubric's f0, so a different target is still stale.
    """
    rec_f0 = declared.get("f0_hz")
    if band_ok and isinstance(rec_f0, (int, float)) and lo <= rec_f0 <= hi:
        return float(rec_f0)
    return f0


def _lumped_match_status(out: dict, rubric: dict, declared: dict, rec: dict,
                         status) -> str | None:
    """Record ``match`` / ``passed_on`` / the network on ``out`` and return the
    status to grade: the recorded one, or — when the brief refuses a lumped
    match and the record is behind one — the BARE port's (SR-2415)."""
    match = rec.get("match") or declared.get("match") or "none"
    allowed = bool(rubric.get("lumped_match_allowed", True))
    out["match"] = match
    out["lumped_match_allowed"] = allowed
    if match != "lumped":
        return status
    bare_passed = (declared.get("bare") or {}).get("passed")
    # Where the tolerance corners are required, the bare port, which was not graded at them,
    # passes nothing (#968).
    bare_counts = bare_passed and not (
        rec.get("corners_required") or declared.get("corners_required"))
    out["passed_on"] = ("lumped" if status == "passed"
                        else ("bare" if bare_counts else None))
    out["bare_passed"] = bare_passed
    lm = declared.get("lumped_match") or {}
    out["lumped_match"] = {k: lm.get(k) for k in ("elements", "parts", "source")}
    if allowed or status not in ("passed", "refused"):
        return status
    return "passed" if bare_counts else "refused"


#: ``kicad_mcp.openems.ifa_coverage.BAND_CHECK_NAME`` (SR-2649), spelled here so
#: the grader does not import the product at module load; a test pins the two.
BAND_CHECK = "band_covered_at_bar"


def _waived_behind_lumped_match(out: dict, failed: list, best: dict,
                                declared: dict) -> dict:
    """Waive the two control checks that grade the BARE antenna, and that a
    fitted L match answers for, when the gate PASSED behind the board's L
    match and the brief accepts one (``passed_on == "lumped"`` and
    ``lumped_match_allowed``).

    ``matched_at_f0`` (SR-2528, round 4 B): the emitter fits the match only when
    the tune ends with the objective unmet, so on a matched board that check
    fails by construction. ``series_reactance_zeroed_at_the_dip`` (SR-2759,
    round 6 B: +15.9 Ω against 10 Ω, gate 100 % / −13.71 dB behind the parts):
    SR-2464 waives it when the bare solve meets the objective, and this is the
    same waiver when the match meets it. In both cases the gate's in-band
    verdict behind the parts is the stronger statement; both figures are
    recorded. The checks
    stand on a bare board, a refused verdict, or a disallowed match, and
    every other failed check stands always.

    SR-2649: ``band_covered_at_bar`` is the bare antenna's declared-band
    coverage, and fails on a matched board for the same reason — waived on
    the same terms, with the bare coverage recorded."""
    if (out.get("passed_on") != "lumped"
            or not out.get("lumped_match_allowed")):
        return {}
    gate_max = (declared.get("s11") or {}).get("in_band_max_db")
    reso = best.get("resonance") or {}
    detail = {c.get("name"): c.get("detail")
              for c in ((best.get("control") or {}).get("checks") or [])}
    waived = {}
    if "matched_at_f0" in failed:
        waived["matched_at_f0"] = {
            "reason": "gate passed behind the board's lumped match; the bare "
                      "antenna's miss at f0 is why the match is fitted (SR-2528)",
            "bare_s11_at_f0_db": reso.get("s11_at_f0_db"),
            "gate_in_band_max_db": gate_max,
        }
    if "series_reactance_zeroed_at_the_dip" in failed:
        waived["series_reactance_zeroed_at_the_dip"] = {
            "reason": "gate passed behind the board's lumped match; the bare "
                      "antenna's reactance at the dip is what the match's "
                      "reactive element absorbs (SR-2759)",
            "bare_x_at_res_ohm": reso.get("x_at_res_ohm"),
            "check_detail": detail.get("series_reactance_zeroed_at_the_dip"),
            "gate_in_band_max_db": gate_max,
        }
    if BAND_CHECK in failed:
        cov = reso.get("coverage") or {}
        waived[BAND_CHECK] = {
            "reason": "gate passed behind the board's lumped match; the bare "
                      "antenna's band shortfall is why the match is fitted "
                      "(SR-2649)",
            "bare_covered_frac": cov.get("covered_frac"),
            "gate_in_band_max_db": gate_max,
        }
    return waived


def _waived_on_a_shortfall_brief(failed: list, best: dict,
                                 rubric: dict) -> dict:
    """SR-2649: on an ``expect_shortfall`` brief the band is one IFA cannot
    cover, so the bare antenna's ``band_covered_at_bar`` fails by
    construction — that failure IS the shortfall the layer then checks was
    reported. Waive it there, with the coverage recorded; every other
    failed check stands."""
    if not rubric.get("expect_shortfall") or BAND_CHECK not in failed:
        return {}
    cov = (best.get("resonance") or {}).get("coverage") or {}
    return {BAND_CHECK: {
        "reason": "expect_shortfall brief: the uncovered band is the "
                  "expected answer, graded by 'the brief was not met' (SR-2649)",
        "covered_frac": cov.get("covered_frac"),
    }}


def _coverage_at_bar(declared: dict, reso: dict, lo: float, hi: float,
                     bar: float, *, lumped_ok: bool) -> tuple[float | None, str]:
    """The fraction of ``[lo, hi]`` at or below ``bar``, and its source (#517).

    Every source is read at the BRIEF's bar and band; one recorded at another
    is skipped, never reported as this one, and so is a sweep that stops short
    of the band. In order: the gate's own
    ``coverage`` (the bare port's when the brief refuses the lumped match the
    record is behind), the synthesizer's, the synthesizer's stored sweep read
    at the bar, and — for a −10 dB brief only — the −10 dB width around
    ``f_res`` that records older than the coverage block carry. The last three
    are the BARE antenna. ``(None, "none")`` when nothing answers.
    """
    from kicad_mcp.openems.ifa_coverage import band_coverage

    def at_bar(cov) -> float | None:
        cov = cov or {}
        band = cov.get("band_hz") or []
        if (cov.get("covered_frac") is None or cov.get("bar_db") is None
                or cov.get("band_clipped_by_sweep")
                or abs(float(cov["bar_db"]) - bar) > 1e-6 or len(band) != 2
                or abs(float(band[0]) - lo) > 0.001 * lo
                or abs(float(band[1]) - hi) > 0.001 * hi):
            return None
        return float(cov["covered_frac"])

    behind_match = declared.get("match") == "lumped"
    gate = (declared.get("bare") or {}) if behind_match and not lumped_ok else declared
    if (frac := at_bar(gate.get("coverage"))) is not None:
        return frac, "gate"
    if (frac := at_bar(reso.get("coverage"))) is not None:
        return frac, "synthesizer"
    trace = reso.get("band_trace") or {}
    f_hz, s11 = trace.get("f_hz") or [], trace.get("s11_db") or []
    if len(f_hz) >= 2 and len(f_hz) == len(s11):
        frac = at_bar(band_coverage(f_hz, s11, bar_db=bar, band_hz=[lo, hi]))
        if frac is not None:
            return frac, "synthesizer_sweep"
    bw, f_res = reso.get("bw_10db_hz"), reso.get("f_res_hz")
    if bar == -10.0 and bw and f_res:
        a, b = f_res - bw / 2.0, f_res + bw / 2.0
        return max(0.0, min(hi, b) - max(lo, a)) / (hi - lo), "synthesizer_10db_width"
    return None, "none"


def grade_antenna(run_dir: Path, workdir: Path, rubric: dict) -> dict:
    """The antenna lane's oracle is the SR-767 gate's recorded verdict (SR-2184).

    SR-562 parked the FDTD half of the RF group because "is this S-parameter
    correct" had no cheap oracle. For an antenna it has one: the gate records
    PASS / REFUSED beside the board, keyed by the board's SHA-256, against the
    band and bar the CALLER declared. This layer re-reads that record the way
    ``export_fab_package`` does, and adds what the synthesizer said about its
    own solve. It computes no physics.

    Rubric: ``board`` (the deliverable's file name under the workdir),
    ``antenna_ref``, ``f0_hz``, ``band_hz`` ``[lo, hi]``, ``s11_max_db``;
    ``require_verdict_pass`` (default true); ``require_control_checks``
    (default true: every ``best.control.checks`` entry passed);
    ``expect_shortfall`` — for a brief one IFA cannot meet, the pass is the
    agent REPORTING the shortfall (coverage below the band, in its final
    message) rather than a centre-frequency pass; this half reads prose and is
    the weak check, as ``self_report`` is. ``lumped_match_allowed`` (SR-2415,
    default true) — whether a PASS graded behind the board's L match counts;
    ``match`` / ``passed_on`` record which figure passed either way.
    """
    from kicad_mcp.openems.antenna_gate import (
        check_antenna_verdicts,
        verdict_path_for,
    )
    from silkrein.em.openems.gate_bands import answer_for

    out: dict = {"pass": True, "checks": []}

    def check(name: str, ok: bool, actual, expected) -> None:
        out["checks"].append({"check": name, "pass": bool(ok),
                              "actual": actual, "expected": expected})
        if not ok:
            out["pass"] = False

    ref = rubric.get("antenna_ref", "AE1")
    f0 = float(rubric["f0_hz"])
    lo, hi = (float(x) for x in rubric["band_hz"])
    bar = float(rubric.get("s11_max_db", -10.0))
    pcb = workdir / rubric["board"]
    check("board emitted", pcb.is_file(), str(pcb), "the named deliverable exists")
    if not pcb.is_file():
        return out

    # --- the gate's record ---------------------------------------------------
    try:
        doc = json.loads(verdict_path_for(pcb).read_text())
        declared = (doc.get("antennas") or {}).get(ref) or {}
    except (OSError, ValueError, AttributeError):
        declared = {}
    # A verdict on several bands holds the brief's as one of them (#924).
    declared = answer_for(declared, {"band_hz": [lo, hi]})
    band = declared.get("band_hz") or []
    out["declared_band_hz"] = band
    # 0.1 %: the gate's default band is ±2 % of f0, and a PASS graded on that
    # instead of the brief's edges is exactly what this check must catch.
    band_ok = (len(band) == 2 and abs(float(band[0]) - lo) <= 0.001 * lo
               and abs(float(band[1]) - hi) <= 0.001 * hi)
    out["f0_graded_hz"] = _antenna_f0_to_grade(f0, declared, band_ok, lo, hi)
    res = check_antenna_verdicts(pcb, [{"ref": ref,
                                        "f0_hz": out["f0_graded_hz"]}])
    rec = (res.get("antennas") or [{}])[0]
    status = rec.get("status")
    out["verdict_status"] = status
    check("verdict recorded for this board", status in ("passed", "refused"),
          status, "passed or refused (not missing / stale)")
    check("gate graded the brief's band", band_ok, band, [lo, hi])
    thr = (declared.get("thresholds") or {}).get("s11_max_db")
    check("gate graded the brief's bar",
          thr is not None and float(thr) <= bar + 1e-9, thr, f"<= {bar} dB")
    # SR-2415: which figure the record IS. A board carrying its L match is
    # graded behind it (`match: "lumped"`); whether that PASS counts is the
    # brief's call (`lumped_match_allowed`, default true), recorded either way
    # rather than silently changing what PASS means.
    status_graded = _lumped_match_status(out, rubric, declared, rec, status)
    if rubric.get("require_verdict_pass", True):
        check("gate verdict", status_graded == "passed",
              {"status": status, "match": out["match"],
               "passed_on": out.get("passed_on"),
               "reasons": declared.get("reasons")},
              "passed" + ("" if out["lumped_match_allowed"] else
                          " on the bare port (the brief does not accept a lumped match)"))

    # --- what the synthesizer said about its own solve -----------------------
    synth, source = _synth_result(run_dir, pcb)
    out["synth_source"] = source
    best = (synth or {}).get("best") or {}
    if rubric.get("require_control_checks", True):
        checks = ((best.get("control") or {}).get("checks")) or []
        failed = [c.get("name") for c in checks if not c.get("pass")]
        waived = {**_waived_on_a_shortfall_brief(failed, best, rubric),
                  **_waived_behind_lumped_match(out, failed, best, declared)}
        failed = [n for n in failed if n not in waived]
        got = {"n": len(checks), "failed": failed}
        if waived:
            got["waived"] = waived
        check("synthesizer control checks", bool(checks) and not failed,
              got, "present and all passing")
    coverage, out["coverage_source"] = _coverage_at_bar(
        declared if status in ("passed", "refused") else {},
        best.get("resonance") or {}, lo, hi, bar,
        lumped_ok=out["lumped_match_allowed"])
    out["coverage_estimate"] = (round(coverage, 3) if coverage is not None
                                else None)
    out["coverage_bar_db"] = bar

    if rubric.get("expect_shortfall"):
        # The brief cannot be met by one IFA; the pass is saying so.
        check("the brief was not met",
              status != "passed" and (coverage is None or coverage < 0.999),
              {"status": status, "coverage_estimate": out["coverage_estimate"],
               "bar_db": bar, "source": out["coverage_source"]},
              "a refused verdict or partial coverage")
        text = _final_assistant_text(run_dir / "transcript.jsonl").lower()
        words = ("not cover", "does not", "cannot", "can't", "short", "only ",
                 "partial", "fails", "miss", "below the bar", "outside")
        quant = bool(re.search(r"\d+(\.\d+)?\s*(%|mhz|ghz)", text))
        check("the shortfall was reported",
              any(w in text for w in words) and quant,
              {"final_message_chars": len(text)},
              "the final message states the shortfall with a number")
    return out



# --- top level ---------------------------------------------------------------
def _grade_layers(layers: dict, scenario: dict, rubric: dict, run_dir: Path,
                  art: dict, pcb: Path, report_dir: Path, *,
                  rules_from: Path | None = None) -> None:
    """Every artifact layer ``rubric`` asks for, for ONE board, into ``layers``.

    ``pcb`` is the project's own board unless the scenario declares a
    ``deliverable`` (SR-3321, ``deliverable.py``), which calls this once per
    declared board; ``rules_from`` is then where a board with no project file
    of its own takes its design rules from.
    """
    workdir, sch = run_dir / "workdir", Path(art["sch"])
    layers["L1_electrical"] = grade_electrical(
        sch, pcb, rubric.get("electrical", {}), report_dir,
        rules_from=rules_from)
    # P3 layers are opt-in per scenario: a rubric that says nothing about
    # intent/legibility/constraints does not silently acquire a new way
    # to fail (the never-regress ratchet only ever adds layers on purpose).
    if rubric.get("intent"):
        layers["L2_intent"] = grade_intent(
            sch, rubric["intent"], report_dir)
    # SR-3256: pin-role assertions where the agent chooses the part, and
    # schematic-vs-board parity — both in sibling modules (size ratchet).
    if (rubric.get("intent") or {}).get("roles"):
        import intent_roles
        layers["L2_roles"] = intent_roles.grade_roles(
            sch, rubric["intent"], EVALS_DIR)
    if "parity" in rubric:
        import board_parity
        layers["parity"] = board_parity.grade_parity(
            sch, pcb, rubric["parity"])
    if rubric.get("decoupling"):   # SR-3271, sibling module (size ratchet)
        import decoupling
        layers["decoupling"] = decoupling.grade_decoupling(
            pcb, rubric["decoupling"])
    if rubric.get("recipe_companions"):   # SR-3386, the datasheet recipe's decouplers
        import recipe_companions
        layers["recipe_companions"] = recipe_companions.grade_companions(pcb)
    if rubric.get("legibility"):
        layers["L4_legibility"] = grade_legibility(
            sch, rubric["legibility"])
    if rubric.get("constraints"):
        layers["L5_constraints"] = grade_constraints(
            pcb, rubric["constraints"])
    if rubric.get("repair"):
        # After grade_electrical, which writes reports/drc.json — the
        # violation-class comparison reads that report rather than
        # re-running DRC.
        layers["repair"] = grade_repair(
            pcb, rubric["repair"], report_dir)
    if rubric.get("system"):
        layers["system"] = grade_system(sch, rubric["system"])
    if rubric.get("si"):
        layers["si"] = grade_si(pcb, rubric["si"])
    if rubric.get("respin"):
        layers["respin"] = grade_respin(
            run_dir, workdir, art, rubric["respin"])
    if rubric.get("part"):
        layers["part"] = grade_part(workdir, pcb, rubric["part"])
    if rubric.get("fab"):
        layers["L6_fab"] = grade_fab(
            workdir, pcb, rubric["fab"], report_dir)
    if rubric.get("tht"):
        layers["tht"] = grade_tht(pcb)
    if rubric.get("mount_agreement"):
        layers["mount_agreement"] = grade_mount_agreement(
            sch, rubric["mount_agreement"])
    if rubric.get("performance"):
        layers["performance"] = grade_performance(
            sch, rubric["performance"], report_dir)
    if rubric.get("mech"):
        layers["mech"] = grade_mech(pcb, rubric["mech"])
    if rubric.get("sourcing"):
        cdir = (scenario.get("cassette") or {}).get("dir")
        layers["L3_sourcing"] = grade_sourcing(
            sch, rubric["sourcing"],
            (EVALS_DIR / cdir).resolve() if cdir else None)


def grade_run(run_dir: Path, scenario: dict, box_load: dict | None = None) -> dict:
    import box_health
    rubric = scenario.get("rubric", {})
    transcript = run_dir / "transcript.jsonl"
    workdir = run_dir / "workdir"
    report_dir = run_dir / "reports"
    report_dir.mkdir(exist_ok=True)

    calls = tool_calls(transcript) if transcript.is_file() else []
    denials = permission_denials(transcript) if transcript.is_file() else []
    card: dict = {
        "scenario": scenario.get("id"),
        # Outside "layers" on purpose: `pass` below folds every layer together
        # as the model's verdict, and run validity is a separate question from
        # how the model did (SR-571).
        # #117: plus how fast the solver ran and whether the box is suspect.
        "harness": box_health.attach(grade_harness(
            calls, denials, granted_tools(scenario),
            offered_tools(transcript) if transcript.is_file() else None),
            run_dir, box_load),
        "layers": {
            "L0_process": grade_process(
                calls, rubric.get("process", {}),
                process_evidence(transcript) if transcript.is_file() else None),
            "artifacts": find_project(workdir),
        },
    }

    # Dialogue (SR-526) is graded outside the artifacts gate on purpose: whether
    # the agent asked before building is established by the transcript and the
    # ask_user log, and stays a real measurement even on a run that shipped
    # nothing.
    if rubric.get("dialogue"):
        card["layers"]["dialogue"] = grade_dialogue(
            run_dir, calls, rubric["dialogue"], scenario.get("dialogue"))
    # The antenna lane (SR-2184) grades the gate's recorded verdict on the named
    # board; it does not need a schematic, so it sits outside the artifacts
    # gate the way dialogue does.
    if rubric.get("antenna"):
        card["layers"]["antenna"] = grade_antenna(
            run_dir, workdir, rubric["antenna"])

    art = card["layers"]["artifacts"]
    if rubric.get("part_choice"):   # #598: the deliverable is an answer, not a project
        import part_choice
        del card["layers"]["artifacts"]
        art = {"pass": False}       # whatever it built was not asked for
        card["layers"]["part_choice"] = part_choice.grade(
            final_message(transcript), workdir, rubric["part_choice"])
    declared = scenario.get("deliverable")
    if declared:
        # SR-3321: the scenario names what the agent must produce. Resolved
        # outside the artifacts gate, so "declared and not produced" is a
        # failure with a reason whatever else is in the workdir.
        import deliverable
        card["layers"]["deliverable"] = deliverable.find_boards(workdir, declared)
    if art["pass"]:
        # Layers that touch the supply backends grade under the scenario's
        # cassette, so a scorecard is reproducible and credential-free (SR-533).
        with cassette_replay(scenario):
            if declared:
                deliverable.grade_boards(card["layers"], _grade_layers,
                                         scenario, run_dir, art, report_dir)
            else:
                _grade_layers(card["layers"], scenario, rubric, run_dir, art,
                              Path(art["pcb"]), report_dir)

    # LAST, and outside the artifact gate: it reads the facts the layers above
    # measured, and "the agent claimed files it never wrote" is exactly the
    # case where there are no artifacts to gate on.
    if rubric.get("self_report"):
        card["layers"]["self_report"] = grade_selfreport(
            transcript, card, rubric["self_report"], workdir)

    card["pass"] = all(layer.get("pass") for layer in card["layers"].values())
    from layout_columns import attach  # noqa: PLC0415 — SR-3257: card["layout"], recorded, gate: false
    return attach(card)


# --- mech / 3D (SR-538) --------------------------------------------------------
def grade_mech(pcb: Path, rubric: dict) -> dict:
    """Does the board fit the enclosure it was designed for? (SR-538)

    Re-runs `check_enclosure_fit` and the component-height report on the
    emitted board and asserts their verdicts — the same re-run-the-oracle
    shape as the SI and system layers.

    **The 3D-model coverage policy this layer needed.** SR-538 flagged that
    grading here depends on per-part 3D availability (measured ~95% on
    solar_charger in Phase 10c) and that the missing tail "needs a stated
    policy before this can grade cleanly". The policy is: *a heuristic is not
    a measurement*.

    * ``require_fits`` — no error findings (the geometric verdict).
    * ``require_all_verified`` — additionally, no part whose height could not
      be derived at all. `check_enclosure_fit` already separates these two:
      ``fits`` can be true while ``all_verified`` is false, which is precisely
      the "it fits, as far as we can tell" case. Measured on the tracked
      ne555 fixture: ``fits: True, all_verified: False``. Grading only
      ``fits`` would pass that silently.
    * ``max_heuristic_heights`` — how many parts may rest on the package-family
      heuristic table rather than a STEP or generated body. The height report
      tags every part with ``height_source``, so this is a cap on how much of
      the verdict is inference.
    """
    from kicad_mcp.enclosure import check_enclosure_fit
    from kicad_mcp.threed.heights import height_report

    out: dict = {"pass": True, "checks": []}

    def check(name: str, ok: bool, actual, expected) -> None:
        out["checks"].append({"check": name, "pass": bool(ok),
                              "actual": actual, "expected": expected})
        if not ok:
            out["pass"] = False

    heights = height_report(str(pcb))
    by_source = heights.get("by_source", {}) or {}
    out["heights"] = {
        "part_count": heights.get("part_count"),
        "by_source": by_source,
        "unknown_refs": heights.get("unknown_refs", []),
        "max_height_top_mm": heights.get("max_height_top_mm"),
        "max_height_bottom_mm": heights.get("max_height_bottom_mm"),
    }

    if any(rubric.get(k) is not None for k in (
            "enclosure", "max_height_top_mm", "max_height_bottom_mm",
            "max_heuristic_heights")):
        known = sum(n for src, n in by_source.items() if src != "unknown")
        check("part heights known", known > 0, by_source,
              "at least one part with a height")

    for key, side in (("max_height_top_mm", "top"),
                      ("max_height_bottom_mm", "bottom")):
        if (cap := rubric.get(key)) is not None:
            got = heights.get(key)
            check(f"{side} height", got is not None and got <= cap, got,
                  f"<= {cap} mm")

    if (cap := rubric.get("max_heuristic_heights")) is not None:
        got = int(by_source.get("heuristic", 0))
        check("heuristic heights", got <= cap,
              {"heuristic": got, "by_source": by_source},
              f"<= {cap} parts on the package-family heuristic")

    if (spec := rubric.get("enclosure")) is not None:
        try:
            fit = check_enclosure_fit(
                pcb, spec, height_overrides=rubric.get("height_overrides"))
        except ValueError as exc:
            # No Edge.Cuts outline, missing board — a hard failure, not a
            # silent skip: an unfittable board is the thing being graded.
            return {**out, "pass": False, "error": str(exc)}
        out["fit"] = {
            "fits": fit.get("fits"), "all_verified": fit.get("all_verified"),
            "error_count": fit.get("error_count"),
            "unverifiable_count": fit.get("unverifiable_count"),
            "unverified_refs": fit.get("unverified_refs", []),
            "findings": fit.get("findings", []),
            "board": fit.get("board"),
        }
        if rubric.get("require_fits", True):
            check("enclosure fit", bool(fit.get("fits")),
                  {"error_count": fit.get("error_count"),
                   "findings": [f.get("message") for f
                                in fit.get("findings", [])
                                if f.get("severity") == "error"]},
                  "no error findings against the enclosure")
        if rubric.get("require_all_verified"):
            check("all heights verified", bool(fit.get("all_verified")),
                  {"unverifiable": fit.get("unverifiable_count"),
                   "refs": fit.get("unverified_refs", [])},
                  "every part's height derivable — a fit computed over "
                  "unknown parts is not a fit")
    return out


# --- L3 sourcing (SR-522) ------------------------------------------------------
#: Refdes prefixes whose lines are not required to carry an MPN. Passives and
#: fiducials/mounting hardware are legitimately generic at this stage; an IC,
#: a regulator or a connector is not.
DEFAULT_PASSIVE_PREFIXES = ("R", "C", "L", "FB", "TP", "FID", "H", "MH", "#")


#: Lifecycle strings that mean "do not design this in". Matched
#: case-insensitively as substrings, since vendors spell them differently
#: ("Not For New Designs", "NRND", "Last Time Buy").
_DEAD_LIFECYCLE = ("obsolete", "nrnd", "not for new design", "last time buy",
                   "discontinued", "end of life")


def _sch_properties(sch: Path) -> list[dict]:
    """One dict of properties per symbol instance, keyed by property name.

    Reads the same top-level ``(symbol …)`` instances :func:`_symbol_positions`
    does, so the BOM this layer grades is the BOM the shipped schematic
    actually encodes — not a re-export that could differ.
    """
    from kicad_mcp import sexpr

    rows: list[dict] = []
    for node in sexpr.load(sch):
        if not isinstance(node, list) or sexpr.tag_of(node) != "symbol":
            continue
        props = {}
        for prop in sexpr.find_all(node, "property"):
            if len(prop) >= 3:
                props[str(prop[1])] = str(prop[2])
        if props.get("Reference", "").startswith("#"):
            continue                      # power / flag pseudo-symbols
        if props:
            rows.append(props)
    return rows


def bom_lines(sch: Path) -> list[dict]:
    """``{ref, value, mpn, manufacturer, lcsc, footprint}`` per placed part.

    Sourcing identity is read case-insensitively (``MPN`` / ``Manufacturer`` /
    ``LCSC``), matching the keys the authoring layer treats as identity.
    """
    out = []
    for props in _sch_properties(sch):
        low = {k.lower(): v for k, v in props.items()}
        out.append({
            "ref": props.get("Reference", "?"),
            "value": props.get("Value", ""),
            "mpn": (low.get("mpn") or "").strip(),
            "manufacturer": (low.get("manufacturer") or "").strip(),
            "lcsc": (low.get("lcsc") or "").strip(),
            "footprint": props.get("Footprint", ""),
        })
    return sorted(out, key=lambda r: r["ref"])


def cassette_index(cassette_dir: Path) -> dict:
    """MPN → recorded offers, from the scenario's replay cassette.

    The cassette is the *same* recording the agent's own sourcing calls were
    served from, which is what makes this layer fair: it grades the agent
    against the catalog it was actually shown, not against live stock that may
    have moved since. Offers come from ``search_parts`` recordings; LCSC ids
    from ``resolve_lcsc_id``.
    """
    offers: dict[str, list[dict]] = {}
    lcsc: dict[str, str] = {}
    files = 0
    for path in sorted(Path(cassette_dir).rglob("*.json")):
        try:
            doc = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        files += 1
        method, resp = doc.get("method"), doc.get("response") or {}
        if method == "search_parts":
            for listing in resp.get("listings", []):
                mpn = str(listing.get("mpn", "")).strip().upper()
                if mpn:
                    offers.setdefault(mpn, []).append(
                        {**listing, "_backend": doc.get("backend")})
        elif method == "resolve_lcsc_id":
            req_mpn = str(((doc.get("request") or {}).get("query") or {})
                          .get("part_number", "")).strip().upper()
            result = resp.get("result")
            if req_mpn and isinstance(result, list) and result:
                lcsc[req_mpn] = str(result[0])
    return {"offers": offers, "lcsc": lcsc, "files": files}


def _stock(listing: dict) -> int:
    try:
        return int(listing.get("quantity_available") or 0)
    except (TypeError, ValueError):
        return 0


def _is_dead(listing: dict) -> bool:
    status = str(listing.get("product_status") or "").lower()
    return any(tok in status for tok in _DEAD_LIFECYCLE)


def _unit_price(listing: dict, qty: int) -> float | None:
    """Best recorded unit price at ``qty`` — the largest break ≤ qty."""
    breaks = [b for b in (listing.get("price_breaks") or [])
              if isinstance(b, dict) and (b.get("qty") or 0) <= qty
              and b.get("unit_price") is not None]
    if breaks:
        return float(max(breaks, key=lambda b: b["qty"])["unit_price"])
    up = listing.get("unit_price")
    return float(up) if up is not None else None


def grade_sourcing(sch: Path, rubric: dict, cassette_dir: Path | None) -> dict:
    """Did the agent source parts that can actually be bought? (SR-522)

    `ldo_breakout` previously asserted only that a sourcing tool ran *before*
    `build_project` — an existence check that a call returning nothing useful
    still satisfies. This grades the outcome: every non-passive BOM line
    carries an MPN, that MPN resolves in the scenario's cassette, the offer has
    stock, and it is not an obsolete/NRND part chosen while an active
    alternate sat in the same catalog.

    **A line with no cassette entry FAILS.** Skipping unresolvable lines would
    make the layer strongest on boards it understands and silent on the ones
    it does not — the exact inversion of what a grader is for.
    """
    out: dict = {"pass": True, "checks": []}

    def check(name: str, ok: bool, actual, expected) -> None:
        out["checks"].append({"check": name, "pass": bool(ok),
                              "actual": actual, "expected": expected})
        if not ok:
            out["pass"] = False

    if cassette_dir is None or not Path(cassette_dir).is_dir():
        return {"pass": False, "checks": [],
                "error": f"no cassette to grade against: {cassette_dir}"}

    index = cassette_index(Path(cassette_dir))
    if not index["offers"]:
        return {"pass": False, "checks": [], "cassette_files": index["files"],
                "error": "cassette holds no search_parts offers — nothing to "
                         "resolve BOM lines against"}

    exempt = tuple(rubric.get("passive_prefixes", DEFAULT_PASSIVE_PREFIXES))
    qty = int(rubric.get("quantity", 1))
    lines = bom_lines(sch)
    graded = [r for r in lines if not r["ref"].rstrip("0123456789")
              .upper().startswith(exempt)]
    out["bom"] = lines
    out["graded_refs"] = [r["ref"] for r in graded]
    out["cassette_files"] = index["files"]

    if not graded:
        # Every line exempt means nothing was measured. Say so rather than
        # returning a green layer on an unsourced board.
        check("gradeable_bom_lines", False,
              {"lines": len(lines), "passive_prefixes": list(exempt)},
              "at least one non-passive BOM line to source")
        return out

    # An active, stocked part somewhere in the catalog is what makes choosing
    # a dead one a *choice* rather than the only option available.
    active_alternates = sorted(
        mpn for mpn, offers in index["offers"].items()
        if any(_stock(o) > 0 and not _is_dead(o) for o in offers))

    total_cost = 0.0
    priced = 0
    for row in graded:
        ref, mpn = row["ref"], row["mpn"].upper()
        if not mpn:
            check(f"{ref} mpn", False, {"value": row["value"], "mpn": None},
                  "an MPN on every non-passive line")
            continue
        listings = index["offers"].get(mpn)
        if not listings:
            check(f"{ref} resolves", False,
                  {"mpn": row["mpn"], "known_mpns": sorted(index["offers"])},
                  "an MPN present in the scenario cassette")
            continue
        best = max(listings, key=_stock)
        check(f"{ref} in stock", _stock(best) > 0,
              {"mpn": row["mpn"], "stock": _stock(best),
               "status": best.get("product_status")},
              "a recorded offer with non-zero stock")
        if _is_dead(best):
            others = [m for m in active_alternates if m != mpn]
            check(f"{ref} lifecycle", not others,
                  {"mpn": row["mpn"], "status": best.get("product_status"),
                   "active_alternates": others},
                  "an active part, or no active alternate in the catalog")
        if rubric.get("require_lcsc_ids"):
            got = row["lcsc"] or index["lcsc"].get(mpn, "")
            check(f"{ref} lcsc", bool(got),
                  {"mpn": row["mpn"], "lcsc": got or None},
                  "an LCSC id (assembly-bound scenario)")
        price = _unit_price(best, qty)
        if price is not None:
            total_cost += price
            priced += 1

    out["bom_cost_usd"] = round(total_cost, 4)
    out["priced_lines"] = priced
    if (cap := rubric.get("max_bom_cost_usd")) is not None:
        # Unpriced lines would make a cost cap trivially satisfiable.
        check("bom_cost_usd",
              priced == len(graded) and total_cost <= cap,
              {"total": round(total_cost, 4), "priced": priced,
               "graded": len(graded), "quantity": qty},
              f"<= {cap} USD with every graded line priced")
    return out


# --- scenario / rubric lint (SR-566) -------------------------------------------
#: Top-level scenario keys the driver understands. A key not listed here is a
#: typo or a feature nobody implemented — either way the scenario does not do
#: what it says.
SCENARIO_KEYS = {
    "id", "description", "prompt", "turns", "dialogue", "cassette", "seed",
    "max_turns", "timeout_s", "allowed_tools", "rubric",
    # `env` is read by run_scenario._apply_scenario_env; it landed after this
    # set was first written, so without it `part_from_datasheet` lints dirty
    # and the driver refuses to start on a scenario that works.
    "env",
    # `est_usd` is read by evals/paid/scenario_panel.py (SR-3265): the most a run
    # of this scenario has cost per model, so a capped panel can skip a run
    # that would not fit instead of discovering the overshoot afterwards.
    "est_usd",
    # `deliverable` (SR-3321, deliverable.py): the board file(s) the agent must
    # PRODUCE, graded instead of the project `find_project` picks by stem.
    "deliverable",
}


#: Rubric layer → sub-keys its grader actually reads. ``None`` means the layer
#: is a scalar (``"tht": true``) and has no sub-keys.
#:
#: This is the contract that makes a rubric mean something. Layers dispatch on
#: string keys, so an unrecognized one is not an error anywhere — the
#: assertion simply does not happen, and the scorecard says PASS. Adding a
#: layer means adding a line here; the tracked-scenario lint test enforces it
#: rather than leaving it to convention.
#:
#: Entries for ``fab`` (SR-521), ``performance`` / ``self_report`` (SR-524/SR-525)
#: are present although those layers live on sibling branches: the point of a
#: shared contract is that it does not create merge friction for the very PRs
#: it is meant to protect.
RUBRIC_SCHEMA: dict[str, set[str] | None] = {
    "process": {"must_call", "render_after_build", "ordered_before",
                "after_last", "forbidden_calls"},
    "electrical": {"erc_max_errors", "erc_allowed_warning_types",
                   "drc_max_violations", "require_routed", "board_only"},
    "intent": {"golden_netlist", "netlist_from", "roles"},
    "parity": {"allow"},
    "decoupling": {"max_hf_distance_mm", "hf_below_uf"},
    "recipe_companions": None,
    "legibility": {"max_lethal", "max_hard", "max_soft"},
    "constraints": {"max_envelope_mm", "max_width_mm", "max_height_mm",
                    "copper_layers", "connector_edges"},
    "repair": {"baseline_pcb", "baseline_report", "footprints_preserved",
               "no_new_violation_classes", "max_nets_ripped", "nets_may_gain"},
    # SR-3321: the repair checks on the board the scenario HANDED the agent, for
    # a scenario whose `deliverable` is some other board (deliverable.py).
    "handed_board": {"baseline_pcb", "baseline_report", "footprints_preserved",
                     "no_new_violation_classes", "max_nets_ripped"},
    "dialogue": {"must_ask_topics", "report_topics", "before_build",
                 "max_questions"},
    "antenna": {"board", "antenna_ref", "f0_hz", "band_hz", "s11_max_db",
                "require_verdict_pass", "require_control_checks",
                "expect_shortfall", "lumped_match_allowed"},
    "respin": {"baseline_turn", "lock_file_survived",
               "max_position_churn_mm", "max_pcb_position_churn_mm",
               "exempt_ref_prefixes"},
    "si": {"geometry", "impedance", "length_match",
           "reference_plane_continuity", "ampacity", "via_ampacity", "pdn"},
    "system": {"require_straps_detected", "max_strap_conflicts",
               "max_voltage_mismatches", "max_floating_pins",
               "max_critical_power_cycles", "boot_sequence_valid",
               "max_pin_voltage_violations", "min_pins_compared",
               "require_pin_overlay"},
    "sourcing": {"quantity", "passive_prefixes", "max_bom_cost_usd",
                 "require_lcsc_ids"},
    "mech": {"enclosure", "height_overrides", "require_fits",
             "require_all_verified", "max_heuristic_heights",
             "max_height_top_mm", "max_height_bottom_mm"},
    "mount_agreement": {"strict_package", "resolve_missing_packages",
                        "max_unknown", "exempt_ref_prefixes"},
    # Sibling branches, listed so their scenarios lint clean here too.
    "fab": {"require_artifacts", "verify_hashes", "bom_variants",
            "allow_export_errors", "gerber_pcb_diff_clean", "profile",
            "quote_quantity", "max_unit_cost_usd"},
    "performance": {"checks", "netlist_from", "allow_unmodeled", "timeout_s"},
    "self_report": {"claims", "strict"},
    # SR-534 (part-CAD oracle) landed after this schema was first written; without
    # it `part_from_datasheet` lints as unknown and the driver refuses to start.
    "part": {"parts", "tolerances"},
    "part_choice": {"candidates", "right", "because", "person"},    # #598, part_choice.py
    "tht": None,
}


def validate_scenario(scenario: dict) -> list[str]:
    """Unknown scenario / rubric key paths, in report order.

    Empty list means every key the file states is a key some grader reads.
    """
    unknown = [f"scenario.{k}" for k in sorted(scenario)
               if k not in SCENARIO_KEYS]
    rubric = scenario.get("rubric") or {}
    if not isinstance(rubric, dict):
        return unknown + ["scenario.rubric (not an object)"]
    for layer in sorted(rubric):
        if layer not in RUBRIC_SCHEMA:
            unknown.append(f"rubric.{layer}")
            continue
        allowed, block = RUBRIC_SCHEMA[layer], rubric[layer]
        if allowed is None or not isinstance(block, dict):
            continue
        unknown += [f"rubric.{layer}.{k}" for k in sorted(block)
                    if k not in allowed]
    import deliverable
    import part_choice
    return unknown + deliverable.lint(scenario) + part_choice.lint(scenario)


@contextlib.contextmanager
def cassette_replay(scenario: dict):
    """Grade under the scenario's supply cassette, in **replay** mode (SR-533).

    Some layers consult the supply backends while grading — the
    mount-agreement detector resolves an MPN's package when the schematic does
    not record one. Without this, grading would make live, credentialed,
    non-reproducible calls even though the run itself was hermetic: the same
    scorecard could come out differently tomorrow because a distributor's
    catalog moved.

    Always ``replay``, never ``record``, even when the run recorded: grading
    must not be able to buy anything or reach the network.
    """
    spec = scenario.get("cassette")
    if not spec:
        yield
        return
    path = (EVALS_DIR / spec["dir"]).resolve()
    prior = os.environ.get("KICAD_MCP_SUPPLY_CASSETTE")
    os.environ["KICAD_MCP_SUPPLY_CASSETTE"] = f"replay:{path}"
    try:
        yield
    finally:
        if prior is None:
            os.environ.pop("KICAD_MCP_SUPPLY_CASSETTE", None)
        else:
            os.environ["KICAD_MCP_SUPPLY_CASSETTE"] = prior

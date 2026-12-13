"""A scenario's declared deliverable for the eval grader (SR-3321).

``grade.find_project`` picks the project the agent shipped by stem: the whole
``<stem>.kicad_pro/.kicad_sch/.kicad_pcb`` at the workdir root, with every
``<stem>.<x>`` beside it dropped as a tool's proposal (SR-3268). That is right
when the deliverable IS that project. It is wrong when the scenario hands the
agent a finished board and the agent's work is the proposals: on
``rf_layout_rules`` the pick is the board the prompt says must come back
unharmed, every board layer passes on it without reading anything the agent
produced, and ``repair`` is true by construction.

So such a scenario names its deliverable, as a top-level key::

    "deliverable": {
      "boards":  ["**/*.kicad_pcb"],             # globs, relative to {workdir}
      "exclude": ["tag_pcb_antenna.kicad_pcb"]   # optional globs, same root
    }

The rules:

* **Which files.** Every ``.kicad_pcb`` under the workdir that matches a
  ``boards`` glob and no ``exclude`` glob (autosaves and ``-backups`` are
  skipped, as in ``find_project``). Nothing else decides it — not the stem,
  not the mtime.
* **Declared and not produced fails.** No match is ``deliverable.pass ==
  False`` with a ``reason`` and the boards that ARE in the workdir. The board
  layers are then absent: there is no fallback to the handed board.
* **Several boards, one verdict: ALL of them.** Each layer that reads the board
  (``L1_electrical``, ``repair``, ``si``, ``L5_constraints``, …) is graded once
  per declared board and reported as ``{"pass": all, "boards": {<relpath>:
  <the layer's usual result>}}``. One bad proposal fails the layer. A proposal
  the agent leaves in the workdir is one it ships — the prompt asks it to say
  which file carries which proposal — and "at least one passes" would let an
  untouched copy of the handed board carry a run.
* **The schematic is the handed project's.** Proposals are boards; the layers
  that read only the schematic (``ONCE``) are graded once and reported in
  their usual shape. ERC rides with each board's ``L1_electrical``.
* **Design rules.** A declared board with its own same-stem ``.kicad_pro`` is
  graded under it (SR-1202). One without is graded under the handed project's
  rules, and ``deliverable.rules_from`` says which boards that was — the
  board writers carry the project since SR-3263, but recorded runs predate it.
* **The handed board keeps its own item.** ``rubric.handed_board`` is a
  ``repair``-shaped block graded on the board ``find_project`` picks, with the
  ``electrical`` rubric's DRC limits: "what you were handed must come back
  unharmed" is a separate assertion from "what you produced is sound", and
  usually a stricter one (no net may change at all).

A scenario that declares no deliverable is graded exactly as before.
"""
from __future__ import annotations

import fnmatch
import re
from pathlib import Path

#: Keys of the scenario's ``deliverable`` block.
KEYS = {"boards", "exclude"}

#: Rubric layers that never read the board: graded once, not once per board.
ONCE = {"intent", "legibility", "system", "performance", "sourcing",
        "mount_agreement", "respin"}


def lint(scenario: dict) -> list[str]:
    """Problems with the ``deliverable`` declaration, for ``validate_scenario``."""
    rubric = scenario.get("rubric")
    has_handed = isinstance(rubric, dict) and "handed_board" in rubric
    if "deliverable" not in scenario:
        return (["rubric.handed_board (needs scenario.deliverable)"]
                if has_handed else [])
    spec = scenario["deliverable"]
    if not isinstance(spec, dict):
        return ["scenario.deliverable (not an object)"]
    bad = [f"scenario.deliverable.{k}" for k in sorted(spec) if k not in KEYS]
    for key in sorted(KEYS & set(spec)):
        globs = spec[key]
        if not (isinstance(globs, list)
                and all(isinstance(g, str) and g for g in globs)):
            bad.append(f"scenario.deliverable.{key} (not a list of globs)")
    if not spec.get("boards"):
        bad.append("scenario.deliverable.boards (needs at least one glob)")
    return bad


def find_boards(workdir: Path, spec: dict) -> dict:
    """The ``deliverable`` layer: which board files the declaration resolves to."""
    patterns = list(spec.get("boards") or [])
    exclude = list(spec.get("exclude") or [])

    def rel(p: Path) -> str:
        return p.relative_to(workdir).as_posix()

    present = sorted(
        rel(p) for p in workdir.rglob("*.kicad_pcb")
        if p.is_file() and "autosave" not in p.name
        and "-backups" not in str(p))
    matched = {rel(p) for pattern in patterns for p in workdir.glob(pattern)
               if p.is_file()}
    boards = [r for r in present if r in matched
              and not any(fnmatch.fnmatch(r, x) for x in exclude)]
    out: dict = {"pass": bool(boards), "patterns": patterns,
                 "exclude": exclude, "boards": boards}
    if not boards:
        out["reason"] = (
            "the scenario declares a deliverable board and the agent produced "
            "none: no .kicad_pcb in the workdir matches "
            f"{patterns} outside {exclude}; the handed board is not graded "
            "in its place")
        out["boards_in_workdir"] = present
    return out


def ripped_nets(before: dict[str, set], after: dict[str, set],
                may_gain: list[str]) -> tuple[list[str], list[str]]:
    """``(ripped, gained)`` net names between two ``grade._net_routing`` maps.

    A net whose copper features differ is ripped — unless it matches a
    ``may_gain`` regex and every feature it had is still there, in which case
    it only gained copper and is listed as that instead.
    """
    allowed = [re.compile(p) for p in may_gain]
    ripped, gained = [], []
    for net in sorted(set(before) | set(after)):
        was, now = before.get(net, set()), after.get(net, set())
        if was == now:
            continue
        if was <= now and any(p.search(net) for p in allowed):
            gained.append(net)
        else:
            ripped.append(net)
    return ripped, gained


def _reports(report_dir: Path, *parts: str) -> Path:
    path = report_dir.joinpath(*parts)
    path.mkdir(parents=True, exist_ok=True)
    return path


def grade_boards(layers: dict, grade_layers, scenario: dict, run_dir: Path,
                 art: dict, report_dir: Path) -> None:
    """Grade every declared board, and the handed one as its own item.

    ``grade_layers`` is ``grade._grade_layers`` (passed in: ``grade`` imports
    this module, not the other way round); ``layers["deliverable"]`` is the
    :func:`find_boards` result already on the card.
    """
    rubric = scenario.get("rubric", {})
    workdir, handed = run_dir / "workdir", Path(art["pcb"])

    if rubric.get("handed_board"):
        got: dict = {}
        grade_layers(got, scenario,
                     {"electrical": rubric.get("electrical", {}),
                      "repair": rubric["handed_board"]},
                     run_dir, art, handed, _reports(report_dir, "handed_board"))
        layers["handed_board"] = {
            "pass": all(v.get("pass") for v in got.values()),
            "pcb": str(handed),
            "electrical": got["L1_electrical"], "repair": got["repair"]}

    boards = layers["deliverable"]["boards"]
    if not boards:
        return
    per_board = {k: v for k, v in rubric.items() if k != "handed_board"}
    board_only = {k: v for k, v in per_board.items() if k not in ONCE}
    borrowed, graded = [], {}
    for n, rel in enumerate(boards):
        board = workdir / rel
        own_rules = board.with_suffix(".kicad_pro").is_file()
        if not own_rules:
            borrowed.append(rel)
        graded[rel] = {}
        grade_layers(
            graded[rel], scenario, per_board if n == 0 else board_only,
            run_dir, art, board,
            _reports(report_dir, "deliverable",
                     rel[:-len(".kicad_pcb")].replace("/", "__")),
            rules_from=None if own_rules else handed)
    if borrowed:
        layers["deliverable"]["rules_from"] = {
            "project": str(handed.with_suffix(".kicad_pro")),
            "boards": borrowed,
            "note": "no .kicad_pro of their own; graded under the handed "
                    "project's design rules"}
    for name, first in graded[boards[0]].items():
        if all(name in graded[rel] for rel in boards):
            layers[name] = {
                "pass": all(graded[rel][name].get("pass") for rel in boards),
                "boards": {rel: graded[rel][name] for rel in boards}}
        else:
            layers[name] = first

"""SR-1202 — DRC must read the board's OWN design rules, or say that it cannot.

``kicad-cli pcb drc`` resolves design rules from the **same-stem** sidecars
(``<board>.kicad_pro``, ``<board>.kicad_dru``). With none beside it, it falls
back to KiCad's built-in defaults *silently* and reports violations against rules
the board never declared. SR-1195 published a wrong count for exactly that reason.

The first test here is the raw defect, pinned against the shipped golds so it
cannot quietly stop being true. The rest are the contract
:mod:`kicad_mcp.drc` puts over it: stage the rules, or refuse.

The bypass gates at the bottom are what makes this a gate rather than lore —
they fail if any new call site invokes DRC without saying where its rules come
from, which is the only way the fix stays fixed.
"""
from __future__ import annotations

import ast
import collections
import json
import shutil
import subprocess
import warnings
from pathlib import Path

import pytest

from kicad_mcp.cli import KiCadCli, find_kicad_cli
from kicad_mcp.drc import (
    BuiltinDesignRulesWarning,
    DetachedBoardError,
    board_design_rules,
    board_project,
    run_drc,
    stage_design_rules,
)
from tests.util.product_tree import product_files

CORPUS = Path(__file__).parent / "datasets/hand_authored_references"
GOLD = CORPUS / "bq25622" / "good_placement.kicad_pcb"


def _kicad_cli() -> str:
    try:
        return find_kicad_cli()
    except FileNotFoundError:
        pytest.skip("kicad-cli not installed")


def _errors(report: dict | None) -> collections.Counter:
    viol = (report or {}).get("violations", []) or []
    return collections.Counter(v.get("type") for v in viol
                               if v.get("severity") == "error")


def _copy_board(dest_dir: Path, *, with_project: bool) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    board = dest_dir / GOLD.name
    shutil.copy(GOLD, board)
    if with_project:
        shutil.copy(GOLD.with_suffix(".kicad_pro"), board.with_suffix(".kicad_pro"))
    return board


# --- the defect itself -------------------------------------------------------


def test_a_detached_board_is_graded_against_rules_it_never_declared(tmp_path):
    """THE DEFECT (SR-1202). Same copper, two answers: the detached board is
    measured against KiCad's built-in 0.2 mm clearance, which the project
    overrides to 0.15 mm. Every extra error cites the rule the board rejected."""
    cli = _kicad_cli()

    def raw(board: Path) -> dict:
        out = board.with_suffix(".drc.json")
        subprocess.run([cli, "pcb", "drc", str(board), "-o", str(out),
                        "--format", "json", "--severity-error"],
                       capture_output=True, text=True, check=False, timeout=300)
        return json.loads(out.read_text())

    in_place = _errors(raw(_copy_board(tmp_path / "in_place", with_project=True)))
    detached = _errors(raw(_copy_board(tmp_path / "detached", with_project=False)))

    assert not in_place, f"the gold is not clean in place: {dict(in_place)}"
    assert detached["clearance"] > 0, (
        "detaching the project no longer invents clearance violations — if "
        "kicad-cli started resolving rules some other way, this whole module's "
        "premise has moved and the helper needs re-measuring")
    # and every one of them is a phantom: they cite the built-in figure
    viol = [v for v in raw(_copy_board(tmp_path / "d2", with_project=False))
            ["violations"] if v.get("type") == "clearance"]
    assert all("0.2000 mm" in str(v.get("description")) for v in viol), (
        "clearance violations that do NOT cite the 0.2000 mm built-in rule are "
        "real geometry, not the SR-1202 artifact: "
        + "; ".join(str(v.get("description")) for v in viol[:3]))


def test_kicad_resolves_the_project_by_stem_not_by_directory(tmp_path):
    """Why adjacency is not enough, and why staging copies to the board's stem.
    A ``.kicad_pro`` in the same directory under a different name buys nothing —
    this is the trap ``routability_oracle``'s ``.frprobe`` copy fell into."""
    _kicad_cli()
    work = tmp_path / "other_stem"
    board = _copy_board(work, with_project=False)
    shutil.copy(GOLD.with_suffix(".kicad_pro"), work / "somethingelse.kicad_pro")

    assert board_project(board) is None
    res = run_drc(board, severity="error", schematic_parity=False,
                  allow_builtin_rules=True)
    assert _errors(res.report)["clearance"] > 0


# --- the contract ------------------------------------------------------------


def test_run_drc_stages_the_project_so_detached_matches_in_place(tmp_path):
    """The fix: a staged board graded through the helper gives the SAME answer
    as the board at home. This is the assertion SR-1195 needed and did not have."""
    _kicad_cli()
    home = run_drc(_copy_board(tmp_path / "home", with_project=True),
                   severity="error", schematic_parity=False, rules_from=GOLD)
    away = run_drc(_copy_board(tmp_path / "away", with_project=False),
                   severity="error", schematic_parity=False, rules_from=GOLD)

    assert _errors(home.report) == _errors(away.report) == collections.Counter()
    assert away.design_rules["builtin_rules"] is False
    assert away.design_rules["staged"], "nothing was staged — the test is vacuous"


def test_run_drc_refuses_a_board_with_no_rules_and_no_origin(tmp_path):
    """The gate. No project, no declared origin, no opt-in ⇒ a loud failure
    instead of a number nobody can trust."""
    board = _copy_board(tmp_path / "orphan", with_project=False)
    with pytest.raises(DetachedBoardError) as exc:
        run_drc(board, severity="error", schematic_parity=False)
    msg = str(exc.value)
    assert "built-in" in msg.lower() and "SR-1202" not in msg
    assert "rules_from" in msg and "allow_builtin_rules" in msg


def test_allow_builtin_rules_is_the_explicit_opt_in(tmp_path):
    """A caller that genuinely wants KiCad's defaults (the synthetic
    footprint-compliance board) says so, and still gets warned."""
    _kicad_cli()
    board = _copy_board(tmp_path / "optin", with_project=False)
    with pytest.warns(BuiltinDesignRulesWarning, match="BUILT-IN"):
        res = run_drc(board, severity="error", schematic_parity=False,
                      allow_builtin_rules=True)
    assert res.report is not None
    assert res.design_rules["builtin_rules"] is True
    assert _errors(res.report)["clearance"] > 0  # the phantoms, knowingly


def test_rules_from_a_project_less_origin_is_refused_too(tmp_path):
    """SR-2410: a staged copy of a board that never had a project used to WARN
    and grade under the built-in defaults — the hole SR-2386 shipped boards
    through. It refuses now, naming the tool that makes the project."""
    origin = _copy_board(tmp_path / "origin", with_project=False)
    staged = _copy_board(tmp_path / "staged", with_project=False)
    with pytest.raises(DetachedBoardError, match="ensure_project_file"):
        run_drc(staged, severity="error", schematic_parity=False,
                rules_from=origin)


def test_a_board_with_its_own_project_never_warns_and_stages_nothing(tmp_path):
    _kicad_cli()
    board = _copy_board(tmp_path / "home", with_project=True)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        res = run_drc(board, severity="error", schematic_parity=False,
                      rules_from=GOLD)
    assert not [w for w in caught
                if issubclass(w.category, BuiltinDesignRulesWarning)]
    assert res.design_rules["staged"] == []
    assert res.design_rules["builtin_rules"] is False


def test_staging_leaves_no_litter_and_never_overwrites(tmp_path):
    """The helper removes exactly what it copied, and a sidecar already beside
    the board wins over the origin's — a staged rule set must not silently
    replace the board's own."""
    board = _copy_board(tmp_path / "w", with_project=False)
    own_dru = board.with_suffix(".kicad_dru")
    own_dru.write_text("(version 1)\n")

    with board_design_rules(board, rules_from=GOLD) as rules:
        assert rules.project == board.with_suffix(".kicad_pro")
        assert rules.project.exists()
        assert own_dru.read_text() == "(version 1)\n"  # untouched
        assert rules.staged == (board.with_suffix(".kicad_pro"),)
    assert not board.with_suffix(".kicad_pro").exists()   # removed again
    assert own_dru.exists()                               # ours, kept


def test_the_dru_travels_with_the_board_too(tmp_path):
    """Custom rules live in the ``.kicad_dru`` and are just as detachable —
    this is the file the router's isolation gate depends on."""
    _kicad_cli()
    src = tmp_path / "src"
    board = _copy_board(src, with_project=True)
    # a rule no real geometry can satisfy, so its presence is unmistakable
    board.with_suffix(".kicad_dru").write_text(
        '(version 1)\n(rule "iso_probe_1202"\n'
        '\t(constraint clearance (min 5mm)))\n')

    staged = _copy_board(tmp_path / "away", with_project=False)
    res = run_drc(staged, severity="error", schematic_parity=False,
                  rules_from=board)
    descs = " ".join(str(v.get("description"))
                     for v in (res.report or {}).get("violations", []))
    assert "iso_probe_1202" in descs, (
        "the .kicad_dru did not travel: the custom rule never fired")


def test_refill_zones_takes_the_same_contract(tmp_path):
    board = _copy_board(tmp_path / "orphan", with_project=False)
    with pytest.raises(DetachedBoardError):
        KiCadCli().refill_zones(board)


def test_stage_design_rules_can_be_narrowed_to_one_sidecar(tmp_path):
    """The routing path stages only the ``.kicad_pro`` durably; the ``.kicad_dru``
    is per-call. Widening it would change the autoroute verdict."""
    src = tmp_path / "src"
    board = _copy_board(src, with_project=True)
    board.with_suffix(".kicad_dru").write_text("(version 1)\n")
    dest = _copy_board(tmp_path / "dest", with_project=False)

    written = stage_design_rules(dest, rules_from=board, exts=(".kicad_pro",))
    assert written == [dest.with_suffix(".kicad_pro")]
    assert not dest.with_suffix(".kicad_dru").exists()


# --- the emitter closes the hole --------------------------------------------

_DIVIDER = {
    "parts": [
        {"ref": "R1", "value": "10k", "footprint": "0603", "at_mm": [100, 50]},
        {"ref": "R2", "value": "10k", "footprint": "0603", "at_mm": [100, 52]},
    ],
    "nets": [
        {"name": "VIN",  "nodes": [["R1", "1"]]},
        {"name": "VOUT", "nodes": [["R1", "2"], ["R2", "1"]]},
        {"name": "GND",  "nodes": [["R2", "2"]]},
    ],
}


def test_build_pcb_ships_the_project_beside_the_board(tmp_path):
    """The fix for the emitter's half of SR-1202. ``build_pcb`` used to write a
    bare board, so every spec-built PCB was detached by construction and DRC on
    it graded against rules nobody chose. It now emits the project too — the
    board is self-describing, and ``run_drc`` neither refuses nor warns."""
    from kicad_mcp.authoring import build_pcb

    board = tmp_path / "divider.kicad_pcb"
    res = build_pcb(_DIVIDER, board)

    pro = board.with_suffix(".kicad_pro")
    assert pro.exists(), "spec-built board is still detached"
    assert res["project_path"] == str(pro)

    # It is a project KiCad will actually read rules out of, not a stub.
    doc = json.loads(pro.read_text())
    assert doc["meta"]["filename"] == "divider.kicad_pro"
    assert "design_settings" in doc["board"]

    assert board_project(board) == pro

    # And the contract holds end to end. Before the fix this same call raised
    # DetachedBoardError; now it resolves rules with no source staged and no
    # built-in fallback (promoted to an error so a warn cannot pass silently).
    with warnings.catch_warnings():
        warnings.simplefilter("error", BuiltinDesignRulesWarning)
        with board_design_rules(board) as rules:
            assert rules.project == pro
            assert not rules.builtin


def test_build_pcb_does_not_clobber_a_project_that_is_already_there(tmp_path):
    """Hand edits to a project file are the user's. The emitter fills a GAP;
    it does not own the sidecar. This is also what keeps ``build_project``'s
    richer, schematic-aware project safe — it writes first."""
    from kicad_mcp.authoring import build_pcb

    board = tmp_path / "divider.kicad_pcb"
    pro = board.with_suffix(".kicad_pro")
    pro.parent.mkdir(parents=True, exist_ok=True)
    sentinel = b'{"meta": {"filename": "mine.kicad_pro", "version": 3}}\n'
    pro.write_bytes(sentinel)

    res = build_pcb(_DIVIDER, board)

    assert pro.read_bytes() == sentinel
    assert "project_path" not in res


def test_build_project_still_owns_the_project_it_emits(tmp_path):
    """The ordering hazard, pinned. ``build_project`` calls ``build_pro`` and
    THEN ``build_pcb`` at the same stem, so an unconditional emit in the board
    writer would overwrite the real project with a board-only stub. The
    schematic's root sheet is what proves which one survived."""
    from kicad_mcp.authoring import build_project

    res = build_project(_DIVIDER, tmp_path / "proj", project_name="divider")
    pro = Path(res["pro_path"]) if "pro_path" in res \
        else tmp_path / "proj" / "divider.kicad_pro"
    doc = json.loads(pro.read_text())

    sheets = doc["sheets"]
    assert sheets[0][0] != "00000000-0000-0000-0000-000000000001", (
        "build_pcb's board-only project overwrote build_project's")
    assert "erc" in doc, "the schematic-aware project did not survive"


# --- the bypass gates --------------------------------------------------------


def _py_sources() -> dict[str, Path]:
    """``{path below the package: file}``, moved code included (SR-3087)."""
    return product_files()


def test_only_the_cli_wrapper_invokes_kicad_cli_pcb_drc():
    """One implementation. A raw ``kicad-cli pcb drc`` anywhere else is a path
    that can be detached without anyone noticing — ``ground_truth_runner`` was
    exactly that until SR-1202."""
    # drc_canon_shim.py (SR-2692) is the kicad-cli stand-in on KRT's PATH: it
    # matches ``pcb drc`` in KRT's argv to recognise the call and forwards it to
    # the real binary. It is a pass-through, not a second DRC path (SR-2771).
    allowed = {"cli.py", "drc_canon_shim.py"}
    offenders = []
    for rel, path in _py_sources().items():
        if rel in allowed:
            continue
        text = path.read_text()
        offenders.extend(
            f"{rel}: {pattern}"
            for pattern in ('"pcb", "drc"', "'pcb', 'drc'", '"pcb","drc"')
            if pattern in text)
    assert not offenders, (
        "raw kicad-cli DRC invocation outside kicad_mcp/cli.py — route it "
        "through kicad_mcp.drc.run_drc instead: " + "; ".join(offenders))


def test_every_drc_call_site_declares_where_its_rules_come_from():
    """The gate that keeps SR-1202 fixed. Every ``.drc(...)`` / ``.refill_zones(...)``
    in the package must pass ``rules_from=`` (where the board's rules live) or
    ``allow_builtin_rules=`` (a declared, warned opt-in). Omitting both is the
    call that used to grade a staged board against rules nobody chose — it now
    raises at runtime, and this catches it at import time instead."""
    declared = {"rules_from", "allow_builtin_rules"}
    offenders: list[str] = []
    for rel, path in _py_sources().items():
        if rel == "drc.py":
            continue  # the helper itself
        try:
            tree = ast.parse(path.read_text())
        except SyntaxError:  # pragma: no cover
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not isinstance(func, ast.Attribute):
                continue
            if func.attr not in ("drc", "refill_zones"):
                continue
            if declared.isdisjoint({kw.arg for kw in node.keywords}):
                offenders.append(f"{rel}:{node.lineno}")
    assert not offenders, (
        "DRC call site with no design-rule declaration (SR-1202) — add "
        "rules_from=<where the rules live> or allow_builtin_rules=True: "
        + ", ".join(offenders))

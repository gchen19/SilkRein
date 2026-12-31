"""#944 — every write of a board, project or rules file in a build goes through the record.

A build notes each such file before it writes it (``board_record``), so that what a
stopped build left is not taken for a hand edit. A write that goes round the record breaks
that for its own file and for every later write of it. Four of those were found by reading;
this test reads instead. It walks the source from ``build_project``, lists each write that
does not go through ``board_record``, and fails on one that ``LEDGER`` does not name.

**When it fails.** If the file can be the ``.kicad_pcb`` / ``.kicad_pro`` / ``.kicad_dru`` of
the build, write it with ``board_record.write_text`` / ``write_bytes``. If it cannot, add
the line it prints to ``LEDGER`` under the reason.

**What it sees.** Any function, method or table of functions that ``build_project`` names,
through any number of calls, re-exports and imports inside functions. A class that is named
counts with all its methods. In those: ``write_text`` / ``write_bytes`` (called or only
named), ``open`` in a mode that writes or is not a literal, ``shutil.copy*`` / ``move``,
``os.replace`` / ``rename`` / ``link``, ``Path.replace`` / ``rename``, a ``refill_zones``
call, and a kicad-cli command that saves the board.

**What it cannot see.**

* *Which file it is.* A path is a variable, often passed through several calls, so every
  raw write is listed and a person says in ``LEDGER`` what it writes. An entry is believed,
  and stays believed when a new caller passes the build's own board to a listed function.
* *Whether the record is open.* A write through ``board_record`` outside a ``board_writes``
  block is noted nowhere, and looks right here. A hierarchical build did that.
* *Code reached by a name in a string* (``getattr``, ``importlib``), and what another
  program writes, but for the two cases above.
* *A sheet-only module*: one in the schematic package whose source names none of the three
  suffixes is taken to write schematics and their sidecars, and is not listed.

``test_loop_board_is_recorded_944.py`` runs builds and compares the files with the record,
which covers all four for the paths those builds take.

The files come from ``.github/product_tree.py``; CI runs a test that names it on every PR.
"""
from __future__ import annotations

import pytest

from tests.util import board_write_scan as scan

ROOTS = (("silkrein.authoring.authoring.project_builder", "build_project"),
         ("silkrein.server.tools.authoring", "build_project"))
SUFFIXES = (".kicad_pcb", ".kicad_pro", ".kicad_dru")
_SHEETS = "silkrein.schematic."

_KRT = "silkrein.route.autorouter."
_CORE = "silkrein.core."
_RECIPES = "silkrein.layout.authoring.recipes."
#: ``{why it may: [write, ...]}``. A write that stands n times in one definition is ``(it, n)``.
LEDGER: dict[str, list[str | tuple[str, int]]] = {
    "a JSON, CSV, log or script file": [
        "silkrein.analysis.design_records:_write_json: os.replace -> path",
        "silkrein.analysis.design_records:_write_json: tmp.write_text",
        _CORE + "build_status:Record: os.replace -> self.path",
        _CORE + "build_status:Record: tmp.write_text",
        _CORE + "cli:KiCadCli: report_path.write_text",
        _CORE + "cli:_load_drc_report: report_path.write_text",
        _CORE + "cli:_strip_mcp_columns: csv_path.open",
        _CORE + "drc:_legacy_npth_check: Path(res.artifacts[0]).write_text",
        _CORE + "drc_canon_shim:_write_shim: script.write_text",
        _CORE + "drc_track_shorts:merge_into_report: Path(report_file).write_text",
        "silkrein.em.openems.antenna_gate:write_verdict_sidecar: path.write_text",
        "silkrein.em.openems.antenna_gate:write_zin_sidecar: path.write_text",
        "silkrein.em.openems.health:_redirect_fds_to: open(log_path)",
        "silkrein.em.openems.solve_lock:request_abort: path.write_text",
        _KRT + "krt_run:_Watcher: self.stop_file.write_text",
        _KRT + "krt_run:run_streamed: open(err_path)",
        _KRT + "krt_run:run_streamed: open(out_path)",
        _KRT + "krt_run:run_streamed: out_path.write_text",
        _KRT + "routability_board_rules:hole_clearance_guard: path.write_text",
        _KRT + "routability_diagnose:_probe_once: Path(keep_log).write_text",
        "silkrein.route.intent_krt:krt_route_args: path.write_text",
        "silkrein.server.result_detail:_write_full: path.write_text",
    ],
    "a schematic or its lock": [
        "silkrein.authoring.authoring.rule_sheet_stage:_draw_rule: sch_path.write_bytes",
        "silkrein.schematic.authoring.lockfile:_stamp: p.write_text",
        "silkrein.schematic.authoring.lockfile:save_lock: p.write_text",
        "silkrein.schematic.authoring.sch.hierarchy:_build_root_sch: out.write_text",
    ],
    "the .bak copy of a hand-edited file": [
        "silkrein.authoring.authoring.board_keep:guard_edited_board: shutil.copy2 -> dst",
    ],
    "a probe board in a temporary directory, for a DRC, a render or the routability probe": [
        # #848: the one-track canary board and the rules file under test, in a tempdir
        _CORE + "dru_load:_fires: pcb.write_text",
        _CORE + "dru_load:_fires: pcb.with_suffix('.kicad_dru').write_bytes",
        _CORE + "keepout_zone_flags:shut_copy: shutil.copyfile -> copy",
        _CORE + "keepout_zone_flags:shut_copy: shutil.copyfile -> copy.with_suffix(ext)",
        _CORE + "npth_layers:normalized_copy: out.write_text",
        _CORE + "npth_layers:normalized_copy: shutil.copyfile -> out.with_suffix(ext)",
        _CORE + "threed.model_strip:_write_stripped_copy: copy.write_text",
        _CORE + "threed.model_strip:_write_stripped_copy: shutil.copy2 -> tmp / pro.name",
        _CORE + "zone_ids:renumbered_copy: shutil.copyfile -> out.with_suffix(ext)",
        "silkrein.layout.authoring.pcb.route_feedback:_probe_text: pcb.write_text",
        _RECIPES + "hot_loop_drc:_drc_filter_return_vias: shutil.copy -> probe",
        _RECIPES + "hot_loop_drc:_probe_drc_report: refill_zones(probe)",
        (_RECIPES + "hot_loop_inner_link:generate_inner_links: shutil.copy -> probe", 2),
        _RECIPES + "hot_loop_stubs:generate_pin_escape_stubs: shutil.copy -> probe",
        _RECIPES + "hot_loop_wiring:generate_hot_loop_escape_wiring: shutil.copy -> probe",
        _RECIPES + "thermal_own_net:_landed: refill_zones(probe)",
        _RECIPES + "thermal_own_net:_landed: shutil.copy -> probe",
        _KRT + "krt_pth_layers:normalize: pcb.write_text",
        _KRT + "routability_diagnose:_probe_once: shutil.copy -> probe_in",
    ],
    "a refill: a build refills only the probe boards above": [
        _CORE + "cli:KiCadCli: a program saves the board",
        _CORE + "drc:_refill_normalized: Path(pcb).write_text",
        _CORE + "npth_layers:normalize: pcb.write_text",
        _CORE + "zone_ids:_write: Path(pcb).write_bytes",
        _CORE + "zone_ids:distinct_ids: pcb.write_bytes",
    ],
    "rules copied beside a board that has none: a build's own board has its project": [
        _CORE + "drc:stage_design_rules: shutil.copy -> dest",
    ],
    "the copy an antenna solve reads, in a directory of its own": [
        "silkrein.em.openems.gate_stackup:write_board: out.write_text",
        "silkrein.em.openems.gate_stackup:write_board: shutil.copyfile -> out.with_suffix(ext)",
    ],
    "a router's working copy or output: a build asks KRT for a census, never for a board": [
        _CORE + "zone_fill_transplant:refill_keeping_fills: refill_zones(Path(board))",
        _CORE + "zone_fill_transplant:transplant_unchanged_fills: board.write_text",
        # #1018: the rules file beside KRT's own copy, put back when the run is over
        (_KRT + "krt_hole_rule:held: dru.write_bytes", 2),
        _KRT + "krt_hole_rule:_callers_rules: dru.write_bytes",
        _KRT + "krt_pth_layers:restore: pcb.write_text",
        _KRT + "krt_run:_Watcher: tmp.replace -> self.ckpt",
        _KRT + "krt_run:_Watcher: tmp.write_text",
        _KRT + "krt_run:run_streamed: shutil.copy -> pcb_out",
        _KRT + "pour_confirm:_confirm_in: stripped.write_text",
        _KRT + "pour_confirm:_route_confirm: work.write_text",
        _KRT + "pour_confirm:_stage_rules: shutil.copy -> board.with_suffix(suf)",
        _KRT + "pour_confirm:_write_out: out.write_text",
        _KRT + "pour_confirm:_write_out: shutil.copy -> out.with_suffix(suf)",
        _KRT + "residual_route:add_guide_corridor: pcb_path.write_text",
        _KRT + "residual_route:erase_guide_corridor: pcb_path.write_text",
        _KRT + "residual_route:lock_routed_copper: pcb_path.write_text",
        _KRT + "residual_route:unlock_copper: pcb_path.write_text",
        (_KRT + "routability_backend:KiCadRoutingToolsBackend: shutil.copy -> pcb_out", 5),
        _KRT + "routability_backend:KiCadRoutingToolsBackend: shutil.move -> str(pcb_out)",
        _KRT + "routability_board_rules:_restore_project_rules: out_pro.write_bytes",
        _KRT + "routability_board_rules:_restore_project_rules: shutil.copy -> out_pro",
        _KRT + "routability_board_rules:_stage_project_file: shutil.copy -> dst",
    ],
}
KNOWN = {e if isinstance(e, str) else e[0]: 1 if isinstance(e, str) else e[1]
         for entries in LEDGER.values() for e in entries}

LOOP = "silkrein.layout.authoring.pcb.route_feedback"
NOTED = "            write_text(out_path, text)"


@pytest.fixture(scope="module")
def tree() -> scan.Tree:
    return scan.Tree()


def _found(tree: scan.Tree) -> dict[str, int]:
    return scan.counted(
        w for w in scan.raw_writes(tree, ROOTS)
        if not w.module.startswith(_SHEETS) or any(s in tree.text[w.module] for s in SUFFIXES))


def _new(tree: scan.Tree) -> set[str]:
    return {k for k, n in _found(tree).items() if n > KNOWN.get(k, 0)}


def test_every_write_goes_through_the_record_or_is_in_the_ledger(tree):
    new = _new(tree)
    assert not new, (
        "a build can reach a write that board_record does not see. Write a board file with "
        "board_record.write_text / write_bytes, or add it to LEDGER with the reason:\n  "
        + "\n  ".join(sorted(new)))


def test_the_ledger_has_no_entry_that_is_gone(tree):
    found = _found(tree)
    assert not {k for k, n in KNOWN.items() if found.get(k, 0) < n}


def test_the_walk_reaches_every_module_that_uses_the_record(tree):
    """A walk that went blind would pass: these write the build's own files."""
    writers = {n for n, m in tree.modules.items()
               if any(src == scan.RECORD and name in ("write_text", "write_bytes")
                      for src, name in m.imports.values())}
    assert len(writers) >= 10 and LOOP in writers
    assert writers <= {module for module, _ in scan.reached(tree, ROOTS)}


@pytest.mark.parametrize("raw", [
    "out_path.write_text(text)",                       # the line #944 was filed for
    "out_path.write_bytes(text.encode())",
    "open(out_path, 'w').write(text)",
    "out_path.open(mode='r+').write(text)",
    "put = out_path.write_text; put(text)",
    "import shutil as sh; sh.copy(pcb, out_path)",
    "from shutil import move; move(pcb, out_path)",
    "import os; os.replace(pcb, out_path)",
    "pcb.replace(out_path)",
    "cli.refill_zones(out_path, rules_from=pcb)",
])
def test_a_raw_write_of_the_loops_board_is_found(tree, raw):
    text = tree.text[LOOP]
    assert text.count(NOTED) == 1
    (new,) = _new(tree.replaced(LOOP, text.replace(NOTED, f"            {raw}")))
    assert new.startswith(f"{LOOP}:refine_pcb_by_routability: ")


def test_a_second_write_like_a_listed_one_is_found(tree):
    text = tree.text[LOOP]
    assert text.count("    pcb.write_text(text)\n") == 1
    twice = text.replace("    pcb.write_text(text)\n", "    pcb.write_text(text)\n" * 2)
    assert _new(tree.replaced(LOOP, twice)) == {f"{LOOP}:_probe_text: pcb.write_text"}


@pytest.mark.parametrize("fine", [
    "board_record.write_text(out_path, text)", "open(out_path).read()",
    "text.replace('a', 'b')", "replace(circuit, parts=[])", "out_path.open('rb').read()"])
def test_what_is_no_raw_write_is_not_found(tree, fine):
    text = tree.text[LOOP].replace(
        NOTED, f"            from silkrein.core.authoring import board_record\n            {fine}")
    assert not _new(tree.replaced(LOOP, text))

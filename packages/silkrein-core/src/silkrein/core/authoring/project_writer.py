"""Minimal ``.kicad_pro`` emission.

``kicad-cli sch erc`` refuses to run without a matching project file. The
project just needs ``meta.filename`` and a ``sheets`` array whose root entry
matches the sch's top-level uuid.

Phase 4d-trace-tighten-8 — ``lib_symbol_issues`` ERC suppression
================================================================

Steps 1+2+3 of the tighten-8 investigation found the root cause for
the 4 ``lib_symbol_issues`` warnings on solar_charger (U2 TPS61235PRWLR,
U3 BQ25622RYKR, U4 MAX38641AELT+, U5 TPS25810RVCR):

* **Step 1 (full ERC description text):** "The current configuration
  does not include the symbol library 'BQ25622RYKR'" — i.e. a
  *configuration / library-lookup* warning, not a symbol-integrity
  warning. KiCad parses the ``lib_id`` ``"BQ25622RYKR:BQ25622RYKR"``,
  splits on the colon, and tries to resolve the ``BQ25622RYKR``
  library nickname through the project's sym-lib-table. With no
  sym-lib-table entry it warns.
* **Step 2 (lib_symbol block diff vs source):** the emitted
  ``(symbol "BQ25622RYKR:BQ25622RYKR" …)`` block matches the source
  byte-for-byte. The 4b-8 round-trip contract holds — the extractor +
  ``SymbolCatalog`` preserve the source's inlined block verbatim.
  Symbol integrity is fine.
* **Step 3 (project library configuration):** the source ships a
  project-level ``sym-lib-table`` plus per-nickname ``.kicad_sym``
  files under ``ul_*/``. Our emit ships *none* of those — and worse,
  ``build_multi_sheet_project`` didn't emit a ``.kicad_pro`` at all
  (callers that bypass ``build_project`` like the benchmark + the
  round-trip script had to call ``build_pro`` themselves). Without a
  ``.kicad_pro``, ``kicad-cli sch erc`` never even reads a
  sym-lib-table, and every non-stock lib_id nickname fires
  ``lib_symbol_issues``.

Picked **Path B** (suppress via rule_severities) over Path A
(byte-identical lib_symbol — already correct) and Paths C/D (emit
sym-lib-table + stub ``.kicad_sym`` files). Reasons:

* The schematic's inlined ``(lib_symbols …)`` section is what KiCad
  actually reads for symbol geometry / pins; the sym-lib-table is a
  *lookup index*, not a data source. Suppressing the lookup warning
  doesn't hide any electrical bug.
* Path C/D requires shipping a parallel ``.kicad_sym`` per nickname
  with the *exact* lib_symbol content to avoid bumping
  ``lib_symbol_mismatch`` from 3 → 7 (an experiment showed minimal
  stubs trade 4 lib_symbol_issues for +4 lib_symbol_mismatch — net
  zero). Building a byte-identical mirror library is duplication
  with no electrical payoff.
* This is the same rationale as the existing ``lib_footprint_issues``
  DRC suppression below: cosmetic library-configuration chatter
  that fires on every spec-emitted bundle.

Companion fix: ``build_multi_sheet_project`` (in ``sch/hierarchy.py``)
now emits ``.kicad_pro`` itself instead of relying on each caller.
"""
from __future__ import annotations

import json
from pathlib import Path

from .board_record import write_text


PROJECT_META_VERSION = 3

# SR-1202: the root-sheet UUID stamped into the ``.kicad_pro`` a bare board gets.
# A board emitted without a schematic has no sheet to point at, but KiCad wants
# the ``sheets`` array populated; a FIXED value keeps the emitted project
# byte-deterministic, which the goldens depend on. ``project_file`` writes it
# too, and core may not import layout, so it is here since SR-3087; the board
# emitter keeps an equal copy until SR-3080 lands on its import block
# (``test_layer_ratchet_3085`` checks they agree).
_BARE_BOARD_SHEET_UUID = "00000000-0000-0000-0000-000000000001"

# DRC severities we override to "ignore" in the emitted project. These fire
# on every spec-emitted board for reasons tied to the minimalist 4a emitter
# (no silkscreen text outline, no registered footprint library) rather than
# real electrical concerns. Downgrading them to "ignore" makes the DRC JSON
# actionable — anything left is a real issue the agent should look at.
# ``core.ignored_checks`` reads this table and the ERC one below: a check in
# neither that a project ignores is reported as not run (#838).
IGNORED_DRC_RULES: dict[str, str] = {
    # Our footprints are inline in .kicad_pcb with full geometry. There's no
    # library to diff against, so this warning would always fire. Cosmetic.
    "lib_footprint_issues": "ignore",
    # The minimal emitter doesn't draw silkscreen; the auto-placed Reference
    # and Value text overlaps pads. Not a real fab concern on our synthetic
    # boards (and the rule is a warning even when real).
    "silk_over_copper": "ignore",
}

# ERC severities we override to "ignore". Mirrors ``IGNORED_DRC_RULES`` —
# entries here fire because of how the emitter ships symbol data, not
# because of a real electrical issue. See the module docstring for the
# Phase 4d-trace-tighten-8 investigation rationale.
IGNORED_ERC_RULES: dict[str, str] = {
    # Fires when the project's sym-lib-table doesn't list the library
    # nickname embedded in a part's ``lib_id`` (e.g. ``BQ25622RYKR`` from
    # ``lib_id "BQ25622RYKR:BQ25622RYKR"``). Our schematics inline the
    # full ``(lib_symbols …)`` block verbatim from the source, so the
    # symbol is electrically intact — the sym-lib-table is just a lookup
    # index we don't ship. Suppressing keeps the ERC JSON actionable.
    "lib_symbol_issues": "ignore",
    # Issue SR-316: symbols now carry a ``Footprint`` property naming the
    # PCB-resolved land pattern (``kicad_mcp:…``) so the BOM's Footprint
    # column is populated. Those lands are emitted INLINE into the
    # ``.kicad_pcb`` — there is no ``kicad_mcp`` footprint library on disk
    # for ERC's link check to resolve against, so the check would fire on
    # every part. Same rationale as the DRC ``lib_footprint_issues``
    # suppression above.
    "footprint_link_issues": "ignore",
    # SR-1797: a single-sheet build names each board-level net with ONE global
    # label and leaves its other labels local (``sch/one_global_label.py``) —
    # the arrangement this rule exists to point out, on purpose, on every net.
    "same_local_global_label": "ignore",
}




def build_pro(
    out_path: Path | str,
    *,
    sheet_uuid: str,
    project_name: str | None = None,
    sub_sheets: list[tuple[str, str]] | None = None,
    net_settings: dict | None = None,
    design_rules: dict | None = None,
    text_variables: dict | None = None,
    erc_pin_map: list | None = None,
) -> dict:
    """Emit a minimal ``.kicad_pro`` JSON file.

    Returns ``{ok, path, bytes, sheet_uuid}``. The emitted document includes
    the fields we've empirically confirmed KiCad 10 requires for ERC / DRC —
    everything else defaults are filled in by KiCad on first open. Also
    overrides a couple of cosmetic DRC rule severities (see
    ``IGNORED_DRC_RULES``) so the DRC JSON an agent sees contains only
    actionable issues, not per-footprint library-lookup chatter.

    ``sub_sheets``: optional ``[(sheet_instance_uuid, display_name)]`` for
    Phase 4b-3 hierarchical projects — appended after the root entry in the
    emitted ``sheets`` array. KiCad maps these UUIDs to the ``(sheet …)``
    blocks in the root ``.kicad_sch``; mismatch means sub-sheets open as
    stray files.

    ``erc_pin_map``: optional ERC pin-conflict matrix (KiCad's 12 × 12
    ``erc.pin_map``; 0 ok, 1 warning, 2 error), written only when given — a
    project without one runs on KiCad's default matrix. ``build_project``
    passes the SR-3262 matrix (``sch/pwr_flag_pin_map.py``) when a
    ``bidirectional`` strap pin sits on a net the emitter flags.
    """
    out = Path(out_path)
    name = project_name or out.stem

    sheets_list: list[list[str]] = [[sheet_uuid, "Root"]]
    for (inst_uuid, display_name) in (sub_sheets or []):
        sheets_list.append([inst_uuid, display_name])

    doc = {
        "meta": {"filename": f"{name}.kicad_pro", "version": PROJECT_META_VERSION},
        "sheets": sheets_list,
        "board": {
            "design_settings": {
                "rule_severities": dict(IGNORED_DRC_RULES),
            },
        },
        "boards": [],
        # Phase 4d-trace-tighten-8: parallel ERC suppression of
        # ``lib_symbol_issues`` (see module docstring).
        "erc": {
            "rule_severities": dict(IGNORED_ERC_RULES),
        },
        "libraries": {"pinned_footprint_libs": [], "pinned_symbol_libs": []},
        "schematic": {"legacy_lib_dir": "", "legacy_lib_list": []},
        # SR-3112: the stackup decision's record, when the spec made one.
        "text_variables": dict(text_variables or {}),
    }

    # HDI/microvia boards (via-in-pad escape) need explicit DRC constraints so KiCad
    # checks the microvias against microvia min-geometry instead of its stricter
    # standard-via defaults (default min_via_annular_width 0.1 fails a 0.075 microvia
    # annulus). Emitted ONLY when ``design_rules`` is given (the HDI build path) ⇒
    # every standard board's .kicad_pro stays byte-identical.
    if design_rules:
        doc["board"]["design_settings"]["rules"] = dict(design_rules)
        if "min_hole_to_hole" in design_rules:
            # SR-1255: with a real floor declared, a drill pair under it is a
            # fab reject, not a note.
            doc["board"]["design_settings"]["rule_severities"]["hole_to_hole"] = "error"

    # Phase 14a: design-rule net classes from a BoardSpec. Omitted entirely
    # when ``net_settings is None`` (every pre-14a caller) so the emitted
    # ``.kicad_pro`` stays byte-identical.
    if net_settings is not None:
        doc["net_settings"] = net_settings

    # SR-3262: omitted unless given, so every other ``.kicad_pro`` stays
    # byte-identical.
    if erc_pin_map is not None:
        doc["erc"]["pin_map"] = [list(row) for row in erc_pin_map]

    out.parent.mkdir(parents=True, exist_ok=True)
    write_text(out, json.dumps(doc, indent=2) + "\n")
    return {
        "ok": True,
        "path": str(out),
        "bytes": out.stat().st_size,
        "sheet_uuid": sheet_uuid,
    }

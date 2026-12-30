"""SR-2622 — a weekly gate on the large tier's DEFAULT build (SR-2534's second ask).

The three ``_tier: large`` fixtures (``solar_charger_full`` 115 parts,
``solar_charger_pd`` 68, ``solar_mcu_display`` 47) were in no routine gate, so the
shipped default ``build_project`` refused the repo's 115-part reference design
(SR-2534, ``strict_wire_on_pin``) and nothing went red. This file is that gate.

``test_default_build_is_not_refused[<fixture>]`` runs the bare default build,
``build_project(spec, out, place_board=False, strict_footprints=False)`` — the
exact call SR-2534 and SR-2621 measured — and asserts:

* no ``ValueError`` from a ``strict_*`` gate (the build is not refused);
* ``netlist_partition`` was actually checked, with ``merged == []`` and
  ``split == []``;
* ``kicad-cli sch erc`` on the root reports at most ``ERC_ERROR_CEILING[fixture]``
  errors — a ratchet like the lethal-floor tables: lower it when a fix lands,
  never raise it to make the row pass.

COST. One build is up to ~2 h (``solar_charger_full``: 6907 s on SR-2745's branch, 7543 s
on a busy box, ~14000 s on a busier one). Every row is ``slow`` AND in the
``sch_gd_heavy`` ledger (``tests/_sch_gd_heavy.py``, shard ``heavy-large-tier``),
so it runs in ``weekly-heavy.yml`` only — never in a gate train, never nightly.

UNMEASURED BASELINE. ``solar_mcu_display`` has not been built on the current default
(SR-2622: "measure those two, then add the rows with real walls"; ``solar_charger_pd``
was, in #1116). Its ceiling is ``None``: the row still asserts the refusal and
partition checks — those have no baseline to wait for — but only REPORTS the ERC
error count. The first weekly run (or a hand run on the self-hosted box) is the
measurement: copy the printed count into ``ERC_ERROR_CEILING`` and the wall into
the ledger, and the ratchet is live. The row may land as a known red; if it
does, file it, and pin the refusal with a per-PR canary in the SR-2534 pattern
(``tests/test_pin_stub_maze_2534.py``: pickle the refusing stage's inputs on the
real sheet, trim to the window, commit as JSON) so it is never found twice at
2 h a try.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.verification.golden import list_fixtures, load_spec

#: fixture -> highest ERC error count the default build may ship. ``None`` means
#: NO MEASURED BASELINE yet: the count is reported, not gated (see module doc).
ERC_ERROR_CEILING: dict[str, int | None] = {
    # SR-2745 (2026-11-15): 0 errors, 37 warnings; netlist_partition ok with
    # merged / split / renamed all empty over 111 nets / 311 pins. Wall 6907 s.
    "solar_charger_full": 0,
    # #1116 (2026-12-29): 0 errors, 16 warnings. Wall 756-883 s.
    "solar_charger_pd": 0,
    # UNMEASURED on the current default — needs a build on the self-hosted box
    # before this becomes a ceiling (SR-2622).
    "solar_mcu_display": None,
}

LARGE = sorted(ERC_ERROR_CEILING)


def test_the_ceiling_table_is_the_large_tier():
    """Cheap: a fixture added to or dropped from the large tier must be gated
    here, or the weekly row silently stops covering it."""
    assert sorted(list_fixtures("large")) == LARGE, (
        f"large tier is {sorted(list_fixtures('large'))}; ERC_ERROR_CEILING names {LARGE}")


def test_every_ceiling_is_unmeasured_or_a_count():
    for name, ceiling in ERC_ERROR_CEILING.items():
        assert ceiling is None or (isinstance(ceiling, int) and ceiling >= 0), (name, ceiling)
    # The ratchet must be live on at least one row, or this file gates nothing.
    assert any(c is not None for c in ERC_ERROR_CEILING.values())


def _erc_error_count(report: dict) -> tuple[int, dict[str, int]]:
    counts: dict[str, int] = {}
    for sheet in report.get("sheets", []):
        for v in sheet.get("violations", []):
            if v.get("severity") == "error":
                key = str(v.get("type", "?"))
                counts[key] = counts.get(key, 0) + 1
    return sum(counts.values()), counts


@pytest.mark.slow
@pytest.mark.parametrize("name", LARGE)
def test_default_build_is_not_refused(name, tmp_path, record_property):
    """The shipped default builds the large fixture: not refused, no net merged
    or split, ERC errors at or under the recorded ceiling."""
    from kicad_mcp.authoring import build_project
    from kicad_mcp.authoring.sch_gd.verification import netlist as NL
    from kicad_mcp.cli import KiCadCli

    if not shutil.which(NL.KICAD_CLI) and not Path(NL.KICAD_CLI).exists():
        pytest.skip(f"kicad-cli not available ({NL.KICAD_CLI})")

    spec = load_spec(name)
    try:
        res = build_project(spec, tmp_path, project_name=name,
                            place_board=False, strict_footprints=False)
    except ValueError as exc:
        pytest.fail(
            f"{name}: the default build_project REFUSED the fixture (SR-2534 class):\n{exc}\n"
            "Pin the refusing stage with a per-PR replay canary "
            "(pattern: tests/test_pin_stub_maze_2534.py).")
    assert res.get("ok", True), f"{name}: build_project returned not-ok: {res.get('warnings')}"

    part = res.get("netlist_partition")
    assert part and part.get("checked"), (
        f"{name}: netlist_partition was not checked ({part!r}); "
        "merged/split below would be vacuous")
    assert part["merged"] == [], f"{name}: nets MERGED in the emitted schematic: {part['merged']}"
    assert part["split"] == [], f"{name}: nets SPLIT in the emitted schematic: {part['split']}"

    root = Path(res["files"]["sch"])
    erc = KiCadCli().erc(root, report_path=tmp_path / f"{name}.erc.json")
    assert erc.report is not None, f"{name}: kicad-cli sch erc wrote no report"
    errors, by_type = _erc_error_count(erc.report)
    record_property("erc_errors", errors)
    ceiling = ERC_ERROR_CEILING[name]
    print(f"{name}: ERC errors={errors} {by_type} (ceiling: "
          f"{'UNMEASURED' if ceiling is None else ceiling})")
    if ceiling is None:
        return  # SR-2622: a baseline run — the printed count is the measurement.
    assert errors <= ceiling, (
        f"{name}: {errors} ERC errors {by_type} > recorded ceiling {ceiling}")

"""The hierarchical emit-golden: ``build_project`` a cross-sheet fixture and
compare every page with its committed ``<fixture>__<sheet>.canon.sch``.

Moved out of ``kicad_mcp.authoring.sch_gd.verification.golden`` by SR-3090:
it builds a whole project, so it sits with authoring, and the schematic engine
(which may import only core and parts) keeps the fixture list, the golden names
and paths, and the canonical form it compares in.
"""
from __future__ import annotations

from pathlib import Path

from silkroute.schematic.authoring.sch_gd.verification.canonical import canonicalize
from silkroute.schematic.authoring.sch_gd.verification.golden import (
    _HIER_SEP,
    HIER_GOLDEN_DIR,
    HIER_ROOT,
    GoldenResult,
    _diff,
    hier_golden_name,
    hier_golden_paths,
    load_hier_spec,
    updating,
)


def emit_hier(fixture: str) -> dict[str, str]:
    """``{sheet: canonical text}`` of the SHIPPED hierarchical build of ``fixture``:
    ``build_project`` with its defaults and ``engine="sch_gd"`` into a scratch dir,
    every emitted sub-sheet (the planner's pages included) plus ``HIER_ROOT``. One
    default is off: ``place_captions``, which moves texts after the emit by KiCad's own
    plot of the page. The goldens hold the emit; the pass has tests of its own.

    ``build_project`` rather than ``build_multi_sheet_project`` so the golden sees
    the sheet planner (``_plan_sheets``: the subsystem partitioner and the
    real-estate auto-split) that decides the pages a user receives."""
    import tempfile

    from silkroute.authoring.authoring import (
        build_project,  # lazy: authoring imports this module's package
    )
    spec = load_hier_spec(fixture)
    with tempfile.TemporaryDirectory(prefix=f"hier_golden_{fixture}_") as td:
        res = build_project(spec, td, project_name=fixture, engine="sch_gd",
                            place_captions=False)
        subs = res.get("sub_sheets") or []
        if not res.get("ok") or not subs:
            msg = (f"{fixture}: build_project did not ship a hierarchy "
                   f"(ok={res.get('ok')!r}, sub_sheets={[s.get('name') for s in subs]})")
            raise RuntimeError(msg)
        out: dict[str, str] = {}
        for sub in subs:
            name = sub["name"]
            if name == HIER_ROOT or _HIER_SEP in name:
                msg = (f"{fixture}: sub-sheet {name!r} collides with the golden naming "
                       f"(reserved {HIER_ROOT!r}, separator {_HIER_SEP!r})")
                raise ValueError(msg)
            out[name] = canonicalize(Path(sub["path"]).read_text())
        root = Path(td) / f"{fixture}.kicad_sch"
        out[HIER_ROOT] = canonicalize(root.read_text())
    return out


def check_hier_golden(fixture: str) -> GoldenResult:
    """Hierarchical emit-golden: every page of the shipped build is byte-identical
    (canonical) to its committed ``<fixture>__<sheet>.canon.sch``, and the SET of
    pages is the committed set — a planner that splits a sheet into a different
    number of pages, or a renamed sheet, is a mismatch, not a silently-new page.

    Writes (and removes stale pages) under ``SCH_GD_UPDATE_GOLDENS=1``, or when the
    fixture has no committed golden at all (as :func:`check_emit_golden` does)."""
    HIER_GOLDEN_DIR.mkdir(parents=True, exist_ok=True)
    emitted = emit_hier(fixture)
    committed = hier_golden_paths(fixture)
    if updating() or not committed:
        for sheet, text in emitted.items():
            (HIER_GOLDEN_DIR / hier_golden_name(fixture, sheet)).write_text(text)
        stale = sorted(set(committed) - set(emitted))
        for sheet in stale:
            committed[sheet].unlink()
        return GoldenResult(
            fixture, True,
            f"WROTE {len(emitted)} sheet(s) {sorted(emitted)}"
            + (f"; removed stale {stale}" if stale else ""))
    problems: list[str] = [
        f"page {sheet!r} is emitted but has no committed golden"
        for sheet in sorted(set(emitted) - set(committed))]
    problems.extend(
        f"committed golden {committed[sheet].name} is no longer emitted"
        for sheet in sorted(set(committed) - set(emitted)))
    diffs: list[str] = []
    for sheet in sorted(set(emitted) & set(committed)):
        golden = committed[sheet].read_text()
        if emitted[sheet] != golden:
            problems.append(f"page {sheet!r} differs")
            diffs.append(_diff(golden, emitted[sheet],
                               f"{fixture}__{sheet}.golden", f"{fixture}__{sheet}.emitted"))
    if not problems:
        return GoldenResult(
            fixture, True, f"{len(emitted)} sheet(s) byte-identical (canonical)")
    return GoldenResult(
        fixture, False, "HIER-GOLDEN MISMATCH: " + "; ".join(problems), "".join(diffs))

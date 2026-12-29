"""Third-party files the public repository does not redistribute (SR-3571).

The licence audit found files in this tree that their owners' terms do not let
us republish: vendor datasheet text and page images, CAD downloads from Ultra
Librarian and the EasyEDA/LCSC library, captured distributor API responses, and
fixtures derived from designs whose licence forbids commercial use or could not
be found. ``THIRD_PARTY_NOTICES.md`` lists them. They stay in the private
repository; the public snapshot leaves them out.

A test that reads one of them must SKIP where it is absent, not fail. Two ways:

* ``require(path, ...)`` at the top of the test, when the test knows its file;
* ``require_spec(spec)``, when the test builds a corpus fixture whose parts cite
  a withheld vendor symbol. Some build paths turn the lookup
  failure into a quiet "no answer" (a fold that asks nothing, an emit that
  scores ``None``), so the hook below never sees an exception to convert;
* the ``conftest.py`` hook, which turns a failure whose cause is a
  ``FileNotFoundError`` for a path matching ``WITHHELD`` into a skip. That
  covers a test that opens the file several calls down. A file that is present
  never reaches the hook, so in a checkout that has the files nothing changes.

``WITHHELD`` must cover the export manifest's licence-audit DROP entries;
``tests/test_public_release_3571.py`` (private) checks that it does.
"""
from __future__ import annotations

import re
from fnmatch import fnmatch
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

REASON = "third-party file not redistributed in this checkout (see THIRD_PARTY_NOTICES.md)"

#: Repo-relative POSIX globs (``fnmatch``: ``*`` crosses ``/``).
WITHHELD: tuple[str, ...] = (
    "kicad_mcp/tests/datasets/isolation/*.txt",
    "experiments/asset_tag_ble_2026-07-25/datasheets/*",
    "design/datasheet_layout_snips_2026-06-08/*",
    "kicad_mcp/examples/phase_10b_glue/datasheet_page.png",
    "kicad_mcp/tests/datasets/phase17_*/*.kicad_sym",
    "kicad_mcp/tests/datasets/phase17_*/footprints.pretty/*",
    "solar_charger/KiCADv6/*",
    "solar_charger/ul_*",
    "solar_charger/2328702_6*",
    "solar_charger/F3311A7H121024E200/*",
    "kicad_mcp/tests/datasets/lt8640/footprints.pretty/LT8640_UDCF.step",
    "kicad_mcp/tests/datasets/lt8640/footprints.pretty/LT8640_UDCF.kicad_mod",
    "kicad_mcp/tests/datasets/hand_authored_references/lt8640/footprints/*",
    "kicad_mcp/tests/datasets/hand_authored_references/lt8640s/footprints/*",
    "kicad_mcp/tests/datasets/hand_authored_references/ltm4644/footprints/*",
    "kicad_mcp/tests/datasets/hand_authored_references/tps56a37/footprints/*",
    "kicad_mcp/tests/datasets/hand_authored_references/tps56a37/symbols/*",
    "experiments/asset_tag_ble_2026-07-25/lib/*",
    "kicad_mcp/tests/data/triage/*",
    "kicad_mcp/tests/data/jlc_catalog/*",
    "kicad_mcp/design/mouser_search_api_tos_2013-03-11.txt",
    "*stickhub*",
    "kicad_mcp/tests/datasets/held_out/esp_prog/*",
)

#: Files under a ``WITHHELD`` glob that this repository makes itself and ships
#: (#445): the TPS61235P footprint and symbol, written by
#: ``tests/_tps61235_assets.py`` from TI's datasheet in place of the
#: UltraLibrarian export the glob was written for, and (#942) the TPS56A37RPAR
#: symbol, written by ``tests/_tps56a37_assets.py`` in place of an LCSC one. A
#: test that cannot read one of them fails; it is never skipped as withheld.
GENERATED: tuple[str, ...] = (
    "kicad_mcp/tests/datasets/phase17_tps61235/TPS61235PRWLR.kicad_sym",
    "kicad_mcp/tests/datasets/phase17_tps61235/footprints.pretty/RWL0009A.kicad_mod",
    "kicad_mcp/tests/datasets/hand_authored_references/tps56a37/symbols/TPS56A37RPAR.kicad_sym",
)


#: Stem -> repo path of the withheld ``.kicad_mod`` / ``.kicad_sym`` files. A test that
#: registers footprints by globbing a directory does not open a missing file;
#: it fails later, when the footprint or symbol is looked up by name. These
#: names let the hook recognise that failure too.
WITHHELD_NAMES: dict[str, str] = {
    "2025-05-18_22-56-04":
        "solar_charger/ul_TPS61235PRWLR/KiCADv6/2025-05-18_22-56-04.kicad_sym",
    "2025-05-18_23-07-59":
        "solar_charger/ul_TPS25810RVCR/KiCADv6/2025-05-18_23-07-59.kicad_sym",
    "2025-05-18_23-55-37":
        "solar_charger/ul_BQ25622RYKR/KiCADv6/2025-05-18_23-55-37.kicad_sym",
    "2025-05-18_23-59-48":
        "solar_charger/ul_MAX38641AELT-/KiCADv6/2025-05-18_23-59-48.kicad_sym",
    "2025-05-26_22-25-12":
        "solar_charger/2328702_6/KiCADv6/2025-05-26_22-25-12.kicad_sym",
    "2025-05-26_23-57-51":
        "solar_charger/F3311A7H121024E200/KiCADv6/2025-05-26_23-57-51.kicad_sym",
    "21-0164B_L622-1_MXM":
        "solar_charger/ul_MAX38641AELT-/KiCADv6/footprints.pretty/21-0164B_L622-1_MXM.kicad_mod",
    "21-0164B_L622-1_MXM-L":
        "solar_charger/ul_MAX38641AELT-/KiCADv6/footprints.pretty/21-0164B_L622-1_MXM-L.kicad_mod",
    "21-0164B_L622-1_MXM-M":
        "solar_charger/ul_MAX38641AELT-/KiCADv6/footprints.pretty/21-0164B_L622-1_MXM-M.kicad_mod",
    "AssetTag":
        "experiments/asset_tag_ble_2026-07-25/lib/AssetTag.kicad_sym",
    "BQ25622RYKR":
        "kicad_mcp/tests/datasets/phase17_bq25622/BQ25622RYKR.kicad_sym",
    "C2931350":
        "experiments/asset_tag_ble_2026-07-25/lib/C2931350.kicad_sym",
    "CONN6_2328702-6_TEC":
        "solar_charger/2328702_6/KiCADv6/footprints.pretty/CONN6_2328702-6_TEC.kicad_mod",
    "CONN_F3311A7H121024E200_AMP":
        "solar_charger/F3311A7H121024E200/KiCADv6/footprints.pretty/CONN_F3311A7H121024E200_AMP.kicad_mod",
    "LT8640S_LQFN":
        "kicad_mcp/tests/datasets/hand_authored_references/lt8640s/footprints/LT8640S_LQFN.kicad_mod",
    "LT8640_UDCF":
        "kicad_mcp/tests/datasets/hand_authored_references/lt8640/footprints/LT8640_UDCF.kicad_mod",
    "LTM4644":
        "kicad_mcp/tests/datasets/hand_authored_references/ltm4644/footprints/LTM4644.kicad_sym",
    "LTM4644_BGA77":
        "kicad_mcp/tests/datasets/hand_authored_references/ltm4644/footprints/LTM4644_BGA77.kicad_mod",
    "RVC0020A":
        "kicad_mcp/tests/datasets/phase17_tps25810/footprints.pretty/RVC0020A.kicad_mod",
    # The solar_charger U2 footprint, the UltraLibrarian original. (The
    # phase17_tps61235 copy of the name is GENERATED and always present.)
    "RWL0009A":
        "solar_charger/ul_TPS61235PRWLR/KiCADv6/footprints.pretty/RWL0009A.kicad_mod",
    "TPS25810RVCR":
        "kicad_mcp/tests/datasets/phase17_tps25810/TPS25810RVCR.kicad_sym",
    "VQFN-HR-10_TPS56A37":
        "kicad_mcp/tests/datasets/hand_authored_references/tps56a37/footprints/VQFN-HR-10_TPS56A37.kicad_mod",
    "WQFN-HR18__RYK_TEX":
        "kicad_mcp/tests/datasets/phase17_bq25622/footprints.pretty/WQFN-HR18__RYK_TEX.kicad_mod",
}

#: Lookup failures that name the footprint or symbol they could not find.
_BY_NAME = frozenset({"UnregisteredFootprintError", "SymbolNotFound"})
_QUOTED = re.compile(r"'([^']+)'")
_MISSING_FILE = re.compile(r"FileNotFoundError: \[Errno 2\] No such file or directory: '([^']+)'")


def is_withheld(path: str | Path) -> bool:
    """True when ``path`` is one of the withheld files (it need not exist)."""
    p = Path(path)
    if not p.is_absolute():
        p = Path.cwd() / p
    try:
        rel = p.resolve().relative_to(REPO).as_posix()
    except ValueError:
        return False
    return rel not in GENERATED and any(fnmatch(rel, g) for g in WITHHELD)


def require(*paths: Path) -> None:
    """Skip the calling test unless every path exists."""
    missing = [Path(p).name for p in paths if not Path(p).exists()]
    if missing:
        pytest.skip(f"{REASON}: {', '.join(missing)}")


def missing_for_spec(spec: dict) -> list[str]:
    """The withheld vendor symbol libraries ``spec``'s parts cite that this
    checkout lacks, by their ``WITHHELD_NAMES`` stem. Symbols only: a schematic
    build needs every symbol, while a missing footprint (lt8640's, lt8640s's)
    still builds the sheet."""
    cited = {str(part.get("symbol") or "").partition(":")[0]
             for part in spec.get("parts", [])}
    return sorted(n for n in cited if n in WITHHELD_NAMES and not _present(n))


def require_spec(spec: dict) -> None:
    """Skip the calling test when ``spec`` cites a withheld file this checkout lacks."""
    missing = missing_for_spec(spec)
    if missing:
        pytest.skip(f"{REASON}: {', '.join(Path(WITHHELD_NAMES[n]).name for n in missing)}")


def missing_withheld(exc: BaseException | None) -> str | None:
    """The withheld path behind ``exc``, if a missing one caused it.

    Walks ``__cause__`` / ``__context__``, so a parser that re-raises the
    ``FileNotFoundError`` as its own error is still recognised."""
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        name = getattr(exc, "filename", None)
        if (isinstance(exc, FileNotFoundError) and name
                and is_withheld(name) and not Path(name).exists()):
            return str(name)
        if type(exc).__name__ in _BY_NAME:
            hit = next((q for q in _QUOTED.findall(str(exc)) if q in WITHHELD_NAMES), None)
            if hit and not _present(hit):
                return hit
        exc = exc.__cause__ or exc.__context__
    return None


def _present(name: str) -> bool:
    """True when the named file is in this checkout: then a lookup failure
    naming it is a real failure, not a withheld file."""
    return (REPO / WITHHELD_NAMES[name]).exists()


def skip_report_if_withheld(report: pytest.TestReport, call: pytest.CallInfo) -> None:
    """Rewrite a failed ``report`` as a skip when a withheld file caused it."""
    if not report.failed or call.excinfo is None:
        return
    name = missing_withheld(call.excinfo.value)
    if name is None:
        return
    path, lineno, _ = report.location
    report.outcome = "skipped"
    report.longrepr = (path, (lineno or 0) + 1, f"Skipped: {REASON}: {Path(name).name}")


def skip_collect_report_if_withheld(report: pytest.CollectReport) -> None:
    """Rewrite a failed collection (a module that reads a withheld file at
    import) as a skip. Collection keeps only the rendered traceback, so the
    path is read from it."""
    if not report.failed:
        return
    hits = [p for p in _MISSING_FILE.findall(str(report.longrepr))
            if is_withheld(p) and not Path(p).exists()]
    if hits:
        report.outcome = "skipped"
        report.longrepr = (str(report.fspath), 0, f"Skipped: {REASON}: {Path(hits[-1]).name}")

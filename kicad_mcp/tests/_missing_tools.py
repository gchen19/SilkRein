"""Say which tests a run left out because ngspice is not installed (#1053).

A test that needs the ``ngspice`` binary skips where it is absent. The run is then green
and says nothing about SPICE. ci.yml's default test jobs install it (#1291); a contributor's
machine, macOS, Windows and the nightly lanes may not have it. ``conftest.py``
calls :func:`report` at the end of a run: it prints the skipped files, and on GitHub
Actions (``GITHUB_STEP_SUMMARY`` set) it also puts the tests in the job's summary.
"""
from __future__ import annotations

import os
import shutil
from collections import Counter
from pathlib import Path

TITLE = "not run: ngspice is not installed"

#: A skip reason that names ngspice but is about Windows paths, not a missing binary.
_OTHER_REASONS = ("ngspice deck path",)


def ngspice_skips(reports) -> list[str]:
    """Node ids of the skipped ``reports`` whose reason names ngspice; none where it is
    installed. A module skipped at import is one entry, its file."""
    if shutil.which("ngspice"):
        return []
    found = set()
    for report in reports:
        # pytest gives a skip as (path, line, reason); an xfail has no such tuple.
        reason = report.longrepr[2] if isinstance(report.longrepr, tuple) else ""
        if "ngspice" in reason and reason.removeprefix("Skipped: ") not in _OTHER_REASONS:
            found.add(report.nodeid)
    return sorted(found)


def markdown(nodeids: list[str], n_files: int) -> str:
    """The job summary's section: the counts, then every test in a folded list."""
    tests = "\n".join(nodeids)
    return (f"### {len(nodeids)} skipped in {n_files} files, {TITLE}\n\n"
            "This run says nothing about these tests.\n\n"
            f"<details><summary>The tests</summary>\n\n```\n{tests}\n```\n\n</details>\n\n")


def report(terminalreporter) -> None:
    """Print the section, and append it to the GitHub job summary where there is one.

    An xdist worker runs this hook too, with only its own tests; the controller has them all."""
    if hasattr(terminalreporter.config, "workerinput"):
        return
    nodeids = ngspice_skips(terminalreporter.stats.get("skipped", []))
    if not nodeids:
        return
    files = Counter(nodeid.split("::", 1)[0] for nodeid in nodeids)
    terminalreporter.write_sep("=", f"{len(nodeids)} skipped, {TITLE}", yellow=True)
    for name, count in files.items():
        terminalreporter.write_line(f"{name}: {count}")
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(summary).open("a", encoding="utf-8") as out:
            out.write(markdown(nodeids, len(files)))

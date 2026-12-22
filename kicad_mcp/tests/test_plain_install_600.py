"""The server starts, and builds a part, with none of the optional packages.

Every extra's package is missing on a plain install. This runs in a fresh interpreter,
because what is under test happens at import, and a test environment has them all.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

PKG_DIR = str(Path(__file__).resolve().parents[1])

_PROBE = """
import json, sys
for name in {missing!r}:
    sys.modules[name] = None            # makes ``import name`` raise ImportError
from kicad_mcp import server
{body}
print("PROBE_JSON=" + json.dumps(out))
"""

MISSING = ["pypdf", "anthropic", "easyeda2kicad", "build123d", "kipy", "KicadModTree", "gerbonara"]


def _run(body: str, *argv: str) -> object:
    env = {**os.environ, "PYTHONPATH": PKG_DIR + os.pathsep + os.environ.get("PYTHONPATH", "")}
    done = subprocess.run(
        [sys.executable, "-c", _PROBE.format(missing=MISSING, body=body), *argv],
        capture_output=True, text=True, check=False, env=env, timeout=300)
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout.rsplit("PROBE_JSON=", 1)[1])


def test_the_server_starts():
    assert _run("import asyncio; out = len(asyncio.run(server.mcp.list_tools()))") > 100


def test_a_saved_extraction_still_builds(tmp_path):
    out = _run("""
from kicad_mcp.extraction import generate_part
r = generate_part("LM358", out_dir=sys.argv[1], allow_fetch=False)
out = [r.ok, r.source, r.error]
""", str(tmp_path))
    assert out == [True, "checkpoint", None]


def test_reading_a_datasheet_names_what_is_missing(tmp_path):
    """Not an unreadable file: that one is sent to the model whole."""
    pdf = tmp_path / "x.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    out = _run("""
from silkroute.parts.extraction import datasheet_pages, page_finder, pdf_slicer
out = []
for read in (datasheet_pages.load_datasheet_pages, pdf_slicer.slice_datasheet,
             page_finder.find_pinout_pages, page_finder.find_application_pages):
    try:
        out.append(str(read(sys.argv[1])))
    except ImportError as exc:
        out.append(exc.name)
""", str(pdf))
    assert out == ["pypdf"] * 4

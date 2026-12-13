"""Third-party reference designs fetched at a pinned commit (SR-2296).

``tests/datasets/hand_authored_references`` holds designs we wrote. Designs found in
the wild live under ``tests/datasets/third_party_references/<name>/`` instead, and
their raw files are NOT committed: the licences seen so far (the OCP OWF CLA 1.0) are
copyright grants with an attribution condition, not MIT, so each dataset carries only
a ``source.json`` — repo, full commit SHA, and the path, size and SHA-256 of every
upstream file — plus whatever was measured from those files.

:func:`fetch_pinned` materialises the files into a local cache, verifies every hash,
and returns the directory. A hash mismatch raises; a missing network raises
:class:`FetchError`, which callers (tests) turn into a skip.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import urllib.parse
import urllib.request
from pathlib import Path

#: Root of the committed third-party datasets. This file is in
#: ``packages/silkroute-parts`` since SR-3092; the datasets stayed under
#: ``kicad_mcp/tests``.
DATASETS_ROOT = (Path(__file__).resolve().parents[6] / "kicad_mcp"
                 / "tests" / "datasets" / "third_party_references")

_RAW = "https://raw.githubusercontent.com/{owner}/{repo}/{commit}/{path}"


class FetchError(RuntimeError):
    """The upstream file could not be downloaded (network, 404, …)."""


def cache_root() -> Path:
    """``$SILKROUTE_THIRD_PARTY_CACHE`` or ``~/.cache/silkroute/third_party``."""
    env = os.environ.get("SILKROUTE_THIRD_PARTY_CACHE")
    return Path(env) if env else Path.home() / ".cache" / "silkroute" / "third_party"


def load_source(name_or_path: str | Path) -> dict:
    """Read a dataset's ``source.json`` by dataset name or by path."""
    p = Path(name_or_path)
    if not p.suffix:
        p = DATASETS_ROOT / str(name_or_path) / "source.json"
    return json.loads(p.read_text())


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch_pinned(
    name_or_path: str | Path,
    *,
    dest: Path | None = None,
    timeout_s: float = 60.0,
) -> Path:
    """Download (or reuse from cache) every file of a dataset and return its root.

    Files land at ``<dest>/<path from source.json>``; ``dest`` defaults to
    ``cache_root()/<repo>/<commit>``. A cached file is reused only when its SHA-256
    matches. Returns the directory that corresponds to ``source["subdir"]`` (the
    repo root when there is none).

    Raises:
        FetchError: a file could not be downloaded.
        ValueError: a downloaded file's SHA-256 does not match ``source.json`` —
            the pin no longer describes what upstream serves; never silently used.
    """
    src = load_source(name_or_path)
    owner, repo = urllib.parse.urlparse(src["repo"]).path.strip("/").split("/")[:2]
    commit = src["commit"]
    root = Path(dest) if dest else cache_root() / repo / commit
    for f in src["files"]:
        target = root / f["path"]
        if target.is_file() and _sha256(target) == f["sha256"]:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        url = _RAW.format(owner=owner, repo=repo, commit=commit,
                          path=urllib.parse.quote(f["path"]))
        tmp = target.with_name(target.name + ".part")
        try:
            with urllib.request.urlopen(url, timeout=timeout_s) as resp, open(tmp, "wb") as out:
                shutil.copyfileobj(resp, out)
        except OSError as exc:  # URLError, HTTPError and timeouts are all OSError
            tmp.unlink(missing_ok=True)
            msg = f"{url}: {exc}"
            raise FetchError(msg) from exc
        got = _sha256(tmp)
        if got != f["sha256"]:
            tmp.unlink(missing_ok=True)
            msg = f"{f['path']}: sha256 {got} != pinned {f['sha256']} ({url})"
            raise ValueError(msg)
        tmp.replace(target)
    return root / src["subdir"] if src.get("subdir") else root

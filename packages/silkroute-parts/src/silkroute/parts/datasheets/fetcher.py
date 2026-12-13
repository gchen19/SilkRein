"""HTTP fetcher for datasheet PDFs.

Stdlib-only (``urllib.request``). Writes ``datasheet.pdf`` atomically next
to whatever path the caller specifies. Rejects responses that don't look
like PDFs (wrong content type, too small, HTML error pages served as 200).

The validator is deliberately paranoid: several manufacturers return an
HTML product-listing page with a 200 status when the requested datasheet
doesn't exist. A naive 200-check would write those pages to disk as
``datasheet.pdf`` and the downstream extractor would fail confusingly.
We sanity-check the magic bytes + content length before accepting.
"""
from __future__ import annotations

import os
import shutil
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

# --- constants --------------------------------------------------------------

# Max bytes to accept per datasheet. 40 MB covers even the most bloated
# FPGA / MCU family-level PDFs (Xilinx UltraScale+ FPGA ds ≈ 30 MB). Reject
# anything bigger as probably a wrong endpoint.
MAX_BYTES = 40 * 1024 * 1024

# Minimum plausible PDF size. Below ~2 KB the response is almost certainly
# an HTML error page or a redirect landing page.
MIN_BYTES = 2048

# Connection timeout per attempt. Some vendor sites (ST, NXP) are slow.
TIMEOUT_S = 30.0

# Retry policy for transient failures.
MAX_RETRIES = 2
RETRY_BACKOFF_S = 1.5

# User-Agent string. Deliberately NOT a browser fingerprint: ON Semi's
# Akamai WAF 403s browser-like UAs on the ``/pdf/datasheet/`` endpoint but
# accepts bare / tool UAs. A generic self-identifying tool UA gets us past
# Python-urllib default blocks AND ON Semi's browser-UA block, which is
# strictly more portable than the Chrome string used pre-2026-04.
USER_AGENT = "kicad-mcp/0.1 (+https://github.com/geokct/kicad-mcp)"


# --- result type ------------------------------------------------------------


@dataclass
class FetchResult:
    """Outcome of one fetch attempt. Serialisable to JSON for tool output."""
    ok: bool
    url: str
    path: Optional[str] = None
    bytes_written: int = 0
    status_code: Optional[int] = None
    error: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "url": self.url,
            "path": self.path,
            "bytes_written": self.bytes_written,
            "status_code": self.status_code,
            "error": self.error,
        }


# --- validation -------------------------------------------------------------


def _looks_like_pdf(head: bytes) -> bool:
    """``%PDF`` at offset 0 is the Portable Document Format magic signature.

    Some vendors prefix the response with a BOM / whitespace; accept if
    ``%PDF`` appears anywhere in the first 16 bytes.
    """
    return b"%PDF" in head[:16]


# --- main API ---------------------------------------------------------------


def fetch(
    url: str, out_path: Path | str,
    *,
    timeout_s: float = TIMEOUT_S,
    max_bytes: int = MAX_BYTES,
    min_bytes: int = MIN_BYTES,
    max_retries: int = MAX_RETRIES,
    overwrite: bool = False,
    opener: Optional[urllib.request.OpenerDirector] = None,
) -> FetchResult:
    """Download ``url`` to ``out_path``. Atomic (writes to tmp, renames on
    success). Idempotent: if ``out_path`` already exists and ``overwrite``
    is False, returns ``ok=True`` without re-downloading.

    Validates response:
    * Content-Type must include ``pdf`` OR the first 16 bytes contain ``%PDF``.
    * Size must land in ``[min_bytes, max_bytes]``.
    * HTTP status must be 2xx.

    ``opener`` is a hook for tests — inject a mock urllib opener to serve
    fixed responses without touching the network.
    """
    out = Path(out_path)
    if out.is_file() and not overwrite:
        return FetchResult(ok=True, url=url, path=str(out),
                           bytes_written=out.stat().st_size)

    last_err: Optional[str] = None
    last_status: Optional[int] = None
    for attempt in range(max_retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            open_fn = (opener.open if opener is not None
                       else urllib.request.urlopen)
            with open_fn(req, timeout=timeout_s) as resp:
                last_status = getattr(resp, "status", None) or resp.getcode()
                content_type = resp.headers.get("Content-Type", "").lower()
                # Write streaming to a tmp file so we cap at max_bytes.
                out.parent.mkdir(parents=True, exist_ok=True)
                tmp = tempfile.NamedTemporaryFile(
                    dir=out.parent, suffix=".part", delete=False,
                )
                try:
                    written = 0
                    first_chunk = b""
                    while True:
                        chunk = resp.read(64 * 1024)
                        if not chunk:
                            break
                        if not first_chunk:
                            first_chunk = chunk
                        written += len(chunk)
                        if written > max_bytes:
                            raise ValueError(
                                f"response exceeds max_bytes={max_bytes} "
                                f"(read {written} so far)"
                            )
                        tmp.write(chunk)
                    tmp.close()
                    # Validate PDF signature + size.
                    if "pdf" not in content_type and not _looks_like_pdf(first_chunk):
                        raise ValueError(
                            f"response doesn't look like a PDF "
                            f"(content-type={content_type!r}, "
                            f"first_bytes={first_chunk[:32]!r})"
                        )
                    if written < min_bytes:
                        raise ValueError(
                            f"response is too small ({written} bytes < "
                            f"{min_bytes}) — probably an HTML redirect"
                        )
                    # Atomic rename.
                    os.replace(tmp.name, out)
                    return FetchResult(
                        ok=True, url=url, path=str(out),
                        bytes_written=written, status_code=last_status,
                    )
                except BaseException:
                    try:
                        os.unlink(tmp.name)
                    except OSError:
                        pass
                    raise
        except urllib.error.HTTPError as e:
            last_err = f"HTTP {e.code}: {e.reason}"
            last_status = e.code
            # 404 is deterministic: retry won't help. Break fast.
            if e.code in (404, 410):
                break
        except urllib.error.URLError as e:
            last_err = f"URL error: {e.reason}"
        except (TimeoutError, ValueError, OSError) as e:
            last_err = f"{type(e).__name__}: {e}"
        if attempt < max_retries:
            time.sleep(RETRY_BACKOFF_S * (attempt + 1))

    return FetchResult(ok=False, url=url, error=last_err,
                       status_code=last_status)


def fetch_first(
    urls: list[str], out_path: Path | str, **kwargs,
) -> FetchResult:
    """Try each URL in ``urls`` until one succeeds. Returns the first
    successful :class:`FetchResult`, or the last failing one if none worked.

    Useful when a resolver returns multiple candidate URLs (TI's symlink
    path + its legacy 74-series fallback) — fetcher tries them in order.
    """
    if not urls:
        return FetchResult(ok=False, url="", error="no URLs provided")
    last: Optional[FetchResult] = None
    for url in urls:
        last = fetch(url, out_path, **kwargs)
        if last.ok:
            return last
    assert last is not None
    return last

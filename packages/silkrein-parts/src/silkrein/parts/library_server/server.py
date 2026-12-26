"""HTTP server implementing KiCad's HTTP Library spec (KiCad 8+).

Spec reference: https://dev-docs.kicad.org/en/apis-and-binding/http-libraries/

Four read-only GET endpoints (all responses must be 200 OK, no other
status codes are tolerated by KiCad's parser):

  GET /v1/                          — liveness probe; any 200 OK works
  GET /v1/categories.json           — array of category stubs
  GET /v1/parts/category/{id}.json  — parts in a given category
  GET /v1/parts/{id}.json           — full detail for one part

Critical spec gotcha: **all values in the parts JSON must be strings**.
Numbers / booleans get silently rejected by KiCad — see the schema in
:func:`_render_part_response`. The catalog stores native types; we coerce
at serialization time.

Authentication is optional. When the catalog is started with a token,
every request must carry ``Authorization: Token <token>`` (literal word
``Token``, not ``Bearer``). When no token is configured, requests are
unauthenticated.

Implementation note: stdlib ``http.server`` rather than FastAPI / Flask
because (a) we already require zero deps for tiers 1-3, (b) the surface
is exactly 4 routes with no body parsing, (c) we want this importable on
machines that don't have the optional ``[lcsc]`` deps installed.
"""
from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import unquote

from silkrein.parts.library_server.catalog import Catalog, CatalogEntry

API_VERSION = "v1"


# --- response rendering ----------------------------------------------------


def _str(v) -> str:
    """Coerce a value to the string form KiCad's HTTP-library parser
    accepts. Booleans → ``"true"``/``"false"``, ``None`` → empty string."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


def _render_categories(catalog: Catalog) -> list[dict]:
    """All registered parts go in a single ``"generated"`` category for V1.
    Extending to multi-category later just means partitioning by
    ``entry.category_id`` here and returning distinct entries.
    """
    return [
        {
            "id": "generated",
            "name": "Generated Parts",
            "description": "Parts emitted by kicad-mcp's generate_part",
        }
    ]


def _render_parts_in_category(catalog: Catalog, category_id: str) -> list[dict]:
    """Stub list (id + name + description) of parts in a category. KiCad
    uses this for the chooser tree view; the full payload comes from
    ``GET /v1/parts/{id}.json`` once the user selects a part.
    """
    return [
        {
            "id": entry.id,
            "name": entry.name,
            "description": entry.description or "",
        }
        for entry in catalog.parts.values()
        if entry.category_id == category_id
    ]


def _render_part_response(entry: CatalogEntry) -> dict:
    """Full part detail per the KiCad HTTP Library spec.

    All values forced to strings (see module docstring). Required-by-spec
    fields are always emitted; optional fields (MPN, Manufacturer,
    Datasheet) only when populated in the catalog.

    ``symbolIdStr`` is ``library:symbol`` — KiCad will resolve against the
    user's sym-lib-table. Same for ``fields.footprint.value`` against
    fp-lib-table. The HTTP server doesn't ship the actual symbol /
    footprint bytes (that's a static-file concern, not a metadata-API
    concern).
    """
    fields = {
        "footprint":   {"value": entry.footprint_id_str(), "visible": "false"},
        "value":       {"value": entry.mpn or entry.name},
        "reference":   {"value": entry.ref_prefix},
    }
    if entry.datasheet:
        fields["datasheet"] = {"value": _str(entry.datasheet), "visible": "false"}
    if entry.description:
        fields["description"] = {"value": _str(entry.description), "visible": "false"}
    if entry.mpn:
        fields["MPN"] = {"value": _str(entry.mpn), "visible": "false"}
    if entry.manufacturer:
        fields["Manufacturer"] = {"value": _str(entry.manufacturer), "visible": "false"}

    return {
        "id": entry.id,
        "name": entry.name,
        "symbolIdStr": entry.symbol_id_str(),
        "exclude_from_bom": "false",
        "exclude_from_board": "false",
        "exclude_from_sim": "false",
        "fields": fields,
    }


# --- HTTP handler ----------------------------------------------------------


@dataclass
class ServerConfig:
    """Wraps the per-instance settings the handler needs at request time."""
    library_dir: Path
    token: Optional[str] = None
    # Re-read the catalog from disk on every request when True. Costs a
    # JSON parse per call (~1 ms for thousand-part catalogs) but means
    # generate_part calls from a separate process show up in KiCad
    # immediately, no server restart. Default True for the agent-driven
    # use case.
    reload_per_request: bool = True


_PART_CATEGORY_RE = re.compile(r"^/v1/parts/category/([^/]+)\.json$")
_PART_DETAIL_RE = re.compile(r"^/v1/parts/([^/]+)\.json$")


def _make_handler(config: ServerConfig):
    """Closure-bound handler class so the catalog + token aren't stored
    on a global. ThreadingHTTPServer instantiates the handler per request,
    so per-instance state has to live in the class attrs."""

    cached_catalog: dict = {"value": None}

    def _get_catalog() -> Catalog:
        if config.reload_per_request or cached_catalog["value"] is None:
            cached_catalog["value"] = Catalog.load(config.library_dir)
        return cached_catalog["value"]

    class KiCadLibraryHandler(BaseHTTPRequestHandler):
        # Silence the default access log (one line per request to stderr)
        # — too noisy when KiCad polls categories every few seconds.
        def log_message(self, format, *args):
            pass

        def _send_json(self, payload, status: int = HTTPStatus.OK) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send_error_json(self, status: int, message: str) -> None:
            self._send_json({"error": message}, status=status)

        def _check_auth(self) -> bool:
            """Returns True when the request is authorized.

            When ``config.token`` is unset, all requests pass. When set,
            the request must carry ``Authorization: Token <token>``.
            ``Bearer`` and other schemes are explicitly rejected to keep
            the auth contract unambiguous.
            """
            if not config.token:
                return True
            auth = self.headers.get("Authorization", "")
            parts = auth.split(" ", 1)
            if len(parts) != 2 or parts[0] != "Token":
                return False
            return parts[1].strip() == config.token

        def do_GET(self) -> None:
            if not self._check_auth():
                self._send_error_json(
                    HTTPStatus.UNAUTHORIZED,
                    "Authorization: Token <token> required",
                )
                return

            path = self.path.split("?", 1)[0]  # strip query string if any

            # Probe endpoint — any 200 OK satisfies KiCad's liveness check.
            if path in (f"/{API_VERSION}", f"/{API_VERSION}/"):
                self._send_json({
                    "status": "ok",
                    "api_version": API_VERSION,
                })
                return

            if path == f"/{API_VERSION}/categories.json":
                self._send_json(_render_categories(_get_catalog()))
                return

            if (m := _PART_CATEGORY_RE.match(path)):
                category_id = unquote(m.group(1))
                self._send_json(
                    _render_parts_in_category(_get_catalog(), category_id),
                )
                return

            if (m := _PART_DETAIL_RE.match(path)):
                part_id = unquote(m.group(1))
                catalog = _get_catalog()
                entry = catalog.parts.get(part_id)
                if entry is None:
                    self._send_error_json(
                        HTTPStatus.NOT_FOUND,
                        f"part {part_id!r} not in catalog",
                    )
                    return
                self._send_json(_render_part_response(entry))
                return

            self._send_error_json(
                HTTPStatus.NOT_FOUND,
                f"unrecognized endpoint {path!r}",
            )

    return KiCadLibraryHandler


# --- server runner ---------------------------------------------------------


class PartsHttpServer:
    """KiCad HTTP-library server bound to a single library directory.

    Lifecycle:
      - ``server = PartsHttpServer(library_dir=..., port=8080, token="abc")``
      - ``server.start()`` — non-blocking; runs in a daemon thread
      - ``server.stop()`` — clean shutdown
      - or as a context manager: ``with PartsHttpServer(...) as s: ...``

    For one-shot CLI use, ``serve_forever()`` blocks until SIGINT.
    """

    def __init__(
        self,
        *,
        library_dir: Path | str,
        host: str = "127.0.0.1",
        port: int = 8088,
        token: Optional[str] = None,
        reload_per_request: bool = True,
    ):
        self.config = ServerConfig(
            library_dir=Path(library_dir),
            token=token,
            reload_per_request=reload_per_request,
        )
        self.host = host
        self.port = port
        self._httpd: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    @property
    def url(self) -> str:
        """Base URL to put in the user's ``.kicad_httplib`` config."""
        return f"http://{self.host}:{self.port}"

    def start(self) -> None:
        """Bind and start serving in a background daemon thread. Returns
        once the listening socket is ready."""
        if self._httpd is not None:
            raise RuntimeError("PartsHttpServer.start() called twice")
        handler_cls = _make_handler(self.config)
        self._httpd = ThreadingHTTPServer((self.host, self.port), handler_cls)
        # Port=0 → ask kernel; rebind so .port reflects the assigned one.
        self.port = self._httpd.server_address[1]
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, name="kicad-mcp-httplib",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None

    def serve_forever(self) -> None:
        """Blocking variant for ``python -m silkrein.parts.library_server`` CLI."""
        if self._httpd is None:
            self.start()
        assert self._thread is not None
        try:
            self._thread.join()
        except KeyboardInterrupt:
            self.stop()

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc_info):
        self.stop()


__all__ = [
    "API_VERSION",
    "PartsHttpServer",
    "ServerConfig",
]

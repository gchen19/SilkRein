"""The pinned Freerouting jar is fetched again when the connection drops.

One reset connection used to end a whole CI test job before any test ran. The
server here is real, so the errors are the ones ``urllib`` raises and not
stand-ins for them.
"""
from __future__ import annotations

import hashlib
import importlib.util
import socket
import ssl
import struct
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / ".github/provision_freerouting.py"
_JAR = b"PK" + bytes(range(256)) * 40


@pytest.fixture
def pf(monkeypatch):
    spec = importlib.util.spec_from_file_location("provision_freerouting", _SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.waited = []
    monkeypatch.setattr(mod.time, "sleep", mod.waited.append)
    return mod


@pytest.fixture
def serve():
    """A server that answers its requests with the given steps, one each."""
    servers = []

    def start(*steps):
        left = list(steps)

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                step = left.pop(0)
                if step == "reset":             # RST, as a cut connection sends
                    self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER,
                                               struct.pack("ii", 1, 0))
                    self.connection.close()
                    return
                self.send_response(step if isinstance(step, int) else 200)
                self.send_header("Content-Length", str(len(_JAR)))
                self.end_headers()
                self.wfile.write(_JAR[:100] if step == "short" else _JAR)

            def finish(self):
                if not self.wfile.closed and self.connection.fileno() >= 0:
                    super().finish()

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        pin = {"version": "1.2.3", "sha256": hashlib.sha256(_JAR).hexdigest(),
               "url": f"http://127.0.0.1:{server.server_port}/fr.jar"}
        return pin, left

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


@pytest.fixture(autouse=True)
def _no_proxy(monkeypatch):
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")


@pytest.mark.parametrize("trouble", ["reset", "short", 503, 429])
def test_a_passing_failure_is_tried_again(pf, serve, tmp_path, trouble):
    pin, left = serve(trouble, trouble, "ok")
    assert pf.provision(pin, tmp_path) == 0
    assert (tmp_path / "freerouting-1.2.3.jar").read_bytes() == _JAR
    assert pf.waited == list(pf.RETRY_WAITS_S[:2])
    assert left == []


def test_it_gives_up_after_the_last_wait_and_installs_nothing(pf, serve, tmp_path, capsys):
    attempts = len(pf.RETRY_WAITS_S) + 1
    pin, left = serve(*["reset"] * attempts, "ok")
    assert pf.provision(pin, tmp_path) == 1
    assert left == ["ok"]
    assert pf.waited == list(pf.RETRY_WAITS_S)
    assert list(tmp_path.iterdir()) == []
    assert "FAIL" in "".join(capsys.readouterr())


def test_a_missing_file_is_not_asked_for_twice(pf, serve, tmp_path):
    pin, left = serve(404, "ok")
    assert pf.provision(pin, tmp_path) == 1
    assert (left, pf.waited) == (["ok"], [])


def test_a_wrong_digest_is_not_asked_for_twice(pf, serve, tmp_path):
    pin, left = serve("ok", "ok")
    pin["sha256"] = "0" * 64
    assert pf.provision(pin, tmp_path) == 1
    assert (left, pf.waited) == (["ok"], [])


@pytest.mark.parametrize(("exc", "again"), [
    (urllib.error.URLError(socket.gaierror(-3, "try again")), True),
    (urllib.error.URLError(TimeoutError("timed out")), True),
    (urllib.error.URLError(ssl.SSLEOFError(8, "EOF occurred")), True),
    (urllib.error.URLError(ssl.SSLCertVerificationError(1, "self-signed")), False),
    (urllib.error.URLError("unknown url type: ftpx"), False),
    (OSError(28, "No space left on device"), False),
])
def test_which_errors_pass_by_themselves(pf, exc, again):
    assert pf._worth_retrying(exc) is again

"""A fake Freerouting 2.5 API server for the SR-2746 cycle-stop tests.

Run as ``python _fake_fr_api_server.py <freerouting CLI args...>`` — the way
the backend launches the real jar — it serves the v1 endpoints the driver uses
on the port named by ``--api_server.endpoints``. The job is scripted by
``FAKE_FR_SCORES`` (a JSON list, one score per pass) and advances one step per
``GET /v1/jobs/{id}``, as the real job does between polls:

* a step completes the next pass: a pass line is logged and the served board
  becomes that pass's end board (``b"board-pass-<n>"``) — then, under
  ``FAKE_FR_MIDPASS=1``, a mid-pass board replaces it before the driver can see
  it (the live board the real server serves);
* after a cancel, the next step restores the best pass's board, logs a 0.00 s
  pseudo-pass with the best score, ends ``CANCELLED``, and ``/output`` returns
  400 while the job record still names the restored board's crc32 — measured
  on the real 2.5.0 jar (SR-2746);
* after the last pass without a cancel the job is ``COMPLETED`` and
  ``/output`` serves the best board (200).

``GET /output/stream`` is the SSE feed (``FAKE_FR_NOSTREAM=1`` turns it off).
``FAKE_FR_ARGV`` (a path) records the argv; ``FAKE_FR_SETTINGS`` (a path)
records the body of ``POST /settings`` (refused once the job has started, as
the real server does — SR-2891); ``FAKE_FR_EXIT=1`` exits at once
(a server that never comes up); with ``-de``/``-do`` in the argv it behaves as
the CLI and writes ``(session cli)`` to the ``-do`` path.
"""
from __future__ import annotations

import base64
import json
import os
import re
import sys
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def _board(n: int) -> bytes:
    return f"(session board-pass-{n})".encode()


class Job:
    def __init__(self, scores: list[float], midpass: bool):
        self.scores, self.midpass = scores, midpass
        self.state, self.done, self.board = "QUEUED", 0, None
        self.logs: list[str] = ["[FAKE] Job 'FAKE' started."]
        self.cancel_requested = False

    def best(self) -> int:
        return max(range(len(self.scores[:self.done])), key=lambda i: self.scores[i]) + 1

    def step(self) -> None:
        if self.state != "RUNNING":
            return
        if self.cancel_requested:
            b = self.best()
            self.board = _board(b)
            self.logs.append(f"[FAKE] Auto-routing pass #{self.done + 1} on board 'x' was "
                             f"completed in 0.00 seconds with score {self.scores[b - 1]} "
                             f"(21 unrouted and 0 violations)")
            self.logs.append("[FAKE] Job 'FAKE' finished with state: CANCELLED")
            self.state = "CANCELLED"
            return
        if self.done >= len(self.scores):
            self.board = _board(self.best())
            self.logs.append("[FAKE] Job 'FAKE' finished with state: COMPLETED")
            self.state = "COMPLETED"
            return
        self.done += 1
        self.logs.append(f"[FAKE] Auto-routing pass #{self.done} on board 'x' was completed "
                         f"in 0.01 seconds with score {self.scores[self.done - 1]} "
                         f"(21 unrouted and 0 violations)")
        self.board = _board(self.done)
        if self.midpass:
            self.board = f"(session mid-pass-{self.done})".encode()

    def record(self) -> dict:
        out = ({"crc32": zlib.crc32(self.board), "size": len(self.board), "format": "SES"}
               if self.board else None)
        return {"id": "job-1", "state": self.state, "current_pass": self.done + 1,
                "output": out}


JOB = Job(json.loads(os.environ.get("FAKE_FR_SCORES", "[]")),
          os.environ.get("FAKE_FR_MIDPASS") == "1")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code: int, body) -> None:
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n)) if n else None

    def do_GET(self):
        p = self.path.split("?")[0]
        if p == "/v1/system/status":
            return self._send(200, {"status": "OK"})
        if p == "/v1/jobs/job-1":
            JOB.step()
            return self._send(200, JOB.record())
        if p == "/v1/jobs/job-1/logs":
            return self._send(200, [{"type": "Info", "message": m} for m in JOB.logs])
        if p == "/v1/jobs/job-1/output/stream":
            return self._stream()
        if p == "/v1/jobs/job-1/output":
            return self._output()
        return self._send(404, {"error": "not found"})

    def _output(self) -> None:
        if JOB.state in ("CANCELLED", "TIMED_OUT") or JOB.board is None:
            return self._send(400, {"error": "no valid output"})
        code = 200 if JOB.state == "COMPLETED" else 202
        return self._send(code, {"data": base64.b64encode(JOB.board).decode()})

    def _stream(self) -> None:
        """SSE like 2.5.0's: a tick sends the board when its crc changed, and
        the tick that sees COMPLETED/CANCELLED closes the stream after it."""
        if os.environ.get("FAKE_FR_NOSTREAM") == "1":
            return self._send(404, {"error": "not found"})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        last = None
        while True:
            board, state = JOB.board, JOB.state
            if board is not None and zlib.crc32(board) != last:
                last = zlib.crc32(board)
                body = json.dumps({"data": base64.b64encode(board).decode()})
                self.wfile.write(f"id: {last}\ndata: {body}\n\n".encode())
                self.wfile.flush()
            if state in ("COMPLETED", "CANCELLED"):
                return
            time.sleep(0.002)

    def do_POST(self):
        body = self._body()
        if self.headers.get("Freerouting-Profile-ID") is None:
            return self._send(500, {"error": "profile header required"})
        if (self.headers.get("Freerouting-Environment-Host") or "").count("/") != 1:
            return self._send(400, {"error": "host must be '<ToolName>/<Version>'"})
        if self.path == "/v1/sessions/create":
            return self._send(200, {"id": "sess-1"})
        if self.path == "/v1/jobs/enqueue":
            assert body["session_id"] == "sess-1"
            return self._send(200, {"id": "job-1", "state": "QUEUED"})
        if self.path in ("/v1/jobs/job-1/input", "/v1/jobs/job-1/settings"):
            return self._post_job(body)
        return self._send(404, {"error": "not found"})

    def _post_job(self, body):
        if JOB.state != "QUEUED":
            return self._send(400, {"error": "The job is already started"})
        if self.path.endswith("/input"):
            base64.b64decode(body["data"])
        elif (rec := os.environ.get("FAKE_FR_SETTINGS")):
            with open(rec, "w") as fh:
                json.dump(body, fh)
        return self._send(200, {"id": "job-1", "state": "QUEUED"})

    def do_PUT(self):
        if self.path == "/v1/jobs/job-1/start":
            JOB.state = "RUNNING"
            return self._send(200, {"state": "READY_TO_START"})
        if self.path == "/v1/jobs/job-1/cancel":
            JOB.cancel_requested = True
            return self._send(200, {"state": "STOPPING"})
        return self._send(404, {"error": "not found"})


def main(argv: list[str]) -> int:
    if (rec := os.environ.get("FAKE_FR_ARGV")):
        with open(rec, "a") as fh:
            fh.write(json.dumps(argv) + "\n")
    if os.environ.get("FAKE_FR_EXIT") == "1" and "-de" not in argv:
        return 1
    if "-do" in argv:
        with open(argv[argv.index("-do") + 1], "w") as fh:
            fh.write("(session cli)")
        return 0
    ep = next(a for a in argv if a.startswith("--api_server.endpoints="))
    port = int(re.search(r":(\d+)$", ep).group(1))
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

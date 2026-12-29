"""Blocks drawn side by side, each in a worker process that lives for the whole call.

A worker is ``python -m`` this module: it reads pickled :class:`~.block.Block` s from its standard
input and answers with rows. (``multiprocessing`` would import the caller's main module again, which
is the whole server when an MCP tool asks.) A worker that dies or hangs costs its block alone.
"""

from __future__ import annotations

import os
import pickle
import queue
import subprocess
import sys
import tempfile
import threading
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .block import Block, draw_block

_GRACE = 120.0  # seconds beyond the limit of the search, for finishing and checking


def cores() -> int:
    """The processors this process may use."""
    try:
        return len(os.sched_getaffinity(0))
    except AttributeError:  # not on every system
        return os.cpu_count() or 1


def draw_all(blocks: Sequence[Block], jobs: int | None = None) -> list[dict]:
    """The rows of the blocks, in their order."""
    count = min(len(blocks), jobs or min(cores(), 8))
    if not count:
        return []
    free: queue.SimpleQueue = queue.SimpleQueue()
    workers = [_Worker() for _ in range(count)]
    for w in workers:
        free.put(w)

    def draw(block):
        worker = free.get()
        try:
            return worker.draw(block)
        finally:
            free.put(worker)

    try:
        with ThreadPoolExecutor(count) as pool:
            return list(pool.map(draw, blocks))
    finally:
        for w in workers:
            w.close()


class _Worker:
    def __init__(self):
        self.process = None

    def draw(self, block: Block) -> dict:
        if self.process is None:
            env = {**os.environ, "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)}
            self.process = subprocess.Popen(
                [sys.executable, "-m", __name__], env=env,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            )  # fmt: skip
        timer = threading.Timer(block.max_seconds + _GRACE, self.process.kill)
        timer.start()
        try:
            pickle.dump(block, self.process.stdin)
            self.process.stdin.flush()
            return pickle.load(self.process.stdout)
        except (EOFError, OSError, pickle.UnpicklingError):
            code = self.process.wait()
            self.process = None
            return {
                "sheet": block.sheet, "block": block.title, "seconds": 0.0, "result": "crashed",
                "parts": len({p["ref"] for p in block.spec["parts"]}), "ports": 0, "near": 0,
                "why": f"the worker ended with code {code} before the block was drawn",
            }  # fmt: skip
        finally:
            timer.cancel()

    def close(self) -> None:
        if self.process is not None:
            self.process.stdin.close()
            self.process.wait()
            self.process.stdout.close()


def main() -> None:
    answers = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)  # whatever prints must not end up between the answers
    with tempfile.TemporaryDirectory(prefix="silkrein-block-") as folder:
        while True:
            try:
                block = pickle.load(sys.stdin.buffer)
            except EOFError:
                return
            pickle.dump(draw_block(block, Path(folder) / "block.kicad_sch"), answers)
            answers.flush()


if __name__ == "__main__":
    main()

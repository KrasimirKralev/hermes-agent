"""Read what a cron script prints, keeping a bounded part of it.

A script may run for an hour inside the gateway process, so buffering a runaway one (``yes``, a retry loop that
logs) whole takes every chat down with it.
"""

from __future__ import annotations

import io
import os
import subprocess
import sys
import threading
import time
from contextlib import suppress
from typing import IO, Callable, Optional

from agent.redaction.cut import CONTEXT_CHARS, hidden_head, hidden_tail
from terminal_backends.fd_wait import open_fd_waiter

# Kept of the end when the middle is dropped: the wake gate is the last line.
_TAIL_BYTES = 64 << 10


class _Stream:
    """One pipe, read to EOF on its own thread; keeps the first ``limit`` bytes and the newest ``_TAIL_BYTES``."""

    def __init__(self, pipe: IO[bytes], limit: int, stop: threading.Event):
        self._pipe, self._limit, self._stop = pipe, limit, stop
        self._head, self._tail, self._total = bytearray(), bytearray(), 0
        self.error: Optional[Exception] = None
        self.thread = threading.Thread(target=self._drain, name="cron-script-output", daemon=True)
        self.thread.start()

    def _drain(self) -> None:
        waiter = None
        try:
            fd = self._pipe.fileno()
            # POSIX waits in short slices, so ``stop`` ends the read while a descendant still holds the pipe.
            # Windows pipes cannot be selected: a read there blocks until EOF.
            if sys.platform != "win32" and (waiter := open_fd_waiter(fd)) is None:
                return
            while not self._stop.is_set():
                if waiter is not None and not waiter.wait(0.1):
                    continue
                if not (chunk := os.read(fd, 65536)):
                    return
                self._keep(chunk)
        except (OSError, ValueError) as exc:  # lost output must not read as an empty, successful run
            self.error = exc
        finally:
            if waiter is not None:
                waiter.close()
            with suppress(OSError):
                self._pipe.close()

    def _keep(self, chunk: bytes) -> None:
        room = self._limit - len(self._head)
        self._head += chunk[:room]
        self._tail += chunk[room:]
        del self._tail[:-_TAIL_BYTES]
        self._total += len(chunk)

    def text(self, encoding: Optional[str], hide: Callable[[str], str]) -> str:
        """The kept output with its secrets hidden. Each side of a cut gives up ``CONTEXT_CHARS`` of what was
        read, so a secret the cut went through is recognised."""
        dropped = self._total - len(self._head) - len(self._tail)
        if not dropped:
            return hide(_decode(self._head + self._tail, encoding).strip())
        head, tail = _decode(self._head, encoding), _decode(self._tail, encoding)
        head = hidden_head(head, max(0, len(head) - CONTEXT_CHARS), hide)
        tail = hidden_tail(tail, max(0, len(tail) - CONTEXT_CHARS), hide)
        return f"{head}\n\n[... about {dropped >> 20 or 1} MiB of output left out ...]\n\n{tail}".strip()


def _decode(data: bytearray, encoding: Optional[str]) -> str:
    """Like ``Popen(text=True, errors="replace")``: ``None`` is the locale's encoding, and newlines are unified."""
    return io.TextIOWrapper(io.BytesIO(data), encoding=encoding, errors="replace").read()


class ScriptOutput:
    """Stdout and stderr of a running script (binary pipes)."""

    def __init__(self, proc: subprocess.Popen, limit: int):
        assert proc.stdout is not None and proc.stderr is not None
        self._proc, self._stop = proc, threading.Event()
        self.stdout = _Stream(proc.stdout, limit, self._stop)
        self.stderr = _Stream(proc.stderr, limit, self._stop)

    def wait(self, timeout: float) -> bool:
        """Whether, within *timeout* seconds, both pipes ended and the script exited, like ``communicate``."""
        ends = time.monotonic() + timeout
        for stream in (self.stdout, self.stderr):
            stream.thread.join(max(0.0, ends - time.monotonic()))
            if stream.thread.is_alive():
                return False
            if stream.error is not None:
                raise stream.error
        with suppress(subprocess.TimeoutExpired):
            self._proc.wait(max(0.0, ends - time.monotonic()))
            return True
        return False

    def abandon(self) -> None:
        """Stop reading a killed script: a surviving descendant can hold the pipes open."""
        self._stop.set()
        for stream in (self.stdout, self.stderr):
            stream.thread.join(5.0)

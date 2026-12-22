"""A large app-server reply must be read in chunks, not one read(2) per byte."""

import io
import subprocess
import sys

import pytest

from agent.transports import codex_app_server

REPLY_BYTES = 800 * 1024

FAKE_CODEX = f"""#!{sys.executable}
import json, sys
for line in sys.stdin:
    message = json.loads(line)
    if "id" in message:
        size = {REPLY_BYTES} if message["method"] == "big" else 0
        print(json.dumps({{"id": message["id"], "result": {{"blob": "x" * size}}}}), flush=True)
"""


class _CountingPipe(io.RawIOBase):
    def __init__(self, raw):
        self._raw, self.reads = raw, 0

    def readable(self):
        return True

    def readinto(self, buffer):
        self.reads += 1
        return self._raw.readinto(buffer)

    def close(self):
        self._raw.close()
        super().close()


@pytest.mark.platforms("posix")
def test_large_app_server_reply_is_read_in_chunks(tmp_path, monkeypatch):
    codex = tmp_path / "codex"
    codex.write_text(FAKE_CODEX, encoding="utf-8")
    codex.chmod(0o755)
    pipes = []

    class CountingPopen(subprocess.Popen):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.stdout = _CountingPipe(self.stdout)
            pipes.append(self.stdout)

    with monkeypatch.context() as patched:
        patched.setattr(codex_app_server.subprocess, "Popen", CountingPopen)
        client = codex_app_server.CodexAppServerClient(codex_bin=str(codex))
    try:
        client.initialize()
        before = pipes[0].reads
        reply = client.request("big", {}, timeout=30)
        reads = pipes[0].reads - before
    finally:
        client.close()

    assert len(reply["blob"]) == REPLY_BYTES
    assert reads < REPLY_BYTES // 1024, f"{reads} reads for a {REPLY_BYTES}-byte reply"

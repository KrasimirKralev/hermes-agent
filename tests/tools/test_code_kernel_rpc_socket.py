"""execute_code's tool-RPC listener on a mount that cannot keep a socket private (#165092)."""

import errno
import os
import shutil
import socket
import stat
import tempfile

import pytest

import hermes_constants
from tools import code_kernel


@pytest.fixture
def refusing_mount(monkeypatch):
    """A socket dir where chmod on a socket fails with EINVAL and the mode stays 0755.

    That is what Docker Desktop's /opt/data bind mount does; everywhere else chmod is real."""
    mount = tempfile.mkdtemp(prefix="hk_", dir="/tmp")  # no-tmp: ok — short AF_UNIX path
    real_chmod = os.chmod

    def mount_chmod(path, mode, *args, **kwargs):
        if os.path.dirname(os.path.abspath(str(path))) == mount:
            real_chmod(path, 0o755)
            raise OSError(errno.EINVAL, "Invalid argument")
        return real_chmod(path, mode, *args, **kwargs)

    monkeypatch.setattr(os, "chmod", mount_chmod)
    monkeypatch.setattr(hermes_constants, "socket_safe_tmpdir", lambda: mount)
    yield mount
    shutil.rmtree(mount, ignore_errors=True)


@pytest.mark.skipif(os.name != "posix", reason="POSIX AF_UNIX listener")
def test_rpc_listener_stays_private_when_the_mount_refuses_socket_chmod(refusing_mount):
    kernel = code_kernel.SessionKernel(("owner", "session"))
    try:
        endpoint = code_kernel._bind_rpc_socket(kernel)

        assert not endpoint.startswith("tcp://")
        assert os.path.dirname(endpoint) != refusing_mount
        node = os.lstat(endpoint)
        assert stat.S_ISSOCK(node.st_mode)
        assert stat.S_IMODE(node.st_mode) & 0o077 == 0
        assert os.listdir(refusing_mount) == []
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client.connect(endpoint)
        client.close()
    finally:
        if kernel.server_sock is not None:
            kernel.server_sock.close()
        if kernel.sock_path:
            try:
                os.unlink(kernel.sock_path)
            except OSError:
                pass

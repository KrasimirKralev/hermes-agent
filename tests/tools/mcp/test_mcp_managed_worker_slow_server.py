"""One MCP server that is still connecting when discovery's time is up must not end a managed worker."""

import json
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent.managed_worker import discover_profile_mcp
from tests.tools.mcp.fixtures import reset_mcp_state
from tools.mcp import manager, models
from tools.registry import registry

_SERVER = textwrap.dedent('''
    import json, sys, time
    for line in sys.stdin:
        msg = json.loads(line)
        if "id" not in msg:
            continue
        result = {}
        if msg["method"] == "initialize":
            result = {"protocolVersion": msg["params"]["protocolVersion"], "capabilities": {"tools": {}},
                      "serverInfo": {"name": "fake", "version": "1"}}
        elif msg["method"] == "tools/list":
            time.sleep(float(sys.argv[1]))
            result = {"tools": [{"name": "lookup", "description": "d", "inputSchema": {"type": "object"}}]}
        print(json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": result}), flush=True)
''')


@pytest.fixture(autouse=True)
def _clean_mcp():
    with reset_mcp_state():
        yield


def test_worker_starts_with_the_servers_that_answered(hermes_home: Path, tmp_path: Path, monkeypatch) -> None:
    script = tmp_path / "server.py"
    script.write_text(_SERVER, encoding="utf-8")
    servers = {name: {"command": sys.executable, "args": [str(script), delay], "connect_timeout": 60}
               for name, delay in (("quick", "0"), ("slow", "60"))}
    (hermes_home / "config.yaml").write_text(json.dumps({"mcp_servers": servers}), encoding="utf-8")
    monkeypatch.setattr(models, "_MCP_DISCOVERY_PASS_MAX_SEC", 5)

    discover_profile_mcp(SimpleNamespace(toolsets=list(servers)))

    names = [name for name in registry.get_all_tool_names() if name.endswith("lookup")]
    assert len(names) == 1 and "quick" in names[0], names


def test_a_stopped_discovery_still_ends_the_worker(monkeypatch) -> None:
    def stopped(**_kwargs):
        raise InterruptedError("this discovery was stopped before it connected")

    monkeypatch.setattr(manager, "discover_mcp_tools", stopped)
    with pytest.raises(InterruptedError):
        discover_profile_mcp(SimpleNamespace(toolsets=[]))

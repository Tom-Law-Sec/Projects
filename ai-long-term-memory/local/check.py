"""Run real MCP handshakes against temporary storage, with no configured AI account."""
import asyncio
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SCRIPT = str(Path(__file__).with_name("memory.py").resolve())


async def check(folder, label, previous):
    raw = subprocess.check_output([sys.executable, SCRIPT, "--config", label], text=True)
    if label == "codex":
        entry = tomllib.loads(raw)["mcp_servers"]["memgw"]
    elif label == "opencode":
        cmd, *args = json.loads(raw)["mcp"]["memgw"]["command"]
        entry = {"command": cmd, "args": args}
    else:
        entry = json.loads(raw)["mcpServers"]["memgw"]
    params = StdioServerParameters(**entry, env={"MEMGW_HOME": folder})
    async with stdio_client(params) as streams, ClientSession(*streams) as session:
        await session.initialize()
        tools = await session.list_tools()
        assert len(tools.tools) == 4

        async def call(name, **kwargs):
            result = await session.call_tool("memory_" + name, kwargs)
            assert not result.isError, name
            return json.loads(result.content[0].text)

        assert (await call("whoami"))["client"] == label
        hits = (await call("search", q="saffron", namespace="sample"))["results"]
        assert (hits[0]["source_client"] if hits else None) == previous
        assert not (await call("search", q="saffron", namespace="other"))["results"]
        saved = await call("store", namespace="sample", kind="decision", title="Palette", body="Use saffron")
        assert saved["verified"]
        assert "sample" in (await call("namespaces"))["namespaces"]
        bad = await session.call_tool("memory_store", dict(namespace="sample", kind="note", title="bad", body="x"*581))
        assert bad.isError
        print(label, "OK")


async def main():
    with tempfile.TemporaryDirectory() as folder:
        previous = None
        for label in ("codex", "claude-code", "claude-desktop", "gemini", "antigravity", "opencode", "local", "codex"):
            await check(folder, label, previous)
            previous = label


if __name__ == "__main__":
    asyncio.run(main())

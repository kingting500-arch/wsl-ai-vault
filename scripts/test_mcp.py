"""Real stdio MCP handshake and GPU invocation, with the server running inside WSL."""
import asyncio
import json
import os
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]


def payload(result):
    value = result.model_dump(mode="json")
    if value.get("structuredContent") is not None:
        return value["structuredContent"]
    return json.loads(value["content"][0]["text"])


async def main():
    parameters = StdioServerParameters(command="wsl.exe", args=[
        "-d", "claude-az", "-u", "dev", "--cd", "/home/dev/workspace", "--exec", "/usr/local/bin/local-gpu-bridge"])
    async with stdio_client(parameters) as (incoming, outgoing):
        async with ClientSession(incoming, outgoing, read_timeout_seconds=60) as client:
            await client.initialize()
            tools = await client.list_tools()
            health = payload(await client.call_tool("gpu_host_health", {}))
            report = {"server_location": "claude-az", "tools": [x.name for x in tools.tools],
                      "health": health}
            if "error" not in health:
                report["render"] = payload(await client.call_tool("blender_run_optix", {
                    "parameters": {"resolution": 128, "samples": 4}, "wait_timeout": 30}))
            (ROOT / "validation/mcp-wsl.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
            print(json.dumps(report, indent=2))
            if health.get("exchange_mode") != "wsl" or report.get("render", {}).get("status") != "succeeded":
                raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())

"""End-to-end WSL stdio MCP calls, with artifact hashes verified in WSL itself."""
import asyncio
import hashlib
import json
import time
import subprocess
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from test_mcp import payload

ROOT = Path(__file__).resolve().parents[1]


async def main():
    parameters = StdioServerParameters(command="wsl.exe", args=[
        "-d", "claude-az", "-u", "dev", "--cd", "/home/dev/workspace", "--exec", "/usr/local/bin/local-gpu-bridge"])
    report = {}
    async with stdio_client(parameters) as (incoming, outgoing):
        async with ClientSession(incoming, outgoing, read_timeout_seconds=60) as client:
            await client.initialize()
            for name, tool, args in [
                ("comfyui", "comfyui_run_workflow", {"template": "comfy_smoke"}),
                ("minimax", "minimax_local_run", {"prompt": "A red sailboat moves slowly across a calm pond in warm morning light.", "params": {"seconds": 1, "seed": 42}}),
            ]:
                start = time.monotonic()
                result = payload(await client.call_tool(tool, args))
                while result.get("status") in {"queued", "running"} and time.monotonic() - start < 300:
                    await asyncio.sleep(2)
                    result = payload(await client.call_tool("gpu_job_status", {"job_id": result["job_id"]}))
                result["elapsed_seconds"] = round(time.monotonic() - start, 2)
                result["artifacts_verified_inside_wsl"] = []
                for artifact in result.get("outputs", []):
                    path = "/home/dev/workspace/io/" + artifact["relative_path"]
                    digest = subprocess.run(["wsl", "-d", "claude-az", "-u", "dev", "--exec", "sha256sum", path],
                                            capture_output=True, check=True).stdout.decode().split()[0]
                    result["artifacts_verified_inside_wsl"].append(digest == artifact["sha256"])
                report[name] = result
                print(json.dumps({name: result}), flush=True)
    success = all(value.get("status") == "succeeded" and value["artifacts_verified_inside_wsl"]
                  and all(value["artifacts_verified_inside_wsl"]) for value in report.values())
    report["all_passed"] = success
    (ROOT / "validation/mcp-wsl-video.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return int(not success)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

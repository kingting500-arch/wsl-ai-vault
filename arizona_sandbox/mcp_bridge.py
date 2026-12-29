"""Stdio MCP client. Credentials are read from a file, never command arguments."""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from urllib.parse import urlsplit
import ipaddress

import httpx
from mcp.server.mcpserver import MCPServer


server = MCPServer("local-gpu-bridge", version="0.1.0", log_level="ERROR",
                   instructions="Use registered local templates. Poll jobs until terminal status. "
                                "Files are relative to the dedicated exchange directory.")


def request(method: str, endpoint: str, payload: dict | None = None) -> dict:
    try:
        config = json.loads(Path(os.environ["SANDBOX_BRIDGE_CONFIG"]).read_text(encoding="utf-8"))
        url = urlsplit(config["gateway"])
        ip = ipaddress.ip_address(url.hostname)
        if (url.scheme != "http" or not (ip.is_loopback or ip.is_private)
                or url.username or url.password or url.path or url.query or url.fragment):
            return {"error": "invalid_bridge_endpoint"}
        token = Path(config["token_file"]).read_text(encoding="ascii").strip()
        with httpx.Client(trust_env=False, timeout=15, follow_redirects=False) as client:
            response = client.request(method, config["gateway"] + endpoint, json=payload,
                                      headers={"X-Bridge-Token": token})
            data = response.json()
            if response.status_code >= 400:
                code = data.get("error", "gateway_rejected_request")
                return {"error": code if re.fullmatch(r"[a-z_]+", code) else "gateway_error"}
            return data
    except Exception:
        return {"error": "gateway_unavailable_or_unconfigured"}


def submit(endpoint: str, template: str, parameters: dict, input_files: dict,
           wait_timeout: int) -> dict:
    if not 0 <= wait_timeout <= 120:
        return {"error": "wait_timeout_must_be_zero_to_120"}
    result = request("POST", endpoint, {"template": template, "parameters": parameters,
                                         "input_files": input_files})
    deadline = time.monotonic() + wait_timeout
    while result.get("status") in {"queued", "running"} and time.monotonic() < deadline:
        time.sleep(1)
        result = gpu_job_status(result["job_id"])
    return result


@server.tool()
def gpu_host_health() -> dict:
    """Check host adapters and exchange mode without disclosing host paths or IDs."""
    return request("GET", "/v1/health")


@server.tool()
def gpu_template_catalog() -> dict:
    """List approved ComfyUI and Blender templates, input slots and parameter limits."""
    return request("GET", "/v1/catalog")


@server.tool()
def gpu_job_status(job_id: str) -> dict:
    """Read a submitted job's status, artifact hashes and relative output paths."""
    if not re.fullmatch(r"[a-f0-9]{32}", job_id):
        return {"error": "invalid_job_id"}
    return request("GET", "/v1/jobs/" + job_id)


@server.tool()
def minimax_local_run(prompt: str, template: str = "minimax_h3_t2v",
                      input_files: dict[str, str] | None = None,
                      params: dict | None = None, wait_timeout: int = 0) -> dict:
    """Generate local MiniMax H3 video through ComfyUI; this is not a chat LLM API."""
    parameters = dict(params or {})
    parameters["prompt"] = prompt
    return submit("/v1/minimax/infer", template, parameters, input_files or {}, wait_timeout)


@server.tool()
def comfyui_run_workflow(template: str, parameters: dict | None = None,
                         input_files: dict[str, str] | None = None,
                         wait_timeout: int = 0) -> dict:
    """Run a registered API workflow; arbitrary nodes and host filenames are rejected."""
    return submit("/v1/comfyui/run", template, parameters or {}, input_files or {}, wait_timeout)


@server.tool()
def comfyui_workflow_catalog() -> dict:
    """List reviewed core nodes, installed model choices and dynamic graph limits. Does not start ComfyUI."""
    return request("GET", "/v1/comfyui/workflow-catalog")


@server.tool()
def comfyui_run_dynamic(workflow: dict, wait_timeout: int = 0) -> dict:
    """Compose an API graph using workflow-catalog nodes. LoadImage.image is an inbox-relative file.
    SaveImage takes images only; the gateway assigns its output path. Custom/script nodes are rejected.
    """
    if not 0 <= wait_timeout <= 120:
        return {"error": "wait_timeout_must_be_zero_to_120"}
    result = request("POST", "/v1/comfyui/workflow", {"workflow": workflow})
    deadline = time.monotonic() + wait_timeout
    while result.get("status") in {"queued", "running"} and time.monotonic() < deadline:
        time.sleep(1)
        result = gpu_job_status(result["job_id"])
    return result


@server.tool()
def blender_run_optix(template: str = "optix_smoke", parameters: dict | None = None,
                      wait_timeout: int = 0) -> dict:
    """Run a host-approved Blender script using OptiX; no arbitrary bpy code is accepted."""
    return submit("/v1/blender/exec", template, parameters or {}, {}, wait_timeout)


if __name__ == "__main__":
    server.run(transport="stdio")

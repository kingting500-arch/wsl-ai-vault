"""Exercise the running HTTP gateway and persist verifiable local evidence."""
import argparse
import json
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser()
parser.add_argument("kind", choices=["blender", "comfyui", "minimax"])
args = parser.parse_args()
endpoint, template = {
    "blender": ("/v1/blender/exec", "optix_smoke"),
    "comfyui": ("/v1/comfyui/run", "comfy_smoke"),
    "minimax": ("/v1/minimax/infer", "minimax_h3_t2v"),
}[args.kind]
token = (ROOT / "config/bridge.token").read_text(encoding="ascii").strip()
with httpx.Client(base_url="http://127.0.0.1:18100", trust_env=False, timeout=20,
                  headers={"X-Bridge-Token": token}) as client:
    response = client.post(endpoint, json={"template": template})
    response.raise_for_status()
    result = response.json()
    print(json.dumps(result), flush=True)
    deadline = time.monotonic() + 1000
    while result["status"] in {"queued", "running"} and time.monotonic() < deadline:
        time.sleep(2)
        result = client.get("/v1/jobs/" + result["job_id"]).json()
    destination = ROOT / "validation"
    destination.mkdir(exist_ok=True)
    (destination / (args.kind + "-smoke.json")).write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2), flush=True)
    if result["status"] != "succeeded":
        raise SystemExit(1)

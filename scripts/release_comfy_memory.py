"""Request idle model cleanup through the same authenticated gateway as GPU jobs."""
import json
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
settings = json.loads((ROOT / "config/host.wsl.local.json").read_text())
token = (ROOT / "config/bridge.token").read_text().strip()
try:
    with httpx.Client(trust_env=False, timeout=25, follow_redirects=False) as client:
        response = client.post(f"http://{settings['bind_host']}:{settings['port']}/v1/comfyui/release",
                               headers={"X-Bridge-Token": token})
        result = response.json()
        print(json.dumps(result))
        raise SystemExit(0 if response.status_code == 200 else 1)
except httpx.HTTPError:
    print('{"error":"gateway_unavailable_run_environment_check"}')
    raise SystemExit(1)

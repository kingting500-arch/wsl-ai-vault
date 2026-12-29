"""Build the host-reviewed core-node policy; never copy the user's input-file list."""
import copy
import hashlib
import json
from pathlib import Path

import httpx
from arizona_sandbox.config import load_settings
from arizona_sandbox.dynamic_workflow import NODES

ROOT = Path(__file__).resolve().parents[1]
settings = load_settings(ROOT / "config/host.wsl.local.json")
with httpx.Client(trust_env=False, timeout=15) as client:
    info = client.get(settings.comfy_url + "/object_info").json()
nodes = {}
for name in sorted(NODES):
    entry = info.get(name)
    if not entry or entry.get("python_module") != "nodes":
        continue
    inputs = entry["input"]
    fields = {kind: copy.deepcopy(inputs.get(kind, {})) for kind in ("required", "optional")}
    if name == "SaveImage":
        fields["required"].pop("filename_prefix", None)
    if name == "LoadImage":
        fields["required"]["image"] = ["INBOX_IMAGE"]
    for group in fields.values():
        for key, spec in group.items():
            if len(spec) > 1:
                spec[1] = {k: v for k, v in spec[1].items() if k in {"default", "min", "max", "step"}}
    nodes[name] = {**fields, "output": entry["output"]}
policy = {"nodes_sha256": hashlib.sha256((settings.comfy_root / "nodes.py").read_bytes()).hexdigest(), "nodes": nodes}
(ROOT / "config/dynamic-nodes.json").write_text(json.dumps(policy, indent=2, ensure_ascii=False), encoding="utf-8")
print(json.dumps({"approved_core_nodes": len(nodes), "user_image_list_exported": False}))

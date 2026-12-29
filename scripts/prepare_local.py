"""Idempotent local preparation. Does not change services, firewall or WSL settings."""
import hashlib
import json
import os
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config"
STATE = ROOT / "runtime"
SOURCE = Path(os.environ.get("COMFY_WORKFLOW_SOURCE", str(Path.cwd() / "config/templates")))


def write_new(path: Path, content: str):
    if not path.exists():
        path.write_text(content, encoding="utf-8")


def spec(path: Path, **kwargs):
    return {"file": path.relative_to(CONFIG).as_posix(),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), **kwargs}


def main():
    STATE.mkdir(exist_ok=True)
    token_file = CONFIG / "bridge.token"
    write_new(token_file, secrets.token_hex(32))
    registry = {"comfyui": {}, "blender": {}}
    for prefix, name in (("01", "minimax_h3_t2v"), ("04", "minimax_h3_i2v")):
        original = next(SOURCE.glob(prefix + "*.api.json"))
        graph = json.loads(original.read_text(encoding="utf-8"))
        for node in graph.values():
            node.pop("_meta", None)
        path = CONFIG / "templates" / (name + ".json")
        write_new(path, json.dumps(graph, indent=2, ensure_ascii=False))
        inputs = {"image": [key, "image"] for key, value in graph.items()
                  if value["class_type"] == "LoadImage"}
        registry["comfyui"][name] = spec(path, output_fields=[["92", "filename_prefix"]],
            input_files=inputs, parameters={
                "prompt": {"type": "string", "max_length": 8000, "default": "A red sailboat on a calm pond.", "target": ["1", "value"]},
                "seconds": {"type": "number", "minimum": 1, "maximum": 8, "default": 4, "target": ["133", "value"]},
                "seed": {"type": "integer", "minimum": 0, "maximum": 2147483647, "default": 42, "target": ["129", "noise_seed"]},
            })
    registry["comfyui"]["comfy_smoke"] = spec(CONFIG / "templates" / "comfy_smoke.json",
        output_fields=[["2", "filename_prefix"]], input_files={}, parameters={})
    registry["blender"]["optix_smoke"] = spec(CONFIG / "templates" / "optix_smoke.py",
        outputs=["render.png", "scene.glb"], parameters={
            "resolution": {"type": "integer", "minimum": 64, "maximum": 512, "default": 256},
            "samples": {"type": "integer", "minimum": 1, "maximum": 64, "default": 8},
        })
    write_new(CONFIG / "registry.json", json.dumps(registry, ensure_ascii=False, indent=2))
    local = {
        "bind_host": "127.0.0.1", "port": 18100,
        "allowed_clients": ["127.0.0.1/32", "::1/128"], "exchange_mode": "local-test",
        "io_root": str(STATE / "io"), "state_root": str(STATE),
        "token_file": str(token_file), "registry_file": str(CONFIG / "registry.json"),
        "comfy_url": "http://127.0.0.1:8188",
        "comfy_input": str(Path.home() / "Documents/ComfyUI/input"),
        "comfy_output": str(Path.home() / "Documents/ComfyUI/output"),
        "blender_executable": os.environ.get("BLENDER_EXECUTABLE", r"C:\Program Files\Blender Foundation\Blender 4.5\blender.exe"),
    }
    write_new(CONFIG / "host.local.json", json.dumps(local, indent=2, ensure_ascii=False))
    write_new(CONFIG / "bridge.local.json", json.dumps({
        "gateway": "http://127.0.0.1:18100", "token_file": str(token_file)}, indent=2))
    print("Local configuration and approved templates are ready. Token was not printed.")


if __name__ == "__main__":
    main()

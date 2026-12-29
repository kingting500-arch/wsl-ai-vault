"""Bounded graph composition over reviewed core nodes, with no host path inputs."""
from __future__ import annotations

import copy
import json
import math
import re
import warnings
from pathlib import Path

from PIL import Image

from .security import BridgeError, confined, safe_relative, sha256_file

NODES = {
    "EmptyImage", "LoadImage", "SaveImage", "ImageScale", "ImageInvert",
    "CheckpointLoaderSimple", "UNETLoader", "CLIPLoader", "DualCLIPLoader", "VAELoader",
    "CLIPTextEncode", "CLIPSetLastLayer", "EmptyLatentImage", "KSampler",
    "VAEDecode", "VAEEncode", "ConditioningCombine", "ConditioningZeroOut",
    "ControlNetLoader", "ControlNetApplyAdvanced", "LoraLoader",
}
LIMITS = {"width": (16, 1536), "height": (16, 1536), "batch_size": (1, 2),
          "steps": (1, 50), "cfg": (0, 20), "strength_model": (-4, 4), "strength_clip": (-4, 4)}
MODEL_FIELDS = {"ckpt_name", "unet_name", "clip_name", "clip_name1", "clip_name2", "vae_name", "lora_name", "control_net_name"}


class DynamicWorkflow:
    def __init__(self, settings):
        self.settings = settings

    def policy(self):
        path = self.settings.registry_file.parent / "dynamic-nodes.json"
        if not path.is_file():
            raise BridgeError("dynamic_workflows_not_configured", 503)
        policy = json.loads(path.read_text(encoding="utf-8"))
        root = self.settings.comfy_root
        if not root or sha256_file(root / "nodes.py") != policy["nodes_sha256"]:
            raise BridgeError("dynamic_node_installation_changed", 409)
        return policy

    def catalog(self):
        policy = self.policy()
        return {"nodes": policy["nodes"], "limits": {"max_nodes": 40, "max_samplers": 3,
                "max_outputs": 2, "numeric": LIMITS, "input_image_max_edge": 1536,
                "text_max_length": 8000}, "input_images": "relative files inside inbox",
                "output_prefix": "assigned by gateway", "custom_nodes": False}

    def validate(self, graph):
        schemas = self.policy()["nodes"]
        if not isinstance(graph, dict) or not 1 <= len(graph) <= 40:
            raise BridgeError("invalid_workflow_size")
        edges = {key: [] for key in graph}
        outputs, samplers = [], 0
        for key, node in graph.items():
            if not isinstance(key, str) or not re.fullmatch(r"[0-9]{1,8}", key):
                raise BridgeError("invalid_node_id")
            if not isinstance(node, dict) or set(node) != {"class_type", "inputs"}:
                raise BridgeError("invalid_node_structure")
            kind, supplied = node["class_type"], node["inputs"]
            if not isinstance(kind, str) or kind not in NODES or kind not in schemas:
                raise BridgeError("unapproved_node_type")
            if not isinstance(supplied, dict):
                raise BridgeError("invalid_node_inputs")
            spec = schemas[kind]
            fields = {**spec["required"], **spec["optional"]}
            if set(supplied) - set(fields) or set(spec["required"]) - set(supplied):
                raise BridgeError("invalid_node_input_fields")
            if kind == "SaveImage":
                outputs.append(key)
            samplers += kind == "KSampler"
            for name, value in supplied.items():
                field = fields[name]
                typ, options = field[0], field[1] if len(field) > 1 else {}
                if kind == "LoadImage" and name == "image":
                    self.input_image(value)
                elif isinstance(typ, list):
                    if not isinstance(value, (str, int, float, bool)) or value not in typ:
                        raise BridgeError("invalid_node_enum")
                    if name in MODEL_FIELDS:
                        safe_relative(value)
                elif typ in {"INT", "FLOAT"}:
                    expected = (int,) if typ == "INT" else (int, float)
                    low, high = LIMITS.get(name, (-1e20, 1e20))
                    if (type(value) not in expected or (isinstance(value, float) and not math.isfinite(value))
                            or not max(low, options.get("min", low)) <= value <= min(high, options.get("max", high))):
                        raise BridgeError("node_parameter_out_of_bounds")
                elif typ == "STRING":
                    if kind != "CLIPTextEncode" or name != "text" or not isinstance(value, str) or len(value) > 8000:
                        raise BridgeError("invalid_node_text")
                else:
                    if not isinstance(value, list) or len(value) != 2 or not isinstance(value[0], str) or type(value[1]) is not int:
                        raise BridgeError("invalid_node_link")
                    other = graph.get(value[0], {})
                    other_kind = other.get("class_type") if isinstance(other, dict) else None
                    source = schemas.get(other_kind, {}) if isinstance(other_kind, str) else {}
                    types = source.get("output", [])
                    if not 0 <= value[1] < len(types) or types[value[1]] != typ:
                        raise BridgeError("node_link_type_mismatch")
                    edges[key].append(value[0])
        if not 1 <= len(outputs) <= 2 or samplers > 3:
            raise BridgeError("workflow_resource_limit")
        kinds = [node['class_type'] for node in graph.values()]
        if (kinds.count('LoraLoader') > 4 or kinds.count('ControlNetLoader') > 2
                or kinds.count('CLIPTextEncode') > 8
                or sum(kinds.count(name) for name in ('CheckpointLoaderSimple','UNETLoader','CLIPLoader','DualCLIPLoader','VAELoader')) > 6):
            raise BridgeError("workflow_resource_limit")
        visiting, visited = set(), set()
        conditioning_sizes = {}
        def visit(key):
            if key in visiting:
                raise BridgeError("workflow_cycle")
            if key in visited:
                return
            visiting.add(key)
            for parent in edges[key]:
                visit(parent)
            node=graph[key]
            def size(field):
                link=node['inputs'][field]
                return conditioning_sizes.get((link[0],link[1]),1)
            kind=node['class_type']
            if kind=='ConditioningCombine':
                conditioning_sizes[key,0]=size('conditioning_1')+size('conditioning_2')
            elif kind=='ConditioningZeroOut':
                conditioning_sizes[key,0]=size('conditioning')
            elif kind=='ControlNetApplyAdvanced':
                conditioning_sizes[key,0]=size('positive')
                conditioning_sizes[key,1]=size('negative')
            if any(conditioning_sizes.get((key,index),1)>8 for index in range(2)):
                raise BridgeError("workflow_conditioning_expansion_limit")
            visiting.remove(key)
            visited.add(key)
        for key in outputs:
            visit(key)
        if visited != set(graph):
            raise BridgeError("workflow_disconnected_nodes")

    def input_image(self, name):
        if not isinstance(name, str):
            raise BridgeError("invalid_input_image")
        source = confined(self.settings.io_root / "inbox", name, exists=True)
        if source.stat().st_size > 32 * 1024 * 1024:
            raise BridgeError("input_image_too_large", 413)
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(source) as image:
                    if image.format not in {"PNG", "JPEG", "WEBP"} or getattr(image, "n_frames", 1) != 1 or max(image.size) > 1536:
                        raise BridgeError("unsupported_input_image")
                    image.verify()
        except BridgeError:
            raise
        except Exception:
            raise BridgeError("invalid_input_image") from None
        return source

    def prepare(self, job_id, graph):
        self.validate(graph)
        result = copy.deepcopy(graph)
        for key, node in result.items():
            if node["class_type"] == "SaveImage":
                node["inputs"]["filename_prefix"] = f"ArizonaSandbox/{job_id}/node_{key}"
            elif node["class_type"] == "LoadImage":
                source = self.input_image(node["inputs"]["image"])
                relative = f"ArizonaSandbox/{job_id}/input_{key}.png"
                target = confined(self.settings.comfy_input, relative, exists=False)
                target.parent.mkdir(parents=True, exist_ok=True)
                # Re-encode only pixels. No client metadata or caller-selected host path.
                with Image.open(source) as image, target.open("xb") as output:
                    image.convert("RGB").save(output, format="PNG")
                node["inputs"]["image"] = relative
        return result

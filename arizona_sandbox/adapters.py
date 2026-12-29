from __future__ import annotations

import copy
import json
import os
import subprocess
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .config import Settings
from .comfy_service import ComfyService
from .dynamic_workflow import DynamicWorkflow
from .security import BridgeError, confined, publish_file, safe_relative, sha256_file


class Adapters:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.registry = json.loads(settings.registry_file.read_text(encoding="utf-8"))
        self.registry_root = settings.registry_file.parent.resolve()
        self.comfy_service = ComfyService(settings)
        self.dynamic = DynamicWorkflow(settings)
        self.has_queued_jobs = lambda: False

    def entry(self, kind: str, name: str) -> tuple[dict, Path]:
        entry = self.registry.get(kind, {}).get(name)
        if not entry:
            raise BridgeError("unregistered_template")
        source = confined(self.registry_root, entry["file"], exists=True)
        if sha256_file(source) != entry["sha256"]:
            raise BridgeError("template_hash_mismatch", 409)
        return entry, source

    def catalog(self) -> dict:
        return {kind: [{"id": name, "parameters": entry.get("parameters", {}),
                        "input_files": list(entry.get("input_files", {}))}
                       for name, entry in self.registry.get(kind, {}).items()]
                for kind in ("comfyui", "blender")}

    def validate_parameters(self, entry: dict, supplied: dict) -> dict:
        spec = entry.get("parameters", {})
        if set(supplied) - set(spec):
            raise BridgeError("unregistered_parameter")
        result = {}
        for name, item in spec.items():
            value = supplied.get(name, item.get("default"))
            kind = item["type"]
            if kind == "string":
                if not isinstance(value, str) or len(value) > item.get("max_length", 8000):
                    raise BridgeError("invalid_parameter")
            elif kind in {"integer", "number"}:
                expected = (int,) if kind == "integer" else (int, float)
                if type(value) not in expected or not item["minimum"] <= value <= item["maximum"]:
                    raise BridgeError("invalid_parameter")
            else:
                raise BridgeError("invalid_template_schema", 500)
            result[name] = value
        return result

    def check_request(self, kind: str, template: str, parameters: dict, inputs: dict) -> None:
        entry, _ = self.entry(kind, template)
        self.validate_parameters(entry, parameters)
        if set(inputs) != set(entry.get("input_files", {})):
            raise BridgeError("invalid_input_file_slots")
        for name in inputs.values():
            source = confined(self.settings.io_root / "inbox", name, exists=True)
            if source.stat().st_size > self.settings.max_file_bytes:
                raise BridgeError("input_too_large", 413)

    def health(self) -> dict:
        comfy_ok = False
        try:
            with httpx.Client(trust_env=False, timeout=httpx.Timeout(2.5, connect=0.5), follow_redirects=False) as client:
                response = client.get(self.settings.comfy_url + "/system_stats")
                comfy_ok = response.status_code == 200 and isinstance(response.json(), dict)
        except Exception:
            pass
        return {"exchange_mode": self.settings.exchange_mode, "comfyui_online": comfy_ok,
                "minimax_backend": "comfyui_registered_video_workflows",
                "minimax_online": comfy_ok,
                "blender_installed": self.settings.blender_executable.is_file(),
                "comfyui_start_mode": "on_demand",
                "comfyui_auto_release": "after_completed_job_if_idle",
                "arbitrary_host_code": False}

    def comfyui(self, job_id: str, template: str, parameters: dict, inputs: dict) -> dict:
        settings = self.settings
        entry, source = self.entry("comfyui", template)
        parameters = self.validate_parameters(entry, parameters)
        graph = copy.deepcopy(json.loads(source.read_text(encoding="utf-8")))
        for name, value in parameters.items():
            node, field = entry["parameters"][name]["target"]
            graph[node]["inputs"][field] = value
        for idx, (slot, name) in enumerate(inputs.items()):
            input_source = confined(settings.io_root / "inbox", name, exists=True)
            # Copy only the named file, to a generated filename in ComfyUI's input area.
            copied = publish_file(input_source, settings.comfy_input, job_id, len(graph) + idx)
            relative = copied["relative_path"].removeprefix("outbox/")
            node, field = entry["input_files"][slot]
            graph[node]["inputs"][field] = relative
        for node, field in entry["output_fields"]:
            graph[node]["inputs"][field] = f"ArizonaSandbox/{job_id}/result"
        return self.execute_comfy(job_id, graph)

    def dynamic_comfy(self, job_id: str, graph: dict) -> dict:
        return self.execute_comfy(job_id, self.dynamic.prepare(job_id, graph))

    def execute_comfy(self, job_id: str, graph: dict) -> dict:
        settings = self.settings
        port = urlsplit(settings.comfy_url).port or 80
        self.comfy_service.ensure_online()
        # The same loopback-only, no-redirect transport is used for all local calls.
        timeout = httpx.Timeout(30.0, connect=5.0)
        with httpx.Client(trust_env=False, timeout=timeout, follow_redirects=False) as client:
            try:
                # Wait politely if ComfyUI is still finishing an earlier job or slow VRAM cleanup,
                # rather than cascade-failing every queued job behind it.
                queue_deadline = time.monotonic() + min(settings.job_timeout, 600)
                connect_error_since: float | None = None
                stall_streak = 0
                while True:
                    try:
                        queue = client.get(settings.comfy_url + "/queue")
                        queue.raise_for_status()
                        connect_error_since = None
                        stall_streak = 0
                    except (httpx.TimeoutException, httpx.ReadError, httpx.RemoteProtocolError):
                        if time.monotonic() >= queue_deadline:
                            if self.comfy_service._is_port_bound(port):
                                raise BridgeError("comfyui_busy_with_existing_job", 409) from None
                            raise BridgeError("comfyui_unavailable", 503) from None
                        stall_streak += 1
                        time.sleep(min(2 * stall_streak, 10))
                        continue
                    except httpx.ConnectError:
                        now = time.monotonic()
                        if self.comfy_service._is_port_bound(port):
                            # Listener is still bound; accept backlog is saturated under heavy GPU/VAE work.
                            connect_error_since = None
                            if now >= queue_deadline:
                                raise BridgeError("comfyui_busy_with_existing_job", 409) from None
                            stall_streak += 1
                            time.sleep(min(2 * stall_streak, 10))
                            continue
                        if connect_error_since is None:
                            connect_error_since = now
                        if now - connect_error_since >= 15 or now >= queue_deadline:
                            raise BridgeError("comfyui_unavailable", 503) from None
                        time.sleep(2)
                        continue
                    queued = queue.json()
                    if not (queued.get("queue_running") or queued.get("queue_pending")):
                        break
                    if time.monotonic() >= queue_deadline:
                        raise BridgeError("comfyui_busy_with_existing_job", 409)
                    time.sleep(2)
                prompt_id = None
                for attempt in range(3):
                    try:
                        response = client.post(settings.comfy_url + "/prompt",
                                               json={"prompt": graph, "client_id": job_id})
                        if response.status_code != 200:
                            raise BridgeError("comfyui_rejected_workflow", 502)
                        prompt_id = response.json()["prompt_id"]
                        break
                    except (httpx.TimeoutException, httpx.ReadError, httpx.RemoteProtocolError, httpx.ConnectError) as exc:
                        if isinstance(exc, httpx.ConnectError) and not self.comfy_service._is_port_bound(port):
                            raise BridgeError("comfyui_unavailable", 503) from None
                        # Check /queue before reposting so a slow /prompt response never duplicates the job.
                        time.sleep(2)
                        try:
                            q_check = client.get(settings.comfy_url + "/queue")
                            if q_check.status_code == 200:
                                q_data = q_check.json()
                                for bucket in ("queue_running", "queue_pending"):
                                    for item in q_data.get(bucket, []):
                                        if (isinstance(item, list) and len(item) >= 4
                                                and isinstance(item[3], dict)
                                                and item[3].get("client_id") == job_id
                                                and isinstance(item[1], str)):
                                            prompt_id = item[1]
                                            break
                                    if prompt_id:
                                        break
                        except httpx.HTTPError:
                            pass
                        if prompt_id:
                            break
                        if attempt == 2:
                            raise BridgeError("comfyui_unavailable", 503) from None
                if not isinstance(prompt_id, str) or len(prompt_id) > 80 or not all(
                    c in "0123456789abcdef-" for c in prompt_id.lower()
                ):
                    raise BridgeError("invalid_upstream_job_id", 502)
                deadline = time.monotonic() + settings.job_timeout
                connect_error_since = None
                stall_streak = 0
                while time.monotonic() < deadline:
                    try:
                        history_response = client.get(settings.comfy_url + "/history/" + prompt_id)
                        history_response.raise_for_status()
                        connect_error_since = None
                        stall_streak = 0
                    except (httpx.TimeoutException, httpx.ReadError, httpx.RemoteProtocolError):
                        # ComfyUI's HTTP server can briefly stall during heavy video VAE decode/offload;
                        # back off gently so we don't flood the listen backlog with CloseWait sockets,
                        # and keep polling until deadline instead of abandoning a healthy running job.
                        stall_streak += 1
                        time.sleep(min(2 * stall_streak, 10))
                        continue
                    except httpx.ConnectError:
                        if self.comfy_service._is_port_bound(port):
                            # Process is still bound on 127.0.0.1:port (backlog saturated during VAE decode);
                            # do not mistake a saturated accept queue for a crashed ComfyUI process.
                            connect_error_since = None
                            stall_streak += 1
                            time.sleep(min(2 * stall_streak, 10))
                            continue
                        now = time.monotonic()
                        if connect_error_since is None:
                            connect_error_since = now
                        if now - connect_error_since >= 30:
                            raise BridgeError("comfyui_unavailable", 503) from None
                        time.sleep(2)
                        continue
                    history = history_response.json().get(prompt_id)
                    if history:
                        # Only a terminal history entry permits automatic cleanup.
                        # A timeout/network failure may leave a job running upstream.
                        try:
                            if history.get("status", {}).get("status_str") != "success":
                                raise BridgeError("comfyui_execution_failed", 502)
                            outputs = self.collect_comfy_outputs(job_id, history)
                        finally:
                            try:
                                if self.has_queued_jobs():
                                    # Skip /free completely while another job is queued behind this one:
                                    # ComfyUI's /free(unload_models=False, free_memory=True) clears the
                                    # node execution cache without unloading dynamic-VRAM weights, forcing
                                    # large models (e.g. MiniMax H3) to reload under RAM pressure.
                                    cleanup = {
                                        "status": "deferred_batch",
                                        "release_requested": False,
                                        "unload_models": False,
                                    }
                                elif (
                                    self.comfy_service.has_managed_process()
                                    and settings.comfy_idle_stop_seconds > 0
                                ):
                                    # Keep our managed ComfyUI warm across short gaps between single-clip
                                    # jobs (avoiding 38 GB cold-reload thrashing), and stop automatically
                                    # after comfy_idle_stop_seconds of continuous inactivity.
                                    delay = self.comfy_service.schedule_idle_stop()
                                    cleanup = {
                                        "status": "kept_warm_idle_timer",
                                        "release_requested": False,
                                        "unload_models": False,
                                        "idle_stop_seconds": delay,
                                    }
                                else:
                                    cleanup = self.comfy_service.release_idle(
                                        unload_models=True, stop_managed_if_idle=True
                                    )
                            except Exception:
                                cleanup = {"status": "release_failed", "release_requested": False}
                        return {"outputs": outputs, "backend": "comfyui", "memory_cleanup": cleanup}
                    time.sleep(1)
                # Do not call ComfyUI's global /interrupt: it can cancel someone else's job.
                # Only auto-reset a gateway-managed ComfyUI if it is exclusively wedged on this timed-out job.
                if (
                    settings.comfy_recover_on_timeout
                    and settings.job_timeout > 0
                    and self.comfy_service.recover_stalled_managed_job(prompt_id, job_id)
                ):
                    raise BridgeError("comfyui_wait_timeout_recovered", 504)
                raise BridgeError("comfyui_wait_timeout_job_may_still_run", 504)
            except httpx.HTTPError:
                raise BridgeError("comfyui_unavailable", 503) from None

    def collect_comfy_outputs(self, job_id: str, history: dict) -> list[dict]:
        descriptors = []

        def walk(value):
            if isinstance(value, dict):
                if "filename" in value and value.get("type") == "output":
                    descriptors.append(value)
                else:
                    for child in value.values():
                        walk(child)
            elif isinstance(value, list):
                for child in value:
                    walk(child)

        walk(history.get("outputs", {}))
        artifacts = []
        seen = set()
        for item in descriptors:
            name = "/".join(p for p in (item.get("subfolder", ""), item["filename"]) if p)
            # ComfyUI on Windows emits backslashes. Normalize upstream metadata only;
            # client-supplied paths remain POSIX-only and the task prefix is still enforced.
            name = name.replace("\\", "/")
            safe_relative(name)
            if not name.startswith(f"ArizonaSandbox/{job_id}/"):
                raise BridgeError("unexpected_upstream_output_location", 502)
            if name in seen:
                continue
            seen.add(name)
            source = confined(self.settings.comfy_output, name, exists=True)
            if source.stat().st_size > self.settings.max_file_bytes:
                raise BridgeError("output_too_large", 502)
            artifacts.append(publish_file(source, self.settings.io_root / "outbox", job_id,
                                          len(artifacts)))
        if not artifacts:
            raise BridgeError("no_output_artifacts", 502)
        return artifacts

    def blender(self, job_id: str, template: str, parameters: dict, inputs: dict) -> dict:
        settings = self.settings
        entry, script = self.entry("blender", template)
        parameters = self.validate_parameters(entry, parameters)
        if not settings.blender_executable.is_file():
            raise BridgeError("blender_not_installed", 503)
        job_dir = settings.state_root / "jobs" / job_id
        job_dir.mkdir()
        request_file = job_dir / "request.json"
        request_file.write_text(json.dumps({"parameters": parameters, "output_dir": str(job_dir)}),
                                encoding="utf-8")
        args = [str(settings.blender_executable), "--background", "--factory-startup",
                "--disable-autoexec", "--python-exit-code", "1", "--python", str(script),
                "--", str(request_file)]
        environment = {k: v for k, v in os.environ.items()
                       if "proxy" not in k.lower() and k not in {"PYTHONPATH", "PYTHONHOME"}}
        environment.update(PYTHONIOENCODING="utf-8", LANG="en_US.UTF-8")
        with (job_dir / "blender.log").open("wb") as log:
            try:
                completed = subprocess.run(args, cwd=job_dir, env=environment, stdout=log,
                                           stderr=subprocess.STDOUT, timeout=settings.job_timeout,
                                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except subprocess.TimeoutExpired:
                raise BridgeError("blender_timeout", 504) from None
        if completed.returncode:
            raise BridgeError("blender_execution_failed", 502)
        outputs = []
        for name in entry["outputs"]:
            artifact = confined(job_dir, name, exists=True)
            outputs.append(publish_file(artifact, settings.io_root / "outbox", job_id, len(outputs)))
        # Optional evidence file is generated by the trusted local script, never supplied by clients.
        device = "not_reported"
        evidence = job_dir / "device.json"
        if evidence.exists():
            data = json.loads(evidence.read_text(encoding="utf-8"))
            if data.get("backend") == "OPTIX" and data.get("gpu_enabled") is True:
                device = "OPTIX"
        return {"outputs": outputs, "backend": "blender", "device": device}

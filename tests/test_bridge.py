import asyncio
import json
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from arizona_sandbox.config import load_settings
from arizona_sandbox.gateway import create_app
from arizona_sandbox.jobs import JobQueue
from arizona_sandbox.security import BridgeError, confined, publish_file, safe_relative

ROOT = Path(__file__).resolve().parents[1]


class Paths(unittest.TestCase):
    def test_reject_unsafe_names(self):
        for name in ["../secret", "/etc/passwd", "C:/Users/test", "C:\\secret", "\\\\host\\share",
                     "file.txt:ads", "%2e%2e/file", "a//b", "a/./b", "CON.txt", "com1", "name."]:
            with self.subTest(name=name), self.assertRaises(BridgeError):
                safe_relative(name)

    def test_valid_relative_names(self):
        self.assertEqual(safe_relative("task-01/image_1.png"), "task-01/image_1.png")

    def test_missing_input_returns_public_boundary_error(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(BridgeError) as error:
                confined(Path(folder), "missing.png", exists=True)
            self.assertEqual(error.exception.code, "input_not_accessible")

    def test_existing_output_is_never_deleted(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "source.png").write_bytes(b"new")
            (root / "outbox/job").mkdir(parents=True)
            original = root / "outbox/job/000.png"
            original.write_bytes(b"original")
            with self.assertRaises(FileExistsError):
                publish_file(root / "source.png", root / "outbox", "job", 0)
            self.assertEqual(original.read_bytes(), b"original")

    def test_symlink_cannot_escape(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "inbox").mkdir()
            (root / "secret.txt").write_text("private")
            try:
                (root / "inbox/link.txt").symlink_to(root / "secret.txt")
            except OSError:
                self.skipTest("Windows user does not have symlink creation permission")
            with self.assertRaises(BridgeError):
                confined(root / "inbox", "link.txt", exists=True)


class Gateway(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.settings = load_settings(ROOT / ("config/host.local.json" if (ROOT / "config/host.local.json").exists() else "config/host.local.example.json")).model_copy(update={
            "io_root": root / "io", "state_root": root / "state", "token_file": root / "token",
            "max_body_bytes": 1024, "max_jobs": 2,
        })
        self.settings.token_file.write_text("a" * 64, encoding="ascii")
        self.app = create_app(self.settings)
        self.client = TestClient(self.app, client=("127.0.0.1", 50000), raise_server_exceptions=False)
        self.client.__enter__()
        self.headers = {"X-Bridge-Token": "a" * 64}

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.temp.cleanup()

    def test_authentication_on_every_route(self):
        for method, path in [("GET", "/v1/health"), ("GET", "/v1/catalog"),
                             ("GET", "/v1/jobs/" + "a" * 32), ("POST", "/v1/blender/exec"),
                             ("POST", "/v1/comfyui/run"), ("POST", "/v1/minimax/infer"),
                             ("POST", "/v1/comfyui/release"), ("POST", "/v1/comfyui/workflow"),
                             ("GET", "/v1/comfyui/workflow-catalog")]:
            with self.subTest(path=path):
                self.assertEqual(self.client.request(method, path).status_code, 401)

    def test_duplicate_tokens_rejected(self):
        response = self.client.get("/v1/catalog", headers=[("X-Bridge-Token", "a" * 64),
                                                         ("X-Bridge-Token", "a" * 64)])
        self.assertEqual(response.status_code, 401)

    def test_browser_origin_rejected(self):
        self.assertEqual(self.client.get("/v1/catalog", headers={**self.headers,
                          "Origin": "http://evil.test"}).status_code, 403)

    def test_client_allowlist_not_forwarded_header(self):
        with TestClient(create_app(self.settings), client=("192.0.2.50", 1)) as client:
            self.assertEqual(client.get("/v1/catalog", headers={**self.headers,
                             "X-Forwarded-For": "127.0.0.1"}).status_code, 403)

    def test_raw_code_rejected_and_not_echoed(self):
        response = self.client.post("/v1/blender/exec", headers=self.headers,
                                    json={"template": "optix_smoke", "bpy_script": "C:\\secret"})
        self.assertEqual(response.status_code, 422)
        self.assertNotIn("secret", response.text)

    def test_body_limit_including_streaming(self):
        response = self.client.post("/v1/blender/exec", headers=self.headers,
                                    content=iter([b"a" * 600, b"b" * 600]))
        self.assertEqual(response.status_code, 413)

    def test_parameter_boundary(self):
        response = self.client.post("/v1/blender/exec", headers=self.headers,
                                    json={"template": "optix_smoke", "parameters": {"resolution": 9000}})
        self.assertEqual(response.status_code, 400)

    def test_unknown_template_is_rejected(self):
        response = self.client.post("/v1/comfyui/run", headers=self.headers,
                                    json={"template": "download_and_run"})
        self.assertEqual(response.json()["error"], "unregistered_template")

    def test_catalog_has_no_host_paths_or_node_targets(self):
        response = self.client.get("/v1/catalog", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        for private in ("C:\\", "D:\\", "sha256", '"file":', '"target":'):
            self.assertNotIn(private, response.text)

    def test_exception_is_sanitized_at_job_boundary(self):
        with patch.object(self.app.state.adapters, "blender", side_effect=RuntimeError(
            "Traceback C:\\Users\\private\\Documents\\secret.txt 系统错误")):
            response = self.client.post("/v1/blender/exec", headers=self.headers,
                                        json={"template": "optix_smoke"})
            self.assertEqual(response.status_code, 202)
            job_id = response.json()["job_id"]
            for _ in range(100):
                result = self.client.get("/v1/jobs/" + job_id, headers=self.headers).json()
                if result["status"] == "failed":
                    break
                time.sleep(0.01)
            self.assertEqual(result["error"], "local_tool_failed")
            self.assertNotIn("private", json.dumps(result))

    def test_upstream_output_must_belong_to_job(self):
        history = {"outputs": {"x": {"images": [{"filename": "secret.png", "subfolder": "other_job",
                                                   "type": "output"}]}}}
        with self.assertRaises(BridgeError):
            self.app.state.adapters.collect_comfy_outputs("a" * 32, history)

    def test_windows_comfy_output_paths(self):
        job = "b" * 32
        root = self.settings.state_root / "comfy"
        output = root / "ArizonaSandbox" / job
        output.mkdir(parents=True)
        (output / "result.png").write_bytes(b"test")
        self.app.state.adapters.settings = self.settings.model_copy(update={"comfy_output": root})
        history = {"outputs": {"x": {"images": [{"filename": "result.png",
                   "subfolder": "ArizonaSandbox\\" + job, "type": "output"}]}}}
        result = self.app.state.adapters.collect_comfy_outputs(job, history)
        self.assertEqual(result[0]["bytes"], 4)

    def test_template_hash_tampering_rejected(self):
        self.app.state.adapters.registry["blender"]["optix_smoke"]["sha256"] = "0" * 64
        response = self.client.post("/v1/blender/exec", headers=self.headers,
                                    json={"template": "optix_smoke"})
        self.assertEqual(response.status_code, 409)


class Configuration(unittest.TestCase):
    def test_no_nonlocal_upstream_or_wildcard_listener(self):
        original = json.loads((ROOT / ("config/host.local.json" if (ROOT / "config/host.local.json").exists() else "config/host.local.example.json")).read_text(encoding="utf-8"))
        from arizona_sandbox.config import Settings
        for field, value in [("comfy_url", "http://evil.test"), ("comfy_url", "http://localhost:8188"),
                             ("bind_host", "0.0.0.0"), ("allowed_clients", ["172.16.0.0/12"])]:
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                Settings.model_validate({**original, field: value})

    def test_restart_does_not_resubmit_gpu_job(self):
        with tempfile.TemporaryDirectory() as folder:
            queue = JobQueue(Path(folder), 2)
            queue.save({"job_id": "a" * 32, "status": "running"})
            asyncio.run(queue.close())
            restored = JobQueue(Path(folder), 2)
            self.assertEqual(restored.get("a" * 32)["status"], "interrupted")
            asyncio.run(restored.close())


if __name__ == "__main__":
    unittest.main(verbosity=2)

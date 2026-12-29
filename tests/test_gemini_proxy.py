import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from arizona_sandbox.config import load_settings
from arizona_sandbox.gateway import create_app

ROOT = Path(__file__).resolve().parents[1]
FAKE_GEMINI_KEY = "AQ." + "Ab8RN6TEST_DUMMY_GEMINI_KEY_1234567890abcdefXYZ987654"
FAKE_GEMINI_KEY_2 = "AQ." + "Ab8RN6BACKUP_DUMMY_GEMINI_KEY_9876543210fedcbaABC123"
FAKE_GEMINI_PROXY_TOKEN = "gemini-proxy-" + "d" * 64
FAKE_OPENAI_KEY = "sk-" + "proj-DUMMY_OPENAI_TEST_1234567890abcdef1234567890"
FAKE_OPENAI_PROXY_TOKEN = "sk-proxy-" + "b" * 64


class _MockGeminiHandler(BaseHTTPRequestHandler):
    seen_requests: list[dict] = []
    quota_exhausted_keys: set[str] = set()
    key2_only_batches: set[str] = set()

    def log_message(self, format, *args):
        pass

    def _record(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length) if length else b""
        self.__class__.seen_requests.append({
            "method": self.command,
            "path": self.path,
            "headers": {k.lower(): v for k, v in self.headers.items()},
            "body": body,
        })
        return body

    def do_GET(self):
        self._record()
        parsed = urlsplit(self.path)
        if parsed.path in ("/v1beta/models", "/v1/models"):
            data = json.dumps({
                "models": [
                    {"name": "models/gemini-4-hydrogen", "displayName": "Gemini 4 Hydrogen"},
                    {"name": "models/gemini-nano-banana-2.1", "displayName": "Nano Banana 2.1"},
                    {"name": "tunedModels/private-secret-model", "displayName": "Private"},
                ]
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("server", "ESF")
            self.send_header("set-cookie", "NID=secret")
            self.send_header("alt-svc", 'h3=":443"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if parsed.path.startswith("/v1beta/batches/"):
            batch_id = parsed.path.split("/")[-1]
            api_key = self.headers.get("x-goog-api-key", "")
            if batch_id in self.__class__.key2_only_batches and api_key != FAKE_GEMINI_KEY_2:
                err = json.dumps({"error": {"code": 404, "message": f"Batch not found for {api_key}"}}).encode("utf-8")
                self.send_response(404)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(err)))
                self.end_headers()
                self.wfile.write(err)
                return
            data = json.dumps({
                "name": f"batches/{batch_id}",
                "metadata": {"state": "BATCH_STATE_SUCCEEDED"},
                "response": {"responsesFile": f"files/out_{batch_id}"},
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if parsed.path == "/download/v1beta/files/out_123:download":
            raw = b'{"key":"k1","response":{}}\n'
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        body = self._record()
        parsed = urlsplit(self.path)
        if parsed.path == "/v1beta/interactions":
            req = json.loads(body.decode("utf-8"))
            api_key = self.headers.get("x-goog-api-key", "")
            if api_key in self.__class__.quota_exhausted_keys and not req.get("previous_interaction_id"):
                err = json.dumps({
                    "error": {
                        "code": 429,
                        "status": "RESOURCE_EXHAUSTED",
                        "message": f"Quota exceeded for {api_key}",
                    }
                }).encode("utf-8")
                self.send_response(429)
                self.send_header("Content-Type", "application/json")
                self.send_header("Retry-After", "60")
                self.send_header("Content-Length", str(len(err)))
                self.end_headers()
                self.wfile.write(err)
                return
            if req.get("trigger_error"):
                err = json.dumps({
                    "error": {
                        "code": 403,
                        "message": f"Denied for {FAKE_GEMINI_KEY} {FAKE_GEMINI_KEY_2} {"AIza" + "SyFAKE_SECOND_KEY_123456789012345"} projects/123456789 owner@example.com",
                    }
                }).encode("utf-8")
                self.send_response(403)
                self.send_header("Content-Type", "application/json")
                self.send_header("server", "ESF")
                self.send_header("Content-Length", str(len(err)))
                self.end_headers()
                self.wfile.write(err)
                return
            inter_id = "int_k2" if api_key == FAKE_GEMINI_KEY_2 else "int_1"
            ok = json.dumps({"id": inter_id, "used_key_tag": "k2" if api_key == FAKE_GEMINI_KEY_2 else "k1", "outputs": [{"type": "text", "text": "ok"}]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("server", "ESF")
            self.send_header("Content-Length", str(len(ok)))
            self.end_headers()
            self.wfile.write(ok)
            return
        if parsed.path == "/upload/v1beta/files":
            api_key = self.headers.get("x-goog-api-key", "")
            qs = parse_qs(parsed.query)
            if "upload_id" in qs:
                ok = json.dumps({"file": {"name": "files/up_abc123", "state": "ACTIVE"}}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("x-goog-upload-status", "final")
                self.send_header("Content-Length", str(len(ok)))
                self.end_headers()
                self.wfile.write(ok)
                return
            if api_key in self.__class__.quota_exhausted_keys:
                err = json.dumps({"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": "quota"}}).encode("utf-8")
                self.send_response(429)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(err)))
                self.end_headers()
                self.wfile.write(err)
                return
            host, port = self.server.server_address
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("x-goog-upload-status", "active")
            self.send_header(
                "x-goog-upload-url",
                f"http://{host}:{port}/upload/v1beta/files?upload_id=upl_999&upload_protocol=resumable",
            )
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")
            return
        if parsed.path == "/v1beta/models/gemini-3.8-flash-tts:batchGenerateContent":
            api_key = self.headers.get("x-goog-api-key", "")
            ok = json.dumps({"name": "batches/batch_k2", "used_key_tag": "k2" if api_key == FAKE_GEMINI_KEY_2 else "k1"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(ok)))
            self.end_headers()
            self.wfile.write(ok)
            return
        if parsed.path == "/v1beta/models/gemini-nano-banana-2.1:generateContent":
            ok = json.dumps({"candidates": [{"content": {"parts": [{"text": "generated"}]}}]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(ok)))
            self.end_headers()
            self.wfile.write(ok)
            return
        self.send_response(404)
        self.end_headers()


class GeminiProxyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), _MockGeminiHandler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        _MockGeminiHandler.seen_requests.clear()
        _MockGeminiHandler.quota_exhausted_keys.clear()
        _MockGeminiHandler.key2_only_batches.clear()
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        bridge_token_file = root / "bridge.token"
        openai_secret_file = root / "openai.secret.local.json"
        openai_proxy_token_file = root / "openai-proxy.token"
        gemini_secret_file = root / "gemini.secret.local.json"
        gemini_proxy_token_file = root / "gemini-proxy.token"
        bridge_token_file.write_text("a" * 64, encoding="ascii")
        openai_secret_file.write_text(json.dumps({"api_key": FAKE_OPENAI_KEY}), encoding="utf-8")
        openai_proxy_token_file.write_text(FAKE_OPENAI_PROXY_TOKEN, encoding="ascii")
        gemini_secret_file.write_text(json.dumps({"api_key": FAKE_GEMINI_KEY}), encoding="utf-8")
        gemini_proxy_token_file.write_text(FAKE_GEMINI_PROXY_TOKEN, encoding="ascii")
        self.settings = load_settings(ROOT / ("config/host.local.json" if (ROOT / "config/host.local.json").exists() else "config/host.local.example.json")).model_copy(update={
            "io_root": root / "io",
            "state_root": root / "state",
            "token_file": bridge_token_file,
            "openai_secret_file": openai_secret_file,
            "openai_proxy_token_file": openai_proxy_token_file,
            "openai_upstream_url": f"http://127.0.0.1:{self.port}",
            "gemini_secret_file": gemini_secret_file,
            "gemini_proxy_token_file": gemini_proxy_token_file,
            "gemini_upstream_url": f"http://127.0.0.1:{self.port}",
            "gemini_max_body_bytes": 4096,
            "max_body_bytes": 1024,
        })
        self.gemini_secret_file = gemini_secret_file
        self.app = create_app(self.settings)
        self.client = TestClient(self.app, client=("127.0.0.1", 50000), raise_server_exceptions=False)
        self.client.__enter__()
        self.auth = {"x-goog-api-key": FAKE_GEMINI_PROXY_TOKEN}

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.temp.cleanup()

    def test_auth_modes_and_cross_token_isolation(self):
        self.assertEqual(self.client.get("/gemini/v1beta/models").status_code, 401)
        self.assertEqual(
            self.client.get("/gemini/v1beta/models", headers={"X-Bridge-Token": "a" * 64}).status_code, 401
        )
        self.assertEqual(
            self.client.get("/gemini/v1beta/models", headers={"x-goog-api-key": FAKE_OPENAI_PROXY_TOKEN}).status_code, 401
        )
        self.assertEqual(
            self.client.get("/gemini/v1beta/models", headers={"Authorization": f"Bearer {FAKE_GEMINI_PROXY_TOKEN}"}).status_code, 200
        )
        self.assertEqual(
            self.client.get(f"/gemini/v1beta/models?key={FAKE_GEMINI_PROXY_TOKEN}").status_code, 200
        )
        # Mismatched header + query must fail
        self.assertEqual(
            self.client.get(
                f"/gemini/v1beta/models?key=wrong",
                headers=self.auth,
            ).status_code,
            401,
        )

    def test_models_filtered_headers_stripped_and_real_key_injected(self):
        res = self.client.get("/gemini/v1beta/models", headers=self.auth)
        self.assertEqual(res.status_code, 200)
        names = [m["name"] for m in res.json()["models"]]
        self.assertEqual(names, ["models/gemini-4-hydrogen", "models/gemini-nano-banana-2.1"])
        self.assertNotIn("server", res.headers)
        self.assertNotIn("set-cookie", res.headers)
        self.assertNotIn("alt-svc", res.headers)
        seen = _MockGeminiHandler.seen_requests[-1]
        self.assertEqual(seen["headers"]["x-goog-api-key"], FAKE_GEMINI_KEY)
        self.assertNotIn("key=", seen["path"])

    def test_disallowed_routes_blocked(self):
        for method, path in [
            ("GET", "/gemini/v1beta/files"),
            ("GET", "/gemini/v1beta/batches"),
            ("GET", "/gemini/v1beta/tunedModels"),
            ("GET", "/gemini/v1beta/cachedContents"),
            ("POST", "/gemini/v1beta/tunedModels"),
            ("GET", "/gemini/v1beta/models/../../secret"),
        ]:
            res = self.client.request(method, path, headers=self.auth)
            self.assertEqual(res.status_code, 403, f"Expected 403 for {method} {path}, got {res.status_code}")

    def test_error_body_scrubs_secrets_and_identity(self):
        res = self.client.post(
            "/gemini/v1beta/interactions",
            headers={**self.auth, "Api-Revision": "2026-05-20"},
            json={"model": "lyria-3.5", "trigger_error": True},
        )
        self.assertEqual(res.status_code, 403)
        text = res.text
        self.assertNotIn(FAKE_GEMINI_KEY, text)
        self.assertNotIn("AIzaSy", text)
        self.assertNotIn("projects/123456789", text)
        self.assertNotIn("owner@example.com", text)
        self.assertEqual(_MockGeminiHandler.seen_requests[-1]["headers"].get("api-revision"), "2026-05-20")

    def test_resumable_upload_rewrites_url_and_completes_without_extra_header(self):
        start = self.client.post(
            "/gemini/upload/v1beta/files",
            headers={**self.auth, "X-Goog-Upload-Protocol": "resumable", "X-Goog-Upload-Command": "start"},
            json={"file": {"display_name": "batch.jsonl"}},
        )
        self.assertEqual(start.status_code, 200)
        upload_url = start.headers.get("x-goog-upload-url", "")
        self.assertIn("/gemini/upload/v1beta/files?", upload_url)
        self.assertIn(f"key={FAKE_GEMINI_PROXY_TOKEN}", upload_url)
        self.assertNotIn(FAKE_GEMINI_KEY, upload_url)

        rel = urlsplit(upload_url)
        finish = self.client.post(
            rel.path + "?" + rel.query,
            headers={"X-Goog-Upload-Command": "upload, finalize", "X-Goog-Upload-Offset": "0"},
            content=b'{"key":"1"}\n',
        )
        self.assertEqual(finish.status_code, 200)
        self.assertEqual(finish.json()["file"]["name"], "files/up_abc123")
        seen = _MockGeminiHandler.seen_requests[-1]
        self.assertEqual(seen["headers"]["x-goog-api-key"], FAKE_GEMINI_KEY)
        self.assertNotIn("key=", seen["path"])

    def test_generate_content_and_download_allowed(self):
        gen = self.client.post(
            "/gemini/v1beta/models/gemini-nano-banana-2.1:generateContent",
            headers=self.auth,
            json={"contents": [{"parts": [{"text": "draw a fox"}]}]},
        )
        self.assertEqual(gen.status_code, 200)
        dl = self.client.get("/gemini/download/v1beta/files/out_123:download?alt=media", headers=self.auth)
        self.assertEqual(dl.status_code, 200)
        self.assertIn(b'"key":"k1"', dl.content)

    def test_multi_key_quota_failover_cooldown_and_interaction_affinity(self):
        self.gemini_secret_file.write_text(
            json.dumps({"api_key": FAKE_GEMINI_KEY, "api_keys": [FAKE_GEMINI_KEY, FAKE_GEMINI_KEY_2]}),
            encoding="utf-8",
        )
        _MockGeminiHandler.quota_exhausted_keys.add(FAKE_GEMINI_KEY)

        # First call hits key1 -> 429 -> seamlessly fails over to key2
        r1 = self.client.post(
            "/gemini/v1beta/interactions",
            headers={**self.auth, "Api-Revision": "2026-05-20"},
            json={"model": "lyria-4", "input": "song"},
        )
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r1.json()["id"], "int_k2")
        self.assertEqual(r1.json()["used_key_tag"], "k2")
        self.assertEqual(len(_MockGeminiHandler.seen_requests), 2)
        self.assertEqual(_MockGeminiHandler.seen_requests[0]["headers"]["x-goog-api-key"], FAKE_GEMINI_KEY)
        self.assertEqual(_MockGeminiHandler.seen_requests[1]["headers"]["x-goog-api-key"], FAKE_GEMINI_KEY_2)

        # Second call skips cooled-down key1 and hits key2 directly (1 upstream call only)
        _MockGeminiHandler.seen_requests.clear()
        r2 = self.client.post(
            "/gemini/v1beta/interactions",
            headers={**self.auth, "Api-Revision": "2026-05-20"},
            json={"model": "lyria-4", "input": "song2"},
        )
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(len(_MockGeminiHandler.seen_requests), 1)
        self.assertEqual(_MockGeminiHandler.seen_requests[0]["headers"]["x-goog-api-key"], FAKE_GEMINI_KEY_2)

        # Even after key1 recovers & cooldown is cleared, follow-up with previous_interaction_id stays pinned to key2
        _MockGeminiHandler.quota_exhausted_keys.clear()
        self.app.state.gemini_proxy._cooldown_until.clear()
        _MockGeminiHandler.seen_requests.clear()
        r3 = self.client.post(
            "/gemini/v1beta/interactions",
            headers={**self.auth, "Api-Revision": "2026-05-20"},
            json={"model": "lyria-4", "previous_interaction_id": "int_k2", "input": "revise chorus"},
        )
        self.assertEqual(r3.status_code, 200)
        self.assertEqual(len(_MockGeminiHandler.seen_requests), 1)
        self.assertEqual(_MockGeminiHandler.seen_requests[0]["headers"]["x-goog-api-key"], FAKE_GEMINI_KEY_2)

    def test_multi_key_upload_batch_affinity_and_uncached_lookup_fallback(self):
        self.gemini_secret_file.write_text(
            json.dumps({"api_key": FAKE_GEMINI_KEY, "api_keys": [FAKE_GEMINI_KEY, FAKE_GEMINI_KEY_2]}),
            encoding="utf-8",
        )
        _MockGeminiHandler.quota_exhausted_keys.add(FAKE_GEMINI_KEY)

        # Upload starts -> key1 429 -> key2 succeeds
        start = self.client.post(
            "/gemini/upload/v1beta/files",
            headers={**self.auth, "X-Goog-Upload-Protocol": "resumable", "X-Goog-Upload-Command": "start"},
            json={"file": {"display_name": "batch.jsonl"}},
        )
        self.assertEqual(start.status_code, 200)
        upload_url = start.headers["x-goog-upload-url"]

        # Clear key1 cooldown to prove upload finalize + batch creation stay pinned to key2!
        _MockGeminiHandler.quota_exhausted_keys.clear()
        self.app.state.gemini_proxy._cooldown_until.clear()
        _MockGeminiHandler.seen_requests.clear()

        rel = urlsplit(upload_url)
        finish = self.client.post(
            rel.path + "?" + rel.query,
            headers={"X-Goog-Upload-Command": "upload, finalize", "X-Goog-Upload-Offset": "0"},
            content=b'{"key":"1"}\n',
        )
        self.assertEqual(finish.status_code, 200)
        self.assertEqual(_MockGeminiHandler.seen_requests[-1]["headers"]["x-goog-api-key"], FAKE_GEMINI_KEY_2)

        batch = self.client.post(
            "/gemini/v1beta/models/gemini-3.8-flash-tts:batchGenerateContent",
            headers=self.auth,
            json={"batch": {"input_config": {"file_name": "files/up_abc123"}}},
        )
        self.assertEqual(batch.status_code, 200)
        self.assertEqual(batch.json()["used_key_tag"], "k2")

        # Uncached GET on a key2-only batch (e.g. after gateway restart) falls back from key1 404 -> key2 200
        _MockGeminiHandler.key2_only_batches.add("batch_restarted")
        _MockGeminiHandler.seen_requests.clear()
        poll = self.client.get("/gemini/v1beta/batches/batch_restarted", headers=self.auth)
        self.assertEqual(poll.status_code, 200)
        self.assertEqual(len(_MockGeminiHandler.seen_requests), 2)
        self.assertEqual(_MockGeminiHandler.seen_requests[1]["headers"]["x-goog-api-key"], FAKE_GEMINI_KEY_2)

    def test_multi_key_all_exhausted_scrubs_both_keys(self):
        self.gemini_secret_file.write_text(
            json.dumps({"api_key": FAKE_GEMINI_KEY, "api_keys": [FAKE_GEMINI_KEY, FAKE_GEMINI_KEY_2]}),
            encoding="utf-8",
        )
        _MockGeminiHandler.quota_exhausted_keys.update({FAKE_GEMINI_KEY, FAKE_GEMINI_KEY_2})
        res = self.client.post(
            "/gemini/v1beta/interactions",
            headers=self.auth,
            json={"model": "lyria-4", "input": "song"},
        )
        self.assertEqual(res.status_code, 429)
        self.assertNotIn(FAKE_GEMINI_KEY, res.text)
        self.assertNotIn(FAKE_GEMINI_KEY_2, res.text)


if __name__ == "__main__":
    unittest.main()

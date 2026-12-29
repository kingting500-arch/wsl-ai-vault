import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from fastapi.testclient import TestClient

from arizona_sandbox.config import load_settings
from arizona_sandbox.gateway import create_app

ROOT = Path(__file__).resolve().parents[1]
FAKE_REAL_KEY = "sk-" + "proj-DUMMY_TEST_KEY_1234567890abcdef" + "T3Bl" + "bkFJdummy_suffix_9876543210"
FAKE_PROXY_TOKEN = "sk-proxy-" + "b" * 64


class _MockOpenAIHandler(BaseHTTPRequestHandler):
    seen_requests: list[dict] = []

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
        if self.path == "/v1/models":
            payload = {
                "object": "list",
                "data": [
                    {"id": "gpt-5.4", "object": "model", "owned_by": "system"},
                    {"id": "ft:gpt-4o-mini:my-secret-company::abc123", "object": "model", "owned_by": "org-SecretOrg999"},
                    {"id": "custom-private", "object": "model", "owned_by": "user-PxPeFBmSCVD1SGRd"},
                ],
            }
            data = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("openai-organization", "user-pxpefbmscvd1sgrdswr2b6lz")
            self.send_header("openai-project", "proj_ExampleProj1234567890ab")
            self.send_header("x-request-id", "req-leak-123")
            self.send_header("cf-ray", "abc-EWR")
            self.send_header("x-ratelimit-remaining-requests", "499")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        body = self._record()
        if self.path == "/v1/chat/completions":
            req = json.loads(body.decode("utf-8"))
            if req.get("trigger_error"):
                err = json.dumps({
                    "error": {
                        "message": f"Denied for {FAKE_REAL_KEY} org-ExampleOrg1234567890abcd owner@example.com proj_ExampleProj1234567890ab",
                        "type": "invalid_request_error",
                    }
                }).encode("utf-8")
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.send_header("openai-organization", "user-leak")
                self.send_header("Content-Length", str(len(err)))
                self.end_headers()
                self.wfile.write(err)
                return
            if req.get("stream"):
                chunks = b'data: {"id":"chatcmpl-1","choices":[{"delta":{"content":"hi"}}]}\n\ndata: [DONE]\n\n'
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("openai-organization", "user-leak")
                self.send_header("openai-project", "proj_leak")
                self.send_header("Content-Length", str(len(chunks)))
                self.end_headers()
                self.wfile.write(chunks)
                return
            ok = json.dumps({"id": "chatcmpl-1", "choices": [{"message": {"content": "ok"}}]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("openai-organization", "user-leak")
            self.send_header("openai-project", "proj_leak")
            self.send_header("Content-Length", str(len(ok)))
            self.end_headers()
            self.wfile.write(ok)
            return
        self.send_response(404)
        self.end_headers()


class OpenAIProxyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), _MockOpenAIHandler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        _MockOpenAIHandler.seen_requests.clear()
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        secret_file = root / "openai.secret.local.json"
        proxy_token_file = root / "openai-proxy.token"
        bridge_token_file = root / "bridge.token"
        secret_file.write_text(json.dumps({"api_key": FAKE_REAL_KEY}), encoding="utf-8")
        proxy_token_file.write_text(FAKE_PROXY_TOKEN, encoding="ascii")
        bridge_token_file.write_text("a" * 64, encoding="ascii")
        self.settings = load_settings(ROOT / ("config/host.local.json" if (ROOT / "config/host.local.json").exists() else "config/host.local.example.json")).model_copy(update={
            "io_root": root / "io",
            "state_root": root / "state",
            "token_file": bridge_token_file,
            "openai_secret_file": secret_file,
            "openai_proxy_token_file": proxy_token_file,
            "openai_upstream_url": f"http://127.0.0.1:{self.port}",
            "openai_max_body_bytes": 4096,
            "max_body_bytes": 1024,
        })
        self.app = create_app(self.settings)
        self.client = TestClient(self.app, client=("127.0.0.1", 50000), raise_server_exceptions=False)
        self.client.__enter__()
        self.auth = {"Authorization": f"Bearer {FAKE_PROXY_TOKEN}"}

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.temp.cleanup()

    def test_auth_and_credential_isolation(self):
        # Missing auth -> 401
        self.assertEqual(self.client.get("/openai/v1/models").status_code, 401)
        # Bridge token cannot access OpenAI proxy
        self.assertEqual(
            self.client.get("/openai/v1/models", headers={"X-Bridge-Token": "a" * 64}).status_code, 401
        )
        # Wrong Bearer token -> 401
        self.assertEqual(
            self.client.get("/openai/v1/models", headers={"Authorization": "Bearer wrong"}).status_code, 401
        )
        # OpenAI proxy token cannot access GPU bridge
        self.assertEqual(
            self.client.get("/v1/health", headers={"X-Bridge-Token": FAKE_PROXY_TOKEN}).status_code, 401
        )
        # Browser Origin rejected
        self.assertEqual(
            self.client.get("/openai/v1/models", headers={**self.auth, "Origin": "https://evil.test"}).status_code, 403
        )

    def test_identity_and_project_endpoints_blocked(self):
        blocked = [
            ("GET", "/openai/v1/me"),
            ("GET", "/openai/v1/organization/users"),
            ("GET", "/openai/v1/organization/projects"),
            ("GET", "/openai/v1/organization/audit_logs"),
            ("GET", "/openai/v1/dashboard/billing/subscription"),
            ("GET", "/openai/v1/files"),
            ("POST", "/openai/v1/files"),
            ("GET", "/openai/v1/batches"),
            ("GET", "/openai/v1/fine_tuning/jobs"),
            ("GET", "/openai/v1/vector_stores"),
            ("GET", "/openai/v1/assistants"),
            ("GET", "/openai/v1/models/ft:gpt-4o-mini:org::123"),
            ("GET", "/openai/v1/models/..%2Fme"),
        ]
        for method, path in blocked:
            with self.subTest(method=method, path=path):
                r = self.client.request(method, path, headers=self.auth)
                self.assertEqual(r.status_code, 403)
        self.assertEqual(len(_MockOpenAIHandler.seen_requests), 0)

    def test_models_sanitizes_headers_and_finetunes(self):
        r = self.client.get(
            "/openai/v1/models",
            headers={**self.auth, "OpenAI-Organization": "spoof", "Cookie": "a=b"},
        )
        self.assertEqual(r.status_code, 200)
        # Upstream got real key and no spoofed org/cookie
        self.assertEqual(len(_MockOpenAIHandler.seen_requests), 1)
        up_hdrs = _MockOpenAIHandler.seen_requests[0]["headers"]
        self.assertEqual(up_hdrs["authorization"], f"Bearer {FAKE_REAL_KEY}")
        self.assertNotIn("openai-organization", up_hdrs)
        self.assertNotIn("cookie", up_hdrs)
        # Identity headers stripped from downstream response; ratelimit preserved
        for forbidden in ("openai-organization", "openai-project", "x-request-id", "cf-ray"):
            self.assertNotIn(forbidden, r.headers)
        self.assertEqual(r.headers.get("x-ratelimit-remaining-requests"), "499")
        # Fine-tuned and private-owner models stripped
        ids = [m["id"] for m in r.json()["data"]]
        self.assertEqual(ids, ["gpt-5.4"])

    def test_chat_streaming_and_error_scrubbing(self):
        # Streaming SSE
        r = self.client.post("/openai/v1/chat/completions", headers=self.auth, json={"stream": True})
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/event-stream", r.headers.get("content-type", ""))
        self.assertNotIn("openai-organization", r.headers)
        self.assertIn("chatcmpl-1", r.text)

        # Error scrubbing
        err = self.client.post("/openai/v1/chat/completions", headers=self.auth, json={"trigger_error": True})
        self.assertEqual(err.status_code, 400)
        self.assertNotIn("openai-organization", err.headers)
        for leak in (FAKE_REAL_KEY, "org-ExampleOrg", "owner@example.com", "proj_ExampleProj"):
            self.assertNotIn(leak, err.text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
